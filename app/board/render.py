# -*- coding: utf-8 -*-
"""看板渲染：结构化数据 + 模板 → 单文件离线 HTML。

数据可信度分层（模板里必须让使用者看得见）：
- 商品搜索接口（缓存/实时）：品名、品牌、佣金率、近7日销售额/销量区间、
  关联达人数、店铺名、商品链接；
- 单品基础信息接口 `product_basic_info`：备案号、好评率、店铺体验评分、
  服务保障、优惠券、公开佣金 vs 蝉选佣金、商品主图、抖音商品地址；
- 两边都没有的：到手价、7日涨幅百分比 —— 只做状态标签，不画空图、不补 0。

正文解析全部走 parse.py（结构化）+ md.py（确定性命中 Markdown），
解析不到就原样渲染，绝不丢内容。
"""
import re
from datetime import datetime
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape
from markupsafe import Markup

from app.board import md as MD
from app.board import parse as P
from app.workflow.products import BACKUP_GUIDANCE, PRICE_GUIDANCE, public_dict as product_public_dict
from app.workflow.sanitize import display_wording_names
from app.workflow.steps.select import backup_evidence, normalize_price_guidance, source_label

TEMPLATE_DIR = Path(__file__).resolve().parent / "templates"

# 术语修正：模型自由文本里常见的错别字/不规范写法，统一在看板出口修正。
# 只做「词形归一」，不改任何数值、不加任何事实。
_TERM_FIXES = (
    ("口插脚本", "口播脚本"),
    ("口插", "口播"),
    ("必拍刚性", "必拍硬性"),
    ("刚性镜头", "硬性镜头"),
    ("婵妈妈", "蝉妈妈"),
    ("0-58秒", "0-58s"),
    ("0-3秒", "0-3s"),
    ("3-15秒", "3-15s"),
    ("15-35秒", "15-35s"),
    ("35-50秒", "35-50s"),
    ("50-58秒", "50-58s"),
)


def _fix_terms(text: str) -> str:
    for a, b in _TERM_FIXES:
        text = text.replace(a, b)
    return text


def _finalize(value):
    """Jinja finalize：所有 `{{ }}` 输出统一过一遍术语修正（含 |safe 的 HTML 片段）。"""
    if isinstance(value, str):
        normalized = display_wording_names(normalize_price_guidance(_fix_terms(value)))
        return Markup(normalized) if isinstance(value, Markup) else normalized
    return value


_env = Environment(
    loader=FileSystemLoader(str(TEMPLATE_DIR)),
    autoescape=select_autoescape(["html", "j2"]),
    trim_blocks=True,
    lstrip_blocks=True,
    finalize=_finalize,
)

_MISSING = "接口未返回"

# 蝉妈妈对象详情链接（格式来自官方 cmm-api SKILL.md「对象详情链接获取」，
# awemeRank 用视频 ID、promotionRank 用商品 ID，`.html` 不可省）
_CM_VIDEO = "https://www.chanmama.com/awemeRank/{id}.html?from=ai-skill"
_CM_PRODUCT = "https://www.chanmama.com/promotionRank/{id}.html?from=ai-skill"


def _cm_video_url(video_id) -> str:
    s = str(video_id or "").strip()
    return _CM_VIDEO.format(id=s) if s else ""


def _cm_product_url(promotion_id) -> str:
    s = str(promotion_id or "").strip()
    return _CM_PRODUCT.format(id=s) if s else ""


def _pct(text) -> float | None:
    m = re.search(r"(\d+(?:\.\d+)?)", str(text or ""))
    if not m:
        return None
    try:
        v = float(m.group(1))
    except ValueError:
        return None
    return v if 0 < v <= 100 else None


def _int(text) -> int | None:
    m = re.search(r"(\d+(?:\.\d+)?)", str(text or "").replace(",", ""))
    if not m:
        return None
    try:
        v = float(m.group(1))
    except ValueError:
        return None
    return int(v) if v > 0 else None


