# -*- coding: utf-8 -*-
"""蝉妈妈 AI Skills 接口 Schema 守卫、分页硬上限与积分预估/熔断。

基于《蝉妈妈AI接口反馈_7DEC26》（5 接口实测反馈 + 积分规则 + Python/TS 封装）
以及企业版实测数据能力审计（order_profile / period_total / rank_period 等）
收敛为统一契约，避免各调用点散落硬编码导致踩坑：

1. ID 字段区分：
   - promotion_id：product_related_commerce_video_list /
     product_key_metrics_live_video_author_sales_data_daily_detail /
     product_key_metrics_live_video_author_sales_data_period_total /
     product_basic_info
   - product_id：product_order_profile（抖音数字 ID）与
     product_related_commerce_author_list（32 位 promotion_id 传入 product_id 键）
2. 三套日期字段：
   - day_type (1/7/30 或 int 1/7/30)：product_library_custom_search_product
   - start_date / end_date：商品关联视频 / 30 天趋势 / 周期指标汇总 / 关联达人
   - create_start_time / create_end_time：带货视频库 / 热门视频库自定义搜索
3. 官方拼写怪癖保留，禁止“纠正”：
   - mulit_commission_rate（不是 multi_commission_rate）
   - aweme_careate_time（不是 aweme_create_time）
4. 禁止传 schema 中不存在的字段：
   - 商品库无 sort_type / order_by / order（默认降序）
   - 视频库无 category_level（直接传三级类目 ID 到 category_id）
5. 分页硬上限（防止 10 条/页接口拉全量烧光月额度）：
   - product_library_custom_search_product: 50/页，硬上限 4 页
   - product_related_commerce_video_list: 10/页，硬上限 3 页
   - product_key_metrics_live_video_author_sales_data_daily_detail: 31/页，硬上限 1 页
   - product_related_commerce_author_list: 10/页，硬上限 3 页
   - video_commerce_video_library_custom_search_top_selling_video: 50/页，硬上限 4 页
6. 积分预算与熔断（PointsBudget）：
   - 保守预估取官方模块区间上界，支持从 credits_log 实测 delta 自动校准单价
   - preflight() 不触网先算账；超预算抛 BudgetExceeded
"""
from __future__ import annotations

import math
import sqlite3
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Any

# 官方计费模块区间（来源：ai.chanmama.com/skills 积分规则，2026-12 核对）
MODULE_COST_RANGE: dict[str, tuple[float, float]] = {
    "basic": (0.0, 0.0),
    "author": (1.0, 5.0),
    "product": (1.0, 5.0),
    "live": (1.0, 10.0),
    "video": (1.0, 10.0),
    "shop": (2.0, 20.0),
    "brand": (6.0, 30.0),
    "industry": (10.0, 10.0),
}

# 会员月度积分参考上限（用于展示/预估参考，不代替真实余额）
PLAN_MONTHLY_POINTS: dict[str, int] = {
    "enterprise": 1000,   # 企业版（含 6 子账号）
    "brand": 3000,        # 品牌版
    "super_brand": 6000,  # 超级品牌版
}

BEIJING_TZ = timezone(timedelta(hours=8))


class SchemaViolationError(ValueError):
    """接口入参违反蝉妈妈 API Schema 契约（发送前拦截，避免白烧积分）。"""


class BudgetExceeded(Exception):
    """积分预算超限熔断异常。"""

    def __init__(self, message: str, *, estimated: float = 0.0,
                 spent: float = 0.0, limit: float = 0.0):
        super().__init__(message)
        self.estimated = estimated
        self.spent = spent
        self.limit = limit


@dataclass(frozen=True)
class ApiSpec:
    name: str
    module: str
    page_size: int
    max_pages: int
    id_field: str | None = None          # "promotion_id" | "product_id" | None
    date_mode: str = "none"              # "none" | "day_type" | "start_end_date" | "create_time"
    forbidden_fields: frozenset[str] = field(default_factory=frozenset)
    forbidden_sort_values: frozenset[str] = field(default_factory=frozenset)
    note: str = ""


