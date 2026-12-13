# -*- coding: utf-8 -*-
"""步骤 2：选品分析。输入 auto_select_report + reference_brand。
输出 selection_report（正文）。备选改价的发生点：正文价格后续由
repair.py 按候选表修正、再由校验器把关。"""
import json

from app.llm import client as llm_client
from app.workflow.inputs import RunInput
from app.workflow.steps.common import call_llm, strip_prompt_images


_PRODUCT_FIELDS = (
    "full_name", "brand", "category", "price", "price_status", "commission_rate",
    "commission_rate_status", "confirmed_commission_rate", "chanxuan_commission_rate",
    "sales_volume_7d", "sales_amount_7d", "author_count_7d", "good_rate", "shop_score",
    "selling_points", "selection_reason", "main_efficacy", "stat_window",
)


def _bounded(value):
    if isinstance(value, str):
        return strip_prompt_images(value)[:240]
    if isinstance(value, list):
        return [_bounded(x) for x in value[:5] if isinstance(x, (str, int, float, bool))]
    if type(value) in (int, float, bool) or value is None:
        return value
    return None


def _pick(raw: dict, fields: tuple[str, ...]) -> dict:
    return {key: _bounded(raw[key]) for key in fields if key in raw} if isinstance(raw, dict) else {}


def analysis_payload(selection: dict) -> str:
    """独立于看板序列化：只保留前三个商品及分析所需标量。"""
    bundle = _pick(selection, ("plan", "plan_notice", "data_source", "opportunities", "risks", "commission_conflicts"))
    primary = selection.get("primary") or {}
    bundle["primary"] = _pick(primary, _PRODUCT_FIELDS)
    if isinstance(primary, dict) and primary.get("order_profile_status") == "returned":
        profile = primary.get("single_product_audience")
        if isinstance(profile, dict):
            encoded = json.dumps(profile, ensure_ascii=False, separators=(",", ":"))
            if len(encoded) <= 6000:
                bundle["primary"]["single_product_audience"] = profile
    backups = selection.get("backups")
    bundle["backups"] = [_pick(p, _PRODUCT_FIELDS) for p in backups[:2] if isinstance(p, dict)] if isinstance(backups, list) else []
    bundle["admission"] = _pick(selection.get("admission") or {}, ("status", "summary", "restrictions"))
    bundle["author_gate"] = _pick(selection.get("author_gate") or {}, ("text", "level"))
    return json.dumps(bundle, ensure_ascii=False, separators=(",", ":"))


async def analyze(
    inp: RunInput,
    auto_select_report: str,
    cfg: llm_client.LLMConfig,
    chat_fn=None,
):
    report = auto_select_report
    if len(report) > 24_000:
        # 兼容直接调用旧签名时误传完整报告；重新投影，不任意切掉核心字段。
        try:
            raw = json.loads(report)
        except ValueError:
            raw = {}
        report = analysis_payload(raw if isinstance(raw, dict) else {})
    ctx = {
        "auto_select_report": report,
        "reference_brand": _bounded(inp.reference_brand),
    }
    res, duration_ms = await call_llm("analyze", ctx, cfg, chat_fn)
    return res.text, res, duration_ms