def _url(value) -> str:
    s = str(value or "").strip()
    if s.startswith("//"):
        return "https:" + s
    # data: 是主图内嵌的 base64 结果（离线单文件），必须原样放行，
    # 否则内嵌成功也会被当成“无图”降级成占位框。
    return s if s.startswith(("http://", "https://", "data:image/")) else ""


def _with_unit(value, unit: str) -> str:
    """纯数字区间（如 0~250 / 1w+）补单位；非纯数值原样返回。"""
    s = str(value or "").strip()
    if s and re.fullmatch(r"[0-9~\-+．.万wW+]+", s):
        return f"{s} {unit}"
    return s


def _mc_desc_html(desc: list) -> list:
    """必拍卡描述：markdown 管道表格（如 8 变量锁定表）转成真 <table>，
    其余行保持纯文本。返回元素为安全 HTML（表格）或已转义文本。"""
    from markupsafe import Markup, escape

    out: list = []
    buf: list = []

    def _flush():
        nonlocal buf
        rows = []
        for ln in buf:
            cells = [c.strip() for c in ln.strip().strip("|").split("|")]
            if not any(cells):
                continue
            if all(re.fullmatch(r"[-: ]*", c or "") for c in cells):
                continue  # |---|---| 分隔线
            rows.append([c for c in cells])
        buf = []
        if not rows:
            return
        head, body = rows[0], rows[1:]
        parts = ['<table class="vtab"><thead><tr>']
        parts += [f"<th>{escape(c)}</th>" for c in head]
        parts.append("</tr></thead><tbody>")
        for r in body:
            parts.append("<tr>" + "".join(f"<td>{escape(c)}</td>" for c in r) + "</tr>")
        parts.append("</tbody></table>")
        out.append(Markup("".join(parts)))

    for line in desc or []:
        s = str(line or "").strip()
        if s.startswith("|") and s.endswith("|") and s.count("|") >= 2:
            buf.append(s)
            continue
        _flush()
        if s:
            out.append(escape(s))
    _flush()
    return out


def _download_name(primary) -> str:
    """下载文件的默认名：看板-<主推品名截断>-<日期>.html。

    去掉 Windows/macOS 都不接受的字符，折叠空白，品名限 24 字，
    避免长品名把文件名撑爆。
    """
    # 优先用纯品名（title），full_name 带品牌前缀，去掉分隔符后会粘成一串
    name = re.sub(r"\s+", " ",
                  str(getattr(primary, "title", "") or getattr(primary, "full_name", "") or "")).strip()
    name = re.sub(r'[\\/:*?"<>|\r\n\t]', "", name)
    name = name[:24].strip(" ._、，,")
    date = datetime.now().strftime("%Y%m%d")
    if not name:
        return f"带货全案看板-{date}.html"
    return f"带货全案看板-{name}-{date}.html"


def _rate_text(*values):
    for value in values:
        raw = str(value).strip().replace("％", "%").removesuffix("%").strip()
        if re.fullmatch(r"\d+(?:\.\d+)?", raw) and 0 <= float(raw) <= 100:
            return raw + "%"
    return _MISSING


