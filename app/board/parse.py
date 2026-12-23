# -*- coding: utf-8 -*-
"""模型正文的展示性解析：只拆结构，不碰数值。

历史 Bug（2026-12-05 集中修复）：
1. `parse_script` 用 `_field("画面")` 模糊匹配，会把 `【画面与景别】` 切成
   残留的「与景别】」；`花字` 与 `音效` 各自截取又拼接，导致「花字与音效」
   重复输出。→ 改为按 `【标记】` 做结构化抽取。
2. `parse_breakdown` 用 `re.split("【...】")` 全文切分，商品名里的
   `【经典洁面】` 被切成孤立小标题。→ 只认「独立成行的【标题】」。
3. 拍摄分镜、剪辑方案、一品三版都是 Markdown，旧模板直接塞进 `<p>`
   导致 `##`、`|---|`、`**` 泄漏。→ 统一走 `md.py` 结构化渲染。

原则：解析不到就原样兜底（走 Markdown 渲染），绝不丢内容、绝不编造。
数值（价格/佣金）不在此处理，由 render.py 直接取 Product 对象。
"""
import ast
import re
import unicodedata
from difflib import SequenceMatcher

from app.board import md as MD
from app.workflow.validate import SEGMENT_LABELS

_AUDIO_NOTE_RE = re.compile(
    r"(?:【\s*(?:音效|配乐|BGM)(?:说明)?\s*】|(?:音效|配乐|BGM)(?:说明)?\s*[:：])[^；;。！？!?\n【]*",
    re.I,
)


def strip_audio_notes(value: object) -> str:
    return _AUDIO_NOTE_RE.sub("", str(value or "")).strip(" \t\r\n；;，,")


def assign_material_times(rows: list[dict], shots: list[dict], script: list[dict], plans: list[dict]) -> None:
    """为拍摄素材清单匹配 5 段口播时间归属，供剪映 Pro 结构化工程包对齐镜头。"""
    if not rows:
        return
    seg_pat = re.compile(r"\b(\d{1,2}-\d{1,2}s)\b")
    for idx, row in enumerate(rows):
        if not isinstance(row, dict):
            continue
        blob = " ".join(str(row.get(k) or "") for k in ("time", "content", "tpl", "use"))
        found = [t for t in SEGMENT_LABELS if t in blob]
        if not found:
            found = [m.group(1) for m in seg_pat.finditer(blob) if m.group(1) in SEGMENT_LABELS]
        if not found and idx < len(SEGMENT_LABELS):
            found = [SEGMENT_LABELS[idx]]
        row["segments"] = found

SEG_TITLES = {
    "0-3s": "钩子",
    "3-15s": "痛点共鸣",
    "15-35s": "产品展示+效果对比",
    "35-50s": "卖点深化",
    "50-58s": "引导转化",
}
_SEG_ORDER = {lb: i for i, lb in enumerate(SEGMENT_LABELS)}

# 段落标记：口播脚本与一品三版共用同一套括号字段
_LABEL_KEYS = {
    "时间段": "time",
    "画面与景别": "shot",
    "画面": "shot",
    "景别": "shot",
    "花字与音效": "overlay_raw",
    "花字": "overlay_raw",
    "纯口播台词": "line_raw",
    "口播台词": "line_raw",
    "口播": "line_raw",
    "台词": "line_raw",
    "音效": "sound",
    "语气": "tone_raw",
}


def paragraphs(text: str) -> list[str]:
    if not text:
        return []
    parts = [p.strip() for p in re.split(r"\n+", text.strip())]
    return [p for p in parts if p]


# ---------------------------------------------------------------- 口播脚本
def _marker_blocks(chunk: str) -> dict:
    """把一段文本按【已知字段标记】拆成字段字典。

    只认 `_LABEL_KEYS` 里的标记名：商品名自带的 `【经典洁面】`
    （如「这支 freeplus/芙丽芳丝【经典洁面】…」）不是字段标记，
    否则口播台词会在品名处被硬切断，只剩「这支 freeplus/芙丽芳丝」。
    """
    blocks: dict[str, str] = {}
    matches = [
        m for m in re.finditer(r"【([^】\n]{1,12})】", chunk)
        if m.group(1).strip() in _LABEL_KEYS
    ]
    for idx, m in enumerate(matches):
        name = m.group(1).strip()
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(chunk)
        content = chunk[m.end():end].strip()
        key = _LABEL_KEYS.get(name)
        if key and key not in blocks:
            blocks[key] = content
    return blocks


_INLINE_KEY_RE = re.compile(
    r"(时间段|时间|景别与机位|画面与景别|画面处理|花字与音效|花字标注|屏幕花字"
    r"|画面|景别|花字|纯口播台词|口播台词|台词|口播|音效\s*BGM|音效|BGM)"
    r"\s*[：:]"
)


def _inline_fields(body: str) -> dict:
    """解析「时间段：0-3s，画面：泛红特写，花字：…，口播：…」这类紧凑单行写法。

    样例数据与部分模型输出是这种一行到底的格式（不含 `【画面与景别】`
    这类独占标记）。取值必须到下一个「键：」为止，否则「花字：到手价：129元」
    这种值里带冒号的内容会被截断。
    """
    text = re.sub(r"^【[^】\n]{1,12}】\s*", "", (body or "").strip())
    marks = list(_INLINE_KEY_RE.finditer(text))
    if not marks:
        return {}
    out: dict[str, str] = {}
    for i, m in enumerate(marks):
        end = marks[i + 1].start() if i + 1 < len(marks) else len(text)
        val = text[m.end():end].strip(" \t，,；;。\n")
        key = _LABEL_KEYS.get(re.sub(r"\s*BGM", "", m.group(1)).strip())
        if not key:
            if m.group(1).startswith("画面") or m.group(1).startswith("景别"):
                key = "shot"
            elif m.group(1).startswith("花字"):
                key = "overlay_raw"
            elif m.group(1).startswith(("口播", "台词", "纯口播")):
                key = "line_raw"
            elif m.group(1).startswith("音效") or m.group(1) == "BGM":
                key = "sound"
        if key and val and key not in out:
            out[key] = val
    return out


def _split_tone(text: str) -> tuple[str, str]:
    """拆出「（悬念）台词」里的语气标签。

    只认句首括号，且长度 ≤6（避免把「（我自己用下来觉得）」这种
    正文括号误当成语气）。
    """
    t = (text or "").strip()
    m = re.match(r"^[（(]([^（()）]{1,6})[）)]\s*(.+)$", t, re.S)
    if m:
        return m.group(1).strip(), m.group(2).strip()
    return "", t


def _split_overlay(raw: str, sound_extra: str = "") -> dict:
    """把「花字…；音效：…」拆成花字与音效两栏，去重不重复输出。"""
    raw = (raw or "").strip()
    sound = (sound_extra or "").strip()
    overlay = raw
    # 「花字"x"（语气）；音效：y」「花字：x｜音效：y」等写法
    m = re.search(r"[；;|｜]\s*音效[：:]\s*(.+)$", raw)
    if m:
        overlay = raw[: m.start()].strip()
        if not sound:
            sound = m.group(1).strip()
    m2 = re.match(r"^音效[：:]\s*(.+)$", overlay)
    if m2 and not sound:
        sound, overlay = m2.group(1).strip(), ""
    overlay = re.sub(r"^花字[：:]\s*", "", overlay).strip()
    overlay = overlay.rstrip("；;|｜ ").strip()
    sound = re.sub(r"^音效[：:]\s*", "", sound).strip()
    return {"overlay": overlay, "sound": sound}


