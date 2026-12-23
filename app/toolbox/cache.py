"""Shared TTL cache; no SQLite transaction is held across a gateway request."""
import json
import time
from threading import RLock

SEARCH_TTL = 3600
VIDEO_TTL = 7 * 86400
_LOCKS = tuple(RLock() for _ in range(64))


def lock_for(kind, key):
    return _LOCKS[hash((kind, key)) % len(_LOCKS)]


def ensure_toolbox_schema(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS toolbox_cache (
        cache_type TEXT NOT NULL, cache_key TEXT NOT NULL, result_json TEXT NOT NULL,
        created_at REAL NOT NULL, expires_at REAL NOT NULL,
        PRIMARY KEY (cache_type, cache_key)
    )""")


class Cache:
    def __init__(self, conn):
        self.conn = conn

    def get(self, kind, key):
        row = self.conn.execute(
            "SELECT result_json, expires_at FROM toolbox_cache "
            "WHERE cache_type=? AND cache_key=? AND expires_at>?", (kind, key, time.time()),
        ).fetchone()
        return (json.loads(row[0]), row[1]) if row else (None, None)

    def put(self, kind, key, result, ttl, *, expires_at=None):
        now = time.time()
        self.conn.execute(
            """INSERT INTO toolbox_cache VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(cache_type, cache_key) DO UPDATE SET result_json=excluded.result_json,
            expires_at=excluded.expires_at, created_at=excluded.created_at""",
            (kind, key, json.dumps(result, ensure_ascii=False), now, expires_at or now + ttl),
        )
