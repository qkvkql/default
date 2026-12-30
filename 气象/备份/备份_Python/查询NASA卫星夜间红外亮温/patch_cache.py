"""Lightweight local cache for small VIIRS L1B + GEO swath patches.

Each cached entry is a compressed `.npz` file (~100-200 KB) containing the exact
raw arrays and metadata attributes for a single overpass patch:
- observation_data: I05, I05_brightness_temperature_lut, I05_quality_flags, I05_uncert_index
- geolocation_data: latitude, longitude, sensor_zenith

Enables 0-bandwidth instant recomputation when adjusting outlier filtering rules
(physical bounds, quality flags, MAD Z threshold, zenith filter) or overlapping date ranges.
"""

from __future__ import annotations

import json
import os
import re
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import xarray as xr

from viirs_core import haversine_km

_CACHE_WRITE_LOCK = threading.Lock()


def _serialize_attrs(attrs: dict[str, Any] | None) -> str:
    """Serialize HDF5/xarray variable attrs into a reversible JSON string."""
    if not attrs:
        return "{}"
    out: dict[str, Any] = {}
    for k, v in attrs.items():
        if v is None or isinstance(v, (bool, int, float, str)):
            out[str(k)] = v
        elif isinstance(v, (bytes, np.bytes_)):
            out[str(k)] = v.decode("utf-8", errors="ignore")
        elif isinstance(v, (np.bool_,)):
            out[str(k)] = bool(v)
        elif isinstance(v, (np.integer,)):
            out[str(k)] = int(v)
        elif isinstance(v, (np.floating,)):
            fv = float(v)
            out[str(k)] = None if not np.isfinite(fv) else fv
        elif isinstance(v, np.ndarray):
            raw_list = v.tolist()
            if isinstance(raw_list, list):
                out[str(k)] = [
                    x.decode("utf-8", errors="ignore") if isinstance(x, (bytes, np.bytes_)) else x
                    for x in raw_list
                ]
            else:
                out[str(k)] = raw_list
    return json.dumps(out, ensure_ascii=False)


def _deserialize_attrs(raw: str | bytes | np.ndarray) -> dict[str, Any]:
    if isinstance(raw, np.ndarray):
        raw = raw.item()
    if isinstance(raw, (bytes, np.bytes_)):
        raw = raw.decode("utf-8", errors="ignore")
    try:
        data = json.loads(str(raw))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


