"""Local SQLite persistence for favorite locations and query history."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class LocalStorage:
    """Thread-safe SQLite store for favorites and query history."""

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
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS favorites (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    lat REAL NOT NULL,
                    lon REAL NOT NULL,
                    note TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                )
                """
            )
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
                    result_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
                """
            )
            conn.commit()

    # -------------------- Favorites --------------------

    def list_favorites(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id, name, lat, lon, note, created_at "
                "FROM favorites ORDER BY id DESC"
            ).fetchall()
        return [dict(row) for row in rows]

    def add_favorite(
        self, name: str, lat: float, lon: float, note: str = ""
    ) -> dict[str, Any]:
        created_at = _utc_now_iso()
        with self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO favorites (name, lat, lon, note, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (name.strip(), float(lat), float(lon), note.strip(), created_at),
            )
            conn.commit()
            fav_id = cur.lastrowid
        return {
            "id": fav_id,
            "name": name.strip(),
            "lat": float(lat),
            "lon": float(lon),
            "note": note.strip(),
            "created_at": created_at,
        }

    def delete_favorite(self, fav_id: int) -> bool:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM favorites WHERE id = ?", (fav_id,))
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
                       status, pass_count, summary, created_at
                FROM query_history
                ORDER BY id DESC
                LIMIT ?
                """,
                (safe_limit,),
            ).fetchall()
        return [dict(row) for row in rows]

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
            f_cnt = int(conn.execute("SELECT COUNT(*) FROM favorites").fetchone()[0])
        size_bytes = self.db_path.stat().st_size if self.db_path.is_file() else 0
        return {
            "history_count": h_cnt,
            "favorites_count": f_cnt,
            "db_size_bytes": size_bytes,
        }
