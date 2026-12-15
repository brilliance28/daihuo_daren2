"""Profile-driven category matching shared by parsing and product search."""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

from app.industry_profiles import get_profile
from app.beauty_profile import (BEAUTY_BRANCHES, BEAUTY_BRANCH_LEGACY, BEAUTY_DETAIL_IDS,
                                BEAUTY_EXCLUDED_IDS, BEAUTY_ROOT, BEAUTY_ROOT_ID)

FULL = "美妆全类"
_BRANCH_NAMES = {**{b: b for b in BEAUTY_BRANCHES}, "护肤": "护肤品", "彩妆": "彩妆/香水",
                 "彩妆香氛": "彩妆/香水", "美妆工具": "美妆工具/美容仪器", "美容仪器": "美妆工具/美容仪器"}
_LEAVES = {leaf.name: (branch, leaf) for branch, (_, leaves) in BEAUTY_BRANCHES.items() for leaf in leaves}


def clean(text):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", str(text or "")).lower())


_TYPO = {clean(k): clean(v) for _, leaf in _LEAVES.values() for k, v in leaf.typos}
_TYPO_RE = re.compile("|".join(map(re.escape, sorted(_TYPO, key=len, reverse=True))))
_FULL_TERMS = {"", "8", "美妆", FULL, clean("美妆全类（护肤 + 彩妆）"), "美妆护肤,彩妆香氛"}


def legacy_scope(value):
    """仅用于旧表单；标准树的 category_l1 不经此转换。"""
    value = clean(value)
    if value in _FULL_TERMS:
        return FULL
    if value == BEAUTY_ROOT:
        return "护肤品"
    for branch, (official_id, _) in BEAUTY_BRANCHES.items():
        if value == official_id:
            return branch
    return _BRANCH_NAMES.get(value, value)


def legacy_category(scope):
    return BEAUTY_BRANCH_LEGACY.get(scope, FULL if scope == FULL else scope)


def _index(groups):
    index = {}
    for name, (_, leaf) in _LEAVES.items():
        for word in groups(leaf):
            index.setdefault(clean(word), []).append(name)
    return index


_ALIASES = _index(lambda leaf: (leaf.name, *leaf.aliases))
_ALIASES["护唇"] = [*_ALIASES["护唇"], "唇部彩妆"]
_INFERRED = _index(lambda leaf: (*leaf.pain_points, *leaf.crowd_scenes))


def _matches(text, index):
    hits = []
    for term in sorted(index, key=len, reverse=True):
        pattern = r"(?<![a-z])" + re.escape(term) + r"(?![a-z])" if term.isascii() and term.isalpha() else re.escape(term)
        for match in re.finditer(pattern, text):
            start, end = match.span()
            if not any(start < b and end > a for a, b, _ in hits):
                hits.append((start, end, term))
    return sorted(hits)


def parse_beauty(text):
    original = clean(re.sub(r"https?://[^\s，,、；;]+", " ", str(text or "")))
    # 保留原始词给调用方；纠错后的值仅用于匹配。
    segments = []
    corrected, end = "", 0
    for match in _TYPO_RE.finditer(original):
        corrected += original[end:match.start()]
        start = len(corrected)
        corrected += _TYPO[match[0]]
        segments.append((start, len(corrected), match[0]))
        end = match.end()
    corrected += original[end:]
    if original == clean(BEAUTY_ROOT) or re.search(r"美妆护肤(?:全类|全品类|大类|榜单)", original):
        branches, leaves, words, confidence = [], [], [], 1.0
    elif legacy_scope(original) in BEAUTY_BRANCHES:
        branches, leaves, words, confidence = [legacy_scope(original)], [], [], 1.0
    elif original in _FULL_TERMS:
        branches, leaves, words, confidence = [], [], [], 0.0
    else:
        direct = _matches(corrected, _ALIASES)
        broad = _matches(corrected, _BRANCH_NAMES)
        direct = [hit for hit in direct if not any(start <= hit[0] and hit[1] <= end
                                                     for start, end, _ in broad)]
        inferred = [hit for hit in _matches(corrected, _INFERRED)
                    if not any(hit[0] < end and hit[1] > start for start, end, _ in direct)]
        leaves = list(dict.fromkeys(leaf for index, hits in ((_ALIASES, direct), (_INFERRED, inferred))
                                    for _, _, term in hits for leaf in index[term]))[:3]
        words = list(dict.fromkeys(next((original_word for a, b, original_word in segments if (a, b) == (start, end)), term)
                                   for start, end, term in direct))[:3]
        branches = list(dict.fromkeys(_LEAVES[leaf][0] for leaf in leaves))
        if not leaves:
            broad = _matches(corrected, _BRANCH_NAMES)
            branches = list(dict.fromkeys(_BRANCH_NAMES[term] for _, _, term in broad))
        confidence = (0.7 if len(leaves) > 1 else 0.95) if direct else (0.65 if inferred else 0.9 if branches else 0.0)
    return {"category_l1": BEAUTY_ROOT, "category_l2": branches, "category_l3_list": leaves,
            "sub_keywords": words, "category_confidence": confidence}


