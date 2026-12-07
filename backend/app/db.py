"""SQLite helpers. One connection per store instance, row factory = dict-like."""
from __future__ import annotations

import sqlite3
import time
from pathlib import Path

SCHEMA = Path(__file__).with_name("schema.sql")


def now() -> int:
    return int(time.time())


class Database:
    def __init__(self, path: str | Path):
        self.path = str(path)
        self.conn = sqlite3.connect(self.path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.executescript(SCHEMA.read_text(encoding="utf-8"))
        self.conn.commit()

    # -- plumbing ---------------------------------------------------------
    def execute(self, sql: str, params: tuple | dict = ()) -> sqlite3.Cursor:
        cur = self.conn.execute(sql, params)
        self.conn.commit()
        return cur

    def executemany(self, sql: str, rows) -> sqlite3.Cursor:
        cur = self.conn.executemany(sql, rows)
        self.conn.commit()
        return cur

    def query(self, sql: str, params: tuple | dict = ()) -> list[dict]:
        cur = self.conn.execute(sql, params)
        return [dict(r) for r in cur.fetchall()]

    def query_one(self, sql: str, params: tuple | dict = ()) -> dict | None:
        rows = self.query(sql, params)
        return rows[0] if rows else None

    def close(self) -> None:
        self.conn.close()

    # -- api bookkeeping --------------------------------------------------
    def log_call(self, endpoint: str, status: str, http_code: int | None = None,
                 api_code: int | None = None, message: str = "",
                 latency_ms: int | None = None) -> None:
        self.execute(
            "INSERT INTO api_calls(at, endpoint, status, http_code, api_code, message, latency_ms)"
            " VALUES(?,?,?,?,?,?,?)",
            (now(), endpoint, status, http_code, api_code, message[:500], latency_ms),
        )

    def calls_today(self) -> int:
        since = now() - 86400
        row = self.query_one(
            "SELECT COUNT(*) AS c FROM api_calls WHERE at >= ? AND status = 'live'", (since,)
        )
        return int(row["c"]) if row else 0

    def cache_get(self, key: str, ttl: int) -> tuple[str, int] | None:
        row = self.query_one("SELECT payload, fetched_at FROM api_cache WHERE cache_key = ?", (key,))
        if not row:
            return None
        if ttl >= 0 and now() - int(row["fetched_at"]) > ttl:
            return None
        return row["payload"], int(row["fetched_at"])

    def cache_get_any_age(self, key: str) -> tuple[str, int] | None:
        return self.cache_get(key, ttl=-1)

    def cache_put(self, key: str, endpoint: str, payload: str) -> None:
        self.execute(
            "INSERT INTO api_cache(cache_key, endpoint, payload, fetched_at) VALUES(?,?,?,?)"
            " ON CONFLICT(cache_key) DO UPDATE SET payload=excluded.payload,"
            " fetched_at=excluded.fetched_at, endpoint=excluded.endpoint",
            (key, endpoint, payload, now()),
        )
