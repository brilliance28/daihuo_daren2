# -*- coding: utf-8 -*-
"""步骤 1：自动选品。

输入：RunInput + 已解析的候选表（Product 列表）。
输出：Selection（主推 + 备选，价格等字段已按候选表覆盖）。
模型输出 JSON（primary/backups/opportunities/risks/data_source），
解析后立即用 override_with_candidates() 覆盖价格/品牌/佣金。
"""
import re
from dataclasses import dataclass, field, replace

from app.llm import client as llm_client
from app.workflow import prompts as P
from app.workflow.inputs import RunInput
from app.workflow.products import (
    BACKUP_GUIDANCE,
    PRICE_GUIDANCE,
    CandidateError,
    Product,
    facts_block,
    override_with_candidates,
)
from app.workflow.steps.common import call_llm, extract_json

DATA_SOURCE_LABEL = "测试样例数据"


def source_label(mode: str, source: str = "", from_cache: bool = False) -> str:
    if str(source).startswith("sample") or mode == "sample":
        return DATA_SOURCE_LABEL
    if mode == "replay" or from_cache or source in {"chanmama_cache", "chanmama_reuse", "chanmama_replay", "chanmama_resume"}:
        return "本地缓存口径（蝉妈妈历史数据）"
    return "蝉妈妈实时口径" if mode == "chanmama" else "数据来源未标注"


def fallback_reason(primary: Product, original: str, failed_gates: list[str]) -> str:
    from app.workflow.rules import competition_level

    parts = []
    commission = primary.chanxuan_commission_rate
    if not commission and "公开" not in primary.commission_rate_status and "相似" not in primary.commission_rate_status:
        commission = primary.confirmed_commission_rate or primary.commission_rate
    if commission:
        parts.append(f"蝉选佣金率 {commission}")
    elif primary.confirmed_commission_rate or primary.commission_rate:
        parts.append(f"采用佣金率 {primary.confirmed_commission_rate or primary.commission_rate}")
    if primary.author_count_7d not in (None, ""):
        level = competition_level(primary.author_count_7d)
        parts.append(f"近7日关联达人 {primary.author_count_7d} 位" + (f"（竞争度{level}）" if level in {"空位", "拥挤", "饱和"} else ""))
    if primary.sales_amount_7d:
        parts.append(f"近7日销售额 {primary.sales_amount_7d}")
    if primary.sales_volume_7d:
        parts.append(f"近7日销量 {primary.sales_volume_7d}")
    evidence = "，".join(parts)
    why = "；".join(failed_gates) or "不在本轮达标候选中"
    return f"初选「{original}」未保留（{why}），按达标候选排序改推「{primary.full_name}」" + (f"。{evidence}。" if evidence else "。")


def backup_evidence(product: Product, primary: Product, index: int) -> tuple[str, str]:
    """输出原值证据和替换场景；区间不折算，缺项不补值。"""
    missing = (None, "", "暂无", "接口未返回", "未知", "--")
    commission = next((v for v in (product.confirmed_commission_rate, product.commission_rate) if v not in missing), "")
    days = re.search(r"近\s*(\d+)\s*(?:天|日)", product.stat_window or "")
    period = "选品周期内" if days and days[1] != "7" else "近7日"
    metrics = (
        ("佣金率", commission), (f"{period}销量", product.sales_volume_7d),
        (f"{period}销售额", product.sales_amount_7d), (f"{period}关联达人", product.author_count_7d),
    )
    facts = [f"{key} {value}" for key, value in metrics if value not in missing]
    points = [p for p in (product.selling_points or []) if p not in (primary.selling_points or []) and p not in missing]
    author, baseline = product.author_count_7d, primary.author_count_7d
    a = str(author if author is not None else "").strip()
    b = str(baseline if baseline is not None else "").strip()
    if a.isdecimal() and b.isdecimal() and int(a) != int(b):
        fewer = int(a) < int(b)
        facts.append(f"关联达人{'少于' if fewer else '多于'}主推（{author} 对 {baseline}，不等同竞争强度）")
        scenario = (f"如需小批测试达人较少的同类商品，可先复核「{product.full_name}」（关联达人 {author} 位）"
                    if fewer else f"如需找更多同类达人执行参考，可先复核「{product.full_name}」（关联达人 {author} 位）")
    elif points:
        facts.append("与主推不同的商品标签：" + "、".join(map(str, points[:3])))
        scenario = f"需要测试「{points[0]}」标签对应的内容角度时，先复核能否作为替换方案"
    elif product.category and primary.category and product.category != primary.category:
        facts.append(f"细分类目：{product.category}；主推为 {primary.category}")
        scenario = f"如拍摄计划需切换到「{product.category}」，可先核对该备选的素材适配性"
    else:
        scenario = ("主推库存不稳时先复核该备选的可供货性" if index == 1 else "主推活动或到手价变动时，单独复核该备选的活动页再决定是否替换")
    return ("；".join(facts) or "接口未返回可作定量比较的指标，暂待核对原始商品页。", scenario + "。")