def _segment_head(chunk: str, label: str) -> tuple[str, str]:
    """取段标题：`【0-3s】钩子` 或 `【时间段】0-3s` 之后的短标题。"""
    head = chunk
    # 注意：只能用 [ \t]*，用 \s* 会把换行吃掉，
    # 导致下一行【画面与景别】的内容被误当成段标题。
    head = re.sub(r"^【[^】]*】[ \t]*", "", head)
    head = re.sub(r"^" + re.escape(label) + r"[ \t]*", "", head)
    head = re.sub(r"^【[^】]*】[ \t]*", "", head)
    line = head.split("\n", 1)[0].strip(" ：:、，,。")
    line = re.sub(r"^(时间段|段\d+)[：:]", "", line).strip()
    # 紧凑单行格式里，段标题位置其实紧跟「画面：… 口播：…」这类字段，
    # 不能把整串字段名当段标题（否则卡片标题变成「0-3s，画面：泛红特写…」）。
    if re.match(r"^(时间段|时间|景别|画面|花字|口播|台词|音效|BGM)[：:]", line):
        return SEG_TITLES.get(label, ""), ""
    # 「0-3s，画面：泛红特写，花字：…」——段标题位置其实是字段串本身，
    # 只要行内出现「画面：/口播：/花字：」就说明这里没有真标题。
    if re.search(r"(景别|画面|花字|口播|台词|音效)\s*[：:]", line):
        return SEG_TITLES.get(label, ""), ""
    if not line or line == label or re.fullmatch(r"\d+-\d+s", line):
        return SEG_TITLES.get(label, ""), ""
    return line, head.split("\n", 1)[1] if "\n" in head else ""


def parse_script(text: str) -> list[dict]:
    """口播脚本 → 5 段结构：[{label, title, shot, overlay, sound, line, tone}]。

    兼容两种格式：
    - `【时间段】0-3s` + `【画面与景别】…【花字与音效】…【纯口播台词】…`（当前模板）
    - `【0-3s】钩子` + 同名字段（一品三版）
    """
    if not text:
        return []
    # 段起点：`【时间段】0-3s`（当前模板）或 `【0-3s】`（一品三版）
    starts = []
    for m in re.finditer(r"【(?:时间段|时间)】\s*(\d+-\d+s)|【\s*(\d+-\d+s)[^】]{0,12}】", text):
        label = m.group(1) or m.group(2)
        if label not in [s[0] for s in starts]:
            starts.append((label, m.start()))
    # 允许 `0-3s` 只出现在行首（无括号）的写法
    if not starts:
        for m in re.finditer(r"^\s*(\d+-\d+s)\b", text, re.M):
            label = m.group(1)
            if label not in [s[0] for s in starts]:
                starts.append((label, m.start()))
    if not starts:
        return []
    starts.sort(key=lambda x: x[1])

    out = []
    for idx, (label, pos) in enumerate(starts):
        end = starts[idx + 1][1] if idx + 1 < len(starts) else len(text)
        chunk = text[pos:end]
        fields = _marker_blocks(chunk)
        # 紧凑单行写法（样例/部分模型）：一段时间段里没有独占【标记】，
        # 而是「时间段：0-3s，画面：…，花字：…，口播：…」，补一次行内解析。
        if not fields.get("line_raw") and not fields.get("shot"):
            inline = _inline_fields(chunk)
            for k, v in inline.items():
                fields.setdefault(k, v)
        title, _rest = _segment_head(chunk, label)
        tone, line = _split_tone(fields.get("line_raw", ""))
        # 独立【语气】字段（一品三版）：语气标签常带表演提示，
        # 不能混进纯口播台词，否则两版会被判“台词雷同”。
        tone_raw = (fields.get("tone_raw") or "").strip()
        if tone_raw:
            tm = re.match(r"^[（(]([^（()）]{1,6})[）)]", tone_raw)
            tone = tm.group(1).strip() if tm else tone_raw
        if not line:
            # 无标记兜底：去掉所有字段标记与标签后的剩余文本
            rest = re.sub(r"【[^】]*】", "", chunk)
            rest = re.sub(r"\d+-\d+s", "", rest)
            line = re.sub(r"\s+", " ", rest).strip(" ：:、，,。")
            tone, line = _split_tone(line)
        ov = _split_overlay(fields.get("overlay_raw", ""), fields.get("sound", ""))
        overlay = ov["overlay"]
        # 一品三版里花字栏常写成「钩子｜不叠加快闪字幕」，去掉与段标题重复的前缀
        if title and overlay.startswith(title):
            overlay = re.sub(r"^" + re.escape(title) + r"[｜|、,，\s]*", "", overlay).strip()
        out.append({
            "label": label,
            "title": title or SEG_TITLES.get(label, ""),
            "shot": fields.get("shot", "").strip(),
            "overlay": overlay,
            "sound": ov["sound"],
            "line": line,
            "tone": tone,
        })
    out.sort(key=lambda s: _SEG_ORDER.get(s["label"], 99))
    return out


def parse_variant(text: str) -> dict:
    """一品三版：{meta(list[str]), segments(list[dict])}。"""
    if not text:
        return {"meta": [], "segments": []}
    body_start = text.find("【")
    head = text[:body_start] if body_start > 0 else ""
    meta_lines = [x.strip() for x in head.split("\n") if x.strip()]
    segs = parse_script(text[body_start:] if body_start >= 0 else text)
    return {"meta": meta_lines, "segments": segs}


# ---------------------------------------------------------------- 拆解
_SAMPLE_MARK = re.compile(r"样本做法(?:[（(][^）)\n]{0,40}[）)])?\s*[：:]\s*")
# 迁移段标题有三种写法：
#   迁移到本品：…
#   应用到<长品名>的做法：…
#   应用到<长品名>的做法（0-58s五段基线）：
# 旧正则只认「…的做法：」，括号说明一出就匹配失败，导致右栏整块“未提供”。
_APPLY_MARK = re.compile(
    r"(?:应用|迁移)[^\n]{0,220}?的做法(?:[（(][^）)\n]{0,40}[）)])?\s*[：:]"
    r"|(?:应用|迁移)到[^\n：:]{0,220}[：:]"
)


