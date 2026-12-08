# -*- coding: utf-8 -*-
"""美妆细分类目词典：类目精确检索、价格默认档、商品命中判定共用。

背景（2026-12 达人反馈）：达人只会说“查口红”“查面膜”，不会写长指令。
旧实现把“口红”归一成一级类目「彩妆香氛」，再按大类检索，结果会混进
面霜、精华；价格也一律写死 100-200，漏掉 39-99 元的抖音爆款唇釉。

本模块只做纯文本/纯数据判断，不读数据库、不发请求，供
`chanmama.client`（检索）、`workflow.parse_request`（解析）共用，
避免两处各存一份品类词表而漂移。
"""
from __future__ import annotations

import re
from dataclasses import dataclass

# 二级品类词 → 一级类目。达人通常只会说“口红”“气垫”，不会说“彩妆香氛”。
SUBCATEGORY: dict[str, list[str]] = {
    "彩妆香氛": [
        "口红", "唇釉", "唇泥", "唇膏", "唇彩", "唇线", "粉底液", "粉底",
        "气垫", "遮瑕", "眼影", "眼线", "睫毛膏", "眉笔", "腮红", "高光",
        "修容", "散粉", "定妆", "卸妆", "香水", "香氛", "美甲", "彩妆",
    ],
    "美妆护肤": [
        "贴片面膜", "面膜", "精华", "水乳", "爽肤水", "乳液", "面霜", "眼霜", "洁面",
        "洗面奶", "防晒霜", "防晒", "身体乳", "护手霜", "颈霜", "原液",
        "安瓶", "护肤", "护肤品",
    ],
}

# 只表达“大类”的词，不作为细分品类透传（否则会把整个彩妆当细分搜）
_GENERIC = {"彩妆", "护肤", "护肤品", "香氛"}

# 同一细分品类下的近似词：用于判定返回商品是否真的命中。
# 例：搜“口红”时，标题写“丝绒唇釉/哑光唇泥/润唇膏”也算命中唇部彩妆。
_GROUPS: dict[str, list[str]] = {
    "口红": ["口红", "唇釉", "唇泥", "唇膏", "唇彩", "唇线", "唇部"],
    "唇釉": ["唇釉", "唇泥", "唇彩", "口红", "唇膏"],
    "唇泥": ["唇泥", "唇釉", "唇彩", "口红", "唇膏"],
    "唇膏": ["唇膏", "口红", "唇釉", "唇泥", "唇彩"],
    "唇彩": ["唇彩", "唇釉", "唇泥", "口红", "唇膏"],
    "唇线": ["唇线", "口红", "唇膏"],
    "粉底液": ["粉底液", "粉底", "粉霜", "粉底膏"],
    "粉底": ["粉底", "粉底液", "粉霜", "粉底膏"],
    "气垫": ["气垫", "气垫bb", "气垫粉底"],
    "遮瑕": ["遮瑕", "遮瑕液", "遮瑕膏"],
    "眼影": ["眼影", "眼影盘"],
    "眼线": ["眼线", "眼线笔", "眼线液"],
    "睫毛膏": ["睫毛膏", "睫毛打底"],
    "眉笔": ["眉笔", "眉粉", "眉膏"],
    "腮红": ["腮红", "腮红膏", "腮红液"],
    "高光": ["高光", "高光粉", "高光液"],
    "修容": ["修容", "修容盘", "阴影"],
    "散粉": ["散粉", "蜜粉", "定妆粉"],
    "定妆": ["定妆", "定妆喷雾", "散粉", "蜜粉"],
    "卸妆": ["卸妆", "卸妆油", "卸妆水", "卸妆膏"],
    "香水": ["香水", "香氛", "淡香精", "浓香精"],
    "香氛": ["香氛", "香水", "淡香精"],
    "贴片面膜": ["贴片面膜", "面膜贴", "面膜"],
    "面膜": ["面膜", "面膜贴", "涂抹面膜"],
    "精华": ["精华", "精华液", "精华露", "原液", "安瓶"],
    "水乳": ["水乳", "爽肤水", "乳液", "化妆水"],
    "爽肤水": ["爽肤水", "化妆水", "精华水"],
    "乳液": ["乳液", "润肤乳"],
    "面霜": ["面霜", "乳霜", "滋润霜", "修护霜", "霜"],
    "眼霜": ["眼霜", "眼部精华"],
    "洁面": ["洁面", "洗面奶", "洁颜"],
    "洗面奶": ["洗面奶", "洁面", "洁颜"],
    "防晒霜": ["防晒霜", "防晒乳", "防晒喷雾", "防晒"],
    "防晒": ["防晒", "防晒霜", "防晒乳", "防晒喷雾", "隔离"],
    "身体乳": ["身体乳", "身体霜", "润肤乳"],
    "护手霜": ["护手霜", "手霜"],
    "颈霜": ["颈霜", "颈纹霜"],
    "原液": ["原液", "精华液"],
    "安瓶": ["安瓶", "精华液"],
}

