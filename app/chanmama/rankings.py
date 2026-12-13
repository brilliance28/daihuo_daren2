# -*- coding: utf-8 -*-
"""榜单关键词锁定：用户说榜单名 → 官方 API 查询口径。

背景：蝉妈妈的商品榜与视频榜是两套独立榜单；同一页面里还能叠加
日/周/月周期、直播/视频/商品卡子榜。官方 Skill 文档（2026-11-12）中，
榜单类 API 与自定义搜索 API 的参数不同。当前工作台 Key 只有自定义搜索
与黄金 3 秒台词榜权限，所以：

- 能用官方榜单 API 的（黄金 3 秒台词榜）直接调官方榜单 API；
- 其余榜单用自定义搜索 API 的官方 sort / 筛选字段按同口径取数，
  并在数据来源说明中写明"按 XX 榜口径（自定义搜索排序）"，
  绝不冒充官方同名榜单 API 的返回值；
- 当前权限不支持的榜单（历史同期榜、商品投放榜等）明确写"暂不支持"，
  不静默换成别的榜单。

关键约束：视频榜只用于拆解创作手法，不用于给已选商品找同款视频。
"""
from __future__ import annotations

import re
from calendar import monthrange
from datetime import date, timedelta
from dataclasses import dataclass

# ---------------------------------------------------------------- 商品榜

@dataclass(frozen=True)
class ProductRank:
    key: str
    label: str
    sort: str = "duration_amount"
    most_volume: int = 0
    is_new_product: int = 0
    official_api: str = ""
    note: str = ""


PRODUCT_RANKS: dict[str, ProductRank] = {
    # 达人拍短视频带货：按近 7 天视频销售额倒序，不再用 most_volume=1 硬剔除
    # “直播+视频双驱动”的真爆款；短视频是否真的出单由客户端本地轻量保底判断。
    "auto": ProductRank(
        "auto", "自动（短视频带货优先）",
        sort="duration_aweme_amount",
        note="按近7天视频销售额降序，本地再校验视频出单；不误杀直播+视频双驱动爆款",
    ),
    "sales": ProductRank(
        "sales", "抖音销量榜", sort="duration_volume",
        official_api="product_top_selling_product_rank_period",
        note="按周期内商品销量排序；如会员支持官方销量榜 API 可进一步切换",
    ),
    "hot": ProductRank(
        "hot", "抖音热推榜", sort="duration_author_count",
        official_api="product_hot_promotion_product_rank_period",
        note="按周期内关联带货达人数排序",
    ),
    "potential": ProductRank(
        "potential", "潜力爆品榜", sort="duration_volume", is_new_product=1,
        note="按周期内新上架商品的销量排序（近似潜力爆品口径）",
    ),
    "steady": ProductRank(
        "steady", "持续好货榜", sort="history_total_volume",
        note="按近一年销量排序，近似持续好货口径",
    ),
    "live": ProductRank(
        "live", "直播商品榜", sort="duration_live_volume", most_volume=2,
        official_api="product_top_selling_live_product_rank_period",
        note="仅直播带货为主的商品，按周期直播销量排序",
    ),
    "video": ProductRank(
        "video", "视频商品榜", sort="duration_aweme_amount",
        official_api="product_top_selling_video_product_rank_period",
        note="按周期视频销售额降序（自定义搜索口径），本地再校验视频出单",
    ),
    "card": ProductRank(
        "card", "商品卡榜", sort="duration_other_volume", most_volume=3,
        note="仅商品卡带货为主的商品，按周期商品卡销量排序",
    ),
}

PRODUCT_ALIASES: dict[str, str] = {
    "抖音销量榜": "sales", "商品销量榜": "sales", "销量榜": "sales",
    "昨日销量榜": "sales", "日销量榜": "sales", "热销榜": "sales",
    "抖音热推榜": "hot", "热推榜": "hot", "达人热推榜": "hot",
    "潜力爆品榜": "potential", "潜力爆品": "potential", "爆品榜": "potential",
    "持续好货榜": "steady", "持续好货": "steady", "常青款榜": "steady",
    "直播商品榜": "live", "直播热销榜": "live", "直播榜": "live",
    "视频商品榜": "video", "视频热销榜": "video", "短视频商品榜": "video",
    "商品卡榜": "card", "商品卡热销榜": "card", "商品卡": "card",
}

