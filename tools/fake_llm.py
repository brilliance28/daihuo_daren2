# -*- coding: utf-8 -*-
"""共享假模型：按提示词前缀返回固定 canned 输出，供步骤 ②/④ 自测。

刻意复现 Coze 真实失败：自动选品 JSON 与选品分析正文里的备选价
写成 189/159（候选真值 179/129），验证结构化绑定 + 修正 + 校验。
"""
import json

from app.llm.client import LLMResult

SCRIPT_CLEAN = """【0-3s】时间段：0-3s，画面：泛红特写，花字：换季又泛红？口播：为什么涂再贵粉底还是斑驳？
【3-15s】时间段：3-15s，画面：产品质地特写，花字：水感舒缓，口播：这瓶水感舒缓修护精华液，质地轻盈好吸收。
【15-35s】时间段：15-35s，画面：上脸手法演示，花字：温和修护，口播：早晚各两泵，泛红慢慢退下去。
【35-50s】时间段：35-50s，画面：前后对比，花字：坚持两周，口播：两周下来，皮肤稳多了。
【50-58s】时间段：50-58s，画面：产品全家福，花字：到手价：129元，口播：珀莱雅水感舒缓修护精华液，到手价：129元，点下方链接。"""

SELECT_JSON_WRONG_PRICES = json.dumps(
    {
        "primary": {
            "product_name": "珀莱雅水感舒缓修护精华液",
            "brand": "珀莱雅",
            "price": "129",
            "commission_rate": "25%",
            "sales_growth_7d": "+42%",
            "selling_points": ["温和修护泛红", "保湿舒缓", "抗初老", "性价比高"],
            "target_audience": "25-35岁换季泛红人群",
            "selection_reason": "近7日销量高增长",
        },
        "backups": [
            {"product_name": "珀莱雅双抗紧致精华液", "price": "189", "commission_rate": "22%"},
            {"product_name": "珀莱雅温和保湿眼霜", "price": "159", "commission_rate": "26%"},
        ],
        "opportunities": ["换季修护需求上升", "国货精华信任度提升"],
        "risks": ["价格带竞争激烈"],
        "data_source": "样例数据",
    },
    ensure_ascii=False,
)

REPORT_WRONG_PRICES = """主推：珀莱雅水感舒缓修护精华液，到手价：129元，佣金率 25%，近7日销量增幅 +42%。
备选1：珀莱雅双抗紧致精华液，到手价：189元，佣金率 22%。
备选2：珀莱雅温和保湿眼霜，到手价：159元，佣金率 26%。
价格区间：100-200元。"""

DRAFT_WITH_BANNED = SCRIPT_CLEAN.replace("温和修护", "最有效的修护", 1)


async def fake_chat(cfg_, messages):
    user = messages[-1]["content"]
    if user.startswith("请按系统提示词完成选品"):
        text = SELECT_JSON_WRONG_PRICES
    elif user.startswith("请按系统提示词，把以下自动选品输出整理成选品分析报告"):
        text = REPORT_WRONG_PRICES
    elif user.startswith("请按系统提示词，针对主推商品"):
        text = (
            "【黄金前3秒钩子】泛红特写直击痛点\n"
            "【痛点与情绪推进】换季泛红焦虑\n"
            "【信任背书与产品切入】成分与口碑\n"
            "【转化话术与CTA】到手价 129 元\n"
            "【镜头与节奏占比】总时长固定为58秒（0-58s）\n"
            "【剪辑风格DNA】节奏紧凑"
        )
    elif user.startswith("请按系统提示词，为主推商品"):
        text = DRAFT_WITH_BANNED
    elif user.startswith("请审校以下口播脚本草稿"):
        text = json.dumps(
            {"script_final": SCRIPT_CLEAN, "compliance_changes": "将‘最有效’改为‘温和有效’"},
            ensure_ascii=False,
        )
    elif user.startswith("请为以下脚本与商品输出拍摄提示"):
        text = (
            "主推商品：珀莱雅水感舒缓修护精华液，到手价：129元。\n"
            "【拍摄核心四要点】光线自然、特写质地、手法轻柔、口播自然。\n"
            "镜头1 0-3s：泛红特写；镜头2 3-15s：质地特写；镜头3 15-35s：上脸手法；"
            "镜头4 35-50s：前后对比；镜头5 50-58s：产品全家福。"
        )
    elif "模板A" in user:
        text = "模板A剪辑清单：适用定位 痛点对比；片段1 0-3s 泛红特写；片段2 3-15s 质地；片段3 15-35s 手法；片段4 35-50s 对比；片段5 50-58s 到手价：129元。导出：1080x1920，30fps。"
    elif "模板B" in user:
        text = "模板B剪辑清单：适用定位 成分测评；片段1 0-3s 开场；片段2 3-15s 成分；片段3 15-35s 质地；片段4 35-50s 实测；片段5 50-58s 到手价：129元。导出：1080x1920，30fps。"
    elif "模板C" in user:
        text = "模板C剪辑清单：适用定位 情绪陪伴；片段1 0-3s 清晨；片段2 3-15s 日常；片段3 15-35s 护肤仪式；片段4 35-50s 坚持；片段5 50-58s 到手价：129元。导出：1080x1920，30fps。"
    else:
        text = "占位回复"
    return LLMResult(text=text, prompt_tokens=10, completion_tokens=20,
                     total_tokens=30, model="fake", provider="mock")
