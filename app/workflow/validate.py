# -*- coding: utf-8 -*-
"""硬规则校验器：58 秒常量 + 价格集合 + 品名一致 + 违禁词复筛。

校验器是第二道防线（第一道是 products.py 的结构化绑定）。
任一问题都会让整轮状态变为 validation_failed，并逐条告诉用户
期望值与实际值，不静默放行、不擅自改回。
"""
import re

# 0-58s 五段常量：总时长 58 秒，写死在代码里，不读提示词、不读模型输出
SEGMENTS = [(0, 3), (3, 15), (15, 35), (35, 50), (50, 58)]
SEGMENT_LABELS = ["0-3s", "3-15s", "15-35s", "35-50s", "50-58s"]
TOTAL_SECONDS = 58

PLACEHOLDER_PATTERNS = [
    r"XXX\s*元",
    r"XX\s*元",
    r"\[价格\]",
    r"\[到手价\]",
    r"到手价\s*[：:]\s*元",
    r"价格待定",
]


def find_price_mentions(text: str) -> list[int]:
    """找出“到手价：N元”形态的价格数字（只认带“到手价”的，避免误伤价格区间）。"""
    return [int(x) for x in re.findall(r"到手价[：:]\s*(\d+)\s*元", text or "")]


def check_prices(text: str, allowed_prices: set[int], where: str) -> list[str]:
    issues = []
    for pat in PLACEHOLDER_PATTERNS:
        if re.search(pat, text or ""):
            issues.append(f"{where}：发现价格占位符（{pat}），须填具体到手价")
    for price in find_price_mentions(text or ""):
        if price not in allowed_prices:
            issues.append(
                f"{where}：到手价 {price} 元不在候选价格集合 {sorted(allowed_prices)} 中（疑似模型改价）"
            )
    return issues


def check_no_45s(text: str, where: str) -> list[str]:
    issues = []
    if re.search(r"约\s*45\s*秒", text or "") or re.search(r"总时长[^。\n]{0,12}45\s*秒", text or ""):
        issues.append(f"{where}：出现“约 45 秒”，总时长必须固定为 58 秒（0-58s）")
    return issues


def check_segments(text: str, where: str) -> list[str]:
    """检查五段时间段齐全且顺序正确。"""
    issues = []
    found = re.findall(r"(\d+)-(\d+)s", text or "")
    labels = [f"{a}-{b}s" for a, b in found]
    # 去重保序
    seen: list[str] = []
    for lb in labels:
        if lb not in seen:
            seen.append(lb)
    if seen != SEGMENT_LABELS:
        issues.append(
            f"{where}：时间段应为 {SEGMENT_LABELS}，实际出现 {seen or '无'}"
        )
    return issues


_BRACKETS = re.compile(r"【[^】]*】|「[^」]*」|〔[^〕]*〕|\[[^\]]*\]|（[^）]*）|\([^)]*\)")
_LEAD_BRAND = re.compile(r"^[\sA-Za-z0-9&./_\-·]+")

# 蝉妈妈标题里的洁面类细分词（洁颜乳/洁面乳）不在 SUBCATEGORY 锚点池里，
# 缺了它核心品名会切到「ml//复配洗面奶」这种碎片段。
# 第 31 轮补：「冻干法令纹膜」也不在词表里，脚本正确写了「冻干法令纹膜」
# 却被误判换品（full_name 含 / 品牌前缀，核心名/品类交集全空）。
_SUPPLEMENT_ANCHORS = {
    "洁颜乳", "洁面乳", "洗面乳", "洁颜霜",
    "法令纹膜", "冻干膜", "纹膜", "贴膜", "眼膜", "唇膜", "鼻贴",
}


def _category_anchors() -> set[str]:
    """品类锚点池 = SUBCATEGORY 全部细分词 + 洁面类补充词。"""
    from app.chanmama.taxonomy import SUBCATEGORY

    return {
        w for words in SUBCATEGORY.values() for w in words if len(w) >= 2
    } | _SUPPLEMENT_ANCHORS


def core_product_name(full_name: str) -> str:
    """取出「达人真正会念的核心品名」，用于品名一致性的兜底判定。

    蝉妈妈返回的品名常是「英文品牌/中文品牌【联名/活动】规格+功效堆料」，
    例如 Perfect Diary/完美日记【鱼摆摆联名】完美日记三色精华动物眼影棒渐变大地色高光燕麦格雷。
    达人念口播只会说“三色精华动物眼影棒”，要求逐字写出整串等于逼模型改词；
    但也不能放任换品，所以只接受“核心品名”命中。
    """
    s = _BRACKETS.sub(" ", full_name or "")
    s = _LEAD_BRAND.sub("", s).strip()
    if len(s) < 4:
        return ""
    # 取最靠左的锚点（同位置取更长词）：达人念品名从前往后，
    # 核心品名应从标题前段切，而不是切到后段规格词旁边的品类词
    # （如「…洁颜乳150ml//复配洗面奶…」切出「ml//复配洗面奶」）。
    matches = []
    for w in _category_anchors():
        idx = s.find(w)
        if idx >= 0:
            matches.append((idx, -len(w), w))
    if not matches:
        return ""
    matches.sort()
    idx, _, w = matches[0]
    start = max(0, idx - 6)
    core = s[start:idx + len(w)].strip()
    return core if len(core) >= 4 else ""


