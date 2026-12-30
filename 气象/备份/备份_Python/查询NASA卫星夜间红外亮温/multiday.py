"""Multi-day average nighttime Band I5 (375m) brightness temperature engine.

Supports:
- Single VIIRS satellite per query ('noaa20' / 'noaa21' / 'snpp').
- Fixed 375m local geographic grid centered on (lat, lon) within window_radius_km
  so drifting swath pixels across different days align cleanly to identical locations.
- Nearest-swath-pixel assignment (no bilinear smoothing) to preserve authentic pixel BT.
- Two-layer outlier filtering with automatic fallback to the next-coldest pass per day:
  * Layer 1 (physical & quality): finite BT, I05_quality_flags == 0 (optional),
    physical BT bounds [min_bt_c, max_bt_c] (default [-100, +60] C, catches -273 C glitches),
    and optional sensor_zenith < max_zenith.
  * Layer 2 (robust temporal MAD): per-pixel baseline from daily medians of Layer-1-valid
    observations; excludes observations deviating by > max(mad_z * 1.4826 * MAD, min_dev_k).
    If the coldest pass on a day is flagged anomalous, automatically falls back to the
    next-coldest valid pass on that same day.
- Single-call NASA CMR range query + concurrent HTTP Range fetching with live progress.
"""

from __future__ import annotations

import math
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date as date_type
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

import numpy as np
import xarray as xr

from patch_cache import PatchCache
from range_reader import clone_requests_session, fetch_pass_patch_via_range, get_range_traffic_stats
from viirs_core import (
    KELVIN_TO_CELSIUS_OFFSET,
    SATELLITE_CONFIGS,
    GranulePair,
    NoGranulesError,
    VIIRSError,
    _open_group_xr,
    convert_i05_raw_to_kelvin,
    decode_i05_quality_flags,
    decode_i05_uncertainty_pct,
    earthdata_login_noninteractive,
    haversine_km,
    open_nc_dataset,
    pair_granules,
)

GRID_SPACING_KM = 0.375
MAX_GRID_HALF_CELLS = 100
KM_PER_DEG_LAT = 111.32
MAX_MULTIDAY_SPAN_DAYS = 92


def _iter_dates_inclusive(start_date: str, end_date: str) -> list[str]:
    d0 = date_type.fromisoformat(start_date)
    d1 = date_type.fromisoformat(end_date)
    if d1 < d0:
        raise VIIRSError("结束日期不能早于开始日期。")
    span = (d1 - d0).days + 1
    if span > MAX_MULTIDAY_SPAN_DAYS:
        raise VIIRSError(
            f"多日平均查询跨度最大支持 {MAX_MULTIDAY_SPAN_DAYS} 天（当前选择了 {span} 天）。"
        )
    return [(d0 + timedelta(days=i)).isoformat() for i in range(span)]


def _wrap_lon(lon: np.ndarray | float) -> np.ndarray | float:
    return ((np.asarray(lon) + 180.0) % 360.0) - 180.0


def build_local_grid(
    target_lat: float,
    target_lon: float,
    window_radius_km: float = 2.5,
    spacing_km: float = GRID_SPACING_KM,
    *,
    half_cells: int | None = None,
    clip_center_lat: float | None = None,
    clip_center_lon: float | None = None,
    clip_radius_km: float | None = None,
) -> dict[str, Any]:
    """Build a fixed local tangent-plane grid (~375m) centered at (target_lat, target_lon)."""
    cos_lat = max(0.05, math.cos(math.radians(target_lat)))
    km_per_deg_lon = KM_PER_DEG_LAT * cos_lat
    if half_cells is not None:
        half = max(1, int(half_cells))
    else:
        half = max(1, int(math.ceil(window_radius_km / spacing_km)))

    offsets_km = np.arange(-half, half + 1, dtype=np.float64) * spacing_km
    dx_km, dy_km = np.meshgrid(offsets_km, offsets_km)
    grid_lat = target_lat + dy_km / KM_PER_DEG_LAT
    grid_lon = _wrap_lon(target_lon + dx_km / km_per_deg_lon)
    # Clamp tiny pole overshoot gracefully
    grid_lat = np.clip(grid_lat, -90.0, 90.0)

    dist_km = haversine_km(grid_lat, grid_lon, target_lat, target_lon)
    if half_cells is not None:
        inside_mask = np.ones(dist_km.shape, dtype=bool)
    else:
        inside_mask = dist_km <= (window_radius_km + 1e-6)

    if (
        clip_center_lat is not None
        and clip_center_lon is not None
        and clip_radius_km is not None
    ):
        clip_dist_km = haversine_km(grid_lat, grid_lon, clip_center_lat, clip_center_lon)
        inside_mask &= clip_dist_km <= (clip_radius_km + 1e-6)
        if not inside_mask[half, half] and clip_dist_km[half, half] <= clip_radius_km + spacing_km * 0.6:
            inside_mask[half, half] = True

    inside_rows, inside_cols = np.where(inside_mask)

    center_rc = (half, half)
    center_matches = np.flatnonzero((inside_rows == center_rc[0]) & (inside_cols == center_rc[1]))
    center_idx = int(center_matches[0]) if center_matches.size > 0 else None

    return {
        "shape": grid_lat.shape,
        "half": half,
        "spacing_km": spacing_km,
        "grid_lat": grid_lat,
        "grid_lon": grid_lon,
        "dx_km": dx_km,
        "dy_km": dy_km,
        "dist_km": dist_km,
        "inside_mask": inside_mask,
        "inside_rows": inside_rows,
        "inside_cols": inside_cols,
        "cell_lat": grid_lat[inside_rows, inside_cols],
        "cell_lon": grid_lon[inside_rows, inside_cols],
        "cell_dx_km": dx_km[inside_rows, inside_cols],
        "cell_dy_km": dy_km[inside_rows, inside_cols],
        "cell_dist_km": dist_km[inside_rows, inside_cols],
        "center_idx": center_idx,
        "n_cells": int(inside_rows.size),
    }


def _compute_local_xy_km(
    lat_arr: np.ndarray,
    lon_arr: np.ndarray,
    ref_lat: float,
    ref_lon: float,
) -> tuple[np.ndarray, np.ndarray]:
    cos_lat = max(0.05, math.cos(math.radians(ref_lat)))
    dlon = ((lon_arr - ref_lon + 180.0) % 360.0) - 180.0
    x_km = dlon * KM_PER_DEG_LAT * cos_lat
    y_km = (lat_arr - ref_lat) * KM_PER_DEG_LAT
    return x_km, y_km


