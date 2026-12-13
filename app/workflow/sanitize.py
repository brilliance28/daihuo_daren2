# -*- coding: utf-8 -*-
"""措辞闸（09 前置）：A 类极限词确定性改写 + B 类医疗疗效词静默清除。

背景：A 类词（“最美成品帧”“100%”“唯一”“彻底”…）不是功效宣称，
属于可以直接改写的表达层问题。第 31 轮暴露的漏网口子是 B 类词
「治愈」藏在 06 剪辑方案的 BGM 说明里：旧措辞闸只认内置 A 类表，
与 09 多位置审查用的 SQLite 词库不是同一份，导致“表里记了、正文照旧”。

现在两边共用 `load_patterns(conn)` 的完整词库：
- A 类继续用可逆替换表（机械改写，日志可核对）；
- B 类按同一份词库的 B 词条改写或整句删除，09 复扫必须为零；
- D/E/C 类仍交准入闸与人工，不机械换词（合规上不能靠换词洗白）。
"""
from __future__ import annotations

import re

from app.workflow.banned_words import screen
from app.workflow.redlines import b_patterns, seed_patterns

_DISPLAY_NAMES = {
    "A": "红线词净化",
    "B": "价格口径规范",
    "C": "功效体感降级",
}
_EDIT_LIST_NAME = re.compile(r"(?<![A-Za-z0-9_])edit[ _]+list[ _]+([abc])(?:\s*/\s*([abc]))?(?:\s*/\s*([abc]))?(?![A-Za-z0-9_])", re.I)


def display_wording_names(text: str) -> str:
    """在展示文本中兼容空格、下划线和 A/B/C 合写；不修改数据键。"""
    return _EDIT_LIST_NAME.sub(lambda m: " / ".join(_DISPLAY_NAMES[k.upper()] for k in m.groups() if k), text)


# 显式改写表（顺序敏感：长词先于短词）
_SAFE_REWRITE: list[tuple[str, str]] = [
    ("全网最低价", "价格比较实在"),
    ("全网最低", "比较实在"),
    ("全网第一", ""),
    ("最低价", "比较实惠的价格"),
    ("最美成品帧", "成品定格帧"),
    ("最美的成品帧", "成品定格帧"),
    ("最美", "更耐看的"),
    ("最好", "比较合适"),
    ("最强", "比较稳"),
    ("最佳", "比较合适"),
    ("最快", "比较快"),
    ("最大", "比较大"),
    ("最低", "比较低"),
    ("最高", "比较高"),
    ("最新", "较新"),
    ("最全", "比较全"),
    ("最值", "比较划算"),
    ("100%", ""),
    ("百分百", ""),
    ("全网", ""),
    ("唯一", ""),
    ("顶级", ""),
    ("国家级", ""),
    ("世界级", ""),
    ("天花板", ""),
    ("封神", ""),
    ("第一", ""),
    ("彻底", ""),
    ("永久", ""),
    ("完全", ""),
    ("千万别", "建议先"),
    ("绝对不要", "建议先"),
    # 2026-12-06 批次2：与词库 A 类安全替换词对齐（词库 replacement 的机械版）
    ("一支就能搞定", "一支基本够用"),
    ("两三下就搞定", "两三下基本搞定"),
    ("一支就够用", "一支基本够用"),
]

# B 类里的“治愈系/疗愈系”是音乐风格描述而非疗效宣称，直接换成中性风格词，
# 保住 06 的音效轨道参数（整句删除会让剪辑清单缺项）；其余 B 类命中整句删除。
_B_SAFE_PHRASES: tuple[tuple[str, str], ...] = (
    ("治愈系", "温暖系"),
    ("疗愈系", "放松系"),
    ("治愈感", "松弛感"),
    ("疗愈感", "松弛感"),
)
_SENTENCE_BREAK = "。！？!?；;\n"

