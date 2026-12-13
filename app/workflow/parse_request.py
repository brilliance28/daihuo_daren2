# -*- coding: utf-8 -*-
"""对话提需求 → 自动提取运行参数（双入口之一）。

流程：先用当前激活模型做严格 JSON 提取；模型不可用、返回非 JSON
或提取为空时，自动降级为本地规则提取（正则 + 品牌词表），
绝不让一次解析失败挡住用户。返回的 params 只填提取到的字段，
其余留空由表单默认值补齐。
"""
import json
import logging
import re
import sqlite3

from app.chanmama import rankings
from app.llm import client as llm_client
from app.industry_profiles import get_profile

FIELDS = [
    "category",
    "category_explicit",
    "selection_criteria",
    "reference_brand",
    "target_categories",
    "filter_sales_period",
    "filter_price_range",
    "price_is_default",
    "sub_category",
    "filter_efficacy",
    "benchmark_1",
    "benchmark_2",
    "benchmark_3",
    "finished_video",
    "product_rank",
    "query_scope",
    "audience_stage",
    "video_rank",
    "rank_period",
    "filter_min_commission",
    "filter_min_sales",
    "filter_min_volume",
    "selection_scenario",
]

BRANDS = [
    "珀莱雅", "欧莱雅", "兰蔻", "雅诗兰黛", "薇诺娜", "自然堂", "韩束",
    "花西子", "完美日记", "珂拉琪", "橘朵", "卡姿兰", "美宝莲", "玉兰油",
    "OLAY", "SK-II", "资生堂", "黛珂", "悦木之源", "科颜氏", "修丽可",
    "理肤泉", "雅漾", "芙丽芳丝", "珂润", "适乐肤", "薇姿", "欧缇丽",
    "娇韵诗", "倩碧", "碧欧泉", "赫莲娜", "海蓝之谜", "香奈儿", "迪奥",
    "阿玛尼", "圣罗兰", "纪梵希", "娇兰", "祖马龙", "欧舒丹", "Fresh",
    "馥蕾诗", "Origins", "Fancl", "城野医生", "奥尔滨", "POLA", "CPB",
    "IPSA", "茵芙莎", "INTO YOU", "colorkey", "滋色",
]

EFFICACY_WORDS = [
    "泛红", "修护", "保湿", "抗初老", "美白", "祛痘", "防晒", "控油",
    "紧致", "淡斑", "舒缓", "提亮", "淡纹", "补水", "抗皱",
]

# 二级品类词 → 一级类目。达人通常只会说“口红”“气垫”，
# 不会主动说“彩妆香氛”，没有这张表就会被一律归到护肤，选错类目。
# 词表与取数侧共用 app/chanmama/taxonomy.py，避免两处漂移。
from app.chanmama.taxonomy import (  # noqa: E402
    default_price as _default_price,
    detect_precise as _detect_precise,
    beauty_prompt, legacy_category, parse_beauty, validate_beauty, FULL,
)

_BEAUTY_FIELDS = ("category_l1", "category_l2", "category_l3_list", "sub_keywords", "category_confidence")


def _set_beauty(params, parsed):
    branches = parsed["category_l2"]
    category = legacy_category(branches[0]) if len(branches) == 1 else FULL
    words = parsed["sub_keywords"]
    params.update(parsed, category=category, target_categories=category,
                  category_explicit="1" if branches else "",
                  sub_category=words[0] if len(words) == len(parsed["category_l3_list"]) == 1 else "")
    return category, words, bool(branches)

# 价位口头语 → 价格区间。达人不会算数字，只会说“平价”“学生党”。
PRICE_HINTS = [
    (("平价", "学生党", "便宜", "平替", "几十块", "性价比", "平价好物"), "0-100元"),
    (("百元内", "百元以下", "百元档", "100以内", "100块以内", "一百以内",
      "一百块以内", "一百元内", "一百块", "百元"), "0-100元"),
    (("中端", "一百多", "100多", "二百以内"), "100-200元"),
    (("高端", "贵妇", "大牌"), "300-1000元"),
]

_ORDER_HINTS = ["好卖", "热销", "爆款", "卖得好", "销量高", "什么卖得好", "推荐"]

# 参数提取是短响应场景：整条模型链（主模型与全部备用）统一 30 秒单次上限，
# 故障时快速顺延或失败，不让用户干等；长文本生成步骤不走这个上限。
EXTRACT_TIMEOUT_CAP_S = 9.0