API_SCHEMA: dict[str, ApiSpec] = {
    "product_category_search": ApiSpec(
        name="product_category_search",
        module="basic",
        page_size=50,
        max_pages=1,
        note="基础品类检索，0 积分",
    ),
    "product_library_custom_search_product": ApiSpec(
        name="product_library_custom_search_product",
        module="product",
        page_size=50,
        max_pages=4,
        id_field=None,
        date_mode="day_type",
        forbidden_fields=frozenset({
            "sort_type", "order_by", "order",
            "multi_commission_rate",  # 官方拼写为 mulit_commission_rate
            "start_date", "end_date",
            "create_start_time", "create_end_time",
            "category_level",
        }),
        note="商品库自定义搜索（50条/页；默认降序无sort_type；mulit_commission_rate存在穿透需二次校验）",
    ),
    "product_basic_info": ApiSpec(
        name="product_basic_info",
        module="product",
        page_size=1,
        max_pages=1,
        id_field="promotion_id",
        date_mode="none",
        forbidden_fields=frozenset({"product_id"}),
        note="单品基础信息（必填 promotion_id，实测 1 积分/品）",
    ),
    "product_order_profile": ApiSpec(
        name="product_order_profile",
        module="product",
        page_size=1,
        max_pages=1,
        id_field="product_id",
        date_mode="none",
        forbidden_fields=frozenset({"promotion_id"}),
        note="单品订单购买人群画像（必填抖音数字 product_id，实测 2 积分/品）",
    ),
    "product_key_metrics_live_video_author_sales_data_period_total": ApiSpec(
        name="product_key_metrics_live_video_author_sales_data_period_total",
        module="product",
        page_size=1,
        max_pages=1,
        id_field="promotion_id",
        date_mode="start_end_date",
        forbidden_fields=frozenset({
            "product_id", "day_type",
            "create_start_time", "create_end_time",
        }),
        note="商品30天直播/视频/商品卡渠道占比汇总（必填 promotion_id + start_date/end_date）",
    ),
    "product_related_commerce_video_list": ApiSpec(
        name="product_related_commerce_video_list",
        module="product",
        page_size=10,
        max_pages=3,
        id_field="promotion_id",
        date_mode="start_end_date",
        forbidden_fields=frozenset({
            "product_id", "day_type",
            "create_start_time", "create_end_time",
            "category_level",
        }),
        forbidden_sort_values=frozenset({"aweme_create_time"}),  # 官方拼写为 aweme_careate_time
        note="商品关联带货视频（10条/页；必填 promotion_id；日期为产生销量周期非发布日）",
    ),
    "product_key_metrics_live_video_author_sales_data_daily_detail": ApiSpec(
        name="product_key_metrics_live_video_author_sales_data_daily_detail",
        module="product",
        page_size=31,
        max_pages=1,
        id_field="promotion_id",
        date_mode="start_end_date",
        forbidden_fields=frozenset({
            "product_id", "day_type",
            "create_start_time", "create_end_time",
        }),
        note="商品30天每日销售趋势（31条/页，30天1页拉全，禁止翻页；必填 promotion_id）",
    ),
    "product_related_commerce_author_list": ApiSpec(
        name="product_related_commerce_author_list",
        module="product",
        page_size=10,
        max_pages=3,
        id_field="product_id",
        date_mode="start_end_date",
        forbidden_fields=frozenset({
            "promotion_id", "day_type",
            "create_start_time", "create_end_time",
        }),
        note="商品关联带货达人（10条/页；接口键名须为 product_id，传 promotion_id 键会报错）",
    ),
    "video_commerce_video_library_custom_search_top_selling_video": ApiSpec(
        name="video_commerce_video_library_custom_search_top_selling_video",
        module="video",
        page_size=50,
        max_pages=4,
        id_field=None,
        date_mode="create_time",
        forbidden_fields=frozenset({
            "category_level",  # 元数据标注，非入参
            "start_date", "end_date", "day_type",
        }),
        note="带货视频库搜索（50条/页；优先传三级类目 category_id；日期用 create_start_time/create_end_time）",
    ),
    "video_library_custom_search_video": ApiSpec(
        name="video_library_custom_search_video",
        module="video",
        page_size=50,
        max_pages=4,
        id_field=None,
        date_mode="create_time",
        forbidden_fields=frozenset({
            "category_level", "start_date", "end_date", "day_type",
        }),
        note="热门视频库自定义搜索（50条/页；日期用 create_start_time/create_end_time）",
    ),
    "video_golden_three_second_rank": ApiSpec(
        name="video_golden_three_second_rank",
        module="video",
        page_size=50,
        max_pages=2,
        id_field=None,
        date_mode="none",
        forbidden_fields=frozenset({"category_level"}),
        note="官方黄金3秒台词榜（已含首句台词，不重复调视频详情）",
    ),
    "video_detail_info": ApiSpec(
        name="video_detail_info",
        module="video",
        page_size=1,
        max_pages=1,
        id_field=None,
        date_mode="none",
        note="单条视频详情（脚本文案/封面/热词/小蓝词，按次计费）",
    ),
    "product_top_selling_product_rank_period": ApiSpec(
        name="product_top_selling_product_rank_period",
        module="product",
        page_size=50,
        max_pages=2,
        id_field=None,
        date_mode="none",
        forbidden_fields=frozenset({"category_level"}),
        note="官方商品热销榜周期接口（支持 day/week/month 及大促窗口，实测约 5 积分/次）",
    ),
    "product_top_selling_video_product_rank_period": ApiSpec(
        name="product_top_selling_video_product_rank_period",
        module="product",
        page_size=50,
        max_pages=2,
        id_field=None,
        date_mode="none",
        forbidden_fields=frozenset({"category_level"}),
        note="官方视频商品榜周期接口（需97模块权限）",
    ),
}