# 贴片面膜的正向词包含“面膜”，因此必须先排除非贴片品类，避免误命中。
_MATCH_EXCLUDES: dict[str, tuple[str, ...]] = {
    "贴片面膜": ("孕妇", "孕产妇", "涂抹", "泥膜", "撕拉", "睡眠", "眼膜", "唇膜"),
}

# 已知跨类重名：product_category_search 只返回 ID/名称，无法验证父级，
# 不能把更具体的「贴片面膜」折叠成可能命中母婴类的「面膜」。
CROSS_CATEGORY_AMBIGUOUS_TERMS = frozenset({"面膜", "贴片面膜"})
SAFE_CATEGORY_IDS = {
    "彩妆香氛": "8",
    "美妆护肤": "8",
}
# 已实测确认的精准子类目白名单（2026-12-07）：贴片面膜 27321 是美妆真实子类目，
# 商品库先用它检索；若网关返回 -1 或空列表，调用方自动回退 SAFE_CATEGORY_IDS["美妆护肤"]。
SAFE_SUB_CATEGORY_IDS = {
    "贴片面膜": "27321",
}
# 已真机确认的非美妆重名 ID（母婴孕妇面膜）；后续发现继续追加。
KNOWN_NON_BEAUTY_CATEGORY_IDS = frozenset({"30655"})

# 品类接口检索词归一：有的口语词直接搜不到官方类目，用更稳定的词再试一次。
# 已确认的重名词不参与折叠，必须保留原词作为商品搜索 keyword。
_SEARCH_TERM = {
    "防晒霜": "防晒",
    "洗面奶": "洁面",
    "粉底液": "粉底",
    "爽肤水": "爽肤水",
    "身体乳": "身体乳",
}

# 未提价格时的默认价格带（元）。彩妆下探到 39，覆盖抖音爆款唇釉/眉笔；
# 护肤 59-299 覆盖面膜、洁面、面霜主力带。后台可改为“不限”。
DEFAULT_PRICE: dict[str, str] = {
    "彩妆香氛": "39-199",
    "美妆护肤": "59-299",
}
DEFAULT_PRICE_LABEL: dict[str, str] = {
    "彩妆香氛": "彩妆",
    "美妆护肤": "护肤",
}


@dataclass(frozen=True)
class PreciseMatch:
    big: str          # 一级类目：彩妆香氛 / 美妆护肤
    word: str         # 命中的细分品类词，如“口红”
    synonyms: tuple[str, ...]


def detect_precise(text: object) -> PreciseMatch | None:
    """从自然语言里识别细分品类词，长词优先（“粉底液”先于“粉底”）。"""
    s = re.sub(r"\s+", "", str(text or ""))
    if not s:
        return None
    best = ""
    best_cat = ""
    for cat, words in SUBCATEGORY.items():
        for w in words:
            if w in _GENERIC or w not in s:
                continue
            if len(w) > len(best):
                best, best_cat = w, cat
    if not best:
        return None
    return PreciseMatch(best_cat, best, tuple(_GROUPS.get(best, [best])))


def search_terms(word: str) -> list[str]:
    """品类接口的检索词序列：原词 → 归一化词，去重保序。"""
    w = str(word or "").strip()
    if not w:
        return []
    if w in CROSS_CATEGORY_AMBIGUOUS_TERMS:
        return [w]
    out = [w]
    alt = _SEARCH_TERM.get(w)
    if alt and alt not in out:
        out.append(alt)
    return out


def default_price(category: object) -> str:
    return DEFAULT_PRICE.get(str(category or ""), DEFAULT_PRICE["美妆护肤"])


def default_price_label(category: object) -> str:
    label = DEFAULT_PRICE_LABEL.get(str(category or ""), "护肤")
    return f"{label} {default_price(category)} 元"


def match_precise(raw: dict, word: str) -> bool:
    """判断一条商品是否命中细分品类：标题、类目名任一命中近似词即可。"""
    if not word:
        return True
    syns = [s.lower() for s in _GROUPS.get(word, [word])]
    cat = raw.get("分类信息") or {}
    hay = " ".join([
        str(raw.get("商品的标题") or ""),
        str(cat.get("三级分类") or ""),
        str(cat.get("二级分类") or ""),
        str(cat.get("一级分类") or ""),
        " ".join(str(x) for x in (raw.get("商品属性标签") or [])),
    ]).lower()
    if any(bad in hay for bad in _MATCH_EXCLUDES.get(word, ())):
        return False
    return any(s in hay for s in syns)