# 兜底：只删“最”字前缀，不碰“最近/最后/最终”这类时间词。
# 注意：绝不能把“最舒适”里的“最”删掉而不顾后续，所以只匹配完整的
# 「最X」双字词；且先保护“第三方/第一印象/第一次”等非排名词。
# 2026-12-06：与词库收窄（banned_words_default.json 第一条）保持同一份
# 排除口径，避免“扫描不报黄但改写把词删了”的两边不一致。
_NON_RANK = (
    "第三方", "第三", "第二",
    "第一时间", "第一反应", "第一句", "第一印象", "第一帧", "第一眼",
    "第一次", "第一天", "第一步", "第一集", "第一期", "第一个",
    "第一人称", "第一视角", "第一手", "第一批", "第一波", "第一线",
    "第一张", "第一页", "第一章", "第一节", "第一课", "第一季",
    "第一场", "第一站", "第一遍", "第一道", "第一层", "第一款",
    "第一条", "第一份", "第一感觉",
)
_ABS_RE = re.compile(r"最[好强快棒美佳优大低高多少新全极绝顶便划有舒适配完无首]")
# 模型偶尔把“到手价”写成 XXX 元 / [价格] 占位符，硬校验会拦下整轮。
# 接口未返回价格时统一降级为“以页面实时为准”，既不虚构价格也不留空壳。
_PRICE_PLACEHOLDER_RE = re.compile(
    r"XXX\s*元|XX\s*元|\[价格\]|\[到手价\]|到手价\s*[：:]\s*元|价格待定",
    re.IGNORECASE,
)
_MASK = "\x00KEEP{}\x00"
_TECH_MASK = "\x00TECH{}\x00"
_TECHNICAL_PERCENT_BLOCK = re.compile(
    r"(?ims)(?:剪映工程轨道与参数|剪映工程轨道|轨道与参数).*?(?=\n\s*(?:#{1,4}\s|口播文案|纯口播台词|字幕文案|花字文案|标题文案|脚本正文)|\Z)"
)


def _protect_track_parameters(text: str) -> tuple[str, list[str]]:
    """Mask percentages only inside the editing-track technical section."""
    blocks = []
    def replace_block(match):
        block = match.group(0)
        protected = re.sub(r"\d+(?:\.\d+)?%", lambda m: _TECH_MASK.format(len(blocks)) if not blocks.append(m.group(0)) else "", block)
        return protected
    return _TECHNICAL_PERCENT_BLOCK.sub(replace_block, text), blocks


def _restore_track_parameters(text: str, values: list[str]) -> str:
    for i, value in enumerate(values):
        text = text.replace(_TECH_MASK.format(i + 1), value)
    return text


def _mask_protected(text: str, protect: list[str] | None) -> tuple[str, list[str]]:
    keep = [x for x in (protect or []) + list(_NON_RANK) if x and len(x) >= 3]
    keep = sorted(set(keep), key=len, reverse=True)
    masked = str(text)
    for i, w in enumerate(keep):
        masked = masked.replace(w, _MASK.format(i))
    return masked, keep


def _unmask(text: str, keep: list[str]) -> str:
    for i, w in enumerate(keep):
        text = text.replace(_MASK.format(i), w)
    return text


def _b_sentence_span(text: str, start: int, end: int) -> tuple[int, int]:
    """命中词所在的整句范围（含句末标点，不含下一句）。"""
    left = 0
    for ch in _SENTENCE_BREAK:
        pos = text.rfind(ch, 0, start)
        if pos >= 0:
            left = max(left, pos + 1)
    right = len(text)
    for ch in _SENTENCE_BREAK:
        pos = text.find(ch, end)
        if pos >= 0:
            right = min(right, pos + 1)
    return left, right


def rewrite_b(text: str, patterns: list[dict] | None = None,
              protect: list[str] | None = None) -> tuple[str, list[dict]]:
    """按 09 章同一份完整词库清除 B 类医疗疗效词，返回 (新文本, 改动清单)。"""
    if not text:
        return text, []
    rules = b_patterns(patterns if patterns is not None else seed_patterns())
    if not rules:
        return text, []
    masked, keep = _mask_protected(text, protect)
    fixes: list[dict] = []
    for phrase, repl in _B_SAFE_PHRASES:
        if phrase in masked:
            masked = masked.replace(phrase, repl)
            fixes.append({"from": phrase, "to": repl})
    for h in reversed(screen(masked, rules)):
        word = str(h.get("word") or "")
        if not word:
            continue
        start = int(h.get("index") or 0)
        end = start + len(word)
        if masked[start:end] != word:
            continue  # 前面的替换改变过长度，跳过已失效位置
        left, right = _b_sentence_span(masked, start, end)
        sentence = masked[left:right]
        masked = masked[:left] + masked[right:]
        fixes.append({"from": word, "to": "整句删除", "sentence": sentence.strip()})
    return _unmask(masked, keep), fixes