def parse_breakdown(text: str) -> list[dict]:
    """爆款拆解 → [{title, sample, apply, raw}]。

    只把**独立成行的**`【标题】`当作小节（商品名里的 `【经典洁面】`
    在行内，不会被切开）；每小节再按「样本做法 / 应用到本品的做法」
    拆成左右两栏。
    """
    if not text:
        return []
    sections: list[dict] = []
    cur = {"title": "", "lines": []}
    for line in str(text).replace("\r\n", "\n").split("\n"):
        # 只认「行首」的【标题】：这样 `【黄金前3秒钩子】泛红特写` 能成节，
        # 而商品名行内的 `freeplus/芙丽芳丝【经典洁面】芙丽芳丝…` 不会被切断。
        m = re.match(r"\s*【([^】]{2,24})】\s*(.*)$", line)
        if m:
            if cur["lines"] or cur["title"]:
                sections.append(cur)
            rest_line = m.group(2).strip()
            cur = {"title": m.group(1).strip(), "lines": [rest_line] if rest_line else []}
        else:
            cur["lines"].append(line)
    if cur["lines"] or cur["title"]:
        sections.append(cur)
    sections = [s for s in sections if s["title"] or any(x.strip() for x in s["lines"])]

    out = []
    for s in sections:
        body = "\n".join(s["lines"]).strip()
        sample, apply = "", ""
        ms = _SAMPLE_MARK.search(body)
        if ms:
            rest = body[ms.end():]
            ma = _APPLY_MARK.search(rest)
            if ma:
                sample = rest[: ma.start()].strip()
                apply = rest[ma.end():].strip()
            else:
                sample = rest.strip()
        else:
            ma = _APPLY_MARK.search(body)
            if ma:
                sample = body[: ma.start()].strip()
                apply = body[ma.end():].strip()
            else:
                apply = body
        # 段首残留的「样本做法（…）：」已经在切分时吃掉，这里只清空白
        sample = sample.strip(" ：:—\n")
        apply = apply.strip(" ：:—\n")
        out.append({
            "title": s["title"] or "对标拆解",
            "sample": sample,
            "apply": apply,
            "raw": body,
        })
    if not out:
        out = [{"title": "对标拆解", "sample": "", "apply": str(text).strip(), "raw": str(text).strip()}]
    return out


# ---------------------------------------------------------------- 拍摄
def _strip_md(text: str) -> str:
    """去掉加粗/行内代码等标记，用于纯文本单元格（表格里不再二次渲染）。"""
    t = re.sub(r"\*\*(.+?)\*\*", r"\1", str(text or ""))
    t = re.sub(r"`([^`]*)`", r"\1", t)
    return t.strip()


def _kv_of_line(line: str) -> dict | None:
    clean = re.sub(r"^[-*]\s+", "", line.strip())
    clean = _strip_md(clean)
    m = re.match(r"^([^：:]{1,14})[：:]\s*(.*)$", clean)
    if not m:
        return None
    return {"k": m.group(1).strip(), "v": m.group(2).strip()}


def parse_shooting(text: str, script_segments: list[dict] | None = None) -> dict:
    """拍摄指导 → 结构化 5 个子块（核心四要点/素材表/必拍镜头/逐镜表/准备清单）。

    模型实际会写两种格式：
    1. 规范 Markdown：`## 拍摄核心四要点` + 表格 + `### 镜头1`；
    2. 紧凑独占标记：`【拍摄核心四要点】` + `1. 光线：…` + `① …` + `- 镜号：镜头1`。
    旧实现只认第 1 种，第 2 种会退化成“只有逐镜表”。现在先 normalize 成
    标题再切段，两种写法都能完整还原 5 个子块。
    """
    result = {
        "intro": [],
        "points": [],
        "material_rows": [],
        "material_note": "",
        "must_shoot": [],
        "lock_vars": [],
        "red_line": "",
        "shots": [],
        "prep": [],
        "raw": text or "",
    }
    if not text:
        return result

    secs = MD.sections(MD.normalize_headings(text), level=2)
    pre_lines = []
    for sec in secs:
        title = sec["title"]
        body = sec["body"]
        if not title:
            pre_lines = [x.strip() for x in body.split("\n") if x.strip()]
            continue

        if "核心四要点" in title or "四要点" in title:
            for item in MD.bullets(body):
                clean = _strip_md(item)
                m = re.match(r"^([^：:]{1,8})[：:]\s*(.+)$", clean)
                if m:
                    result["points"].append({"k": m.group(1).strip(), "v": m.group(2).strip()})
                else:
                    result["points"].append({"k": f"要点{len(result['points']) + 1}", "v": clean})
        elif "素材" in title and ("核对" in title or "需求" in title or "公约数" in title):
            rows = _material_rows(body)
            result["material_rows"].extend(rows)
            if rows:
                result["material_note"] = _material_note(body)
            else:
                result["material_note"] = re.sub(r"\s+", " ", body).strip(" ：:—\n")
        elif "必拍" in title:
            result["must_shoot"].extend(_must_shoot(body))
            result["lock_vars"].extend(_lock_vars(body))
            if not result["red_line"]:
                result["red_line"] = _red_line(body)
        elif any(k in title for k in ("分镜", "逐镜")) or ("镜头" in title and ("执行" in title or "表" in title)):
            result["shots"].extend(_shots_from_body(body))
        elif "准备清单" in title:
            result["prep"] = _prep_groups(body)

    result["intro"] = pre_lines
    # 紧凑原文兜底：样例数据/部分模型直接写成一行行的
    # 「拍摄核心四要点：A、B、C」「拍前准备清单：…」「镜头1 0-3s …」，
    # 没有 ## 小节。缺哪块补哪块，绝不因为格式不同就整块空白。
    _compact_fallback(text, result)
    # 逐镜表按脚本五段补齐缺口（明确标注 fallback，不伪装成原文）
    if script_segments:
        covered = {s.get("time") for s in result["shots"] if s.get("time")}
        for i, seg in enumerate(script_segments, 1):
            if seg["label"] in covered:
                continue
            shot_text = (seg.get("shot") or "").strip()
            title_text = (seg.get("title") or SEG_TITLES.get(seg["label"], "核心片段")).strip()
            result["shots"].append({
                "no": f"镜头{i}",
                "time": seg["label"],
                "scene": shot_text or "中近景 · 固定机位",
                "action": shot_text or f"围绕「{title_text}」完成产品与人物实拍动作展示",
                "tpl": "A、B、C",
                "line": seg.get("line", ""),
                "pit": "保持原相机自然光稳定对焦，避免遮挡主体或叠加违规夸大花字",
                "fallback": True,
            })
    result["shots"].sort(key=lambda s: _SEG_ORDER.get(s.get("time", ""), 99))
    return result


# ---------------------------------------------------------------- 05 子块解析
_MATERIAL_ROW = re.compile(r"^(?:素材|S|s)\s*([0-9０-９A-Ga-g]{1,2})\s*[：:、.\-]?\s*(.+)$")
_TPL_IN_TEXT = re.compile(r"服务模板\s*[：:]?\s*([A-Ca-cＡ-Ｃ][A-Ca-cＡ-Ｃ、,，/／\s]*)")
_LOCK_KEYS = {"机位", "焦距", "光线", "白平衡", "镜头高度", "人物位置",
              "妆前状态", "拍摄时间"}


