"""Unit tests for NOAA-20 / VIIRS I5 BT core logic and Flask API (offline, synthetic mocks)."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import numpy as np
import pytest
import xarray as xr

from app import create_app
from viirs_core import (
    EarthdataAuthError,
    NoGranulesError,
    VIIRSError,
    analyze_pass_datasets,
    convert_i05_raw_to_kelvin,
    decode_i05_quality_flags,
    decode_i05_uncertainty_pct,
    normalize_satellites,
    pair_granules,
    rank_and_select_passes,
)


def _make_synthetic_pass_datasets(
    *,
    target_lat: float = 62.0,
    target_lon: float = 129.7,
    center_bt_k: float = 250.0,
    surrounding_bt_k: float = 252.0,
    sensor_zenith_deg: float = 18.0,
) -> tuple[xr.Dataset, xr.Dataset]:
    """Create synthetic observation and geolocation xarray Datasets."""
    ny, nx = 21, 21
    lats_1d = np.linspace(target_lat - 0.03, target_lat + 0.03, ny, dtype=np.float32)
    lons_1d = np.linspace(target_lon - 0.06, target_lon + 0.06, nx, dtype=np.float32)
    lon2d, lat2d = np.meshgrid(lons_1d, lats_1d)

    # LUT: index -> Kelvin in [150.0, 350.0]
    lut_vals = np.linspace(150.0, 350.0, 65536, dtype=np.float32)
    lut_vals[0] = -999.9  # fill entry test
    lut_da = xr.DataArray(
        lut_vals,
        dims=("number_of_LUT_values",),
        attrs={
            "_FillValue": np.float32(-999.9),
            "valid_min": np.float32(150.0),
            "valid_max": np.float32(350.0),
            "units": "Kelvin",
        },
    )

    def _k_to_idx(k: float) -> int:
        return int(np.argmin(np.abs(lut_vals - k)))

    raw_i05 = np.full((ny, nx), _k_to_idx(surrounding_bt_k), dtype=np.uint16)
    center_r, center_c = ny // 2, nx // 2
    raw_i05[center_r, center_c] = _k_to_idx(center_bt_k)

    ds_obs = xr.Dataset(
        {
            "I05": (
                ("number_of_lines", "number_of_pixels"),
                raw_i05,
                {
                    "_FillValue": np.uint16(65535),
                    "valid_min": np.uint16(0),
                    "valid_max": np.uint16(65527),
                    "flag_values": np.array([65532, 65533, 65534], dtype=np.uint16),
                    "scale_factor": np.float32(0.00038),
                    "add_offset": np.float32(0.14),
                },
            ),
            "I05_brightness_temperature_lut": lut_da,
        }
    )

    zen_arr = np.full((ny, nx), sensor_zenith_deg, dtype=np.float32)
    ds_geo = xr.Dataset(
        {
            "latitude": (("number_of_lines", "number_of_pixels"), lat2d),
            "longitude": (("number_of_lines", "number_of_pixels"), lon2d),
            "sensor_zenith": (("number_of_lines", "number_of_pixels"), zen_arr),
        }
    )

    return ds_obs, ds_geo


# -------------------- LUT Conversion Tests --------------------


def test_convert_i05_raw_to_kelvin_masks_fill_and_flags():
    lut_vals = np.linspace(150.0, 350.0, 1000, dtype=np.float32)
    lut_vals[5] = -999.9
    lut_da = xr.DataArray(
        lut_vals,
        dims=("lut",),
        attrs={"_FillValue": np.float32(-999.9), "valid_min": 150.0, "valid_max": 350.0},
    )
    raw = np.array([[10, 5, 998, 999]], dtype=np.uint16)
    attrs = {"_FillValue": 999, "valid_min": 0, "valid_max": 997, "flag_values": [998]}

    out = convert_i05_raw_to_kelvin(raw, lut_da, attrs)
    assert out.shape == (1, 4)
    assert np.isclose(out[0, 0], lut_vals[10], atol=1e-4)
    assert np.isnan(out[0, 1])  # LUT _FillValue
    assert np.isnan(out[0, 2])  # flag_value
    assert np.isnan(out[0, 3])  # I05 _FillValue


# -------------------- Pass Analysis Tests --------------------


def test_analyze_pass_datasets_bt_and_window_stats():
    ds_obs, ds_geo = _make_synthetic_pass_datasets(
        center_bt_k=245.15, surrounding_bt_k=247.15
    )
    res = analyze_pass_datasets(
        ds_obs=ds_obs,
        ds_geo=ds_geo,
        target_lat=62.0,
        target_lon=129.7,
        pair_key="A2026015.1654",
        overpass_utc="2026-01-15T16:54:00Z",
    )
    assert np.isclose(res["center_bt_k"], 245.15, atol=0.05)
    assert np.isclose(res["center_bt_c"], -28.0, atol=0.05)
    assert res["center_minus_median_k"] < -1.5
    assert "cloud_status" not in res
    assert "cloud_contaminated" not in res


# -------------------- Multi-pass Ranking Tests --------------------


def test_rank_passes_zenith_and_latest_time_tiebreaker():
    passes = [
        # Missing center BT -> must NOT be selected
        {
            "pair_key": "p1",
            "overpass_utc": "2026-01-15T16:00:00Z",
            "sensor_zenith_deg": 5.0,
            "center_bt_k": None,
            "center_bt_c": None,
            "error": None,
        },
        # Valid, zenith 12.0, earlier
        {
            "pair_key": "p2",
            "overpass_utc": "2026-01-15T17:00:00Z",
            "sensor_zenith_deg": 12.0,
            "center_bt_k": 245.0,
            "center_bt_c": -28.15,
            "error": None,
        },
        # Valid, zenith 16.5 (within 5° of 12.0!), LATER -> MUST WIN!
        {
            "pair_key": "p3",
            "overpass_utc": "2026-01-15T19:00:00Z",
            "sensor_zenith_deg": 16.5,
            "center_bt_k": 243.0,
            "center_bt_c": -30.15,
            "error": None,
        },
        # Valid, zenith 38.0 (exceeds 30° threshold)
        {
            "pair_key": "p4",
            "overpass_utc": "2026-01-15T20:30:00Z",
            "sensor_zenith_deg": 38.0,
            "center_bt_k": 241.0,
            "center_bt_c": -32.15,
            "error": None,
        },
    ]

    rec, status, reason = rank_and_select_passes(passes, max_zenith=30.0, zenith_tie_deg=5.0)
    assert status == "ok"
    assert rec is not None
    assert rec["pair_key"] == "p3"
    assert rec["is_recommended"] is True
    assert "更晚" in reason
    # All 4 passes must be retained
    assert len(passes) == 4
    p4 = next(p for p in passes if p["pair_key"] == "p4")
    assert p4["zenith_exceeded"] is True


def test_rank_passes_no_valid_center_bt():
    passes = [
        {
            "pair_key": "p1",
            "overpass_utc": "2026-01-15T16:54:00Z",
            "sensor_zenith_deg": 42.0,
            "center_bt_k": None,
            "center_bt_c": None,
            "window_min_c": -55.0,
            "error": None,
        }
    ]
    rec, status, msg = rank_and_select_passes(passes, max_zenith=30.0)
    assert rec is None
    assert status == "no_valid_pixel"
    assert "中心像元" in msg


# -------------------- Granule Pairing Tests --------------------


def _fake_granule(filename: str, begin_dt: str):
    class _FakeG(dict):
        def data_links(self):
            return [f"https://example.org/{filename}"]

    return _FakeG(
        umm={
            "GranuleUR": "LAADS:123",
            "TemporalExtent": {"RangeDateTime": {"BeginningDateTime": begin_dt}},
        }
    )


def test_pair_granules_by_timestamp():
    l1b = [
        _fake_granule("VJ102IMG.A2026015.1654.021.nc", "2026-01-15T16:54:00.000Z"),
        _fake_granule("VJ102IMG.A2026015.1836.021.nc", "2026-01-15T18:36:00.000Z"),
    ]
    geo = [
        _fake_granule("VJ103IMG.A2026015.1836.021.nc", "2026-01-15T18:36:00.000Z"),
    ]
    pairs = pair_granules(l1b, geo, satellite="noaa20", satellite_label="NOAA-20", source="archive")
    assert len(pairs) == 1
    assert pairs[0].pair_key == "A2026015.1836"
    assert pairs[0].satellite == "noaa20"
    assert pairs[0].satellite_label == "NOAA-20"
    assert pairs[0].l1b_granule_id.startswith("VJ102IMG.A2026015.1836")
    assert pairs[0].geo_granule_id.startswith("VJ103IMG.A2026015.1836")


def test_normalize_satellites_and_multi_sat_flask_validation(client):
    assert normalize_satellites(None) == ["noaa20"]
    assert normalize_satellites(["noaa21", "snpp", "noaa21"]) == ["noaa21", "snpp"]
    with pytest.raises(VIIRSError):
        normalize_satellites([])
    with pytest.raises(VIIRSError):
        normalize_satellites(["unknown_sat"])

    # API rejects empty or invalid satellites
    r_empty = client.post("/api/query", json={"lat": 52.0, "lon": 122.0, "date": "2026-01-15", "satellites": []})
    assert r_empty.status_code == 400
    r_bad = client.post("/api/query", json={"lat": 52.0, "lon": 122.0, "date": "2026-01-15", "satellites": ["aqua"]})
    assert r_bad.status_code == 400

    mock_svc = MagicMock()
    mock_svc.query.return_value = {
        "status": "ok",
        "summary_message": "ok",
        "query": {
            "lat": 46.8,
            "lon": 90.88,
            "date": "2024-02-17",
            "mode": "archive",
            "satellites": ["noaa20", "noaa21", "snpp"],
            "max_zenith": 30.0,
        },
        "source_used": "archive",
        "satellites_used": ["noaa20", "noaa21", "snpp"],
        "products_used": {"l1b": "VJ202IMG", "geo": "VJ203IMG"},
        "recommended": None,
        "passes": [],
    }
    client.application.extensions["viirs_service"] = mock_svc
    r_ok = client.post(
        "/api/query",
        json={
            "lat": 46.8,
            "lon": 90.88,
            "date": "2024-02-17",
            "mode": "archive",
            "satellites": ["noaa20", "noaa21", "snpp", "noaa20"],
        },
    )
    assert r_ok.status_code == 200
    assert mock_svc.query.call_args.kwargs["satellites"] == ["noaa20", "noaa21", "snpp"]


# -------------------- Flask API Tests --------------------


@pytest.fixture()
def client(tmp_path: Path):
    app = create_app(
        {
            "TESTING": True,
            "DATA_DIR": str(tmp_path / "data"),
            "DB_PATH": str(tmp_path / "test.db"),
        }
    )
    return app.test_client()


def test_flask_index_and_health(client):
    resp = client.get("/")
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)
    assert "VIIRS" in html
    assert "NOAA-20" in html
    assert "NOAA-21" in html
    assert "Suomi NPP" in html
    assert "CLDMSK" not in html

    h = client.get("/api/health")
    assert h.status_code == 200
    assert h.get_json()["status"] == "ok"


def test_flask_query_validation(client):
    bad_lat = client.post("/api/query", json={"lat": 120, "lon": 120, "date": "2026-01-15"})
    assert bad_lat.status_code == 400

    bad_mode = client.post(
        "/api/query", json={"lat": 52.0, "lon": 122.0, "date": "2026-01-15", "mode": "bad"}
    )
    assert bad_mode.status_code == 400

    for bad_date in ("20260115", "2026/01/15", "2026-1-5", "2026-02-30", ""):
        r = client.post("/api/query", json={"lat": 52.0, "lon": 122.0, "date": bad_date})
        assert r.status_code == 400, f"Expected 400 for date={bad_date!r}"


def test_flask_query_mock_success_and_history_and_favorites(client):
    mock_result = {
        "status": "ok",
        "summary_message": "选出最优轨次",
        "query": {
            "lat": 62.03,
            "lon": 129.73,
            "date": "2026-01-15",
            "mode": "archive",
            "max_zenith": 30.0,
            "keep_files": False,
        },
        "source_used": "archive",
        "products_used": {
            "l1b": "VJ102IMG",
            "geo": "VJ103IMG",
        },
        "recommended": {
            "pair_key": "A2026015.1654",
            "center_bt_c": -34.2,
            "center_bt_k": 238.95,
            "sensor_zenith_deg": 14.5,
        },
        "passes": [],
    }
    mock_svc = MagicMock()
    mock_svc.query.return_value = mock_result
    client.application.extensions["viirs_service"] = mock_svc

    resp = client.post(
        "/api/query",
        json={
            "lat": 62.03,
            "lon": 129.73,
            "date": "2026-01-15",
            "mode": "archive",
            "max_zenith": 30,
            "keep_files": False,
        },
    )
    assert resp.status_code == 200
    body = resp.get_json()
    assert body["status"] == "ok"
    assert body["history_id"] >= 1

    # History list & detail
    hist = client.get("/api/history").get_json()
    assert len(hist) == 1
    assert hist[0]["recommended_bt_c"] == -34.2

    detail = client.get(f"/api/history/{body['history_id']}").get_json()
    assert detail["result"]["recommended"]["center_bt_k"] == 238.95

    # Favorites CRUD
    fav_resp = client.post(
        "/api/favorites",
        json={"name": "雅库茨克", "lat": 62.03, "lon": 129.73, "note": "勒拿河谷"},
    )
    assert fav_resp.status_code == 201
    fav_id = fav_resp.get_json()["id"]
    favs = client.get("/api/favorites").get_json()
    assert len(favs) == 1
    assert favs[0]["name"] == "雅库茨克"

    del_resp = client.delete(f"/api/favorites/{fav_id}")
    assert del_resp.status_code == 200
    assert client.get("/api/favorites").get_json() == []


def test_flask_query_auth_and_no_data_errors(client):
    mock_svc = MagicMock()
    mock_svc.query.side_effect = EarthdataAuthError("缺少凭据")
    client.application.extensions["viirs_service"] = mock_svc
    r1 = client.post("/api/query", json={"lat": 52.0, "lon": 122.0, "date": "2026-01-15"})
    assert r1.status_code == 401
    assert r1.get_json()["error_type"] == "auth"

    mock_svc.query.side_effect = NoGranulesError("无数据")
    r2 = client.post("/api/query", json={"lat": 52.0, "lon": 122.0, "date": "2026-01-15"})
    assert r2.status_code == 404
    assert r2.get_json()["error_type"] == "no_data"


def test_open_nc_dataset_non_ascii_safe(tmp_path: Path):
    """Verify netCDF4 opening and subgroup xarray access work safely."""
    import netCDF4 as nc
    from viirs_core import _open_group_xr, open_nc_dataset

    nc_path = tmp_path / "VJ103IMG_中文路径测试.nc"
    ds = nc.Dataset("VJ103IMG_test.nc", "w", memory=0)
    g_geo = ds.createGroup("geolocation_data")
    g_geo.createDimension("y", 5)
    g_geo.createDimension("x", 5)
    v_lat = g_geo.createVariable("latitude", "f4", ("y", "x"))
    v_lon = g_geo.createVariable("longitude", "f4", ("y", "x"))
    v_lat[:] = np.full((5, 5), 62.0, dtype=np.float32)
    v_lon[:] = np.full((5, 5), 129.7, dtype=np.float32)
    nc_bytes = ds.close()
    nc_path.write_bytes(bytes(nc_bytes))

    with open_nc_dataset(nc_path) as nc_geo:
        ds_geo = _open_group_xr(nc_geo, "geolocation_data", mask_and_scale=True)
        assert np.isclose(float(ds_geo["latitude"].values[2, 2]), 62.0)
        assert nc_geo.isopen()


def test_range_locator_exact_match_and_minimal_chunks():
    """Verify column-guided secant locator finds exact nearest pixel reading minimal chunks."""
    import io
    import h5py
    from range_reader import _locate_best_chunk_and_pixel

    nrows, ncols = 640, 200  # 20 chunks of 32 lines
    chunk_h = 32
    # Slanted descending swath spanning 69°N -> 50°N
    row_lat = np.linspace(69.0, 50.0, nrows, dtype=np.float32)[:, None]
    col_tilt = np.linspace(-1.5, 1.5, ncols, dtype=np.float32)[None, :]
    lat2d = row_lat + col_tilt
    lon2d = (
        np.linspace(120.0, 140.0, ncols, dtype=np.float32)[None, :]
        + np.linspace(-2.0, 2.0, nrows, dtype=np.float32)[:, None]
    )

    buf = io.BytesIO()
    with h5py.File(buf, "w") as hf:
        g = hf.create_group("geolocation_data")
        g.create_dataset("latitude", data=lat2d, chunks=(chunk_h, ncols), compression="gzip")
        g.create_dataset("longitude", data=lon2d, chunks=(chunk_h, ncols), compression="gzip")

    buf.seek(0)
    with h5py.File(buf, "r") as hf:
        target_lat, target_lon = 62.03, 129.73
        r_true, c_true = np.unravel_index(
            np.argmin(
                (lat2d - target_lat) ** 2
                + ((lon2d - target_lon) * np.cos(np.radians(target_lat))) ** 2
            ),
            lat2d.shape,
        )
        # Deliberately pass a WRONG initial hint (opposite end of swath!) to prove robustness.
        r_got, c_got, dist_km, cache = _locate_best_chunk_and_pixel(
            hf["geolocation_data/latitude"],
            hf["geolocation_data/longitude"],
            target_lat,
            target_lon,
            initial_chunk_hint=18,
        )
        assert abs(r_got - int(r_true)) <= 1
        assert abs(c_got - int(c_true)) <= 1
        assert dist_km < 5.0
        # Should read far fewer than all 20 chunks!
        assert len(cache) <= 8


def test_flask_query_fetch_mode_validation_and_forwarding(client):
    bad = client.post(
        "/api/query",
        json={"lat": 62.0, "lon": 129.7, "date": "2026-01-15", "fetch_mode": "invalid"},
    )
    assert bad.status_code == 400

    mock_svc = MagicMock()
    mock_svc.query.return_value = {
        "status": "ok",
        "summary_message": "ok",
        "query": {
            "lat": 62.0,
            "lon": 129.7,
            "date": "2026-01-15",
            "mode": "archive",
            "max_zenith": 30.0,
            "keep_files": False,
            "fetch_mode": "range",
        },
        "source_used": "archive",
        "products_used": {"l1b": "VJ102IMG", "geo": "VJ103IMG"},
        "recommended": None,
        "passes": [],
        "traffic": {"fetch_mode": "range", "downloaded_mb": 6.4, "full_size_mb": 280.0, "saved_pct": 97.7},
    }
    client.application.extensions["viirs_service"] = mock_svc
    resp = client.post(
        "/api/query",
        json={"lat": 62.0, "lon": 129.7, "date": "2026-01-15", "fetch_mode": "range"},
    )
    assert resp.status_code == 200
    assert resp.get_json()["traffic"]["saved_pct"] == 97.7
    assert mock_svc.query.call_args.kwargs["fetch_mode"] == "range"


def test_flask_api_errors_always_return_json(client):
    r404 = client.get("/api/nonexistent")
    assert r404.status_code == 404
    assert r404.is_json
    assert "error" in r404.get_json()


def test_window_min_returns_exact_coldest_pixel_coords():
    """Verify analyze_pass_datasets returns exact (lat, lon) of coldest and warmest pixels."""
    ds_obs, ds_geo = _make_synthetic_pass_datasets(
        target_lat=62.0,
        target_lon=129.7,
        center_bt_k=248.15,
        surrounding_bt_k=250.15,
    )
    # Plant an extreme cold pixel (2S, 3E) and an extreme warm pixel (3N, 2W)
    lut_vals = ds_obs["I05_brightness_temperature_lut"].values
    cold_k = 231.15
    warm_k = 266.15
    cold_idx = int(np.argmin(np.abs(lut_vals - cold_k)))
    warm_idx = int(np.argmin(np.abs(lut_vals - warm_k)))
    ny, nx = ds_obs["I05"].shape
    cold_r, cold_c = ny // 2 - 2, nx // 2 + 3
    warm_r, warm_c = ny // 2 + 3, nx // 2 - 2
    i05_mod = ds_obs["I05"].values.copy()
    i05_mod[cold_r, cold_c] = cold_idx
    i05_mod[warm_r, warm_c] = warm_idx
    ds_obs["I05"].values[:] = i05_mod

    expected_cold_lat = float(ds_geo["latitude"].values[cold_r, cold_c])
    expected_cold_lon = float(ds_geo["longitude"].values[cold_r, cold_c])
    expected_warm_lat = float(ds_geo["latitude"].values[warm_r, warm_c])
    expected_warm_lon = float(ds_geo["longitude"].values[warm_r, warm_c])

    res = analyze_pass_datasets(
        ds_obs=ds_obs,
        ds_geo=ds_geo,
        target_lat=62.0,
        target_lon=129.7,
        pair_key="A2026015.1654",
        overpass_utc="2026-01-15T16:54:00Z",
        window_radius_km=2.5,
    )
    assert np.isclose(res["window_min_k"], cold_k, atol=0.05)
    assert np.isclose(res["window_min_c"], cold_k - 273.15, atol=0.05)
    assert np.isclose(res["window_min_lat"], expected_cold_lat, atol=1e-4)
    assert np.isclose(res["window_min_lon"], expected_cold_lon, atol=1e-4)
    assert res["window_min_distance_km"] > 0.0

    assert np.isclose(res["window_max_k"], warm_k, atol=0.05)
    assert np.isclose(res["window_max_c"], warm_k - 273.15, atol=0.05)
    assert np.isclose(res["window_max_lat"], expected_warm_lat, atol=1e-4)
    assert np.isclose(res["window_max_lon"], expected_warm_lon, atol=1e-4)
    assert res["window_max_distance_km"] > 0.0


def test_i05_quality_flags_and_uncertainty_decoding():
    qf_attrs = {
        "flag_masks": np.array([1, 2, 4, 8, 256, 512, 1024, 2048, 4096], dtype=np.uint16),
        "flag_meanings": (
            b"Substitute_Cal Out_of_Range Saturation Temp_not_Nominal "
            b"Bowtie_Deleted Missing_EV Cal_Fail Dead_Detector Noisy_Detector"
        ),
    }
    good = decode_i05_quality_flags(np.uint16(0), qf_attrs)
    assert good == {"value": 0, "is_good": True, "flags": []}

    bad = decode_i05_quality_flags(np.uint16(1 | 4096), qf_attrs)
    assert bad["is_good"] is False
    assert bad["flags"] == ["Substitute_Cal", "Noisy_Detector"]

    unc_attrs = {
        "_FillValue": np.int8(-1),
        "valid_min": np.uint16(0),
        "valid_max": np.uint16(127),
        "scale_factor": np.float32(0.006138),
    }
    assert decode_i05_uncertainty_pct(np.int8(-1), unc_attrs) == (None, None)
    idx0, pct0 = decode_i05_uncertainty_pct(np.int8(0), unc_attrs)
    assert idx0 == 0 and pct0 == 1.0
    idx10, pct10 = decode_i05_uncertainty_pct(np.int8(10), unc_attrs)
    assert idx10 == 10 and np.isclose(pct10, 1.61, atol=0.01)

    # Integration with analyze_pass_datasets
    ds_obs, ds_geo = _make_synthetic_pass_datasets(
        center_bt_k=245.15, surrounding_bt_k=248.15
    )
    ny, nx = ds_obs["I05"].shape
    qf_arr = np.zeros((ny, nx), dtype=np.uint16)
    qf_arr[ny // 2, nx // 2] = 4096  # center flagged as Noisy_Detector
    unc_arr = np.full((ny, nx), 8, dtype=np.int8)
    ds_obs["I05_quality_flags"] = (("number_of_lines", "number_of_pixels"), qf_arr, qf_attrs)
    ds_obs["I05_uncert_index"] = (("number_of_lines", "number_of_pixels"), unc_arr, unc_attrs)

    res = analyze_pass_datasets(
        ds_obs=ds_obs,
        ds_geo=ds_geo,
        target_lat=62.0,
        target_lon=129.7,
        pair_key="A2026015.1654",
        overpass_utc="2026-01-15T16:54:00Z",
    )
    assert res["center_qf_is_good"] is False
    assert res["center_qf_flags"] == ["Noisy_Detector"]
    assert res["center_uncert_index"] == 8
    assert np.isclose(res["center_uncert_pct"], 1.39, atol=0.01)
    assert res["window_min_qf_is_good"] is False  # center is the coldest pixel
    assert res["window_max_qf_is_good"] is True
    assert res["window_bad_qf_count"] == 1


def test_flask_clear_history_keeps_favorites_and_validates_radius(client):
    bad_r = client.post(
        "/api/query",
        json={"lat": 62.0, "lon": 129.7, "date": "2026-01-15", "window_radius_km": 99},
    )
    assert bad_r.status_code == 400

    # Add a favorite and two history entries
    client.post("/api/favorites", json={"name": "测试点", "lat": 62.0, "lon": 129.7})
    mock_svc = MagicMock()
    mock_svc.query.return_value = {
        "status": "ok",
        "summary_message": "ok",
        "query": {"lat": 62.0, "lon": 129.7, "date": "2026-01-15", "mode": "archive", "max_zenith": 30.0, "window_radius_km": 5.0},
        "source_used": "archive",
        "products_used": {},
        "recommended": None,
        "passes": [],
    }
    client.application.extensions["viirs_service"] = mock_svc
    client.post("/api/query", json={"lat": 62.0, "lon": 129.7, "date": "2026-01-15", "window_radius_km": 5.0})
    client.post("/api/query", json={"lat": 62.0, "lon": 129.7, "date": "2026-01-16", "window_radius_km": 5.0})
    assert mock_svc.query.call_args.kwargs["window_radius_km"] == 5.0

    health_before = client.get("/api/health").get_json()
    assert health_before["history_count"] == 2
    assert health_before["db_size_bytes"] > 0

    clr = client.delete("/api/history")
    assert clr.status_code == 200
    assert clr.get_json()["cleared"] is True
    assert clr.get_json()["deleted_count"] == 2
    assert clr.get_json()["history_count"] == 0
    assert clr.get_json()["favorites_count"] == 1


# -------------------- Multi-day Average Tests --------------------


def test_multiday_outlier_filtering_and_daily_min_fallback():
    """Verify:
    - Hard physical outlier (-273°C) is rejected and falls back to next-coldest pass.
    - Temporal MAD outlier (-92°C) is rejected and falls back to next-coldest pass.
    - Bad quality flag (Noisy_Detector) is rejected and falls back.
    - A day where ALL passes are anomalous is excluded from the mean.
    - Coldest-mean and warmest-mean grid cells are located accurately.
    """
    from multiday import aggregate_multiday_grid, build_local_grid

    grid = build_local_grid(49.6715, 96.8394, window_radius_km=1.0, spacing_km=0.375)
    n_cells = grid["n_cells"]
    c_idx = grid["center_idx"]
    # Pick distinct cells for coldest-mean and warmest-mean
    cold_idx = 0 if c_idx != 0 else 1
    warm_idx = n_cells - 1 if c_idx != n_cells - 1 else n_cells - 2

    all_dates = [f"2026-01-{d:02d}" for d in range(1, 9)]  # 8 days

    def _make_rec(date_str, tag, bt_c_fill, override=None, qf_override=None):
        bt_k = np.full(n_cells, bt_c_fill + 273.15, dtype=np.float64)
        bt_k[cold_idx] = (bt_c_fill - 6.0) + 273.15
        bt_k[warm_idx] = (bt_c_fill + 8.0) + 273.15
        if override:
            for ci, v in override.items():
                bt_k[ci] = v + 273.15
        qf = np.zeros(n_cells, dtype=np.int32)
        if qf_override:
            for ci, qv in qf_override.items():
                qf[ci] = qv
        return {
            "date": date_str,
            "pair_key": f"{date_str}.{tag}",
            "overpass_utc": f"{date_str}T{tag}:00Z",
            "satellite": "noaa20",
            "satellite_label": "NOAA-20",
            "source_used": "archive",
            "mapped": {
                "bt_k": bt_k,
                "zenith_deg": np.full(n_cells, 18.0, dtype=np.float64),
                "qf_val": qf,
                "uncert_idx": np.zeros(n_cells, dtype=np.int16),
                "uncert_pct": np.full(n_cells, 1.0, dtype=np.float64),
                "snap_dist_km": np.full(n_cells, 0.15, dtype=np.float64),
                "qf_attrs": {},
                "unc_attrs": {},
            },
        }

    records = [
        # Days 1-5: normal baseline around -30°C for center (two passes on Day 1: -28 and -32 -> pick -32)
        _make_rec("2026-01-01", "1800", -28.0),
        _make_rec("2026-01-01", "1940", -32.0),
        _make_rec("2026-01-02", "1900", -30.0),
        _make_rec("2026-01-03", "1900", -29.0),
        _make_rec("2026-01-04", "1900", -31.0),
        _make_rec("2026-01-05", "1900", -30.0),
        # Day 6: pass1 has -273°C physical glitch on center -> MUST fall back to pass2 (-30°C)
        _make_rec("2026-01-06", "1800", -26.0, override={c_idx: -273.0}),
        _make_rec("2026-01-06", "1940", -30.0),
        # Day 7: pass1 has -92°C temporal MAD outlier (within [-100,60]!) -> MUST fall back to pass2 (-28°C)
        #        and pass2 has bad QF on center -> falls back to pass3 (-27°C)
        _make_rec("2026-01-07", "1700", -25.0, override={c_idx: -92.0}),
        _make_rec("2026-01-07", "1840", -28.0, qf_override={c_idx: 4096}),
        _make_rec("2026-01-07", "2020", -27.0),
        # Day 8: ALL passes anomalous on center -> Day 8 excluded for center!
        _make_rec("2026-01-08", "1800", -30.0, override={c_idx: -273.0}),
        _make_rec("2026-01-08", "1940", -30.0, override={c_idx: -95.0}),
    ]

    agg = aggregate_multiday_grid(
        grid=grid,
        all_dates=all_dates,
        pass_records=records,
        min_bt_c=-100.0,
        max_bt_c=60.0,
        filter_bad_qf=True,
        enable_temporal_filter=True,
        mad_z_threshold=3.5,
        min_deviation_k=20.0,
    )

    center = agg["center"]
    # Days 1..7 selected values for center: [-32, -30, -29, -31, -30, -30, -27] -> mean = -209/7 = -29.86
    assert center["valid_days"] == 7
    assert center["excluded_days"] == 1
    assert center["fallback_days"] == 2
    assert np.isclose(center["mean_bt_c"], -209.0 / 7.0, atol=0.02)

    assert agg["coldest_mean"]["cell_index"] == cold_idx
    assert agg["warmest_mean"]["cell_index"] == warm_idx
    assert agg["coldest_mean"]["mean_bt_c"] < center["mean_bt_c"]
    assert agg["warmest_mean"]["mean_bt_c"] > center["mean_bt_c"]
    assert agg["outlier_stats"]["physical_range_obs"] >= 2
    assert agg["outlier_stats"]["quality_flag_obs"] >= 1
    assert agg["outlier_stats"]["temporal_outlier_obs"] >= 2


def test_flask_multiday_validation_and_job_lifecycle(client):
    import time

    # Reject multiple satellites in multiday mode
    r_multi_sat = client.post(
        "/api/multiday",
        json={
            "lat": 49.6715,
            "lon": 96.8394,
            "start_date": "2026-01-01",
            "end_date": "2026-01-05",
            "satellites": ["noaa20", "noaa21"],
        },
    )
    assert r_multi_sat.status_code == 400

    # Reject end_date < start_date
    r_bad_order = client.post(
        "/api/multiday",
        json={
            "lat": 49.6715,
            "lon": 96.8394,
            "start_date": "2026-01-10",
            "end_date": "2026-01-05",
            "satellite": "noaa20",
        },
    )
    assert r_bad_order.status_code == 400

    # Mock runner for async job completion + history persistence
    def _fake_runner(**kwargs):
        cb = kwargs.get("progress_cb")
        if cb:
            cb({"phase": "fetch", "message": "done", "completed_passes": 2, "total_passes": 2, "downloaded_mb": 4.2})
        return {
            "query_type": "multiday",
            "status": "multiday_ok",
            "summary_message": "ok",
            "query": {
                "lat": kwargs["lat"],
                "lon": kwargs["lon"],
                "date": f"{kwargs['start_date']}~{kwargs['end_date']}",
                "start_date": kwargs["start_date"],
                "end_date": kwargs["end_date"],
                "mode": kwargs["mode"],
                "max_zenith": kwargs["max_zenith"],
                "satellite": kwargs["satellite"],
            },
            "satellite": kwargs["satellite"],
            "satellite_label": "NOAA-20",
            "source_used": "archive",
            "pass_count": 2,
            "recommended": {"center_bt_c": -31.5, "center_bt_k": 241.65},
            "center": {"mean_bt_c": -31.5, "mean_bt_k": 241.65, "valid_days": 5},
        }

    client.application.extensions["multiday_runner"] = _fake_runner
    r_start = client.post(
        "/api/multiday",
        json={
            "lat": 49.6715,
            "lon": 96.8394,
            "start_date": "2026-01-01",
            "end_date": "2026-01-05",
            "satellite": "noaa20",
            "mode": "archive",
        },
    )
    assert r_start.status_code == 202
    job_id = r_start.get_json()["job_id"]

    job = None
    for _ in range(30):
        r_poll = client.get(f"/api/multiday/{job_id}")
        assert r_poll.status_code == 200
        job = r_poll.get_json()
        if job["status"] == "done":
            break
        time.sleep(0.05)

    assert job is not None and job["status"] == "done"
    assert job["result"]["center"]["mean_bt_c"] == -31.5
    hist = client.get("/api/history").get_json()
    assert len(hist) == 1
    assert hist[0]["target_date"] == "2026-01-01~2026-01-05"
    assert hist[0]["pass_count"] == 2


def test_patch_cache_roundtrip_covering_and_clear_api(tmp_path: Path, client):
    from patch_cache import PatchCache

    pc = PatchCache(tmp_path / "pc")
    ds_obs, ds_geo = _make_synthetic_pass_datasets(
        target_lat=49.6715, target_lon=96.8394, center_bt_k=232.15, surrounding_bt_k=235.15
    )
    ny, nx = ds_obs["I05"].shape
    ds_obs["I05_quality_flags"] = (
        ("number_of_lines", "number_of_pixels"),
        np.zeros((ny, nx), dtype=np.uint16),
        {"flag_masks": np.array([1, 4096], dtype=np.uint16), "flag_meanings": b"Substitute_Cal Noisy_Detector"},
    )
    ds_obs["I05_uncert_index"] = (
        ("number_of_lines", "number_of_pixels"),
        np.full((ny, nx), 5, dtype=np.int8),
        {"_FillValue": np.int8(-1), "valid_min": 0, "valid_max": 127, "scale_factor": 0.006138},
    )

    pc.save(
        satellite="noaa20",
        source="archive",
        pair_key="A2026001.1900",
        target_lat=49.6715,
        target_lon=96.8394,
        window_radius_km=5.0,
        ds_obs=ds_obs,
        ds_geo=ds_geo,
    )
    st = pc.stats()
    assert st["patch_cache_count"] == 1
    assert st["patch_cache_size_bytes"] > 0

    # Exact hit
    loaded = pc.load(
        satellite="noaa20",
        source="archive",
        pair_key="A2026001.1900",
        target_lat=49.6715,
        target_lon=96.8394,
        window_radius_km=5.0,
    )
    assert loaded is not None
    lo_obs, lo_geo = loaded
    assert np.array_equal(lo_obs["I05"].values, ds_obs["I05"].values)
    assert np.allclose(lo_geo["latitude"].values, ds_geo["latitude"].values)
    assert int(lo_obs["I05_uncert_index"].values[0, 0]) == 5
    assert "Noisy_Detector" in lo_obs["I05_quality_flags"].attrs["flag_meanings"]

    # Covering hit: smaller radius slightly shifted inside the 5 km cached patch
    cov = pc.load(
        satellite="noaa20",
        source="archive",
        pair_key="A2026001.1900",
        target_lat=49.6750,
        target_lon=96.8420,
        window_radius_km=2.5,
    )
    assert cov is not None

    # Miss: larger radius than cached coverage
    miss = pc.load(
        satellite="noaa20",
        source="archive",
        pair_key="A2026001.1900",
        target_lat=49.6715,
        target_lon=96.8394,
        window_radius_km=10.0,
    )
    assert miss is None

    # Clear API endpoint test
    client.application.extensions["patch_cache"] = pc
    h1 = client.get("/api/health").get_json()
    assert h1["patch_cache_count"] == 1
    clr = client.delete("/api/cache/patches")
    assert clr.status_code == 200
    assert clr.get_json()["deleted_count"] == 1
    assert clr.get_json()["patch_cache_count"] == 0