_HYDRATION = re.compile(r"补水(?:感)?")


def rewrite_hydration(text: str, patterns: list[dict] | None = None) -> tuple[str, list[dict]]:
    """仅对当前词库拦截的‘补水’作体感降级；不修改上游商品事实。"""
    rules = patterns if patterns is not None else seed_patterns()
    if "补水" not in text or not any("补水" in str(hit.get("word") or "") for hit in screen(text, rules)):
        return text, []
    text = text.replace("补水面膜", "水润面膜")
    return _HYDRATION.sub("水润感", text), [{"from": "补水", "to": "水润体感表述"}]


def sanitize_text(text: str, protect: list[str] | None = None,
                  patterns: list[dict] | None = None) -> tuple[str, list[dict]]:
    """改写一段文本，返回 (新文本, [{from,to}])。"""
    if not text:
        return text, []
    track_masked, track_values = _protect_track_parameters(str(text))
    masked, keep = _mask_protected(track_masked, protect)
    fixes: list[dict] = []
    for a, b in _SAFE_REWRITE:
        if a in masked:
            masked = masked.replace(a, b)
            fixes.append({"from": a, "to": b})

    def _drop(m):
        word = m.group(0)
        # “最舒适”/“最棒”这类没进上面长表的词，统一降级成“较…”或删“最”
        repl = "比较" + word[1:] if len(word) >= 2 else ""
        fixes.append({"from": word, "to": repl})
        return repl

    masked = _ABS_RE.sub(_drop, masked)

    def _price(m):
        # 日志会把 from 原文拼进 final_deliverable；若原样记 "XXX 元"，
        # 汇总文本会二次触发占位符校验。展示用脱敏标签即可。
        fixes.append({"from": "价格占位符", "to": "以页面实时为准"})
        return "以页面实时为准"

    masked = _PRICE_PLACEHOLDER_RE.sub(_price, masked)
    masked, hydration_fixes = rewrite_hydration(_unmask(masked, keep), patterns)
    fixes.extend(hydration_fixes)
    # B 类：与 09 章共用同一份词库，生成后立刻清干净再交付。
    masked, b_fixes = rewrite_b(masked, patterns, protect)
    fixes.extend(b_fixes)
    # 去重（同一原词可能在不同位置多次命中）
    uniq, seen = [], set()
    for f in fixes:
        k = (f["from"], f["to"])
        if k in seen:
            continue
        seen.add(k)
        uniq.append(f)
    return _restore_track_parameters(masked, track_values), uniq


def sanitize_outputs(outputs: dict, extras: dict, protect: list[str] | None = None,
                     only: tuple[str, ...] = ("edit_list_A", "edit_list_B",
                                              "edit_list_C", "final_deliverable"),
                     patterns: list[dict] | None = None) -> list[dict]:
    """就地改写 06 三套剪辑方案与 07 三版台词，返回改动清单。

    改动清单结构：[{where, from, to}]，供 09 章展示“已自动替换”。
    """
    log: list[dict] = []

    def _apply(where: str, text: str) -> str:
        new, fixes = sanitize_text(text, protect, patterns)
        for f in fixes:
            log.append({"where": where, "from": f["from"], "to": f["to"]})
        return new

    for key in only:
        old = outputs.get(key) or ""
        new = _apply(key, old)
        if new != old:
            outputs[key] = new
    # 07 三版（extras.variants 是 dict，outputs.script_variants 是拼接文本）
    versions = (extras or {}).get("variants") or {}
    touched = False
    for ver, text in list(versions.items()):
        new = _apply(f"script_variants_{ver}", text)
        if new != text:
            versions[ver] = new
            touched = True
    if touched:
        outputs["script_variants"] = "\n\n".join(
            f"===== {k} 版 =====\n{v}" for k, v in versions.items()
        )
    return log


