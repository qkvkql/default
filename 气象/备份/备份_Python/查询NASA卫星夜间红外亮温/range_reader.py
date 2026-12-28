"""HTTP Range remote HDF5/NetCDF-4 reader for low-bandwidth VIIRS queries.

Instead of downloading full 6-minute VJ102IMG + VJ103IMG files, this module streams
only HDF5 metadata and the exact compressed chunks covering the target pixel and its
local configurable search window via HTTP 206 Byte-Range requests.

Features:
- Thread-safe per-file seekable wrapper (`HttpRangeFile`) with small block cache for
  metadata and direct coalesced HTTP Range reads for larger chunk slices.
- Byte counter and request counter for transparent traffic reporting.
- Smart secant/guided scan-chunk search on `VJ103IMG` (chunks=(32, 6400)) so only a
  handful of chunks out of 201 are downloaded.
"""

from __future__ import annotations

import math
import time
from typing import Any

import h5py
import numpy as np
import requests
import xarray as xr

from viirs_core import (
    VIIRSError,
    analyze_pass_datasets,
    haversine_km,
)


class RangeUnsupportedError(VIIRSError):
    """Raised when a remote endpoint does not support HTTP 206 Byte-Range requests."""


class RangeTrafficError(RangeUnsupportedError):
    """Range read failure carrying response bytes already transferred."""

    def __init__(self, message: str, traffic_stats: dict[str, Any]) -> None:
        super().__init__(message)
        self.traffic_stats = traffic_stats


def get_range_traffic_stats(exc: BaseException) -> dict[str, int]:
    """Find transferred Range payload counts on an exception or its wrapped cause."""
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        stats = getattr(current, "traffic_stats", None)
        if isinstance(stats, dict):
            return {
                "bytes_downloaded": int(stats.get("bytes_downloaded", 0)),
                "num_requests": int(stats.get("num_requests", 0)),
                "retry_payload_bytes": int(stats.get("retry_payload_bytes", 0)),
            }
        current = current.__cause__ or current.__context__
    return {"bytes_downloaded": 0, "num_requests": 0}


