# -*- coding: utf-8 -*-
"""B 类医疗疗效红线：提示词约束与成品自检共用同一份词库。

词库唯一真值是 `app/seeds/banned_words_default.json` 中 category 以
"B" 开头的全部词条；运行时 09 章审查读 SQLite banned_words 表，
措辞闸与静默自检读同一份 `load_patterns(conn)` 的结果。

本模块只做两件事：
1. 把种子词库里的 B 类正则转成人类可读词表，前置注入 04/06/07 生成提示；
2. 给确定性生成的 07 三版变体做出生即过滤，避免红线词进入下游。
"""
from __future__ import annotations

import json
import re
from app.industry_profiles import get_profile

SEED_PATH = get_profile("beauty").redline_seed


def seed_patterns() -> list[dict]:
    """读种子红线词库（新装机与离线测试的兜底真值）。"""
    seed = get_profile().redline_seed
    if seed is None:
        return []
    try:
        data = json.loads(seed.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [
        {"pattern": str(x.get("word") or ""), "category": str(x.get("category") or ""),
         "replacement": str(x.get("replacement") or "")}
        for x in data if isinstance(x, dict)
    ]


def b_patterns(patterns: list[dict] | None = None) -> list[dict]:
    """从完整词库中筛出 B 类；传入 None 时用种子词库。"""
    source = patterns if patterns is not None else seed_patterns()
    return [p for p in source
            if str(p.get("category") or "").strip().startswith("B")
            and str(p.get("pattern") or "").strip()]


def _expand_groups(pattern: str) -> list[str]:
    """把 `修复(创面|疤痕)` 这类展示型正则展开成多条人话。"""
    m = re.search(r"\(([^()]*)\)", pattern)
    if not m:
        return [pattern]
    out: list[str] = []
    for alt in m.group(1).split("|"):
        out.extend(_expand_groups(pattern[:m.start()] + alt + pattern[m.end():]))
    return out


def _literal(pattern: str) -> str:
    s = re.sub(r"\(\?[^)]*\)", "", pattern)  # 去掉 lookaround / 非捕获组
    s = s.replace("\\.", ".").replace("\\+", "+").replace("\\-", "-")
    s = re.sub(r"[\\\[\]{}()^$*?|]", "", s)
    return s.strip()


def _split_alternatives(pattern: str) -> list[str]:
    """按顶层 `|` 拆词，括号内的 `|` 留给 _expand_groups。"""
    parts: list[str] = []
    depth = 0
    buf: list[str] = []
    for ch in pattern:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth = max(0, depth - 1)
        if ch == "|" and depth == 0:
            parts.append("".join(buf))
            buf = []
        else:
            buf.append(ch)
    parts.append("".join(buf))
    return parts


def b_terms(patterns: list[dict] | None = None) -> list[str]:
    """B 类红线的人类可读词表（去重保序）。"""
    out: list[str] = []
    for p in b_patterns(patterns):
        for alternative in _split_alternatives(p["pattern"]):
            for group in _expand_groups(alternative):
                term = _literal(group)
                if len(term) >= 2 and term not in out:
                    out.append(term)
    return out


B_TERMS: list[str] = b_terms()

def _ban_rule(terms):
    return (
        "【B 类医疗疗效红线（生成前置硬约束，优先级高于一切风格要求）】"
        "口播、花字、字幕、画面文字、BGM/音效说明、拍摄与剪辑说明中，"
        "严禁出现以下医疗疗效词及其谐音、拆字、拼音、拆行变体："
        + "、".join(terms)
        + "。命中即自动改写为中性表达或整句删除；不得声称任何医疗疗效，"
        "不得以“系”“型”等后缀规避审查。商品名由后端绑定逐字照抄，模型不得自行改写。"
    )


B_BAN_RULE = _ban_rule(B_TERMS)


def prompt_rule():
    if get_profile().name == "beauty":
        return B_BAN_RULE
    return _ban_rule(list(dict.fromkeys([*B_TERMS, *b_terms()])))


def strip_b_literals(text: str, patterns: list[dict] | None = None) -> str:
    """确定性生成 07 变体时的出生过滤：命中 B 类字面词即剔除。"""
    out = str(text or "")
    for term in b_terms(patterns):
        out = out.replace(term, "")
    return out
