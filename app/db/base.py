# -*- coding: utf-8 -*-
"""SQLite 连接与表结构。首次启动自动建表（WAL 模式）。

表（见蓝图 §3.4）：
users / api_keys / banned_words / runs / run_steps /
chanmama_cache / chanmama_calls / audit_log / settings
"""
import sqlite3
from pathlib import Path

from app.config import settings

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('admin', 'staff')),
    is_active INTEGER NOT NULL DEFAULT 1,
    must_change_password INTEGER NOT NULL DEFAULT 0,
    chanmama_key_encrypted TEXT NOT NULL DEFAULT '',
    persona_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    last_login_at TEXT
);

CREATE TABLE IF NOT EXISTS user_sessions (
    token_digest TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    expires_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS user_sessions_user_id ON user_sessions(user_id);
CREATE INDEX IF NOT EXISTS user_sessions_expiry ON user_sessions(expires_at);

CREATE TABLE IF NOT EXISTS api_keys (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    label TEXT NOT NULL,
    provider TEXT NOT NULL,
    base_url TEXT NOT NULL DEFAULT '',
    model TEXT NOT NULL DEFAULT '',
    key_encrypted TEXT NOT NULL DEFAULT '',
    is_active INTEGER NOT NULL DEFAULT 0,
    timeout_s REAL NOT NULL DEFAULT 180,
    max_retries INTEGER NOT NULL DEFAULT 2,
    last_tested_at TEXT,
    last_test_ok INTEGER,
    last_used_at TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS banned_words (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    word TEXT NOT NULL UNIQUE,
    category TEXT NOT NULL DEFAULT '其他',
    replacement TEXT NOT NULL DEFAULT '',
    is_active INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    status TEXT NOT NULL,
    inputs_json TEXT NOT NULL DEFAULT '{}',
    result_json TEXT NOT NULL DEFAULT '{}',
    duration_ms INTEGER NOT NULL DEFAULT 0,
    total_tokens INTEGER NOT NULL DEFAULT 0,
    error TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS run_steps (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER NOT NULL,
    step TEXT NOT NULL,
    status TEXT NOT NULL,
    duration_ms INTEGER NOT NULL DEFAULT 0,
    tokens INTEGER NOT NULL DEFAULT 0,
    error TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS chanmama_cache (
    cache_key TEXT PRIMARY KEY,
    payload_json TEXT NOT NULL,
    fetched_at REAL NOT NULL,
    expires_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS chanmama_calls (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    endpoint TEXT NOT NULL,
    status TEXT NOT NULL,
    duration_ms INTEGER NOT NULL DEFAULT 0,
    error TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER,
    action TEXT NOT NULL,
    detail TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

-- 省积分护栏①：每轮「已取数」快照。蝉妈妈取数成功后，即使后续大模型/校验
-- 失败，也能凭这份数据一键重试，绝不二次扣分。
CREATE TABLE IF NOT EXISTS run_pulls (
    run_id INTEGER PRIMARY KEY,
    mode TEXT NOT NULL DEFAULT '',
    products_json TEXT NOT NULL DEFAULT '[]',
    video_json TEXT NOT NULL DEFAULT '{}',
    basic_json TEXT NOT NULL DEFAULT '{}',
    raw_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- 省积分护栏④：积分台账。每次真实调用解析 remaining_ai_score_decimal 落一行，
-- delta = 上一次余额 - 本次余额，即该次调用实际扣分；按 run_id 汇总得本轮耗分。
CREATE TABLE IF NOT EXISTS credits_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER,
    source TEXT NOT NULL DEFAULT '',
    remaining_total REAL,
    remaining_score REAL,
    remaining_decimal REAL,
    delta REAL,
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS toolbox_cache (
    cache_type TEXT NOT NULL,
    cache_key TEXT NOT NULL,
    result_json TEXT NOT NULL,
    created_at REAL NOT NULL,
    expires_at REAL NOT NULL,
    PRIMARY KEY (cache_type, cache_key)
);

CREATE TABLE IF NOT EXISTS user_feedback (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    username TEXT NOT NULL DEFAULT '',
    page_url TEXT NOT NULL DEFAULT '',
    page_module TEXT NOT NULL DEFAULT '',
    description TEXT NOT NULL DEFAULT '',
    screenshot_data TEXT NOT NULL DEFAULT '',
    context_json TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'resolved')),
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);
"""


def connect(db_path: Path | None = None) -> sqlite3.Connection:
    path = db_path or settings.db_path
    path.parent.mkdir(parents=True, exist_ok=True)
    # Same request's DB dependency may run in both worker and ASGI threads.
    conn = sqlite3.connect(str(path), timeout=30.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=15000")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def ensure_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)
    with conn:
        # Serialize check-and-ALTER when more than one worker starts.
        conn.execute("BEGIN IMMEDIATE")
        migrations = {
            "users": {
                "role": "TEXT NOT NULL DEFAULT 'staff' CHECK (role IN ('admin', 'staff'))",
                "is_active": "INTEGER NOT NULL DEFAULT 1",
                "must_change_password": "INTEGER NOT NULL DEFAULT 0",
                "chanmama_key_encrypted": "TEXT NOT NULL DEFAULT ''",
                "persona_json": "TEXT NOT NULL DEFAULT '{}'",
                "created_at": "TEXT",
                "last_login_at": "TEXT",
            },
            "runs": {"selection_checkpoint_json": "TEXT"},
            "run_steps": {"model_calls_json": "TEXT NOT NULL DEFAULT '[]'"},
            "run_pulls": {"raw_json": "TEXT NOT NULL DEFAULT '[]'"},
        }
        for table, additions in migrations.items():
            cols = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
            for column, declaration in additions.items():
                if column not in cols:
                    conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {declaration}")
                    if table == "users" and column == "role":
                        # Legacy installs used one administrator. Prefer the named admin;
                        # otherwise keep the original (oldest) local account as admin.
                        conn.execute(
                            "UPDATE users SET role = 'admin' WHERE id = ("
                            "SELECT id FROM users ORDER BY (username = 'admin') DESC, id LIMIT 1)"
                        )
