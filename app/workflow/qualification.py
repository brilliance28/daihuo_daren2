# -*- coding: utf-8 -*-
"""v2.1 硬准入：达标之后再谈推荐排序，宁缺毋滥。"""
from __future__ import annotations

import re

from app.workflow.products import Product
from app.workflow import rules
from app.chanmama import taxonomy
from app.industry_profiles import get_profile

COMPLIANCE_STRICT_NOTICE = "强合规：需人工核验商品资质及备案，核验前不可自动推荐或生成推广脚本。"

class NoQualifiedProduct(Exception):
    """当前条件下没有达标商品；禁止调用模型编造主推。"""
    status = "no_qualified_product"

    def __init__(self, message: str = "当前条件下未找到达标热销主推", *, detail=None):
        super().__init__(message)
        self.message = message
        self.detail = detail or {}


DEFAULT_MIN_SALES = 25_000.0
DEFAULT_MIN_COMMISSION = 15.0
STAGE_LABELS = {
    "newbie": "新手跑量",
    "waist": "腰部抢空位",
    "head": "头部稳大盘",
}


def _rate(value: object) -> float | None:
    text = str(value or "").strip().replace("%", "")
    if not text or text == "-":
        return None
    try:
        number = float(text)
    except (TypeError, ValueError):
        return None
    return number if 0 < number <= 100 else None


def _commission_baseline(product: Product):
    from app.workflow.products import _percent_value
    meta = (product.field_meta or {}).get("public_commission_rate", {})
    if meta.get("status") in ("unverified", "not_returned"):
        return None
    return _percent_value(meta.get("value", product.public_commission_rate))


def compliance_category(product):
    if str(product.category_id).strip() == "30655":
        return "compliance_blocked"
    if get_profile().name == "beauty":
        if taxonomy.product_taxonomy(product)[2]:
            return "compliance_blocked"
        if taxonomy.strict_categories(product):
            return "compliance_manual_review"
    return None


def metric_range(product, period="week", metric="amount"):
    actual = product.stat_period
    if not actual and product.stat_window:
        match = re.search(r"近(\d+)[天日]", product.stat_window)
        actual = {"1": "day", "7": "week", "30": "month"}.get(match[1], "unknown") if match else "unknown"
    actual = actual or ("unknown" if product.is_live or product.data_source else "week")
    if actual != period:
        return None
    value = getattr(product, f"period_sales_{metric}")
    if value in (None, "") and period == "week":
        value = getattr(product, f"sales_{metric}_7d")
    return rules.interval_bounds(value)


def actual_price(product):
    meta = (product.field_meta or {}).get("actual_price", {})
    value = meta.get("value", product.actual_price) if meta.get("status") not in ("unverified", "not_returned") else None
    m = re.fullmatch(r"\s*[¥￥]?\s*(\d+(?:\.\d+)?)\s*元?\s*", str(value or ""))
    return float(m[1]) if m and 0 < float(m[1]) < float("inf") else None


