# -*- coding: utf-8 -*-
"""Step 2.5A：无状态美妆带货选品顾问多轮对话接口（POST /api/chat）。

硬性边界：
1. 纯无状态，不读写新增数据库表，严格 0 蝉妈妈 API 调用、0 蝉妈妈积分消耗；
2. 前后端统一截断最近 MAX_HISTORY_MESSAGES（10 轮 = 20 条消息）控制 Token 成本；
3. 固定返回：
   - reply: 自然亲切的美妆带货顾问回复（绝不把闲聊/趋势咨询当成报错）
   - intent: "chat"（日常闲聊/通用问答） | "explore"（选题咨询/大盘探讨） | "select"（明确选品/分屏后增量改参）
   - extracted_params: 增量提取并经 B1 确定性美妆类目树纠偏后的参数字典（仅包含本轮用户明确提及或要求重置的槽位）
   - source: "llm" | "rules"
"""
from __future__ import annotations

import json
import re
from contextlib import closing
from pydantic import BaseModel, Field

from app.chanmama.taxonomy import parse_beauty, validate_beauty
from app.db.base import connect
from app.industry_profiles import get_profile, use_profile
from app.llm import client as llm_client
from app.chanmama import rankings
from app.workflow.parse_request import EXTRACT_TIMEOUT_CAP_S, FIELDS, extract_by_rules

MAX_TURNS = 10
MAX_MESSAGES = MAX_TURNS * 2  # 最近 10 轮（最多 20 条消息）


class ChatMessageIn(BaseModel):
    role: str = Field(pattern=r"^(user|assistant)$")
    content: str = Field(min_length=1, max_length=2000)


class ChatRequestIn(BaseModel):
    messages: list[ChatMessageIn] = Field(min_length=1, max_length=40)
    current_params: dict[str, object] = Field(default_factory=dict)
    in_split_mode: bool = False
    persona: dict[str, object] | None = None


_CHAT_GREET_RE = re.compile(
    r"^(?:你好|您好|嗨|哈喽|hi|hello|在吗|早上好|下午好|晚上好|谢谢|感谢|辛苦了|拜拜|再见|你是谁|你能做什么|怎么用)[！!。.~～？?\s]*$",
    re.I,
)
_EXPLORE_HINT_RE = re.compile(
    r"(?:带什么好|什么好卖|好出单|趋势|方向|建议|适合新手|怎么起号|选哪个好|先做护肤还是彩妆|好拍吗|有搞头吗|怎么选品|推荐什么方向|哪些品类)"
)
_SELECT_VERB_RE = re.compile(
    r"(?:帮我选|帮我找|想带|我要带|给我推|推荐几款|推荐一款|筛一下|查一下|找一款|找几款|选一款|选品|来一款|换成|改成|不要.+要|预算|压到|以内|以下|佣金|销售额|销量|重置|清空)"
)
_NEGATE_REPLACE_RE = re.compile(r"(?:不要|别选|去掉|不看|不做)([^，,。；;\s]{1,10}?)(?:了)?[，,\s]*(?:要|改|换成|换|看|选|做)([^，,。；;\s]{1,12})")

_ADVISOR_SYSTEM_PROMPT = """你是「智选美妆工作台」资深杭州抖音美妆短视频带货选品顾问。
请根据达人的多轮对话（特别是最后一句），只输出一个合法 JSON 对象（不要加 Markdown 代码块），格式严格如下：
{
  "reply": "给达人的自然口语回复（2~4句，亲切专业、接地气，严禁编造具体商品价格或虚构销量数字）",
  "intent": "chat | explore | select",
  "params": {
    "category": "美妆护肤 或 彩妆香氛 或 空字符串",
    "sub_category": "提及的具体细分类目词（如防晒、贴片面膜、次抛精华、口红、粉底液、气垫、穿戴甲等），未提及填空字符串",
    "filter_price_range": "本轮明确提及的价格区间（如 0-100元、59-199元），本轮未提填空字符串",
    "filter_efficacy": "本轮明确提及的功效或人群（如 修护、敏感肌、控油），本轮未提填空字符串",
    "filter_min_commission": "本轮明确提及的最低佣金数字（如 20、30），本轮未提填空字符串",
    "filter_min_sales": "本轮明确提及的近7日销售额门槛元数（如 50000），本轮未提填空字符串",
    "selection_scenario": "本轮明确提及的带货场景（如 短视频、换季、通勤），本轮未提填空字符串",
    "reference_brand": "本轮明确提及的品牌名，未提填空字符串"
  }
}

三档意图判定铁律：
1. "chat"：打招呼、自我介绍、聊天气、问软件怎么用、或与具体选品条件无关的闲聊。此时 params 全部填空字符串，绝不报错、绝不强推表单。
2. "explore"：达人在咨询选题灵感、问大盘趋势、问“秋冬新手做护肤还是彩妆好”、“贴片面膜和次抛哪个好拍”等开放探讨，尚未下令立刻筛品。此时给出有实战价值的短视频选品建议，并在 params 中填入你建议的核心品类词供达人一键采纳。
3. "select"：达人明确表达要选某类品、给出了预算/佣金/功效等具体筛选条件，或在分屏状态下继续微调条件（如“预算压到100以内”、“不要面霜要防晒”、“佣金降到20%”、“你直接推荐吧”）。此时简短确认已同步更新右侧选品卡片，提醒核对后点「生成内容」即可开始初筛（聊天本身 0 蝉妈妈积分）。

重要约束：
- 当达人说“不要A要B / 把A换成B”时，只提取新目标 B，绝不能提取被否定的 A！
- params 只提取【本轮最后一条用户消息】新增或修改的事实，没提到的字段一律填空字符串 ""，不要编造默认价格！"""


