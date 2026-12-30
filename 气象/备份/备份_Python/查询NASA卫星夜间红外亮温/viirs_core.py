"""Core multi-satellite VIIRS nighttime Band I5 (375m) brightness temperature engine.

Supports:
- NOAA-20 / VIIRS (VJ102IMG / VJ103IMG + _NRT)
- NOAA-21 / VIIRS (VJ202IMG / VJ203IMG + _NRT)
- Suomi NPP / VIIRS (VNP02IMG / VNP03IMG archive only)

Handles:
- Non-interactive NASA Earthdata login (env / .env / netrc).
- Automatic NRT vs Archive product selection and CMR search with day_night_flag="night".
- Pairing L1B + GEO 6-minute granules by overpass timestamp per satellite.
- Windows non-ASCII path safe NetCDF-4 opening via netCDF4 memory buffer fallback.
- Raw Band I5 uint16 LUT conversion to Kelvin and Celsius (mask_and_scale=False).
- Haversine nearest-pixel matching, configurable window statistics (min/max/median/std),
  and optimal pass ranking by sensor_zenith and latest overpass time.
"""

from __future__ import annotations

import math
import os
import re
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date as date_type
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator

import netCDF4 as nc
import numpy as np
import xarray as xr

KELVIN_TO_CELSIUS_OFFSET = 273.15
EARTH_RADIUS_KM = 6371.0088

DEFAULT_SATELLITE = "noaa20"

SATELLITE_CONFIGS: dict[str, dict[str, Any]] = {
    "noaa20": {
        "id": "noaa20",
        "label": "NOAA-20",
        "full_label": "NOAA-20 / VIIRS",
        "products": {
            "nrt": {
                "l1b": "VJ102IMG_NRT",
                "geo": "VJ103IMG_NRT",
            },
            "archive": {
                "l1b": "VJ102IMG",
                "geo": "VJ103IMG",
            },
        },
    },
    "noaa21": {
        "id": "noaa21",
        "label": "NOAA-21",
        "full_label": "NOAA-21 / VIIRS",
        "products": {
            "nrt": {
                "l1b": "VJ202IMG_NRT",
                "geo": "VJ203IMG_NRT",
            },
            "archive": {
                "l1b": "VJ202IMG",
                "geo": "VJ203IMG",
            },
        },
    },
    "snpp": {
        "id": "snpp",
        "label": "Suomi NPP",
        "full_label": "Suomi NPP / VIIRS",
        "products": {
            "archive": {
                "l1b": "VNP02IMG",
                "geo": "VNP03IMG",
            },
        },
    },
}

VALID_SATELLITE_IDS = tuple(SATELLITE_CONFIGS.keys())
PRODUCT_SETS: dict[str, dict[str, str]] = SATELLITE_CONFIGS["noaa20"]["products"]

DEFAULT_I05_QUALITY_FLAGS: dict[int, str] = {
    1: "Substitute_Cal",
    2: "Out_of_Range",
    4: "Saturation",
    8: "Temp_not_Nominal",
    256: "Bowtie_Deleted",
    512: "Missing_EV",
    1024: "Cal_Fail",
    2048: "Dead_Detector",
    4096: "Noisy_Detector",
}


# -------------------- Exceptions --------------------


class VIIRSError(Exception):
    """Base error for VIIRS query operations."""


class EarthdataAuthError(VIIRSError):
    """Raised when NASA Earthdata credentials are missing or invalid."""


class NoGranulesError(VIIRSError):
    """Raised when no paired nighttime granules match the query."""


# -------------------- Data Structures --------------------


@dataclass
class GranulePair:
    """Matched pair of 6-minute granules for a single overpass."""

    pair_key: str
    overpass_utc: str
    l1b_granule: Any
    geo_granule: Any
    l1b_granule_id: str
    geo_granule_id: str
    satellite: str = DEFAULT_SATELLITE
    satellite_label: str = "NOAA-20"
    source: str = "archive"
    products: dict[str, str] | None = None


# -------------------- Auth Helpers --------------------


def check_credentials_status() -> dict[str, Any]:
    """Check whether NASA Earthdata credentials are configured without exposing secrets."""
    user = os.getenv("EARTHDATA_USERNAME", "").strip()
    pwd = os.getenv("EARTHDATA_PASSWORD", "").strip()
    if user and pwd:
        return {"configured": True, "source": "environment/.env"}

    home = Path.home()
    for fname in (".netrc", "_netrc"):
        netrc_path = home / fname
        if netrc_path.is_file():
            try:
                content = netrc_path.read_text(encoding="utf-8", errors="ignore")
                if "urs.earthdata.nasa.gov" in content:
                    return {"configured": True, "source": f"~/{fname}"}
            except OSError:
                pass
    return {"configured": False, "source": "none"}


def earthdata_login_noninteractive() -> Any:
    """Authenticate with NASA Earthdata without interactive terminal prompts."""
    import earthaccess

    user = os.getenv("EARTHDATA_USERNAME", "").strip()
    pwd = os.getenv("EARTHDATA_PASSWORD", "").strip()

    try:
        if user and pwd:
            auth = earthaccess.login(strategy="environment")
            if getattr(auth, "authenticated", False):
                return auth

        cred_status = check_credentials_status()
        if cred_status["configured"] and cred_status["source"].startswith("~/"):
            auth = earthaccess.login(strategy="netrc")
            if getattr(auth, "authenticated", False):
                return auth
    except Exception as exc:
        raise EarthdataAuthError(
            f"NASA Earthdata 登录失败，请检查凭据是否正确或网络是否连通：{exc}"
        ) from exc

    raise EarthdataAuthError(
        "未检测到 NASA Earthdata 凭据。请在项目目录 .env 文件中设置 "
        "EARTHDATA_USERNAME / EARTHDATA_PASSWORD，或配置 ~/.netrc（Windows 为 %USERPROFILE%\\_netrc）。"
    )


# -------------------- NetCDF-4 Helpers --------------------


@contextmanager
def open_nc_dataset(path: Path) -> Iterator[nc.Dataset]:
    """Open a NetCDF-4 file safely, including Windows paths with non-ASCII characters."""
    path = Path(path)
    path_str = str(path)
    ds: nc.Dataset | None = None
    try:
        if path_str.isascii():
            ds = nc.Dataset(path_str, "r")
        else:
            # libnetcdf/libhdf5 on Windows fails on UTF-8/Chinese paths;
            # memory= buffer is thread-safe and avoids global os.chdir().
            ds = nc.Dataset(path.name, mode="r", memory=path.read_bytes())
        yield ds
    except OSError as exc:
        if ds is None and path.is_file():
            ds = nc.Dataset(path.name, mode="r", memory=path.read_bytes())
            yield ds
        else:
            raise exc
    finally:
        if ds is not None:
            try:
                if ds.isopen():
                    ds.close()
            except Exception:
                pass


def _open_group_xr(nc_root: nc.Dataset, group_path: str, mask_and_scale: bool) -> xr.Dataset:
    """Open a nested NetCDF-4 group as an xarray Dataset."""
    grp = nc_root
    for part in group_path.strip("/").split("/"):
        if not part:
            continue
        grp = grp.groups[part]
    store = xr.backends.NetCDF4DataStore(grp)
    return xr.open_dataset(store, mask_and_scale=mask_and_scale, decode_times=False)


# -------------------- Geometry & LUT Helpers --------------------


def haversine_km(
    lat1_deg: np.ndarray | float,
    lon1_deg: np.ndarray | float,
    lat2_deg: float,
    lon2_deg: float,
) -> np.ndarray:
    """Vectorized spherical great-circle distance in kilometers."""
    lat1 = np.radians(lat1_deg)
    lon1 = np.radians(lon1_deg)
    lat2 = np.radians(lat2_deg)
    lon2 = np.radians(lon2_deg)
    dlat = lat1 - lat2
    dlon = lon1 - lon2
    a = np.sin(dlat / 2.0) ** 2 + np.cos(lat1) * np.cos(lat2) * np.sin(dlon / 2.0) ** 2
    a = np.clip(a, 0.0, 1.0)
    return 2.0 * EARTH_RADIUS_KM * np.arcsin(np.sqrt(a))