def rejection_details(product: Product, min_sales: float = DEFAULT_MIN_SALES,
                      min_commission: float = DEFAULT_MIN_COMMISSION,
                      gate: dict | None = None, price_range: dict | None = None,
                      category: str | None = None, efficacy: str | None = None,
                      category_scope: taxonomy.BeautySelection | None = None, *,
                      period="week", metric="amount", demo=False, min_other_sales=None,
                      allow_pending_commission=False) -> dict[str, str]:
    reasons = {}
    compliance = compliance_category(product)
    if compliance == "compliance_manual_review":
        reasons[compliance] = COMPLIANCE_STRICT_NOTICE
    elif compliance:
        reasons[compliance] = "商品属于非美妆类目或命中类目黑名单"
    def sales_reasons(threshold, name, suffix=""):
        if threshold is None:
            return
        bounds = metric_range(product, period, name)
        label = "销量" if name == "volume" else "销售额"
        if bounds is None:
            reasons["sales_missing" + suffix] = f"缺少同周期{label}证据"
        elif bounds[0] < threshold:
            key = "sales_crosses_minimum" if bounds[1] >= threshold else "sales_below_minimum"
            reasons[key + suffix] = f"{label}区间跨门槛，不能确定达标" if bounds[1] >= threshold else f"{label}区间低于门槛"

    sales_reasons(min_sales, metric)
    sales_reasons(min_other_sales, "amount" if metric == "volume" else "volume", "_other")
    if price_range:
        price = actual_price(product)
        if price is None and demo and not product.data_source and product.price > 0:
            price = product.price
        if price is None:
            reasons["price_missing"] = "真实到手价未返回，需人工核验"
        elif not price_range["min"] <= price <= price_range["max"]:
            reasons["price_out_of_range"] = "已核实到手价不在用户指定价格带内"
    if get_profile().name == "beauty":
        if category_scope is None:
            from types import SimpleNamespace
            category_scope = taxonomy.selection_for(SimpleNamespace(
                category=taxonomy.FULL if category == taxonomy.BEAUTY_ROOT else category))
        _, _, blocked = taxonomy.product_taxonomy(product)
        if blocked:
            reasons["compliance_blocked"] = "商品属于非美妆类目或命中类目黑名单"
        elif not taxonomy.matches_selection(product, category_scope):
            reasons["category_mismatch"] = "商品不符合指定类目或细分词"
    elif category and product.category and str(product.category).strip() != category.strip():
        reasons["category_mismatch"] = "已返回商品类目与指定品类不符"
    if efficacy and product.main_efficacy:
        _demo_re = re.compile(
            r"(?:\d+\s*[-~～到至]\s*\d+\s*岁|\d+\s*岁(?:以上|以下)?|学生(?:党)?|白领|上班族|宝妈|妈妈|女生|女性|男生|男性|人群|(?:新)?一线|城市|早八|通勤|熬夜)"
        )
        eff_tokens = [
            tok for tok in re.split(r"[、，,;；\s]+", str(efficacy))
            if tok and not _demo_re.search(tok)
        ]
        eff_hay = f"{product.main_efficacy} {product.title or ''}"
        if eff_tokens and not any(tok in eff_hay for tok in eff_tokens):
            reasons["efficacy_mismatch"] = "已返回商品功效与指定功效不符"
    if product.search_commission_status not in ("", "returned", "independent") or (
        product.search_commission_status == "returned" and not _rate(product.chanxuan_commission_rate)
    ) or (
        not product.search_commission_status and (product.is_live or "蝉妈妈" in product.data_source or "chanmama" in product.data_source.lower())
        and "官方商品热销榜" not in product.source_note and not _rate(product.chanxuan_commission_rate)
    ):
        reasons["search_commission_missing"] = "搜索源蝉选佣金比例未返回，不准入"
    rate = _commission_baseline(product)
    if rate is None and demo and not (product.data_source or product.is_live or product.search_commission_status):
        rate = _rate(product.commission_rate)
    if rate is None:
        reasons["commission_missing"] = "常规公开佣金率缺失或口径未核实"
        search_rate = _rate(product.chanxuan_commission_rate)
        if (allow_pending_commission and search_rate is not None and search_rate > 0
                and product.search_commission_status == "returned"
                and min_commission is not None and search_rate < min_commission):
            reasons["commission_below_minimum"] = f"蝉选佣金比例参考值 {search_rate:g}% 低于显式 {min_commission:g}% 门槛"
    elif min_commission is not None and rate < min_commission:
        reasons["commission_below_minimum"] = f"已核实佣金率 {rate:g}% 低于 {min_commission:g}%"
    gate = gate or rules.four_gates(product)
    if not compliance and gate.get("compliance", {}).get("status") == "❌":
        reasons.setdefault("compliance_blocked", "四关能合规不通过：" + str(gate["compliance"].get("reason") or ""))
    return reasons


def rejection_reasons(product: Product, min_sales: float = DEFAULT_MIN_SALES,
                      min_commission: float = DEFAULT_MIN_COMMISSION,
                      gate: dict | None = None, price_range: dict | None = None,
                      category: str | None = None, efficacy: str | None = None,
                      category_scope: taxonomy.BeautySelection | None = None) -> list[str]:
    return list(rejection_details(product, min_sales, min_commission, gate, price_range,
                                  category, efficacy, category_scope).values())


def is_qualified(product: Product, min_sales: float = DEFAULT_MIN_SALES,
                 min_commission: float = DEFAULT_MIN_COMMISSION,
                 gate: dict | None = None, price_range: dict | None = None,
                 category: str | None = None, efficacy: str | None = None) -> bool:
    return not rejection_reasons(product, min_sales, min_commission, gate,
                                 price_range=price_range, category=category, efficacy=efficacy)


def partition(products: list[Product], gates: dict[str, dict],
              min_sales: float = DEFAULT_MIN_SALES,
              min_commission: float = DEFAULT_MIN_COMMISSION,
              price_range: dict | None = None, category: str | None = None,
              efficacy: str | None = None, category_scope: taxonomy.BeautySelection | None = None):
    qualified, rejected = [], []
    for product in products:
        gate = gates.get(product.full_name) or rules.four_gates(product)
        reasons = rejection_reasons(product, min_sales, min_commission, gate,
                                    price_range=price_range, category=category, efficacy=efficacy,
                                    category_scope=category_scope)
        (rejected if reasons else qualified).append((product, gate, reasons))
    return qualified, rejected


def sort_for_stage(rows: list[tuple[Product, dict, list[str]]], stage: str) -> list[tuple[Product, dict, list[str]]]:
    """达人阶段只调节达标候选内部权重，不改变准入结论。"""
    def score(row):
        product, gate, _ = row
        sales = rules.interval_lower(product.sales_amount_7d) or 0
        rate = _rate(_commission_baseline(product)) or 0
        level = gate.get("competition")
        try:
            price = float(product.price or 0)
        except (TypeError, ValueError):
            price = 0
        if stage == "newbie":
            return (level == "空位", price <= 150, rate, sales)
        if stage == "waist":
            return (level == "空位", sales, rate, -price)
        if stage == "head":
            try:
                shop = float(product.shop_score or 0)
            except (TypeError, ValueError):
                shop = 0
            return (shop, sales, rate, level == "拥挤")
        return (sales, rate, level == "空位", -price)
    return sorted(rows, key=score, reverse=True)
