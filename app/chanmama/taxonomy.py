"""Profile-driven category matching shared by parsing and product search."""
from __future__ import annotations

import re
from dataclasses import dataclass

from app.industry_profiles import get_profile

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
    return PreciseMatch(best_cat, best, tuple(profile.synonyms.get(best, [best]))) if best else None


def search_terms(word: str) -> list[str]:
    profile = get_profile()
    word = str(word or "").strip()
    if not word:
        return []
    alt = profile.search_aliases.get(word)
    return [word, alt] if word not in profile.ambiguous_terms and alt and alt != word else [word]


def default_price(category: object) -> str:
    profile = get_profile()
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