def find_nearest_pixel(
    lat_arr: np.ndarray,
    lon_arr: np.ndarray,
    target_lat: float,
    target_lon: float,
) -> tuple[int, int, float]:
    """Find (row, col, distance_km) of the nearest valid pixel to (target_lat, target_lon)."""
    lat_f = np.asarray(lat_arr, dtype=np.float64)
    lon_f = np.asarray(lon_arr, dtype=np.float64)
    valid = (
        np.isfinite(lat_f)
        & np.isfinite(lon_f)
        & (lat_f >= -90.0)
        & (lat_f <= 90.0)
        & (lon_f >= -180.0)
        & (lon_f <= 180.0)
    )
    if not np.any(valid):
        raise VIIRSError("地理定位数据中无有效经纬度像元。")

    dist = np.full(lat_f.shape, np.inf, dtype=np.float64)
    dist[valid] = haversine_km(lat_f[valid], lon_f[valid], target_lat, target_lon)
    flat_idx = int(np.argmin(dist))
    row, col = np.unravel_index(flat_idx, dist.shape)
    return int(row), int(col), float(dist[row, col])


def convert_i05_raw_to_kelvin(
    raw_i05: np.ndarray,
    lut_da: xr.DataArray,
    i05_attrs: dict[str, Any] | None = None,
) -> np.ndarray:
    """Convert raw Band I5 DN indices to brightness temperature (Kelvin) via LUT.

    Assumes raw_i05 was loaded with mask_and_scale=False so integer LUT indices are preserved.
    """
    attrs = i05_attrs or {}
    raw = np.asarray(raw_i05)
    lut = np.asarray(lut_da.values, dtype=np.float64)
    lut_attrs = dict(getattr(lut_da, "attrs", {}) or {})

    # Determine valid LUT entries
    lut_valid = np.isfinite(lut)
    lut_fill = lut_attrs.get("_FillValue")
    if lut_fill is not None:
        lut_valid &= lut != float(np.asarray(lut_fill).item())
    if "valid_min" in lut_attrs:
        lut_valid &= lut >= float(np.asarray(lut_attrs["valid_min"]).item())
    if "valid_max" in lut_attrs:
        lut_valid &= lut <= float(np.asarray(lut_attrs["valid_max"]).item())

    out = np.full(raw.shape, np.nan, dtype=np.float64)

    if np.issubdtype(raw.dtype, np.floating):
        finite = np.isfinite(raw)
        idx_arr = np.zeros(raw.shape, dtype=np.int64)
        idx_arr[finite] = np.rint(raw[finite]).astype(np.int64)
        valid_idx = finite
    else:
        idx_arr = raw.astype(np.int64)
        valid_idx = np.ones(raw.shape, dtype=bool)

    valid_idx &= (idx_arr >= 0) & (idx_arr < lut.shape[0])

    i05_fill = attrs.get("_FillValue")
    if i05_fill is not None:
        valid_idx &= idx_arr != int(np.asarray(i05_fill).item())

    if "valid_min" in attrs:
        valid_idx &= idx_arr >= int(np.asarray(attrs["valid_min"]).item())
    if "valid_max" in attrs:
        valid_idx &= idx_arr <= int(np.asarray(attrs["valid_max"]).item())

    flag_vals = attrs.get("flag_values")
    if flag_vals is not None:
        for fv in np.atleast_1d(flag_vals):
            valid_idx &= idx_arr != int(fv)

    if np.any(valid_idx):
        chosen = idx_arr[valid_idx]
        temps = lut[chosen]
        temps_ok = lut_valid[chosen]
        out_slice = np.where(temps_ok, temps, np.nan)
        out[valid_idx] = out_slice

    return out


def _decode_attr_text(val: Any) -> str:
    if isinstance(val, (bytes, np.bytes_)):
        return val.decode("utf-8", errors="ignore")
    if isinstance(val, np.ndarray) and val.size == 1:
        return _decode_attr_text(val.item())
    return str(val)


def _extract_i05_quality_flag_map(attrs: dict[str, Any] | None) -> dict[int, str]:
    """Parse bitmask -> meaning mapping from I05_quality_flags attributes."""
    if not attrs:
        return dict(DEFAULT_I05_QUALITY_FLAGS)
    masks = attrs.get("flag_masks")
    meanings = attrs.get("flag_meanings")
    if masks is not None and meanings is not None:
        mask_list = [int(x) for x in np.atleast_1d(masks).tolist()]
        meaning_text = _decode_attr_text(meanings)
        meaning_list = meaning_text.replace(",", " ").split()
        if len(mask_list) == len(meaning_list) and mask_list:
            return dict(zip(mask_list, meaning_list))
    return dict(DEFAULT_I05_QUALITY_FLAGS)