# 便于外部读取的 5 核心接口分页上限映射
MAX_PAGES_BY_API: dict[str, int] = {k: v.max_pages for k, v in API_SCHEMA.items()}


# ---------------------------------------------------------------- 日期与数值工具

def beijing_today(now: datetime | None = None) -> date:
    dt = now.astimezone(BEIJING_TZ) if now is not None else datetime.now(BEIJING_TZ)
    return dt.date()


def last_complete_week(today: date | None = None) -> tuple[str, str]:
    """返回最近一个完整自然周（周一 ~ 周日，T+1 兼容）。"""
    ref = today or beijing_today()
    this_monday = ref - timedelta(days=ref.weekday())
    prev_monday = this_monday - timedelta(days=7)
    prev_sunday = prev_monday + timedelta(days=6)
    return prev_monday.isoformat(), prev_sunday.isoformat()


def t_plus_one_range(days: int = 7, today: date | None = None) -> tuple[str, str]:
    """T+1 统计窗口：结束日期为昨日，含 days 个自然日。"""
    n = max(1, int(days or 7))
    ref = today or beijing_today()
    end = ref - timedelta(days=1)
    start = end - timedelta(days=n - 1)
    return start.isoformat(), end.isoformat()


def parse_commission_rate(value: object) -> float | None:
    """严格解析佣金率（防佣金筛选穿透）：""/"-"/"--"/None/超范围全部判为无效。"""
    s = str(value or "").strip().replace("％", "%").rstrip("%").strip()
    if not s or s in ("-", "--", "暂无", "无", "null", "none", "N/A"):
        return None
    try:
        num = float(s)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(num) or num <= 0 or num > 100:
        return None
    return num


def normalize_duration_seconds(value: object) -> str:
    """视频时长归一：部分接口返回毫秒（如 45200），大于 600 秒时折算为秒。"""
    s = str(value or "").strip()
    if not s:
        return ""
    try:
        num = float(s.rstrip("秒sS").strip())
    except (TypeError, ValueError):
        return s
    if not math.isfinite(num) or num <= 0:
        return ""
    if num > 600:
        num = round(num / 1000.0, 1)
    return f"{num:g}"


# ---------------------------------------------------------------- Schema 校验与构造