# 这些榜单在截图里存在，但当前 API 权限/官方 Skill 无对应查询口径，
# 明确列出而不是误锁到别的榜单。
UNSUPPORTED_PRODUCT = {
    "抖音热搜词榜": "抖音热搜词榜暂无开放 API 口径",
    "历史同期榜": "历史同期榜暂无开放 API 口径",
    "蝉妈妈热推榜": "蝉妈妈热推榜暂无开放 API 口径",
    "商品投放榜": "商品投放榜暂无开放 API 口径",
    "SPU销量榜": "SPU销量榜暂无开放 API 口径",
}

# ---------------------------------------------------------------- 视频榜

@dataclass(frozen=True)
class VideoRank:
    key: str
    label: str
    api: str
    sort: str = "product_amount"
    aweme_graph_type: int = 0
    is_ai: int = 0
    is_hot: int = 0
    official_api: str = ""
    note: str = ""


VIDEO_RANKS: dict[str, VideoRank] = {
    "commerce": VideoRank(
        "commerce", "带货视频榜",
        api="video_commerce_video_library_custom_search_top_selling_video",
        sort="product_amount",
        official_api="video_top_selling_commerce_video_rank_period",
        note="按单条视频带货额排序",
    ),
    "image": VideoRank(
        "image", "图文带货榜",
        api="video_commerce_video_library_custom_search_top_selling_video",
        sort="product_amount", aweme_graph_type=1,
        official_api="video_top_selling_commerce_video_rank_period_2",
        note="仅图文视频，按单条视频带货额排序",
    ),
    "ai": VideoRank(
        "ai", "AI带货号",
        api="video_commerce_video_library_custom_search_top_selling_video",
        sort="product_amount", is_ai=1,
        note="仅 AI 生成视频，按单条视频带货额排序",
    ),
    "hot_video": VideoRank(
        "hot_video", "热门视频榜",
        api="video_library_custom_search_video", sort="digg_count",
        official_api="video_rank_period",
        note="按点赞数排序的热门视频（热度近似口径）",
    ),
    "golden": VideoRank(
        "golden", "黄金3秒台词榜",
        api="video_golden_three_second_rank",
        official_api="video_golden_three_second_rank",
        note="官方黄金 3 秒台词榜：按关联视频数取开头首句台词，并展开其关联视频",
    ),
    "official_hot": VideoRank(
        "official_hot", "官方热点榜",
        api="video_commerce_video_library_custom_search_top_selling_video",
        sort="digg_count", is_hot=1,
        note="仅关联抖音热点的带货视频，按点赞数排序",
    ),
    "topic": VideoRank(
        "topic", "热门话题榜",
        api="video_commerce_video_library_custom_search_top_selling_video",
        sort="digg_count", is_hot=1,
        note="热门话题榜暂无独立开放 API，按热点视频点赞数近似",
    ),
}

VIDEO_ALIASES: dict[str, str] = {
    "带货视频榜": "commerce", "视频带货榜": "commerce", "热销带货视频榜": "commerce",
    "带货视频": "commerce", "视频榜": "commerce",
    "图文带货榜": "image", "图文视频榜": "image", "图文榜": "image",
    "AI带货号": "ai", "AI带货榜": "ai", "AI视频榜": "ai", "ai带货号": "ai",
    "热门视频榜": "hot_video", "热度视频榜": "hot_video", "热门视频": "hot_video",
    "黄金3秒台词榜": "golden", "黄金三秒台词榜": "golden", "黄金3秒榜": "golden",
    "黄金三秒榜": "golden", "视频黄金3秒": "golden", "3秒台词榜": "golden",
    "官方热点榜": "official_hot", "热点榜": "official_hot",
    "热门话题榜": "topic", "话题榜": "topic",
}

UNSUPPORTED_VIDEO = {
    "千川素材榜": "千川素材榜属于蝉妈妈·创意，当前 API 权限不支持",
    "素材投放榜": "素材投放榜属于蝉妈妈·创意，当前 API 权限不支持",
}

# ---------------------------------------------------------------- 周期

PERIODS = {
    "day": ("日榜", 1, "1", 1),
    "week": ("周榜", 7, "7", 7),
    "month": ("月榜", 30, "30", 30),
}
PRODUCT_LONG_PERIODS = {"season": ("季榜", 3), "half_year": ("半年榜", 6), "year": ("年榜", 12),
                        "big_promotion": ("大促榜", 0)}