def _product_card(p, rank_label: str, is_primary: bool) -> dict:
    from app.workflow.qualification import actual_price

    price = actual_price(p) or p.price
    price_text = str(price).removesuffix(".0")
    published = product_public_dict(p)
    points = [str(x).strip() for x in (p.selling_points or []) if str(x).strip()][:4]
    metrics = [
        {"k": "常规佣金率", "v": _rate_text(p.public_commission_rate), "tab": True},
        {"k": "活动/蝉选高佣率", "v": _rate_text(p.activity_commission_rate, p.chanxuan_commission_rate, p.cmm_commission), "tab": True},
        {"k": "公开佣金金额", "v": (f"¥{p.public_commission_amount}" if p.public_commission_amount not in (None, "") else _MISSING), "tab": True},
        {"k": "蝉选高佣标识", "v": ("是" if p.is_chanxuan_high_commission is True else ("否" if p.is_chanxuan_high_commission is False else _MISSING)), "tab": True},
        {"k": "佣金落差风险", "v": published.get("commission_gap_risk_notice") or "双佣金不足，未计算", "tab": True},
        {"k": "近7日销量", "v": p.sales_volume_7d or _MISSING, "tab": True},
        {"k": "关联达人", "v": (f"{_int(p.author_count_7d)} 位" if _int(p.author_count_7d) else _MISSING), "tab": True},
        # 到手价有真值就显示真值；缺失才降级成状态标签，绝不补 0、不估算
        {"k": "到手价", "v": f"{price_text} 元", "tab": True} if price else
        {"k": "到手价", "v": "待核对", "badge": "warn"},
    ]
    return {
        "name": p.full_name,
        "title": p.title,
        "brand": p.brand or "",
        "rank_label": rank_label,
        "is_primary": is_primary,
        "img": _url(getattr(p, "main_image", "")),
        "link": _url(getattr(p, "detail_url", "") or p.product_link),
        "cm_link": "",
        "field_meta": published.get("field_meta", {}),
        "channel_metrics": published["channel_metrics"],
        "single_product_audience": published["single_product_audience"],
        "commerce_authors": published["commerce_authors"],
        "commerce_author_summary": published["commerce_author_summary"],
        "manual_checklist": _checklist_view(published.get("manual_checklist", [])),
        "commission_risk_notice": published.get("commission_gap_risk_notice", ""),
        "commission_risk_level": published.get("commission_gap_risk_level", ""),
        "activity_commission_source": p.activity_commission_source or "",
        "detail_unavailable": not bool(_url(getattr(p, "detail_url", "") or p.product_link)),
        "shop": p.shop_name or "",
        "metrics": metrics,
        "points": points,
        "reason": p.selection_reason or "",
        "sales_amount": p.sales_amount_7d or _MISSING,
        "content": {
            "video": _int(p.video_count_7d),
            "live": _int(p.live_count_7d),
            "author": _int(p.author_count_7d),
        },
    }


def _checklist_view(items: list) -> list[dict]:
    """Prepare Chinese-only labels for checklist presentation without changing data contracts."""
    statuses = {"not_returned": "接口未返回", "unverified": "待人工核实",
                "returned": "已返回", "verified_external": "已人工核实"}
    sources = {"none": "暂无来源", "chanmama_api": "蝉妈妈接口", "chanxuan_mcp": "蝉选货盘",
               "detail_page": "商品详情页", "manual_verify": "人工核实", "mixed": "多来源"}
    out = []
    for item in items or []:
        row = dict(item)
        src_raw = str(row.get("source") or "none")
        src_key = "chanxuan_mcp" if src_raw.startswith("chanxuan_mcp") else (
            "chanmama_api" if src_raw.startswith("chanmama_api") else src_raw
        )
        row["status_label"] = statuses.get(str(row.get("status") or ""), str(row.get("status") or "待核实"))
        row["source_label"] = sources.get(src_key, src_raw or "暂无来源")
        out.append(row)
    return out


def _chart_rows(primary, backups) -> dict:
    """佣金率 / 关联达人数对比：纯 CSS 条形，名称独立成行，绝不与条重叠。"""
    items = [(primary, "主推", True)] + [
        (b, f"备选{i + 1}", False) for i, b in enumerate(backups)
    ]
    rows = []
    for p, label, is_p in items:
        rows.append({
            "label": label,
            "name": p.full_name,
            "commission": _pct(p.commission_rate),
            "commission_text": p.commission_rate or _MISSING,
            "authors": _int(p.author_count_7d),
            "authors_text": f"{_int(p.author_count_7d)} 位" if _int(p.author_count_7d) else _MISSING,
            "is_primary": is_p,
        })
    max_c = max([r["commission"] or 0 for r in rows] + [1])
    max_a = max([r["authors"] or 0 for r in rows] + [1])
    for r in rows:
        r["c_width"] = round((r["commission"] or 0) / max_c * 100, 1)
        r["a_width"] = round((r["authors"] or 0) / max_a * 100, 1)
    has_commission = any(r["commission"] for r in rows)
    has_authors = any(r["authors"] for r in rows)
    return {
        "rows": rows,
        "has_commission": has_commission,
        "has_authors": has_authors,
        "kind": "佣金率 vs 关联达人数",
    }