def map_patch_to_grid(
    *,
    ds_obs: xr.Dataset,
    ds_geo: xr.Dataset,
    grid: dict[str, Any],
    target_lat: float,
    target_lon: float,
    window_radius_km: float,
    max_snap_km: float = 1.5,
) -> dict[str, np.ndarray]:
    """Assign nearest swath pixel from one overpass onto the fixed local grid.

    Returns per-cell 1D numpy arrays of length `grid['n_cells']`:
    - bt_k (float64, NaN if uncovered)
    - zenith_deg (float64, NaN if uncovered)
    - qf_val (int32, -1 if missing/uncovered)
    - uncert_idx (int16, -1 if missing/uncovered)
    - uncert_pct (float64, NaN if missing/uncovered)
    - snap_dist_km (float64, NaN if uncovered)
    """
    n_cells = grid["n_cells"]
    out_bt_k = np.full(n_cells, np.nan, dtype=np.float64)
    out_zen = np.full(n_cells, np.nan, dtype=np.float64)
    out_qf = np.full(n_cells, -1, dtype=np.int32)
    out_unc_idx = np.full(n_cells, -1, dtype=np.int16)
    out_unc_pct = np.full(n_cells, np.nan, dtype=np.float64)
    out_snap = np.full(n_cells, np.nan, dtype=np.float64)

    geo_lat = np.asarray(ds_geo["latitude"].values, dtype=np.float64)
    geo_lon = np.asarray(ds_geo["longitude"].values, dtype=np.float64)
    zen_arr = np.asarray(ds_geo["sensor_zenith"].values, dtype=np.float64)

    valid_geo = (
        np.isfinite(geo_lat)
        & np.isfinite(geo_lon)
        & (geo_lat >= -90.0)
        & (geo_lat <= 90.0)
        & (geo_lon >= -180.0)
        & (geo_lon <= 180.0)
    )
    if not np.any(valid_geo):
        return {
            "bt_k": out_bt_k,
            "zenith_deg": out_zen,
            "qf_val": out_qf,
            "uncert_idx": out_unc_idx,
            "uncert_pct": out_unc_pct,
            "snap_dist_km": out_snap,
            "qf_attrs": {},
            "unc_attrs": {},
        }

    # Filter swath pixels within max grid cell distance + generous margin before LUT conversion
    px_x, px_y = _compute_local_xy_km(geo_lat, geo_lon, target_lat, target_lon)
    grid_max_r = float(np.max(grid["cell_dist_km"])) if n_cells else window_radius_km
    search_lim_km = max(window_radius_km, grid_max_r) + max_snap_km + 0.5
    in_local = valid_geo & (px_x * px_x + px_y * px_y <= search_lim_km * search_lim_km)
    if not np.any(in_local):
        return {
            "bt_k": out_bt_k,
            "zenith_deg": out_zen,
            "qf_val": out_qf,
            "uncert_idx": out_unc_idx,
            "uncert_pct": out_unc_pct,
            "snap_dist_km": out_snap,
            "qf_attrs": {},
            "unc_attrs": {},
        }

    sr, sc = np.where(in_local)
    i05_da = ds_obs["I05"]
    lut_da = ds_obs["I05_brightness_temperature_lut"]
    raw_i05_local = np.asarray(i05_da.values)[sr, sc]
    bt_local_k = convert_i05_raw_to_kelvin(raw_i05_local, lut_da, dict(i05_da.attrs))

    qf_local = None
    qf_attrs: dict[str, Any] = {}
    if "I05_quality_flags" in ds_obs:
        qf_da = ds_obs["I05_quality_flags"]
        qf_attrs = dict(qf_da.attrs)
        qf_local = np.asarray(qf_da.values)[sr, sc]

    unc_local = None
    unc_attrs: dict[str, Any] = {}
    if "I05_uncert_index" in ds_obs:
        unc_da = ds_obs["I05_uncert_index"]
        unc_attrs = dict(unc_da.attrs)
        unc_local = np.asarray(unc_da.values)[sr, sc]

    zen_local = zen_arr[sr, sc]
    lx = px_x[sr, sc]
    ly = px_y[sr, sc]

    # Match each grid cell to its nearest valid-BT swath pixel (vectorized in chunks to stay tiny in RAM)
    fin_bt = np.isfinite(bt_local_k)
    if not np.any(fin_bt):
        return {
            "bt_k": out_bt_k,
            "zenith_deg": out_zen,
            "qf_val": out_qf,
            "uncert_idx": out_unc_idx,
            "uncert_pct": out_unc_pct,
            "snap_dist_km": out_snap,
            "qf_attrs": qf_attrs,
            "unc_attrs": unc_attrs,
        }

    lx_f = lx[fin_bt]
    ly_f = ly[fin_bt]
    bt_f = bt_local_k[fin_bt]
    zen_f = zen_local[fin_bt]
    qf_f = qf_local[fin_bt] if qf_local is not None else None
    unc_f = unc_local[fin_bt] if unc_local is not None else None

    gx = grid["cell_dx_km"]
    gy = grid["cell_dy_km"]

    batch = 512
    for i0 in range(0, n_cells, batch):
        i1 = min(n_cells, i0 + batch)
        dx = gx[i0:i1, None] - lx_f[None, :]
        dy = gy[i0:i1, None] - ly_f[None, :]
        d2 = dx * dx + dy * dy
        best_j = np.argmin(d2, axis=1)
        best_d = np.sqrt(d2[np.arange(i1 - i0), best_j])

        # Adaptive snap tolerance for wide-angle bow-tie stretch, capped cleanly.
        best_zen = zen_f[best_j]
        zen_rad = np.radians(np.clip(np.where(np.isfinite(best_zen), best_zen, 0.0), 0.0, 75.0))
        tol = np.clip(0.55 / np.maximum(0.28, np.cos(zen_rad)), 0.75, max_snap_km)
        ok = best_d <= tol

        if np.any(ok):
            idx_ok = np.arange(i0, i1)[ok]
            j_ok = best_j[ok]
            out_bt_k[idx_ok] = bt_f[j_ok]
            out_zen[idx_ok] = zen_f[j_ok]
            out_snap[idx_ok] = best_d[ok]
            if qf_f is not None:
                out_qf[idx_ok] = np.asarray(qf_f[j_ok], dtype=np.int32)
            if unc_f is not None:
                u_arr = np.asarray(unc_f[j_ok], dtype=np.int16)
                out_unc_idx[idx_ok] = u_arr
                scale = float(np.asarray(unc_attrs.get("scale_factor", 0.006138)).item())
                fill_u = int(np.asarray(unc_attrs.get("_FillValue", -1)).item())
                vmin_u = int(np.asarray(unc_attrs.get("valid_min", 0)).item())
                vmax_u = int(np.asarray(unc_attrs.get("valid_max", 127)).item())
                u_ok = (u_arr != fill_u) & (u_arr >= vmin_u) & (u_arr <= vmax_u)
                out_unc_pct[idx_ok] = np.where(u_ok, 1.0 + scale * (u_arr.astype(np.float64) ** 2), np.nan)

    return {
        "bt_k": out_bt_k,
        "zenith_deg": out_zen,
        "qf_val": out_qf,
        "uncert_idx": out_unc_idx,
        "uncert_pct": out_unc_pct,
        "snap_dist_km": out_snap,
        "qf_attrs": qf_attrs,
        "unc_attrs": unc_attrs,
    }


def _describe_qf_reason(qf_val: int, qf_attrs: dict[str, Any]) -> str:
    info = decode_i05_quality_flags(qf_val, qf_attrs)
    flags = info.get("flags") or []
    return f"quality_flag:{','.join(flags)}" if flags else f"quality_flag:{qf_val}"


