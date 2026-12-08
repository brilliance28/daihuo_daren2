# -*- coding: utf-8 -*-
"""步骤 5+6：违规词初筛（代码正则）+ 去违规词精修（LLM）。

初筛：banned_words.screen()，与 YAML 初筛节点同款正则逻辑。
精修：LLM 输出 JSON {script_final, compliance_changes}；解析失败时
把全文当 script_final。精修后立即再跑一次正则复筛，残留命中
交给校验器报 validation_failed，不静默放行。
"""
import json

from app.llm import client as llm_client
from app.workflow.banned_words import load_patterns, screen
from app.workflow.sanitize import rewrite_hydration
from app.workflow.steps.common import call_llm, extract_json


def regex_screen(draft_script: str, patterns=None) -> tuple[list[dict], str]:
    """返回 (命中清单, risk_hits_json)。"""
    hits = screen(draft_script, patterns)
    return hits, json.dumps(hits, ensure_ascii=False)


async def polish_script(
    draft_script: str,
    risk_hits_json: str,
    facts: str,
    cfg: llm_client.LLMConfig,
    chat_fn=None,
    patterns=None,
):
    """去违规词精修。返回 (script_final, compliance_changes, 残留命中, res, 耗时)。"""
    ctx = {"draft_script": draft_script, "risk_hits_json": risk_hits_json}
    res, duration_ms = await call_llm("compliance", ctx, cfg, chat_fn, facts=facts)
    try:
        data = extract_json(res.text)
        script_final = str(data.get("script_final") or data.get("script") or res.text)
        changes = data.get("compliance_changes") or data.get("changes") or ""
        if isinstance(changes, (list, dict)):
            changes = json.dumps(changes, ensure_ascii=False)
        changes = str(changes)
    except Exception:
        script_final, changes = res.text, ""
    script_final, hydration_fixes = rewrite_hydration(script_final, patterns)
    if hydration_fixes:
        changes = (changes + "\n" if changes else "") + "口播、花字与音效中的补水用语统一改为水润感。"
    remaining = screen(script_final, patterns)
    return script_final, changes, remaining, res, duration_ms


def load_word_patterns():
    return load_patterns()
