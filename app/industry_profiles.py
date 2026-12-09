"""Industry configuration and request-local selection (no database or I/O)."""
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path
import re


@dataclass(frozen=True)
class IndustryProfile:
    name: str
    default_category: str
    subcategories: dict[str, list[str]]
    category_ids: dict[str, str]
    category_keywords: dict[str, str]
    keyword_ids: dict[str, str]
    keyword_fallbacks: tuple[str, ...] = ()
    subcategory_ids: dict[str, str] = field(default_factory=dict)
    excluded_category_ids: frozenset[str] = frozenset()
    ambiguous_terms: frozenset[str] = frozenset()
    generic_terms: frozenset[str] = frozenset()
    synonyms: dict = field(default_factory=dict)
    match_excludes: dict = field(default_factory=dict)
    search_aliases: dict = field(default_factory=dict)
    prices: dict = field(default_factory=dict)
    price_labels: dict = field(default_factory=dict)
    category_aliases: dict = field(default_factory=dict)
    preferred_category: str = ""
    explicit_terms: tuple[str, ...] = ()
    video_include: str = ""
    video_exclude: str = ""
    video_default: str = ""
    redline_seed: Path | None = None


_PROFILES = {}
_CURRENT = ContextVar("industry_profile", default="beauty")


def register_profile(profile: IndustryProfile):
    if not profile.name or profile.default_category not in profile.subcategories:
        raise ValueError("无效的行业默认类目")
    if not profile.subcategories.keys() <= profile.category_ids.keys() or not profile.subcategories.keys() <= profile.category_keywords.keys():
        raise ValueError("行业类目缺少 ID 或检索词")
    re.compile(profile.video_include)
    re.compile(profile.video_exclude)
    if profile.name in _PROFILES:
        raise ValueError("行业 Profile 已注册")
    _PROFILES[profile.name] = profile


def get_profile(name=None):
    if "beauty" not in _PROFILES:
        from app import beauty_profile  # registers the built-in profile
    return _PROFILES[name if name is not None else _CURRENT.get()]


@contextmanager
def use_profile(name):
    get_profile(name)
    token = _CURRENT.set(name)
    try:
        yield
    finally:
        _CURRENT.reset(token)
