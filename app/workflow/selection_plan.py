# -*- coding: utf-8 -*-
"""Local, evidence-based selection; no IO or model calls."""
from collections import Counter
from dataclasses import dataclass, field, replace

from app.config import settings
from app.industry_profiles import get_profile
from app.workflow import qualification as q, rules
from app.workflow.products import Product, public_dict

# Legacy client query compatibility only; not rules for the v2 workflow.
HARD_MIN_COMMISSION = 10.0
HARD_MIN_SALES = 10_000.0
commission_rate = q._commission_baseline


@dataclass
class PlanDecision:
    plan: str
    notice: str
    products: list[Product] = field(default_factory=list)
    rejected: list[dict] = field(default_factory=list)
    min_sales: float | None = None
    min_commission: float | None = None
    pool_size: int = 0
    hard_floor: dict = field(default_factory=dict)
    exhausted: bool = False
    suggestion: str = ""
    extra: dict = field(default_factory=dict)

    def as_dict(self):
        return {"plan": self.plan, "label": self.notice, "notice": self.notice,
                "selected": [p.full_name for p in self.products], "rejected_count": len(self.rejected),
                "min_sales": self.min_sales, "min_commission": self.min_commission,
                "pool_size": self.pool_size, "hard_floor": self.hard_floor,
                "exhausted": self.exhausted, "suggestion": self.suggestion, **self.extra}


def _rate(p, demo):
    rate = commission_rate(p)
    return q._rate(p.commission_rate) if rate is None and demo and not (
        p.is_live or p.data_source or p.search_commission_status) else rate


def _price_items(p, demo):
    if demo and not (p.is_live or p.data_source or p.search_commission_status):
        return []
    checks = public_dict(p)["manual_checklist"]
    ids = (0, 1, 3) if get_profile().name == "beauty" else (0, 1)
    return [checks[i] for i in ids if checks[i]["status"] in ("not_returned", "unverified")
            or (i == 0 and q.actual_price(p) is None)]


def _relaxations(p, why, min_sales, min_commission, band, comm_source, period, metric):
    accepted = {}
    if "sales_crosses_minimum" in why:
        accepted["sales_crosses_minimum"] = (1, "销量/销售额区间跨门槛，待核验")
    bounds = q.metric_range(p, period, metric)
    shortfall = settings.selection_plan_b_sales_shortfall
    if shortfall > 0 and "sales_below_minimum" in why and bounds and bounds[0] >= min_sales - shortfall:
        accepted["sales_below_minimum"] = (1, "同周期销量/销售额略低于基线")
    price = q.actual_price(p)
    if "price_out_of_range" in why and band and band.get("kind") == "single" and price is not None:
        target = band["target"]
        tolerance = min(0.15, settings.selection_plan_b_price_tolerance)
        if round(target * (1 - tolerance), 10) <= price <= round(target * (1 + tolerance), 10):
            accepted["price_out_of_range"] = (2, "单值到手价容差放宽至 ±15%")
    rate = commission_rate(p)
    if "commission_below_minimum" in why and comm_source == "meeting_baseline" and rate is not None:
        if rate >= max(0, min_commission - min(5, settings.selection_plan_b_commission_pp)):
            accepted["commission_below_minimum"] = (3, "会议基线佣金放宽不超过 5 个百分点")
    return accepted


def finalize_diagnostics(outcome, decisions):
    rows, checks = {}, {}
    for decision in decisions:
        for row in decision.rejected:
            rows.setdefault(row["id"], set()).update(row["codes"])
        for item in decision.extra.get("manual_review", []):
            checks.setdefault(item["id"], item)
    counts = Counter(code for codes in rows.values() for code in codes)
    suggestions = []
    if counts["category_mismatch"]:
        suggestions.append("可由用户调整细分词或类目；跨级参考不视为原类目命中。")
    if any(counts[k] for k in ("sales_missing", "sales_crosses_minimum", "sales_below_minimum")):
        suggestions.append("可补充同口径同周期销量/销售额，或由用户调整热销门槛。")
    if counts["price_out_of_range"]:
        suggestions.append("可由用户调整价格区间，绝对上限不会自动放宽。")
    if counts["efficacy_mismatch"]:
        suggestions.append("可由用户调整非必要功效条件。")
    if not any(d.pool_size for d in decisions):
        suggestions.append("本地商品池无可用快照；可核对缓存或补充候选。")
    if not suggestions:
        suggestions.append("暂无可自动放宽项；请核验商品事实或补充本地候选。")
    outcome.extra.update(rejection_distribution=dict(counts), manual_review=list(checks.values()),
                         manual_compliance_review=[v for v in checks.values() if v["compliance_strict"]],
                         relaxable_suggestions=suggestions,
                         suggestions=["淘汰原因分布：" + ("、".join(f"{k} {v} 件" for k, v in counts.items()) or "无候选可统计"),
                                      f"人工核验清单：{len(checks)} 件" + ("（" + "、".join(v["title"] for v in list(checks.values())[:5]) + "）" if checks else ""),
                                      *suggestions])
    outcome.suggestion = " ".join(outcome.extra["suggestions"])
    return outcome