class PatchCache:
    """Thread-safe local disk cache of compressed `.npz` overpass swath patches."""

    def __init__(self, cache_dir: Path | str) -> None:
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)

    def _entry_dir(self, satellite: str, source: str) -> Path:
        return self.cache_dir / str(satellite).lower() / str(source).lower()

    def _entry_path(
        self,
        satellite: str,
        source: str,
        pair_key: str,
        target_lat: float,
        target_lon: float,
        window_radius_km: float,
    ) -> Path:
        # Quantize radius up to 0.5 km steps and coords to 4 decimals (~11 m)
        safe_key = "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in pair_key)
        rad_tag = f"{float(window_radius_km):.1f}".replace(".", "p")
        lat_tag = f"{float(target_lat):.4f}".replace("-", "m").replace(".", "p")
        lon_tag = f"{float(target_lon):.4f}".replace("-", "m").replace(".", "p")
        return (
            self._entry_dir(satellite, source)
            / f"{safe_key}_lat{lat_tag}_lon{lon_tag}_r{rad_tag}.npz"
        )

    def _exact_or_covering_path(
        self,
        satellite: str,
        source: str,
        pair_key: str,
        target_lat: float,
        target_lon: float,
        window_radius_km: float,
    ) -> Path | None:
        exact = self._entry_path(satellite, source, pair_key, target_lat, target_lon, window_radius_km)
        if exact.is_file():
            return exact

        # Check if any existing patch for the same overpass fully covers this requested circle
        edir = self._entry_dir(satellite, source)
        if not edir.is_dir():
            return None
        safe_key = "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in pair_key)
        prefix = f"{safe_key}_lat"
        for fp in edir.glob(f"{safe_key}_lat*.npz"):
            if not fp.name.startswith(prefix):
                continue
            try:
                with np.load(fp, allow_pickle=False) as z:
                    meta = _deserialize_attrs(z["__meta__"])
                c_lat = float(meta["target_lat"])
                c_lon = float(meta["target_lon"])
                c_rad = float(meta["cover_radius_km"])
                dist = float(haversine_km(c_lat, c_lon, target_lat, target_lon))
                if dist + float(window_radius_km) <= c_rad + 1e-6:
                    return fp
            except Exception:
                continue
        return None

    def load_path(self, fp: Path) -> tuple[xr.Dataset, xr.Dataset] | None:
        """Load cached (ds_obs, ds_geo) from an explicit `.npz` file path."""
        try:
            with np.load(fp, allow_pickle=False) as z:
                obs_vars: dict[str, Any] = {
                    "I05": (
                        ("lines", "pixels"),
                        np.array(z["I05"], copy=True),
                        _deserialize_attrs(z["I05_attrs"]),
                    ),
                    "I05_brightness_temperature_lut": (
                        ("lut",),
                        np.array(z["LUT"], copy=True),
                        _deserialize_attrs(z["LUT_attrs"]),
                    ),
                }
                if "I05_quality_flags" in z.files:
                    obs_vars["I05_quality_flags"] = (
                        ("lines", "pixels"),
                        np.array(z["I05_quality_flags"], copy=True),
                        _deserialize_attrs(z["QF_attrs"]),
                    )
                if "I05_uncert_index" in z.files:
                    obs_vars["I05_uncert_index"] = (
                        ("lines", "pixels"),
                        np.array(z["I05_uncert_index"], copy=True),
                        _deserialize_attrs(z["UNC_attrs"]),
                    )
                ds_obs = xr.Dataset(obs_vars)
                ds_geo = xr.Dataset(
                    {
                        "latitude": (("lines", "pixels"), np.array(z["latitude"], copy=True)),
                        "longitude": (("lines", "pixels"), np.array(z["longitude"], copy=True)),
                        "sensor_zenith": (("lines", "pixels"), np.array(z["sensor_zenith"], copy=True)),
                    }
                )
            return ds_obs, ds_geo
        except Exception:
            # Remove corrupted cache entry silently so caller re-fetches fresh data
            try:
                fp.unlink()
            except OSError:
                pass
            return None

    def load(
        self,
        *,
        satellite: str,
        source: str,
        pair_key: str,
        target_lat: float,
        target_lon: float,
        window_radius_km: float,
    ) -> tuple[xr.Dataset, xr.Dataset] | None:
        """Load cached (ds_obs, ds_geo) if a covering entry exists, else None."""
        fp = self._exact_or_covering_path(
            satellite, source, pair_key, target_lat, target_lon, window_radius_km
        )
        if fp is None:
            return None
        return self.load_path(fp)

    def list_covering_entries(
        self,
        *,
        satellite: str,
        sources: list[str] | tuple[str, ...],
        start_date: str,
        end_date: str,
        target_lat: float,
        target_lon: float,
        window_radius_km: float,
    ) -> list[dict[str, Any]]:
        """List cached patch entries in [start_date, end_date] covering the requested circle."""
        entries_by_key: dict[str, dict[str, Any]] = {}
        sat_id = str(satellite).lower()
        for src in sources:
            src_id = str(src).lower()
            edir = self._entry_dir(sat_id, src_id)
            if not edir.is_dir():
                continue
            for fp in sorted(edir.glob("*.npz")):
                if fp.name.startswith("."):
                    continue
                try:
                    with np.load(fp, allow_pickle=False) as z:
                        meta = _deserialize_attrs(z["__meta__"])
                    pair_key = str(meta.get("pair_key", ""))
                    if not pair_key:
                        continue
                    m = re.match(r"A(\d{4})(\d{3})\.(\d{2})(\d{2})", pair_key)
                    if not m:
                        continue
                    dt = datetime.strptime(
                        f"{m.group(1)}{m.group(2)}{m.group(3)}{m.group(4)}", "%Y%j%H%M"
                    ).replace(tzinfo=timezone.utc)
                    pass_date = dt.strftime("%Y-%m-%d")
                    if not (start_date <= pass_date <= end_date):
                        continue
                    c_lat = float(meta["target_lat"])
                    c_lon = float(meta["target_lon"])
                    c_rad = float(meta["cover_radius_km"])
                    dist = float(haversine_km(c_lat, c_lon, target_lat, target_lon))
                    if dist + float(window_radius_km) > c_rad + 1e-6:
                        continue
                    if pair_key not in entries_by_key:
                        entries_by_key[pair_key] = {
                            "date": pass_date,
                            "pair_key": pair_key,
                            "overpass_utc": dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
                            "satellite": sat_id,
                            "source": src_id,
                            "path": fp,
                            "target_lat": c_lat,
                            "target_lon": c_lon,
                            "cover_radius_km": c_rad,
                        }
                except Exception:
                    continue
        return sorted(entries_by_key.values(), key=lambda e: e["overpass_utc"])

    def save(
        self,
        *,
        satellite: str,
        source: str,
        pair_key: str,
        target_lat: float,
        target_lon: float,
        window_radius_km: float,
        ds_obs: xr.Dataset,
        ds_geo: xr.Dataset,
    ) -> Path:
        """Persist a small swath patch atomically as a compressed `.npz` file."""
        dest = self._entry_path(satellite, source, pair_key, target_lat, target_lon, window_radius_km)
        dest.parent.mkdir(parents=True, exist_ok=True)

        i05_da = ds_obs["I05"]
        lut_da = ds_obs["I05_brightness_temperature_lut"]
        meta = {
            "satellite": str(satellite),
            "source": str(source),
            "pair_key": str(pair_key),
            "target_lat": float(target_lat),
            "target_lon": float(target_lon),
            "cover_radius_km": float(window_radius_km),
        }

        payload: dict[str, Any] = {
            "__meta__": np.array(json.dumps(meta, ensure_ascii=False)),
            "I05": np.asarray(i05_da.values),
            "I05_attrs": np.array(_serialize_attrs(dict(i05_da.attrs))),
            "LUT": np.asarray(lut_da.values, dtype=np.float32),
            "LUT_attrs": np.array(_serialize_attrs(dict(lut_da.attrs))),
            "latitude": np.asarray(ds_geo["latitude"].values),
            "longitude": np.asarray(ds_geo["longitude"].values),
            "sensor_zenith": np.asarray(ds_geo["sensor_zenith"].values),
        }
        if "I05_quality_flags" in ds_obs:
            qf_da = ds_obs["I05_quality_flags"]
            payload["I05_quality_flags"] = np.asarray(qf_da.values)
            payload["QF_attrs"] = np.array(_serialize_attrs(dict(qf_da.attrs)))
        if "I05_uncert_index" in ds_obs:
            unc_da = ds_obs["I05_uncert_index"]
            payload["I05_uncert_index"] = np.asarray(unc_da.values)
            payload["UNC_attrs"] = np.array(_serialize_attrs(dict(unc_da.attrs)))

        tmp_path = dest.parent / f".{dest.stem}.{uuid.uuid4().hex[:8]}.tmp.npz"
        with _CACHE_WRITE_LOCK:
            try:
                np.savez_compressed(str(tmp_path), **payload)
                os.replace(tmp_path, dest)
            except Exception:
                try:
                    if tmp_path.exists():
                        tmp_path.unlink()
                except OSError:
                    pass
                raise
        return dest

    def stats(self) -> dict[str, int]:
        count = 0
        total_bytes = 0
        if self.cache_dir.is_dir():
            for fp in self.cache_dir.rglob("*.npz"):
                if fp.name.startswith("."):
                    continue
                try:
                    total_bytes += fp.stat().st_size
                    count += 1
                except OSError:
                    pass
        return {
            "patch_cache_count": count,
            "patch_cache_size_bytes": total_bytes,
        }

    def clear(self) -> dict[str, int]:
        deleted = 0
        if self.cache_dir.is_dir():
            for fp in list(self.cache_dir.rglob("*.npz")):
                try:
                    fp.unlink()
                    deleted += 1
                except OSError:
                    pass
            # Clean empty subdirectories
            for d in sorted(self.cache_dir.rglob("*"), reverse=True):
                if d.is_dir():
                    try:
                        if not any(d.iterdir()):
                            d.rmdir()
                    except OSError:
                        pass
        st = self.stats()
        return {"deleted_count": deleted, **st}
