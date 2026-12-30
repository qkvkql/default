"""Local Flask web application for querying NOAA-20 / VIIRS nighttime Band I5 BT."""

from __future__ import annotations

import os
import re
import threading
import uuid
from datetime import date as date_type
from pathlib import Path
from typing import Any

import psutil
from dotenv import load_dotenv
from flask import Flask, jsonify, render_template, request
from werkzeug.exceptions import HTTPException

from multiday import MAX_MULTIDAY_SPAN_DAYS, run_multiday_query
from patch_cache import PatchCache
from storage import LocalStorage
from viirs_core import (
    DEFAULT_SATELLITE,
    VALID_SATELLITE_IDS,
    EarthdataAuthError,
    NoGranulesError,
    VIIRSError,
    VIIRSQueryService,
    check_credentials_status,
)

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")


def _update_env_file(env_path: Path, updates: dict[str, str]) -> None:
    """Update or append key=value pairs in a .env file while preserving other lines."""
    lines: list[str] = []
    if env_path.is_file():
        lines = env_path.read_text(encoding="utf-8").splitlines()
    remaining = dict(updates)
    new_lines: list[str] = []
    for line in lines:
        stripped = line.strip()
        matched_key = None
        if stripped and not stripped.startswith("#") and "=" in stripped:
            key = stripped.split("=", 1)[0].strip()
            if key in remaining:
                matched_key = key
        if matched_key is not None:
            new_lines.append(f"{matched_key}={remaining.pop(matched_key)}")
        else:
            new_lines.append(line)
    for key, val in remaining.items():
        new_lines.append(f"{key}={val}")
    env_path.parent.mkdir(parents=True, exist_ok=True)
    env_path.write_text("\n".join(new_lines) + "\n", encoding="utf-8")


def _parse_grid_and_clip_params(payload: dict[str, Any]) -> dict[str, Any]:
    """Validate optional 51x51 locate-pixel grid, parent clip circle, and cache-only flags."""
    grid_half_cells: int | None = None
    raw_half = payload.get("grid_half_cells")
    if raw_half is not None and str(raw_half).strip() != "":
        try:
            half_float = float(raw_half)
            if not half_float.is_integer():
                raise ValueError("not integer")
            grid_half_cells = int(half_float)
        except (TypeError, ValueError) as exc:
            raise ValueError("grid_half_cells 必须是 1 到 100 之间的整数。") from exc
        if not (1 <= grid_half_cells <= 100):
            raise ValueError("grid_half_cells 必须在 1 到 100 之间。")

    clip_center_lat = payload.get("clip_center_lat")
    clip_center_lon = payload.get("clip_center_lon")
    clip_radius_km = payload.get("clip_radius_km")
    clip_vals = (clip_center_lat, clip_center_lon, clip_radius_km)
    if any(v is not None and str(v).strip() != "" for v in clip_vals):
        if not all(v is not None and str(v).strip() != "" for v in clip_vals):
            raise ValueError("clip_center_lat / clip_center_lon / clip_radius_km 必须同时提供。")
        try:
            clip_center_lat = float(clip_center_lat)
            clip_center_lon = float(clip_center_lon)
            clip_radius_km = float(clip_radius_km)
        except (TypeError, ValueError) as exc:
            raise ValueError("裁切边界参数必须是有效数字。") from exc
        if not (-90.0 <= clip_center_lat <= 90.0) or not (-180.0 <= clip_center_lon <= 180.0):
            raise ValueError("裁切中心经纬度超出合法范围。")
        if not (0.5 <= clip_radius_km <= 100.0):
            raise ValueError("裁切半径 clip_radius_km 必须在 0.5 到 100 km 之间。")
    else:
        clip_center_lat = None
        clip_center_lon = None
        clip_radius_km = None

    cache_only = bool(payload.get("cache_only", False))
    return {
        "grid_half_cells": grid_half_cells,
        "clip_center_lat": clip_center_lat,
        "clip_center_lon": clip_center_lon,
        "clip_radius_km": clip_radius_km,
        "cache_only": cache_only,
    }


