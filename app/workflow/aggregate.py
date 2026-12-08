# -*- coding: utf-8 -*-
"""最终汇总：逐字移植 YAML 最终汇总 JS 节点的拼接逻辑。

只做字符串拼接，不调模型、不改名、不改价。
// 沿用上游给定的主推品名及到手价，逐字照抄，禁止改名、改价、拼接新品名。
"""
from app.workflow.validate import SEGMENT_LABELS  # noqa: F401  (58s 常量归属说明)


def aggregate(
    selection_report: str,
    breakdown_report: str,
    script_final: str,
    shooting_guide: str,
    edit_list_a: str,
    edit_list_b: str,
    edit_list_c: str,
) -> str:
    parts = [
        "# 美妆达人抖音电商全链路内容交付",
        "",
        "## 一、选品结果",
        selection_report or "",
        "",
        "## 二、对标拆解",
        breakdown_report or "",
        "",
        "## 三、去违规词后脚本",
        script_final or "",
        "",
        "## 四、拍摄提示",
        shooting_guide or "",
        "",
        "## 五、三套剪辑模板",
        "### 模板 A：强钩子痛点对比剪辑版",
        edit_list_a or "",
        "",
        "### 模板 B：成分/质地种草测评剪辑版",
        edit_list_b or "",
        "",
        "### 模板 C：情绪故事/日常陪伴剪辑版",
        edit_list_c or "",
    ]
    return "\n".join(parts)
