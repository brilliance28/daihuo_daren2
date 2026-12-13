"""从已交付的 run 结果生成剪映占位草稿，不拉取媒体、不写磁盘。"""
import io
import json
import math
import re
import uuid
import zipfile
from datetime import datetime, timezone
from typing import Literal

from app.board import parse as board

Plan = Literal["A", "B", "C", "all"]
PLANS = ("A", "B", "C")
BOUNDS = (0, 3, 15, 35, 50, 58)
US = 1_000_000
CANVAS = {"width": 1080, "height": 1920, "ratio": "9:16"}
MISSING_PRICE = "待核对（接口未返回）"


def _dict(value):
    return value if isinstance(value, dict) else {}


def _text(value):
    return value if isinstance(value, str) else ""


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)


def _product(result):
    source = _dict(_dict(result.get("selection")).get("primary"))
    keys = ("title", "brand", "full_name", "product_id", "promotion_id", "price",
            "price_status", "commission_rate")
    product = {k: source[k] for k in keys if type(source.get(k)) in (str, int, float)
               and (not isinstance(source[k], float) or math.isfinite(source[k]))}
    try:
        price = float(product.get("price", 0))
    except (ValueError, OverflowError):
        price = 0
    if not math.isfinite(price) or price <= 0:
        product["price"] = MISSING_PRICE
    return product


def _script(text):
    # 看板允许整段说明兜底成 line；字幕只接受明确标注的台词，不能混入分镜。
    segments = board.parse_script(text)
    starts = list(re.finditer(r"【(?:时间段|时间)】\s*(\d+-\d+s)|【\s*(\d+-\d+s)[^】]{0,12}】", text))
    if not starts:
        starts = list(re.finditer(r"^\s*(\d+-\d+s)\b", text, re.M))
    lines = {}
    for i, match in enumerate(starts):
        label = match.group(1) or match.group(2)
        chunk = text[match.start():starts[i+1].start() if i+1 < len(starts) else len(text)]
        fields = board._marker_blocks(chunk)
        if "line_raw" not in fields and not fields.get("shot"):
            fields = board._inline_fields(chunk)
        lines.setdefault(label, board._split_tone(fields.get("line_raw", ""))[1])
    for seg in segments:
        seg["line"] = lines.get(seg["label"], "")
    return segments


def _manifest(key, text, product, script, shots):
    plan = board.complete_plan(board.parse_edit_plan(text), script)
    # 按时间标签而非列表位置合并，避免残缺、重复或乱序的方案挤走其他段。
    edits = {s["time"]: s for s in reversed(plan["segments"])}
    spoken = {s["label"]: s for s in script}
    timeline = []
    for i, (a, b) in enumerate(zip(BOUNDS, BOUNDS[1:]), 1):
        label = f"{a}-{b}s"
        edit, final = edits.get(label, {}), spoken.get(label, {})
        timeline.append({
            "time": label, "start": a * US, "duration": (b-a) * US,
            "no": f"镜头{i}", "scene": edit.get("scene") or final.get("shot") or "画面待补",
            "overlay": edit.get("overlay") or final.get("overlay", ""),
            "sound": edit.get("sound") or final.get("sound", ""), "line": final.get("line", ""),
        })
    data = {k: plan[k] for k in ("title", "position", "material_rows", "material_note",
                                 "jianying", "export", "fallbacks")}
    data.update(plan=key, primary=product, segments=timeline, shots=shots,
                frames=[{k: v for k, v in frame.items() if k != "body_md"} for frame in plan["frames"][:2]],
                missing_lines=[s["time"] for s in timeline if not s["line"]],
                canvas_config=CANVAS, fps=30, duration=BOUNDS[-1] * US, time_unit="us")
    return data


def _draft(data, created_us):
    namespace = uuid.uuid5(uuid.NAMESPACE_URL, "jianying-pack:" + _json(data))
    def uid(name):
        return str(uuid.uuid5(namespace, name)).upper()

    draft_id = str(namespace).upper()
    name = f"剪映方案{data['plan']}-{draft_id[:8]}"
    meta = {"draft_id": draft_id, "draft_name": name, "tm_draft_create": created_us,
            "tm_draft_modified": created_us, "tm_duration": data["duration"],
            "canvas_config": CANVAS, "fps": data["fps"]}
    materials = {"videos": [], "texts": [], "audios": []}
    tracks = []
    for kind, field, title in (("video", "scene", "主视频占位 / 镜号"), ("text", "line", "口播字幕"),
                               ("text", "overlay", "花字贴纸"), ("audio", "sound", "BGM / 音效标记")):
        clips = []
        for seg in data["segments"]:
            ref = field + ":" + seg["time"]
            mid, value = uid(ref), seg[field]
            if kind == "text":
                material = {"id": mid, "type": "text", "content": _json({"text": value, "styles": []})}
            else:
                hint = f"{seg['no']}｜{value}"
                material = {"id": mid, "type": "video" if kind == "video" else "music",
                            "name": hint, "material_name": hint, "path": "", "duration": seg["duration"]}
            materials[kind + "s"].append(material)
            clips.append({"id": uid("clip:" + ref), "material_id": mid,
                          "target_timerange": {"start": seg["start"], "duration": seg["duration"]},
                          "source_timerange": None if kind == "text" else {"start": 0, "duration": seg["duration"]}})
        tracks.append({"id": uid(field), "type": kind, "name": title, "segments": clips})
    content = {"id": draft_id, "name": name, "duration": data["duration"], "fps": data["fps"],
               "canvas_config": CANVAS, "materials": materials, "tracks": tracks}
    return content, meta


