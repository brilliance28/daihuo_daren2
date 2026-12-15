# -*- coding: utf-8 -*-
"""步骤 5+6：违规词初筛（代码正则）+ 去违规词精修（LLM）。

初筛：banned_words.screen()，与 YAML 初筛节点同款正则逻辑。
精修：LLM 输出 JSON {script_final, compliance_changes}；解析失败时
把全文当 script_final。精修后立即再跑一次正则复筛；若仍有非品名
残留命中，最多自动定向复修 2 次，仍残留时交给校验器报
validation_failed，不静默放行。
"""
from dataclasses import is_dataclass, replace
import json

from app.llm import client as llm_client
from app.workflow.banned_words import load_patterns, screen
from app.workflow.sanitize import rewrite_hydration
from app.workflow.steps.common import call_llm, extract_json


def regex_screen(draft_script: str, patterns=None) -> tuple[list[dict], str]:
    """返回 (命中清单, risk_hits_json)。"""
    hits = screen(draft_script, patterns)
    return hits, json.dumps(hits, ensure_ascii=False)


def _format_segment_dict(seg: dict, default_time: str = "") -> str:
    time_val = str(seg.get("时间段") or seg.get("时间") or default_time).strip()
    fields = [
        ("画面与景别", ("画面与景别", "画面", "景别")),
        ("花字与音效", ("花字与音效", "花字", "音效")),
        ("纯口播台词", ("纯口播台词", "口播台词", "台词", "口播")),
    ]
    used = {"时间段", "时间"}
    lines = [f"【时间段】{time_val}"] if time_val else []
    for label, aliases in fields:
        for k, v in seg.items():
            if k not in used and (k in aliases or any(a in str(k) for a in aliases)):
                val = str(v or "").strip()
                used.add(k)
                if val:
                    lines.append(f"【{label}】{val}")
                break
    for k, v in seg.items():
        if k not in used and v not in (None, ""):
            lines.append(f"【{k}】{str(v).strip()}")
    return "\n".join(lines)


def _format_script_value(val) -> str:
    if isinstance(val, str):
        return val
    if isinstance(val, list):
        return "\n\n".join(
            _format_segment_dict(x) if isinstance(x, dict) else str(x).strip()
            for x in val if x not in (None, "")
        )
    if isinstance(val, dict):
        if len(val) == 1 and isinstance(next(iter(val.values())), list):
            return _format_script_value(next(iter(val.values())))
        blocks = []
        for k, v in val.items():
            if isinstance(v, dict):
                blocks.append(_format_segment_dict(v, default_time=str(k)))
            elif isinstance(v, list):
                blocks.append(_format_script_value(v))
            elif v not in (None, ""):
                s = str(v).strip()
                blocks.append(s if "【时间段】" in s else f"【时间段】{k}\n{s}")
        return "\n\n".join(b for b in blocks if b)
    return str(val)


def _extract_polish(res_text: str) -> tuple[str, str]:
    try:
        data = extract_json(res_text)
        raw_script = data.get("script_final") or data.get("script")
        script_final = _format_script_value(raw_script) if raw_script else res_text
        changes = data.get("compliance_changes") or data.get("changes") or ""
        if isinstance(changes, (list, dict)):
            changes = json.dumps(changes, ensure_ascii=False)
        return script_final, str(changes)
    except Exception:
        return res_text, ""


def _unallowed_hits(hits: list[dict], protect_text: str = "") -> list[dict]:
    protected = protect_text or ""
    return [h for h in hits if h.get("word") and h["word"] not in protected]


def _merge_llm_results(first, second):
    if not first or not second:
        return second or first
    if not is_dataclass(second):
        return second
    fields = set(second.__dataclass_fields__)
    updates = {}
    for name in ("prompt_tokens", "completion_tokens", "total_tokens", "duration_ms"):
        if name in fields:
            updates[name] = (getattr(first, name, 0) or 0) + (getattr(second, name, 0) or 0)
    return replace(second, **updates) if updates else second


async def polish_script(
    draft_script: str,
    risk_hits_json: str,
    facts: str,
    cfg: llm_client.LLMConfig,
    chat_fn=None,
    patterns=None,
    protect_text: str = "",
    max_repair_passes: int = 2,
):
    """去违规词精修。返回 (script_final, compliance_changes, 残留命中, res, 耗时)。"""
    ctx = {"draft_script": draft_script, "risk_hits_json": risk_hits_json}
    res, duration_ms = await call_llm("compliance", ctx, cfg, chat_fn, facts=facts)
    script_final, changes = _extract_polish(res.text)
    script_final, hydration_fixes = rewrite_hydration(script_final, patterns)
    if hydration_fixes:
        changes = (changes + "\n" if changes else "") + "口播、花字与音效中的补水用语统一改为水润感。"
    remaining = screen(script_final, patterns)
    unallowed = _unallowed_hits(remaining, protect_text)

    for _ in range(max(0, max_repair_passes)):
        if not unallowed:
            break
        retry_hits_json = json.dumps(unallowed, ensure_ascii=False)
        retry_facts = (
            (facts + "\n" if facts else "")
            + "【复筛残留定向修正（必须全部清零）】\n"
            + "上一版输出在复筛中仍命中以下词条（可能位于口播、花字、画面或音效中），"
            + "请逐条改写或删除，可参考每条的 replacement 建议；"
            + "同时严格保留 0-58 秒五段  4 字段结构，主推品名与到手价原样保留、禁止改名改价：\n"
            + retry_hits_json
        )
        try:
            res2, dur2 = await call_llm(
                "compliance",
                {"draft_script": script_final, "risk_hits_json": retry_hits_json},
                cfg,
                chat_fn,
                facts=retry_facts,
            )
        except Exception:
            break
        res = _merge_llm_results(res, res2)
        duration_ms += dur2
        cand_script, cand_changes = _extract_polish(res2.text)
        cand_script, cand_hyd = rewrite_hydration(cand_script, patterns)
        if cand_hyd:
            cand_changes = (cand_changes + "\n" if cand_changes else "") + "口播、花字与音效中的补水用语统一改为水润感。"
        if not cand_script.strip() or cand_script == script_final:
            break
        cand_remaining = screen(cand_script, patterns)
        cand_unallowed = _unallowed_hits(cand_remaining, protect_text)
        if len(cand_unallowed) > len(unallowed):
            break
        script_final = cand_script
        if cand_changes:
            changes = (changes + "\n" if changes else "") + cand_changes
        remaining = cand_remaining
        unallowed = cand_unallowed

    return script_final, changes, remaining, res, duration_ms


def load_word_patterns():
    return load_patterns()
