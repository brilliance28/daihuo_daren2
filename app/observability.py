# -*- coding: utf-8 -*-
"""本轮取数原始响应的脱敏采集。

只保存在当前执行线程的 run_pulls.raw_json 中，不写日志、不进提示词。
任何看起来像密钥/令牌/手机号的字段都会被替换，避免把账号信息落盘。
"""
from __future__ import annotations

import re
import threading
from datetime import datetime, timezone

_LOCK = threading.local()
_SENSITIVE = re.compile(r"(api[_-]?key|token|secret|authorization|password|mobile|phone)", re.I)


def begin_capture() -> None:
    _LOCK.items = []


def end_capture() -> list[dict]:
    items = list(getattr(_LOCK, "items", []) or [])
    _LOCK.items = []
    return items


def _redact(value):
    if isinstance(value, dict):
        return {
            str(k): ("***" if _SENSITIVE.search(str(k)) else _redact(v))
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [_redact(v) for v in value]
    if isinstance(value, str):
        return re.sub(r"(?<!\d)1[3-9]\d{9}(?!\d)", "***", value)
    return value


def capture(api: str, query: dict | None = None, response: dict | None = None) -> None:
    """采集一次接口响应；无执行上下文时静默跳过。"""
    if not hasattr(_LOCK, "items"):
        return
    try:
        _LOCK.items.append({
            "api": str(api or ""),
            "query": _redact(query or {}),
            "response": _redact(response or {}),
            "captured_at": datetime.now(timezone.utc).isoformat(),
        })
    except Exception:
        # 可观测性不能拖垮取数主流程。
        pass
