# -*- coding: utf-8 -*-
"""步骤 1：自动选品。

输入：RunInput + 已解析的候选表（Product 列表）。
输出：Selection（主推 + 备选，价格等字段已按候选表覆盖）。
模型输出 JSON（primary/backups/opportunities/risks/data_source），
解析后立即用 override_with_candidates() 覆盖价格/品牌/佣金。
"""
from dataclasses import dataclass, field

from app.llm import client as llm_client
from app.workflow import prompts as P
from app.workflow.inputs import RunInput
from app.workflow.products import (
    CandidateError,
    Product,
    facts_block,
    override_with_candidates,
)
from app.workflow.steps.common import call_llm, extract_json

DATA_SOURCE_LABEL = "当前为测试样例数据（接入蝉妈妈接口后自动实时同步官方榜单数据）"


@dataclass
class Selection:
    primary: Product
    backups: list[Product] = field(default_factory=list)
    opportunities: list[str] = field(default_factory=list)
    risks: list[str] = field(default_factory=list)
    data_source: str = DATA_SOURCE_LABEL
    raw_text: str = ""


async def auto_select(
    inp: RunInput,
    candidates: list[Product],
    cfg: llm_client.LLMConfig,
    chat_fn=None,
) -> tuple[Selection, llm_client.LLMResult, int]:
    if not candidates:
        raise CandidateError("没有可用候选商品：请检查候选表（candidate_products）或切换数据源")
    ctx = inp.start_context()
    ctx["candidate_products"] = _candidates_json(candidates)
    res, duration_ms = await call_llm("auto_select", ctx, cfg, chat_fn)
    try:
        data = extract_json(res.text)
    except Exception as exc:
        raise CandidateError(f"自动选品输出不是合法 JSON，无法解析：{exc}；模型原文前 200 字：{res.text[:200]}")
    primary_raw = data.get("primary") or {}
    backups_raw = data.get("backups") or []
    if not primary_raw:
        raise CandidateError("自动选品未返回 primary 主推商品")
    # 兼容模型把 primary/backups 写成纯品名字符串的情况
    def _as_dict(item, default_name=""):
        if isinstance(item, dict):
            return item
        if isinstance(item, str):
            return {"product_name": item}
        return {"product_name": default_name}

    primary_raw = _as_dict(primary_raw)
    backups_raw = [_as_dict(b) for b in backups_raw]
    try:
        products = override_with_candidates(
            [primary_raw, *backups_raw], candidates, inp.reference_brand
        )
    except CandidateError:
        # v2.1：候选已过硬准入。模型选了池外品也不得绕过，确定性回退到达标第一名。
        from app.workflow.products import override_with_candidates as _override
        primary = candidates[0]
        backups = []
        for cand in candidates[1:]:
            try:
                backups.append(_override([{"product_name": cand.full_name}], [cand])[0])
            except CandidateError:
                continue
            if len(backups) >= 2:
                break
    else:
        primary, backups = products[0], products[1:]
    sel = Selection(
        primary=primary,
        backups=backups,
        opportunities=[str(x) for x in (data.get("opportunities") or [])],
        risks=[str(x) for x in (data.get("risks") or [])],
        data_source=str(data.get("data_source") or DATA_SOURCE_LABEL),
        raw_text=res.text,
    )
    return sel, res, duration_ms


def _candidates_json(candidates: list[Product]) -> str:
    import json

    return json.dumps(
        [
            {
                "title": c.title,
                "brand": c.brand,
                "category": c.category,
                "price": str(c.price),
                "sales_trend": c.sales_trend,
                "commission_rate": c.commission_rate,
                "selling_points_raw": "、".join(c.selling_points),
            }
            for c in candidates
        ],
        ensure_ascii=False,
    )


def selection_facts(sel: Selection, extra_rules: str = "") -> str:
    return facts_block(sel.primary, sel.backups, extra_rules=extra_rules)