def _srt(segments):
    def stamp(us):
        return f"00:00:{us // US:02d},000"
    cues = []
    for s in segments:
        if s["line"]:
            times = f"{stamp(s['start'])} --> {stamp(s['start'] + s['duration'])}"
            line = "\n".join(x for x in s["line"].splitlines() if x.strip())
            cues.append(f"{len(cues)+1}\n{times}\n{line}\n")
    return "\n".join(cues)


def _readme(data):
    def cell(value):
        return " ".join(str(value).splitlines()).replace("|", r"\|")
    rows = [f"# 方案 {data['plan']}｜剪映交接", "",
            "1. 解压本方案，备份已有工程。草稿 JSON 是占位骨架，不含媒体或字体。",
            "2. 客户端不识别草稿时，新建 1080×1920、30fps、58 秒项目，按 timeline_manifest.json 铺轨。",
            "3. 替换主视频，导入 UTF-8 subtitles.srt（已有字幕时勿重复导入），依次核对花字和授权音乐/音效。",
            "", "## 拍摄清单"]
    shots = data["shots"] or data["segments"]
    for shot in shots[:10]:
        rows.append("- [ ] " + " · ".join(cell(shot.get(k)) for k in ("no", "time", "scene", "action") if shot.get(k)))
    rows.extend(["", "## 素材替换表（完整明细见清单 JSON）", "", "| 编号 | 替换内容 | 复用 |", "|---|---|---|"])
    for row in data["material_rows"][:10]:
        rows.append("| " + " | ".join(cell(row.get(k, "")) for k in ("no", "use", "note")) + " |")
    rows.extend(["", "## 发布前复核", f"商品价格：{data['primary']['price']}。不得推算到手价，发布前核对商品页、活动、库存与授权。",
                 "口播以终检原文为准，不自行补词或添加功效承诺。核对两个转化帧与导出规格。"])
    if data["fallbacks"]:
        rows.append("\n结构化兜底，须人工复核：" + "、".join(data["fallbacks"]))
    if data["missing_lines"]:
        rows.append("\n缺少终稿台词，未写入字幕，补齐并终检前勿发布：" + "、".join(data["missing_lines"]))
    return "\n".join(rows) + "\n"


def _created_us(value):
    # SQLite 的无时区时间按 UTC 解读。旧记录无时间时用 0 表示未知，不取打包时钟。
    try:
        dt = datetime.fromisoformat(_text(value))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        delta = dt - datetime(1970, 1, 1, tzinfo=timezone.utc)
        return (delta.days * 86400 + delta.seconds) * US + delta.microseconds
    except (ValueError, OverflowError):
        return 0


def build_jianying_zip(result: dict, plan: Plan = "A", *, created_at: str = "") -> bytes:
    """同一结果、方案和运行创建时间重复导出得到相同字节。"""
    if plan not in (*PLANS, "all"):
        raise ValueError("plan must be A, B, C or all")
    result = _dict(result)
    outputs, product = _dict(result.get("outputs")), _product(result)
    script = _script(_text(outputs.get("script_final")))
    guide = board.parse_shooting(_text(outputs.get("shooting_guide")), script)
    shots = [{k: s.get(k, "") for k in ("no", "time", "scene", "action", "fallback")} for s in guide["shots"]]
    created_us = _created_us(created_at or result.get("created_at"))
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for key in PLANS if plan == "all" else (plan,):
            data = _manifest(key, _text(outputs.get("edit_list_" + key)), product, script, shots)
            content, meta = _draft(data, created_us)
            files = {"draft_content.json": _json(content), "draft_meta_info.json": _json(meta),
                     "subtitles.srt": _srt(data["segments"]), "timeline_manifest.json": _json(data),
                     "README.md": _readme(data)}
            for name, body in files.items():
                # ZipInfo 默认固定时间，目录名只来自枚举，不拼接商品名或用户路径。
                entry = zipfile.ZipInfo(f"{key}/{name}")
                entry.create_system = 0
                archive.writestr(entry, body.encode("utf-8"), compress_type=zipfile.ZIP_DEFLATED)
    return buffer.getvalue()
