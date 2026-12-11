"""SQLite 적재 허브: backend/weather_logs.db (없으면 자동 생성)."""
from __future__ import annotations

import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path

DB_PATH = Path(__file__).resolve().parent / "weather_logs.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS weather_logs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    temperature REAL    NOT NULL,
    condition   TEXT    NOT NULL,
    timestamp   TEXT    NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_weather_logs_timestamp ON weather_logs (timestamp);
"""


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    """DB 파일과 테이블이 없으면 생성."""
    with closing(_connect()) as conn, conn:
        conn.executescript(SCHEMA)


def insert_log(temperature: float, condition: str, timestamp: str | None = None) -> int:
    """기상 데이터 1건 적재 (파라미터 바인딩으로 SQL 인젝션 방지). 새 행의 id 반환."""
    ts = timestamp or datetime.now().isoformat(timespec="seconds")
    with closing(_connect()) as conn, conn:
        cur = conn.execute(
            "INSERT INTO weather_logs (temperature, condition, timestamp) VALUES (?, ?, ?)",
            (float(temperature), str(condition), ts),
        )
        return cur.lastrowid


def fetch_logs(limit: int = 50, offset: int = 0) -> list[dict]:
    """최신순 조회."""
    with closing(_connect()) as conn:
        rows = conn.execute(
            "SELECT id, temperature, condition, timestamp FROM weather_logs "
            "ORDER BY id DESC LIMIT ? OFFSET ?",
            (limit, offset),
        ).fetchall()
    return [dict(r) for r in rows]


def count_logs() -> int:
    with closing(_connect()) as conn:
        return conn.execute("SELECT COUNT(*) FROM weather_logs").fetchone()[0]
