"""Local SQLite persistence for query history."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class LocalStorage:
    """Thread-safe SQLite store for query history."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=15.0)
        conn.row_factory = sqlite3.Row
        return conn

    def init_db(self) -> None:
        with self._connect() as conn:
            conn.execute("DROP TABLE IF EXISTS favorites")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS query_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    lat REAL NOT NULL,
                    lon REAL NOT NULL,
                    target_date TEXT NOT NULL,
                    mode TEXT NOT NULL,
                    max_zenith REAL NOT NULL,
                    source_used TEXT,
                    recommended_bt_c REAL,
                    recommended_bt_k REAL,
                    status TEXT NOT NULL,
                    pass_count INTEGER NOT NULL DEFAULT 0,
                    summary TEXT NOT NULL DEFAULT '',
                    name TEXT NOT NULL DEFAULT '',
                    note TEXT NOT NULL DEFAULT '',
                    result_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
                """
            )
            columns = {row[1] for row in conn.execute("PRAGMA table_info(query_history)")}
            if "name" not in columns:
                conn.execute("ALTER TABLE query_history ADD COLUMN name TEXT NOT NULL DEFAULT ''")
            if "note" not in columns:
                conn.execute("ALTER TABLE query_history ADD COLUMN note TEXT NOT NULL DEFAULT ''")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS map_annotations (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    lat REAL NOT NULL,
                    lon REAL NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS saved_date_ranges (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    start_date TEXT NOT NULL,
                    end_date TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            conn.commit()

    # -------------------- Heatmap Annotations --------------------

    def list_annotations(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id, name, lat, lon, created_at, updated_at FROM map_annotations ORDER BY id"
            ).fetchall()
        return [dict(row) for row in rows]

    def create_annotation(self, name: str, lat: float, lon: float) -> dict[str, Any]:
        now = _utc_now_iso()
        with self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO map_annotations (name, lat, lon, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
                (name.strip(), float(lat), float(lon), now, now),
            )
            conn.commit()
            annotation_id = int(cur.lastrowid)
        return {"id": annotation_id, "name": name.strip(), "lat": float(lat), "lon": float(lon), "created_at": now, "updated_at": now}

    def update_annotation(self, annotation_id: int, name: str, lat: float, lon: float) -> bool:
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE map_annotations SET name = ?, lat = ?, lon = ?, updated_at = ? WHERE id = ?",
                (name.strip(), float(lat), float(lon), _utc_now_iso(), annotation_id),
            )
            conn.commit()
            return cur.rowcount > 0

    def delete_annotation(self, annotation_id: int) -> bool:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM map_annotations WHERE id = ?", (annotation_id,))
            conn.commit()
            return cur.rowcount > 0

    # -------------------- Saved Date Ranges --------------------

    def list_date_ranges(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id, name, start_date, end_date, created_at, updated_at FROM saved_date_ranges ORDER BY id DESC"
            ).fetchall()
        return [dict(row) for row in rows]

    def create_date_range(self, name: str, start_date: str, end_date: str) -> dict[str, Any]:
        now = _utc_now_iso()
        clean_name = name.strip()
        with self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO saved_date_ranges (name, start_date, end_date, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
                (clean_name, start_date.strip(), end_date.strip(), now, now),
            )
            conn.commit()
            range_id = int(cur.lastrowid)
        return {
            "id": range_id,
            "name": clean_name,
            "start_date": start_date.strip(),
            "end_date": end_date.strip(),
            "created_at": now,
            "updated_at": now,
        }

    def delete_date_range(self, range_id: int) -> bool:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM saved_date_ranges WHERE id = ?", (range_id,))
            conn.commit()
            return cur.rowcount > 0

    # -------------------- Query History --------------------

    def save_history(self, result: dict[str, Any]) -> dict[str, Any]:
        query = result.get("query", {})
        rec = result.get("recommended") or {}
        created_at = _utc_now_iso()

        raw_max_zen = query.get("max_zenith")
        record = {
            "lat": float(query.get("lat", 0.0)),
            "lon": float(query.get("lon", 0.0)),
            "target_date": str(query.get("date", "")),
            "mode": str(query.get("mode", "auto")),
            "max_zenith": float(raw_max_zen) if raw_max_zen is not None else 80.0,
            "source_used": result.get("source_used"),
            "recommended_bt_c": rec.get("center_bt_c"),
            "recommended_bt_k": rec.get("center_bt_k"),
            "status": str(result.get("status", "unknown")),
            "pass_count": int(result.get("pass_count", len(result.get("passes", [])))),
            "summary": str(result.get("summary_message", "")),
            "result_json": json.dumps(result, ensure_ascii=False),
            "created_at": created_at,
        }
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO query_history (
                    lat, lon, target_date, mode, max_zenith,
                    source_used, recommended_bt_c, recommended_bt_k,
                    status, pass_count, summary, result_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record["lat"],
                    record["lon"],
                    record["target_date"],
                    record["mode"],
                    record["max_zenith"],
                    record["source_used"],
                    record["recommended_bt_c"],
                    record["recommended_bt_k"],
                    record["status"],
                    record["pass_count"],
                    record["summary"],
                    record["result_json"],
                    record["created_at"],
                ),
            )
            conn.commit()
            history_id = cur.lastrowid

        return {
            "id": history_id,
            "lat": record["lat"],
            "lon": record["lon"],
            "target_date": record["target_date"],
            "mode": record["mode"],
            "max_zenith": record["max_zenith"],
            "source_used": record["source_used"],
            "recommended_bt_c": record["recommended_bt_c"],
            "recommended_bt_k": record["recommended_bt_k"],
            "status": record["status"],
            "pass_count": record["pass_count"],
            "summary": record["summary"],
            "created_at": record["created_at"],
        }

    def list_history(self, limit: int = 30) -> list[dict[str, Any]]:
        safe_limit = max(1, min(int(limit), 200))
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT id, lat, lon, target_date, mode, max_zenith,
                       source_used, recommended_bt_c, recommended_bt_k,
                       status, pass_count, summary, name, note, created_at
                FROM query_history
                ORDER BY id DESC
                LIMIT ?
                """,
                (safe_limit,),
            ).fetchall()
        return [dict(row) for row in rows]

    def update_history_metadata(self, history_id: int, name: str, note: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE query_history SET name = ?, note = ? WHERE id = ?",
                (name.strip(), note.strip(), history_id),
            )
            conn.commit()
            return cur.rowcount > 0

    def get_history(self, history_id: int) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM query_history WHERE id = ?",
                (history_id,),
            ).fetchone()
        if row is None:
            return None
        data = dict(row)
        data["result"] = json.loads(data.pop("result_json"))
        return data

    def delete_history(self, history_id: int) -> bool:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM query_history WHERE id = ?", (history_id,))
            conn.commit()
            return cur.rowcount > 0

    def clear_history(self) -> int:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM query_history")
            deleted = int(cur.rowcount or 0)
            conn.commit()
        # Reclaim freed disk space
        with self._connect() as conn:
            conn.execute("VACUUM")
        return deleted

    def stats(self) -> dict[str, int]:
        with self._connect() as conn:
            h_cnt = int(conn.execute("SELECT COUNT(*) FROM query_history").fetchone()[0])
        size_bytes = self.db_path.stat().st_size if self.db_path.is_file() else 0
        return {
            "history_count": h_cnt,
            "db_size_bytes": size_bytes,
        }