def _material_rows(body: str) -> list[dict]:
    """三套模板素材核对表：兼容 3/4/5 列 Markdown 表格或 `- 素材N / S1 内容：服务模板A/B/C` 列表。"""
    rows: list[dict] = []
    tb = MD.first_table(body)
    if tb:
        headers = [_strip_md(h) for h in (tb.get("headers") or [])]
        idx_no = next((i for i, h in enumerate(headers) if any(k in h for k in ("编号", "序号", "素材"))), 0)
        idx_content = next((i for i, h in enumerate(headers) if any(k in h for k in ("画面", "内容", "镜头", "描述")) and i != idx_no), 1)
        idx_time = next((i for i, h in enumerate(headers) if any(k in h for k in ("时间", "片段", "时段"))), None)
        idx_req = next((i for i, h in enumerate(headers) if any(k in h for k in ("要求", "要点", "标准", "避坑"))), None)
        idx_tpl = next((i for i, h in enumerate(headers) if any(k in h for k in ("模板", "复用", "共用", "专用"))), None)
        for raw_row in tb["rows"]:
            def _cell(idx: int | None, default_idx: int | None = None) -> str:
                pos = idx if idx is not None else default_idx
                if pos is None or pos >= len(raw_row):
                    return ""
                return _strip_md(raw_row[pos]).strip()

            no_val = _cell(idx_no, 0)
            content_val = _cell(idx_content, 1)
            time_val = _cell(idx_time)
            req_val = _cell(idx_req)
            tpl_val = _cell(idx_tpl, 2 if len(raw_row) >= 3 and idx_time != 2 else None)
            if not tpl_val and time_val and re.search(r"[ABCabc]", time_val):
                tpl_val = time_val
            if not no_val and not content_val:
                continue
            entry = {"no": no_val, "content": content_val, "tpl": tpl_val}
            if time_val:
                entry["timecode_raw"] = time_val
            if req_val:
                entry["requirement_raw"] = req_val
            rows.append(entry)
        return rows
    for item in MD.bullets(body):
        m = _MATERIAL_ROW.match(_strip_md(item))
        if not m:
            continue
        raw_prefix = _strip_md(item).lstrip()
        no = f"S{m.group(1)}" if raw_prefix[:1].upper() == "S" else f"素材{m.group(1)}"
        rest = m.group(2).strip()
        tpl = ""
        tm = _TPL_IN_TEXT.search(rest)
        if tm:
            tpl = "、".join(sorted({c.upper() for c in re.findall(r"[A-Ca-c]", tm.group(1))}))
            rest = rest[: tm.start()].strip(" ，,；;。：:→▶")
            rows.append({"no": no, "content": rest, "tpl": tpl})
        else:
            rows.append({"no": no, "content": rest.strip(" ：:"), "tpl": ""})
    return rows


def _material_note(body: str) -> str:
    """素材表下方/列表尾部的结论句（如“五段素材三套模板完全共用”）。"""
    lines = []
    for line in body.split("\n"):
        s = line.strip()
        if not s or s in ("---", "***", "___") or _is_table_rule(s):
            continue
        if s.startswith("|") or _is_table_rule(s):
            continue
        lines.append(_strip_md(re.sub(r"^[-*]\s+", "", s)))
    return re.sub(r"\s+", " ", " ".join(lines)).strip(" ：:—\n")


def _is_table_rule(line: str) -> bool:
    s = line.strip()
    return bool(s.startswith("|")) and bool(re.fullmatch(r"\|[\s:\-|]+\|?", s))


def _split_tagged(body: str) -> list[tuple[str, str]]:
    """按行首 `① ② ③`（或 `1.`）切分必拍镜头块。"""
    marks = list(re.finditer(r"(?m)^\s*([①②③④⑤⑥⑦⑧⑨])\s*", body))
    out = []
    if marks:
        for i, m in enumerate(marks):
            end = marks[i + 1].start() if i + 1 < len(marks) else len(body)
            out.append((m.group(1), body[m.end():end].strip()))
        return out
    for m in re.finditer(r"(?m)^\s*(\d+)[.、)]\s*(.+)$", body):
        out.append((m.group(1), m.group(2).strip()))
    return out


def _must_shoot(body: str) -> list[dict]:
    """3 个 P0 必拍镜头：名称 + 描述 + 覆盖位置。

    两种写法都要吃：`### ① 质地特写` 子标题，或正文里的 `① 质地特写：…`。
    """
    items = []
    subs = MD.subsections(body, level=3)
    if subs:
        for sub in subs:
            name = re.sub(r"^[①②③④⑤⑥⑦⑧⑨]\s*", "", sub["title"]).strip()
            desc, cover = [], ""
            for line in sub["body"].split("\n"):
                s = line.strip()
                plain = _strip_md(re.sub(r"^[-*]\s+", "", s))
                if not plain or plain in ("---", "***", "___"):
                    continue
                if re.match(r"^(?:8\s*变量锁定表|8\s*变量锁定核查表)", plain):
                    continue
                if "覆盖位置" in plain:
                    cover = re.sub(r"^.*?覆盖位置[：:]\s*", "", plain)
                    continue
                if ("不得" in plain or "禁止" in plain) and len(plain) >= 8:
                    continue
                desc.append(plain)
            items.append({
                "name": name or f"必拍镜头{len(items) + 1}",
                "desc": desc, "cover": _strip_md(cover), "body_md": sub["body"],
            })
        return items
    for tag, chunk in _split_tagged(body):
        lines = [x for x in chunk.split("\n") if x.strip()]
        if not lines:
            continue
        head = _strip_md(re.sub(r"^[-*]\s+", "", lines[0]))
        name, sep, rest = head.partition("：")
        if not sep:
            name, rest = head, ""
        name = re.sub(r"^[①②③④⑤⑥⑦⑧⑨]\s*", "", name).strip()
        desc: list[str] = []
        if rest.strip():
            desc.append(rest.strip())
        for line in lines[1:]:
            s = line.strip()
            plain = _strip_md(re.sub(r"^[-*]\s+", "", s))
            if not plain or plain in ("---", "***", "___"):
                continue
            # 红线句由 red_line 单独渲染，不在镜头描述里重复一遍
            if ("不得" in plain or "禁止" in plain) and len(plain) >= 8:
                continue
            if re.match(r"^[-*]\s+", s):
                kv = _kv_of_line(s)
                if kv and ("覆盖位置" in kv["k"] or "覆盖" in kv["k"]):
                    continue
                # 8 变量锁定项由 lock_vars 单独渲染，不再混进镜头描述
                if kv and kv["k"] in _LOCK_KEYS:
                    continue
                desc.append(_strip_md(re.sub(r"^[-*]\s+", "", s)))
            else:
                desc.append(_strip_md(s))
        cover = ""
        for line in chunk.split("\n"):
            kv = _kv_of_line(line)
            if kv and "覆盖位置" in kv["k"]:
                cover = kv["v"]
        items.append({
            "name": name or f"必拍镜头{len(items) + 1}",
            "desc": [x for x in desc if x],
            "cover": _strip_md(cover),
            "body_md": chunk,
        })
    return items


def _lock_vars(body: str) -> list[dict]:
    """8 变量锁定表：Markdown 表格或 `- 机位：…` 列表，只收白名单键。"""
    rows: list[dict] = []
    tb = MD.first_table(body)
    if tb:
        for row in tb["rows"]:
            row = (row + ["", ""])[:2]
            rows.append({"name": row[0], "value": row[1]})
        if rows:
            return rows
    for item in MD.bullets(body):
        kv = _kv_of_line(item)
        if kv and kv["k"] in _LOCK_KEYS:
            rows.append({"name": kv["k"], "value": kv["v"]})
    return rows


def _red_line(body: str) -> str:
    for line in body.split("\n"):
        s = _strip_md(re.sub(r"^[-*]\s+", "", line.strip()))
        if not s or s in ("---", "***", "___") or _is_table_rule(s):
            continue
        if re.match(r"^(?:8\s*变量锁定表|8\s*变量锁定核查表)", s):
            continue
        if ("不得" in s or "禁止" in s) and len(s) >= 8:
            return s
    return ""