def detect_category(text: str) -> tuple[str, list[str]]:
    """从原文识别一级类目，并返回命中的二级品类词（用于写进选品条件）。

    没命中任何品类词时返回空列表——上层据此判断“用户没指定类目”，
    从而去查全美妆，而不是默认只查护肤。
    """
    t = text or ""
    hits: dict[str, list[str]] = {}
    profile = get_profile()
    for cat, words in profile.subcategories.items():
        got = [w for w in words if w in t]
        if got:
            hits[cat] = got
    if not hits:
        return (profile.default_category, [])
    best = max(hits.items(), key=lambda kv: (len(kv[1]), kv[0] == profile.preferred_category))
    return best[0], best[1]

_URL_RE = re.compile(r"https?://[^\s，,、；;]+")
_PRICE_RE = re.compile(r"(?<![\d.])(\d+(?:\.\d+)?)\s*(?:元|块)?\s*[-~～–—到至]\s*(\d+(?:\.\d+)?)\s*(?:元|块)")
_PRICE_MAX_RE = re.compile(r"(?<![\d.])(\d+(?:\.\d+)?)\s*(?:元|块)\s*(?:以内|以下|封顶)|(?:(?:到手价|价格|客单价|预算)\s*)?(?:不超过|不高于|最多|上限(?:为|是)?|≤)\s*(\d+(?:\.\d+)?)\s*(?:元|块)(?![\d.])|(?:到手价|价格|客单价|预算)\s*(?:不超过|不高于|最多|上限(?:为|是)?|≤)\s*(\d+(?:\.\d+)?)(?![\d.%％])")
_AGE_RE = re.compile(r"(\d+)\s*[-~到]\s*(\d+)\s*岁")


def _empty() -> dict:
    return {f: "" for f in FIELDS}


