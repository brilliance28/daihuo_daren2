# -*- coding: utf-8 -*-
"""五类违规词的多位置审查：标题 → 口播 → 字幕/花字/封面/话题词 → 评论区。

命中即记录，不只是清口播。D 类无注册证必删，E 类无报告只留体感；
“加我觉得”不能洗白功效宣称。红色项必须落到动作。
"""
import re

from app.workflow.banned_words import screen

SURFACES = [
    ("商品标题", lambda ctx: ctx.get("title", "")),
    ("卖点标签", lambda ctx: "、".join(ctx.get("points", []))),
    ("商品封面/主图文案", lambda ctx: ctx.get("cover", "")),
    ("口播台词", lambda ctx: ctx.get("oral", "")),
    ("字幕/花字", lambda ctx: ctx.get("overlay", "")),
    ("剪辑方案文案", lambda ctx: ctx.get("edit_all", "")),
    ("一品三版台词", lambda ctx: ctx.get("variant_all", "")),
    ("话题词", lambda ctx: ctx.get("topics", "")),
    ("评论区置顶/自评", lambda ctx: ctx.get("comments", "")),
]


def extract_surfaces(script: str, shooting: str, edits: list[str],
                     variants: str = "") -> dict:
    """从脚本/拍摄/剪辑/三版正文中粗分口播与花字（尽力而为，不丢内容）。"""
    oral, overlay, cover = [], [], []
    for line in (script or "").splitlines():
        if "口播" in line or "台词" in line:
            oral.append(line)
        elif "花字" in line or "字幕" in line:
            overlay.append(line)
        elif "封面" in line:
            cover.append(line)
    for text in [shooting or "", variants or ""]:
        for line in text.splitlines():
            if "封面" in line:
                cover.append(line)
            elif "花字" in line or "字幕" in line:
                overlay.append(line)
    # 06 给剪辑师看的说明（合规口径/系统提示）不是观众文案，必须排除。
    edit_lines = []
    for line in "\n".join(edits or []).splitlines():
        if re.search(r"合规口径|合规说明|系统提示|给剪辑师|剪辑师注意|剪辑提示|后台提示", line):
            continue
        edit_lines.append(line)
    return {
        "oral": "\n".join(oral),
        "overlay": "\n".join(overlay),
        "cover": "\n".join(cover),
        # 06/07 整段原文：极限词常藏在“画面处理/收口”这类句子里，
        # 只按“花字/字幕”抓行会漏网，这里整段扫。
        "edit_all": "\n".join(edit_lines),
        "variant_all": variants or "",
        "topics": "",      # 话题词由达人在发布页填写，留空时提示人工核对
        "comments": "",    # 评论区置顶发布后产生，留空时提示人工核对
    }


def scan_surfaces(product, outputs: dict, patterns: list[dict] | None = None) -> dict:
    ctx = {
        "title": product.title,
        "points": product.selling_points or [],
        **extract_surfaces(
            outputs.get("script_final", ""),
            outputs.get("shooting_guide", ""),
            [outputs.get(k, "") for k in ("edit_list_A", "edit_list_B", "edit_list_C")],
            outputs.get("script_variants", "") or "",
        ),
    }
    hits = []
    for surface, getter in SURFACES:
        text = getter(ctx) or ""
        for h in screen(text, patterns):
            cat = h.get("category", "")
            if cat.startswith("D"):
                judgement = "特妆证词：无注册证必删，不得换近义词"
                action = "向商家索取特殊化妆品注册证；拿不到就删掉该词，口播/字幕/封面/话题词全清"
                level = "红"
            elif cat.startswith("E"):
                judgement = "需功效评价报告；无报告只留体感"
                action = "索取对应功效评价资料；未拿到改为“用着舒服、不紧绷、摸着软、上妆服帖”"
                level = "黄"
            elif cat.startswith("B"):
                judgement = "医疗疗效用语，删除"
                action = "整句删除，不以谐音/拆字/拼音替代"
                level = "红"
            elif cat.startswith("C"):
                judgement = "高风险夸大，删除或降级体感"
                action = "删掉时限/夸大承诺，只做个人状态描述"
                level = "红"
            elif cat.startswith("A"):
                judgement = "绝对化表述，改相对表述"
                action = "改为相对说法（如“我自己用下来更顺手的”），删掉最/100%/唯一/第一"
                level = "黄"
            else:
                judgement = "诱导性用语，改中性引导"
                action = "改“感兴趣可以看商品详情”，不做购买胁迫"
                level = "黄"
            hits.append({
                "surface": surface, "word": h.get("word"), "category": cat,
                "judgement": judgement, "action": action, "level": level,
                "replacement": h.get("replacement", ""),
            })
    for surface in ("话题词", "评论区置顶/自评"):
        if not any(h["surface"] == surface for h in hits):
            hits.append({
                "surface": surface, "word": "—", "category": "人工核对",
                "judgement": "发布页填写/发布后产生，代码无法预判",
                "action": "发布前核对话题词；评论区出现医疗化用户言论则隐藏，不引用作为功效证据",
                "level": "绿",
            })
    levels = {"红": 0, "黄": 0, "绿": 0}
    for h in hits:
        levels[h.get("level", "绿")] = levels.get(h.get("level", "绿"), 0) + 1
    return {"hits": hits, "levels": levels,
            "summary": f"红 {levels['红']} 项 / 黄 {levels['黄']} 项 / 绿 {levels['绿']} 项（绿=需人工核对）"}