def strip_negated_clauses(text: str) -> str:
    """剔除『不要面霜要防晒 / 别选口红改唇泥』中被否定的前半句，防止规则误提被否定品类。"""
    s = str(text or "")
    s = _NEGATE_REPLACE_RE.sub(r"要\2", s)
    s = re.sub(r"(?:不要|别选|不看|不做|去掉)[一-龥A-Za-z0-9/]{1,8}(?:[，,、\s]|$)", " ", s)
    return s.strip() or str(text or "")


def classify_intent_by_rules(text: str, *, in_split_mode: bool, extracted: dict) -> str:
    t = str(text or "").strip()
    if not t or _CHAT_GREET_RE.match(t):
        return "chat"
    has_slot = any(
        bool(extracted.get(k))
        for k in (
            "sub_category",
            "filter_price_range",
            "filter_efficacy",
            "filter_min_commission",
            "filter_min_sales",
            "selection_scenario",
            "reference_brand",
            "product_rank",
        )
    ) or extracted.get("category_explicit") == "1" or bool(extracted.get("reset_selection_all")) or bool(extracted.get("reset_selection_slots"))

    if re.search(r"(?:你推荐|直接推荐|随便推|看着推|帮我推)", t):
        return "select"
    if in_split_mode and (has_slot or _SELECT_VERB_RE.search(t)):
        return "select"
    if _EXPLORE_HINT_RE.search(t) and not re.search(r"(?:佣金|元以内|元以下|\d+\s*-\s*\d+\s*元|销售额)", t):
        return "explore"
    if has_slot or _SELECT_VERB_RE.search(t):
        return "select"
    return "chat"


def build_incremental_params(raw_text: str, llm_params: dict | None = None) -> dict:
    """结合 B1 本地确定性美妆规则与模型输出，仅构建【本轮增量变更】的参数字典。"""
    cleaned_text = strip_negated_clauses(raw_text)
    rule_p = extract_by_rules(cleaned_text)
    beauty_det = parse_beauty(cleaned_text)

    inc: dict[str, object] = {}

    # 1) 重置指令透传
    if rule_p.get("reset_selection_all"):
        inc["reset_selection_all"] = True
    if rule_p.get("reset_selection_slots"):
        inc["reset_selection_slots"] = list(rule_p["reset_selection_slots"])

    # 2) 类目与三级细分词：以 B1 确定性规则纠偏为准，严防护肤被模型误判成彩妆
    llm_p = llm_params if isinstance(llm_params, dict) else {}
    validated_b = validate_beauty(llm_p, cleaned_text) if llm_p else beauty_det

    branches = validated_b.get("category_l2") or beauty_det.get("category_l2") or []
    leaves = validated_b.get("category_l3_list") or beauty_det.get("category_l3_list") or []
    sub_kws = validated_b.get("sub_keywords") or beauty_det.get("sub_keywords") or []

    if branches or leaves or sub_kws or rule_p.get("category_explicit") == "1":
        if branches == ["彩妆/香水"]:
            inc["category"] = "彩妆香氛"
            inc["target_categories"] = "彩妆香氛"
            inc["category_explicit"] = "1"
        elif branches == ["护肤品"]:
            inc["category"] = "美妆护肤"
            inc["target_categories"] = "美妆护肤"
            inc["category_explicit"] = "1"
        else:
            inc["category"] = "美妆全类"
            inc["target_categories"] = "美妆护肤, 彩妆香氛"
            inc["category_explicit"] = ""
        chosen_sub = (sub_kws[0] if sub_kws else "") or (leaves[0] if leaves else "") or rule_p.get("sub_category", "")
        if chosen_sub:
            inc["sub_category"] = chosen_sub
        elif branches:
            # 用户明确切了大类（如“改看彩妆”），清空旧的跨类细分词
            inc["sub_category"] = ""

    # 3) 数值与属性槽位：规则优先（防模型幻觉），规则未命中时采纳模型在原文有据的提取
    for key in (
        "filter_price_range",
        "filter_efficacy",
        "filter_min_commission",
        "filter_min_sales",
        "selection_scenario",
        "filter_sales_period",
        "reference_brand",
        "product_rank",
        "video_rank",
        "rank_period",
        "benchmark_1",
        "benchmark_2",
        "benchmark_3",
        "finished_video",
    ):
        val = str(rule_p.get(key) or "").strip()
        if not val and llm_p.get(key):
            cand = str(llm_p.get(key) or "").strip()
            # 价格与佣金必须是合法数字表达且原文确实包含数字，严禁模型编造默认价
            if key in ("filter_price_range", "filter_min_commission", "filter_min_sales"):
                if re.search(r"\d", cleaned_text) and re.search(r"\d", cand):
                    val = cand
            elif key in ("product_rank", "video_rank", "rank_period"):
                if key == "product_rank":
                    val = rankings.product_rank_key(cand)
                elif key == "video_rank":
                    val = rankings.video_rank_key(cand)
                else:
                    val = rankings.period_key(cand)
            else:
                val = cand
        if val:
            inc[key] = val

    if inc:
        inc["selection_criteria"] = cleaned_text[:120]
    return inc


