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

from dataclasses import dataclass, field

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
) -> PlanDecision:
    """在同一批候选上依次跑 A → B1 → B2，返回首个非空决策。"""
    gates = gates or {}
    rejected: list[dict] = []
    usable: list[Product] = []
    for p in pool or []:
        gate = gates.get(p.full_name) or rules.four_gates(p)
        if gate.get("compliance", {}).get("status") == "❌":
            rejected.append(_reject(p, "合规❌：不得占推荐位"))
        elif not has_video_orders(p):
            rejected.append(_reject(p, "视频无出单（周视频销售额为 0）"))
        else:
            usable.append(p)

    # Plan A：佣金与销售额都严卡需求门槛。
    a_rows, a_rejected = qualification.partition(usable, gates, min_sales, min_commission, price_range=price_range, category=category, efficacy=efficacy)
    a_rows = qualification.sort_for_stage(a_rows, stage)
    if a_rows:
        return PlanDecision(
            plan="A" if not prefix else "C_A",
            notice=(
                f"Plan A 精准严选命中：{min_commission:g}% 佣金、"
                f"{min_sales:g} 元周销售额与视频出单全部达标。"
            ),
            products=[row[0] for row in a_rows],
            rejected=rejected + [{"title": p.full_name, "reason": "；".join(why)} for p, _, why in a_rejected],
            min_sales=min_sales, min_commission=min_commission, pool_size=len(pool or []),
            hard_floor={"commission": HARD_MIN_COMMISSION, "sales": HARD_MIN_SALES, "video_orders": ">0"},
        )
    rejected += [{"title": p.full_name, "reason": "；".join(why)} for p, _, why in a_rejected]

    # Plan B1：0 积分复用首轮池，销售额放宽到 1 万，佣金仍严卡需求。
    b1_rows, b1_rejected = qualification.partition(usable, gates, HARD_MIN_SALES, min_commission, price_range=price_range, category=category, efficacy=efficacy)
    b1_rows = qualification.sort_for_stage(b1_rows, stage)
    if b1_rows:
        return PlanDecision(
            plan="B1" if not prefix else "C_B1",
            notice=(
                f"未找到完全满足 {min_commission:g}% 佣金且 {min_sales:g} 元周销售额的商品，"
                f"已启动 Plan B1（不重新取数、0 积分）：佣金仍严卡 ≥{min_commission:g}%，"
                f"仅将周销售额放宽至 ≥{HARD_MIN_SALES:g} 元。"
            ),
            products=[row[0] for row in b1_rows],
            rejected=rejected + [{"title": p.full_name, "reason": "；".join(why)} for p, _, why in b1_rejected],
            min_sales=HARD_MIN_SALES, min_commission=min_commission, pool_size=len(pool or []),
            hard_floor={"commission": HARD_MIN_COMMISSION, "sales": HARD_MIN_SALES, "video_orders": ">0"},
        )
    rejected += [{"title": p.full_name, "reason": "；".join(why)} for p, _, why in b1_rejected]

    # Plan B2：硬底线内选低于需求佣金、但最接近需求值的前 3。
    b2_rows: list[tuple[Product, float]] = []
    for p in usable:
        gate = gates.get(p.full_name) or rules.four_gates(p)
        rate = commission_rate(p)
        if rate is None or rate < HARD_MIN_COMMISSION or rate >= min_commission:
            continue
        reasons = qualification.rejection_reasons(p, HARD_MIN_SALES, HARD_MIN_COMMISSION, gate, price_range=price_range, category=category, efficacy=efficacy)
        if not reasons:
            b2_rows.append((p, rate))
    closest = _closest_b2(b2_rows, min_commission)
    if closest:
        best = commission_rate(closest[0])
        return PlanDecision(
            plan="B2" if not prefix else "C_B2",
            notice=(
                f"未找到完全满足 {min_commission:g}% 佣金的商品，"
                f"已启动 Plan B2（不重新取数、0 积分）："
                f"在佣金 ≥{HARD_MIN_COMMISSION:g}%、周销售额 ≥{HARD_MIN_SALES:g} 元、视频有出单的硬底线内，"
                f"匹配最接近需求的 {best:g}% 高佣款（按佣金接近度 + 视频销售额排序，最多 3 款）。"
            ),
            products=closest,
            rejected=rejected,
            min_sales=HARD_MIN_SALES, min_commission=HARD_MIN_COMMISSION,
            pool_size=len(pool or []),
            hard_floor={"commission": HARD_MIN_COMMISSION, "sales": HARD_MIN_SALES, "video_orders": ">0"},
            extra={"requested_commission": min_commission, "closest_commission": best},
        )
    return PlanDecision(
        plan="EXHAUSTED",
        notice=(
            f"Plan A/B 均无达标商品：已守住佣金 ≥{HARD_MIN_COMMISSION:g}%、"
            f"周销售额 ≥{HARD_MIN_SALES:g} 元、视频有出单的硬底线，"
            "宁缺毋滥，不推荐滞销/低佣品。"
        ),
        rejected=rejected, min_sales=HARD_MIN_SALES, min_commission=HARD_MIN_COMMISSION,
        pool_size=len(pool or []), exhausted=True,
        hard_floor={"commission": HARD_MIN_COMMISSION, "sales": HARD_MIN_SALES, "video_orders": ">0"},
        suggestion="建议放宽价格带或类目后重新取数；也可由人工确认后调整销售额/佣金门槛。",
    )