def _admission(ctx_admission: dict, primary) -> dict:
    a = dict(ctx_admission or {})
    checks = []
    for c in a.get("checks") or []:
        status = str(c.get("status") or "")
        if "通过" in status or status.startswith("✅"):
            tone = "ok"
        elif "阻断" in status or "不通过" in status or status.startswith("❌"):
            tone = "bad"
        elif "待" in status or "未" in status or status.startswith("⚠"):
            tone = "warn"
        else:
            tone = "neutral"
        checks.append({
            "item": c.get("item", ""),
            "value": c.get("value", ""),
            "status": status,
            "action": c.get("action", ""),
            "owner": c.get("owner") or ("商家" if "待核实" in status or "确认为空" in status else ""),
            "tone": tone,
        })
    checks_sorted = sorted(checks, key=lambda x: {"bad": 0, "warn": 1, "ok": 2, "neutral": 3}.get(x["tone"], 4))
    pending = [c for c in checks if c["tone"] in ("warn", "bad")]
    a.update({
        "checks": checks_sorted,
        "pending_count": len(pending),
        "merchant_pending": sum(c["owner"] == "商家" for c in pending),
        "operator_pending": sum(c["owner"] == "达人/运营" for c in pending),
        "ok_count": len([c for c in checks if c["tone"] == "ok"]),
        "target": primary.full_name,
        "badge": ("blocked" if a.get("blocked") else ("warn" if pending else "ok")),
        "badge_text": ("已阻断" if a.get("blocked") else (f"{len(pending)} 项待核实" if pending else "全部通过")),
    })
    return a


def _videos(list_videos: list, video_note: str, window: str) -> list[dict]:
    out = []
    for i, v in enumerate(list_videos or [], 1):
        hot = P.parse_hotwords(v)
        blues = [str(x).strip() for x in (v.get("blue_words") or []) if str(x).strip()][:8]
        questions = [str(x).strip() for x in (v.get("comment_questions") or []) if str(x).strip()][:5]
        script = str(v.get("script_text") or "").strip()
        out.append({
            "no": v.get("rank") or i,
            "title": v.get("title") or "（无标题）",
            "cover": _url(v.get("cover")),
            "url": _url(v.get("url")),
            "cm_url": _cm_video_url(v.get("video_id")),
            "video_id": v.get("video_id") or "",
            "author": v.get("author") or "",
            "fans": v.get("fans") or "",
            "digg": v.get("digg") or "",
            "comments": v.get("comments") or "",
            "sales_range": v.get("sales_range") or "",
            "volume_range": v.get("volume_range") or "",
            "sales_index": v.get("sales_index") or "",
            "related_product": v.get("related_product") or "",
            "duration": v.get("duration") or "",
            "publish_at": str(v.get("publish_at") or "")[:10],
            "hook_line": v.get("hook_line") or "",
            "hotwords": hot[:8],
            "blue_words": blues,
            "questions": questions,
            "script": script,
            "script_short": "",
            "has_script": bool(script),
        })
    return out


def _topic_of(title: str) -> str:
    """取标题里第一个 #话题，用于说明「样本品类专属词不可迁移」。"""
    m = re.search(r"#([^\s#]+)", title or "")
    return m.group(1) if m else ""


