# -*- coding: utf-8 -*-
"""Plan A → B1 → B2 渐进选品：只在同一批候选里降级，绝不跌穿硬底线。

Plan A：精准子类目 + 价格带 + sort=duration_aweme_amount 取回的池子，
        本地严卡佣金 ≥ 需求门槛（默认 15%）、周销售额 ≥ 25,000、视频有出单。
Plan B：Plan A 归零时 0 积分复用首轮 50 条原始报文解析出的候选池。
        B1 只把销售额放宽到 ≥10,000，佣金仍严卡需求门槛；
        B2 仍守佣金 ≥10% / 销售额 ≥10,000 / 视频有出单，按
        「佣金接近需求值 + 视频销售额」排序取最接近的前 3。
Plan C：B 也归零才扩大类重拉一页（由客户端执行，最多 +1 次），
        再按本模块 A → B 重筛；仍归零则给明确放宽建议，宁缺毋滥。

本模块是纯本地计算：不联网、不读 Key、不写库、不改商品事实。
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field

from app.chanmama import taxonomy
from app.industry_profiles import get_profile

from app.workflow import qualification, rules
from app.workflow.products import Product

HARD_MIN_COMMISSION = 10.0
HARD_MIN_SALES = 10_000.0

PLAN_LABELS = {
    "A": "Plan A 精准严选",
    "B1": "Plan B1 同池·放宽销售额",
    "B2": "Plan B2 同池·佣金接近度",
    "C_A": "Plan C 扩类目·精准严选",
    "C_B1": "Plan C 扩类目·放宽销售额",
    "C_B2": "Plan C 扩类目·佣金接近度",
    "EXHAUSTED": "触底·宁缺毋滥",
}


def commission_rate(product: Product) -> float | None:
    public_rate = getattr(product, "public_commission_rate", None)
    baseline = public_rate if public_rate is not None and str(public_rate).strip() != "" else (
        product.confirmed_commission_rate or product.commission_rate
    )
    return qualification._rate(baseline)


def sales_lower(product: Product) -> float | None:
    return rules.interval_lower(product.sales_amount_7d)


def video_sales_lower(product: Product) -> float:
    """视频侧出单额下限；接口没给该字段时视为未知，不武断判 0。"""
    value = product.author_channel_sales_7d
    if value in (None, ""):
        return 0.0
    lower = rules.interval_lower(value)
    return lower or 0.0


def has_video_orders(product: Product) -> bool:
    value = product.author_channel_sales_7d
    if value in (None, "", "暂无", "-"):
        return True  # 未知不判死刑；显式 0 / 纯直播品才淘汰
    return video_sales_lower(product) > 0


def hard_floor_ok(product: Product, gate: dict | None = None) -> bool:
    """硬底线：佣金 ≥10%、周销售额 ≥10,000、视频有出单、合规非 ❌。"""
    rate = commission_rate(product)
    lower = sales_lower(product)
    gate = gate or rules.four_gates(product)
    return (
        rate is not None and rate >= HARD_MIN_COMMISSION
        and lower is not None and lower >= HARD_MIN_SALES
        and has_video_orders(product)
        and gate.get("compliance", {}).get("status") != "❌"
        and (get_profile().name != "beauty" or not (
            taxonomy.product_taxonomy(product)[2] or taxonomy.strict_categories(product)))
    )


@dataclass
class PlanDecision:
    plan: str
    notice: str
    products: list[Product] = field(default_factory=list)
    rejected: list[dict] = field(default_factory=list)
    min_sales: float = qualification.DEFAULT_MIN_SALES
    min_commission: float = qualification.DEFAULT_MIN_COMMISSION
    pool_size: int = 0
    hard_floor: dict = field(default_factory=dict)
    exhausted: bool = False
    suggestion: str = ""
    extra: dict = field(default_factory=dict)

    @property
    def label(self) -> str:
        return PLAN_LABELS.get(self.plan, self.plan)

    def as_dict(self) -> dict:
        return {
            "plan": self.plan,
            "label": self.label,
            "notice": self.notice,
            "selected": [p.full_name for p in self.products],
            "rejected_count": len(self.rejected),
            "pool_size": self.pool_size,
            "min_sales": self.min_sales,
            "min_commission": self.min_commission,
            "hard_floor": dict(self.hard_floor),
            "exhausted": self.exhausted,
            "suggestion": self.suggestion,
            **self.extra,
        }


def _reject(product: Product, reason: str) -> dict:
    return {"title": product.full_name, "reason": reason}


def _closest_b2(rows: list[tuple[Product, float]], target: float) -> list[Product]:
    """佣金最接近需求值；同接近度时视频销售额高者优先。"""
    return [
        p for p, _ in sorted(
            rows,
            key=lambda row: (
                abs(row[1] - target),
                -video_sales_lower(row[0]),
                -(sales_lower(row[0]) or 0),
            ),
        )[:3]
    ]


_SUGGESTIONS = {
    "category_mismatch": "减少细分词限制，或扩大到上一级类目再筛选。",
    "commission_missing": "人工核对公开佣金率；不能以佣金金额或明确标记的活动高佣代替。",
    "commission_below_minimum": "人工确认后下调需求佣金门槛，但不得跌破 10% 硬底线。",
    "sales_missing": "补充可核实的同周期销售额记录，不用断档数据推算。",
    "sales_below_minimum": "确认后降低需求销售额，仍须保持周销售额 1 万元硬底线。",
    "video_no_orders": "换看有短视频出单记录的商品。",
    "price_out_of_range": "调整目标到手价区间，未返回到手价的商品仍需在详情页核对。",
    "efficacy_mismatch": "减少非必要功效条件。",
    "compliance_blocked": "剔除禁入商品，不放宽合规条件。",
    "compliance_manual_review": "先人工核验资质及备案；核验前不推广。",
}


def _diagnostics(details, manual_review, pool_size):
    counts = Counter(code for row in details for code in row["codes"])
    suggestions = [text for code, text in _SUGGESTIONS.items() if counts[code]]
    if not pool_size:
        suggestions.append("本地商品池无可用快照；可使用测试样例，或人工确认后另行取数。")
    return {"rejection_distribution": dict(counts), "suggestions": suggestions,
            "manual_compliance_review": manual_review}


def select_plan(
    pool: list[Product],
    gates: dict[str, dict] | None = None,
    min_sales: float = qualification.DEFAULT_MIN_SALES,
    min_commission: float = qualification.DEFAULT_MIN_COMMISSION,
    stage: str = "newbie",
    prefix: str = "",
    price_range: dict | None = None,
    category: str | None = None,
    efficacy: str | None = None,
    category_scope: taxonomy.BeautySelection | None = None,
) -> PlanDecision:
    """筛选类别、价格与合规一次；仅可按现有 A/B 规则放宽销售额或佣金。"""
    pool = pool or []
    gates = gates or {}
    selected = {"A": [], "B1": [], "B2": []}
    rejected, manual_review = [], []
    beauty = get_profile().name == "beauty"
    for p in pool:
        gate = gates.get(p.full_name) or rules.four_gates(p)
        why = qualification.rejection_details(p, min_sales, min_commission, gate,
                                               price_range, category, efficacy, category_scope)
        if not has_video_orders(p):
            why["video_no_orders"] = "视频无出单（周视频销售额为 0）"
        strict = taxonomy.strict_categories(p) if beauty else []
        if strict and not taxonomy.product_taxonomy(p)[2] and "category_mismatch" not in why:
            why.setdefault("compliance_manual_review", qualification.COMPLIANCE_STRICT_NOTICE)
            manual_review.append({"title": p.full_name, "product_id": p.product_id or p.promotion_id,
                                  "categories": strict, "compliance_strict": True,
                                  "notice": qualification.COMPLIANCE_STRICT_NOTICE})
        if not why:
            selected["A"].append((p, gate, []))
            continue
        rejected.append({"title": p.full_name, "reason": "；".join(why.values()), "codes": list(why)})
        if not why.keys() <= {"sales_below_minimum", "commission_below_minimum"}:
            continue
        lower, rate = sales_lower(p), commission_rate(p)
        if lower is None or rate is None or lower < HARD_MIN_SALES or rate < HARD_MIN_COMMISSION:
            continue
        if rate >= min_commission:
            selected["B1"].append((p, gate, []))
        else:
            selected["B2"].append((p, rate))

    hard_floor = {"commission": HARD_MIN_COMMISSION, "sales": HARD_MIN_SALES, "video_orders": ">0"}
    shared = dict(rejected=rejected, pool_size=len(pool), hard_floor=hard_floor,
                  extra=_diagnostics(rejected, manual_review, len(pool)))
    for plan in ("A", "B1", "B2"):
        rows = selected[plan]
        if not rows:
            continue
        if plan == "B2":
            products = _closest_b2(rows, min_commission)
            best = commission_rate(products[0])
            shared["extra"].update(requested_commission=min_commission, closest_commission=best)
            notice = (f"未找到完全满足 {min_commission:g}% 佣金的商品，已启动 Plan B2（同池、0 积分）："
                      f"保持 {HARD_MIN_COMMISSION:g}% 硬底线，最接近需求为 {best:g}%。")
        else:
            products = [row[0] for row in qualification.sort_for_stage(rows, stage)]
            notice = (f"Plan A 精准严选命中：{min_commission:g}% 佣金、{min_sales:g} 元周销售额达标。"
                      if plan == "A" else f"已启动 Plan B1（同池、0 积分）：佣金仍 ≥{min_commission:g}%，"
                      f"周销售额放宽至 ≥{HARD_MIN_SALES:g} 元。")
        return PlanDecision(plan=f"{prefix}_{plan}" if prefix else plan, notice=notice, products=products,
                            min_sales=min_sales if plan == "A" else HARD_MIN_SALES,
                            min_commission=HARD_MIN_COMMISSION if plan == "B2" else min_commission, **shared)
    return PlanDecision(plan="EXHAUSTED", exhausted=True,
                        notice="Plan A/B 均无达标商品：未放宽合规和销售额、佣金硬底线。",
                        min_sales=HARD_MIN_SALES, min_commission=HARD_MIN_COMMISSION,
                        suggestion=" ".join(shared["extra"]["suggestions"]), **shared)