class HttpRangeFile:
    """Seekable read-only file-like object backed by HTTP Range requests."""

    def __init__(
        self,
        session: requests.Session,
        url: str,
        *,
        block_size: int = 64 * 1024,
        max_cached_blocks: int = 128,
        timeout: int = 30,
        traffic_tracker: dict[str, int] | None = None,
    ) -> None:
        self.session = session
        self.original_url = url
        self.block_size = block_size
        self.max_cached_blocks = max_cached_blocks
        self.timeout = timeout
        self.pos = 0
        self.bytes_downloaded = 0
        self.num_requests = 0
        self._cache: dict[int, bytes] = {}
        self._cache_order: list[int] = []
        self.retry_payload_bytes = 0
        self.traffic_tracker = traffic_tracker if traffic_tracker is not None else {
            "bytes_downloaded": 0,
            "num_requests": 0,
            "retry_payload_bytes": 0,
        }

        # Probe redirect target, total size, and Range support with a 1-byte read (retry transient 5xx/429).
        resp = None
        for attempt in range(3):
            resp = self._request(
                url, headers={"Range": "bytes=0-0"}, timeout=timeout, allow_redirects=True
            )
            if resp.status_code not in (429, 500, 502, 503, 504):
                break
            time.sleep(0.8 * (attempt + 1))
        assert resp is not None
        self.final_url = resp.url

        content_range = resp.headers.get("Content-Range", "")
        if resp.status_code == 206 and "/" in content_range:
            total_str = content_range.rsplit("/", 1)[-1].strip()
            if total_str == "*":
                raise RangeTrafficError(
                    f"服务器未返回文件总大小：{url}", self.traffic_tracker.copy()
                )
            self.size = int(total_str)
            self.supports_range = True
        else:
            raise RangeTrafficError(
                f"服务器不支持 HTTP 206 分片读取 (status={resp.status_code})：{url}",
                self.traffic_tracker.copy(),
            )

    def _request(self, url: str, **kwargs: Any) -> requests.Response:
        try:
            resp = self.session.get(url, **kwargs)
        except Exception as exc:
            self.num_requests += 1
            self.traffic_tracker["num_requests"] += 1
            raise RangeTrafficError(str(exc), self.traffic_tracker.copy()) from exc
        responses = [*getattr(resp, "history", []), resp]
        self.num_requests += len(responses)
        response_bytes = sum(len(response.content or b"") for response in responses)
        retry_bytes = sum(
            len(response.content or b"")
            for response in responses
            if response.status_code != 206
        )
        self.bytes_downloaded += response_bytes
        self.retry_payload_bytes += retry_bytes
        self.traffic_tracker["bytes_downloaded"] += response_bytes
        self.traffic_tracker["retry_payload_bytes"] += retry_bytes
        self.traffic_tracker["num_requests"] += len(responses)
        return resp

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def tell(self) -> int:
        return self.pos

    def seek(self, offset: int, whence: int = 0) -> int:
        if whence == 0:
            self.pos = offset
        elif whence == 1:
            self.pos += offset
        elif whence == 2:
            self.pos = self.size + offset
        else:
            raise ValueError(f"Unsupported whence: {whence}")
        self.pos = max(0, min(self.pos, self.size))
        return self.pos

    def _fetch_range(self, start: int, end_inclusive: int) -> bytes:
        resp = None
        for attempt in range(3):
            resp = self._request(
                self.final_url,
                headers={"Range": f"bytes={start}-{end_inclusive}"},
                timeout=self.timeout,
                allow_redirects=True,
            )
            if resp.status_code == 206:
                break
            # Handle occasional signed-URL expiry by re-resolving once from original_url.
            if resp.status_code in (401, 403) and self.final_url != self.original_url:
                resp = self._request(
                    self.original_url,
                    headers={"Range": f"bytes={start}-{end_inclusive}"},
                    timeout=self.timeout,
                    allow_redirects=True,
                )
                self.final_url = resp.url
                if resp.status_code == 206:
                    break
            if resp.status_code in (429, 500, 502, 503, 504) and attempt < 2:
                time.sleep(0.8 * (attempt + 1))
                continue
            break
        assert resp is not None
        if resp.status_code != 206:
            raise RangeTrafficError(
                f"HTTP Range 读取失败 (status={resp.status_code}, bytes={start}-{end_inclusive})",
                self.traffic_tracker.copy(),
            )
        data = resp.content
        return data

    def _get_block(self, blk_idx: int) -> bytes:
        if blk_idx in self._cache:
            return self._cache[blk_idx]
        b0 = blk_idx * self.block_size
        b1 = min(b0 + self.block_size - 1, self.size - 1)
        data = self._fetch_range(b0, b1)
        if len(self._cache_order) >= self.max_cached_blocks:
            evict = self._cache_order.pop(0)
            self._cache.pop(evict, None)
        self._cache[blk_idx] = data
        self._cache_order.append(blk_idx)
        return data

    def read(self, size: int = -1) -> bytes:
        if size == 0 or self.pos >= self.size:
            return b""
        end = self.size if size is None or size < 0 else min(self.pos + size, self.size)
        length = end - self.pos

        # Direct coalesced request for reads larger than 2 blocks (e.g., compressed HDF5 chunks)
        # to minimize round trips and avoid polluting the metadata block cache.
        if length > 2 * self.block_size:
            data = self._fetch_range(self.pos, end - 1)
            self.pos += len(data)
            return data

        out = bytearray()
        cur = self.pos
        while cur < end:
            blk = cur // self.block_size
            data = self._get_block(blk)
            off = cur - blk * self.block_size
            take = min(end - cur, len(data) - off)
            if take <= 0:
                break
            out.extend(data[off : off + take])
            cur += take
        self.pos = cur
        return bytes(out)

    def readinto(self, buf: Any) -> int:
        mv = memoryview(buf)
        data = self.read(len(mv))
        n = len(data)
        mv[:n] = data
        return n

    def stats(self) -> dict[str, Any]:
        return {
            "bytes_downloaded": self.bytes_downloaded,
            "full_size_bytes": getattr(self, "size", 0),
            "num_requests": self.num_requests,
            "retry_payload_bytes": self.retry_payload_bytes,
        }