def validate_query(api: str, query: dict[str, Any] | None) -> dict[str, Any]:
    """发送前校验接口入参；仅对 API_SCHEMA 中登记的接口强校验，未知/测试 stub 放行。"""
    q = dict(query or {})
    spec = API_SCHEMA.get(api)
    if spec is None:
        return q

    # 1. 禁止字段拦截
    bad_fields = [k for k in q if k in spec.forbidden_fields]
    if bad_fields:
        hints = []
        for f in bad_fields:
            if f == "multi_commission_rate":
                hints.append("请用官方拼写 mulit_commission_rate")
            elif f == "category_level":
                hints.append("category_level 非入参，请直接将三级类目 ID 传入 category_id")
            elif f in ("product_id", "promotion_id") and spec.id_field:
                hints.append(f"{api} 必须使用 {spec.id_field} 而非 {f}")
            elif f in ("sort_type", "order_by", "order"):
                hints.append(f"{api} 默认降序，无 {f} 字段")
            elif f in ("start_date", "end_date") and spec.date_mode == "create_time":
                hints.append(f"{api} 日期字段为 create_start_time/create_end_time")
            elif f in ("create_start_time", "create_end_time") and spec.date_mode == "start_end_date":
                hints.append(f"{api} 日期字段为 start_date/end_date")
            elif f in ("start_date", "end_date", "create_start_time", "create_end_time") and spec.date_mode == "day_type":
                hints.append(f"{api} 使用 day_type (1/7/30)，不接受日期起止")
        raise SchemaViolationError(
            f"接口 {api} 包含非法字段 {', '.join(bad_fields)}"
            + (f"（{'；'.join(hints)}）" if hints else "")
        )

    # 2. 禁止的 sort 拼写拦截（如 aweme_create_time -> aweme_careate_time）
    sort_val = str(q.get("sort") or "").strip()
    if sort_val and sort_val in spec.forbidden_sort_values:
        raise SchemaViolationError(
            f"接口 {api} 的 sort='{sort_val}' 拼写错误，请使用官方枚举值 aweme_careate_time"
        )

    # 3. 必填 ID 字段校验
    if spec.id_field and not str(q.get(spec.id_field) or "").strip():
        raise SchemaViolationError(f"接口 {api} 缺少必填字段 {spec.id_field}")

    # 4. 日期字段模式校验（兼容 int 1/7/30 与 str "1"/"7"/"30"）
    if spec.date_mode == "day_type":
        raw_dt = q.get("day_type")
        dt = "" if raw_dt is None else str(raw_dt).strip()
        if dt not in ("1", "7", "30"):
            raise SchemaViolationError(
                f"接口 {api} 的 day_type 必须为 1/7/30，当前为 {raw_dt!r}"
            )
    elif spec.date_mode == "start_end_date":
        if not q.get("start_date") or not q.get("end_date"):
            raise SchemaViolationError(f"接口 {api} 缺少必填日期 start_date/end_date")
    elif spec.date_mode == "create_time":
        if not q.get("create_start_time") or not q.get("create_end_time"):
            raise SchemaViolationError(
                f"接口 {api} 缺少必填日期 create_start_time/create_end_time"
            )

    # 5. 分页硬上限拦截（防 10 条/页接口拉全量耗尽月额度）
    if "page" in q and q["page"] is not None:
        try:
            page_num = int(q["page"])
        except (TypeError, ValueError) as exc:
            raise SchemaViolationError(f"接口 {api} 的 page 非法：{q['page']!r}") from exc
        if page_num < 1 or page_num > spec.max_pages:
            raise SchemaViolationError(
                f"接口 {api} 请求第 {page_num} 页超出硬上限（max_pages={spec.max_pages}，"
                f"每页 {spec.page_size} 条），已拦截以防积分失控"
            )

    return q


def build_query(
    api: str,
    *,
    product_id: str | None = None,
    start: str | None = None,
    end: str | None = None,
    day_type: str | int | None = None,
    page: int | None = None,
    **extra: Any,
) -> dict[str, Any]:
    """Schema 驱动统一入参构造器：调用方统一传 product_id 与 start/end，内部按表映射。"""
    spec = API_SCHEMA.get(api)
    q: dict[str, Any] = {k: v for k, v in extra.items() if v is not None and v != ""}
    if spec is None:
        if product_id:
            q["product_id"] = str(product_id).strip()
        if start:
            q["start_date"] = start
        if end:
            q["end_date"] = end
        if day_type is not None:
            q["day_type"] = str(day_type)
        if page is not None:
            q["page"] = int(page)
        return q

    if spec.id_field and product_id:
        q[spec.id_field] = str(product_id).strip()

    if spec.date_mode == "day_type":
        if start or end:
            raise SchemaViolationError(
                f"接口 {api} 使用 day_type (1/7/30)，不支持 start/end 日期参数"
            )
        if day_type is not None:
            q["day_type"] = str(day_type)
    elif spec.date_mode == "start_end_date":
        if day_type is not None:
            raise SchemaViolationError(f"接口 {api} 使用 start_date/end_date，不支持 day_type")
        if start:
            q["start_date"] = start
        if end:
            q["end_date"] = end
    elif spec.date_mode == "create_time":
        if day_type is not None:
            raise SchemaViolationError(
                f"接口 {api} 使用 create_start_time/create_end_time，不支持 day_type"
            )
        if start:
            q["create_start_time"] = start
        if end:
            q["create_end_time"] = end

    if page is not None:
        q["page"] = int(page)
    return validate_query(api, q)