def validate_beauty(data, text):
    """规范模型层级；有规则证据时保留规则并集，不让模型误收窄。"""
    fallback = parse_beauty(text)
    if fallback["category_l2"]:
        return fallback
    def values(key):
        value = data.get(key)
        if isinstance(value, str):
            return [value]
        return [x for x in value if isinstance(x, str)] if isinstance(value, list) else []
    canonical = {clean(name): name for name in _LEAVES}
    leaves = list(dict.fromkeys(canonical[clean(x)] for x in values("category_l3_list") if clean(x) in canonical))[:3]
    branches = list(dict.fromkeys(_LEAVES[x][0] for x in leaves)) or list(dict.fromkeys(
        x for x in values("category_l2") if x in BEAUTY_BRANCHES))
    raw = clean(text)
    proposed = [x for x in values("sub_keywords") if clean(x) and clean(x) in raw]
    if not branches or (not proposed and re.search(r"好卖|高佣|带什么|不知道带|热销|爆款", raw)):
        return fallback
    confidence = data.get("category_confidence")
    return {**fallback, "category_l2": branches, "category_l3_list": leaves, "sub_keywords": proposed[:3],
            "category_confidence": confidence if type(confidence) in (float, int) and 0 <= confidence <= 1 else 0.5}


def beauty_prompt():
    return BEAUTY_ROOT + "：" + "；".join(f"{branch} → {'、'.join(leaf.name for leaf in leaves)}"
                                            for branch, (_, leaves) in BEAUTY_BRANCHES.items())


@dataclass(frozen=True)
class BeautySelection:
    branches: tuple[str, ...] = ()
    leaves: tuple[str, ...] = ()
    keywords: tuple[str, ...] = ()

    @property
    def query_category(self):
        return legacy_category(self.branches[0]) if len(self.branches) == 1 else FULL


def selection_for(inp):
    """结构化输入优先；旧表单从细分槽位/选品条件恢复，不依赖前端升级。"""
    leaves = tuple(x for x in getattr(inp, "category_l3_list", ()) if x in _LEAVES)[:3]
    raw_branches = getattr(inp, "category_l2", ())
    if isinstance(raw_branches, str):
        raw_branches = [raw_branches]
    branches = tuple(x for x in raw_branches if x in BEAUTY_BRANCHES)
    keywords = tuple(x.strip() for x in getattr(inp, "sub_keywords", ()) if x.strip())[:3]
    if leaves or branches or keywords or getattr(inp, "category_l1", "") == BEAUTY_ROOT:
        return BeautySelection(tuple(dict.fromkeys(_LEAVES[x][0] for x in leaves)) or branches, leaves, keywords)
    raw = getattr(inp, "category", "")
    target = getattr(inp, "target_categories", "")
    fields = getattr(inp, "model_fields_set", None)
    if fields is not None and "category" not in fields:
        raw = target if "target_categories" in fields else ""
    elif not raw and target:
        raw = target
    scope = legacy_scope(raw)
    legacy_default = clean(raw) == BEAUTY_ROOT and str(getattr(inp, "category_explicit", "")) != "1" and clean(target) == "美妆护肤,彩妆香氛"
    if legacy_default:
        scope = FULL
    explicit = str(getattr(inp, "sub_category", "") or getattr(inp, "ranking_keyword", "")).strip()
    hint = parse_beauty(explicit or getattr(inp, "selection_criteria", ""))
    if hint["category_l3_list"] and (explicit or scope not in BEAUTY_BRANCHES
                                     or scope in hint["category_l2"]):
        return BeautySelection(tuple(hint["category_l2"]), tuple(hint["category_l3_list"]), tuple(hint["sub_keywords"]))
    canonical_leaf = next((x for x in _LEAVES if clean(x) == scope), None)
    if canonical_leaf:
        return BeautySelection((_LEAVES[canonical_leaf][0],), (canonical_leaf,))
    if scope in BEAUTY_BRANCHES:
        return BeautySelection((scope,), keywords=(explicit,) if explicit else ())
    return BeautySelection(keywords=(explicit,) if explicit else ())