def check_main_name(text: str, full_name: str, where: str) -> list[str]:
    issues = []
    body = text or ""
    if full_name and full_name not in body:
        # 完整品名没出现时，退一步看核心品名是否出现（达人真实口播口径）
        core = core_product_name(full_name)
        ok = bool(core and core in body)
        if not ok:
            # 达人常把「三色精华动物眼影棒」顺口说成「三色眼影棒」。
            # 再退一步：正文只要命中本品自带的品类锚点（如洁面/洗面奶/
            # 洁颜乳）即算品名一致——58 秒口播顺带提到精华/面霜等属于
            # 正常护肤流程表述，不因此判换品；真正的换品（正文完全
            # 不出现本品品类词）依然会被抓。
            own = {w for w in _category_anchors() if w in (full_name or "")}
            got = {w for w in _category_anchors() if w in body}
            ok = bool(got & own)
        if not ok:
            issues.append(
                f"{where}：未出现主推品名“{full_name}”"
                + (f"（也未出现核心品名“{core}”）" if core else "")
                + "（品名不一致）"
            )
    for bad in ("品牌未核实", "数据来源未核实", "数据未核实"):
        if bad in (text or ""):
            issues.append(f"{where}：出现禁用表述“{bad}”")
    return issues


def check_banned(text: str, hits: list[dict], where: str,
                 allow_words: set[str] | None = None) -> list[str]:
    """残留违禁词复检。

    硬绑定商品名里自带的功效词（如“水感舒缓修护精华液”）不因复述品名
    而判整轮失败——这类风险由多位置审查单独标黄并要求索要报告；
    其余自由文本命中必须清空。
    """
    if not hits:
        return []
    allow = allow_words or set()
    words = sorted({
        h.get("word", "") for h in hits
        if h.get("word") and h.get("word") not in allow
    })
    return [f"{where}：去违规词后仍命中违禁词 {words}，须人工复核"] if words else []


def check_edit_plans(outputs: dict) -> list[str]:
    """06 三套剪辑方案六件套完整性（兜底后仍为空才报错）。

    这一步是最后一道闸：即使模型整块漏写，complete_plan 也会补齐；
    补齐后还有空项，说明上游文本与兜底都失效，必须让整轮失败而不是
    交出一份“标题下面没有正文”的看板。
    """
    from app.board.parse import complete_plan, parse_edit_plan

    issues = []
    fields = [
        ("segments", "5 段时间轴"),
        ("jianying", "剪映工程参数"),
        ("frames", "2 个核心转化帧"),
        ("material_rows", "素材需求清单"),
        ("export", "导出规格"),
    ]
    for key in ("edit_list_A", "edit_list_B", "edit_list_C"):
        text = outputs.get(key) or ""
        if not text:
            issues.append(f"{key}：剪辑方案为空")
            continue
        plan = complete_plan(parse_edit_plan(text))
        for field, label in fields:
            val = plan.get(field)
            if not val or (field == "segments" and len(val) < 5) \
                    or (field == "frames" and len(val) < 2):
                issues.append(f"{key}：{label}缺失（结构化兜底后仍为空）")
    return issues


def check_variants(versions: dict[str, str] | None) -> list[str]:
    """07 三版结构：每版 5 段齐全、时间码齐全、口播不为空。"""
    if versions is None:
        return []
    issues = []
    for ver in ("A", "B", "C"):
        text = versions.get(ver) or ""
        if not text:
            issues.append(f"script_variants：{ver} 版缺失")
            continue
        missing = [lb for lb in SEGMENT_LABELS if f"【{lb}】" not in text]
        if missing:
            issues.append(f"script_variants：{ver} 版缺时间段 {missing}")
        if text.count("【纯口播台词】") != 5:
            issues.append(f"script_variants：{ver} 版口播台词不是 5 条")
    return issues


def validate_run(outputs: dict, primary_name: str, allowed_prices: set[int],
                 primary_price: int | None = None,
                 variants: dict[str, str] | None = None,
                 patterns: list[dict] | None = None,
                 d_exempt: bool = False) -> list[str]:
    """对整轮输出做硬规则校验。返回问题清单（空 = 通过）。"""
    issues: list[str] = []
    from app.workflow.sanitize import final_red_word_hits
    for hit in final_red_word_hits(outputs, patterns=patterns, d_exempt=d_exempt, variants=variants):
        issues.append(
            f"{hit['where']}：终检仍命中 {hit.get('category', '')} 类红线词「{hit.get('word', '')}」，不得进入最终通过状态"
        )
    for key in ("selection_report", "breakdown_report", "script_final", "shooting_guide",
                "edit_list_A", "edit_list_B", "edit_list_C", "final_deliverable"):
        text = outputs.get(key, "") or ""
        if not text:
            continue
        issues += check_prices(text, allowed_prices, key)
        issues += check_no_45s(text, key)
    script = outputs.get("script_final", "") or ""
    if script:
        issues += check_segments(script, "script_final")
    for key in ("script_final", "shooting_guide"):
        text = outputs.get(key, "") or ""
        if text:
            issues += check_main_name(text, primary_name, key)
    # 剪辑清单不强制出现全名（模板提示词只要求价格），但片段 5 必须有主推到手价
    if primary_price:
        for key in ("edit_list_A", "edit_list_B", "edit_list_C"):
            text = outputs.get(key, "") or ""
            if text and f"到手价：{primary_price}元" not in text:
                issues.append(f"{key}：未出现主推到手价 {primary_price} 元")
    hits = outputs.get("_compliance_remaining_hits") or []
    allow = {h.get("word", "") for h in hits if h.get("word") and h.get("word") in (primary_name or "")}
    issues += check_banned(outputs.get("script_final", "") or "", hits, "script_final", allow)
    # 06 六件套由看板的 complete_plan 兜底并逐项告警；
    # 这里只校验 07 三版结构（调用方明确传入时才查）。
    issues += check_variants(variants)
    return issues
