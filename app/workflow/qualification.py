# -*- coding: utf-8 -*-
"""v2.1 硬准入：达标之后再谈推荐排序，宁缺毋滥。"""
from __future__ import annotations

from app.workflow.products import Product
from app.workflow import rules

class NoQualifiedProduct(Exception):
    """当前条件下没有达标商品；禁止调用模型编造主推。"""
    status = "no_qualified_product"

    def __init__(self, message: str = "当前条件下未找到达标热销主推"):
        super().__init__(message)
        self.message = message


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


def rejection_reasons(product: Product, min_sales: float = DEFAULT_MIN_SALES,
                      min_commission: float = DEFAULT_MIN_COMMISSION,
                      gate: dict | None = None) -> list[str]:
    reasons: list[str] = []
    lower = rules.interval_lower(product.sales_amount_7d)
    if lower is None:
        reasons.append("近7天销售额区间缺失，无法核实热销门槛")
    elif lower < min_sales:
        reasons.append(f"近7天销售额区间下限 {lower:g} 元低于 {min_sales:g} 元")
    rate = _rate(_commission_baseline(product))
    if rate is None:
        reasons.append("无已核实蝉选佣金率")
    elif rate < min_commission:
        reasons.append(f"已核实佣金率 {rate:g}% 低于 {min_commission:g}%")
    gate = gate or rules.four_gates(product)
    if gate.get("compliance", {}).get("status") == "❌":
        reasons.append("四关能合规不通过：" + str(gate["compliance"].get("reason") or ""))
    return reasons


def is_qualified(product: Product, min_sales: float = DEFAULT_MIN_SALES,
                 min_commission: float = DEFAULT_MIN_COMMISSION,
                 gate: dict | None = None) -> bool:
    return not rejection_reasons(product, min_sales, min_commission, gate)


def partition(products: list[Product], gates: dict[str, dict],
              min_sales: float = DEFAULT_MIN_SALES,
              min_commission: float = DEFAULT_MIN_COMMISSION):
    qualified, rejected = [], []
    for product in products:
        gate = gates.get(product.full_name) or rules.four_gates(product)
        reasons = rejection_reasons(product, min_sales, min_commission, gate)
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