def extract_pagination(response: dict[str, Any] | None, api: str = "") -> dict[str, Any]:
    """从 execute 响应提取列表与总页数，配合 safe_max_page 防止盲目翻页。"""
    payload = (response or {}).get("data") or {}
    inner = payload.get("data") if isinstance(payload, dict) else {}
    if not isinstance(inner, dict):
        inner = {}
    rows = inner.get("list") if isinstance(inner.get("list"), list) else []
    page_info = inner.get("page_info") or inner.get("分页信息") or {}
    if not isinstance(page_info, dict):
        page_info = {}
    total_count = None
    for src in (inner, page_info, payload):
        for k in ("total_count", "total", "总条数", "总数"):
            if src.get(k) is not None:
                try:
                    total_count = int(float(str(src[k])))
                    break
                except (TypeError, ValueError):
                    pass
        if total_count is not None:
            break
    total_pages = None
    for src in (inner, page_info, payload):
        for k in ("total_page", "total_pages", "总页数"):
            if src.get(k) is not None:
                try:
                    total_pages = int(float(str(src[k])))
                    break
                except (TypeError, ValueError):
                    pass
        if total_pages is not None:
            break
    if total_pages is None and total_count is not None:
        spec = API_SCHEMA.get(api)
        ps = spec.page_size if spec and spec.page_size > 0 else 50
        total_pages = max(1, math.ceil(total_count / ps))
    return {
        "rows": rows,
        "count": len(rows),
        "total_count": total_count,
        "total_pages": total_pages,
    }


def safe_max_page(api: str, requested_pages: int = 1, total_pages: int | None = None) -> int:
    """按 min(请求页数, 接口硬上限, 接口实际总页数) 计算安全翻页上限。"""
    spec = API_SCHEMA.get(api)
    cap = spec.max_pages if spec else 1
    req = max(1, int(requested_pages or 1))
    upper = min(req, cap)
    if total_pages is not None and total_pages >= 1:
        upper = min(upper, int(total_pages))
    return max(1, upper)


# ---------------------------------------------------------------- 积分预估与熔断

def api_cost_range(api: str, cost_override: dict[str, float] | None = None) -> tuple[float, float]:
    """返回单次调用的 (下界, 上界) 积分估算；有实测校准值则使用精确值。"""
    if cost_override and api in cost_override:
        v = max(0.0, float(cost_override[api]))
        return (v, v)
    spec = API_SCHEMA.get(api)
    if spec is None:
        return (1.0, 5.0)
    return MODULE_COST_RANGE.get(spec.module, (1.0, 5.0))


def calibrated_costs_from_db(conn: sqlite3.Connection | None) -> dict[str, float]:
    """从本机 credits_log 历史实测 delta 中学习每个接口的真实扣分（最近最多10次最大值）。"""
    if conn is None:
        return {}
    try:
        rows = conn.execute(
            "SELECT source, delta FROM credits_log"
            " WHERE source != 'baseline' AND delta IS NOT NULL AND delta >= 0"
            " ORDER BY id DESC LIMIT 200"
        ).fetchall()
    except Exception:
        return {}
    buckets: dict[str, list[float]] = {}
    for r in rows:
        api = str(r["source"] or "").strip()
        if not api:
            continue
        buckets.setdefault(api, []).append(float(r["delta"]))
    out: dict[str, float] = {}
    for api, vals in buckets.items():
        recent = vals[:10]
        if recent:
            out[api] = round(max(recent), 4)
    return out