def extract_by_rules(text: str) -> dict:
    """本地规则提取：零模型调用，永远可用。"""
    p = _empty()
    t = text or ""
    if get_profile().name == "beauty":
        cat, subs, explicit = _set_beauty(p, parse_beauty(t))
    else:
        cat, subs = detect_category(t)
        p["category"] = p["target_categories"] = cat
        match = _detect_precise(t)
        p["sub_category"] = match.word if match else (subs[0] if subs else "")
        explicit = bool(subs or p["sub_category"]) or any(w in t for w in get_profile().explicit_terms)
        p["category_explicit"] = "1" if explicit else ""
    for b in BRANDS:
        if b in t or b.lower() in t.lower():
            p["reference_brand"] = b
            break
    m = _PRICE_RE.search(t)
    m2 = _PRICE_MAX_RE.search(t)
    ceiling = float(next(x for x in m2.groups() if x is not None)) if m2 else None
    if m:
        high = min(float(m[2]), ceiling) if ceiling is not None else float(m[2])
        p["filter_price_range"] = f"{m[1]}-{high:g}元"
    else:
        if ceiling is not None:
            p["filter_price_range"] = f"0-{ceiling:g}元"
        else:
            single = re.search(r"(?:到手价|价格|客单价|预算)\s*(?:约|在|为|是)?\s*(\d+(?:\.\d+)?)\s*元?(?:左右|上下)?(?![\d.])", t)
            if single and not re.match(r"\s*(?:以上|起|不少于|以下|以内|上限)", t[single.end():]):
                p["filter_price_range"] = single[1]
            else:
                for words, rng in PRICE_HINTS:
                    if any(w in t for w in words):
                        p["filter_price_range"] = rng
                        break
    m = _AGE_RE.search(t)
    age = ""
    if m:
        age = f"{m.group(1)}-{m.group(2)}岁"
    effs = [w for w in EFFICACY_WORDS if w in t]
    eff_parts = list(effs)
    if age:
        eff_parts.append(age)
    if eff_parts:
        p["filter_efficacy"] = "、".join(eff_parts)
    if "近7天" in t or "近7日" in t or "近一周" in t:
        p["filter_sales_period"] = "近7日销量高增长"
    elif "近30天" in t or "近30日" in t or "近一个月" in t:
        p["filter_sales_period"] = "近30日销量高增长"
    if "佣金" in t:
        commission_patterns = (
            r"佣金\s*(?:率|比例)?\s*(?:至少|不低于|不少于|最低|约|为|是|[:：])?\s*(\d+(?:\.\d+)?)\s*[%％]",
            r"佣金[^。；;，,]{0,16}?(\d+(?:\.\d+)?)\s*%\s*(?:以上|起|及以上|不少于)",
            r"(\d+(?:\.\d+)?)\s*%\s*(?:以上|起|及以上|不少于)?\s*佣金",
            r"(\d+(?:\.\d+)?)\s*%\s*佣金\s*(?:以上|起|及以上|不少于)",
        )
        for pattern in commission_patterns:
            cm = re.search(pattern, t)
            if cm:
                p["filter_min_commission"] = cm.group(1)
                break
    if "销量" in t or "销售额" in t:
        sales_patterns = (
            r"(?:销量|销售额)\s*(?:至少|不低于|不少于|最低)\s*(\d+(?:\.\d+)?)\s*(万|千)?",
            r"(?:销量|销售额)[^。；;，,]{0,16}?(\d+(?:\.\d+)?)\s*(万|千)?\s*(?:元|件)?\s*(?:以上|起|及以上|不少于)",
            r"(\d+(?:\.\d+)?)\s*(万|千)?\s*(?:元|件)?\s*(?:销量|销售额)\s*(?:以上|起|及以上|不少于)",
        )
        for metric, field in (("销售额", "filter_min_sales"), ("销量", "filter_min_volume")):
            for pattern in sales_patterns:
                sm = re.search(pattern.replace("(?:销量|销售额)", metric), t)
                if sm:
                    amount, unit = sm.group(1), sm.group(2)
                    multiplier = {"万": 10000, "千": 1000, None: 1}[unit]
                    p[field] = str(float(amount) * multiplier)
                    break
    p["reset_selection_all"] = bool(re.search(r"(?:全部重置|全量重置|恢复会议基线|重置所有条件)", t))
    p["reset_selection_slots"] = [slot for aliases, slot in (
        ("价格|预算|到手价", "price_range"), ("类目|品类", "category"), ("佣金", "min_commission"),
        ("销量", "min_volume"), ("销售额", "min_sales"), ("周期", "sales_period"),
        ("功效", "efficacy"), ("场景", "scenario"))
        if re.search(r"(?:重置|恢复|清除)(?:本轮)?(?:" + aliases + r")|(?:" + aliases + r")(?:重置|恢复基线)", t)]
    scenarios = [w for w in ("直播", "短视频", "图文", "通勤", "节日", "换季", "夏季", "冬季") if w in t]
    if scenarios:
        p["selection_scenario"] = "、".join(scenarios)
    urls = _URL_RE.findall(t)
    for i, u in enumerate(urls[:3]):
        p[f"benchmark_{i + 1}"] = u
    if "成品" in t and urls:
        p["finished_video"] = urls[-1]
    # 选品条件用大白话拼：二级品类 + 价位 + 功效，都不填时原样保留用户那句话
    parts = []
    if subs:
        parts.append("、".join(subs[:3]))
    if p["filter_price_range"]:
        parts.append(f"价格{p['filter_price_range']}")
    if effs:
        parts.append("、".join(effs))
    if age:
        parts.append(f"适合{age}")
    if p["filter_sales_period"]:
        parts.append(p["filter_sales_period"].replace("销量高增长", "销量高"))
    # 旧表单可能只转交文本槽位；完整保留原始需求以重建推断与并集。
    p["selection_criteria"] = t.strip()[:500] if get_profile().name == "beauty" else (
        "，".join(parts) if parts else t.strip()[:120])
    # 没提价格且已明确类目 → 把该类目的默认档明填进价格框，并标记“默认值”。
    # 标记的作用：用户随后改类目（如从护肤切彩妆）时，后端会按新类目重算，
    # 不会把 59-299 错用到 39-199 的彩妆上。
    if not p["filter_price_range"] and explicit:
        p["filter_price_range"] = _default_price(cat)
        p["price_is_default"] = "1"
    # 榜单关键词锁定：即使模型把榜单名塞进选品条件，也单独抽出供接口使用
    p["product_rank"] = rankings.detect_product_rank(t)
    p["video_rank"] = rankings.detect_video_rank(t)
    p["rank_period"] = rankings.detect_period(t)
    return p