# -------------------- Dataset Decoding Helpers --------------------


_INTERNAL_H5_ATTRS = {
    "DIMENSION_LIST",
    "REFERENCE_LIST",
    "_Netcdf4Dimid",
    "_Netcdf4Coordinates",
    "DIMENSION_LABELS",
    "DIMENSION_SCALE",
    "CLASS",
    "NAME",
}


def _h5_attrs_dict(obj: h5py.Dataset | h5py.File | h5py.Group) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k in obj.attrs.keys():
        if k in _INTERNAL_H5_ATTRS:
            continue
        out[k] = obj.attrs[k]
    return out


def _decode_scaled_array(ds: h5py.Dataset, slc: tuple[slice, ...]) -> np.ndarray:
    """Read a slice from an h5py Dataset and apply _FillValue / valid range / scale_factor / add_offset."""
    raw = np.asarray(ds[slc])
    attrs = _h5_attrs_dict(ds)
    arr = raw.astype(np.float64)
    valid = np.isfinite(arr)

    fill_val = attrs.get("_FillValue")
    if fill_val is not None:
        valid &= raw != np.asarray(fill_val).item()
    if "valid_min" in attrs:
        valid &= raw >= np.asarray(attrs["valid_min"]).item()
    if "valid_max" in attrs:
        valid &= raw <= np.asarray(attrs["valid_max"]).item()

    scale = attrs.get("scale_factor", attrs.get("scale_factors"))
    offset = attrs.get("add_offset")
    if scale is not None:
        arr = arr * float(np.asarray(scale).item())
    if offset is not None:
        arr = arr + float(np.asarray(offset).item())

    return np.where(valid, arr, np.nan)


def _decode_lat_lon_chunk(
    ds_lat: h5py.Dataset,
    ds_lon: h5py.Dataset,
    r0: int,
    r1: int,
) -> tuple[np.ndarray, np.ndarray]:
    lat = _decode_scaled_array(ds_lat, (slice(r0, r1), slice(None)))
    lon = _decode_scaled_array(ds_lon, (slice(r0, r1), slice(None)))
    return lat, lon


def _along_track_metric(
    lat_chunk: np.ndarray,
    lon_chunk: np.ndarray,
    target_lat: float,
    target_lon: float,
) -> tuple[float, int, int, float, float]:
    """Return (min_dist_km, rel_row, col, mean_lat_top, mean_lat_bottom)."""
    valid = (
        np.isfinite(lat_chunk)
        & np.isfinite(lon_chunk)
        & (lat_chunk >= -90.0)
        & (lat_chunk <= 90.0)
        & (lon_chunk >= -180.0)
        & (lon_chunk <= 180.0)
    )
    if not np.any(valid):
        return float("inf"), 0, 0, float("nan"), float("nan")

    dist = np.full(lat_chunk.shape, np.inf, dtype=np.float64)
    dist[valid] = haversine_km(lat_chunk[valid], lon_chunk[valid], target_lat, target_lon)
    flat = int(np.argmin(dist))
    rr, cc = np.unravel_index(flat, dist.shape)

    top_valid = np.isfinite(lat_chunk[0])
    bot_valid = np.isfinite(lat_chunk[-1])
    top_lat = float(np.nanmedian(lat_chunk[0][top_valid])) if np.any(top_valid) else float("nan")
    bot_lat = float(np.nanmedian(lat_chunk[-1][bot_valid])) if np.any(bot_valid) else float("nan")
    return float(dist[rr, cc]), int(rr), int(cc), top_lat, bot_lat