PRODUCT_LONG_ALIASES = {"季度榜": "season", "季榜": "season", "半年榜": "half_year",
                        "年榜": "year", "大促榜": "big_promotion"}


def official_product_query(period, today, *, category_id="", promotion_window=""):
    """Build one page for the last completed natural period (Asia/Shanghai)."""
    period = period or "week"
    end = today - timedelta(days=1)
    query = {"day_type": period, "page": 1}
    if category_id:
        query["category_id"] = category_id
    if period == "big_promotion":
        if not re.fullmatch(r"[0-9]{8}-[0-9]{8}", promotion_window):
            raise ValueError("大促榜必须指定蝉妈妈公布的大促窗口")
        start, end = (date.fromisoformat(part) for part in promotion_window.split("-"))
        query.update(day_type="week", day=promotion_window, big_promotion=1)
    elif period == "day":
        start = end
        query["day"] = end.isoformat()
    elif period == "week":
        end -= timedelta(days=(end.weekday() + 1) % 7)
        start = end - timedelta(days=6)
        query["day"] = f"{start:%Y%m%d}-{end:%Y%m%d}"
    elif period == "month" or period in PRODUCT_LONG_PERIODS:
        width = 1 if period == "month" else PRODUCT_LONG_PERIODS[period][1]
        # Last period ending before today, including a period ending yesterday.
        end = today.replace(day=1) - timedelta(days=1)
        if end.month % width:
            month = end.month - end.month % width
            year = end.year if month else end.year - 1
            month = month or 12
            end = date(year, month, monthrange(year, month)[1])
        start = date(end.year, end.month - width + 1, 1)
        query["day"] = f"{end:%Y%m}" if width == 1 else f"{start:%Y%m}-{end:%Y%m}"
    else:
        raise ValueError("不支持的官方商品榜周期")
    if not start <= end < today:
        raise ValueError("榜单周期无效或尚未结束")
    return query, start, end


PERIOD_ALIASES = {
    "日榜": "day", "昨日": "day", "昨天": "day", "今日": "day", "单日": "day",
    "周榜": "week", "一周": "week", "近7天": "week", "近7日": "week", "7天": "week",
    "本周": "week", "上周": "week",
    "月榜": "month", "近30天": "month", "近30日": "month", "30天": "month",
    "本月": "month", "上月": "month", "一个月": "month",
}


def _detect(text: str, aliases: dict[str, str]) -> str:
    """长别名优先，避免"视频榜"抢先命中"带货视频榜"。"""
    s = re.sub(r"\s+", "", str(text or ""))
    if not s:
        return ""
    for alias in sorted(aliases, key=len, reverse=True):
        if alias.lower() in s.lower():
            return aliases[alias]
    return ""


def detect_product_rank(text: str) -> str:
    return _detect(text, PRODUCT_ALIASES)


def detect_video_rank(text: str) -> str:
    return _detect(text, VIDEO_ALIASES)


def detect_period(text: str) -> str:
    return _detect(text, {**PERIOD_ALIASES, **PRODUCT_LONG_ALIASES})


def rank_key(raw: object, aliases: dict[str, str], valid: dict) -> str:
    """把表单值（ID 或中文标签）收敛到 canonical key。"""
    s = str(raw or "").strip()
    if not s or s in ("auto", "自动", "默认"):
        return ""
    if s in valid:
        return s
    for label, key in valid.items():
        if s == label:
            return key
    # 模型偶尔会写 "sales榜" / "黄金3秒台词榜（golden）" 这类混合值
    low = s.lower()
    for key in valid:
        if key in low:
            return key
    return _detect(s, aliases)


def product_rank_key(raw: object) -> str:
    return rank_key(raw, PRODUCT_ALIASES, PRODUCT_RANKS)


def video_rank_key(raw: object) -> str:
    return rank_key(raw, VIDEO_ALIASES, VIDEO_RANKS)


def period_key(raw: object) -> str:
    s = str(raw or "").strip()
    if not s or s in ("auto", "自动", "默认"):
        return ""
    if s in PERIODS or s in PRODUCT_LONG_PERIODS:
        return s
    if detected := _detect(s, PRODUCT_LONG_ALIASES):
        return detected
    low = s.lower()
    for key in PERIODS:
        if key in low:
            return key
    for label, key in PERIOD_ALIASES.items():
        if label in s:
            return key
    return ""