def _fallback_advisor_reply(text: str, intent: str, inc: dict, in_split_mode: bool) -> str:
    t = str(text or "").strip()
    if intent == "chat":
        if re.search(r"怎么用|能做什么|你是谁", t):
            return (
                "我是您的美妆短视频带货选品顾问！您可以先跟我聊聊近期好出单的美妆细分方向（比如秋冬修护面霜、次抛精华、早八气垫、穿戴甲），"
                "也可以直接说预算和佣金要求，我会帮您把条件整理到右侧卡片，确认后再点「生成内容」筛品（聊天全程 0 蝉妈妈积分）。"
            )
        return (
            "在呢！今天想看哪个方向的美妆品？您可以随口聊聊达人人设或近期想拍的护肤/彩妆选题，"
            "也可以直接告诉我目标品类、价格带或佣金门槛，我们边聊边定。"
        )
    if intent == "explore":
        sub = inc.get("sub_category") or (
            "彩妆（气垫/唇泥/遮瑕）" if inc.get("category") == "彩妆香氛" else "换季修护护肤（贴片面膜/次抛精华/保湿面霜）"
        )
        return (
            f"从近期抖音美妆短视频跑量来看，**{sub}** 非常适合做痛点对比与质地实测，百元内客单价决策快、完播转化稳。"
            "如果您想往这个方向筛一轮真实货盘，可以点下方按钮展开选品参数面板，我们再微调价格或佣金门槛。"
        )
    # select
    summary_bits = []
    if inc.get("sub_category"):
        summary_bits.append(f"细分锁定「{inc['sub_category']}」")
    elif inc.get("category") and inc.get("category") != "美妆全类":
        summary_bits.append(f"类目「{inc['category']}」")
    if inc.get("filter_price_range"):
        summary_bits.append(f"价格「{inc['filter_price_range']}」")
    if inc.get("filter_min_commission"):
        summary_bits.append(f"佣金 ≥ {inc['filter_min_commission']}%")
    if inc.get("filter_min_sales"):
        summary_bits.append(f"7日销额 ≥ {inc['filter_min_sales']} 元")
    if inc.get("filter_efficacy"):
        summary_bits.append(f"功效/人群「{inc['filter_efficacy']}」")
    if inc.get("reset_selection_all"):
        summary_bits.append("已为您重置全部筛选条件")
    elif inc.get("reset_selection_slots"):
        summary_bits.append("已为您清除对应筛选门槛")

    joined = "、".join(summary_bits) if summary_bits else "美妆全类热门高转化方向"
    prefix = "已为您同步微调右侧选品条件：" if in_split_mode else "没问题，已为您展开选品工作区并填入条件："
    return f"{prefix}{joined}。您还可以继续跟我补话微调，核对右侧无误后点「生成内容」即可开始初筛（本轮对话 0 积分）。"