def _read_system_network_counters() -> dict[str, int] | None:
    """Read aggregate OS interface counters, independent of the querying app."""
    try:
        counters = psutil.net_io_counters(pernic=False)
        if counters is None:
            return None
        return {"received_bytes": int(counters.bytes_recv), "sent_bytes": int(counters.bytes_sent)}
    except Exception:
        return None


def _system_network_delta(
    start: dict[str, int] | None, end: dict[str, int] | None
) -> dict[str, int] | None:
    if not start or not end:
        return None
    received = max(0, int(end["received_bytes"]) - int(start["received_bytes"]))
    sent = max(0, int(end["sent_bytes"]) - int(start["sent_bytes"]))
    return {"received_bytes": received, "sent_bytes": sent, "total_bytes": received + sent}


def create_app(test_config: dict[str, Any] | None = None) -> Flask:
    app = Flask(
        __name__,
        template_folder=str(BASE_DIR / "templates"),
        static_folder=str(BASE_DIR / "static"),
    )

    default_data_dir = Path(os.getenv("DATA_DIR", str(BASE_DIR / "data")))
    if not default_data_dir.is_absolute():
        default_data_dir = BASE_DIR / default_data_dir

    default_db_path = Path(os.getenv("DB_PATH", str(default_data_dir / "viirs_app.db")))
    if not default_db_path.is_absolute():
        default_db_path = BASE_DIR / default_db_path

    app.config.update(
        DATA_DIR=str(default_data_dir),
        DB_PATH=str(default_db_path),
        JSON_AS_ASCII=False,
    )
    if test_config:
        app.config.update(test_config)

    storage = LocalStorage(app.config["DB_PATH"])
    viirs_service = VIIRSQueryService(data_dir=Path(app.config["DATA_DIR"]))
    patch_cache = PatchCache(Path(app.config["DATA_DIR"]) / "patch_cache")

    app.extensions["storage"] = storage
    app.extensions["viirs_service"] = viirs_service
    app.extensions["patch_cache"] = patch_cache
    app.extensions["multiday_jobs"] = {}
    app.extensions["multiday_lock"] = threading.Lock()
    app.extensions["multiday_runner"] = run_multiday_query

    # Always return JSON for /api/* errors instead of Flask HTML error pages
    @app.errorhandler(HTTPException)
    def handle_http_exception(exc: HTTPException):
        if request.path.startswith("/api/"):
            return (
                jsonify({"error": exc.description or str(exc), "error_type": "http"}),
                exc.code or 500,
            )
        return exc

    @app.errorhandler(Exception)
    def handle_unexpected_exception(exc: Exception):
        if request.path.startswith("/api/"):
            return (
                jsonify({"error": f"服务器内部错误：{exc}", "error_type": "internal"}),
                500,
            )
        raise exc

    # -------------------- Pages --------------------

    @app.get("/")
    def index():
        return render_template("index.html")

    # -------------------- API: Health --------------------

    @app.get("/api/health")
    def api_health():
        cred = check_credentials_status()
        store: LocalStorage = app.extensions["storage"]
        pcache: PatchCache = app.extensions["patch_cache"]
        db_stats = store.stats()
        pc_stats = pcache.stats()
        return jsonify(
            {
                "status": "ok",
                "credentials_configured": cred["configured"],
                "credential_source": cred["source"],
                "data_dir": str(Path(app.config["DATA_DIR"]).resolve()),
                "db_path": str(Path(app.config["DB_PATH"]).resolve()),
                "db_size_bytes": db_stats["db_size_bytes"],
                "history_count": db_stats["history_count"],
                "patch_cache_count": pc_stats["patch_cache_count"],
                "patch_cache_size_bytes": pc_stats["patch_cache_size_bytes"],
            }
        )

    @app.get("/api/config/storage")
    def api_get_storage_config():
        store: LocalStorage = app.extensions["storage"]
        pcache: PatchCache = app.extensions["patch_cache"]
        data_dir_path = Path(app.config["DATA_DIR"]).resolve()
        db_path = Path(app.config["DB_PATH"]).resolve()
        env_path = Path(app.config.get("ENV_PATH") or (BASE_DIR / ".env"))
        return jsonify(
            {
                "data_dir": str(data_dir_path),
                "db_path": str(db_path),
                "patch_cache_dir": str(pcache.cache_dir.resolve()),
                "config_file": str(env_path),
                **store.stats(),
                **pcache.stats(),
            }
        )

    @app.put("/api/config/storage")
    def api_update_storage_config():
        payload = request.get_json(silent=True) or {}
        raw_dir = str(payload.get("data_dir", "")).strip().strip('"').strip("'")
        if not raw_dir:
            return jsonify({"error": "请提供有效的数据存储目录路径。"}), 400
        new_dir = Path(raw_dir).expanduser()
        if not new_dir.is_absolute():
            new_dir = BASE_DIR / new_dir
        try:
            new_dir = new_dir.resolve()
            new_dir.mkdir(parents=True, exist_ok=True)
            probe = new_dir / f".write_test_{uuid.uuid4().hex[:8]}"
            probe.write_text("ok", encoding="utf-8")
            probe.unlink()
        except OSError as exc:
            return jsonify({"error": f"无法创建或写入目录：{exc}"}), 400

        new_db_path = new_dir / "viirs_app.db"
        try:
            new_storage = LocalStorage(new_db_path)
            new_service = VIIRSQueryService(data_dir=new_dir)
            new_patch_cache = PatchCache(new_dir / "patch_cache")
        except Exception as exc:
            return jsonify({"error": f"初始化新存储目录失败：{exc}"}), 500

        app.config["DATA_DIR"] = str(new_dir)
        app.config["DB_PATH"] = str(new_db_path)
        app.extensions["storage"] = new_storage
        app.extensions["viirs_service"] = new_service
        app.extensions["patch_cache"] = new_patch_cache

        env_persisted = False
        should_write_env = (not app.config.get("TESTING")) or bool(app.config.get("ENV_PATH"))
        env_path = Path(app.config.get("ENV_PATH") or (BASE_DIR / ".env"))
        if should_write_env:
            try:
                _update_env_file(env_path, {"DATA_DIR": str(new_dir), "DB_PATH": str(new_db_path)})
                os.environ["DATA_DIR"] = str(new_dir)
                os.environ["DB_PATH"] = str(new_db_path)
                env_persisted = True
            except OSError as exc:
                return jsonify({"error": f"目录已切换，但写入配置文件失败：{exc}"}), 500

        return jsonify(
            {
                "updated": True,
                "data_dir": str(new_dir),
                "db_path": str(new_db_path),
                "patch_cache_dir": str(new_patch_cache.cache_dir.resolve()),
                "config_file": str(env_path),
                "env_persisted": env_persisted,
                **new_storage.stats(),
                **new_patch_cache.stats(),
            }
        )

    @app.get("/api/system-network")
    def api_system_network():
        return jsonify({"counters": _read_system_network_counters()})

    @app.delete("/api/cache/patches")
    def api_clear_patch_cache():
        pcache: PatchCache = app.extensions["patch_cache"]
        res = pcache.clear()
        return jsonify({"cleared": True, **res})

    # -------------------- API: Query --------------------

    @app.post("/api/query")
    def api_query():
        payload = request.get_json(silent=True) or {}

        # Validate coordinates
        try:
            lat = float(payload["lat"])
            lon = float(payload["lon"])
        except (KeyError, TypeError, ValueError):
            return jsonify({"error": "请提供有效的数字经纬度（lat 和 lon）。"}), 400

        if not (-90.0 <= lat <= 90.0):
            return jsonify({"error": "纬度必须在 -90 到 90 之间。"}), 400
        if not (-180.0 <= lon <= 180.0):
            return jsonify({"error": "经度必须在 -180 到 180 之间。"}), 400

        # Validate date strictly as YYYY-MM-DD
        date_str = str(payload.get("date", "")).strip()
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date_str):
            return jsonify({"error": "日期格式无效，请严格使用 YYYY-MM-DD（例如 2026-01-15）。"}), 400
        try:
            date_type.fromisoformat(date_str)
        except ValueError:
            return jsonify({"error": "日期无效（如月份或日期超出范围），请检查 YYYY-MM-DD。"}), 400

        # Validate mode
        mode = str(payload.get("mode", "auto")).strip().lower()
        if mode not in {"auto", "nrt", "archive"}:
            return jsonify({"error": "mode 仅支持 auto / nrt / archive。"}), 400

        # Validate satellites (multi-select list)
        raw_sats = payload.get("satellites", None)
        if raw_sats is None:
            satellites = [DEFAULT_SATELLITE]
        elif isinstance(raw_sats, str):
            satellites = [s.strip().lower() for s in raw_sats.split(",") if s.strip()]
        elif isinstance(raw_sats, list):
            satellites = [str(s).strip().lower() for s in raw_sats if str(s).strip()]
        else:
            return jsonify({"error": "satellites 参数格式无效，请传入卫星 ID 列表。"}), 400

        if not satellites:
            return jsonify({"error": "请至少选择一个卫星数据源。"}), 400
        invalid_sats = [s for s in satellites if s not in VALID_SATELLITE_IDS]
        if invalid_sats:
            return (
                jsonify(
                    {
                        "error": f"包含不支持的卫星：{', '.join(invalid_sats)}（仅支持 {', '.join(VALID_SATELLITE_IDS)}）。"
                    }
                ),
                400,
            )
        # Preserve order and deduplicate
        satellites = list(dict.fromkeys(satellites))

        # Validate max_zenith
        try:
            max_zenith = float(payload.get("max_zenith", 30.0))
        except (TypeError, ValueError):
            return jsonify({"error": "max_zenith 必须是有效数字。"}), 400
        if not (1.0 <= max_zenith <= 80.0):
            return jsonify({"error": "max_zenith 必须在 1 到 80 度之间。"}), 400

        keep_files = bool(payload.get("keep_files", False))
        drilldown = bool(payload.get("drilldown", False))
        fetch_mode = str(payload.get("fetch_mode", "range")).strip().lower()
        if fetch_mode not in {"range", "download"}:
            return jsonify({"error": "fetch_mode 仅支持 range / download。"}), 400

        try:
            window_radius_km = float(payload.get("window_radius_km", 2.5))
        except (TypeError, ValueError):
            return jsonify({"error": "window_radius_km 必须是有效数字。"}), 400
        if not (0.5 <= window_radius_km <= 100.0):
            return jsonify({"error": "搜索半径 window_radius_km 必须在 0.5 到 100 km 之间。"}), 400

        heatmap_grid_spacing_km = payload.get("heatmap_grid_spacing_km")
        if heatmap_grid_spacing_km is not None:
            try:
                heatmap_grid_spacing_km = float(heatmap_grid_spacing_km)
            except (TypeError, ValueError):
                return jsonify({"error": "heatmap_grid_spacing_km 必须是有效数字。"}), 400
            if not (0.375 <= heatmap_grid_spacing_km <= 10.0):
                return jsonify({"error": "heatmap_grid_spacing_km 必须在 0.375 到 10 km 之间。"}), 400

        try:
            clip_params = _parse_grid_and_clip_params(payload)
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400

        try:
            service: VIIRSQueryService = app.extensions["viirs_service"]
            result = service.query(
                lat=lat,
                lon=lon,
                target_date=date_str,
                mode=mode,
                satellites=satellites,
                max_zenith=max_zenith,
                keep_files=keep_files,
                fetch_mode=fetch_mode,
                window_radius_km=window_radius_km,
                heatmap_grid_spacing_km=heatmap_grid_spacing_km,
                **clip_params,
            )
        except EarthdataAuthError as exc:
            return jsonify({"error": str(exc), "error_type": "auth"}), 401
        except NoGranulesError as exc:
            return jsonify({"error": str(exc), "error_type": "no_data"}), 404
        except VIIRSError as exc:
            return jsonify({"error": str(exc), "error_type": "viirs"}), 502
        except Exception as exc:  # pragma: no cover - safety net
            return (
                jsonify(
                    {
                        "error": f"查询处理过程中出现未预期错误：{exc}",
                        "error_type": "internal",
                    }
                ),
                500,
            )

        try:
            store: LocalStorage = app.extensions["storage"]
            if not drilldown:
                history_meta = store.save_history(result)
                result["history_id"] = history_meta["id"]
            return jsonify(result)
        except Exception as exc:
            return (
                jsonify(
                    {
                        "error": f"保存或序列化查询结果失败：{exc}",
                        "error_type": "internal",
                    }
                ),
                500,
            )

    # -------------------- API: Multi-day Average --------------------

    def _validate_iso_date(val: Any, field_name: str) -> str:
        s = str(val or "").strip()
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
            raise ValueError(f"{field_name}格式无效，请严格使用 YYYY-MM-DD。")
        try:
            date_type.fromisoformat(s)
        except ValueError as exc:
            raise ValueError(f"{field_name}无效，请检查月份和日期。") from exc
        return s

    @app.post("/api/multiday")
    def api_multiday_start():
        payload = request.get_json(silent=True) or {}

        try:
            lat = float(payload["lat"])
            lon = float(payload["lon"])
        except (KeyError, TypeError, ValueError):
            return jsonify({"error": "请提供有效的数字经纬度（lat 和 lon）。"}), 400
        if not (-90.0 <= lat <= 90.0) or not (-180.0 <= lon <= 180.0):
            return jsonify({"error": "经纬度超出合法范围。"}), 400

        try:
            start_date = _validate_iso_date(payload.get("start_date"), "开始日期")
            end_date = _validate_iso_date(payload.get("end_date"), "结束日期")
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400

        d0 = date_type.fromisoformat(start_date)
        d1 = date_type.fromisoformat(end_date)
        if d1 < d0:
            return jsonify({"error": "结束日期不能早于开始日期。"}), 400
        if (d1 - d0).days + 1 > MAX_MULTIDAY_SPAN_DAYS:
            return jsonify({"error": f"多日平均查询跨度最大支持 {MAX_MULTIDAY_SPAN_DAYS} 天。"}), 400

        # Strictly enforce SINGLE satellite in multi-day average mode
        raw_sats = payload.get("satellites")
        if isinstance(raw_sats, list):
            if len(raw_sats) != 1:
                return jsonify({"error": "多日平均模式下仅允许选择 1 颗 VIIRS 卫星。"}), 400
            satellite = str(raw_sats[0]).strip().lower()
        else:
            satellite = str(payload.get("satellite", DEFAULT_SATELLITE)).strip().lower()

        if satellite not in VALID_SATELLITE_IDS:
            return (
                jsonify(
                    {
                        "error": f"不支持的卫星：{satellite}（仅支持 {', '.join(VALID_SATELLITE_IDS)}）。"
                    }
                ),
                400,
            )

        mode = str(payload.get("mode", "auto")).strip().lower()
        if mode not in {"auto", "nrt", "archive"}:
            return jsonify({"error": "mode 仅支持 auto / nrt / archive。"}), 400

        try:
            window_radius_km = float(payload.get("window_radius_km", 2.5))
        except (TypeError, ValueError):
            return jsonify({"error": "window_radius_km 必须是有效数字。"}), 400
        if not (0.5 <= window_radius_km <= 100.0):
            return jsonify({"error": "搜索半径 window_radius_km 必须在 0.5 到 100 km 之间。"}), 400

        keep_files = bool(payload.get("keep_files", False))
        fetch_mode = str(payload.get("fetch_mode", "range")).strip().lower()
        if fetch_mode not in {"range", "download"}:
            return jsonify({"error": "fetch_mode 仅支持 range / download。"}), 400

        # Optional zenith filter (None by default in multi-day mode)
        raw_zen = payload.get("max_zenith", None)
        max_zenith: float | None = None
        if raw_zen is not None and str(raw_zen).strip() != "":
            try:
                max_zenith = float(raw_zen)
            except (TypeError, ValueError):
                return jsonify({"error": "max_zenith 必须是有效数字或留空。"}), 400
            if not (1.0 <= max_zenith <= 80.0):
                return jsonify({"error": "max_zenith 必须在 1 到 80 度之间。"}), 400

        try:
            min_bt_c = float(payload.get("min_bt_c", -100.0))
            max_bt_c = float(payload.get("max_bt_c", 60.0))
            mad_z_threshold = float(payload.get("mad_z_threshold", 3.5))
            min_deviation_k = float(payload.get("min_deviation_k", 20.0))
        except (TypeError, ValueError):
            return jsonify({"error": "异常值过滤参数必须是有效数字。"}), 400

        if min_bt_c >= max_bt_c:
            return jsonify({"error": "物理温度下限 min_bt_c 必须小于上限 max_bt_c。"}), 400
        if not (1.0 <= mad_z_threshold <= 10.0):
            return jsonify({"error": "MAD 阈值 mad_z_threshold 必须在 1 到 10 之间。"}), 400
        if not (5.0 <= min_deviation_k <= 60.0):
            return jsonify({"error": "最小偏离保护阈值 min_deviation_k 必须在 5 到 60 K 之间。"}), 400

        filter_bad_qf = bool(payload.get("filter_bad_qf", True))
        enable_temporal_filter = bool(payload.get("enable_temporal_filter", True))
        drilldown = bool(payload.get("drilldown", False))
        export_full_resolution = bool(payload.get("export_full_resolution", False))
        try:
            clip_params = _parse_grid_and_clip_params(payload)
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400

        job_id = uuid.uuid4().hex[:12]
        jobs: dict[str, Any] = app.extensions["multiday_jobs"]
        lock: threading.Lock = app.extensions["multiday_lock"]
        runner = app.extensions["multiday_runner"]
        store: LocalStorage = app.extensions["storage"]
        data_dir = Path(app.config["DATA_DIR"])

        with lock:
            # Prune old finished jobs to keep memory tiny
            if len(jobs) > 20:
                finished = [k for k, v in jobs.items() if v["status"] in {"done", "error"}]
                for k in finished[: len(jobs) - 20]:
                    jobs.pop(k, None)
            jobs[job_id] = {
                "job_id": job_id,
                "status": "running",
                "progress": {
                    "phase": "queued",
                    "message": "任务已创建，正在启动…",
                    "completed_passes": 0,
                    "total_passes": 0,
                    "downloaded_mb": 0.0,
                },
                "result": None,
                "error": None,
                "error_type": None,
                "release_result_after_status": export_full_resolution,
                "system_network_start": _read_system_network_counters(),
                "system_network_end": None,
            }

        def _update_progress(info: dict[str, Any]) -> None:
            with lock:
                if job_id in jobs:
                    jobs[job_id]["progress"] = dict(info)

        def _worker() -> None:
            try:
                res = runner(
                    data_dir=data_dir,
                    lat=lat,
                    lon=lon,
                    start_date=start_date,
                    end_date=end_date,
                    satellite=satellite,
                    mode=mode,
                    window_radius_km=window_radius_km,
                    fetch_mode=fetch_mode,
                    keep_files=keep_files,
                    min_bt_c=min_bt_c,
                    max_bt_c=max_bt_c,
                    filter_bad_qf=filter_bad_qf,
                    enable_temporal_filter=enable_temporal_filter,
                    mad_z_threshold=mad_z_threshold,
                    min_deviation_k=min_deviation_k,
                    max_zenith=max_zenith,
                    export_full_resolution=export_full_resolution,
                    **clip_params,
                    progress_cb=_update_progress,
                )
                if not drilldown:
                    hist_meta = store.save_history(res)
                    res["history_id"] = hist_meta["id"]
                with lock:
                    jobs[job_id]["status"] = "done"
                    jobs[job_id]["result"] = res
            except EarthdataAuthError as exc:
                with lock:
                    jobs[job_id]["status"] = "error"
                    jobs[job_id]["error"] = str(exc)
                    jobs[job_id]["error_type"] = "auth"
            except NoGranulesError as exc:
                with lock:
                    jobs[job_id]["status"] = "error"
                    jobs[job_id]["error"] = str(exc)
                    jobs[job_id]["error_type"] = "no_data"
            except VIIRSError as exc:
                with lock:
                    jobs[job_id]["status"] = "error"
                    jobs[job_id]["error"] = str(exc)
                    jobs[job_id]["error_type"] = "viirs"
            except Exception as exc:  # pragma: no cover - safety net
                with lock:
                    jobs[job_id]["status"] = "error"
                    jobs[job_id]["error"] = f"多日平均计算过程中出现未预期错误：{exc}"
                    jobs[job_id]["error_type"] = "internal"
            finally:
                with lock:
                    if job_id in jobs:
                        jobs[job_id]["system_network_end"] = _read_system_network_counters()

        t = threading.Thread(target=_worker, daemon=True)
        t.start()

        return jsonify({"job_id": job_id, "status": "running"}), 202

    @app.get("/api/multiday/<job_id>")
    def api_multiday_status(job_id: str):
        jobs: dict[str, Any] = app.extensions["multiday_jobs"]
        lock: threading.Lock = app.extensions["multiday_lock"]
        with lock:
            job = jobs.get(job_id)
            if job is None:
                return jsonify({"error": "未找到对应的多日平均任务。"}), 404
            snapshot = dict(job)
            if job.get("release_result_after_status") and job.get("status") == "done":
                job["result"] = None
                job["release_result_after_status"] = False
        network_end = snapshot.get("system_network_end") or _read_system_network_counters()
        snapshot["system_network"] = _system_network_delta(
            snapshot.get("system_network_start"), network_end
        )
        snapshot.pop("system_network_start", None)
        snapshot.pop("system_network_end", None)
        return jsonify(snapshot)

    # -------------------- API: History --------------------

    @app.get("/api/history")
    def api_list_history():
        limit = request.args.get("limit", 30)
        try:
            limit_int = int(limit)
        except ValueError:
            limit_int = 30
        store: LocalStorage = app.extensions["storage"]
        return jsonify(store.list_history(limit=limit_int))

    @app.get("/api/history/<int:history_id>")
    def api_get_history(history_id: int):
        store: LocalStorage = app.extensions["storage"]
        record = store.get_history(history_id)
        if record is None:
            return jsonify({"error": "历史记录不存在。"}), 404
        return jsonify(record)

    @app.put("/api/history/<int:history_id>")
    def api_update_history(history_id: int):
        payload = request.get_json(silent=True) or {}
        name = str(payload.get("name", ""))[:120]
        note = str(payload.get("note", ""))[:2000]
        store: LocalStorage = app.extensions["storage"]
        if not store.update_history_metadata(history_id, name, note):
            return jsonify({"error": "历史记录不存在。"}), 404
        return jsonify({"updated": True, "id": history_id, "name": name.strip(), "note": note.strip()})

    @app.delete("/api/history/<int:history_id>")
    def api_delete_history(history_id: int):
        store: LocalStorage = app.extensions["storage"]
        deleted = store.delete_history(history_id)
        if not deleted:
            return jsonify({"error": "历史记录不存在。"}), 404
        return jsonify({"deleted": True, "id": history_id})

    @app.delete("/api/history")
    def api_clear_history():
        store: LocalStorage = app.extensions["storage"]
        deleted_count = store.clear_history()
        return jsonify(
            {
                "cleared": True,
                "deleted_count": deleted_count,
                **store.stats(),
            }
        )

    # -------------------- API: Heatmap Annotations --------------------

    @app.get("/api/annotations")
    def api_list_annotations():
        store: LocalStorage = app.extensions["storage"]
        return jsonify(store.list_annotations())

    @app.post("/api/annotations")
    def api_create_annotation():
        payload = request.get_json(silent=True) or {}
        name = str(payload.get("name", "")).strip()[:120]
        try:
            lat, lon = float(payload.get("lat")), float(payload.get("lon"))
        except (TypeError, ValueError):
            return jsonify({"error": "注释坐标必须是有效的数字。"}), 400
        if not name:
            return jsonify({"error": "请填写注释名称。"}), 400
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            return jsonify({"error": "注释坐标超出经纬度范围。"}), 400
        store: LocalStorage = app.extensions["storage"]
        return jsonify(store.create_annotation(name, lat, lon)), 201

    @app.put("/api/annotations/<int:annotation_id>")
    def api_update_annotation(annotation_id: int):
        payload = request.get_json(silent=True) or {}
        name = str(payload.get("name", "")).strip()[:120]
        try:
            lat, lon = float(payload.get("lat")), float(payload.get("lon"))
        except (TypeError, ValueError):
            return jsonify({"error": "注释坐标必须是有效的数字。"}), 400
        if not name:
            return jsonify({"error": "请填写注释名称。"}), 400
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            return jsonify({"error": "注释坐标超出经纬度范围。"}), 400
        store: LocalStorage = app.extensions["storage"]
        if not store.update_annotation(annotation_id, name, lat, lon):
            return jsonify({"error": "注释不存在。"}), 404
        return jsonify({"updated": True, "id": annotation_id, "name": name, "lat": lat, "lon": lon})

    @app.delete("/api/annotations/<int:annotation_id>")
    def api_delete_annotation(annotation_id: int):
        store: LocalStorage = app.extensions["storage"]
        if not store.delete_annotation(annotation_id):
            return jsonify({"error": "注释不存在。"}), 404
        return jsonify({"deleted": True, "id": annotation_id})

    # -------------------- API: Saved Date Ranges --------------------

    @app.get("/api/date-ranges")
    def api_list_date_ranges():
        store: LocalStorage = app.extensions["storage"]
        return jsonify(store.list_date_ranges())

    @app.post("/api/date-ranges")
    def api_create_date_range():
        payload = request.get_json(silent=True) or {}
        name = str(payload.get("name", "")).strip()[:120]
        if not name:
            return jsonify({"error": "请填写日期范围名称。"}), 400
        try:
            start_date = _validate_iso_date(payload.get("start_date"), "开始日期")
            end_date = _validate_iso_date(payload.get("end_date"), "结束日期")
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
        if date_type.fromisoformat(end_date) < date_type.fromisoformat(start_date):
            return jsonify({"error": "结束日期不能早于开始日期。"}), 400
        store: LocalStorage = app.extensions["storage"]
        return jsonify(store.create_date_range(name, start_date, end_date)), 201

    @app.delete("/api/date-ranges/<int:range_id>")
    def api_delete_date_range(range_id: int):
        store: LocalStorage = app.extensions["storage"]
        if not store.delete_date_range(range_id):
            return jsonify({"error": "保存的日期范围不存在。"}), 404
        return jsonify({"deleted": True, "id": range_id})

    return app


app = create_app()


if __name__ == "__main__":
    host = os.getenv("FLASK_HOST", "127.0.0.1")
    port = int(os.getenv("FLASK_PORT", "5004"))
    print(f"Starting NOAA-20 / VIIRS I5 BT Web App at http://{host}:{port}")
    app.run(host=host, port=port, debug=False)
