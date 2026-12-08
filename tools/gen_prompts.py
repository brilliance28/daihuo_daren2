#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从 Coze 导出包 Daren_1-draft.yaml 提取 9 个 LLM 节点的提示词，
生成 app/workflow/prompts.py（逐字移植，不改写）。

用法：python tools/gen_prompts.py
"""
import json
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
YAML_PATH = ROOT / "blueprint" / "Workflow-Daren_1-draft-5778" / "workflow" / "Daren_1-draft.yaml"

KEYMAP = {
    "自动选品": "auto_select",
    "选品分析": "analyze",
    "爆款拆解": "breakdown",
    "重写脚本": "rewrite",
    "去违规词": "compliance",
    "拍摄提示": "shooting",
    "edit_tpl_A": "tpl_a",
    "edit_tpl_B": "tpl_b",
    "edit_tpl_C": "tpl_c",
}


def _lp(node: dict, name: str) -> str:
    for x in node["parameters"].get("llmParam", []):
        if x.get("name") == name:
            return x.get("input", {}).get("value", "")
    return ""


def main() -> None:
    d = yaml.safe_load(open(YAML_PATH, encoding="utf-8"))
    out = {}
    for n in d["nodes"]:
        if n["type"] != "llm":
            continue
        out[KEYMAP[n["title"]]] = {
            "title": n["title"],
            "model": _lp(n, "modelName"),
            "temperature": _lp(n, "temperature"),
            "max_tokens": _lp(n, "maxTokens"),
            "system": _lp(n, "systemPrompt"),
            "user": _lp(n, "prompt"),
        }
    header = '''# -*- coding: utf-8 -*-
"""各步骤提示词：逐字移植自 Coze 导出包 Daren_1-draft.yaml。

生成方式：由 tools/gen_prompts.py 从 YAML 提取，未做任何改写。
`{{var}}` 为 Coze 风格占位符，由 render() 按上下文替换；
上下文缺失某变量时直接报错，绝不把 `{{...}}` 原样发给模型。

下游步骤（重写/拍摄/模板）的提示词原文里没有价格字段——Coze 里价格
是靠大模型从上游文本里“读”出来的，这正是改价的口子。本系统在步骤
代码里给这些提示词追加一段【商品事实】（后端绑定，见 steps/*），
不改动此处原文。
"""
import re

NODE_PROMPTS = '''
    body = header + json.dumps(out, ensure_ascii=False, indent=2) + '''

# ---------------------------------------------------------------- 渲染
_MISSING = object()


def render(template: str, ctx: dict) -> str:
    """把 {{var}} 替换为 ctx[var]；缺失则报错（不静默漏发）。"""

    def _sub(m):
        name = m.group(1)
        if name not in ctx or ctx[name] is None:
            raise KeyError(f"提示词变量缺失：{{{{{name}}}}}")
        return str(ctx[name])

    return re.sub(r"\\{\\{(\\w+)\\}\\}", _sub, template)


def messages_for(node: str, ctx: dict) -> list:
    """返回 OpenAI 兼容的 messages 列表。"""
    spec = NODE_PROMPTS[node]
    return [
        {"role": "system", "content": render(spec["system"], ctx)},
        {"role": "user", "content": render(spec["user"], ctx)},
    ]
'''
    (ROOT / "app" / "workflow" / "prompts.py").write_text(body, encoding="utf-8")
    print(f"wrote prompts.py: {len(out)} nodes")


if __name__ == "__main__":
    main()