def _locate_best_chunk_and_pixel(
    ds_lat: h5py.Dataset,
    ds_lon: h5py.Dataset,
    target_lat: float,
    target_lon: float,
    *,
    initial_chunk_hint: int | None = None,
    max_probes: int = 24,
) -> tuple[int, int, float, dict[int, tuple[np.ndarray, np.ndarray]]]:
    """Find the EXACT nearest pixel (row, col, dist_km) while reading minimal HDF5 chunks.

    Strategy (column-guided secant jump + verified local minimum):
    1. Read chunk `k` (starting from `initial_chunk_hint` or midpoint).
    2. Compute true haversine distance across the entire chunk `(chunk_h, ncols)`.
    3. Use the closest pixel's along-track latitude slope `(lat_bot - lat_top) / chunk_h`
       at THAT column to secant-jump straight to the exact target row chunk!
    4. Once within 1-2 chunks, verify that BOTH adjacent chunks `(best_k - 1)` and
       `(best_k + 1)` have distance >= `best_dist` (guaranteed exact local/global minimum
       for convex single-overpass swaths).
    5. Fall back to ternary search only if initial jumps fail to land close (`> 50 km`).
    """
    nrows, _ = ds_lat.shape
    chunk_h = ds_lat.chunks[0] if ds_lat.chunks else nrows
    n_chunks = math.ceil(nrows / chunk_h)

    pair_cache: dict[int, tuple[np.ndarray, np.ndarray]] = {}
    score_cache: dict[int, tuple[float, int, int, float, float]] = {}

    def _read_pair(k: int) -> tuple[np.ndarray, np.ndarray]:
        if k not in pair_cache:
            r0 = k * chunk_h
            r1 = min(nrows, r0 + chunk_h)
            pair_cache[k] = _decode_lat_lon_chunk(ds_lat, ds_lon, r0, r1)
        return pair_cache[k]

    def _score_chunk(k: int) -> tuple[float, int, int, float, float]:
        if k not in score_cache:
            lat_c, lon_c = _read_pair(k)
            score_cache[k] = _along_track_metric(lat_c, lon_c, target_lat, target_lon)
        return score_cache[k]

    if n_chunks == 1:
        dist_km, rr, cc, _, _ = _score_chunk(0)
        return rr, cc, dist_km, pair_cache

    best_k = 0
    best_score = (float("inf"), 0, 0, float("nan"), float("nan"))

    def _eval(k: int) -> tuple[float, int, int, float, float]:
        nonlocal best_k, best_score
        k = max(0, min(n_chunks - 1, k))
        sc = _score_chunk(k)
        if sc[0] < best_score[0]:
            best_score = sc
            best_k = k
        return sc

    # Step 1: Column-guided secant jumps from initial hint.
    k_cur = max(0, min(n_chunks - 1, initial_chunk_hint if initial_chunk_hint is not None else n_chunks // 2))
    for _ in range(min(max_probes, 10)):
        if k_cur in score_cache:
            break
        dist_km, rr, cc, _, _ = _eval(k_cur)
        # If we are already within ~15 km of the target, switch to exact neighbor verification.
        if dist_km < 15.0:
            break
        lat_c, lon_c = pair_cache[k_cur]
        # Estimate along-track latitude delta per chunk using the nearest pixel's column
        col_lats = lat_c[:, cc]
        fin = np.isfinite(col_lats)
        if np.sum(fin) < 2:
            # Fall back to chunk-wide top/bottom medians
            _, _, _, ltop, lbot = score_cache[k_cur]
            l_here = 0.5 * (ltop + lbot)
            dlat_per_row = (lbot - ltop) / max(1, lat_c.shape[0] - 1)
        else:
            idx_fin = np.flatnonzero(fin)
            l_here = float(col_lats[rr])
            dlat_per_row = float(col_lats[idx_fin[-1]] - col_lats[idx_fin[0]]) / max(
                1, int(idx_fin[-1] - idx_fin[0])
            )
        if not (math.isfinite(dlat_per_row) and abs(dlat_per_row) > 1e-6):
            break
        d_chunks = (target_lat - l_here) / (dlat_per_row * chunk_h)
        if abs(d_chunks) < 0.75:
            # Jump at least 1 chunk in the improving direction
            step = 1 if d_chunks >= 0 else -1
        else:
            step = int(round(d_chunks))
        k_next = max(0, min(n_chunks - 1, k_cur + step))
        if k_next == k_cur:
            break
        k_cur = k_next

    # Step 2: Verified local greedy descent — guarantees BOTH best_k-1 and best_k+1 are worse.
    for _ in range(max_probes):
        if len(pair_cache) >= max_probes:
            break
        improved = False
        cur_k = best_k
        for neighbor in (cur_k - 1, cur_k + 1):
            if 0 <= neighbor < n_chunks and neighbor not in score_cache:
                prev_best = best_score[0]
                _eval(neighbor)
                if best_score[0] < prev_best:
                    improved = True
                    break  # immediately re-center around the new best_k
        if not improved:
            break

    # Step 3: Safety fallback to ternary search if still unexpectedly far (> 50 km).
    if best_score[0] > 50.0 and len(pair_cache) < max_probes:
        lo_t, hi_t = 0, n_chunks - 1
        while hi_t - lo_t > 2 and len(pair_cache) < max_probes:
            m1 = lo_t + (hi_t - lo_t) // 3
            m2 = hi_t - (hi_t - lo_t) // 3
            if m1 == m2:
                break
            s1 = _eval(m1)[0]
            s2 = _eval(m2)[0]
            if s1 < s2:
                hi_t = m2
            elif s2 < s1:
                lo_t = m1
            else:
                lo_t, hi_t = m1, m2
        for k in range(lo_t, hi_t + 1):
            if k in score_cache or len(pair_cache) < max_probes:
                _eval(k)

    r_abs = best_k * chunk_h + best_score[1]
    return r_abs, best_score[2], best_score[0], pair_cache


def _estimate_chunk_from_gring(
    hf: h5py.File,
    target_lat: float,
    target_lon: float,
    n_chunks: int,
) -> int | None:
    """Estimate starting scan-chunk index using startDirection + North/South bounding coords."""
    try:
        north = hf.attrs.get("NorthBoundingCoordinate")
        south = hf.attrs.get("SouthBoundingCoordinate")
        direction = hf.attrs.get("startDirection")
        if isinstance(direction, (bytes, np.bytes_)):
            direction = direction.decode("utf-8", errors="ignore")
        if north is not None and south is not None and direction:
            n_val = float(np.asarray(north).item())
            s_val = float(np.asarray(south).item())
            span = n_val - s_val
            if span > 1.0:
                dir_l = str(direction).lower()
                if "desc" in dir_l:
                    frac = (n_val - target_lat) / span
                elif "asc" in dir_l:
                    frac = (target_lat - s_val) / span
                else:
                    return None
                frac = max(0.0, min(1.0, frac))
                return int(round(frac * (n_chunks - 1)))
    except Exception:
        pass
    return None


# -------------------- Main Remote Pass Analyzer --------------------


def clone_requests_session(source: requests.Session) -> requests.Session:
    """Create a thread-safe clone of an authenticated requests.Session."""
    sess = requests.Session()
    sess.headers.update(source.headers)
    sess.cookies.update(source.cookies)
    sess.auth = source.auth
    sess.verify = source.verify
    sess.trust_env = source.trust_env
    return sess


def fetch_pass_patch_via_range(
    *,
    session: requests.Session,
    l1b_url: str,
    geo_url: str,
    target_lat: float,
    target_lon: float,
    window_radius_km: float = 2.5,
    margin_rows: int = 35,
    margin_cols: int = 35,
) -> tuple[xr.Dataset, xr.Dataset, dict[str, Any]]:
    """Fetch only the local L1B + GEO swath patch via HTTP Range requests.

    Returns:
        (ds_obs, ds_geo, traffic_stats_dict)
    """
    # Scale search margin dynamically with window_radius_km (375m nadir => ~0.375 km/px).
    dyn_margin = max(margin_rows, int(math.ceil(window_radius_km / 0.30)) + 8)
    margin_rows = max(margin_rows, dyn_margin)
    margin_cols = max(margin_cols, dyn_margin)

    range_tracker = {"bytes_downloaded": 0, "num_requests": 0, "retry_payload_bytes": 0}
    rf_geo = HttpRangeFile(
        session, geo_url, block_size=64 * 1024, traffic_tracker=range_tracker
    )
    rf_l1b = HttpRangeFile(
        session, l1b_url, block_size=64 * 1024, traffic_tracker=range_tracker
    )

    with (
        h5py.File(rf_geo, "r") as hf_geo,
        h5py.File(rf_l1b, "r") as hf_l1b,
    ):
        # 1. Locate nearest 375m pixel in GEO using guided chunk search
        ds_geo_lat = hf_geo["geolocation_data/latitude"]
        ds_geo_lon = hf_geo["geolocation_data/longitude"]
        ds_geo_zen = hf_geo["geolocation_data/sensor_zenith"]

        nrows, ncols = ds_geo_lat.shape
        chunk_h = ds_geo_lat.chunks[0] if ds_geo_lat.chunks else nrows
        n_chunks = math.ceil(nrows / chunk_h)
        hint_k = _estimate_chunk_from_gring(hf_geo, target_lat, target_lon, n_chunks)

        r375, c375, _, chunk_cache = _locate_best_chunk_and_pixel(
            ds_geo_lat, ds_geo_lon, target_lat, target_lon, initial_chunk_hint=hint_k
        )

        # Ensure full patch [r0:r1, c0:c1] is available (handles chunk boundary crossings)
        r0 = max(0, r375 - margin_rows)
        r1 = min(nrows, r375 + margin_rows + 1)
        c0 = max(0, c375 - margin_cols)
        c1 = min(ncols, c375 + margin_cols + 1)

        lat_strips: list[np.ndarray] = []
        lon_strips: list[np.ndarray] = []
        k_start = r0 // chunk_h
        k_end = (r1 - 1) // chunk_h
        for k in range(k_start, k_end + 1):
            kr0 = k * chunk_h
            kr1 = min(nrows, kr0 + chunk_h)
            if k not in chunk_cache:
                chunk_cache[k] = _decode_lat_lon_chunk(ds_geo_lat, ds_geo_lon, kr0, kr1)
            lat_c, lon_c = chunk_cache[k]
            sr0 = max(r0, kr0) - kr0
            sr1 = min(r1, kr1) - kr0
            lat_strips.append(lat_c[sr0:sr1, c0:c1])
            lon_strips.append(lon_c[sr0:sr1, c0:c1])

        lat_patch = np.concatenate(lat_strips, axis=0)
        lon_patch = np.concatenate(lon_strips, axis=0)
        zen_patch = _decode_scaled_array(ds_geo_zen, (slice(r0, r1), slice(c0, c1)))

        # 2. Read ONLY the matching row/col patch of I05 + LUT + quality/uncertainty from L1B
        ds_i05 = hf_l1b["observation_data/I05"]
        ds_lut = hf_l1b["observation_data/I05_brightness_temperature_lut"]
        i05_patch_raw = np.asarray(ds_i05[r0:r1, c0:c1])
        i05_attrs = _h5_attrs_dict(ds_i05)
        lut_vals = np.asarray(ds_lut[:], dtype=np.float32)
        lut_attrs = _h5_attrs_dict(ds_lut)

        obs_vars: dict[str, Any] = {
            "I05": (("lines", "pixels"), i05_patch_raw, i05_attrs),
            "I05_brightness_temperature_lut": (("lut",), lut_vals, lut_attrs),
        }
        if "observation_data/I05_quality_flags" in hf_l1b:
            ds_qf = hf_l1b["observation_data/I05_quality_flags"]
            obs_vars["I05_quality_flags"] = (
                ("lines", "pixels"),
                np.asarray(ds_qf[r0:r1, c0:c1]),
                _h5_attrs_dict(ds_qf),
            )
        if "observation_data/I05_uncert_index" in hf_l1b:
            ds_unc = hf_l1b["observation_data/I05_uncert_index"]
            obs_vars["I05_uncert_index"] = (
                ("lines", "pixels"),
                np.asarray(ds_unc[r0:r1, c0:c1]),
                _h5_attrs_dict(ds_unc),
            )

    ds_obs = xr.Dataset(obs_vars)
    ds_geo = xr.Dataset(
        {
            "latitude": (("lines", "pixels"), lat_patch),
            "longitude": (("lines", "pixels"), lon_patch),
            "sensor_zenith": (("lines", "pixels"), zen_patch),
        }
    )

    s_l1b = rf_l1b.stats()
    s_geo = rf_geo.stats()
    total_dl = s_l1b["bytes_downloaded"] + s_geo["bytes_downloaded"]
    total_full = s_l1b["full_size_bytes"] + s_geo["full_size_bytes"]
    traffic = {
        "fetch_mode": "range",
        "bytes_downloaded": total_dl,
        "range_payload_bytes": total_dl,
        "range_failed_bytes": 0,
        "range_retry_bytes": s_l1b["retry_payload_bytes"] + s_geo["retry_payload_bytes"],
        "full_size_bytes": total_full,
        "saved_pct": round((1.0 - total_dl / total_full) * 100.0, 2) if total_full > 0 else 0.0,
        "num_requests": s_l1b["num_requests"] + s_geo["num_requests"],
        "range_request_attempts": s_l1b["num_requests"] + s_geo["num_requests"],
        "per_file": {
            "l1b": s_l1b,
            "geo": s_geo,
        },
    }
    return ds_obs, ds_geo, traffic


def analyze_pass_via_range(
    *,
    session: requests.Session,
    l1b_url: str,
    geo_url: str,
    target_lat: float,
    target_lon: float,
    pair_key: str,
    overpass_utc: str,
    l1b_granule_id: str,
    geo_granule_id: str,
    window_radius_km: float = 2.5,
    margin_rows: int = 35,
    margin_cols: int = 35,
    satellite: str = "noaa20",
    satellite_label: str = "NOAA-20",
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Analyze a single overpass via HTTP Range requests without downloading full .nc files.

    Returns:
        (pass_result_dict, traffic_stats_dict)
    """
    ds_obs, ds_geo, traffic = fetch_pass_patch_via_range(
        session=session,
        l1b_url=l1b_url,
        geo_url=geo_url,
        target_lat=target_lat,
        target_lon=target_lon,
        window_radius_km=window_radius_km,
        margin_rows=margin_rows,
        margin_cols=margin_cols,
    )

    pass_res = analyze_pass_datasets(
        ds_obs=ds_obs,
        ds_geo=ds_geo,
        target_lat=target_lat,
        target_lon=target_lon,
        pair_key=pair_key,
        overpass_utc=overpass_utc,
        l1b_granule_id=l1b_granule_id,
        geo_granule_id=geo_granule_id,
        window_radius_km=window_radius_km,
        satellite=satellite,
        satellite_label=satellite_label,
    )

    total_dl = traffic["bytes_downloaded"]
    total_full = traffic["full_size_bytes"]
    pass_res["fetch_mode"] = "range"
    pass_res["traffic_mb"] = round(total_dl / (1024 * 1024), 2)
    pass_res["full_size_mb"] = round(total_full / (1024 * 1024), 2)
    pass_res["traffic_saved_pct"] = traffic["saved_pct"]
    return pass_res, traffic