def _migrate_blocked(v: dict) -> tuple[list[str], list[str]]:
    """把样本的事实转成「能迁移 / 不能迁移」两栏，全部由真实字段推导，不臆造。"""
    migrate, blocked = [], []
    hook = (v.get("hook_line") or "").strip()
    if not hook and v.get("script"):
        hook = re.split(r"[。？！?！]", v["script"])[0][:40]
    if hook:
        migrate.append(f"开场句式：保留「{hook}」的提问/反差结构，把痛点词换成本品痛点。")
    dur = _int(v.get("duration"))
    if dur:
        migrate.append(f"节奏密度：样本 {dur}s 内完成「钩子→痛点→产品→对比→CTA」，成片仍压到 0-58s 五段。")
    blues = v.get("blue_words") or []
    if blues:
        migrate.append(f"搜索意图：借鉴「{'、'.join(blues[:2])}」这类看后搜词，换成本品卖点词做标题与话题。")
    qs = v.get("questions") or []
    if qs:
        migrate.append(f"疑问回应：把「{qs[0]}」这类真实疑问放进 15-35s 段正面回答，降低决策阻力。")

    rp = v.get("related_product") or ""
    if rp:
        blocked.append(f"样本商品「{rp}」的品名、到手价、销量数值一律不得写入本品产出。")
    blocked.append("样本台词原句不得照抄，只学结构与节奏；功效宣称不得迁移。")
    topic = _topic_of(v.get("title") or "")
    if topic:
        blocked.append(f"样本品类专属节点/梗（如「{topic}」）不得复用，换成本品的使用场景。")
    return migrate, blocked


def _method_cards(videos: list[dict]) -> list[dict]:
    """可复用手法线索卡：一条样本一张卡，分块排布，不再输出整段长文。"""
    cards = []
    for v in videos:
        migrate, blocked = _migrate_blocked(v)
        facts = [
            {"k": "单条带货额", "v": v.get("sales_range") or _MISSING},
            {"k": "预估销量", "v": v.get("volume_range") or _MISSING},
            {"k": "时长", "v": (f"{v['duration']}s" if v.get("duration") else _MISSING)},
            {"k": "点赞", "v": v.get("digg") or _MISSING},
            {"k": "评论", "v": v.get("comments") or _MISSING},
            {"k": "粉丝", "v": v.get("fans") or _MISSING},
            {"k": "发布", "v": v.get("publish_at") or _MISSING},
            {"k": "关联商品", "v": v.get("related_product") or _MISSING},
        ]
        cards.append({
            "no": v.get("no"),
            "title": v.get("title"),
            "author": v.get("author") or "",
            "cover": v.get("cover"),
            "url": v.get("url"),
            "cm_url": v.get("cm_url"),
            "facts": facts,
            "hotwords": v.get("hotwords") or [],
            "blue_words": v.get("blue_words") or [],
            "questions": v.get("questions") or [],
            "migrate": migrate,
            "blocked": blocked,
            "script": v.get("script") or "",
            "has_script": v.get("has_script"),
            "sample_level": v.get("sample_level") or "类目形式兜底",
            "conversion_judgement": v.get("conversion_judgement") or "成交数据缺失：只参考内容形式",
            "conversion_dependency": v.get("conversion_dependency") or "专属低价/达人背书未知",
            "paid_promotion": v.get("paid_promotion") or "未知",
        })
    return cards


def _method_rule(video_method: str) -> str:
    """从后端方法文本里只取「应用规则」一句，作为卡片区下方的硬约束提示。"""
    m = re.search(r"应用规则[：:]\s*(.+)", video_method or "")
    return m.group(1).strip() if m else ""


def _plans(outputs: dict, script_segments: list[dict] | None = None,
           product_name: str = "") -> list[dict]:
    meta = [
        ("A", "模板 A", "强钩子·痛点对比", "edit_list_A"),
        ("B", "模板 B", "成分质地测评", "edit_list_B"),
        ("C", "模板 C", "情绪故事陪伴", "edit_list_C"),
    ]
    out = []
    for key, name, slogan, field in meta:
        plan = P.parse_edit_plan(outputs.get(field, ""))
        # 五项硬兜底：时间轴、剪映、转化帧、素材、导出。
        plan = P.complete_plan(plan, script_segments, product_name)
        plan["export_cards"] = P.export_cards(plan["export"])
        plan.update({"key": key, "name": name, "slogan": slogan,
                     "raw_html": MD.to_html(plan["raw"])})
        out.append(plan)
    return out