_EXTRACT_SYSTEM = (
    "你是美妆带货工作台的参数提取助手。只输出一个 JSON 对象，"
    "不要 markdown 代码块、不要解释。字段（缺失填空字符串）："
    "category_l1 只填美妆护肤；category_l2 为标准二级名称数组；"
    "category_l3_list 为 0–3 个标准三级名称的数组；sub_keywords 为原文明确点名的单品词数组，"
    "推断痛点/人群不填细分词；category_confidence 为 0 到 1 的数值。"
    "护唇、素颜霜、隔离、美容仪有多解，返回类目并集，不强猜单一小类。"
    "宽泛好卖、高佣需求只填一级，二级三级和细分词用空数组。"
    "保留旧 category、target_categories、sub_category 兼容槽位。"
    "标准类目树：" + beauty_prompt() + "。selection_criteria 保留原始需求的类目与语境。"
    "filter_price_range（如 100-200元）、filter_efficacy、"
    "benchmark_1、benchmark_2、benchmark_3、finished_video、"
    "product_rank、video_rank、rank_period。"
    "product_rank 只能填：sales（抖音销量榜）、hot（抖音热推榜）、"
    "potential（潜力爆品榜）、steady（持续好货榜）、live（直播商品榜）、"
    "video（视频商品榜）、card（商品卡榜），没提到榜单就填空字符串。"
    "video_rank 只能填：commerce（带货视频榜）、image（图文带货榜）、"
    "ai（AI带货号）、hot_video（热门视频榜）、golden（黄金3秒台词榜）、"
    "official_hot（官方热点榜）、topic（热门话题榜），没提到就填空字符串。"
    "rank_period 只能填 day（日榜）、week（周榜）、month（月榜），没提到填空字符串。"
    "不要把“美妆榜单”“查看榜单”等需求措辞填进类目字段。"
    "价格、年龄、功效、销量周期只从用户原文提取，一律不要编造。"
    "不要把泛化榜单措辞填入类目；缺少价格等独立条件时不要编造。"
    "“平价/学生党”不是数字，写进 selection_criteria，不要换算成区间。"
)


async def parse_request(text: str, chat_fn=None, *, user_id=None) -> dict:
    from contextlib import closing
    from app.db.base import connect
    from app.industry_profiles import use_profile
    from app.workflow.run import get_model_chain, get_setting

    try:
        with closing(connect()) as conn:
            profile_name = get_setting(conn, "industry_profile", "beauty")
            try:
                chain = get_model_chain(conn)
            except llm_client.LLMError:
                chain = ()
    except Exception:
        profile_name, chain = "beauty", ()
    with use_profile(profile_name):
        return await _parse_request(text, chain, chat_fn, user_id)


def _audit_model_call(user_id, effective, attempts, degraded_to=None):
    if user_id is None:
        return
    from contextlib import closing
    from app.db.base import connect

    try:
        with closing(connect()) as conn, conn:
            detail = llm_client.call_metadata(effective, attempts)
            if degraded_to:
                detail["degraded_to"] = degraded_to
            conn.execute("INSERT INTO audit_log (user_id, action, detail) VALUES (?, ?, ?)",
                         (user_id, "parse_request_model", json.dumps(detail, ensure_ascii=False)))
    except sqlite3.Error:
        logging.getLogger(__name__).exception("无法写入参数提取模型审计")


