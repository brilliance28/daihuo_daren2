# -*- coding: utf-8 -*-
"""Two-stage candidate checkpoint, manual facts, and atomic confirmation."""
import json
import math
import re
from contextlib import closing
from dataclasses import replace
from datetime import date
from decimal import Decimal
from uuid import uuid4

from app.chanmama import client as cm
from app.chanmama.product_details import apply_basic
from app.db.base import connect
from app.industry_profiles import use_profile
from app.workflow import qualification, rules
from app.workflow.admission import evaluate_admission
from app.workflow.products import Product, public_dict

AWAITING = "awaiting_confirmation"
TWO_STAGE = "two_stage"
_SCORE_FIELDS = {"shop_score", "product_score", "merchant_score", "logistics_score"}
_TEXT_FIELDS = {"filing_no", "coupon_activity"}
_ALLOWED = _SCORE_FIELDS | _TEXT_FIELDS | {"actual_price", "total_stock", "high_commission_expiry"}


class ConfirmationError(Exception):
    def __init__(self, status, code, message):
        super().__init__(message)
        self.status = status
        self.code = code


def checkpoint_for(products, decision, conditions, **context):
    return {
        **context, "decision": decision, "effective_conditions": conditions,
        "candidates": [{"candidate_id": uuid4().hex, "product": product.as_dict()} for product in products],
    }


def public_selection(checkpoint):
    return {
        "effective_conditions": checkpoint["effective_conditions"],
        "plan": checkpoint["decision"]["plan"], "plan_notice": checkpoint["decision"]["notice"],
        **{key: checkpoint["decision"][key] for key in ("manual_review", "rejection_distribution", "suggestions", "benchmark_creator_tracks")
           if key in checkpoint["decision"]},
        "candidates": [{**public_dict(Product(**row["product"])), "candidate_id": row["candidate_id"]}
                       for row in checkpoint["candidates"]],
    }


def publish_pause(conn, run_id, checkpoint, duration):
    result = {"query_scope": "selection", "selection": public_selection(checkpoint)}
    with conn:
        updated = conn.execute(
            "UPDATE runs SET status=?, selection_checkpoint_json=?, result_json=?, duration_ms=?"
            " WHERE id=? AND status='running' AND selection_checkpoint_json IS NULL",
            (AWAITING, json.dumps(checkpoint, ensure_ascii=False, allow_nan=False),
             json.dumps(result, ensure_ascii=False, allow_nan=False), duration, run_id),
        )
        if updated.rowcount != 1:
            raise RuntimeError("候选检查点发布失败：运行已不在初筛状态")
    return {**result, "status": AWAITING, "run_id": run_id}


def normalize_verified(fields):
    clean = {}
    for name, value in fields.items():
        valid = name in _ALLOWED
        if name == "total_stock":
            valid = type(value) is int and 0 <= value <= 2**63 - 1
        elif name == "actual_price" or name in _SCORE_FIELDS:
            limit = 10**9 if name == "actual_price" else 5
            valid = type(value) in (int, float) and 0 <= value <= limit and math.isfinite(value)
            if valid and name == "actual_price":
                amount = Decimal(str(value))
                valid = amount == amount.quantize(Decimal("0.01"))
        elif name == "high_commission_expiry":
            try:
                valid = isinstance(value, str) and date.fromisoformat(value).isoformat() == value
            except ValueError:
                valid = False
        elif name in _TEXT_FIELDS:
            valid = (isinstance(value, str) and 0 < len(value.strip()) <= (80 if name == "filing_no" else 240)
                     and value.strip().casefold() not in {"无", "未知", "待核实", "未返回", "—", "-", "null", "none", "n/a"}
                     and all(ch.isprintable() for ch in value))
        if not valid:
            raise ConfirmationError(422, "INVALID_VERIFIED_FIELDS", "核实字段不受支持或值格式不正确")
        clean[name] = value.strip() if isinstance(value, str) else value
    return clean


def merge_verified(product, fields):
    if not fields:
        return product
    meta = dict(product.field_meta)
    for name, value in fields.items():
        meta[name] = {"value": value, "status": "verified_external", "source": "manual_verify"}
    patch = dict(fields, field_meta=meta)
    if "actual_price" in fields:
        value = fields["actual_price"]
        # The existing script price gate accepts integer yuan only.
        patch["price"] = int(value) if value == int(value) else 0
        patch["price_status"] = "已人工核实" if patch["price"] else "精确价格见人工核对清单，不在口播报价"
        meta["price"] = {"value": patch["price"] or None,
                         "status": "verified_external" if patch["price"] else "unverified",
                         "source": "manual_verify"}
    refresh = {"当前库存": {"total_stock"}, "活动佣金有效期及适用性": {"high_commission_expiry"},
               "商品/商家/物流体验分及拆分项": _SCORE_FIELDS}
    patch["manual_checklist"] = [item for item in product.manual_checklist if isinstance(item, dict)
                                  and not refresh.get(item.get("item"), set()).intersection(fields)]
    product = replace(product, **patch)
    view = public_dict(product)
    scores = [view["field_meta"][name] for name in _SCORE_FIELDS]
    if _SCORE_FIELDS.intersection(fields):
        score_check = view["manual_checklist"][-1]
        if any(entry["status"] not in {"returned", "verified_external"} or entry["value"] is None for entry in scores):
            score_check.update(value=None, status="unverified", source="none")
        elif all(entry["status"] == "verified_external" for entry in scores):
            score_check.update(status="verified_external", source="manual_verify")
        elif score_check["status"] == "verified_external":
            score_check.update(status="returned", source="mixed")
    return replace(product, field_meta=view["field_meta"], manual_checklist=view["manual_checklist"],
                   commission_gap_risk_notice=view["commission_gap_risk_notice"],
                   commission_gap_risk_level=view["commission_gap_risk_level"],
                   commission_gap_percentage_points=view["commission_gap_percentage_points"])


