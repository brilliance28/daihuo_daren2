# -*- coding: utf-8 -*-
"""步骤 7：拍摄提示。输入 script_final + primary_product_name +
selling_points + finished_video。输出 shooting_guide。
提示词要求开头第一行写明主推商品名与具体到手价——价格来自
【商品事实】块，不靠模型从文本里找。"""
from app.llm import client as llm_client
from app.workflow.inputs import RunInput
from app.workflow.products import Product
from app.workflow.steps.common import call_llm


async def shooting_guide(
    inp: RunInput,
    primary: Product,
    selling_points: list[str],
    script_final: str,
    facts: str,
    cfg: llm_client.LLMConfig,
    chat_fn=None,
):
    ctx = {
        "primary_product_name": primary.full_name,
        "selling_points": "、".join(selling_points),
        "script_final": script_final,
        "finished_video": inp.finished_video,
    }
    res, duration_ms = await call_llm("shooting", ctx, cfg, chat_fn, facts=facts)
    return res.text, res, duration_ms