def aggregate_multiday_grid(
    *,
    grid: dict[str, Any],
    all_dates: list[str],
    pass_records: list[dict[str, Any]],
    min_bt_c: float = -100.0,
    max_bt_c: float = 60.0,
    filter_bad_qf: bool = True,
    enable_temporal_filter: bool = True,
    mad_z_threshold: float = 3.5,
    min_deviation_k: float = 20.0,
    min_days_for_mad: int = 4,
    max_zenith: float | None = None,
) -> dict[str, Any]:
    """Compute per-pixel multi-day mean BT with two-layer outlier filtering and daily-min fallback.

    Each element of `pass_records` contains:
    - date (YYYY-MM-DD), pair_key, overpass_utc, satellite, satellite_label, source_used
    - mapped: dict from `map_patch_to_grid`
    """
    n_cells = grid["n_cells"]
    n_passes = len(pass_records)
    center_idx = grid["center_idx"]
    min_bt_k = min_bt_c + KELVIN_TO_CELSIUS_OFFSET
    max_bt_k = max_bt_c + KELVIN_TO_CELSIUS_OFFSET

    # Group pass indices by UTC date (preserving chronological order)
    date_to_pass_idxs: dict[str, list[int]] = {d: [] for d in all_dates}
    for pi, rec in enumerate(pass_records):
        d = rec["date"]
        if d in date_to_pass_idxs:
            date_to_pass_idxs[d].append(pi)

    if n_passes == 0:
        raise NoGranulesError("所选日期范围内没有任何可用的夜间过境轨次。")

    # Stack (n_passes, n_cells) arrays for fast vectorized Layer-1 filtering & baseline MAD
    bt_mat = np.vstack([r["mapped"]["bt_k"] for r in pass_records])  # (P, C)
    zen_mat = np.vstack([r["mapped"]["zenith_deg"] for r in pass_records])
    qf_mat = np.vstack([r["mapped"]["qf_val"] for r in pass_records])
    unc_mat = np.vstack([r["mapped"]["uncert_pct"] for r in pass_records])
    qf_attrs_sample = next((r["mapped"]["qf_attrs"] for r in pass_records if r["mapped"].get("qf_attrs")), {})

    # Layer 1 mask: physical bounds + quality flag + optional zenith
    l1_valid = np.isfinite(bt_mat)
    l1_phys_bad = l1_valid & ((bt_mat < min_bt_k) | (bt_mat > max_bt_k))
    l1_valid &= ~l1_phys_bad

    l1_qf_bad = np.zeros_like(l1_valid, dtype=bool)
    if filter_bad_qf:
        # qf_val == -1 means flag dataset absent (don't penalize synthetic mocks without QF)
        l1_qf_bad = l1_valid & (qf_mat > 0)
        l1_valid &= ~l1_qf_bad

    l1_zen_bad = np.zeros_like(l1_valid, dtype=bool)
    if max_zenith is not None:
        l1_zen_bad = l1_valid & np.isfinite(zen_mat) & (zen_mat >= max_zenith)
        l1_valid &= ~l1_zen_bad

    # Build robust per-cell temporal baseline from daily medians of Layer-1-valid observations
    n_dates = len(all_dates)
    daily_med_mat = np.full((n_dates, n_cells), np.nan, dtype=np.float64)
    for di, d in enumerate(all_dates):
        pidxs = date_to_pass_idxs[d]
        if not pidxs:
            continue
        sub_bt = np.where(l1_valid[pidxs, :], bt_mat[pidxs, :], np.nan)
        with np.errstate(invalid="ignore"):
            has_any = np.any(np.isfinite(sub_bt), axis=0)
            if np.any(has_any):
                daily_med_mat[di, has_any] = np.nanmedian(sub_bt[:, has_any], axis=0)

    base_median_k = np.full(n_cells, np.nan, dtype=np.float64)
    allowed_dev_k = np.full(n_cells, np.inf, dtype=np.float64)
    mad_k_arr = np.full(n_cells, np.nan, dtype=np.float64)

    if enable_temporal_filter:
        for ci in range(n_cells):
            col = daily_med_mat[:, ci]
            fin = col[np.isfinite(col)]
            if fin.size >= min_days_for_mad:
                med = float(np.median(fin))
                mad = float(np.median(np.abs(fin - med)))
                sigma_mad = 1.4826 * mad
                base_median_k[ci] = med
                mad_k_arr[ci] = mad
                allowed_dev_k[ci] = max(mad_z_threshold * sigma_mad, min_deviation_k)

    # Layer 2 + per-day coldest valid selection (with fallback to next-coldest pass!)
    selected_bt_k = np.full((n_dates, n_cells), np.nan, dtype=np.float64)
    selected_pass_idx = np.full((n_dates, n_cells), -1, dtype=np.int32)
    excluded_days_all_anom = np.zeros(n_cells, dtype=np.int32)
    excluded_obs_counts = np.zeros(n_cells, dtype=np.int32)
    fallback_used_days = np.zeros(n_cells, dtype=np.int32)

    global_outlier_stats = {
        "physical_range_obs": int(np.sum(l1_phys_bad)),
        "quality_flag_obs": int(np.sum(l1_qf_bad)),
        "zenith_exceeded_obs": int(np.sum(l1_zen_bad)),
        "temporal_outlier_obs": 0,
    }

    # Track per-cell detailed daily log only for center, coldest_mean, and warmest_mean
    for di, d in enumerate(all_dates):
        pidxs = date_to_pass_idxs[d]
        if not pidxs:
            continue
        for ci in range(n_cells):
            # Collect finite observations for this (day, cell), sorted coldest -> warmest
            cand = []
            for pi in pidxs:
                val = bt_mat[pi, ci]
                if np.isfinite(val):
                    cand.append((float(val), pi))
            if not cand:
                continue
            cand.sort(key=lambda x: x[0])

            chosen_val = None
            chosen_pi = -1
            rejected_here = 0
            for val, pi in cand:
                if not l1_valid[pi, ci]:
                    rejected_here += 1
                    continue
                if enable_temporal_filter and np.isfinite(base_median_k[ci]):
                    if abs(val - base_median_k[ci]) > allowed_dev_k[ci]:
                        global_outlier_stats["temporal_outlier_obs"] += 1
                        rejected_here += 1
                        continue
                chosen_val = val
                chosen_pi = pi
                break

            excluded_obs_counts[ci] += rejected_here
            if chosen_val is not None:
                selected_bt_k[di, ci] = chosen_val
                selected_pass_idx[di, ci] = chosen_pi
                if rejected_here > 0:
                    fallback_used_days[ci] += 1
            elif rejected_here > 0:
                excluded_days_all_anom[ci] += 1

    # Compute per-cell multi-day stats
    valid_counts = np.sum(np.isfinite(selected_bt_k), axis=0)
    mean_bt_k = np.full(n_cells, np.nan, dtype=np.float64)
    std_bt_k = np.full(n_cells, np.nan, dtype=np.float64)
    min_daily_k = np.full(n_cells, np.nan, dtype=np.float64)
    max_daily_k = np.full(n_cells, np.nan, dtype=np.float64)
    med_daily_k = np.full(n_cells, np.nan, dtype=np.float64)

    for ci in range(n_cells):
        vals = selected_bt_k[:, ci]
        fin = vals[np.isfinite(vals)]
        if fin.size > 0:
            mean_bt_k[ci] = float(np.mean(fin))
            std_bt_k[ci] = float(np.std(fin))
            min_daily_k[ci] = float(np.min(fin))
            max_daily_k[ci] = float(np.max(fin))
            med_daily_k[ci] = float(np.median(fin))

    # Choose eligible cells for coldest-mean / warmest-mean (require >= 50% of max cell day coverage)
    max_cov = int(np.max(valid_counts)) if valid_counts.size else 0
    min_cov_required = max(1, int(math.ceil(max_cov * 0.5))) if max_cov > 0 else 1
    eligible_cells = np.flatnonzero((valid_counts >= min_cov_required) & np.isfinite(mean_bt_k))
    if eligible_cells.size == 0:
        eligible_cells = np.flatnonzero(np.isfinite(mean_bt_k))

    coldest_idx = int(eligible_cells[np.argmin(mean_bt_k[eligible_cells])]) if eligible_cells.size else None
    warmest_idx = int(eligible_cells[np.argmax(mean_bt_k[eligible_cells])]) if eligible_cells.size else None

    def _r(val: float | None, ndigits: int = 2) -> float | None:
        return round(float(val), ndigits) if val is not None and np.isfinite(val) else None

    def _cell_summary(ci: int | None) -> dict[str, Any] | None:
        if ci is None:
            return None
        mk = mean_bt_k[ci]
        return {
            "cell_index": int(ci),
            "lat": _r(grid["cell_lat"][ci], 5),
            "lon": _r(grid["cell_lon"][ci], 5),
            "distance_km": _r(grid["cell_dist_km"][ci], 3),
            "valid_days": int(valid_counts[ci]),
            "total_days": n_dates,
            "excluded_days": int(excluded_days_all_anom[ci]),
            "excluded_obs": int(excluded_obs_counts[ci]),
            "fallback_days": int(fallback_used_days[ci]),
            "mean_bt_k": _r(mk, 2),
            "mean_bt_c": _r(mk - KELVIN_TO_CELSIUS_OFFSET, 2) if np.isfinite(mk) else None,
            "median_daily_c": _r(med_daily_k[ci] - KELVIN_TO_CELSIUS_OFFSET, 2) if np.isfinite(med_daily_k[ci]) else None,
            "std_bt_k": _r(std_bt_k[ci], 2),
            "min_daily_c": _r(min_daily_k[ci] - KELVIN_TO_CELSIUS_OFFSET, 2) if np.isfinite(min_daily_k[ci]) else None,
            "max_daily_c": _r(max_daily_k[ci] - KELVIN_TO_CELSIUS_OFFSET, 2) if np.isfinite(max_daily_k[ci]) else None,
            "baseline_median_c": _r(base_median_k[ci] - KELVIN_TO_CELSIUS_OFFSET, 2) if np.isfinite(base_median_k[ci]) else None,
            "mad_k": _r(mad_k_arr[ci], 2),
            "allowed_deviation_k": _r(allowed_dev_k[ci], 2) if np.isfinite(allowed_dev_k[ci]) else None,
        }

    def _explain_cell_day(ci: int | None, di: int) -> dict[str, Any]:
        d = all_dates[di]
        if ci is None:
            return {"status": "none", "bt_c": None, "bt_k": None, "rejected": []}
        pidxs = date_to_pass_idxs[d]
        chosen_pi = int(selected_pass_idx[di, ci])
        chosen_k = selected_bt_k[di, ci]

        rejected: list[dict[str, Any]] = []
        cand = []
        for pi in pidxs:
            val = bt_mat[pi, ci]
            if np.isfinite(val):
                cand.append((float(val), pi))
        cand.sort(key=lambda x: x[0])

        for val, pi in cand:
            reason = None
            if l1_phys_bad[pi, ci]:
                reason = f"物理越界 ({val - KELVIN_TO_CELSIUS_OFFSET:.2f}°C)"
            elif l1_qf_bad[pi, ci]:
                reason = _describe_qf_reason(int(qf_mat[pi, ci]), qf_attrs_sample)
            elif l1_zen_bad[pi, ci]:
                reason = f"超观测角 ({zen_mat[pi, ci]:.1f}°)"
            elif enable_temporal_filter and np.isfinite(base_median_k[ci]) and abs(val - base_median_k[ci]) > allowed_dev_k[ci]:
                dev = val - base_median_k[ci]
                reason = f"时序异常 (偏离中位数 {dev:+.1f} K > ±{allowed_dev_k[ci]:.1f} K)"

            if reason is not None and pi != chosen_pi:
                rejected.append(
                    {
                        "pair_key": pass_records[pi]["pair_key"],
                        "overpass_utc": pass_records[pi]["overpass_utc"],
                        "bt_c": _r(val - KELVIN_TO_CELSIUS_OFFSET, 2),
                        "zenith_deg": _r(zen_mat[pi, ci], 2),
                        "reason": reason,
                    }
                )

        if chosen_pi >= 0 and np.isfinite(chosen_k):
            qf_v = int(qf_mat[chosen_pi, ci]) if qf_mat[chosen_pi, ci] >= 0 else None
            unc_p = _r(unc_mat[chosen_pi, ci], 2) if np.isfinite(unc_mat[chosen_pi, ci]) else None
            return {
                "status": "fallback" if rejected else "ok",
                "bt_k": _r(chosen_k, 2),
                "bt_c": _r(chosen_k - KELVIN_TO_CELSIUS_OFFSET, 2),
                "overpass_utc": pass_records[chosen_pi]["overpass_utc"],
                "pair_key": pass_records[chosen_pi]["pair_key"],
                "zenith_deg": _r(zen_mat[chosen_pi, ci], 2),
                "qf_value": qf_v,
                "qf_is_good": (qf_v == 0) if qf_v is not None else None,
                "uncert_pct": unc_p,
                "rejected": rejected,
            }
        return {
            "status": "all_anomalous" if rejected else "no_data",
            "bt_k": None,
            "bt_c": None,
            "overpass_utc": None,
            "pair_key": None,
            "zenith_deg": None,
            "qf_value": None,
            "qf_is_good": None,
            "uncert_pct": None,
            "rejected": rejected,
        }

    daily_records: list[dict[str, Any]] = []
    for di, d in enumerate(all_dates):
        daily_records.append(
            {
                "date": d,
                "pass_count": len(date_to_pass_idxs[d]),
                "center": _explain_cell_day(center_idx, di),
                "coldest_mean": _explain_cell_day(coldest_idx, di),
                "warmest_mean": _explain_cell_day(warmest_idx, di),
            }
        )

    # Compact grid cells list for 2D spatial heatmap rendering
    grid_cells: list[dict[str, Any]] = []
    for ci in range(n_cells):
        mk = mean_bt_k[ci]
        grid_cells.append(
            {
                "row": int(grid["inside_rows"][ci]),
                "col": int(grid["inside_cols"][ci]),
                "lat": _r(grid["cell_lat"][ci], 5),
                "lon": _r(grid["cell_lon"][ci], 5),
                "distance_km": _r(grid["cell_dist_km"][ci], 3),
                "mean_bt_c": _r(mk - KELVIN_TO_CELSIUS_OFFSET, 2) if np.isfinite(mk) else None,
                "valid_days": int(valid_counts[ci]),
                "excluded_days": int(excluded_days_all_anom[ci]),
                "is_center": (ci == center_idx),
                "is_coldest": (ci == coldest_idx),
                "is_warmest": (ci == warmest_idx),
            }
        )

    return {
        "center": _cell_summary(center_idx),
        "coldest_mean": _cell_summary(coldest_idx),
        "warmest_mean": _cell_summary(warmest_idx),
        "daily": daily_records,
        "grid_shape": list(grid["shape"]),
        "grid_spacing_km": grid["spacing_km"],
        "grid_cell_count": n_cells,
        "min_coverage_required_days": min_cov_required,
        "max_cell_valid_days": max_cov,
        "grid_cells": grid_cells,
        "outlier_stats": global_outlier_stats,
        "filter_params": {
            "min_bt_c": min_bt_c,
            "max_bt_c": max_bt_c,
            "filter_bad_qf": filter_bad_qf,
            "enable_temporal_filter": enable_temporal_filter,
            "mad_z_threshold": mad_z_threshold,
            "min_deviation_k": min_deviation_k,
            "min_days_for_mad": min_days_for_mad,
            "max_zenith": max_zenith,
        },
    }