def _variants(raw_variants: dict) -> list[dict]:
    out = []
    for key in ("A", "B", "C"):
        text = str((raw_variants or {}).get(key) or "")
        if not text:
            continue
        parsed = P.parse_variant(text)
        meta = [
            x for x in parsed["meta"]
            if "=" not in x and not x.startswith("---")
        ]
        headline = meta[0] if meta else f"{key} 版"
        note = meta[1] if len(meta) > 1 else ""
        segs = parsed["segments"]
        out.append({
            "key": key,
            "headline": headline,
            "note": note,
            "segments": segs,
            # 段数用于页面自检：三版都必须 5 段齐全，缺段要显式提示
            "seg_count": len(segs),
            "complete": len(segs) >= 5,
        })
    return out


def _tone(status: str) -> str:
    s = str(status or "")
    if "✅" in s or "通过" in s:
        return "ok"
    if "❌" in s or "阻断" in s or "不通过" in s:
        return "bad"
    if "⚠" in s or "🟡" in s or "待" in s or "需" in s:
        return "warn"
    return "neutral"


def _gates(raw: dict) -> list[dict]:
    out = []
    for name, g in list((raw or {}).items())[:8]:
        item = {"name": name}
        for key in ("earn", "sell", "deliver", "compliance"):
            block = (g or {}).get(key) or {}
            item[key] = {
                "status": block.get("status", ""),
                "reason": block.get("reason", ""),
                "tone": _tone(block.get("status", "")),
            }
        out.append(item)
    return out