def decode_i05_quality_flags(
    raw_value: Any,
    attrs: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Decode a single I05_quality_flags uint16 value into status and active flag names."""
    if raw_value is None:
        return {"value": None, "is_good": None, "flags": []}
    arr = np.asarray(raw_value)
    if np.issubdtype(arr.dtype, np.floating):
        if not np.isfinite(arr.item()):
            return {"value": None, "is_good": None, "flags": []}
        val = int(np.rint(arr.item()))
    else:
        val = int(arr.item())

    fill_val = (attrs or {}).get("_FillValue")
    if fill_val is not None and val == int(np.asarray(fill_val).item()):
        return {"value": val, "is_good": None, "flags": ["FillValue"]}

    flag_map = _extract_i05_quality_flag_map(attrs)
    active_flags = [name for mask, name in sorted(flag_map.items()) if (val & mask) != 0]
    if val != 0 and not active_flags:
        active_flags = [f"Unknown_Flag_{val}"]
    return {
        "value": val,
        "is_good": (val == 0),
        "flags": active_flags,
    }


def decode_i05_uncertainty_pct(
    raw_value: Any,
    attrs: dict[str, Any] | None = None,
) -> tuple[int | None, float | None]:
    """Decode I05_uncert_index using official VIIRS conversion: 1.0 + scale_factor * index^2 (%)."""
    if raw_value is None:
        return None, None
    arr = np.asarray(raw_value)
    if np.issubdtype(arr.dtype, np.floating):
        if not np.isfinite(arr.item()):
            return None, None
        idx = int(np.rint(arr.item()))
    else:
        idx = int(arr.item())

    a = attrs or {}
    fill_val = a.get("_FillValue", -1)
    if fill_val is not None and idx == int(np.asarray(fill_val).item()):
        return None, None
    if "valid_min" in a and idx < int(np.asarray(a["valid_min"]).item()):
        return None, None
    if "valid_max" in a and idx > int(np.asarray(a["valid_max"]).item()):
        return None, None

    scale_raw = a.get("scale_factor", 0.006138)
    scale = float(np.asarray(scale_raw).item())
    pct = 1.0 + scale * (idx ** 2)
    return idx, round(pct, 2)


# -------------------- Core Analysis (Testable with Mock Datasets) --------------------


def analyze_pass_datasets(
    *,
    ds_obs: xr.Dataset,
    ds_geo: xr.Dataset,
    target_lat: float,
    target_lon: float,
    pair_key: str,
    overpass_utc: str,
    l1b_granule_id: str = "",
    geo_granule_id: str = "",
    window_radius_km: float = 2.5,
    satellite: str = DEFAULT_SATELLITE,
    satellite_label: str = "NOAA-20",
) -> dict[str, Any]:
    """Analyze a single paired pass from xarray Datasets (network-free, unit-testable)."""
    # 1. Nearest pixel in VJ103IMG (375m)
    geo_lat = np.asarray(ds_geo["latitude"].values, dtype=np.float64)
    geo_lon = np.asarray(ds_geo["longitude"].values, dtype=np.float64)
    zenith_arr = np.asarray(ds_geo["sensor_zenith"].values, dtype=np.float64)

    r375, c375, geo_dist_km = find_nearest_pixel(geo_lat, geo_lon, target_lat, target_lon)
    pixel_lat = float(geo_lat[r375, c375])
    pixel_lon = float(geo_lon[r375, c375])
    raw_zen = zenith_arr[r375, c375]
    sensor_zenith_deg = float(raw_zen) if np.isfinite(raw_zen) else None

    # Crop around nearest pixel BEFORE LUT conversion to stay fast and low-memory.
    # At 375m nadir, 1 km is ~2.7 pixels; add generous margin for swath-edge bow-tie stretch.
    margin = max(35, int(np.ceil(window_radius_km / 0.30)) + 8)
    nrows, ncols = geo_lat.shape
    r0, r1 = max(0, r375 - margin), min(nrows, r375 + margin + 1)
    c0, c1 = max(0, c375 - margin), min(ncols, c375 + margin + 1)

    i05_da = ds_obs["I05"]
    lut_da = ds_obs["I05_brightness_temperature_lut"]
    patch_sel = {i05_da.dims[0]: slice(r0, r1), i05_da.dims[1]: slice(c0, c1)}
    i05_patch_raw = np.asarray(i05_da.isel(patch_sel).values)
    bt_patch_k = convert_i05_raw_to_kelvin(i05_patch_raw, lut_da, dict(i05_da.attrs))

    qf_patch_raw = None
    qf_attrs: dict[str, Any] = {}
    if "I05_quality_flags" in ds_obs:
        qf_da = ds_obs["I05_quality_flags"]
        qf_attrs = dict(qf_da.attrs)
        qf_patch_raw = np.asarray(qf_da.isel(
            {qf_da.dims[0]: slice(r0, r1), qf_da.dims[1]: slice(c0, c1)}
        ).values)

    unc_patch_raw = None
    unc_attrs: dict[str, Any] = {}
    if "I05_uncert_index" in ds_obs:
        unc_da = ds_obs["I05_uncert_index"]
        unc_attrs = dict(unc_da.attrs)
        unc_patch_raw = np.asarray(unc_da.isel(
            {unc_da.dims[0]: slice(r0, r1), unc_da.dims[1]: slice(c0, c1)}
        ).values)

    lr = r375 - r0
    lc = c375 - c0
    center_raw_val = i05_patch_raw[lr, lc]
    center_raw_index = (
        int(center_raw_val)
        if not np.issubdtype(np.asarray(center_raw_val).dtype, np.floating)
        else (int(np.rint(center_raw_val)) if np.isfinite(center_raw_val) else None)
    )
    center_bt_k_val = float(bt_patch_k[lr, lc]) if np.isfinite(bt_patch_k[lr, lc]) else None
    center_bt_c_val = (
        center_bt_k_val - KELVIN_TO_CELSIUS_OFFSET if center_bt_k_val is not None else None
    )
    center_qf = decode_i05_quality_flags(
        qf_patch_raw[lr, lc] if qf_patch_raw is not None else None, qf_attrs
    )
    center_unc_idx, center_unc_pct = decode_i05_uncertainty_pct(
        unc_patch_raw[lr, lc] if unc_patch_raw is not None else None, unc_attrs
    )

    # Window statistics (default radius 2.5 km => ~5 km diameter window)
    lat_patch = geo_lat[r0:r1, c0:c1]
    lon_patch = geo_lon[r0:r1, c0:c1]
    patch_valid_geo = (
        np.isfinite(lat_patch)
        & np.isfinite(lon_patch)
        & (lat_patch >= -90.0)
        & (lat_patch <= 90.0)
        & (lon_patch >= -180.0)
        & (lon_patch <= 180.0)
    )
    patch_dist = np.full(lat_patch.shape, np.inf, dtype=np.float64)
    patch_dist[patch_valid_geo] = haversine_km(
        lat_patch[patch_valid_geo], lon_patch[patch_valid_geo], pixel_lat, pixel_lon
    )
    in_window = (patch_dist <= window_radius_km) & np.isfinite(bt_patch_k)
    win_rows, win_cols = np.where(in_window)
    window_vals_k = bt_patch_k[win_rows, win_cols]

    win_min_lat = win_min_lon = win_min_dist_km = win_min_zen_deg = None
    win_min_raw_index = None
    win_min_qf: dict[str, Any] = {"value": None, "is_good": None, "flags": []}
    win_min_unc_idx = win_min_unc_pct = None
    win_max_lat = win_max_lon = win_max_dist_km = win_max_zen_deg = None
    win_max_raw_index = None
    win_max_qf: dict[str, Any] = {"value": None, "is_good": None, "flags": []}
    win_max_unc_idx = win_max_unc_pct = None
    win_bad_qf_count: int | None = None

    if window_vals_k.size > 0:
        min_pos = int(np.argmin(window_vals_k))
        min_lr = int(win_rows[min_pos])
        min_lc = int(win_cols[min_pos])
        min_abs_r = r0 + min_lr
        min_abs_c = c0 + min_lc

        max_pos = int(np.argmax(window_vals_k))
        max_lr = int(win_rows[max_pos])
        max_lc = int(win_cols[max_pos])
        max_abs_r = r0 + max_lr
        max_abs_c = c0 + max_lc

        win_min_k = float(window_vals_k[min_pos])
        win_max_k = float(window_vals_k[max_pos])
        win_med_k = float(np.median(window_vals_k))
        win_std_k = float(np.std(window_vals_k))
        win_min_c = win_min_k - KELVIN_TO_CELSIUS_OFFSET
        win_max_c = win_max_k - KELVIN_TO_CELSIUS_OFFSET
        win_med_c = win_med_k - KELVIN_TO_CELSIUS_OFFSET
        center_minus_median_k = (
            center_bt_k_val - win_med_k if center_bt_k_val is not None else None
        )

        win_min_lat = float(lat_patch[min_lr, min_lc])
        win_min_lon = float(lon_patch[min_lr, min_lc])
        win_min_dist_km = float(haversine_km(win_min_lat, win_min_lon, target_lat, target_lon))
        raw_min_zen = zenith_arr[min_abs_r, min_abs_c]
        win_min_zen_deg = float(raw_min_zen) if np.isfinite(raw_min_zen) else None
        raw_min_i05 = i05_patch_raw[min_lr, min_lc]
        win_min_raw_index = (
            int(raw_min_i05)
            if not np.issubdtype(np.asarray(raw_min_i05).dtype, np.floating)
            else (int(np.rint(raw_min_i05)) if np.isfinite(raw_min_i05) else None)
        )
        win_min_qf = decode_i05_quality_flags(
            qf_patch_raw[min_lr, min_lc] if qf_patch_raw is not None else None, qf_attrs
        )
        win_min_unc_idx, win_min_unc_pct = decode_i05_uncertainty_pct(
            unc_patch_raw[min_lr, min_lc] if unc_patch_raw is not None else None, unc_attrs
        )

        win_max_lat = float(lat_patch[max_lr, max_lc])
        win_max_lon = float(lon_patch[max_lr, max_lc])
        win_max_dist_km = float(haversine_km(win_max_lat, win_max_lon, target_lat, target_lon))
        raw_max_zen = zenith_arr[max_abs_r, max_abs_c]
        win_max_zen_deg = float(raw_max_zen) if np.isfinite(raw_max_zen) else None
        raw_max_i05 = i05_patch_raw[max_lr, max_lc]
        win_max_raw_index = (
            int(raw_max_i05)
            if not np.issubdtype(np.asarray(raw_max_i05).dtype, np.floating)
            else (int(np.rint(raw_max_i05)) if np.isfinite(raw_max_i05) else None)
        )
        win_max_qf = decode_i05_quality_flags(
            qf_patch_raw[max_lr, max_lc] if qf_patch_raw is not None else None, qf_attrs
        )
        win_max_unc_idx, win_max_unc_pct = decode_i05_uncertainty_pct(
            unc_patch_raw[max_lr, max_lc] if unc_patch_raw is not None else None, unc_attrs
        )

        if qf_patch_raw is not None:
            win_qf_vals = qf_patch_raw[win_rows, win_cols]
            win_bad_qf_count = int(np.sum(np.asarray(win_qf_vals) != 0))
    else:
        win_min_k = win_max_k = win_med_k = win_std_k = None
        win_min_c = win_max_c = win_med_c = center_minus_median_k = None

    def _r(val: float | None, ndigits: int = 2) -> float | None:
        return round(val, ndigits) if val is not None and np.isfinite(val) else None

    return {
        "satellite": satellite,
        "satellite_label": satellite_label,
        "pair_key": pair_key,
        "overpass_utc": overpass_utc,
        "l1b_granule_id": l1b_granule_id,
        "geo_granule_id": geo_granule_id,
        "pixel_lat": _r(pixel_lat, 5),
        "pixel_lon": _r(pixel_lon, 5),
        "geo_distance_km": _r(geo_dist_km, 3),
        "sensor_zenith_deg": _r(sensor_zenith_deg, 2),
        "center_raw_index": center_raw_index,
        "center_bt_k": _r(center_bt_k_val, 2),
        "center_bt_c": _r(center_bt_c_val, 2),
        "center_qf_value": center_qf["value"],
        "center_qf_is_good": center_qf["is_good"],
        "center_qf_flags": center_qf["flags"],
        "center_uncert_index": center_unc_idx,
        "center_uncert_pct": center_unc_pct,
        "window_radius_km": window_radius_km,
        "window_pixel_count": int(window_vals_k.size),
        "window_bad_qf_count": win_bad_qf_count,
        "window_min_k": _r(win_min_k, 2),
        "window_min_c": _r(win_min_c, 2),
        "window_min_lat": _r(win_min_lat, 5),
        "window_min_lon": _r(win_min_lon, 5),
        "window_min_distance_km": _r(win_min_dist_km, 3),
        "window_min_sensor_zenith_deg": _r(win_min_zen_deg, 2),
        "window_min_raw_index": win_min_raw_index,
        "window_min_qf_value": win_min_qf["value"],
        "window_min_qf_is_good": win_min_qf["is_good"],
        "window_min_qf_flags": win_min_qf["flags"],
        "window_min_uncert_index": win_min_unc_idx,
        "window_min_uncert_pct": win_min_unc_pct,
        "window_max_k": _r(win_max_k, 2),
        "window_max_c": _r(win_max_c, 2),
        "window_max_lat": _r(win_max_lat, 5),
        "window_max_lon": _r(win_max_lon, 5),
        "window_max_distance_km": _r(win_max_dist_km, 3),
        "window_max_sensor_zenith_deg": _r(win_max_zen_deg, 2),
        "window_max_raw_index": win_max_raw_index,
        "window_max_qf_value": win_max_qf["value"],
        "window_max_qf_is_good": win_max_qf["is_good"],
        "window_max_qf_flags": win_max_qf["flags"],
        "window_max_uncert_index": win_max_unc_idx,
        "window_max_uncert_pct": win_max_unc_pct,
        "window_median_k": _r(win_med_k, 2),
        "window_median_c": _r(win_med_c, 2),
        "window_std_k": _r(win_std_k, 2),
        "center_minus_median_k": _r(center_minus_median_k, 2),
        "zenith_exceeded": False,
        "is_recommended": False,
        "selection_reason": "",
        "error": None,
    }


def _new_single_heatmap(
    lat: float,
    lon: float,
    radius_km: float,
    spacing_km: float | None = None,
    *,
    half_cells: int | None = None,
    clip_center_lat: float | None = None,
    clip_center_lon: float | None = None,
    clip_radius_km: float | None = None,
) -> dict[str, Any]:
    spacing = max(0.375, float(spacing_km)) if spacing_km is not None else max(0.375, radius_km / 100.0)
    if half_cells is not None:
        half = max(1, int(half_cells))
    else:
        half = max(1, int(math.ceil(radius_km / spacing)))
    offsets = np.arange(-half, half + 1, dtype=np.float64) * spacing
    dx, dy = np.meshgrid(offsets, offsets)
    cos_lat = max(0.05, math.cos(math.radians(lat)))
    cell_lat = np.clip(lat + dy / 111.32, -90.0, 90.0)
    cell_lon = ((lon + dx / (111.32 * cos_lat) + 180.0) % 360.0) - 180.0
    dist = haversine_km(cell_lat, cell_lon, lat, lon)
    if half_cells is not None:
        inside = np.ones(dist.shape, dtype=bool)
    else:
        inside = dist <= radius_km + 1e-6
    if (
        clip_center_lat is not None
        and clip_center_lon is not None
        and clip_radius_km is not None
    ):
        clip_dist = haversine_km(cell_lat, cell_lon, clip_center_lat, clip_center_lon)
        inside &= clip_dist <= clip_radius_km + 1e-6
        if not inside[half, half] and clip_dist[half, half] <= clip_radius_km + spacing * 0.6:
            inside[half, half] = True
    rows, cols = np.where(inside)
    return {
        "shape": dx.shape,
        "half": half,
        "spacing": spacing,
        "cell_lat": cell_lat[rows, cols],
        "cell_lon": cell_lon[rows, cols],
        "cell_dist": dist[rows, cols],
        "max_cell_dist": float(np.max(dist[rows, cols])) if rows.size else float(radius_km),
        "rows": rows,
        "cols": cols,
        "inside": inside,
        "best_k": np.full(rows.size, np.inf, dtype=np.float32),
        "source": [None] * int(rows.size),
        "lat": lat,
        "lon": lon,
        "radius": radius_km,
        "clip_center_lat": clip_center_lat,
        "clip_center_lon": clip_center_lon,
        "clip_radius_km": clip_radius_km,
    }


def _add_single_heatmap_pass(
    acc: dict[str, Any], *, ds_obs: xr.Dataset, ds_geo: xr.Dataset,
    satellite: str, satellite_label: str, pair_key: str, overpass_utc: str,
) -> None:
    geo_lat_full = np.asarray(ds_geo["latitude"].values, dtype=np.float64)
    geo_lon_full = np.asarray(ds_geo["longitude"].values, dtype=np.float64)
    r_center, c_center, _ = find_nearest_pixel(geo_lat_full, geo_lon_full, acc["lat"], acc["lon"])
    search_r = max(float(acc["radius"]), float(acc.get("max_cell_dist", acc["radius"])))
    margin = max(35, int(math.ceil(search_r / 0.30)) + 8)
    r0, r1 = max(0, r_center - margin), min(geo_lat_full.shape[0], r_center + margin + 1)
    c0, c1 = max(0, c_center - margin), min(geo_lat_full.shape[1], c_center + margin + 1)
    lat_arr = geo_lat_full[r0:r1, c0:c1]
    lon_arr = geo_lon_full[r0:r1, c0:c1]
    valid = np.isfinite(lat_arr) & np.isfinite(lon_arr) & (lat_arr >= -90) & (lat_arr <= 90)
    valid &= haversine_km(lat_arr, lon_arr, acc["lat"], acc["lon"]) <= search_r + 0.5
    if (
        acc.get("clip_center_lat") is not None
        and acc.get("clip_center_lon") is not None
        and acc.get("clip_radius_km") is not None
    ):
        valid &= (
            haversine_km(lat_arr, lon_arr, acc["clip_center_lat"], acc["clip_center_lon"])
            <= acc["clip_radius_km"] + 0.5
        )
    rr, cc = np.where(valid)
    if rr.size == 0:
        return

    i05 = ds_obs["I05"]
    raw = np.asarray(i05.values[r0:r1, c0:c1])[rr, cc]
    bt = convert_i05_raw_to_kelvin(raw, ds_obs["I05_brightness_temperature_lut"], dict(i05.attrs))
    finite = np.isfinite(bt)
    rr, cc, bt = rr[finite], cc[finite], np.asarray(bt[finite], dtype=np.float32)
    if bt.size == 0:
        return

    spacing, half = acc["spacing"], acc["half"]
    cos_lat = max(0.05, math.cos(math.radians(acc["lat"])))
    dlon = ((lon_arr[rr, cc] - acc["lon"] + 180.0) % 360.0) - 180.0
    x = dlon * 111.32 * cos_lat
    y = (lat_arr[rr, cc] - acc["lat"]) * 111.32
    col = np.rint(x / spacing).astype(np.int64) + half
    row = np.rint(y / spacing).astype(np.int64) + half
    shape_rows, shape_cols = acc["shape"]
    inside_shape = (row >= 0) & (row < shape_rows) & (col >= 0) & (col < shape_cols)
    row, col, bt = row[inside_shape], col[inside_shape], bt[inside_shape]
    if bt.size == 0:
        return
    grid_flat = row * shape_cols + col
    inside_flat = acc["inside"].ravel()[grid_flat]
    grid_flat, bt = grid_flat[inside_flat], bt[inside_flat]
    if bt.size == 0:
        return

    order = np.lexsort((bt, grid_flat))
    sorted_cells = grid_flat[order]
    unique_first = np.r_[True, sorted_cells[1:] != sorted_cells[:-1]]
    candidate_cells = sorted_cells[unique_first]
    candidate_bt = bt[order][unique_first]
    row_lut = np.full(acc["inside"].size, -1, dtype=np.int32)
    row_lut[acc["rows"] * shape_cols + acc["cols"]] = np.arange(acc["rows"].size, dtype=np.int32)
    cell_ids = row_lut[candidate_cells]
    better = candidate_bt < acc["best_k"][cell_ids]
    for cell_id, value in zip(cell_ids[better], candidate_bt[better]):
        acc["best_k"][int(cell_id)] = value
        acc["source"][int(cell_id)] = {
            "satellite": satellite,
            "satellite_label": satellite_label,
            "pair_key": pair_key,
            "overpass_utc": overpass_utc,
        }


def _finish_single_heatmap(acc: dict[str, Any]) -> dict[str, Any]:
    valid = np.isfinite(acc["best_k"])
    valid_values = acc["best_k"][valid]
    cold_id = int(np.flatnonzero(valid)[np.argmin(valid_values)]) if valid_values.size else None
    warm_id = int(np.flatnonzero(valid)[np.argmax(valid_values)]) if valid_values.size else None
    cells = []
    for ci in range(acc["best_k"].size):
        source = acc["source"][ci]
        value = float(acc["best_k"][ci]) if source else None
        cell = {
            "row": int(acc["rows"][ci]), "col": int(acc["cols"][ci]),
            "lat": round(float(acc["cell_lat"][ci]), 5),
            "lon": round(float(acc["cell_lon"][ci]), 5),
            "distance_km": round(float(acc["cell_dist"][ci]), 3),
            "mean_bt_c": round(value - KELVIN_TO_CELSIUS_OFFSET, 2) if value is not None else None,
            "valid_days": 1 if source else 0,
            "satellite": source.get("satellite") if source else None,
            "satellite_label": source.get("satellite_label") if source else None,
            "pair_key": source.get("pair_key") if source else None,
            "overpass_utc": source.get("overpass_utc") if source else None,
            "is_center": abs(float(acc["cell_dist"][ci])) < 1e-7,
            "is_coldest": ci == cold_id,
            "is_warmest": ci == warm_id,
        }
        cells.append(cell)
    return {
        "grid_shape": list(acc["shape"]),
        "grid_spacing_km": acc["spacing"],
        "grid_cell_count": len(cells),
        "grid_cells": cells,
        "valid_cell_count": int(valid.size and np.sum(valid)),
        "selection_rule": "热力图不按 sensor_zenith 阈值筛选；每个网格点显示搜索范围内所有有效卫星轨次中的最低亮温，并记录该像元的卫星与轨次。",
    }


def _parse_utc_timestamp(ts: str) -> float:
    """Convert ISO-8601 UTC string to epoch seconds for chronological sorting."""
    if not ts:
        return 0.0
    cleaned = ts.strip().replace("Z", "+00:00")
    try:
        return datetime.fromisoformat(cleaned).timestamp()
    except ValueError:
        return 0.0


def rank_and_select_passes(
    passes: list[dict[str, Any]],
    max_zenith: float = 30.0,
    zenith_tie_deg: float = 5.0,
) -> tuple[dict[str, Any] | None, str, str]:
    """Rank analyzed passes and select the optimal nighttime overpass.

    Rules:
    1. Keep ALL passes in output.
    2. Only passes with valid center BT and valid sensor_zenith are eligible.
    3. Prefer eligible passes with sensor_zenith < max_zenith.
    4. Sort by sensor_zenith ascending; among passes within `zenith_tie_deg` (<= 5°)
       of the smallest sensor_zenith, pick the one with the latest overpass_utc
       (closest to pre-dawn).
    """
    for p in passes:
        p["is_recommended"] = False
        p["selection_reason"] = ""
        zen = p.get("sensor_zenith_deg")
        p["zenith_exceeded"] = bool(zen is not None and zen >= max_zenith)

    if not passes:
        return None, "no_data", "当日未找到配对的夜间过境轨次。"

    valid_passes = [
        p
        for p in passes
        if not p.get("error")
        and p.get("center_bt_k") is not None
        and p.get("sensor_zenith_deg") is not None
    ]

    if not valid_passes:
        msg = (
            f"当日共 {len(passes)} 个夜间轨次均无有效的中心像元亮温值（可能为条带边缘缺测或读取异常），"
            "请查看下方各轨次的窗口最低亮温明细。"
        )
        return None, "no_valid_pixel", msg

    within_zenith = [p for p in valid_passes if p["sensor_zenith_deg"] < max_zenith]
    if not within_zenith:
        best_alt = min(valid_passes, key=lambda x: x["sensor_zenith_deg"])
        msg = (
            f"当日共 {len(valid_passes)} 轨有效，但 sensor_zenith 均 ≥ {max_zenith:.0f}° "
            f"（最小观测角为 {best_alt['sensor_zenith_deg']:.2f}°，{best_alt['overpass_utc']}），"
            "为避免条带边缘拉长像元畸变，未自动推荐；可适当调大阈值或查看下方明细。"
        )
        return None, "zenith_exceeded", msg

    min_zen = min(p["sensor_zenith_deg"] for p in within_zenith)
    close_group = [
        p for p in within_zenith if (p["sensor_zenith_deg"] - min_zen) <= zenith_tie_deg
    ]
    winner = max(
        close_group,
        key=lambda x: (_parse_utc_timestamp(x.get("overpass_utc", "")), -x["sensor_zenith_deg"]),
    )
    winner["is_recommended"] = True

    if len(close_group) > 1:
        reason = (
            f"在 sensor_zenith < {max_zenith:.0f}° 的 {len(within_zenith)} 轨中，"
            f"在最小观测角 {min_zen:.2f}° ± {zenith_tie_deg:.0f}° 范围内的 {len(close_group)} 轨里，"
            f"优先选取过境更晚的轨次（{winner['overpass_utc']}，观测角 {winner['sensor_zenith_deg']:.2f}°）。"
        )
    else:
        reason = (
            f"在 sensor_zenith < {max_zenith:.0f}° 的 {len(within_zenith)} 轨中，"
            f"该轨次观测角最小（{winner['sensor_zenith_deg']:.2f}°），像元几何畸变最低。"
        )
    winner["selection_reason"] = reason

    # Order passes for display: winner first, then remaining valid within threshold,
    # then valid exceeding threshold, then errored/missing-BT passes chronologically.
    def _sort_key(p: dict[str, Any]) -> tuple[int, float, float]:
        if p.get("is_recommended"):
            return (0, 0.0, -_parse_utc_timestamp(p.get("overpass_utc", "")))
        if not p.get("error") and p.get("center_bt_k") is not None and not p.get("zenith_exceeded"):
            return (1, float(p.get("sensor_zenith_deg") or 999.0), -_parse_utc_timestamp(p.get("overpass_utc", "")))
        if not p.get("error") and p.get("center_bt_k") is not None:
            return (2, float(p.get("sensor_zenith_deg") or 999.0), -_parse_utc_timestamp(p.get("overpass_utc", "")))
        return (3, _parse_utc_timestamp(p.get("overpass_utc", "")), 0.0)

    passes.sort(key=_sort_key)
    return winner, "ok", reason


# -------------------- CMR Search & Pairing --------------------


def _extract_granule_filename(granule: Any) -> str:
    """Extract real .nc filename from an earthaccess DataGranule."""
    try:
        links = granule.data_links()
        if links:
            name = links[0].rstrip("/").split("/")[-1]
            if name:
                return name
    except Exception:
        pass
    umm = granule.get("umm", {}) if isinstance(granule, dict) else getattr(granule, "get", lambda *_: {})("umm", {})
    dg = umm.get("DataGranule", {}) if isinstance(umm, dict) else {}
    for ident in dg.get("Identifiers", []) or []:
        if ident.get("IdentifierType") == "ProducerGranuleId" and ident.get("Identifier"):
            return str(ident["Identifier"])
    return str(umm.get("GranuleUR", ""))


def _extract_overpass_key_and_utc(granule: Any) -> tuple[str, str]:
    """Derive a stable pairing key (e.g., A2026015.1654) and UTC ISO timestamp."""
    fname = _extract_granule_filename(granule)
    umm = granule.get("umm", {}) if isinstance(granule, dict) else {}
    begin_dt = (
        umm.get("TemporalExtent", {})
        .get("RangeDateTime", {})
        .get("BeginningDateTime", "")
    )
    m = re.search(r"(A\d{7}\.\d{4})", fname)
    if m:
        key = m.group(1)
        if not begin_dt:
            dt = datetime.strptime(key, "A%Y%j.%H%M").replace(tzinfo=timezone.utc)
            begin_dt = dt.strftime("%Y-%m-%dT%H:%M:%SZ")
        return key, begin_dt

    if begin_dt:
        cleaned = begin_dt.replace("Z", "+00:00")
        try:
            dt = datetime.fromisoformat(cleaned).astimezone(timezone.utc)
            return dt.strftime("A%Y%j.%H%M"), dt.strftime("%Y-%m-%dT%H:%M:%SZ")
        except ValueError:
            pass
    return fname, begin_dt


def pair_granules(
    l1b_list: list[Any],
    geo_list: list[Any],
    *,
    satellite: str = DEFAULT_SATELLITE,
    satellite_label: str = "NOAA-20",
    source: str = "archive",
    products: dict[str, str] | None = None,
) -> list[GranulePair]:
    """Pair L1B and GEO granules sharing the same overpass timestamp."""
    l1b_map: dict[str, tuple[Any, str, str]] = {}
    geo_map: dict[str, tuple[Any, str, str]] = {}

    for g in l1b_list:
        k, utc = _extract_overpass_key_and_utc(g)
        l1b_map[k] = (g, utc, _extract_granule_filename(g))
    for g in geo_list:
        k, utc = _extract_overpass_key_and_utc(g)
        geo_map[k] = (g, utc, _extract_granule_filename(g))

    common_keys = sorted(set(l1b_map) & set(geo_map))
    pairs: list[GranulePair] = []
    for k in common_keys:
        g_l1b, utc_l1b, id_l1b = l1b_map[k]
        g_geo, _, id_geo = geo_map[k]
        pairs.append(
            GranulePair(
                pair_key=k,
                overpass_utc=utc_l1b,
                l1b_granule=g_l1b,
                geo_granule=g_geo,
                l1b_granule_id=id_l1b,
                geo_granule_id=id_geo,
                satellite=satellite,
                satellite_label=satellite_label,
                source=source,
                products=dict(products) if products else None,
            )
        )
    return pairs


def normalize_satellites(satellites: list[str] | tuple[str, ...] | None) -> list[str]:
    """Validate and deduplicate requested satellite IDs, defaulting to ['noaa20']."""
    if satellites is None:
        return [DEFAULT_SATELLITE]
    out: list[str] = []
    for item in satellites:
        sid = str(item).strip().lower()
        if sid not in SATELLITE_CONFIGS:
            raise VIIRSError(
                f"不支持的卫星标识：{item}（仅支持 {', '.join(VALID_SATELLITE_IDS)}）。"
            )
        if sid not in out:
            out.append(sid)
    if not out:
        raise VIIRSError("请至少选择一个卫星数据源。")
    return out


def choose_source_order(target_date: str, mode: str) -> list[str]:
    """Determine product source order ('nrt' / 'archive') for the given date and mode."""
    if mode == "nrt":
        return ["nrt"]
    if mode == "archive":
        return ["archive"]

    # auto mode: recent dates (<= 2 days ago UTC) try NRT first, fallback to archive;
    # older dates try archive first, fallback to NRT (helpful for 3-7 day transition window).
    target = date_type.fromisoformat(target_date)
    today_utc = datetime.now(timezone.utc).date()
    age_days = (today_utc - target).days
    if age_days <= 2:
        return ["nrt", "archive"]
    if age_days <= 10:
        return ["archive", "nrt"]
    return ["archive"]


# -------------------- Service --------------------


class VIIRSQueryService:
    """High-level orchestration service for querying and processing NOAA-20 / VIIRS granules."""

    def __init__(self, data_dir: Path | str = "data") -> None:
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)

    def query(
        self,
        *,
        lat: float,
        lon: float,
        target_date: str,
        mode: str = "auto",
        satellites: list[str] | tuple[str, ...] | None = None,
        max_zenith: float = 30.0,
        keep_files: bool = False,
        fetch_mode: str = "range",
        window_radius_km: float = 2.5,
        heatmap_grid_spacing_km: float | None = None,
        grid_half_cells: int | None = None,
        clip_center_lat: float | None = None,
        clip_center_lon: float | None = None,
        clip_radius_km: float | None = None,
        cache_only: bool = False,
    ) -> dict[str, Any]:
        import earthaccess

        selected_satellites = normalize_satellites(satellites)
        effective_fetch_mode = "download" if keep_files else (fetch_mode if fetch_mode in {"range", "download"} else "range")
        base_source_order = choose_source_order(target_date, mode)

        from patch_cache import PatchCache
        patch_cache = PatchCache(self.data_dir / "patch_cache")
        cache_load_lat = clip_center_lat if clip_center_lat is not None else lat
        cache_load_lon = clip_center_lon if clip_center_lon is not None else lon
        cache_load_radius = clip_radius_km if clip_radius_km is not None else window_radius_km

        pairs: list[GranulePair] = []
        warnings: list[str] = []
        sources_by_sat: dict[str, str] = {}
        products_by_sat: dict[str, dict[str, str]] = {}
        satellites_used: list[str] = []
        cached_entries_by_pair: dict[tuple[str, str, str], dict[str, Any]] = {}
        auth = None

        if cache_only:
            for sat_id in selected_satellites:
                sat_cfg = SATELLITE_CONFIGS[sat_id]
                sat_label = sat_cfg["label"]
                sat_products_map: dict[str, dict[str, str]] = sat_cfg["products"]
                sat_source_order = [src for src in base_source_order if src in sat_products_map]
                entries = patch_cache.list_covering_entries(
                    satellite=sat_id,
                    sources=sat_source_order,
                    start_date=target_date,
                    end_date=target_date,
                    target_lat=cache_load_lat,
                    target_lon=cache_load_lon,
                    window_radius_km=cache_load_radius,
                )
                if entries:
                    first_src = entries[0]["source"]
                    sources_by_sat[sat_id] = first_src
                    products_by_sat[sat_id] = sat_products_map.get(first_src, {})
                    satellites_used.append(sat_id)
                    for e in entries:
                        p = GranulePair(
                            pair_key=e["pair_key"],
                            overpass_utc=e["overpass_utc"],
                            l1b_granule=None,
                            geo_granule=None,
                            l1b_granule_id=e["pair_key"],
                            geo_granule_id=e["pair_key"],
                            satellite=sat_id,
                            satellite_label=sat_label,
                            source=e["source"],
                            products=dict(sat_products_map.get(e["source"], {})),
                        )
                        pairs.append(p)
                        cached_entries_by_pair[(sat_id, e["source"], e["pair_key"])] = e
            if not pairs:
                raise NoGranulesError(
                    f"本地补丁缓存中未找到 {target_date} 覆盖该搜索范围的夜间轨次数据，未发起额外下载；请先以省流量模式重新执行原查询。"
                )
        else:
            auth = earthdata_login_noninteractive()
            temporal = (f"{target_date}T00:00:00Z", f"{target_date}T23:59:59Z")

            for sat_id in selected_satellites:
                sat_cfg = SATELLITE_CONFIGS[sat_id]
                sat_label = sat_cfg["label"]
                sat_products_map = sat_cfg["products"]
                sat_source_order = [src for src in base_source_order if src in sat_products_map]

                if not sat_source_order:
                    warnings.append(
                        f"{sat_label} 无 {mode} 模式产品（支持：{'/'.join(sat_products_map.keys())}），已跳过"
                    )
                    continue

                sat_matched: list[GranulePair] = []
                sat_warnings: list[str] = []
                for src in sat_source_order:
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
                    if matched:
                        sat_matched = matched
                        sources_by_sat[sat_id] = src
                        products_by_sat[sat_id] = products
                        satellites_used.append(sat_id)
                        break

                    sat_warnings.append(
                        f"{src} 模式无完整配对轨次 (L1B={len(l1b_res)}, GEO={len(geo_res)})"
                    )

                if sat_matched:
                    pairs.extend(sat_matched)
                elif sat_warnings:
                    warnings.append(f"{sat_label}：{'；'.join(sat_warnings)}")

            if not pairs:
                sat_names = " / ".join(SATELLITE_CONFIGS[s]["label"] for s in selected_satellites)
                raise NoGranulesError(
                    f"在 UTC 日期 {target_date}、坐标 ({lat:.4f}, {lon:.4f}) 未检索到 {sat_names} 的完整夜间过境配对数据。"
                    + (f" 详情：{'；'.join(warnings)}" if warnings else "")
                )

        unique_sources = sorted(set(sources_by_sat.values()))
        chosen_source = "+".join(unique_sources) if unique_sources else "unknown"

        passes: list[dict[str, Any]] = []
        cleaned_count = 0
        total_bytes_downloaded = 0
        range_payload_bytes = 0
        range_failed_bytes = 0
        range_retry_bytes = 0
        full_file_bytes = 0
        total_full_size_bytes = 0
        total_requests = 0
        fallback_passes = 0
        created_cache_dirs: set[Path] = set()

        http_session = None
        if not cache_only and effective_fetch_mode == "range" and auth is not None:
            from range_reader import fetch_pass_patch_via_range

            http_session = auth.get_session()

        cache_hits = 0
        cache_misses = 0
        single_heatmap_acc = _new_single_heatmap(
            lat,
            lon,
            window_radius_km,
            heatmap_grid_spacing_km,
            half_cells=grid_half_cells,
            clip_center_lat=clip_center_lat,
            clip_center_lon=clip_center_lon,
            clip_radius_km=clip_radius_km,
        )

        for pair in pairs:
            downloaded_files: list[Path] = []
            pass_res: dict[str, Any] | None = None
            pass_used_range = False
            range_attempt_b = 0
            range_attempt_requests = 0
            range_attempt_retry_b = 0
            cache_dir = self.data_dir / pair.satellite / pair.source / target_date

            # Check local patch cache first (0 bytes downloaded!)
            entry_info = cached_entries_by_pair.get((pair.satellite, pair.source, pair.pair_key))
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
                pass_res = analyze_pass_datasets(
                    ds_obs=ds_obs_c,
                    ds_geo=ds_geo_c,
                    target_lat=lat,
                    target_lon=lon,
                    pair_key=pair.pair_key,
                    overpass_utc=pair.overpass_utc,
                    l1b_granule_id=pair.l1b_granule_id,
                    geo_granule_id=pair.geo_granule_id,
                    window_radius_km=window_radius_km,
                    satellite=pair.satellite,
                    satellite_label=pair.satellite_label,
                )
                _add_single_heatmap_pass(
                    single_heatmap_acc, ds_obs=ds_obs_c, ds_geo=ds_geo_c,
                    satellite=pair.satellite, satellite_label=pair.satellite_label,
                    pair_key=pair.pair_key, overpass_utc=pair.overpass_utc,
                )
                pass_res["fetch_mode"] = "patch_cache"
                pass_res["traffic_mb"] = 0.0
                pass_res["full_size_mb"] = 0.0
                pass_res["traffic_saved_pct"] = 100.0
                cache_hits += 1
                pass_used_range = True
            else:
                cache_misses += 1

            if not pass_used_range and effective_fetch_mode == "range" and http_session is not None:
                try:
                    l1b_links = pair.l1b_granule.data_links()
                    geo_links = pair.geo_granule.data_links()
                    if not (l1b_links and geo_links):
                        raise VIIRSError("缺少可直接访问的 HTTPS 下载链接")

                    ds_obs, ds_geo, tr = fetch_pass_patch_via_range(
                        session=http_session,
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
                    pass_res = analyze_pass_datasets(
                        ds_obs=ds_obs,
                        ds_geo=ds_geo,
                        target_lat=lat,
                        target_lon=lon,
                        pair_key=pair.pair_key,
                        overpass_utc=pair.overpass_utc,
                        l1b_granule_id=pair.l1b_granule_id,
                        geo_granule_id=pair.geo_granule_id,
                        window_radius_km=window_radius_km,
                        satellite=pair.satellite,
                        satellite_label=pair.satellite_label,
                    )
                    _add_single_heatmap_pass(
                        single_heatmap_acc, ds_obs=ds_obs, ds_geo=ds_geo,
                        satellite=pair.satellite, satellite_label=pair.satellite_label,
                        pair_key=pair.pair_key, overpass_utc=pair.overpass_utc,
                    )
                    dl_b = int(tr["bytes_downloaded"])
                    full_b = int(tr["full_size_bytes"])
                    pass_res["fetch_mode"] = "range"
                    pass_res["traffic_mb"] = round(dl_b / (1024 * 1024), 2)
                    pass_res["full_size_mb"] = round(full_b / (1024 * 1024), 2)
                    pass_res["traffic_saved_pct"] = tr["saved_pct"]
                    total_bytes_downloaded += dl_b
                    range_payload_bytes += dl_b
                    range_retry_bytes += int(tr.get("range_retry_bytes", 0))
                    total_full_size_bytes += full_b
                    total_requests += int(tr["num_requests"])
                    pass_used_range = True
                except Exception as exc:
                    from range_reader import get_range_traffic_stats

                    failed_traffic = get_range_traffic_stats(exc)
                    failed_range_b = max(range_attempt_b, int(failed_traffic.get("bytes_downloaded", 0)))
                    failed_range_requests = max(range_attempt_requests, int(failed_traffic.get("num_requests", 0)))
                    total_bytes_downloaded += failed_range_b
                    range_payload_bytes += failed_range_b
                    range_failed_bytes += failed_range_b
                    range_retry_bytes += max(
                        range_attempt_retry_b,
                        int(failed_traffic.get("retry_payload_bytes", 0)),
                    )
                    total_requests += failed_range_requests
                    fallback_passes += 1
                    warnings.append(
                        f"[{pair.satellite_label}] 轨次 {pair.pair_key} 分片读取失败，已自动回退整文件下载：{exc}"
                    )
                    pass_res = None

            if not pass_used_range and cache_only:
                warnings.append(f"[{pair.satellite_label}] 轨次 {pair.pair_key} 不在本地补丁缓存中，已跳过（未下载）")
                continue

            if not pass_used_range:
                cache_dir.mkdir(parents=True, exist_ok=True)
                created_cache_dirs.add(cache_dir)
                try:
                    l1b_path = self._ensure_downloaded(earthaccess, pair.l1b_granule, pair.l1b_granule_id, cache_dir, downloaded_files)
                    geo_path = self._ensure_downloaded(earthaccess, pair.geo_granule, pair.geo_granule_id, cache_dir, downloaded_files)

                    pass_full = sum(fp.stat().st_size for fp in (l1b_path, geo_path) if fp.exists())
                    pass_dl = sum(fp.stat().st_size for fp in downloaded_files if fp.exists())
                    total_full_size_bytes += pass_full
                    total_bytes_downloaded += pass_dl
                    full_file_bytes += pass_dl

                    with (
                        open_nc_dataset(l1b_path) as nc_l1b,
                        open_nc_dataset(geo_path) as nc_geo,
                    ):
                        # Do not wrap shared subgroup NetCDF4DataStores in individual `with` blocks;
                        # closing a subgroup store in xarray/netCDF4 can close the parent root handle.
                        # The enclosing `open_nc_dataset` context managers own closing the files.
                        ds_obs = _open_group_xr(nc_l1b, "observation_data", mask_and_scale=False)
                        ds_geo = _open_group_xr(nc_geo, "geolocation_data", mask_and_scale=True)

                        pass_res = analyze_pass_datasets(
                            ds_obs=ds_obs,
                            ds_geo=ds_geo,
                            target_lat=lat,
                            target_lon=lon,
                            pair_key=pair.pair_key,
                            overpass_utc=pair.overpass_utc,
                            l1b_granule_id=pair.l1b_granule_id,
                            geo_granule_id=pair.geo_granule_id,
                            window_radius_km=window_radius_km,
                            satellite=pair.satellite,
                            satellite_label=pair.satellite_label,
                        )
                        _add_single_heatmap_pass(
                            single_heatmap_acc, ds_obs=ds_obs, ds_geo=ds_geo,
                            satellite=pair.satellite, satellite_label=pair.satellite_label,
                            pair_key=pair.pair_key, overpass_utc=pair.overpass_utc,
                        )
                    pass_res["fetch_mode"] = (
                        "download_fallback" if effective_fetch_mode == "range" else "download"
                    )
                    pass_res["traffic_mb"] = round(pass_dl / (1024 * 1024), 2)
                    pass_res["full_size_mb"] = round(pass_full / (1024 * 1024), 2)
                    pass_res["traffic_saved_pct"] = (
                        round((1.0 - pass_dl / pass_full) * 100.0, 2) if pass_full > 0 else 0.0
                    )
                except Exception as exc:
                    if pass_res is None:
                        pass_res = {
                            "satellite": pair.satellite,
                            "satellite_label": pair.satellite_label,
                            "pair_key": pair.pair_key,
                            "overpass_utc": pair.overpass_utc,
                            "l1b_granule_id": pair.l1b_granule_id,
                            "geo_granule_id": pair.geo_granule_id,
                            "sensor_zenith_deg": None,
                            "center_bt_k": None,
                            "center_bt_c": None,
                            "zenith_exceeded": False,
                            "is_recommended": False,
                            "selection_reason": "",
                            "fetch_mode": "download_fallback" if effective_fetch_mode == "range" else "download",
                            "error": str(exc),
                        }
                finally:
                    if not keep_files:
                        for fp in downloaded_files:
                            try:
                                if fp.exists():
                                    fp.unlink()
                                    cleaned_count += 1
                            except OSError:
                                pass

            if pass_res is not None:
                pass_res["source_used"] = pair.source
                passes.append(pass_res)

        if not keep_files:
            # Remove empty cache directories cleanly
            for cache_dir in created_cache_dirs:
                for d in (cache_dir, cache_dir.parent, cache_dir.parent.parent):
                    try:
                        if d != self.data_dir and d.exists() and not any(d.iterdir()):
                            d.rmdir()
                    except OSError:
                        pass

        recommended, status, summary_message = rank_and_select_passes(
            passes, max_zenith=max_zenith, zenith_tie_deg=5.0
        )

        # Keep backward-compatible products_used pointing to the recommended (or first used) satellite
        primary_sat = (
            recommended.get("satellite")
            if recommended and recommended.get("satellite") in products_by_sat
            else (satellites_used[0] if satellites_used else None)
        )
        chosen_products = products_by_sat.get(primary_sat, {}) if primary_sat else {}

        saved_pct = (
            round((1.0 - total_bytes_downloaded / total_full_size_bytes) * 100.0, 2)
            if total_full_size_bytes > 0
            else 0.0
        )

        return {
            "query_type": "single",
            "status": status,
            "summary_message": summary_message,
            "query": {
                "lat": lat,
                "lon": lon,
                "date": target_date,
                "mode": mode,
                "satellites": selected_satellites,
                "max_zenith": max_zenith,
                "keep_files": keep_files,
                "fetch_mode": effective_fetch_mode,
                "window_radius_km": window_radius_km,
                "heatmap_grid_spacing_km": single_heatmap_acc["spacing"],
                "grid_half_cells": grid_half_cells,
                "clip_center_lat": clip_center_lat,
                "clip_center_lon": clip_center_lon,
                "clip_radius_km": clip_radius_km,
                "cache_only": cache_only,
            },
            "source_used": chosen_source,
            "sources_by_satellite": sources_by_sat,
            "satellites_used": satellites_used,
            "products_used": chosen_products,
            "products_by_satellite": products_by_sat,
            "recommended": recommended,
            "passes": passes,
            "single_heatmap": _finish_single_heatmap(single_heatmap_acc),
            "traffic": {
                "fetch_mode": effective_fetch_mode,
                "bytes_downloaded": total_bytes_downloaded,
                "downloaded_mb": round(total_bytes_downloaded / (1024 * 1024), 2),
                "range_payload_bytes": range_payload_bytes,
                "range_failed_bytes": range_failed_bytes,
                "range_retry_bytes": range_retry_bytes,
                "full_file_download_bytes": full_file_bytes,
                "full_size_bytes": total_full_size_bytes,
                "full_size_mb": round(total_full_size_bytes / (1024 * 1024), 2),
                "saved_pct": saved_pct,
                "num_requests": total_requests,
                "range_request_attempts": total_requests,
                "fallback_passes": fallback_passes,
                "cache_hits": cache_hits,
                "cache_misses": cache_misses,
                **patch_cache.stats(),
            },
            "files_kept": keep_files,
            "cleaned_files_count": cleaned_count,
            "warnings": warnings,
            "queried_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        }

    def _ensure_downloaded(
        self,
        earthaccess_mod: Any,
        granule: Any,
        granule_id: str,
        target_dir: Path,
        tracker: list[Path],
    ) -> Path:
        expected = target_dir / granule_id
        if granule_id and expected.is_file() and expected.stat().st_size > 0:
            return expected

        files = earthaccess_mod.download([granule], local_path=str(target_dir))
        if not files:
            raise VIIRSError(f"下载 Granule 失败：{granule_id}")
        fp = Path(files[0])
        tracker.append(fp)
        return fp
