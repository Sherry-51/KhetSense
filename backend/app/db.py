"""SQLite persistence layer (stdlib sqlite3, no ORM)."""

from __future__ import annotations

import json
import math
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from .crops import CropProfile

SCHEMA = """
CREATE TABLE IF NOT EXISTS crops (
    id              TEXT PRIMARY KEY,
    name            TEXT NOT NULL,
    icon            TEXT NOT NULL,
    description     TEXT NOT NULL,
    moisture_min    REAL NOT NULL,
    moisture_target REAL NOT NULL,
    temp_min        REAL NOT NULL,
    temp_max        REAL NOT NULL,
    sort_order      INTEGER NOT NULL DEFAULT 0,
    builtin         INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS telemetry (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    ts            REAL NOT NULL,
    soil_moisture REAL NOT NULL,
    temperature   REAL NOT NULL,
    humidity      REAL NOT NULL,
    tank_level    REAL NOT NULL,
    pump_on       INTEGER NOT NULL,
    mode          TEXT NOT NULL,
    crop_id       TEXT NOT NULL,
    reason_code   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_telemetry_ts ON telemetry(ts);

CREATE TABLE IF NOT EXISTS events (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    ts       REAL NOT NULL,
    severity TEXT NOT NULL,
    code     TEXT NOT NULL,
    message  TEXT NOT NULL,
    data     TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_events_ts ON events(ts);

CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


def _row_to_crop(row: sqlite3.Row) -> CropProfile:
    return CropProfile(
        id=row["id"],
        name=row["name"],
        icon=row["icon"],
        description=row["description"],
        moisture_min=row["moisture_min"],
        moisture_target=row["moisture_target"],
        temp_min=row["temp_min"],
        temp_max=row["temp_max"],
        sort_order=row["sort_order"],
        builtin=bool(row["builtin"]),
    )


def _row_to_event(row: sqlite3.Row) -> dict[str, Any]:
    try:
        data = json.loads(row["data"] or "{}")
    except (TypeError, ValueError):
        data = {}
    return {
        "id": row["id"],
        "ts": row["ts"],
        "severity": row["severity"],
        "code": row["code"],
        "message": row["message"],
        "data": data,
    }


class Database:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.path, timeout=10.0)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def init(self) -> None:
        with self._connect() as conn:
            conn.executescript(SCHEMA)

    # ── Crops ────────────────────────────────────────────────────────────────
    def seed_crops(self, crops: list[CropProfile]) -> None:
        """Insert built-in crops if they don't exist yet (existing rows are kept)."""
        with self._connect() as conn:
            conn.executemany(
                """
                INSERT OR IGNORE INTO crops
                    (id, name, icon, description, moisture_min, moisture_target,
                     temp_min, temp_max, sort_order, builtin)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        c.id, c.name, c.icon, c.description, c.moisture_min,
                        c.moisture_target, c.temp_min, c.temp_max, c.sort_order,
                        int(c.builtin),
                    )
                    for c in crops
                ],
            )

    def list_crops(self) -> list[CropProfile]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM crops ORDER BY sort_order, name").fetchall()
        return [_row_to_crop(r) for r in rows]

    def get_crop(self, crop_id: str) -> CropProfile | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM crops WHERE id = ?", (crop_id,)).fetchone()
        return _row_to_crop(row) if row else None

    # ── Settings (key/value) ─────────────────────────────────────────────────
    def get_setting(self, key: str) -> str | None:
        with self._connect() as conn:
            row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else None

    def set_setting(self, key: str, value: str) -> None:
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, value),
            )

    def get_json_setting(self, key: str) -> Any | None:
        raw = self.get_setting(key)
        if raw is None:
            return None
        try:
            return json.loads(raw)
        except ValueError:
            return None

    def set_json_setting(self, key: str, value: Any) -> None:
        self.set_setting(key, json.dumps(value, separators=(",", ":")))

    # ── Telemetry ────────────────────────────────────────────────────────────
    def insert_telemetry(
        self,
        *,
        ts: float,
        soil_moisture: float,
        temperature: float,
        humidity: float,
        tank_level: float,
        pump_on: bool,
        mode: str,
        crop_id: str,
        reason_code: str,
    ) -> int:
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO telemetry
                    (ts, soil_moisture, temperature, humidity, tank_level,
                     pump_on, mode, crop_id, reason_code)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    ts, soil_moisture, temperature, humidity, tank_level,
                    int(bool(pump_on)), mode, crop_id, reason_code,
                ),
            )
            return int(cur.lastrowid or 0)

    def last_telemetry(self) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM telemetry ORDER BY id DESC LIMIT 1").fetchone()
        if row is None:
            return None
        result = dict(row)
        result["pump_on"] = bool(result["pump_on"])
        return result

    def history(self, since_ts: float, max_points: int = 600) -> list[dict[str, Any]]:
        """Telemetry rows since `since_ts` (oldest → newest), downsampled to `max_points` buckets."""
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT ts, soil_moisture, tank_level, temperature, humidity, pump_on, mode
                FROM telemetry WHERE ts >= ? ORDER BY ts ASC
                """,
                (since_ts,),
            ).fetchall()
        points = [
            {
                "ts": r["ts"],
                "soil_moisture": r["soil_moisture"],
                "tank_level": r["tank_level"],
                "temperature": r["temperature"],
                "humidity": r["humidity"],
                "pump_on": bool(r["pump_on"]),
                "mode": r["mode"],
            }
            for r in rows
        ]
        if len(points) <= max_points or max_points <= 0:
            return points

        bucket_size = math.ceil(len(points) / max_points)
        out: list[dict[str, Any]] = []
        for i in range(0, len(points), bucket_size):
            chunk = points[i : i + bucket_size]
            n = len(chunk)
            out.append(
                {
                    "ts": sum(p["ts"] for p in chunk) / n,
                    "soil_moisture": round(sum(p["soil_moisture"] for p in chunk) / n, 2),
                    "tank_level": round(sum(p["tank_level"] for p in chunk) / n, 2),
                    "temperature": round(sum(p["temperature"] for p in chunk) / n, 2),
                    "humidity": round(sum(p["humidity"] for p in chunk) / n, 2),
                    "pump_on": any(p["pump_on"] for p in chunk),
                    "mode": chunk[-1]["mode"],
                }
            )
        return out

    def prune_telemetry(self, before_ts: float) -> int:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM telemetry WHERE ts < ?", (before_ts,))
            return int(cur.rowcount or 0)

    # ── Events ───────────────────────────────────────────────────────────────
    def insert_event(
        self, *, ts: float, severity: str, code: str, message: str, data: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        payload = json.dumps(data or {}, separators=(",", ":"))
        with self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO events (ts, severity, code, message, data) VALUES (?, ?, ?, ?, ?)",
                (ts, severity, code, message, payload),
            )
            event_id = int(cur.lastrowid or 0)
        return {
            "id": event_id,
            "ts": ts,
            "severity": severity,
            "code": code,
            "message": message,
            "data": data or {},
        }

    def list_events(self, limit: int = 30) -> list[dict[str, Any]]:
        limit = max(1, min(int(limit), 500))
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM events ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        return [_row_to_event(r) for r in rows]

    def prune_events(self, before_ts: float) -> int:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM events WHERE ts < ?", (before_ts,))
            return int(cur.rowcount or 0)