def _shots_from_table(tb: dict) -> list[dict]:
    """从 Markdown 管道表格解析逐镜拍摄执行表（兼容 6 列或 7 列写法）。"""
    headers = [_strip_md(h) for h in (tb.get("headers") or [])]
    if not headers:
        return []
    joined_h = " ".join(headers)
    if not ("镜号" in joined_h or ("时间" in joined_h and any(k in joined_h for k in ("景别", "动作", "画面", "口播")))):
        return []

    def _find_col(*keywords: str, exclude: set[int] | None = None) -> int | None:
        ex = exclude or set()
        for idx, h in enumerate(headers):
            if idx in ex:
                continue
            if any(k in h for k in keywords):
                return idx
        return None

    used: set[int] = set()
    c_no = _find_col("镜号", "序号", "编号")
    if c_no is not None:
        used.add(c_no)
    c_time = _find_col("时间", "时段", "时长", "秒", exclude=used)
    if c_time is not None:
        used.add(c_time)
    c_scene = _find_col("景别", "机位", exclude=used)
    if c_scene is not None:
        used.add(c_scene)
    c_action = _find_col("动作", "画面", "内容", "视觉", exclude=used)
    if c_action is not None:
        used.add(c_action)
    c_tpl = _find_col("模板", "复用", exclude=used)
    if c_tpl is not None:
        used.add(c_tpl)
    c_line = _find_col("口播", "台词", "文案", exclude=used)
    if c_line is not None:
        used.add(c_line)
    c_pit = _find_col("避坑", "注意", "禁忌", "提示", "要求", exclude=used)

    out: list[dict] = []
    for idx_row, raw_row in enumerate(tb.get("rows") or [], 1):
        def _val(col: int | None) -> str:
            if col is None or col >= len(raw_row):
                return ""
            v = _strip_md(raw_row[col]).strip()
            return "" if v in ("—", "-", "无") else v

        no_raw = _val(c_no) or str(idx_row)
        if re.fullmatch(r"\d+", no_raw):
            no_raw = f"镜头{no_raw}"
        time_raw = _val(c_time)
        tm = re.search(r"(\d+)\s*[-~～至]\s*(\d+)\s*[sS秒]?", time_raw)
        time_norm = f"{tm.group(1)}-{tm.group(2)}s" if tm else time_raw
        scene_val = _val(c_scene)
        action_val = _val(c_action)
        tpl_val = _val(c_tpl)
        line_val = _val(c_line)
        pit_val = _val(c_pit)
        if not any((time_norm, scene_val, action_val, line_val)):
            continue
        out.append({
            "no": no_raw,
            "time": time_norm,
            "scene": scene_val,
            "action": action_val or scene_val,
            "tpl": tpl_val or "A、B、C",
            "line": line_val,
            "pit": pit_val,
        })
    return out


def _shots_from_body(body: str) -> list[dict]:
    """逐镜执行表：兼容 Markdown 管道表格，以及行首「镜号：镜头N」/「镜头N」分块列表。"""
    for tb in MD.all_tables(body):
        parsed_tb = _shots_from_table(tb)
        if parsed_tb:
            return parsed_tb
    shots = []
    marks = list(re.finditer(
        r"(?m)^\s*(?:[-*]\s*)?(?:镜号\s*[：:]\s*)?镜头\s*([0-9０-９]{1,2})\b", body
    ))
    for i, m in enumerate(marks):
        end = marks[i + 1].start() if i + 1 < len(marks) else len(body)
        chunk = body[m.start():end]
        fields: dict[str, str] = {}
        for line in chunk.split("\n"):
            kv = _kv_of_line(line)
            if kv:
                fields[kv["k"]] = kv["v"]
        time_m = re.search(r"\d+-\d+s", chunk)
        shots.append({
            "no": fields.get("镜号") or f"镜头{m.group(1)}",
            "time": fields.get("时间段") or (time_m.group(0) if time_m else ""),
            "scene": fields.get("景别与机位") or fields.get("景别") or "",
            "action": fields.get("画面动作细节") or fields.get("画面动作") or fields.get("画面") or "",
            "tpl": fields.get("服务模板", ""),
            "line": fields.get("对应口播要点") or fields.get("对应口播", ""),
            "pit": fields.get("拍摄避坑提示") or fields.get("拍摄避坑") or fields.get("避坑提示") or fields.get("避坑", ""),
        })
    # 同一镜号有重复时，保留信息更全的一条（通常是带时间段的那条）
    uniq: dict[str, dict] = {}
    for s in shots:
        cur = uniq.get(s["no"])
        if cur is None or _shot_score(s) > _shot_score(cur):
            uniq[s["no"]] = s
    return list(uniq.values())


def _shot_score(s: dict) -> int:
    return sum(bool(s.get(k)) for k in ("time", "scene", "action", "tpl", "line", "pit"))


def _prep_groups(body: str) -> list[dict]:
    """拍前准备清单：`1. 穿搭/妆面：…` 每项一组，或 `### 组名` 子标题。"""
    groups = []
    for sub in MD.subsections(body, level=3):
        name = re.sub(r"^\d+[.)]\s*", "", sub["title"]).strip()
        items = []
        for line in sub["body"].split("\n"):
            kv = _kv_of_line(line)
            if kv:
                items.append(kv)
            elif line.strip():
                items.append({"k": "", "v": _strip_md(line.strip())})
        if items:
            groups.append({"name": name, "items": items})
    if groups:
        return groups
    for m in re.finditer(r"(?m)^\s*(\d+)[.、)]\s*(.+)$", body):
        text = _strip_md(m.group(2))
        key, sep, val = text.partition("：")
        if sep:
            groups.append({"name": key.strip(), "items": [{"k": "", "v": val.strip()}]})
        else:
            groups.append({"name": f"第{m.group(1)}组", "items": [{"k": "", "v": text}]})
    if not groups:
        for item in MD.bullets(body):
            key, sep, val = _strip_md(item).partition("：")
            groups.append({"name": key.strip() if sep else "准备事项",
                           "items": [{"k": "", "v": (val if sep else key).strip()}]})
    return groups


# ---------------------------------------------------------------- 拍摄兜底
_KV_LINE = re.compile(
    r"(景别与机位|景别|画面动作细节|画面动作|画面|对应口播要点|对应口播|服务模板|拍摄避坑提示|拍摄避坑|避坑提示|避坑)"
    r"\s*[：:]"
)
_SHOT_KEYS = {"景别与机位", "景别", "画面动作细节", "画面动作", "画面", "对应口播要点", "对应口播",
              "服务模板", "拍摄避坑提示", "拍摄避坑", "避坑提示", "避坑", "镜号", "时间段"}