_CROSS_JUNK_APPLIANCES = {
    clean(x)
    for x in (
        "甩脂机",
        "电子计步器",
        "计步器",
        "汗蒸袋",
        "干身器",
        "智能加热帽",
        "电动瘦身/腰/腿仪器",
        "电动瘦身仪",
    )
}
_NON_BEAUTY = {clean(x) for x in "服饰 鞋靴 食品 饮料 数码 家电 居家日用 纸品 宠物 玩具 母婴 运动户外 内衣 手机 家纺 箱包 个人清洁".split()} | _CROSS_JUNK_APPLIANCES
_CANONICAL_L3 = {clean(name): name for name in _LEAVES}


def product_taxonomy(product):
    raw_category = clean(getattr(product, "category", ""))
    raw_path = clean(getattr(product, "category_path", ""))
    title = clean(getattr(product, "title", ""))
    cid = str(getattr(product, "category_id", "") or "").strip()
    split_parts = lambda value: set(filter(None, re.split(r"[-—>｜|,，:：]+", value)))
    category_parts, path_parts = split_parts(raw_category), split_parts(raw_path)
    parts = category_parts | path_parts
    if (
        cid in BEAUTY_EXCLUDED_IDS
        or parts & BEAUTY_EXCLUDED_IDS
        or parts & _NON_BEAUTY
        or any(junk in title for junk in _CROSS_JUNK_APPLIANCES)
    ):
        return set(), set(), True

    def classify(parts):
        # 分支的全名不是同名三级节点（如二级官方短名「美妆工具」）。
        branches = {_BRANCH_NAMES[p] for p in parts if p in _BRANCH_NAMES}
        branches.update(branch for branch, (official_id, _) in BEAUTY_BRANCHES.items() if official_id in parts)
        explicit_l3 = {_CANONICAL_L3[p] for p in parts if p in _CANONICAL_L3 and p not in _BRANCH_NAMES}
        leaves = set(explicit_l3)
        for part in parts:
            if part in _BRANCH_NAMES:
                continue
            for _, _, term in _matches(part, _ALIASES):
                candidates = set(_ALIASES[term])
                # 重名四级（如「彩妆盘」同时存在于「面部彩妆」与「彩妆套装类」）：若路径已给出父级三级节点，严格绑定该父级
                if explicit_l3 and (candidates & explicit_l3):
                    leaves.update(candidates & explicit_l3)
                else:
                    leaves.update(candidates)
        leaves.update(name for name, (_, leaf) in _LEAVES.items() if leaf.official_id in parts and leaf.official_id)
        if BEAUTY_DETAIL_IDS["贴片面膜"] in parts:
            leaves.add("面部护肤")
        return branches or {_LEAVES[name][0] for name in leaves}, leaves

    cat_branches, cat_leaves = classify(category_parts)
    path_branches, path_leaves = classify(path_parts | {cid})
    branches = cat_branches if len(cat_branches) == 1 else (path_branches or cat_branches)
    leaves = cat_leaves | path_leaves
    if not branches:
        leaves.update(leaf for _, _, term in _matches(title, _ALIASES) for leaf in _ALIASES[term])
        branches = {_LEAVES[name][0] for name in leaves}
    if not branches and not parts and any(title.endswith(x) for x in _NON_BEAUTY):
        return set(), set(), True
    return branches, {name for name in leaves if _LEAVES[name][0] in branches}, False