def render_board(result: dict, selection) -> dict:
    """result：run.py 的结果 dict；selection：Selection dataclass。"""
    sel = result.get("selection", {}) or {}
    outputs = result.get("outputs", {}) or {}
    primary = selection.primary
    backups = list(selection.backups or [])[:2]

    script_segments = P.parse_script(outputs.get("script_final", ""))
    shooting = P.parse_shooting(outputs.get("shooting_guide", ""), script_segments)
    # 8 变量锁定表等 markdown 管道表格 → 真 <table>
    for m in (shooting.get("must_shoot") or []):
        if isinstance(m, dict) and isinstance(m.get("desc"), list):
            m["desc"] = _mc_desc_html(m["desc"])
    shooting["intro"] = [x for x in shooting["intro"] if not re.fullmatch(r"-{2,}", x.strip())]
    # v2.1 素材清单升级 5 列：优先提取素材自带时间码/镜号/阶段语义，禁止用 min(i, 4) 把 S5–S12 全部错压到 50-58s。
    material_list = shooting.get("material_rows") or []
    total_materials = len(material_list)

    def _infer_material_timecode(row_item: dict, idx: int) -> str:
        probe = " ".join(
            str(row_item.get(k) or "")
            for k in ("timecode_raw", "content", "tpl", "no")
        )
        tm = re.search(r"(\d+)\s*[-~～至]\s*(\d+)\s*[sS秒]", probe)
        if tm:
            return f"{tm.group(1)}-{tm.group(2)}s"
        sm = re.search(r"镜头\s*([1-5])\b", probe)
        if sm and script_segments:
            s_idx = int(sm.group(1)) - 1
            if 0 <= s_idx < len(script_segments):
                return script_segments[s_idx].get("label") or ""
        if re.search(r"开场|钩子|前3秒|首帧", probe):
            return "0-3s"
        if re.search(r"痛点|困扰|翻车|共鸣|妆前状态", probe):
            return "3-15s"
        if re.search(r"质地|上手|推开|上脸|涂抹|对比|实测|使用过程|泡沫|成膜", probe):
            return "15-35s"
        if re.search(r"成分|背书|卖点|包装|瓶身|特写细节|备案|温和", probe):
            return "35-50s"
        if re.search(r"定格|收口|收尾|转化|引导|挂车|机制|成品同框", probe):
            return "50-58s"
        if script_segments and total_materials <= len(script_segments) and idx < len(script_segments):
            return script_segments[idx].get("label") or "0-58s 全程"
        return "0-58s 全程穿插"

    for i, row in enumerate(material_list):
        row["timecode"] = _infer_material_timecode(row, i)
        row["picture"] = row.get("content") or "按原拍摄方案"
        row["requirement"] = row.get("requirement_raw") or "原相机、稳定对焦、保留操作过程；以现场光线为准"
        letters = list(dict.fromkeys(re.findall(r"[ABC]", str(row.get("tpl") or "").upper())))
        if not letters and re.search(r"通用|共用|全模板", str(row.get("tpl") or "")):
            letters = ["A", "B", "C"]
        row["shared"] = "通用" if len(letters) == 3 else ("共用" if len(letters) == 2 else ("专用" if letters else "通用"))
        row["template_usage"] = (f"模板 {'/'.join(letters)} {row['shared']}（{row['timecode']}）"
                                 if letters else f"模板 A/B/C 通用（{row['timecode']}）")
    copy_txt = "\n\n".join(s["line"] for s in script_segments if s.get("line"))

    ds = result.get("data_source") or {}
    mode = ds.get("mode") or "sample"
    mode_label = source_label(mode, ds.get("source") or "", ds.get("from_cache", False))
    data_source_note = ds.get("note") or mode_label
    extras = result.get("extras") or {}

    cards = [_product_card(primary, "主推", True)]
    backup_scenarios = []
    for i, b in enumerate(backups, 1):
        reason, scenario = backup_evidence(b, primary, i)
        cards.append({**_product_card(b, f"备选 {i}", False), "reason": reason})
        backup_scenarios.append({"name": b.full_name, "scenario": scenario,
                                 "pending": "到手价、库存、蝉选佣金、备案/注册证、发货时效"})

    breakdown = []
    for sec in P.parse_breakdown(outputs.get("breakdown_report", "")):
        breakdown.append({
            "title": sec["title"],
            "sample_html": MD.to_html(sec["sample"]) if sec["sample"] else "",
            "apply_html": MD.to_html(sec["apply"]) if sec["apply"] else "",
            "sample_raw": sec["sample"],
            "apply_raw": sec["apply"],
        })
    if not breakdown:
        breakdown = [{"title": "对标拆解", "sample_html": "", "apply_html": MD.to_html(outputs.get("breakdown_report", ""))}]

    kpi = [
        {"label": "主推商品", "value": primary.full_name, "sub": primary.brand or "品牌未标注", "tone": "accent", "small": True},
        {"label": "佣金比例", "value": primary.commission_rate or _MISSING, "sub": "蝉选佣金率口径（已核实）", "tone": "plain"},
        {"label": "近7日销售额区间", "value": primary.sales_amount_7d or _MISSING, "sub": "区间值 · 带 + 为截断上限", "tone": "plain"},
        {"label": "近7日销量区间", "value": (_with_unit(primary.sales_volume_7d, "件") or _MISSING), "sub": "单位：件 · 区间值 · 平台 T+1 统计口径（取数走实时接口）", "tone": "plain"},
        {"label": "关联带货达人", "value": (f"{_int(primary.author_count_7d)} 位" if _int(primary.author_count_7d) else _MISSING), "sub": "近7日", "tone": "plain"},
    ]
    price_card = {
        "label": "到手价",
        "status": (f"{primary.price} 元" if primary.price else "待核对"),
        "missing": not bool(primary.price),
        "note": PRICE_GUIDANCE if not primary.price else (primary.price_status or "候选表到手价（口径见交付单）"),
    }

    videos_raw = extras.get("video_benchmarks") or []
    timeline = [{"time": s["label"], "picture": s.get("shot") or "—",
                 "oral": s.get("line") or "—", "concern": s.get("title") or "—"}
                for s in script_segments]
    questions = list(dict.fromkeys(str(q) for v in videos_raw for q in (v.get("comment_questions") or [])))[:5]
    common_shots = list(dict.fromkeys(str(v.get("title") or "") for v in videos_raw))[:3]
    hypotheses = ["优先验证：开场 3 秒是否先点明目标人群与使用场景"]
    hypotheses += [f"评论疑问优先回应：{q}" for q in questions[:3]]
    if not videos_raw:
        hypotheses.append("本轮无有效视频样本：可先测试上手演示与细节特写，不作为样本结论。")
    elif not questions:
        hypotheses.append("首轮测试：同款样本是否共同使用上手演示与细节特写（接口未提供评论疑问，待人工复核）")

    selection_period = primary.stat_window or extras.get("selection_period") or "未记录选品周期"

    ctx = {
        "timeline": timeline,
        "cross_hypotheses": hypotheses,
        "reproducibility": extras.get("reproducibility") or {},
        "backup_scenarios": backup_scenarios,
        "backup_guidance": BACKUP_GUIDANCE if any(
            b.shop_score in (None, "", 0, "0") or b.good_rate in (None, "") or not b.filing_no for b in backups
        ) else "",
        "meta": {
            "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
            "mode_label": mode_label,
            "data_source_note": data_source_note,
            "stat_window": primary.stat_window or extras.get("video_stat_window") or "",
            "selection_period": selection_period,
            "primary_name": primary.full_name,
            "download_name": _download_name(primary),
        },
        "kpi": kpi,
        "price_card": price_card,
        "cards": cards,
        "chart": _chart_rows(primary, backups),
        "opportunities": sel.get("opportunities") or [],
        "risks": sel.get("risks") or [],
        "admission": _admission(extras.get("admission") or {}, primary),
        "videos": _videos(extras.get("video_benchmarks") or [],
                          extras.get("video_note") or "", extras.get("video_stat_window") or ""),
        "method_cards": _method_cards(_videos(extras.get("video_benchmarks") or [],
                                              extras.get("video_note") or "",
                                              extras.get("video_stat_window") or "")),
        "method_rule": _method_rule(extras.get("video_method") or ""),
        "video_note": (extras.get("video_note") or ds.get("video_note")
                       or "未标注爆款视频来源"),
        "video_stat_window": extras.get("video_stat_window") or "",
        "video_method": extras.get("video_method") or "",
        "product_rank_label": extras.get("product_rank_label") or "自动（短视频带货优先）",
        "video_rank_label": extras.get("video_rank_label") or "带货视频榜",
        "rank_period_label": extras.get("rank_period_label") or "自动",
        "rank_notice": extras.get("rank_notice") or "",
        "breakdown": breakdown,
        "breakdown_html": MD.to_html(outputs.get("breakdown_report", "")),
        "script": script_segments,
        "copy_txt": copy_txt,
        "shooting": shooting,
        "plans": _plans(outputs, script_segments, primary.full_name),
        "variants": _variants(extras.get("variants") or {}),
        "variant_overlap": extras.get("variant_overlap") or [],
        "variant_issues": extras.get("variant_issues") or [],
        "wording_fixes": extras.get("wording_fixes") or [],
        "selection_decision": extras.get("selection_decision") or result.get("selection_decision") or {},
        "admission_restrictions": (extras.get("admission") or {}).get("restrictions") or [],
        "gates": _gates(extras.get("gates") or {}),
        "tiers": extras.get("tiers") or [],
        "surface_hits": (extras.get("surfaces") or {}).get("hits") or [],
        "surface_summary": (extras.get("surfaces") or {}).get("summary") or "未执行多位置审查",
        "commission_conflicts": (extras.get("primary_gate") or {}).get("conflicts") or [],
        "author_gate": (extras.get("primary_gate") or {}).get("author") or {},
        "final_deliverable": outputs.get("final_deliverable", ""),
        "data_caliber": [
            "取数来自实时接口或本地缓存，商品指标本身为平台 T+1 统计口径（当日数据不可用；近 7 天为最近一个完整自然周，近 30 天结束日期为昨日）——两者不矛盾。",
            "榜单口径与视频详情口径分别记录，不得混用；所有引用须标注查询时间与来源。",
            "销量、销售额为平台区间值，带 + 为截断上限标识；禁止加减乘除、求和、取平均，只做定性对比并原样展示。",
            "商品榜按商品销售额/销量，视频榜按单条视频带货额，两榜独立；视频仅作创作手法样本。",
        ],
    }
    html = _env.get_template("board.html.j2").render(ctx)
    guide_tip = (
        f"看板已生成：主推 {primary.full_name}，到手价{primary.price_display}，"
        f"佣金 {primary.commission_rate or '—'}，58 秒五段，3 套剪辑模板；"
        f"数据来源：{mode_label}"
    )
    return {"dashboard_html": html, "guide_tip": guide_tip}