def _compact_fallback(text: str, result: dict) -> None:
    """给「一行一行写」或无二级标题的紧凑拍摄指导补 points / prep / shots。"""
    raw_text = str(text or "")
    if not result["shots"]:
        for tb in MD.all_tables(raw_text):
            parsed_tb = _shots_from_table(tb)
            if parsed_tb:
                result["shots"].extend(parsed_tb)
                break
    text = _strip_md(raw_text)
    flat = re.sub(r"\s+", " ", str(text))

    if not result["points"]:
        m = re.search(r"(?:拍摄)?核心四要点[：:]\s*([^\n。]+)", str(text))
        if m:
            for raw in re.split(r"[、，,；;]", m.group(1)):
                item = raw.strip(" 。")
                if not item:
                    continue
                kv = re.match(r"^([^：:]{1,8})[：:]\s*(.+)$", item)
                if kv:
                    result["points"].append({"k": kv.group(1).strip(), "v": kv.group(2).strip()})
                else:
                    result["points"].append({"k": f"要点{len(result['points']) + 1}", "v": item})

    if not result["prep"]:
        m = re.search(r"拍前准备清单[：:]\s*([^\n。]+)", str(text))
        if m:
            items = []
            for raw in re.split(r"[、，,；;]", m.group(1)):
                item = raw.strip(" 。")
                if not item:
                    continue
                kv = re.match(r"^([^：:]{1,8})[：:]\s*(.+)$", item)
                items.append({"k": kv.group(1).strip(), "v": kv.group(2).strip()} if kv
                             else {"k": "", "v": item})
            result["prep"].append({"name": "拍前准备清单", "items": items})

    if not result["shots"]:
        # 两种常见写法都要吃得下：
        # ① 一行紧凑：「镜头1 0-3s 景别与机位：特写 画面动作：… 对应口播：…」
        # ② 分块换行：「**镜头1**」下一连几行「- 镜号：1」「- 时间段：0-3s」…
        # 旧实现只取「镜头N」同一行后面的文字，遇到 ② 就取到空串，
        # 随后又按五段补一份 fallback，同一张表出现 5 行有内容 + 5 行全空。
        whole = str(text)
        # 只认“行尾的镜头标题”（「**镜头1**」「- 镜号：镜头1」），
        # 否则正文里“必须与镜头1同机位同光线”这种引用会被误当成新镜头块。
        heads = list(re.finditer(r"(?m)镜头\s*(\d+)\s*(?:\*\*)?\s*$", whole))
        if not heads:  # 紧凑单行写法：「镜头1 0-3s 景别与机位：…」
            heads = list(re.finditer(r"镜头\s*(\d+)(?=[ \t]*\d+-\d+s)", whole))
        for i, m in enumerate(heads):
            end = heads[i + 1].start() if i + 1 < len(heads) else len(whole)
            tail = whole[m.end():end]
            fields = {}
            for line in tail.split("\n"):
                kv = _kv_of_line(line)
                if kv:
                    fields[kv["k"]] = kv["v"]
            if not any(k in fields for k in _SHOT_KEYS):
                # 紧凑单行写法没有换行分栏，按已知键名切段
                fields = {}
                marks = list(_KV_LINE.finditer(tail))
                for i, kv in enumerate(marks):
                    end = marks[i + 1].start() if i + 1 < len(marks) else len(tail)
                    fields[kv.group(1)] = tail[kv.end():end].strip(" ，,；;")
            time_m = re.search(r"\d+-\d+s", fields.get("时间段") or tail)
            time_val = time_m.group(0) if time_m else ""
            if not time_val and len(heads) == len(_SEG_ORDER):
                # 5 条镜头按顺序就是五个时段，别让它退化成“无时间段”
                time_val = list(_SEG_ORDER)[int(m.group(1)) - 1] if m.group(1).isdigit() else ""
            if not fields and not time_val:
                continue
            result["shots"].append({
                "no": fields.get("镜号") and f"镜头{fields['镜号']}" or f"镜头{m.group(1)}",
                "time": time_val,
                "scene": fields.get("景别与机位") or fields.get("景别") or "",
                "action": fields.get("画面动作细节") or fields.get("画面动作") or fields.get("画面") or "",
                "tpl": fields.get("服务模板", ""),
                "line": fields.get("对应口播要点") or fields.get("对应口播", ""),
                "pit": fields.get("拍摄避坑提示") or fields.get("拍摄避坑") or fields.get("避坑提示") or fields.get("避坑", ""),
                "fallback": True,
            })
        # 保险：同一镜号若既有带时间段的条目、又有解析残留的无时间段条目，丢掉后者
        with_time = {it["no"] for it in result["shots"] if it.get("time")}
        if with_time:
            result["shots"] = [it for it in result["shots"]
                               if it.get("time") or it["no"] not in with_time]


# ---------------------------------------------------------------- 剪辑方案
_LEGACY_EDITOR = re.compile(r"(?<![A-Za-z0-9])(?:Adobe\s+)?(?:Premiere(?:\s+Pro)?|PR)(?![A-Za-z0-9])", re.I)


def jianying_only(text: str) -> str:
    """丢弃旧版专用工程小节；其他上下文中的旧软件名称统一为剪映。"""
    lines = (text or "").splitlines()
    normalized = MD.normalize_headings(text or "").splitlines()
    if len(lines) != len(normalized):
        return _LEGACY_EDITOR.sub("剪映", text or "")
    out = []
    skip_level = 0
    for line, heading in zip(lines, normalized):
        m = re.match(r"^(#{1,4})\s+(.+)", heading.strip())
        if m:
            level = len(m[1])
            if skip_level and level <= skip_level:
                skip_level = 0
            if _LEGACY_EDITOR.search(m[2]) and not re.search(r"剪映|交付清单", m[2]):
                skip_level = skip_level or level
        if not skip_level:
            out.append(_LEGACY_EDITOR.sub("剪映", line))
    return "\n".join(out)


def _template_material_row(row: list[str]) -> dict:
    row = [_strip_md(value) for value in row]
    marker_at = next((i for i in range(len(row) - 1, 1, -1)
                      if re.search(r"复用|专属|专用|共用|通用", row[i])), None)
    if marker_at is None:
        marker_at = (len(row) - 1) if len(row) >= 3 else None
    marker_text = row[marker_at] if marker_at is not None else ""
    descriptions = [cell for i, cell in enumerate(row[1:], 1) if i != marker_at and cell]
    return {"no": row[0] if row else "", "use": "；".join(descriptions),
            "note": marker_text or "待确认"}


def normalize_template_materials(text: str) -> str:
    """整理模型原文中的素材表，让下游提示和完整交付文案也使用三列。"""
    lines = (text or "").splitlines()
    headings = MD.normalize_headings(text or "").splitlines()
    if len(lines) != len(headings):
        return text
    out = []
    material = False
    i = 0
    while i < len(lines):
        heading = headings[i].strip()
        if re.match(r"^#{1,2}\s+", heading):
            material = "素材需求" in heading or "素材清单" in heading
        if material and lines[i].strip().startswith("|") and i + 1 < len(lines) and MD._is_table_sep(lines[i + 1]):
            out.extend(("| 素材编号 | 素材内容与使用片段 | 复用标记 |", "| --- | --- | --- |"))
            i += 2
            while i < len(lines) and lines[i].strip().startswith("|"):
                if not MD._is_table_sep(lines[i]):
                    row = _template_material_row(MD._split_row(lines[i]))
                    cells = [row[k].replace("|", r"\|") for k in ("no", "use", "note")]
                    out.append("| " + " | ".join(cells) + " |")
                i += 1
            continue
        out.append(lines[i])
        i += 1
    return "\n".join(out)