def _map_patch_to_dense_grid(
    *, ds_obs: xr.Dataset, ds_geo: xr.Dataset, grid: dict[str, Any],
    target_lat: float, target_lon: float, window_radius_km: float,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Map one cached pass to the full 375 m grid using a spatial index."""
    from scipy.spatial import cKDTree

    geo_lat = np.asarray(ds_geo["latitude"].values, dtype=np.float64)
    geo_lon = np.asarray(ds_geo["longitude"].values, dtype=np.float64)
    zen = np.asarray(ds_geo["sensor_zenith"].values, dtype=np.float32)
    px_x, px_y = _compute_local_xy_km(geo_lat, geo_lon, target_lat, target_lon)
    grid_max_r = float(np.max(grid["cell_dist_km"])) if grid["n_cells"] else window_radius_km
    search_lim_km = max(window_radius_km, grid_max_r) + 2.0
    near = np.isfinite(geo_lat) & np.isfinite(geo_lon) & np.isfinite(zen)
    near &= (px_x * px_x + px_y * px_y) <= search_lim_km * search_lim_km
    rr, cc = np.where(near)
    raw = np.asarray(ds_obs["I05"].values)[rr, cc]
    bt = convert_i05_raw_to_kelvin(raw, ds_obs["I05_brightness_temperature_lut"], dict(ds_obs["I05"].attrs))
    good = np.isfinite(bt)
    rr, cc, bt = rr[good], cc[good], np.asarray(bt[good], dtype=np.float32)
    if not bt.size:
        n = grid["n_cells"]
        return np.full(n, np.nan, np.float32), np.full(n, np.nan, np.float32), np.full(n, -1, np.int16)

    src_xy = np.column_stack((px_x[rr, cc], px_y[rr, cc]))
    tree = cKDTree(src_xy)
    n_cells = grid["n_cells"]
    out_bt = np.full(n_cells, np.nan, dtype=np.float32)
    out_zen = np.full(n_cells, np.nan, dtype=np.float32)
    out_qf = np.full(n_cells, -1, dtype=np.int16)
    qf_flat = np.asarray(ds_obs["I05_quality_flags"].values)[rr, cc] if "I05_quality_flags" in ds_obs else None
    src_zen = zen[rr, cc]
    gx, gy = grid["cell_dx_km"], grid["cell_dy_km"]
    for i0 in range(0, n_cells, 50_000):
        i1 = min(n_cells, i0 + 50_000)
        d, j = tree.query(np.column_stack((gx[i0:i1], gy[i0:i1])), k=1, workers=-1)
        z = src_zen[j]
        tol = np.clip(0.55 / np.maximum(0.28, np.cos(np.radians(np.clip(z, 0.0, 75.0)))), 0.75, 1.5)
        ok = d <= tol
        out_bt[i0:i1][ok] = bt[j[ok]]
        out_zen[i0:i1][ok] = z[ok]
        if qf_flat is not None:
            out_qf[i0:i1][ok] = np.asarray(qf_flat[j[ok]], dtype=np.int16)
    return out_bt, out_zen, out_qf


def exact_extrema_from_cache(
    *, grid: dict[str, Any], all_dates: list[str], pass_records: list[dict[str, Any]],
    patch_cache: PatchCache, target_lat: float, target_lon: float, window_radius_km: float,
    min_bt_c: float, max_bt_c: float, filter_bad_qf: bool, enable_temporal_filter: bool,
    mad_z_threshold: float, min_deviation_k: float, min_days_for_mad: int,
    max_zenith: float | None, progress_cb: Callable[[dict[str, Any]], None] | None = None,
    include_grid_cells: bool = False,
    cache_load_lat: float | None = None,
    cache_load_lon: float | None = None,
    cache_load_radius_km: float | None = None,
) -> tuple[dict[str, Any], dict[str, Any], list[dict[str, Any]] | None]:
    """Recompute only the summary extrema on every native 375 m grid location."""
    n_dates, n_cells = len(all_dates), grid["n_cells"]
    bt_mat = np.full((len(pass_records), n_cells), np.nan, dtype=np.float32)
    zen_mat = np.full_like(bt_mat, np.nan)
    qf_mat = np.full(bt_mat.shape, -1, dtype=np.int16)
    load_lat = cache_load_lat if cache_load_lat is not None else target_lat
    load_lon = cache_load_lon if cache_load_lon is not None else target_lon
    load_rad = cache_load_radius_km if cache_load_radius_km is not None else window_radius_km
    for pi, rec in enumerate(pass_records):
        cached = patch_cache.load(
            satellite=rec["satellite"], source=rec["source_used"], pair_key=rec["pair_key"],
            target_lat=load_lat, target_lon=load_lon, window_radius_km=load_rad,
        )
        if cached is None:
            continue
        mapped = _map_patch_to_dense_grid(
            ds_obs=cached[0], ds_geo=cached[1], grid=grid,
            target_lat=target_lat, target_lon=target_lon, window_radius_km=window_radius_km,
        )
        bt_mat[pi], zen_mat[pi], qf_mat[pi] = mapped
        if progress_cb and ((pi + 1) % 5 == 0 or pi + 1 == len(pass_records)):
            progress_cb({
                "phase": "extrema",
                "message": f"正在扫描全范围 375 米像元：{pi + 1}/{len(pass_records)} 个夜间轨次（使用本地缓存）…",
                "completed_passes": pi + 1,
                "total_passes": len(pass_records),
            })

    date_to_pass_idxs = {d: [] for d in all_dates}
    for pi, rec in enumerate(pass_records):
        if rec["date"] in date_to_pass_idxs:
            date_to_pass_idxs[rec["date"]].append(pi)
    valid = np.isfinite(bt_mat) & (bt_mat >= min_bt_c + KELVIN_TO_CELSIUS_OFFSET) & (bt_mat <= max_bt_c + KELVIN_TO_CELSIUS_OFFSET)
    if filter_bad_qf:
        valid &= qf_mat <= 0
    if max_zenith is not None:
        valid &= ~np.isfinite(zen_mat) | (zen_mat < max_zenith)

    daily_med = np.full((n_dates, n_cells), np.nan, dtype=np.float32)
    for di, d in enumerate(all_dates):
        idx = date_to_pass_idxs[d]
        if idx:
            with np.errstate(invalid="ignore"):
                daily_med[di] = np.nanmedian(np.where(valid[idx], bt_mat[idx], np.nan), axis=0)
    base = np.nanmedian(daily_med, axis=0)
    with np.errstate(invalid="ignore"):
        mad = np.nanmedian(np.abs(daily_med - base[None, :]), axis=0)
    enough = np.sum(np.isfinite(daily_med), axis=0) >= min_days_for_mad
    allowed = np.maximum(mad_z_threshold * 1.4826 * mad, min_deviation_k)
    allowed[~enough] = np.inf
    selected = np.full((n_dates, n_cells), np.nan, dtype=np.float32)
    for di, d in enumerate(all_dates):
        idx = date_to_pass_idxs[d]
        if not idx:
            continue
        candidates = np.where(valid[idx], bt_mat[idx], np.nan)
        if enable_temporal_filter:
            candidates = np.where(np.abs(candidates - base[None, :]) <= allowed[None, :], candidates, np.nan)
        with np.errstate(all="ignore"):
            selected[di] = np.nanmin(candidates, axis=0)
    counts = np.sum(np.isfinite(selected), axis=0)
    with np.errstate(invalid="ignore"):
        means = np.nanmean(selected, axis=0)
    max_cov = int(np.max(counts)) if counts.size else 0
    eligible = np.flatnonzero((counts >= max(1, int(math.ceil(max_cov * 0.5)))) & np.isfinite(means))
    if not eligible.size:
        eligible = np.flatnonzero(np.isfinite(means))
    if not eligible.size:
        return {}, {}, [] if include_grid_cells else None
    result = []
    cold_idx = int(eligible[np.argmin(means[eligible])])
    warm_idx = int(eligible[np.argmax(means[eligible])])
    for ci in (cold_idx, warm_idx):
        mk = float(means[ci])
        daily_values = selected[:, ci]
        finite_daily = daily_values[np.isfinite(daily_values)]
        daily_details = []
        for di, d in enumerate(all_dates):
            idx = date_to_pass_idxs[d]
            values = np.where(valid[idx, ci], bt_mat[idx, ci], np.nan) if idx else np.empty(0)
            if idx and enable_temporal_filter:
                values = np.where(np.abs(values - base[ci]) <= allowed[ci], values, np.nan)
            if values.size and np.any(np.isfinite(values)):
                chosen_local = int(np.nanargmin(values))
                rec = pass_records[idx[chosen_local]]
                daily_details.append({
                    "date": d,
                    "status": "ok",
                    "bt_k": round(float(values[chosen_local]), 2),
                    "bt_c": round(float(values[chosen_local]) - KELVIN_TO_CELSIUS_OFFSET, 2),
                    "overpass_utc": rec.get("overpass_utc"),
                    "pair_key": rec.get("pair_key"),
                    "zenith_deg": None,
                    "qf_value": None,
                    "qf_is_good": None,
                    "rejected": [],
                })
            else:
                daily_details.append({"date": d, "status": "no_data", "bt_k": None, "bt_c": None, "rejected": []})
        result.append({
            "cell_index": ci, "lat": round(float(grid["cell_lat"][ci]), 5),
            "lon": round(float(grid["cell_lon"][ci]), 5),
            "distance_km": round(float(grid["cell_dist_km"][ci]), 3),
            "valid_days": int(counts[ci]), "total_days": n_dates,
            "mean_bt_k": round(mk, 2), "mean_bt_c": round(mk - KELVIN_TO_CELSIUS_OFFSET, 2),
            "min_daily_c": round(float(np.min(finite_daily)) - KELVIN_TO_CELSIUS_OFFSET, 2),
            "max_daily_c": round(float(np.max(finite_daily)) - KELVIN_TO_CELSIUS_OFFSET, 2),
            "std_bt_k": round(float(np.std(finite_daily)), 2),
            "exact_native_grid": True,
            "daily_details": daily_details,
        })
    full_cells = None
    if include_grid_cells:
        full_cells = []
        for ci in range(n_cells):
            mk = float(means[ci]) if np.isfinite(means[ci]) else None
            full_cells.append({
                "row": int(grid["inside_rows"][ci]),
                "col": int(grid["inside_cols"][ci]),
                "lat": round(float(grid["cell_lat"][ci]), 5),
                "lon": round(float(grid["cell_lon"][ci]), 5),
                "distance_km": round(float(grid["cell_dist_km"][ci]), 3),
                "mean_bt_c": round(mk - KELVIN_TO_CELSIUS_OFFSET, 2) if mk is not None else None,
                "valid_days": int(counts[ci]),
                "is_center": (grid["center_idx"] is not None and ci == grid["center_idx"]),
                "is_coldest": ci == cold_idx,
                "is_warmest": ci == warm_idx,
            })
    return result[0], result[1], full_cells


def run_multiday_query(
    *,
    data_dir: Path | str,
    lat: float,
    lon: float,
    start_date: str,
    end_date: str,
    satellite: str,
    mode: str = "auto",
    window_radius_km: float = 2.5,
    fetch_mode: str = "range",
    keep_files: bool = False,
    min_bt_c: float = -100.0,
    max_bt_c: float = 60.0,
    filter_bad_qf: bool = True,
    enable_temporal_filter: bool = True,
    mad_z_threshold: float = 3.5,
    min_deviation_k: float = 20.0,
    max_zenith: float | None = None,
    max_workers: int = 4,
    export_full_resolution: bool = False,
    grid_half_cells: int | None = None,
    clip_center_lat: float | None = None,
    clip_center_lon: float | None = None,
    clip_radius_km: float | None = None,
    cache_only: bool = False,
    progress_cb: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """Execute a full multi-day average query for a single VIIRS satellite."""
    import earthaccess

    sat_id = str(satellite).strip().lower()
    if sat_id not in SATELLITE_CONFIGS:
        raise VIIRSError(f"不支持的卫星标识：{satellite}")
    sat_cfg = SATELLITE_CONFIGS[sat_id]
    sat_label = sat_cfg["label"]
    sat_products_map: dict[str, dict[str, str]] = sat_cfg["products"]

    all_dates = _iter_dates_inclusive(start_date, end_date)
    n_days = len(all_dates)

    if mode == "nrt":
        source_order = ["nrt"] if "nrt" in sat_products_map else []
    elif mode == "archive":
        source_order = ["archive"]
    else:
        source_order = [s for s in ("archive", "nrt") if s in sat_products_map]

    if not source_order:
        raise NoGranulesError(
            f"{sat_label} 不支持 {mode} 模式（仅支持：{'/'.join(sat_products_map.keys())}）。"
        )

    effective_fetch_mode = (
        "download" if keep_files else (fetch_mode if fetch_mode in {"range", "download"} else "range")
    )
    data_dir_path = Path(data_dir)
    data_dir_path.mkdir(parents=True, exist_ok=True)
    patch_cache = PatchCache(data_dir_path / "patch_cache")
    cache_load_lat = clip_center_lat if clip_center_lat is not None else lat
    cache_load_lon = clip_center_lon if clip_center_lon is not None else lon
    cache_load_radius = clip_radius_km if clip_radius_km is not None else window_radius_km

    warnings: list[str] = []
    pairs_by_key: dict[str, GranulePair] = {}
    sources_used_set: set[str] = set()
    products_used: dict[str, str] = {}
    cached_entries_by_key: dict[str, dict[str, Any]] = {}
    auth = None

    if cache_only:
        if progress_cb:
            progress_cb(
                {
                    "phase": "search",
                    "message": f"正在从本地补丁缓存检索 {sat_label}（{start_date} ~ {end_date}）的夜间轨次…",
                    "completed_passes": 0,
                    "total_passes": 0,
                    "downloaded_mb": 0.0,
                }
            )
        entries = patch_cache.list_covering_entries(
            satellite=sat_id,
            sources=source_order,
            start_date=start_date,
            end_date=end_date,
            target_lat=cache_load_lat,
            target_lon=cache_load_lon,
            window_radius_km=cache_load_radius,
        )
        for e in entries:
            pk = e["pair_key"]
            src = e["source"]
            pairs_by_key[pk] = GranulePair(
                pair_key=pk,
                overpass_utc=e["overpass_utc"],
                l1b_granule=None,
                geo_granule=None,
                l1b_granule_id=pk,
                geo_granule_id=pk,
                satellite=sat_id,
                satellite_label=sat_label,
                source=src,
                products=dict(sat_products_map.get(src, {})),
            )
            cached_entries_by_key[pk] = e
            sources_used_set.add(src)
            if not products_used and src in sat_products_map:
                products_used = dict(sat_products_map[src])
        pairs = sorted(pairs_by_key.values(), key=lambda p: p.overpass_utc or p.pair_key)
        if not pairs:
            raise NoGranulesError(
                f"本地补丁缓存中未找到 {start_date} ~ {end_date} 覆盖该搜索范围的 {sat_label} 夜间轨次数据，未发起额外下载；请先重新执行原多日平均查询。"
            )
    else:
        if progress_cb:
            progress_cb(
                {
                    "phase": "search",
                    "message": f"正在向 NASA CMR 检索 {sat_label}（{start_date} ~ {end_date}）的全部夜间轨次…",
                    "completed_passes": 0,
                    "total_passes": 0,
                    "downloaded_mb": 0.0,
                }
            )

        auth = earthdata_login_noninteractive()
        temporal = (f"{start_date}T00:00:00Z", f"{end_date}T23:59:59Z")

        for src in source_order:
            products = sat_products_map[src]
            try:
                l1b_res = earthaccess.search_data(
                    short_name=products["l1b"],
                    point=(lon, lat),
                    temporal=temporal,
                    day_night_flag="night",
                )
                geo_res = earthaccess.search_data(
                    short_name=products["geo"],
                    point=(lon, lat),
                    temporal=temporal,
                    day_night_flag="night",
                )
            except Exception as exc:
                raise VIIRSError(f"查询 NASA CMR ({sat_label} / {src}) 失败：{exc}") from exc

            matched = pair_granules(
                l1b_res,
                geo_res,
                satellite=sat_id,
                satellite_label=sat_label,
                source=src,
                products=products,
            )
            added = 0
            for p in matched:
                if p.pair_key not in pairs_by_key:
                    pairs_by_key[p.pair_key] = p
                    added += 1
            if added > 0:
                sources_used_set.add(src)
                if not products_used:
                    products_used = dict(products)

            # In auto mode, only supplement with NRT if some requested dates aren't covered by archive
            if mode == "auto" and src == "archive":
                covered_days = {p.overpass_utc[:10] for p in pairs_by_key.values() if p.overpass_utc}
                missing_days = [d for d in all_dates if d not in covered_days]
                if not missing_days:
                    break

        pairs = sorted(pairs_by_key.values(), key=lambda p: p.overpass_utc or p.pair_key)
        if not pairs:
            raise NoGranulesError(
                f"在 {start_date} ~ {end_date}、坐标 ({lat:.4f}, {lon:.4f}) 未检索到 {sat_label} 的任何夜间配对数据。"
            )

    # Preserve 375 m detail for local windows while bounding broad-area grids.
    grid_spacing_km = max(GRID_SPACING_KM, window_radius_km / MAX_GRID_HALF_CELLS)
    if grid_half_cells is not None:
        grid_spacing_km = GRID_SPACING_KM
    grid = build_local_grid(
        lat,
        lon,
        window_radius_km=window_radius_km,
        spacing_km=grid_spacing_km,
        half_cells=grid_half_cells,
        clip_center_lat=clip_center_lat,
        clip_center_lon=clip_center_lon,
        clip_radius_km=clip_radius_km,
    )
    base_session = auth.get_session() if (not cache_only and auth is not None and effective_fetch_mode == "range") else None

    lock = threading.Lock()
    completed = 0
    total_dl = 0
    range_payload_bytes = 0
    range_failed_bytes = 0
    range_retry_bytes = 0
    full_file_bytes = 0
    total_full = 0
    total_reqs = 0
    fallback_passes = 0
    cleaned_files = 0
    cache_hits = 0
    cache_misses = 0
    created_cache_dirs: set[Path] = set()

    def _crop_patch_from_datasets(ds_obs_full: xr.Dataset, ds_geo_full: xr.Dataset) -> tuple[xr.Dataset, xr.Dataset]:
        from viirs_core import find_nearest_pixel
        geo_lat = np.asarray(ds_geo_full["latitude"].values, dtype=np.float64)
        geo_lon = np.asarray(ds_geo_full["longitude"].values, dtype=np.float64)
        r375, c375, _ = find_nearest_pixel(geo_lat, geo_lon, lat, lon)
        margin = max(35, int(math.ceil(window_radius_km / 0.30)) + 8)
        nrows, ncols = geo_lat.shape
        r0, r1 = max(0, r375 - margin), min(nrows, r375 + margin + 1)
        c0, c1 = max(0, c375 - margin), min(ncols, c375 + margin + 1)
        i05_da = ds_obs_full["I05"]
        obs_vars: dict[str, Any] = {
            "I05": (
                ("lines", "pixels"),
                np.asarray(i05_da.isel({i05_da.dims[0]: slice(r0, r1), i05_da.dims[1]: slice(c0, c1)}).values),
                dict(i05_da.attrs),
            ),
            "I05_brightness_temperature_lut": (
                ("lut",),
                np.asarray(ds_obs_full["I05_brightness_temperature_lut"].values, dtype=np.float32),
                dict(ds_obs_full["I05_brightness_temperature_lut"].attrs),
            ),
        }
        if "I05_quality_flags" in ds_obs_full:
            qf_da = ds_obs_full["I05_quality_flags"]
            obs_vars["I05_quality_flags"] = (
                ("lines", "pixels"),
                np.asarray(qf_da.isel({qf_da.dims[0]: slice(r0, r1), qf_da.dims[1]: slice(c0, c1)}).values),
                dict(qf_da.attrs),
            )
        if "I05_uncert_index" in ds_obs_full:
            unc_da = ds_obs_full["I05_uncert_index"]
            obs_vars["I05_uncert_index"] = (
                ("lines", "pixels"),
                np.asarray(unc_da.isel({unc_da.dims[0]: slice(r0, r1), unc_da.dims[1]: slice(c0, c1)}).values),
                dict(unc_da.attrs),
            )
        lat_da = ds_geo_full["latitude"]
        geo_sel = {lat_da.dims[0]: slice(r0, r1), lat_da.dims[1]: slice(c0, c1)}
        ds_geo_crop = xr.Dataset(
            {
                "latitude": (("lines", "pixels"), np.asarray(ds_geo_full["latitude"].isel(geo_sel).values)),
                "longitude": (("lines", "pixels"), np.asarray(ds_geo_full["longitude"].isel(geo_sel).values)),
                "sensor_zenith": (("lines", "pixels"), np.asarray(ds_geo_full["sensor_zenith"].isel(geo_sel).values)),
            }
        )
        return xr.Dataset(obs_vars), ds_geo_crop

    def _process_one(pair: GranulePair) -> dict[str, Any] | None:
        nonlocal total_dl, range_payload_bytes, range_failed_bytes, range_retry_bytes, full_file_bytes
        nonlocal total_full, total_reqs, fallback_passes, cleaned_files, cache_hits, cache_misses
        pass_date = (pair.overpass_utc or "")[:10]
        mapped: dict[str, Any] | None = None
        used_range = False
        pass_dl = 0
        pass_full = 0
        pass_reqs = 0
        failed_range_b = 0
        range_attempt_b = 0
        range_attempt_requests = 0
        range_attempt_retry_b = 0

        # Check local patch cache first (0 bytes downloaded!)
        entry_info = cached_entries_by_key.get(pair.pair_key)
        if entry_info is not None:
            cached = patch_cache.load_path(entry_info["path"])
        else:
            cached = patch_cache.load(
                satellite=pair.satellite,
                source=pair.source,
                pair_key=pair.pair_key,
                target_lat=lat,
                target_lon=lon,
                window_radius_km=window_radius_km,
            )
            if cached is None and (
                clip_center_lat is not None and clip_center_lon is not None and clip_radius_km is not None
            ):
                cached = patch_cache.load(
                    satellite=pair.satellite,
                    source=pair.source,
                    pair_key=pair.pair_key,
                    target_lat=clip_center_lat,
                    target_lon=clip_center_lon,
                    window_radius_km=clip_radius_km,
                )
        if cached is not None:
            ds_obs_c, ds_geo_c = cached
            mapped = map_patch_to_grid(
                ds_obs=ds_obs_c,
                ds_geo=ds_geo_c,
                grid=grid,
                target_lat=lat,
                target_lon=lon,
                window_radius_km=window_radius_km,
            )
            with lock:
                cache_hits += 1
            return {
                "date": pass_date,
                "pair_key": pair.pair_key,
                "overpass_utc": pair.overpass_utc,
                "satellite": pair.satellite,
                "satellite_label": pair.satellite_label,
                "source_used": pair.source,
                "l1b_granule_id": pair.l1b_granule_id,
                "geo_granule_id": pair.geo_granule_id,
                "cache_hit": True,
                "mapped": mapped,
            }

        if cache_only:
            with lock:
                warnings.append(f"{pair.pair_key} 不在本地补丁缓存中，已跳过（未下载）")
            return None

        with lock:
            cache_misses += 1

        if effective_fetch_mode == "range" and base_session is not None:
            try:
                l1b_links = pair.l1b_granule.data_links()
                geo_links = pair.geo_granule.data_links()
                if not (l1b_links and geo_links):
                    raise VIIRSError("缺少 HTTPS 下载链接")
                sess = clone_requests_session(base_session)
                ds_obs, ds_geo, tr = fetch_pass_patch_via_range(
                    session=sess,
                    l1b_url=l1b_links[0],
                    geo_url=geo_links[0],
                    target_lat=lat,
                    target_lon=lon,
                    window_radius_km=window_radius_km,
                )
                range_attempt_b = int(tr["bytes_downloaded"])
                range_attempt_requests = int(tr["num_requests"])
                range_attempt_retry_b = int(tr.get("range_retry_bytes", 0))
                try:
                    patch_cache.save(
                        satellite=pair.satellite,
                        source=pair.source,
                        pair_key=pair.pair_key,
                        target_lat=lat,
                        target_lon=lon,
                        window_radius_km=window_radius_km,
                        ds_obs=ds_obs,
                        ds_geo=ds_geo,
                    )
                except Exception:
                    pass
                mapped = map_patch_to_grid(
                    ds_obs=ds_obs,
                    ds_geo=ds_geo,
                    grid=grid,
                    target_lat=lat,
                    target_lon=lon,
                    window_radius_km=window_radius_km,
                )
                pass_dl = range_attempt_b
                pass_full = int(tr["full_size_bytes"])
                pass_reqs = range_attempt_requests
                used_range = True
            except Exception as exc:
                failed_traffic = get_range_traffic_stats(exc)
                failed_range_b = max(range_attempt_b, int(failed_traffic.get("bytes_downloaded", 0)))
                failed_range_requests = max(range_attempt_requests, int(failed_traffic.get("num_requests", 0)))
                failed_retry_b = max(range_attempt_retry_b, int(failed_traffic.get("retry_payload_bytes", 0)))
                pass_dl += failed_range_b
                pass_reqs += failed_range_requests
                with lock:
                    range_payload_bytes += failed_range_b
                    range_failed_bytes += failed_range_b
                    range_retry_bytes += failed_retry_b
                    fallback_passes += 1
                    warnings.append(f"{pair.pair_key} 分片失败，已回退整文件下载：{exc}")

        if not used_range:
            cache_dir = data_dir_path / pair.satellite / pair.source / pass_date
            cache_dir.mkdir(parents=True, exist_ok=True)
            with lock:
                created_cache_dirs.add(cache_dir)
            downloaded_files: list[Path] = []
            try:
                def _dl(gran: Any, gid: str) -> Path:
                    expected = cache_dir / gid
                    if gid and expected.is_file() and expected.stat().st_size > 0:
                        return expected
                    files = earthaccess.download([gran], local_path=str(cache_dir))
                    if not files:
                        raise VIIRSError(f"下载失败：{gid}")
                    fp = Path(files[0])
                    downloaded_files.append(fp)
                    return fp

                l1b_path = _dl(pair.l1b_granule, pair.l1b_granule_id)
                geo_path = _dl(pair.geo_granule, pair.geo_granule_id)
                pass_full = sum(fp.stat().st_size for fp in (l1b_path, geo_path) if fp.exists())
                pass_dl = sum(fp.stat().st_size for fp in downloaded_files if fp.exists())

                with (
                    open_nc_dataset(l1b_path) as nc_l1b,
                    open_nc_dataset(geo_path) as nc_geo,
                ):
                    ds_obs = _open_group_xr(nc_l1b, "observation_data", mask_and_scale=False)
                    ds_geo = _open_group_xr(nc_geo, "geolocation_data", mask_and_scale=True)
                    try:
                        ds_obs_crop, ds_geo_crop = _crop_patch_from_datasets(ds_obs, ds_geo)
                        patch_cache.save(
                            satellite=pair.satellite,
                            source=pair.source,
                            pair_key=pair.pair_key,
                            target_lat=lat,
                            target_lon=lon,
                            window_radius_km=window_radius_km,
                            ds_obs=ds_obs_crop,
                            ds_geo=ds_geo_crop,
                        )
                    except Exception:
                        pass
                    mapped = map_patch_to_grid(
                        ds_obs=ds_obs,
                        ds_geo=ds_geo,
                        grid=grid,
                        target_lat=lat,
                        target_lon=lon,
                        window_radius_km=window_radius_km,
                    )
            except Exception as exc:
                with lock:
                    total_dl += failed_range_b
                    total_reqs += pass_reqs
                    warnings.append(f"{pair.pair_key} 读取失败，已跳过：{exc}")
                return None
            finally:
                if not keep_files:
                    for fp in downloaded_files:
                        try:
                            if fp.exists():
                                fp.unlink()
                                with lock:
                                    cleaned_files += 1
                        except OSError:
                            pass

        with lock:
            total_dl += pass_dl
            total_full += pass_full
            total_reqs += pass_reqs
            if used_range:
                range_payload_bytes += pass_dl
                range_retry_bytes += range_attempt_retry_b
            else:
                full_file_bytes += max(0, pass_dl - failed_range_b)

        return {
            "date": pass_date,
            "pair_key": pair.pair_key,
            "overpass_utc": pair.overpass_utc,
            "satellite": pair.satellite,
            "satellite_label": pair.satellite_label,
            "source_used": pair.source,
            "l1b_granule_id": pair.l1b_granule_id,
            "geo_granule_id": pair.geo_granule_id,
            "cache_hit": False,
            "mapped": mapped,
        }

    total_passes = len(pairs)
    pass_records: list[dict[str, Any]] = []
    workers = max(1, min(int(max_workers), 4 if effective_fetch_mode == "range" else 2))

    if progress_cb:
        progress_cb(
            {
                "phase": "fetch",
                "message": f"共检索到 {total_passes} 个夜间轨次（覆盖 {n_days} 天），正在并行读取…",
                "completed_passes": 0,
                "total_passes": total_passes,
                "downloaded_mb": 0.0,
            }
        )

    with ThreadPoolExecutor(max_workers=workers) as ex:
        fut_map = {ex.submit(_process_one, p): p for p in pairs}
        for fut in as_completed(fut_map):
            rec = fut.result()
            with lock:
                completed += 1
                dl_mb = round(total_dl / (1024 * 1024), 2)
            if rec is not None:
                pass_records.append(rec)
            if progress_cb:
                with lock:
                    hits_now = cache_hits
                progress_cb(
                    {
                        "phase": "fetch",
                        "message": f"正在处理第 {completed} / {total_passes} 个夜间轨次（缓存命中 {hits_now} · 已下载 {dl_mb:.2f} MB）…",
                        "completed_passes": completed,
                        "total_passes": total_passes,
                        "cache_hits": hits_now,
                        "downloaded_mb": dl_mb,
                    }
                )

    if not keep_files:
        for cache_dir in created_cache_dirs:
            for d in (cache_dir, cache_dir.parent, cache_dir.parent.parent):
                try:
                    if d != data_dir_path and d.exists() and not any(d.iterdir()):
                        d.rmdir()
                except OSError:
                    pass

    pass_records.sort(key=lambda r: r["overpass_utc"] or r["pair_key"])

    if progress_cb:
        progress_cb(
            {
                "phase": "aggregate",
                "message": "正在执行双层异常值剔除与逐像元多日平均计算…",
                "completed_passes": total_passes,
                "total_passes": total_passes,
                "downloaded_mb": round(total_dl / (1024 * 1024), 2),
            }
        )

    agg = aggregate_multiday_grid(
        grid=grid,
        all_dates=all_dates,
        pass_records=pass_records,
        min_bt_c=min_bt_c,
        max_bt_c=max_bt_c,
        filter_bad_qf=filter_bad_qf,
        enable_temporal_filter=enable_temporal_filter,
        mad_z_threshold=mad_z_threshold,
        min_deviation_k=min_deviation_k,
        max_zenith=max_zenith,
    )

    if progress_cb:
        progress_cb({
            "phase": "extrema",
            "message": "正在用全范围 375 米像元计算多日平均极值（读取本地缓存，不重复下载）…",
            "completed_passes": total_passes,
            "total_passes": total_passes,
            "downloaded_mb": round(total_dl / (1024 * 1024), 2),
        })
    exact_grid = (
        grid
        if grid_half_cells is not None
        else build_local_grid(
            lat,
            lon,
            window_radius_km=window_radius_km,
            spacing_km=GRID_SPACING_KM,
            clip_center_lat=clip_center_lat,
            clip_center_lon=clip_center_lon,
            clip_radius_km=clip_radius_km,
        )
    )
    exact_cold, exact_warm, exact_cells = exact_extrema_from_cache(
        grid=exact_grid, all_dates=all_dates, pass_records=pass_records,
        patch_cache=patch_cache, target_lat=lat, target_lon=lon,
        window_radius_km=window_radius_km, min_bt_c=min_bt_c, max_bt_c=max_bt_c,
        filter_bad_qf=filter_bad_qf, enable_temporal_filter=enable_temporal_filter,
        mad_z_threshold=mad_z_threshold, min_deviation_k=min_deviation_k,
        min_days_for_mad=4, max_zenith=max_zenith,
        progress_cb=progress_cb,
        include_grid_cells=export_full_resolution,
        cache_load_lat=cache_load_lat,
        cache_load_lon=cache_load_lon,
        cache_load_radius_km=cache_load_radius,
    )
    if exact_cold:
        agg["coldest_mean"] = exact_cold
        agg["warmest_mean"] = exact_warm
        for di, daily in enumerate(agg["daily"]):
            daily["coldest_mean"] = exact_cold["daily_details"][di]
            daily["warmest_mean"] = exact_warm["daily_details"][di]
        agg["coldest_mean"].pop("daily_details", None)
        agg["warmest_mean"].pop("daily_details", None)
        agg["extrema_grid_spacing_km"] = GRID_SPACING_KM
        agg["extrema_grid_cell_count"] = exact_grid["n_cells"]
        if export_full_resolution and exact_cells is not None:
            agg["grid_shape"] = list(exact_grid["shape"])
            agg["grid_spacing_km"] = GRID_SPACING_KM
            agg["grid_cell_count"] = len(exact_cells)
            agg["grid_cells"] = exact_cells
    else:
        raise VIIRSError("未能从本地缓存完成全范围 375 米像元极值计算，请重新执行查询。")

    source_used = "+".join(sorted(sources_used_set)) if sources_used_set else "unknown"
    saved_pct = round((1.0 - total_dl / total_full) * 100.0, 2) if total_full > 0 else 0.0

    center_c = (agg["center"] or {}).get("mean_bt_c")
    center_days = (agg["center"] or {}).get("valid_days", 0)
    cold_c = (agg["coldest_mean"] or {}).get("mean_bt_c")
    warm_c = (agg["warmest_mean"] or {}).get("mean_bt_c")
    summary_parts = [
        f"{sat_label} {start_date} ~ {end_date}（共 {n_days} 天 / {len(pass_records)} 个夜间轨次）"
    ]
    if center_c is not None:
        summary_parts.append(f"中心像元均温 {center_c:.2f}°C（有效 {center_days} 天）")
    if cold_c is not None and warm_c is not None:
        summary_parts.append(f"窗口平均最低 {cold_c:.2f}°C / 最高 {warm_c:.2f}°C")
    summary_message = "；".join(summary_parts) + "。"

    return {
        "query_type": "multiday",
        "status": "multiday_ok" if agg["center"] and agg["center"]["mean_bt_c"] is not None else "multiday_partial",
        "summary_message": summary_message,
        "query": {
            "lat": lat,
            "lon": lon,
            "start_date": start_date,
            "end_date": end_date,
            "date": f"{start_date}~{end_date}",
            "total_days": n_days,
            "satellite": sat_id,
            "satellites": [sat_id],
            "mode": mode,
            "max_zenith": max_zenith,
            "keep_files": keep_files,
            "fetch_mode": effective_fetch_mode,
            "window_radius_km": window_radius_km,
            "grid_half_cells": grid_half_cells,
            "clip_center_lat": clip_center_lat,
            "clip_center_lon": clip_center_lon,
            "clip_radius_km": clip_radius_km,
            "cache_only": cache_only,
            "min_bt_c": min_bt_c,
            "max_bt_c": max_bt_c,
            "filter_bad_qf": filter_bad_qf,
            "enable_temporal_filter": enable_temporal_filter,
            "mad_z_threshold": mad_z_threshold,
            "min_deviation_k": min_deviation_k,
        },
        "satellite": sat_id,
        "satellite_label": sat_label,
        "satellites_used": [sat_id],
        "source_used": source_used,
        "products_used": products_used,
        "pass_count": len(pass_records),
        "recommended": (
            {
                "center_bt_c": agg["center"]["mean_bt_c"],
                "center_bt_k": agg["center"]["mean_bt_k"],
            }
            if agg["center"]
            else None
        ),
        **agg,
        "traffic": {
            "fetch_mode": effective_fetch_mode,
            "bytes_downloaded": total_dl,
            "downloaded_mb": round(total_dl / (1024 * 1024), 2),
            "range_payload_bytes": range_payload_bytes,
            "range_failed_bytes": range_failed_bytes,
            "range_retry_bytes": range_retry_bytes,
            "full_file_download_bytes": full_file_bytes,
            "full_size_bytes": total_full,
            "full_size_mb": round(total_full / (1024 * 1024), 2),
            "saved_pct": saved_pct,
            "num_requests": total_reqs,
            "range_request_attempts": total_reqs,
            "fallback_passes": fallback_passes,
            "cache_hits": cache_hits,
            "cache_misses": cache_misses,
            **patch_cache.stats(),
        },
        "files_kept": keep_files,
        "cleaned_files_count": cleaned_files,
        "warnings": warnings,
        "queried_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
