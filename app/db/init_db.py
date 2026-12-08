# -*- coding: utf-8 -*-
"""首次启动：建表 + 种子数据。

默认账号（首次登录强制改密码）：
  admin / admin123（管理员）
  tester / tester123（员工/主播）
默认设置：数据源 sample、蝉妈妈缓存 60 分钟。
默认词库：见 app/seeds/banned_words_default.json（源自 YAML 初筛节点）。
"""
import json
import sqlite3
from pathlib import Path

from app.config import settings
from app.db.base import connect, ensure_schema
from app.security import hash_password

SEEDS_DIR = Path(__file__).resolve().parent.parent / "seeds"

DEFAULT_SETTINGS = {
    "data_source_mode": "sample",
    # 缓存时长：60 分钟 / 24 小时 / 7 天三档；落盘在 data/workbench.db，重启仍有效
    "chanmama_cache_ttl_min": "60",
    "chanmama_min_interval_s": "5",
    "chanmama_min_commission": "15",
    "chanmama_base_url": "https://ai-api.chanmama.com",
    "llm_timeout_s": "180",
    "llm_max_retries": "2",
    # —— 省积分硬护栏：单轮取数封顶（默认取最小够用值） ——
    "chanmama_video_limit": "3",          # 视频榜样本上限
    "chanmama_video_detail_limit": "2",   # 视频详情（按积分计费）上限
    "chanmama_basic_info_limit": "1",     # product_basic_info：1=仅主推（默认省分档）
    "chanmama_low_credit_threshold": "20",  # 低于该余额时二次确认
    # 未提价格时：auto=彩妆 39-199 / 护肤 59-299；none=不限价格
    "chanmama_price_default_mode": "auto",
}


def _migrate_smart_defaults(conn: sqlite3.Connection) -> None:
    """一次性迁移：老库默认 3 个基础信息 → 新默认 1 个（仅主推，省 2 积分）。

    只改“仍是旧默认值 3”的库；管理员手动设过 1/2 的不动。
    """
    row = conn.execute(
        "SELECT value FROM settings WHERE key = 'smart_defaults_version'"
    ).fetchone()
    if row:
        return
    conn.execute(
        "UPDATE settings SET value = '1'"
        " WHERE key = 'chanmama_basic_info_limit' AND value = '3'"
    )
    conn.execute(
        "INSERT INTO settings (key, value) VALUES ('smart_defaults_version', '1')"
        " ON CONFLICT(key) DO UPDATE SET value = excluded.value"
    )
    conn.commit()


def _seed_banned_words(conn: sqlite3.Connection) -> None:
    f = SEEDS_DIR / "banned_words_default.json"
    if not f.exists():
        return
    words = json.loads(f.read_text(encoding="utf-8"))
    for item in words:
        conn.execute(
            "INSERT OR IGNORE INTO banned_words (word, category, replacement) VALUES (?, ?, ?)",
            (item["word"], item.get("category", "其他"), item.get("replacement", "")),
        )


def _seed_default_llm_configs(conn: sqlite3.Connection) -> None:
    """只建配置行、不写 Key。Key 由管理员在后台录入。"""
    presets = [
        # label, provider, base_url, model, is_active
        ("豆包（火山方舟）", "doubao", "https://ark.cn-beijing.volces.com/api/v3", "ep-xxxxxxxxxxxxxxxx", 1),
        ("DeepSeek", "deepseek", "https://api.deepseek.com/v1", "deepseek-chat", 0),
        ("OpenAI 兼容", "openai", "https://api.openai.com/v1", "gpt-4o-mini", 0),
        ("天翼 AI（星辰）", "teleai", "https://api-maas.teleai.com.cn/v1", "Xing4.1-Preview", 0),
    ]
    for label, provider, base_url, model, active in presets:
        conn.execute(
            """INSERT INTO api_keys (label, provider, base_url, model, is_active)
               SELECT ?, ?, ?, ?, ? WHERE NOT EXISTS (SELECT 1 FROM api_keys WHERE provider = ?)""",
            (label, provider, base_url, model, active, provider),
        )


def init_db() -> bool:
    """建表并播种。返回 True 表示本次是首次初始化（新建了库）。"""
    existed = settings.db_path.exists() and settings.db_path.stat().st_size > 0
    conn = connect()
    try:
        ensure_schema(conn)
        if not existed:
            conn.execute(
                "INSERT INTO users (username, password_hash, role, must_change_password)"
                " VALUES (?, ?, 'admin', 1)",
                ("admin", hash_password("admin123")),
            )
            conn.execute(
                "INSERT INTO users (username, password_hash, role, must_change_password)"
                " VALUES (?, ?, 'staff', 1)",
                ("tester", hash_password("tester123")),
            )
            _seed_banned_words(conn)
            _seed_default_llm_configs(conn)
            for k, v in DEFAULT_SETTINGS.items():
                conn.execute(
                    "INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)", (k, v)
                )
            _migrate_smart_defaults(conn)
            conn.commit()
            return True
        # 非首次：补齐可能缺失的种子（幂等）
        _seed_banned_words(conn)
        _seed_default_llm_configs(conn)
        for k, v in DEFAULT_SETTINGS.items():
            conn.execute("INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)", (k, v))
        _migrate_smart_defaults(conn)
        conn.commit()
        return False
    finally:
        conn.close()