def parse_edit_plan(text: str) -> dict:
    """一套剪辑方案 → {title, position[], segments[], jianying[], frames[], material_rows[], export[]}.

    模型写这套内容有三种习惯：`## 一、适用定位`、`【剪映参数】`、以及
    `片段1` / `转化帧1` 独占一行。全部先 normalize 成 Markdown 标题再切段；
    同名字段只认第一次非空命中（模板 C 末尾的「八、剪映草稿轨道结构」
    曾把前面的剪映参数覆盖成空）。
    """
    text = jianying_only(text)
    out = {
        "title": "", "position": [], "segments": [], "jianying": [],
        "frames": [], "material_rows": [], "material_note": "", "export": [],
        "fallbacks": [], "raw": text or "",
    }
    if not text:
        return out
    secs = MD.sections(MD.normalize_headings(text), level=2)
    for sec in secs:
        title, body = sec["title"], sec["body"]
        if not title:
            first = [x.strip() for x in body.split("\n") if x.strip()]
            if first and not out["title"]:
                out["title"] = MD.plain(first[0].lstrip("# "))
            continue
        # `# 剪辑清单｜模板C…`：只当方案标题，正文里的 ## 小节交给后续循环
        if sec.get("level") == 1:
            if not out["title"]:
                out["title"] = MD.plain(title)
            continue

        def _fill(key: str, value):
            if value and not out[key]:
                out[key] = value

        if "定位" in title or "适用" in title:
            _fill("position", MD.kv_bullets(body))
        elif "时间轴" in title or "片段" in title:
            segs = []
            for sub in MD.subsections(body, level=3):
                segs.append(_edit_segment(sub["title"], sub["body"]))
            if not segs:
                for m in re.finditer(r"\*\*片段\s*(\d)[^\n]*\*\*([\s\S]*?)(?=\n\s*\*\*片段|\Z)", body):
                    segs.append(_edit_segment(m.group(0).split("\n")[0], m.group(2)))
            _fill("segments", segs)
        elif "剪映" in title:
            # 「剪映草稿轨道结构（本次不输出）」不是工程参数，不能覆盖真参数
            if "草稿" not in title and "无需" not in body:
                items = MD.kv_bullets(body)
                # 模型有时把轨道拆成 `| 轨道 | 搭建要点 |` 表格 + `**磨皮参数**：…`
                # 散落段落；只用 kv_bullets 会全漏，退化为整块兜底。
                tb = MD.first_table(body)
                if tb:
                    tbl_items = [
                        {"k": _strip_md(r[0]), "v": _strip_md(r[1]),
                         "action": "；".join(_strip_md(x) for x in r[2:] if x)}
                        for r in tb["rows"] if len(r) >= 2 and (r[0] or r[1])
                    ]
                    items = tbl_items + items
                for line in body.split("\n"):
                    s = line.strip()
                    # `**磨皮参数**：…` 以 * 开头但不是列表项，不能整行跳过；
                    # 否则 A/B 只剩轨道表，剪映参数整块丢失。
                    if (not s or s.startswith(("|", "#"))
                            or re.match(r"^[-*]\s+", s)
                            or re.match(r"^\d+[.)]\s+", s)):
                        continue
                    kv = _kv_of_line(s)
                    if kv and kv["v"] and not any(x["k"] == kv["k"] for x in items):
                        items.append(kv)
                _fill("jianying", items)
        elif "转化帧" in title:
            frames = [_frame(sub["title"], sub["body"])
                      for sub in MD.subsections(body, level=3)]
            if not frames:
                for m in re.finditer(r"\*\*(转化帧[^\n*]*)\*\*([\s\S]*?)(?=\n\s*\*\*转化帧|\Z)", body):
                    frames.append(_frame(m.group(1), m.group(2)))
            _fill("frames", frames)
        elif "素材" in title:
            rows = []
            tb = MD.first_table(body)
            if tb:
                for row in tb["rows"]:
                    rows.append(_template_material_row(row))
            if not rows:
                for item in MD.bullets(body):
                    clean = _strip_md(item)
                    m = re.match(r"^素材\s*([0-9]{1,2})\s*[：:、.\-]?\s*(.+)$", clean)
                    if not m:
                        continue
                    rest = m.group(2)
                    note = ""
                    nm = re.search(r"[—\-]{1,2}\s*([^—\-]{2,30})$", rest)
                    if nm:
                        note = nm.group(1).strip()
                        rest = rest[: nm.start()].strip(" —-")
                    rows.append({"no": f"素材{m.group(1)}", "use": rest, "note": note})
            _fill("material_rows", rows)
            rest = re.sub(r"\|.*\|", "", body)
            rest = re.sub(r"(?m)^\s*[-*]\s*素材\s*[0-9]{1,2}.*$", "", rest)
            note = re.sub(r"\s+", " ", rest).strip(" ：:—\n")
            if note and not out["material_note"]:
                out["material_note"] = note
        elif "导出" in title:
            # 导出规格多为「画幅：竖屏 9:16，1080×1920」这类句子，
            # 不能按「键：值」硬拆——「9:16」里的冒号会被误当分隔符。
            items = [_strip_md(x) for x in MD.bullets(body)]
            if not items:
                items = [_strip_md(x) for x in body.split("\n") if x.strip()]
            _fill("export", [x for x in items if x])
    if not out["title"]:
        out["title"] = "剪辑方案"
    return out


def export_cards(items: list[str]) -> list[dict]:
    cards = []
    for item in items:
        match = re.match(r"^(画幅|分辨率|帧率|编码|码率|音频|时长)\s*[：:]\s*(.+)$", item)
        cards.append({"label": match[1] if match else "导出设置", "value": match[2] if match else item})
    return cards


