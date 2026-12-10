# -*- coding: utf-8 -*-
"""违禁词正则初筛：与 YAML 违规词初筛 JS 节点同款逻辑。

词库来自 SQLite banned_words 表（后台可增删）；词条按正则处理。
命中返回结构兼容 [{word, index, category, replacement}]。
"""
import logging
import re
import sqlite3

from app.db.base import connect

logger = logging.getLogger(__name__)

# 分类前缀的风险级别：数值越小优先级越高。未知分类保持在已知类别之后。
_CATEGORY_PRIORITY = {
    "D": 0,  # 特妆资质硬拦截
    "B": 0,  # 医疗疗效硬拦截
    "C": 0,  # 高风险夸大
    "A": 1,  # 绝对化表述
    "E": 2,  # 需资料核实
}
_DEFAULT_PRIORITY = 3


def _normalized_pattern(value: object) -> str:
    """规范词条为去首尾空白的字符串；不改动正则内部语义。"""
    return str(value or "").strip()


def _category_priority(category: object) -> int:
    value = str(category or "").strip().upper()
    for prefix, priority in _CATEGORY_PRIORITY.items():
        if value.startswith(prefix):
            return priority
    return _DEFAULT_PRIORITY


def load_patterns(conn: sqlite3.Connection | None = None) -> list[dict]:
    """读启用词条：跳过空/非法正则，重复 pattern 按风险级别确定性折叠。"""
    own = conn is None
    conn = conn or connect()
    try:
        cur = conn.execute(
            "SELECT word, category, replacement FROM banned_words WHERE is_active = 1 ORDER BY id"
        )
        cols = [d[0] for d in cur.description]
        merged: dict[str, dict] = {}
        for row in cur.fetchall():
            r = dict(zip(cols, row)) if not isinstance(row, sqlite3.Row) else row
            pattern = _normalized_pattern(r["word"])
            if not pattern:
                logger.warning("忽略空违禁词条")
                continue
            try:
                re.compile(pattern)
            except re.error as exc:
                logger.warning("忽略非法违禁词正则 %r: %s", pattern, exc)
                continue

            candidate = {
                "pattern": pattern,
                "category": str(r["category"] or "").strip(),
                "replacement": str(r["replacement"] or "").strip(),
            }
            previous = merged.get(pattern)
            if previous is None:
                merged[pattern] = candidate
            elif _category_priority(candidate["category"]) < _category_priority(previous["category"]):
                # 保留首次出现的 pattern 顺序，但同词条使用更高风险类别及对应替换。
                merged[pattern] = candidate
        return list(merged.values())
    finally:
        if own:
            conn.close()


def screen(text: str, patterns: list[dict] | None = None) -> list[dict]:
    """正则初筛，按位置排序；同位置选风险最高者，同级按规则先后。"""
    if not text:
        return []
    if patterns is None:
        patterns = load_patterns()

    # 一个匹配区间只输出一次，保存最佳风险和规则序号；最终按文本位置稳定排序。
    winners: dict[tuple[str, int], tuple[int, int, dict]] = {}
    for rule_index, p in enumerate(patterns):
        pattern = _normalized_pattern(p.get("pattern"))
        if not pattern:
            continue
        try:
            rx = re.compile(pattern)
        except re.error as exc:
            logger.warning("忽略 screen 收到的非法违禁词正则 %r: %s", pattern, exc)
            continue
        for match in rx.finditer(text):
            key = (match.group(0), match.start())
            hit = {
                "word": match.group(0),
                "index": match.start(),
                "category": p.get("category", ""),
                "replacement": p.get("replacement", ""),
            }
            candidate = (_category_priority(hit["category"]), rule_index, hit)
            previous = winners.get(key)
            if previous is None or candidate[:2] < previous[:2]:
                winners[key] = candidate

    return [item[2] for item in sorted(winners.values(), key=lambda item: (item[2]["index"], item[1]))]