class PointsBudget:
    """积分预算守卫：支持 preflight 离线算账、单轮硬熔断、真实扣费覆盖。"""

    def __init__(
        self,
        limit: float,
        *,
        cost_override: dict[str, float] | None = None,
    ):
        self.limit = max(0.0, float(limit))
        self.cost_override: dict[str, float] = dict(cost_override or {})
        self.spent: float = 0.0
        self.history: list[dict[str, Any]] = []

    @property
    def remaining(self) -> float:
        return round(max(0.0, self.limit - self.spent), 4)

    def estimate_call(self, api: str, pages: int = 1) -> tuple[float, float]:
        lo, hi = api_cost_range(api, self.cost_override)
        n = max(1, int(pages or 1))
        return round(lo * n, 4), round(hi * n, 4)

    def preflight(self, plan: list[tuple[str, int]]) -> dict[str, Any]:
        """离线预算评估（0 网络请求）。plan=[(api_name, pages), ...]"""
        total_min = 0.0
        total_max = 0.0
        items = []
        for api, pages in plan:
            n = max(1, int(pages or 1))
            lo, hi = self.estimate_call(api, n)
            total_min += lo
            total_max += hi
            items.append({
                "api": api,
                "pages": n,
                "min_cost": lo,
                "max_cost": hi,
                "calibrated": api in self.cost_override,
            })
        return {
            "items": items,
            "min_cost": round(total_min, 4),
            "max_cost": round(total_max, 4),
            "limit": self.limit,
            "remaining": self.remaining,
            "affordable": (self.limit <= 0) or (total_max <= self.remaining + 1e-9),
        }

    def check_before_call(self, api: str, pages: int = 1, *, force: bool = False) -> float:
        """发送前熔断检查：按保守上界判断是否会超预算；limit<=0 表示未开启熔断。"""
        _, hi = self.estimate_call(api, pages)
        if self.limit <= 0 or force or hi <= 0:
            return hi
        if self.spent + hi > self.limit + 1e-9:
            raise BudgetExceeded(
                f"本轮积分预算熔断：已消耗 {self.spent:g} 分，调用 {api} 预估最多 {hi:g} 分，"
                f"将超过单轮上限 {self.limit:g} 分（剩余额度 {self.remaining:g} 分）。",
                estimated=hi,
                spent=self.spent,
                limit=self.limit,
            )
        return hi

    def charge(self, api: str, actual_delta: float | None = None, *, pages: int = 1) -> float:
        """记录一次成功调用扣分；有响应真实 delta 时优先以真实扣费为准并更新单价校准。"""
        if actual_delta is not None and actual_delta >= 0:
            cost = round(float(actual_delta), 4)
            if pages == 1:
                self.cost_override[api] = cost
        else:
            _, cost = self.estimate_call(api, pages)
        self.spent = round(self.spent + cost, 4)
        self.history.append({"api": api, "pages": pages, "cost": cost, "actual": actual_delta is not None})
        return cost


def preflight_run_estimate(
    conn: sqlite3.Connection | None,
    *,
    dual_category: bool = False,
    basic_info_limit: int = 1,
    video_detail_limit: int = 2,
    enable_repro: bool = False,
    remaining_credits: float | None = None,
) -> dict[str, Any]:
    """估算单轮实时模式运行的保守积分消耗（0 网络请求，供后台与前端展示）。"""
    calibrated = calibrated_costs_from_db(conn)
    plan: list[tuple[str, int]] = [
        ("product_category_search", 2 if dual_category else 1),
        ("product_library_custom_search_product", 2 if dual_category else 1),
    ]
    if basic_info_limit > 0:
        plan.append(("product_basic_info", basic_info_limit))
    plan.append(("product_related_commerce_video_list", 1))
    if video_detail_limit > 0:
        plan.append(("video_detail_info", video_detail_limit))
    if enable_repro:
        plan.append(("product_key_metrics_live_video_author_sales_data_daily_detail", 1))
        plan.append(("product_related_commerce_author_list", 1))

    limit_val = float(remaining_credits) if remaining_credits is not None else 0.0
    budget = PointsBudget(limit=limit_val, cost_override=calibrated)
    est = budget.preflight(plan)
    est["calibrated_apis"] = sorted(calibrated.keys())
    est["remaining_credits"] = remaining_credits
    est["repro_safe"] = (remaining_credits is None) or (float(remaining_credits) >= 30.0)
    est["max_pages_by_api"] = dict(MAX_PAGES_BY_API)
    return est