def product_label(key: str) -> str:
    return PRODUCT_RANKS.get(key or "auto", PRODUCT_RANKS["auto"]).label


def video_label(key: str) -> str:
    return VIDEO_RANKS.get(key or "commerce", VIDEO_RANKS["commerce"]).label


def period_label(key: str) -> str:
    if key in PRODUCT_LONG_PERIODS:
        return PRODUCT_LONG_PERIODS[key][0]
    return PERIODS.get(key or "", ("自动", "", "", 0))[0]


def product_query_options(rank: str, period: str = "") -> dict:
    """返回商品自定义搜索 API 的排序/筛选参数与口径说明。"""
    r = PRODUCT_RANKS.get(rank or "auto", PRODUCT_RANKS["auto"])
    day_type = PERIODS.get(period, ("", 7, "7", 7))[1]
    opts = {"sort": r.sort}
    if r.most_volume:
        opts["most_volume"] = r.most_volume
    if r.is_new_product:
        opts["is_new_product"] = r.is_new_product
    label = r.label
    note = r.note or "按周期内商品销售额排序"
    if r.key != "auto":
        note = f"按【{label}】口径（自定义搜索排序）：{note}"
    else:
        note = ("按【短视频带货优先】口径（自定义搜索排序 sort=duration_aweme_amount）："
                "按近7天视频销售额降序，本地再校验视频出单，保留直播+视频双驱动的高销爆款")
    if period:
        note += f"；周期 {period_label(period)}"
    return {"day_type": day_type, "opts": opts, "note": note, "label": label}


def video_query_options(rank: str, period: str = "") -> dict:
    """返回视频榜 API 名与查询参数；黄金 3 秒榜走官方榜单 API。"""
    r = VIDEO_RANKS.get(rank or "commerce", VIDEO_RANKS["commerce"])
    days = PERIODS.get(period, ("", "", "", 30))[3]
    opts = {"sort": r.sort}
    if r.aweme_graph_type:
        opts["aweme_graph_type"] = r.aweme_graph_type
    if r.is_ai:
        opts["is_ai"] = r.is_ai
    if r.is_hot:
        opts["is_hot"] = r.is_hot
    if r.key == "golden":
        opts = {
            "date_type": PERIODS.get(period, ("", "", "7", 7))[3],
            "sort_type": "ac",
        }
    note = f"按【{r.label}】口径：{r.note}"
    if period:
        note += f"；周期 {period_label(period)}"
    return {
        "api": r.api,
        "days": days,
        "opts": opts,
        "note": note,
        "label": r.label,
        "official_api": r.official_api,
    }


def unsupported_notice(text: str) -> str:
    """识别出截图里有、但当前 API 无对应口径的榜单时给出明确提示。"""
    s = re.sub(r"\s+", "", str(text or ""))
    for name, reason in {**UNSUPPORTED_PRODUCT, **UNSUPPORTED_VIDEO}.items():
        if name in s:
            return f"已识别【{name}】：{reason}，未切换到其他榜单。"
    return ""


def resolve_ranking_context(inp) -> dict:
    """从表单显式选择 + 需求原文锁定商品榜、视频榜与周期。

    显式选择优先；没选时从用户原文自动识别。两者都不填时沿用旧默认
    （商品按销售额、视频按带货额），保证历史行为不变。
    """
    explicit_product = product_rank_key(getattr(inp, "product_rank", ""))
    explicit_video = video_rank_key(getattr(inp, "video_rank", ""))
    explicit_period = period_key(getattr(inp, "rank_period", ""))
    text_parts = [
        getattr(inp, "selection_criteria", ""),
        getattr(inp, "filter_sales_period", ""),
        getattr(inp, "ranking_keyword", ""),
    ]
    text = " ".join(str(x or "") for x in text_parts)
    detected_product = detect_product_rank(text)
    return {
        "product_rank": explicit_product or detected_product,
        # 未显式锁榜 / 原文也没点名榜单时，商品排序走“短视频带货优先”默认口径
        "product_rank_locked": bool(explicit_product or detected_product),
        "video_rank": explicit_video or detect_video_rank(text),
        "period": explicit_period or detect_period(text),
        "notice": unsupported_notice(text),
    }