def select_plan(pool, gates=None, min_sales=q.DEFAULT_MIN_SALES, min_commission=q.DEFAULT_MIN_COMMISSION,
                stage="newbie", prefix="", price_range=None, category=None, efficacy=None, category_scope=None,
                *, period="week", metric="amount", commission_source="user_override", demo=False,
                cross_level=False, allow_cross_period=False, min_other_sales=None,
                allow_pending_commission=False):
    chosen, rejected, manual = [], [], []
    for p in pool:
        gate = (gates or {}).get(p.full_name) or rules.four_gates(p)
        why = q.rejection_details(p, min_sales, min_commission, gate, price_range, category, efficacy,
                                  category_scope, period=period, metric=metric, demo=demo, min_other_sales=min_other_sales,
                                  allow_pending_commission=allow_pending_commission)
        identity = p.product_id or p.promotion_id or p.full_name
        strict = "compliance_manual_review" in why
        items = _price_items(p, demo)
        if (strict or items) and "compliance_blocked" not in why and (strict or "category_mismatch" not in why):
            manual.append({"id": identity, "title": p.full_name, "detail_url": public_dict(p)["detail_url"],
                           "compliance_strict": strict, "items": items,
                           "notice": q.COMPLIANCE_STRICT_NOTICE if strict else "公开事实待人工核验"})
        if why or items:
            rejected.append({"id": identity, "title": p.full_name, "codes": list(dict.fromkeys([
                *why, *(["manual_verification_required"] if items else [])]))})
        blockers = set(why) - {"price_missing"}
        commission_is_pending = (
            allow_pending_commission
            and "commission_missing" in why
            and "search_commission_missing" not in why
            and "commission_below_minimum" not in why
            and p.search_commission_status == "returned"
            and (q._rate(p.chanxuan_commission_rate) or 0) > 0
        )
        allowed = _relaxations(p, why, min_sales, min_commission, price_range, commission_source, period, metric)
        if min_other_sales is not None:
            other = "amount" if metric == "volume" else "volume"
            other_why = {k.removesuffix("_other"): v for k, v in why.items() if k.endswith("_other")}
            allowed.update({k + "_other": v for k, v in _relaxations(
                p, other_why, min_other_sales, None, None, None, period, other).items()})
        period_reference = (prefix == "C" and allow_cross_period and "sales_missing" in blockers
                            and p.stat_period and p.stat_period != period
                            and q.metric_range(p, p.stat_period, metric) is not None)
        if period_reference:
            blockers.remove("sales_missing")
        if commission_is_pending and "commission_missing" in blockers:
            blockers.remove("commission_missing")
        if blockers - allowed.keys():
            continue
        reasons = [allowed[k][1] for k in sorted(blockers, key=lambda k: allowed[k][0])]
        commission_pending_notice = "待核验：常规公开佣金率未返回，挂车前须核实常规公开佣金率"
        if items or "price_missing" in why:
            reasons.append("待核验：" + "、".join(x["item"] for x in items or [{"item": "实际到手价"}]))
        if commission_is_pending:
            reasons.append(commission_pending_notice)
        if cross_level:
            reasons.append("跨级缓存参考备选（Plan C），不符合原类目")
        if period_reference:
            reasons.append("跨周期缓存参考，不能认定满足本轮销量/销售额门槛")
        price_is_missing = "price_missing" in why
        needs_check = bool(items or price_is_missing or commission_is_pending or any(k.startswith("sales_crosses_minimum") for k in blockers))
        status = ("reference" if cross_level or period_reference else
                  "pending_verification" if needs_check else "relaxed" if blockers else "qualified")
        level = (2 if cross_level or period_reference else 1 if blockers else 0,
                 max((allowed[k][0] for k in blockers), default=0), needs_check)
        bounds = q.metric_range(p, period, metric)
        rate = _rate(p, demo)
        lower = bounds[0] if bounds else None
        evidence = {"public_commission_rate": rate, "sales_lower": lower, "sales_period": period if bounds else None,
                    "sales_metric": metric if bounds else None}
        key = (*level, rate is None, -rate if rate is not None else 0, lower is None,
               -lower if lower is not None else 0, p.full_name, identity)
        chosen_reasons = list(dict.fromkeys([*(p.selection_reasons or []), *reasons]))
        chosen.append((key, replace(p, selection_status=status, selection_reasons=chosen_reasons, selection_evidence=evidence)))
    chosen.sort(key=lambda x: x[0])
    if chosen:
        first = chosen[0][0]
        products = []
        seen = set()
        for key, p in chosen:
            if key[:2] != first[:2]:
                continue
            identity = p.product_id or p.promotion_id or p.full_name
            if identity not in seen:
                products.append(p)
                seen.add(identity)
        plan = prefix or ("B" if first[0] == 1 else "PENDING" if first[2] else "A")
        if any(p.selection_status == "pending_verification" for p in products) and plan == "A":
            notice_suffix = "；另列待核验候选"
        else:
            notice_suffix = ""
        notice = {"A": "Plan A 精准严选", "B": "Plan B 同池有限放宽", "PENDING": "待核验候选（非 Plan A 达标）",
                  "C": "跨级缓存参考备选（Plan C）" if cross_level else "Plan C 同类缓存参考"}[plan] + notice_suffix
    else:
        products, plan, notice = [], "EXHAUSTED", "本轮没有可用候选"
    result = PlanDecision(plan, notice, products, rejected, min_sales, min_commission, len(pool),
                          {"commission": min_commission if commission_source == "user_override" else None},
                          not products, extra={"manual_review": manual})
    return finalize_diagnostics(result, [result])