def selection_report(text: str, sel: "Selection", *, changed: bool = False) -> str:
    """选品报告中的主推及来源由后端定稿，不依赖模型复述。"""
    p = sel.primary
    if changed:
        reason = p.selection_reason
        main = ["【主推商品】", f"品名：{p.full_name}"]
        if p.brand:
            main.append(f"品牌：{p.brand}")
        main.append(f"到手价：{p.price} 元" if p.price else f"到手价：待核对。{PRICE_GUIDANCE}")
        if p.commission_rate:
            main.append(f"佣金率：{p.commission_rate}")
        if p.selling_points:
            main.append("核心卖点：" + "；".join(map(str, p.selling_points)))
        main.append(f"选择理由：{reason}")
        # 旧模型报告可能仍将原主推描述贴到任意字段。兜底轮只使用新绑定的商品与事实。
        for i, b in enumerate(sel.backups, 1):
            main.extend((f"【备选商品{i}】", f"品名：{b.full_name}"))
        if sel.risks:
            main.extend(("【风险点】", *[f"- {risk}" for risk in sel.risks]))
        text = "\n".join(main)
    # 数据来源是固定段落，兼容同一行或单独一行的模型写法。
    text = re.sub(r"(?m)^[ \t]*(?:[-#* ]+)?【\s*数据来源\s*】[^\n]*(?:\n(?![ \t]*(?:[-#* ]+)?【)[^\n]*)*", "", text)
    # 覆盖模型可能估算的备选段，仅保留本轮后端绑定的备选原值。
    text = re.sub(r"(?m)^[ \t]*(?:[-#* ]+)?【\s*备选(?:商品)?[^】]*】[^\n]*(?:\n(?![ \t]*(?:[-#* ]+)?【)[^\n]*)*", "", text)
    backup_lines = []
    for i, b in enumerate(sel.backups[:2], 1):
        reason, scenario = backup_evidence(b, p, i)
        backup_lines.extend((f"【备选商品{i}】", f"品名：{b.full_name}", f"备选理由：{reason}", f"替换场景：{scenario}"))
    sections = [text.rstrip(), *backup_lines, "【数据来源】", sel.data_source]
    return normalize_price_guidance("\n".join(sections))


def normalize_price_guidance(text: str) -> str:
    return re.sub(
        r"(?:实际)?(?:实时)?(?:到手价(?:\s*/\s*券后价)?|券后价)[^。！？；\n【】<>]{0,35}(?:同步后|接口同步)[^。！？；\n【】<>]{0,16}",
        PRICE_GUIDANCE, text,
    )


@dataclass
class Selection:
    primary: Product
    backups: list[Product] = field(default_factory=list)
    opportunities: list[str] = field(default_factory=list)
    risks: list[str] = field(default_factory=list)
    data_source: str = DATA_SOURCE_LABEL
    raw_text: str = ""
    original_name: str = ""


async def auto_select(
    inp: RunInput,
    candidates: list[Product],
    cfg: llm_client.LLMConfig,
    chat_fn=None,
) -> tuple[Selection, llm_client.LLMResult, int]:
    if not candidates:
        raise CandidateError("没有可用候选商品：请检查候选表（candidate_products）或切换数据源")
    ctx = inp.start_context()
    ctx["candidate_products"] = _candidates_json(candidates)
    res, duration_ms = await call_llm("auto_select", ctx, cfg, chat_fn)
    try:
        data = extract_json(res.text)
    except Exception as exc:
        raise CandidateError(f"自动选品输出不是合法 JSON，无法解析：{exc}；模型原文前 200 字：{res.text[:200]}")
    primary_raw = data.get("primary") or {}
    backups_raw = data.get("backups") or []
    if not primary_raw:
        raise CandidateError("自动选品未返回 primary 主推商品")
    # 兼容模型把 primary/backups 写成纯品名字符串的情况
    def _as_dict(item, default_name=""):
        if isinstance(item, dict):
            return item
        if isinstance(item, str):
            return {"product_name": item}
        return {"product_name": default_name}

    primary_raw = _as_dict(primary_raw)
    backups_raw = [_as_dict(b) for b in backups_raw]
    original_name = ""
    try:
        # 备选解析失败不应把已正确绑定的主推一起替换。
        primary = override_with_candidates([primary_raw], candidates, inp.reference_brand)[0]
    except CandidateError:
        original_name = str(primary_raw.get("full_name") or primary_raw.get("product_name") or primary_raw.get("title") or "模型初选品")
        primary = replace(candidates[0])
        backups_raw = [{"product_name": p.full_name} for p in candidates[1:]]
    backups = []
    seen = {primary.full_name}
    for raw in backups_raw:
        try:
            candidate = override_with_candidates([raw], candidates, inp.reference_brand)[0]
        except CandidateError:
            continue
        if candidate.full_name not in seen:
            backups.append(candidate)
            seen.add(candidate.full_name)
        if len(backups) >= 2:
            break
    sel = Selection(
        primary=primary,
        backups=backups,
        opportunities=[str(x) for x in (data.get("opportunities") or [])],
        risks=[str(x) for x in (data.get("risks") or [])],
        data_source=str(data.get("data_source") or DATA_SOURCE_LABEL),
        raw_text=res.text,
        original_name=original_name,
    )
    return sel, res, duration_ms


def _candidates_json(candidates: list[Product]) -> str:
    import json

    return json.dumps(
        [
            {
                "title": c.title,
                "brand": c.brand,
                "category": c.category,
                "price": str(c.price),
                "sales_trend": c.sales_trend,
                "commission_rate": c.commission_rate,
                "selling_points_raw": "、".join(c.selling_points),
            }
            for c in candidates
        ],
        ensure_ascii=False,
    )


def selection_facts(sel: Selection, extra_rules: str = "") -> str:
    return facts_block(sel.primary, sel.backups, extra_rules=extra_rules)
