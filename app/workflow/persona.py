# -*- coding: utf-8 -*-
"""达人专属人设声纹记忆舱（Per-Creator Persona Studio）。

为「1 主 + 6 子」多账号杭州美妆达人团队提供账号级持久化口播人设记忆：
1. 每个登录账号独立保存一套人设声纹（archetype + 肤质标签 + 标志口头禅 + 拍摄禁忌场景 + 语气补充）；
2. 自动注入阶段①多轮选品顾问（/api/chat）与全案 58 秒口播重写 / 一品三版生成；
3. 严守安全护栏：人设仅调节语气节奏、称呼与生活切入视角，绝对服从商品结构化真值与五类广告合规红线，
   严禁因人设编造价格、佣金、销量、备案号或越界功效承诺。
"""
from __future__ import annotations

import json
import sqlite3
from pydantic import BaseModel, Field

PERSONA_ARCHETYPES: dict[str, dict[str, str]] = {
    "default": {
        "label": "专业美妆顾问（均衡稳重）",
        "badge": "默认均衡",
        "voice": "语气专业亲和、逻辑清晰，痛点切入直击要害，重实证体感与理性种草，不浮夸不喊麦。",
    },
    "ingredient": {
        "label": "成分配方实测派",
        "badge": "硬核测评",
        "voice": "理性克制、像实验室配方师讲人话：重质地延展、肤感细节与同光源上脸实测对比，少用感叹号，用细节说服理性消费者。",
    },
    "bestie": {
        "label": "闺蜜唠嗑种草派",
        "badge": "高亲和力",
        "voice": "像杭州闺蜜私下分享化妆包压箱底好物：自然口语化、有生活小情绪与真实踩坑共鸣，拉近距离感，拒绝生硬背说明书。",
    },
    "commuter": {
        "label": "早八极简干货派",
        "badge": "快节奏高完播",
        "voice": "语速干脆利落、零废话：主打早八通勤3分钟出门/懒人省心场景，句式短促有力，前3秒直接给结论与动作反差。",
    },
    "counter": {
        "label": "犀利专柜避雷派",
        "badge": "强反差钩子",
        "voice": "开场敢点破常见化妆/护肤无效误区（对事不对竞品品牌），帮粉丝省冤枉钱，先讲清什么肤质别买、再讲谁用真香，建立极强信任感。",
    },
}


class PersonaIn(BaseModel):
    archetype: str = Field(default="default", max_length=32)
    skin_type: str = Field(default="", max_length=40)
    catchphrase: str = Field(default="", max_length=60)
    taboo_scene: str = Field(default="", max_length=120)
    tone_note: str = Field(default="", max_length=160)


def normalize_persona(raw: dict | None) -> dict[str, str]:
    data = raw if isinstance(raw, dict) else {}
    arch = str(data.get("archetype") or "default").strip()
    if arch not in PERSONA_ARCHETYPES:
        arch = "default"
    return {
        "archetype": arch,
        "skin_type": str(data.get("skin_type") or "").strip()[:40],
        "catchphrase": str(data.get("catchphrase") or "").strip()[:60],
        "taboo_scene": str(data.get("taboo_scene") or "").strip()[:120],
        "tone_note": str(data.get("tone_note") or "").strip()[:160],
    }


def load_user_persona(conn: sqlite3.Connection, user_id: int | None) -> dict[str, object]:
    base = normalize_persona(None)
    if not user_id:
        return {**base, "meta": PERSONA_ARCHETYPES[base["archetype"]], "presets": PERSONA_ARCHETYPES}
    try:
        row = conn.execute("SELECT persona_json FROM users WHERE id = ?", (user_id,)).fetchone()
        raw = json.loads((row["persona_json"] if row else "") or "{}")
        base = normalize_persona(raw)
    except Exception:
        base = normalize_persona(None)
    return {**base, "meta": PERSONA_ARCHETYPES[base["archetype"]], "presets": PERSONA_ARCHETYPES}


def save_user_persona(conn: sqlite3.Connection, user_id: int, body: PersonaIn) -> dict[str, object]:
    clean = normalize_persona(body.model_dump())
    conn.execute(
        "UPDATE users SET persona_json = ? WHERE id = ?",
        (json.dumps(clean, ensure_ascii=False), user_id),
    )
    conn.commit()
    return load_user_persona(conn, user_id)


def format_persona_prompt_block(persona: dict | None) -> str:
    """生成注入大模型的人设约束块（默认空配置时不注入冗余文本）。"""
    p = normalize_persona(persona)
    has_custom = any(bool(p[k]) for k in ("skin_type", "catchphrase", "taboo_scene", "tone_note"))
    if p["archetype"] == "default" and not has_custom:
        return ""
    meta = PERSONA_ARCHETYPES[p["archetype"]]
    lines = [
        f"【达人专属人设声纹（{meta['label']}）】",
        f"- 叙事语感：{meta['voice']}",
    ]
    if p["skin_type"]:
        lines.append(f"- 达人自身肤质/妆容人设：{p['skin_type']}（痛点共鸣与上脸体感优先贴合该肤质视角）")
    if p["catchphrase"]:
        lines.append(f"- 自然口头禅/称呼偏好：可在开场或收口自然融入「{p['catchphrase']}」（切勿生硬每句重复）")
    if p["taboo_scene"]:
        lines.append(f"- 拍摄与表达避开项：{p['taboo_scene']}")
    if p["tone_note"]:
        lines.append(f"- 额外风格叮嘱：{p['tone_note']}")
    lines.append(
        "- 红线优先级：人设仅调节口播语气、切入角度与拍摄场景；商品品名、到手价、佣金及功效边界100%服从结构化真值与合规红线，严禁因人设夸大功效或改写价格。"
    )
    return "\n" + "\n".join(lines)
