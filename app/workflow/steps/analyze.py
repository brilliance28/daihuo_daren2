# -*- coding: utf-8 -*-
"""步骤 2：选品分析。输入 auto_select_report + reference_brand。
输出 selection_report（正文）。备选改价的发生点：正文价格后续由
repair.py 按候选表修正、再由校验器把关。"""
from app.llm import client as llm_client
from app.workflow.inputs import RunInput
from app.workflow.steps.common import call_llm


async def analyze(
    inp: RunInput,
    auto_select_report: str,
    cfg: llm_client.LLMConfig,
    chat_fn=None,
):
    ctx = {
        "auto_select_report": auto_select_report,
        "reference_brand": inp.reference_brand,
    }
    res, duration_ms = await call_llm("analyze", ctx, cfg, chat_fn)
    return res.text, res, duration_ms