def strict_categories(product):
    title = clean(getattr(product, "title", ""))
    leaves = product_taxonomy(product)[1] | {
        leaf for _, _, term in _matches(title, _ALIASES) for leaf in _ALIASES[term]
    }
    return sorted(name for name in leaves if _LEAVES[name][1].compliance_strict)


def keyword_matches(product, keyword):
    term = clean(keyword)
    term = _TYPO.get(term, term)
    category = getattr(product, "category", "")
    title = getattr(product, "title", "")
    hay = clean(f"{category} {title}")
    if term in {"护唇", "美容仪", "小样"}:
        return bool(set(_ALIASES[term]) & product_taxonomy(product)[1])
    if term in {"素颜霜", "隔离", "隔离霜"}:
        return any(x in hay for x in (("素颜霜", "bb霜") if term == "素颜霜" else ("隔离", "妆前乳")))
    return (not any(clean(x) in hay for x in get_profile().match_excludes.get(term, ()))
            and any(clean(x) in hay for x in get_profile().synonyms.get(term, (term,))))


def matches_selection(product, selection):
    branches, leaves, blocked = product_taxonomy(product)
    if blocked:
        return False
    if selection.branches and not branches.intersection(selection.branches):
        return False
    if selection.leaves and not leaves.intersection(selection.leaves):
        # 明确细分词才可用标题补齐同分支三级，不得跨过已判定的二级。
        if not selection.keywords or not any(_LEAVES[name][0] in branches for name in selection.leaves):
            return False
    return not selection.keywords or any(keyword_matches(product, word) for word in selection.keywords)

_beauty = get_profile("beauty")
SUBCATEGORY = _beauty.subcategories
CROSS_CATEGORY_AMBIGUOUS_TERMS = _beauty.ambiguous_terms
KNOWN_NON_BEAUTY_CATEGORY_IDS = _beauty.excluded_category_ids
SAFE_CATEGORY_IDS = _beauty.category_ids
SAFE_SUB_CATEGORY_IDS = _beauty.subcategory_ids
DEFAULT_PRICE = _beauty.prices
DEFAULT_PRICE_LABEL = _beauty.price_labels


@dataclass(frozen=True)
class PreciseMatch:
    big: str
    word: str
    synonyms: tuple[str, ...]


def detect_precise(text: object) -> PreciseMatch | None:
    profile = get_profile()
    s = re.sub(r"\s+", "", str(text or ""))
    best = ""
    best_cat = ""
    for cat, words in profile.subcategories.items():
        for word in words:
            if word not in profile.generic_terms and word in s and len(word) > len(best):
                best, best_cat = word, cat
    word = "眼影" if profile.name == "beauty" and best in {"眼影棒", "眼影盘"} else best
    return PreciseMatch(best_cat, word, tuple(profile.synonyms.get(word, [word]))) if word else None


def search_terms(word: str) -> list[str]:
    profile = get_profile()
    word = str(word or "").strip()
    if not word:
        return []
    alt = profile.search_aliases.get(word)
    return [word, alt] if word not in profile.ambiguous_terms and alt and alt != word else [word]


def default_price(category: object) -> str:
    profile = get_profile()
    if profile.name == "beauty" and category in (FULL, "美妆工具/美容仪器"):
        return ""
    return profile.prices.get(str(category or ""), profile.prices.get(profile.default_category, ""))


def default_price_label(category: object) -> str:
    profile = get_profile()
    label = profile.price_labels.get(str(category or ""), profile.price_labels.get(profile.default_category, profile.default_category))
    return f"{label} {default_price(category)} 元"


def match_precise(raw: dict, word: str) -> bool:
    if not word:
        return True
    profile = get_profile()
    syns = [s.lower() for s in profile.synonyms.get(word, [word])]
    cat = raw.get("分类信息") or {}
    hay = " ".join([
        str(raw.get("商品的标题") or ""),
        str(cat.get("三级分类") or ""),
        str(cat.get("二级分类") or ""),
        str(cat.get("一级分类") or ""),
        " ".join(str(x) for x in (raw.get("商品属性标签") or [])),
    ]).lower()
    return not any(bad in hay for bad in profile.match_excludes.get(word, ())) and any(s in hay for s in syns)
