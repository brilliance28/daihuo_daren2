# -*- coding: utf-8 -*-
"""步骤公共 helper：调模型 + 追加【商品事实】块。"""
import re
import time

from app.llm import client as llm_client
from app.workflow import prompts as P


_IMAGE_DATA = re.compile(r"data:(?:image/[^;,\s]+|application/octet-stream);base64,[A-Za-z0-9+/_=-]*", re.I)


def strip_prompt_images(text: str) -> str:
    return _IMAGE_DATA.sub("[图片仅用于看板]", text)


async def call_llm(
    node: str,
    ctx: dict,
    cfg: llm_client.LLMConfig,
    chat_fn=None,
    facts: str = "",
):
    """按节点提示词调一次模型。

    facts：追加到 user 消息末尾的【商品事实】块（后端绑定真值，
    提示词原文不含价格字段的节点必须传此参数）。
    返回 (LLMResult, duration_ms)。
    """
    fn = chat_fn or llm_client.chat
    messages = P.messages_for(node, ctx)
    if facts:
        messages = [
            messages[0],
            {"role": "user", "content": messages[1]["content"] + "\n" + facts},
        ]
    messages = [{**message, "content": strip_prompt_images(message["content"])} for message in messages]
    started = time.perf_counter()
    res = await fn(cfg, messages)
    return res, int((time.perf_counter() - started) * 1000)


def extract_json(text: str) -> dict:
    """从模型输出里抠 JSON（兼容 ```json 代码块包裹与前后杂文）。"""
    import json
    import re

    t = (text or "").strip()
    m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", t, re.S)
    if m:
        t = m.group(1)
    else:
        start = t.find("{")
        end = t.rfind("}")
        if start >= 0 and end > start:
            t = t[start : end + 1]
    return json.loads(t)