def complete_plan(plan: dict, script_segments: list[dict] | None = None,
                  product_name: str = "") -> dict:
    """06 五项硬兜底：缺任一都不允许整块空白。

    必备：5 段时间轴、剪映参数、2 个核心转化帧、素材清单、导出规格。
    缺项用结构化默认值补齐，并在 `fallbacks` 里逐项留痕（页面明示是兜底，
    不伪装成模型原文）；补齐后仍为空才由校验器报错。
    """
    segs = list(plan.get("segments") or [])
    fallbacks = list(plan.get("fallbacks") or [])

    if len(segs) < 5:
        exist = {s.get("time") for s in segs if s.get("time")}
        for i, label in enumerate(SEGMENT_LABELS, 1):
            if label in exist:
                continue
            seg = next((s for s in (script_segments or []) if s.get("label") == label), {})
            segs.append({
                "title": f"片段{i}｜{seg.get('title') or SEG_TITLES.get(label, '')}",
                "time": label,
                "scene": seg.get("shot") or "按分镜执行表对应镜头拍摄",
                "overlay": seg.get("overlay") or "口播字幕同步上屏",
                "sound": seg.get("sound") or "BGM 铺底，动作点卡音效",
                "body_md": "",
            })
        segs.sort(key=lambda s: _SEG_ORDER.get(s.get("time", ""), 99))
        plan["segments"] = segs
        fallbacks.append("5 段时间轴")

    if not plan.get("jianying"):
        plan["jianying"] = [
            {"k": "主视频轨", "v": "按 0-3s / 3-15s / 15-35s / 35-50s / 50-58s 五段顺序铺轨；"
                                   "对比段与成品段用同机位同光线素材对齐"},
            {"k": "口播字幕轨", "v": "口播逐句上屏，无衬线粗体、白字加深色描边，样式存为预设全片复用"},
            {"k": "花字贴纸轨", "v": "5 个主花字按片段节点弹出，缩放弹入，颜色随产品包装主色"},
            {"k": "背景音乐与音效轨", "v": "BGM 全片铺底约 -18dB；音效单独轨约 -6dB，卡点落画面动作"},
            {"k": "磨皮", "v": "面部轻磨皮，保留皮肤质感与产品膏体细节，特写段不过度磨除"},
            {"k": "音量", "v": "口播 0dB 主轨，BGM -18dB，音效 -6dB，口播清晰度优先"},
            {"k": "配色", "v": "全片统一色温；产品特写段保持中性白平衡以保真颜色"},
        ]
        fallbacks.append("剪映工程参数")

    if len(plan.get("frames") or []) < 2:
        frames = list(plan.get("frames") or [])
        defaults = [
            ("转化帧①｜对比帧（痛点→成品）", "3-15s", "左半屏痛点/翻车画面，右半屏成品效果；同机位同光线对齐",
             "同机位同光线对比", "把决策障碍钉进认知，为产品演示做铺垫"),
            ("转化帧②｜收口帧（成品+活动机制）", "50-58s", "成品定格 + 全脸妆面同框，下方叠互动引导字幕",
             "活动机制以页面实时为准", "首尾闭环收口，引导评论与页面查看"),
        ]
        for title, time, content, badge, intent in defaults:
            if len(frames) >= 2:
                break
            if any(f.get("time") == time for f in frames):
                continue
            frames.append({
                "title": title, "time": time, "content": content,
                "badge": badge, "intent": intent, "body_md": "",
            })
        plan["frames"] = frames
        fallbacks.append("2 个核心转化帧")

    if not plan.get("material_rows"):
        plan["material_rows"] = [
            {"no": "素材1", "use": "成品/结果镜头（开场锚点与收尾定格）", "note": "结构化兜底"},
            {"no": "素材2", "use": "使用过程特写（取量、上手、推开）", "note": "结构化兜底"},
            {"no": "素材3", "use": "痛点/翻车或对比镜头（同机位同光线）", "note": "结构化兜底"},
            {"no": "素材4", "use": "场景切换镜头（通勤/约会/节日）", "note": "结构化兜底"},
            {"no": "素材5", "use": "产品包装或细节特写（记忆点）", "note": "结构化兜底"},
        ]
        fallbacks.append("素材需求清单")

    if not plan.get("export"):
        plan["export"] = [
            "画幅：竖屏 9:16，1080×1920", "分辨率：1080p", "帧率：30fps",
            "编码：H.264 VBR 2-pass", "码率：12–16Mbps", "音频：AAC 320kbps",
            "时长：58 秒（0-3s / 3-15s / 15-35s / 35-50s / 50-58s）",
        ]
        fallbacks.append("导出规格")

    plan["fallbacks"] = fallbacks
    return plan


def _nested_kv(body: str) -> dict:
    """「- **画面处理**：」值为空、内容写在随后缩进子弹列表时，
    把子弹块收作该键的值（多行合并为「；」分隔），否则 kv_bullets 只能拿到空串，
    时间轴的「画面处理 / 花字标注」列就整列空。"""
    out: dict = {}
    lines = (body or "").split("\n")
    key_pat = re.compile(r"^[-*]\s*\*\*(.+?)\*\*\s*[：:]\s*(.*)$")
    i = 0
    while i < len(lines):
        raw = lines[i]
        m = key_pat.match(raw.strip())
        # 只处理顶层（无缩进）键行，且冒号后为空
        if m and not raw[:1].isspace() and not m.group(2).strip():
            key = m.group(1).strip()
            parts: list = []
            j = i + 1
            while j < len(lines):
                s2 = lines[j]
                if not s2.strip():
                    j += 1
                    continue
                if s2[:1].isspace():
                    t = re.sub(r"^\s*[-*•]+\s*", "", s2).strip()
                    t = t.replace("**", "").strip()
                    if t:
                        parts.append(t)
                    j += 1
                    continue
                break
            if parts:
                out.setdefault(key, "；".join(parts))
                i = j
                continue
        i += 1
    return out


def _edit_segment(title: str, body: str) -> dict:
    time_m = re.search(r"\d+-\d+s", title or "") or re.search(r"\d+-\d+s", body or "")
    vals = {x["k"]: x["v"] for x in MD.kv_bullets(body) if x["k"]}
    for k, v in _nested_kv(body).items():
        if not vals.get(k):
            vals[k] = v
    return {
        "title": re.sub(r"\*\*", "", title).strip(),
        "time": time_m.group(0) if time_m else "",
        "scene": vals.get("画面处理", "") or vals.get("画面", ""),
        "overlay": vals.get("花字标注", "") or vals.get("花字", ""),
        "sound": vals.get("音效 BGM", "") or vals.get("音效", "") or vals.get("BGM", ""),
        "body_md": body,
    }


def _frame(title: str, body: str) -> dict:
    vals = {x["k"]: x["v"] for x in MD.kv_bullets(body) if x["k"]}
    return {
        "title": re.sub(r"\*\*", "", title).strip(),
        "time": vals.get("时间码", ""),
        "content": vals.get("画面内容", ""),
        "badge": vals.get("角标文案", ""),
        "intent": vals.get("转化意图", ""),
        "body_md": body,
    }


# ---------------------------------------------------------------- 热词
def parse_hotwords(video: dict) -> list[dict]:
    """评论热词 → [{word, count}]。

    真实缓存里既有 `[{"热词出现次数":4,"评论热词":"ai"}]`，
    也有被 str() 过的 `"{'热词出现次数': 4, '评论热词': 'ai'}"`。
    两种都必须解析成词 + 次数，绝不能把字典原样打到页面上。
    """
    out: list[dict] = []
    pairs = video.get("comment_hotword_counts")
    if isinstance(pairs, list):
        for p in pairs:
            if isinstance(p, dict) and p.get("word"):
                out.append({"word": str(p["word"]), "count": p.get("count")})
        if out:
            return out
    raw = video.get("comment_hotwords")
    if isinstance(raw, str):
        raw = [raw]
    if not isinstance(raw, list):
        return []
    for item in raw:
        word, count = "", None
        if isinstance(item, dict):
            word = str(item.get("评论热词") or item.get("热词") or item.get("word") or "").strip()
            count = item.get("热词出现次数") or item.get("出现次数") or item.get("count")
        elif isinstance(item, str):
            s = item.strip()
            if s.startswith("{") and "评论热词" in s:
                try:
                    d = ast.literal_eval(s)
                    if isinstance(d, dict):
                        word = str(d.get("评论热词") or d.get("热词") or "").strip()
                        count = d.get("热词出现次数") or d.get("出现次数")
                except (ValueError, SyntaxError):
                    word = ""
            if not word:
                word = s
        if not word:
            continue
        try:
            count = int(float(str(count))) if count not in (None, "") else None
        except (TypeError, ValueError):
            count = None
        out.append({"word": word, "count": count})
    # 去重保序
    seen, uniq = set(), []
    for x in out:
        if x["word"] in seen:
            continue
        seen.add(x["word"])
        uniq.append(x)
    return uniq
