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
    """公开常规率优先；历史记录无双佣金字段时回退旧平铺口径。"""
    public_rate = getattr(product, "public_commission_rate", None)
    if public_rate is not None and str(public_rate).strip() != "":
        return public_rate
    return product.confirmed_commission_rate or product.commission_rate


def rejection_details(product: Product, min_sales: float = DEFAULT_MIN_SALES,
                      min_commission: float = DEFAULT_MIN_COMMISSION,
                      gate: dict | None = None, price_range: dict | None = None,
                      category: str | None = None, efficacy: str | None = None,
                      category_scope: taxonomy.BeautySelection | None = None) -> dict[str, str]:
    reasons = {}
    lower = rules.interval_lower(product.sales_amount_7d)
    if lower is None:
        reasons["sales_missing"] = "近7天销售额区间缺失，无法核实热销门槛"
    elif lower < min_sales:
        reasons["sales_below_minimum"] = f"近7天销售额区间下限 {lower:g} 元低于 {min_sales:g} 元"
    if price_range:
        meta = (product.field_meta or {}).get("actual_price", {})
        actual = getattr(product, "actual_price", None)
        if product.price_status not in ("not_returned", "unverified") and meta.get("status") not in ("not_returned", "unverified"):
            try:
                actual_value = float(actual if actual not in (None, "") else meta.get("value"))
            except (TypeError, ValueError):
                actual_value = 0
            if actual_value > 0 and not price_range["min"] <= actual_value <= price_range["max"]:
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
    if efficacy and product.main_efficacy and not any(
        token in str(product.main_efficacy) for token in re.split(r"[、，,;；\s]+", efficacy) if token
    ):
        reasons["efficacy_mismatch"] = "已返回商品功效与指定功效不符"
    rate = _rate(_commission_baseline(product))
    if rate is None:
        reasons["commission_missing"] = "公开/旧口径蝉选佣金率缺失"
    elif rate < min_commission:
        reasons["commission_below_minimum"] = f"已核实佣金率 {rate:g}% 低于 {min_commission:g}%"
    gate = gate or rules.four_gates(product)
    if gate.get("compliance", {}).get("status") == "❌":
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
