# -*- coding: utf-8 -*-
"""步骤 8：三套剪辑模板（并行）。

YAML 实际输入：template_style（字面量）+ script_final +
shooting_guide + delivery_edit_mode（字面量“清单”）。
三套风格字面量（YAML 逐字）：
- A：强钩子痛点对比剪辑版（节奏紧凑、视觉反差优先）
- B：成分/质地种草测评剪辑版（细节特写、逻辑清晰）
- C：情绪故事/日常陪伴剪辑版（自然呼吸感、高完播沉浸）
三路用 asyncio.gather 并行；片段 5 的到手价来自【商品事实】块。
"""
import asyncio

from app.llm import client as llm_client
from app.workflow.inputs import RunInput
from app.workflow.steps.common import call_llm

TEMPLATE_STYLES = {
    "tpl_a": "强钩子痛点对比剪辑版（节奏紧凑、视觉反差优先）",
    "tpl_b": "成分/质地种草测评剪辑版（细节特写、逻辑清晰）",
    "tpl_c": "情绪故事/日常陪伴剪辑版（自然呼吸感、高完播沉浸）",
}


async def _one_template(
    node: str,
    inp: RunInput,
    script_final: str,
    shooting: str,
    facts: str,
    cfg: llm_client.LLMConfig,
    chat_fn=None,
):
    ctx = {
        "template_style": TEMPLATE_STYLES[node],
        "script_final": script_final,
        "shooting_guide": shooting,
        "delivery_edit_mode": inp.delivery_edit_mode or "清单",
    }
    res, duration_ms = await call_llm(node, ctx, cfg, chat_fn, facts=facts)
    return res.text, res, duration_ms


async def build_templates(
    inp: RunInput,
    script_final: str,
    shooting: str,
    facts: str,
    cfg: llm_client.LLMConfig,
    chat_fn=None,
):
    """并行跑 A/B/C。返回 {edit_list_A/B/C: (text, res, duration_ms)}。"""
    results = await asyncio.gather(
        _one_template("tpl_a", inp, script_final, shooting, facts, cfg, chat_fn),
        _one_template("tpl_b", inp, script_final, shooting, facts, cfg, chat_fn),
        _one_template("tpl_c", inp, script_final, shooting, facts, cfg, chat_fn),
        return_exceptions=True,
    )
    fixed_results = list(results)
    for idx, result in enumerate(fixed_results):
        if isinstance(result, BaseException):
            node_name = ("tpl_a", "tpl_b", "tpl_c")[idx]
            try:
                fixed_results[idx] = await _one_template(node_name, inp, script_final, shooting, facts, cfg, chat_fn)
            except BaseException as retry_exc:
                raise retry_exc from result
    results = fixed_results
    return {
        "edit_list_A": results[0],
        "edit_list_B": results[1],
        "edit_list_C": results[2],
    }