def _apply_local_basic(conn, product, mode):
    if mode != "chanmama" or not product.promotion_id:
        return product, False
    setting = conn.execute("SELECT value FROM settings WHERE key='basic_info_backfill'").fetchone()
    if setting and setting[0] == "off":
        return product, False
    basic = cm.fetch_basic_info(product.promotion_id, conn, allow_live=False)
    return product, apply_basic(product, basic, fill_only=True)


def _known_price(product):
    value = public_dict(product)["field_meta"]["actual_price"]["value"]
    if type(value) in (int, float):
        return value if math.isfinite(value) else None
    if isinstance(value, str):
        match = re.fullmatch(r"\s*[¥￥]?\s*([0-9]+(?:\.[0-9]+)?)\s*元?\s*", value)
        if match:
            return float(match[1])
    return None


def claim_confirmation(run_id, user_id, candidate_id, fields):
    """Validate without changing the checkpoint; commit once before dispatching."""
    with closing(connect()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
        if row is None:
            raise ConfirmationError(404, "RUN_NOT_FOUND", "记录不存在")
        if row["user_id"] != user_id:
            raise ConfirmationError(403, "RUN_NOT_OWNED", "只有运行所有者可以确认商品")
        if row["status"] != AWAITING or not row["selection_checkpoint_json"]:
            raise ConfirmationError(409, "RUN_NOT_AWAITING_CONFIRMATION", "当前运行不在待定品状态")
        checkpoint = json.loads(row["selection_checkpoint_json"])
        chosen = next((item for item in checkpoint["candidates"] if item["candidate_id"] == candidate_id), None)
        if chosen is None:
            raise ConfirmationError(409, "INVALID_SELECTION_CANDIDATE", "商品不在本轮候选池内")
        if chosen["product"].get("selection_status") == "reference" or checkpoint["decision"].get("plan") in {"C_A", "C_B1", "C_B2"}:
            raise ConfirmationError(409, "REFERENCE_ONLY_CANDIDATE", "缓存参考不能直接定品，请在原类目重新筛选")
        verified = normalize_verified(fields)
        product, basic_verified = _apply_local_basic(conn, Product(**chosen["product"]), checkpoint["mode"])
        product = merge_verified(product, verified)
        price_band = checkpoint["effective_conditions"]["price_range"]["value"]
        if price_band and price_band.get("kind") == "single" and any("容差放宽" in s for s in product.selection_reasons):
            from app.config import settings
            target = price_band["target"]
            tolerance = min(0.15, settings.selection_plan_b_price_tolerance)
            price_band = {"min": round(target * (1-tolerance), 10), "max": round(target * (1+tolerance), 10)}
        actual = _known_price(product)
        if price_band and actual is not None and not price_band["min"] <= actual <= price_band["max"]:
            raise ConfirmationError(409, "SELECTION_OUTSIDE_PRICE_RANGE", "核实后的到手价不在本轮价格带内，请改选或重新核实")
        with use_profile(checkpoint["profile"]):
            gate = rules.four_gates(product)
            comm = checkpoint["effective_conditions"].get("min_commission", {})
            minimum = comm.get("value")
            if comm.get("source") == "meeting_baseline" and minimum is not None and any("基线佣金放宽" in s for s in product.selection_reasons):
                from app.config import settings
                minimum = max(0, minimum - min(5, settings.selection_plan_b_commission_pp))
            admission = evaluate_admission(product, checkpoint["mode"], checkpoint["gate_mode"],
                                           basic_info_verified=basic_verified, selection_v2=True, min_commission=minimum)
        if admission["blocked"] or any(gate[key]["status"] == "❌" for key in ("compliance", "sell", "deliver")):
            raise ConfirmationError(409, "SELECTION_ADMISSION_BLOCKED", "商品未通过本轮准入复核，请改选或重新核实")
        chosen["product"] = product.as_dict()
        inputs = json.loads(row["inputs_json"])
        if inputs.get("selection_mode") != TWO_STAGE:
            raise ConfirmationError(409, "RUN_NOT_AWAITING_CONFIRMATION", "当前运行不是待定品任务")
        checkpoint.update(confirmed_candidate_id=candidate_id, admission=admission,
                          screening_duration_ms=row["duration_ms"])
        updated = conn.execute(
            "UPDATE runs SET status='running', selection_checkpoint_json=?, result_json='{}'"
            " WHERE id=? AND user_id=? AND status=?",
            (json.dumps(checkpoint, ensure_ascii=False, allow_nan=False), run_id, user_id, AWAITING),
        )
        if updated.rowcount != 1:
            raise ConfirmationError(409, "RUN_NOT_AWAITING_CONFIRMATION", "当前运行已被确认")
        return inputs, checkpoint


def board_condition_notice(conditions):
    labels = {"price_range": "价格带", "category": "类目", "efficacy": "功效",
              "min_commission": "常规佣金下限", "min_sales": "销售额下限", "min_volume": "销量下限",
              "sales_period": "统计周期", "scenario": "场景"}
    sources = {"user_override": "用户指定", "meeting_baseline": "会议基线",
               "system_default": "系统默认", "unspecified": "未指定"}
    parts = []
    for key, meta in conditions.items():
        value = meta["value"]
        if isinstance(value, dict):
            value = f"{value['min']:g}–{value['max']:g} 元"
        if key == "min_commission" and value is not None:
            value = f"{value:g}%"
        if key == "min_sales" and value is not None:
            value = f"{value:g} 元"
        parts.append(f"{labels[key]}：{value if value is not None else '—'}（{sources[meta['source']]}）")
    return "生效筛选条件：" + "；".join(parts)