async def run_advisor_chat(body: ChatRequestIn, *, chat_fn=None, user_id: int | None = None) -> dict:
    """执行无状态多轮顾问对话（严格截断最近 10 轮 = 20 条消息，严格 0 蝉妈妈积分）。"""
    from app.workflow.persona import format_persona_prompt_block, load_user_persona
    from app.workflow.run import get_model_chain, get_setting

    trimmed = list(body.messages)[-MAX_MESSAGES:]
    last_user_msg = next((m.content.strip() for m in reversed(trimmed) if m.role == "user"), "")
    if not last_user_msg:
        return {
            "reply": "请告诉我您想聊的美妆选题或选品条件。",
            "intent": "chat",
            "extracted_params": {},
            "source": "rules",
            "truncated_messages": len(trimmed),
        }

    persona_note = ""
    try:
        with closing(connect()) as conn:
            profile_name = get_setting(conn, "industry_profile", "beauty")
            p_raw = body.persona if isinstance(body.persona, dict) else load_user_persona(conn, user_id)
            persona_note = format_persona_prompt_block(p_raw)
            try:
                chain = get_model_chain(conn)
            except llm_client.LLMError:
                chain = ()
    except Exception:
        profile_name, chain = "beauty", ()
        if isinstance(body.persona, dict):
            persona_note = format_persona_prompt_block(body.persona)

    with use_profile(profile_name):
        # 优先路由模型池中的轻量/低延迟模型（若有多把可用配置则仍走标准 failover 链）
        rule_inc = build_incremental_params(last_user_msg)
        rule_intent = classify_intent_by_rules(
            last_user_msg, in_split_mode=body.in_split_mode, extracted=rule_inc
        )

        # 纯简短问候直接毫秒级本地秒回，省 Token 零延迟
        if _CHAT_GREET_RE.match(last_user_msg):
            return {
                "reply": _fallback_advisor_reply(last_user_msg, "chat", {}, body.in_split_mode),
                "intent": "chat",
                "extracted_params": {},
                "source": "rules",
                "truncated_messages": len(trimmed),
            }

        if chain or chat_fn is not None:
            ctx_note = ""
            if body.current_params:
                active_pairs = [
                    f"{k}={v}"
                    for k, v in body.current_params.items()
                    if v not in (None, "", [], {}) and k in (
                        "category", "sub_category", "filter_price_range",
                        "filter_efficacy", "filter_min_commission", "filter_min_sales", "selection_scenario",
                    )
                ]
                if active_pairs:
                    ctx_note = f"\n（当前右侧面板已激活条件：{', '.join(active_pairs)}；分屏状态={body.in_split_mode}）"

            llm_messages = [{"role": "system", "content": _ADVISOR_SYSTEM_PROMPT + ctx_note + persona_note}]
            for m in trimmed:
                llm_messages.append({"role": m.role, "content": m.content})

            try:
                res, _, _ = await llm_client.chat_with_failover(
                    chain,
                    llm_messages,
                    chat_fn=chat_fn,
                    max_tokens=600,
                    timeout_cap_s=EXTRACT_TIMEOUT_CAP_S,
                )
                raw = (res.text or "").strip()
                if raw.startswith("```"):
                    raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=re.S)
                # 容错提取首个 {...} JSON 块
                if not raw.startswith("{"):
                    m_json = re.search(r"\{.*\}", raw, flags=re.S)
                    if m_json:
                        raw = m_json.group(0)
                parsed = json.loads(raw)
                if isinstance(parsed, dict):
                    reply_txt = str(parsed.get("reply") or "").strip()
                    llm_intent = str(parsed.get("intent") or "").strip().lower()
                    if llm_intent not in ("chat", "explore", "select"):
                        llm_intent = rule_intent
                    llm_p = parsed.get("params") if isinstance(parsed.get("params"), dict) else {}
                    merged_inc = build_incremental_params(last_user_msg, llm_p)

                    # 若确定性规则抓到了明确数值门槛/换品指令，确保升级为 select 不漏分屏
                    if rule_intent == "select" and merged_inc:
                        final_intent = "select"
                    elif llm_intent == "select" and not merged_inc and not re.search(r"推荐|选品|筛", last_user_msg):
                        final_intent = rule_intent
                    else:
                        final_intent = llm_intent

                    if final_intent == "chat":
                        merged_inc = {}
                    if not reply_txt:
                        reply_txt = _fallback_advisor_reply(last_user_msg, final_intent, merged_inc, body.in_split_mode)
                    return {
                        "reply": reply_txt,
                        "intent": final_intent,
                        "extracted_params": merged_inc,
                        "source": "llm",
                        "truncated_messages": len(trimmed),
                    }
            except Exception:
                pass

        # 确定性本地顾问兜底（模型未配或超时时 100% 稳定可用，绝不报错）
        final_inc = {} if rule_intent == "chat" else rule_inc
        if rule_intent == "select" and not final_inc and re.search(r"推荐|随便|看着", last_user_msg):
            final_inc = {"selection_criteria": last_user_msg[:120]}
        return {
            "reply": _fallback_advisor_reply(last_user_msg, rule_intent, final_inc, body.in_split_mode),
            "intent": rule_intent,
            "extracted_params": final_inc,
            "source": "rules",
            "truncated_messages": len(trimmed),
        }
