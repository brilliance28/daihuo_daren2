# -*- coding: utf-8 -*-
"""步骤 4：重写脚本。输入 primary_product_name + selling_points +
target_audience + breakdown_report。输出 draft_script（0-58s 五段，
每段 4 字段）。提示词原文无价格字段，追加【商品事实】块给模型。"""
from app.llm import client as llm_client
from app.workflow.products import Product
from app.workflow.steps.common import call_llm


async def rewrite_script(
    primary: Product,
    selling_points: list[str],
    target_audience: str,
    breakdown_report: str,
    facts: str,
    cfg: llm_client.LLMConfig,
    chat_fn=None,
):
    ctx = {
        "primary_product_name": primary.full_name,
        "selling_points": "、".join(selling_points),
        "target_audience": target_audience,
        "breakdown_report": breakdown_report,
    }
    res, duration_ms = await call_llm("rewrite", ctx, cfg, chat_fn, facts=facts)
    return res.text, res, duration_ms