async def _parse_request(text, chain, chat_fn, user_id):
    rules = extract_by_rules(text)
    effective = None
    try:
        if not chain:
            raise llm_client.LLMError("没有可用模型")
        profile = get_profile()
        system = _EXTRACT_SYSTEM if profile.name == "beauty" else (
            f"你是 {profile.name} 行业的参数提取助手。只输出 JSON，字段为 {', '.join(FIELDS)}。"
            f"category 和 target_categories 仅可使用 {', '.join(profile.subcategories)}；"
            "仅提取用户明确填写的事实，缺失填空，不编造。")
        messages = [
            {"role": "system", "content": system},
            {"role": "user", "content": f"用户需求：{text}\n请提取参数。"},
        ]
        res, effective, attempts = await llm_client.chat_with_failover(
            chain, messages, chat_fn=chat_fn, max_tokens=800,
            timeout_cap_s=EXTRACT_TIMEOUT_CAP_S)
        if effective is not None:
            for reason in getattr(chain[0], "failover_setup_reasons", ()):
                attempts.insert(0, dict(reason))
        raw = res.text.strip()
        if raw.startswith("```"):
            raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=re.S)
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise ValueError("提取结果不是 JSON 对象")
        if len(chain) > 1 and not any(str(data.get(f) or "").strip() for f in (*FIELDS, *_BEAUTY_FIELDS)):
            raise ValueError("模型未提取到参数")
        merged = {f: str(data.get(f) or "").strip() for f in FIELDS}
        # 模型没填的字段用规则结果补
        for f in FIELDS:
            if not merged[f]:
                merged[f] = rules[f]
        # 旧模型提示/响应不含新增槽位时仍回填本地显式解析。
        for field in ("filter_min_commission", "filter_min_sales", "filter_min_volume", "selection_scenario"):
            merged[field] = rules.get(field, "")
        for field in ("reset_selection_all", "reset_selection_slots"):
            merged[field] = rules[field]
        if rules["filter_price_range"] and not rules["price_is_default"]:
            merged["filter_price_range"] = rules["filter_price_range"]
            merged["price_is_default"] = ""
        # 类目是接口检索词，不是需求措辞：无论模型怎么填都收敛到白名单
        from app.workflow.inputs import normalize_category, normalize_target_categories

        if profile.name == "beauty":
            _set_beauty(merged, validate_beauty(data, text))
            if rules["category_l3_list"] and not parse_beauty(merged["selection_criteria"])["category_l3_list"]:
                merged["selection_criteria"] = rules["selection_criteria"]
        else:
            merged["category"] = normalize_category(merged["category"])
            merged["target_categories"] = normalize_target_categories(merged["target_categories"] or merged["category"])
            if not merged.get("sub_category"):
                merged["sub_category"] = rules.get("sub_category", "")
        if not merged.get("filter_price_range") and merged.get("category_explicit") == "1":
            merged["filter_price_range"] = _default_price(merged["category"])
            merged["price_is_default"] = "1"
        if merged.get("filter_price_range") and merged.get("price_is_default") != "1":
            merged["price_is_default"] = ""
        # 榜单值是接口口径，不是自由文本：统一收敛到 canonical key
        merged["product_rank"] = rankings.product_rank_key(merged["product_rank"])
        merged["video_rank"] = rankings.video_rank_key(merged["video_rank"])
        merged["rank_period"] = rankings.period_key(merged["rank_period"])
        # 模型没识别出来时再用规则从原文兜底（规则零模型调用，永远可用）
        if not merged["product_rank"]:
            merged["product_rank"] = rules["product_rank"]
        if not merged["video_rank"]:
            merged["video_rank"] = rules["video_rank"]
        if not merged["rank_period"]:
            merged["rank_period"] = rules["rank_period"]
        filled = sum(1 for f, v in merged.items() if v and f != "category_explicit")
        if filled == 0:
            raise ValueError("提取结果全空")
        _audit_model_call(user_id, effective, attempts)
        return {"params": merged, "source": "llm", "degraded_to": None,
                "note": "已用当前模型提取参数，请核对后点“生成内容”。"}
    except llm_client.FailoverError as exc:
        attempts = [*getattr(chain[0], "failover_setup_reasons", ()), *exc.attempts] if chain else exc.attempts
        rules_meta = llm_client.call_metadata(None, attempts)
        rules_meta["degraded_to"] = "local_rules"
        _audit_model_call(user_id, None, attempts, degraded_to="local_rules")
        reason_types = [item.get("reason", "") for item in exc.attempts]
        cause = exc.__cause__
        while cause is not None:
            reason_types.append(type(cause).__name__)
            cause = cause.__cause__
        reason_label = next((name for name in ("TimeoutError", "ReadTimeout", "ConnectError", "TIMEOUT", "CONNECTION_ERROR")
                             if name in reason_types), "FailoverError")
        return {"params": rules, "source": "rules", "degraded_to": "local_rules",
                "note": f"云端模型不可用（{reason_label}），已降级至本地规则提取；请核对结构化参数。"}
    except Exception as exc:  # Keep the class for support, not the provider's error text.
        if len(chain) > 1 and effective is not None:
            failed = [*attempts, {"model_config_id": effective.config_id, "reason": "INVALID_MODEL_RESPONSE"}]
            _audit_model_call(user_id, None, failed, degraded_to="local_rules")
            return {"params": rules, "source": "rules", "degraded_to": "local_rules",
                    "note": f"云端模型返回无效结果（{type(exc).__name__}），已降级至本地规则提取。"}
        if chain:
            failed = [{"model_config_id": chain[0].config_id,
                       "reason": llm_client.failure_reason(exc) or "MODEL_REQUEST_FAILED"}]
            failed = [*getattr(chain[0], "failover_setup_reasons", ()), *failed]
            _audit_model_call(user_id, None, failed, degraded_to="local_rules")
        return {"params": rules, "source": "rules", "degraded_to": "local_rules",
                "note": f"模型暂不可用（{type(exc).__name__}），已改用本地规则提取，请核对。"}
