# -*- coding: utf-8 -*-
"""违禁词正则初筛：与 YAML 违规词初筛 JS 节点同款逻辑。

词库来自 SQLite banned_words 表（后台可增删）；词条按正则处理
（YAML 原词表里就有正则，如 `最[好强快棒…]`），命中返回
[{word, index, category}]。
"""
import re
import sqlite3

from app.db.base import connect


def load_patterns(conn: sqlite3.Connection | None = None) -> list[dict]:
    """读启用中的词条。返回 [{pattern, category, replacement}]。"""
    own = conn is None
    conn = conn or connect()
    try:
        cur = conn.execute(
            "SELECT word, category, replacement FROM banned_words WHERE is_active = 1"
        )
        cols = [d[0] for d in cur.description]
        out = []
        for row in cur.fetchall():
            # 兼容 Row 与普通 tuple 连接（测试会用裸 sqlite3 连接）
            r = dict(zip(cols, row)) if not isinstance(row, sqlite3.Row) else row
            if not str(r["word"] or "").strip():  # 防御：空词条会被 re.compile('') 逐字符命中
                continue
            out.append({"pattern": r["word"], "category": r["category"],
                        "replacement": r["replacement"]})
        return out
    finally:
        if own:
            conn.close()


def screen(text: str, patterns: list[dict] | None = None) -> list[dict]:
    """正则初筛。返回命中清单（去重保序）。"""
    if not text:
        return []
    if patterns is None:
        patterns = load_patterns()
    hits: list[dict] = []
    seen: set[tuple] = set()
    for p in patterns:
        if not str(p.get("pattern") or "").strip():
            continue  # 空 pattern 会被 re.compile('') 逐字符命中，直接跳过
        try:
            rx = re.compile(p["pattern"])
        except re.error:
            # 非法正则按字面匹配，避免一条坏词条拖垮整轮
            rx = re.compile(re.escape(p["pattern"]))
        for m in rx.finditer(text):
            key = (m.group(0), m.start())
            if key in seen:
                continue
            seen.add(key)
            hits.append(
                {
                    "word": m.group(0),
                    "index": m.start(),
                    "category": p["category"],
                    "replacement": p.get("replacement", ""),
                }
            )
    hits.sort(key=lambda h: h["index"])
    return hits