GUARD_KEYS = (
    "script_final", "shooting_guide", "edit_list_A", "edit_list_B",
    "edit_list_C", "script_variants", "final_deliverable",
)

# 只扫描达人/发布端实际交付内容；审查报告、风险提示、改写日志等元信息不纳入。
DELIVERABLE_KEYS = (
    "script_final", "shooting_guide", "edit_list_A", "edit_list_B",
    "edit_list_C", "script_variants",
)
HARD_RED_CATEGORIES = ("B", "C", "D")


def final_red_word_hits(outputs: dict, patterns: list[dict] | None = None,
                        protect: list[str] | None = None,
                        d_exempt: bool = False,
                        variants: dict[str, str] | None = None) -> list[dict]:
    """独立终检实际交付字段中的 B/C/D 红词；不依赖初筛命中列表。"""
    rules = patterns if patterns is not None else seed_patterns()
    hard_rules = [p for p in rules if str(p.get("category") or "").strip().upper().startswith(HARD_RED_CATEGORIES)]
    if d_exempt:
        hard_rules = [p for p in hard_rules if not str(p.get("category") or "").strip().upper().startswith("D")]
    hits: list[dict] = []
    scanned: set[tuple[str, str]] = set()
    has_variants = bool(variants) and any(str(text or "").strip() for text in variants.values())
    sources = [(key, str(outputs.get(key) or ""))
               for key in DELIVERABLE_KEYS if not (key == "script_variants" and has_variants)]
    if has_variants:
        sources.extend((f"script_variants_{version}", str(text or ""))
                       for version, text in variants.items())
    for key, text in sources:
        if not text or (key, text) in scanned:
            continue
        scanned.add((key, text))
        for hit in screen(text, hard_rules):
            word = str(hit.get("word") or "")
            if word and any(word in str(p or "") for p in (protect or [])):
                continue
            hits.append({"where": key, **hit})
    return hits


def final_guard(outputs: dict, extras: dict | None = None,
                patterns: list[dict] | None = None,
                protect: list[str] | None = None) -> dict:
    """看板渲染前的静默自检：全部观众可见文案再过一遍 B 类红线。

    不抛错、不把整轮判失败；所有改动写入 extras["final_redline_guard"]，
    看板 09 章可核对。返回 {fixed, remaining, clean}。
    """
    rules = b_patterns(patterns if patterns is not None else seed_patterns())
    fixed: list[dict] = []
    for key in GUARD_KEYS:
        text = outputs.get(key) or ""
        if not text:
            continue
        # 完整交付包含真实品名、备选标签和审核证据；不改写它们，脚本等分段已净化。
        new, fixes = rewrite_hydration(text, patterns) if key != "final_deliverable" else (text, [])
        new, b_fixes = rewrite_b(new, rules, protect)
        fixes.extend(b_fixes)
        if new != text:
            outputs[key] = new
            fixed.extend({"where": key, **f} for f in fixes)
    if fixed and extras is not None and isinstance(extras.get("variants"), dict):
        # 三版台词在 extras 与 outputs 各存一份；静默改写后必须同步，
        # 否则 09 复扫仍拿着旧文本、看板展示改后的文本，两边打架。
        blob = outputs.get("script_variants") or ""
        chunks = re.split(r"===== ([ABC]) 版 =====\n", blob)
        for i in range(1, len(chunks) - 1, 2):
            extras["variants"][chunks[i]] = chunks[i + 1].strip("\n")
    remaining = []
    for key in GUARD_KEYS:
        for h in screen(outputs.get(key) or "", rules):
            word = str(h.get("word") or "")
            if word and all(word not in str(p or "") for p in (protect or [])):
                remaining.append({"where": key, "word": word})
    report = {
        "fixed": fixed,
        "remaining": remaining,
        "clean": not remaining,
        "summary": ("静默自检通过：脚本/花字/剪辑方案/三版台词均无 B 类红线词"
                    if not remaining else "静默自检：仍有 B 类词位于后端绑定的商品名中，需人工确认"),
    }
    if extras is not None:
        extras["final_redline_guard"] = report
    return report
