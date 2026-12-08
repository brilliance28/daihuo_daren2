# -*- coding: utf-8 -*-
"""按当前蝉妈妈 Key 哈希绑定权限快照，换 Key 自动失效。

权限接口本身 0 积分。快照保存在 settings 中，Key 明文只参与 SHA-256，
绝不写入数据库或返回值。
"""
from __future__ import annotations

import hashlib
import json
import time

from app.observability import capture

OFFICIAL_VIDEO_PRODUCT_RANK = "product_top_selling_video_product_rank_period"
_CACHE_PREFIX = "chanmama_permission_snapshot_"


def key_hash(api_key: str) -> str:
    return hashlib.sha256(str(api_key or "").encode("utf-8")).hexdigest()[:20]


def _cache_key(digest: str) -> str:
    return _CACHE_PREFIX + digest


def clear_snapshot(conn) -> None:
    """清除当前 Key 的权限快照；保存/更换 Key 时调用。"""
    try:
        from app.chanmama.client import resolve_key
        digest = key_hash(resolve_key(conn)[0])
    except Exception:
        return
    conn.execute("DELETE FROM settings WHERE key = ?", (_cache_key(digest),))
    conn.commit()


def store_snapshot(conn, api_key: str, payload: dict) -> dict:
    rights = payload.get("rights") or {}
    if not isinstance(rights, dict):
        rights = {}
    normalized = {str(k): bool(v) for k, v in rights.items()}
    score = payload.get("remaining_ai_score")
    decimal = payload.get("remaining_ai_score_decimal")
    from app.chanmama.client import credit_total_from_fields

    total = credit_total_from_fields(score, decimal)
    digest = key_hash(api_key)
    snapshot = {
        "key_hash": digest,
        "rights": normalized,
        "module_count": len(normalized),
        "group_id": payload.get("group_id"),
        "version": payload.get("version"),
        "remaining_total": total,
        "checked_at": time.time(),
    }
    conn.execute(
        "INSERT INTO settings (key, value) VALUES (?, ?)"
        " ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (_cache_key(digest), json.dumps(snapshot, ensure_ascii=False)),
    )
    conn.commit()
    return snapshot


def load_snapshot(conn, api_key: str) -> dict | None:
    digest = key_hash(api_key)
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (_cache_key(digest),)).fetchone()
    if not row:
        return None
    try:
        snapshot = json.loads(row["value"])
    except Exception:
        return None
    if snapshot.get("key_hash") != digest:
        conn.execute("DELETE FROM settings WHERE key = ?", (_cache_key(digest),))
        conn.commit()
        return None
    return snapshot


def capabilities(conn, api_key: str = "") -> set[str]:
    """返回当前 Key 已开通模块集合；无快照时按最小权限降级。"""
    if not api_key:
        try:
            from app.chanmama.client import resolve_key
            api_key = resolve_key(conn)[0]
        except Exception:
            return set()
    snapshot = load_snapshot(conn, api_key) or {}
    return {k for k, enabled in (snapshot.get("rights") or {}).items() if enabled}


def refresh(conn, cfg: dict, payload: dict) -> dict:
    capture("permission/list", {"intent": "capability-refresh"}, payload)
    return store_snapshot(conn, cfg.get("api_key", ""), payload)
