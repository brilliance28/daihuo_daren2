# -*- coding: utf-8 -*-
"""分销四关 + 达人号 2.5 万门槛 + 佣金口径冲突 + 达人分层。

数据纪律：销售额/销量一律原样引用区间字符串。本模块只做
“区间下限与固定阈值比较”，不求和、不求平均、不换算为精确值。
带 + 的截断上限只说明“至少达到该量级”，不是真实值。
"""
import re

from app.workflow.products import Product

AUTHOR_SALES_THRESHOLD = 25_000  # 达人号销售额门槛 2.5 万（按区间下限判定）
MIN_COMMISSION = 15.0
HIGH_COMMISSION = 25.0
SHOP_SCORE_MIN = 4.5
GOOD_RATE_MIN = 95.0

# D 类：特殊化妆品词（无注册证必删）；E 类：需功效评价报告（无报告只留体感）
D_WORDS = ["美白", "提亮肤色", "去黄", "焕白", "亮白", "祛斑", "淡斑", "防晒",
           "隔离紫外线", "SPF", "PA+", "祛痘", "抗痘", "去闭口", "防脱", "育发",
           "生发", "染发", "烫发"]
B_WORDS = ["消炎", "杀菌", "抗炎", "治疗", "治愈", "药妆", "医美级", "医美后",
           "修复创面", "医用", "敷料", "痤疮", "祛疤", "去痘印", "去红血丝",
           "脱敏", "抗过敏"]
E_WORDS = ["修护", "修复", "修红", "退红", "舒缓", "镇静", "屏障", "敏感肌可用",
           "敏感肌专用", "抗皱", "淡纹", "紧致", "滋养", "控油", "去角质",
           "清洁毛孔", "保湿", "补水"]
A_WORDS = ["最好", "最强", "第一", "唯一", "顶级", "100%", "百分百", "彻底",
           "永久", "根治", "千万别", "绝对不要", "全网最低", "天花板"]


def interval_bounds(value):
    """Parse endpoints, never estimate a point value from a range."""
    token = r"(\d+(?:\.\d+)?)([w万k千]?)"
    text = re.sub(r"\s+", "", str(value if value is not None else "").lower().replace(",", "")).removesuffix("件").removesuffix("元")
    match = re.fullmatch(token + r"(?:(?:[~～–—-]" + token + r")(\+)?|(\+))?", text)
    if not match:
        return None
    a, au, b, bu, open_tail, plus = match.groups()
    scale = {"w": 10000, "万": 10000, "k": 1000, "千": 1000, "": 1}
    low = float(a) * scale[au or bu or ""]
    high = float(b) * scale[bu or ""] if b else low
    if not (0 <= low <= high < float("inf")):
        return None
    return low, float("inf") if open_tail or plus else high


def interval_lower(value: object) -> float | None:
    """取区间下限用于阈值比较。只比较，不做区间数学运算。"""
    s = str(value or "").strip().lower().replace(",", "")
    if not s or s in {"暂无", "-", "0", "0.0"}:
        return 0.0 if s in {"0", "0.0"} else None
    m = re.search(r"(\d+(?:\.\d+)?)\s*([w万k千]?)", s)
    if not m:
        return None
    n = float(m.group(1))
    unit = m.group(2)
    if unit in ("w", "万"):
        n *= 10_000
    elif unit in ("k", "千"):
        n *= 1000
    return n


def _commission_num(value: object) -> float | None:
    s = str(value or "").strip().replace("%", "")
    if not s:
        return None
    try:
        n = float(s)
        return n if n <= 100 else None  # 异常值不解释、不换算
    except ValueError:
        return None


def competition_level(author_count: object) -> str:
    try:
        n = int(float(author_count))
    except (TypeError, ValueError):
        return "待核验"
    if n <= 0:
        return "待核验"
    if n < 10:
        return "空位"
    if n <= 50:
        return "拥挤"
    return "饱和"


def _hits(text: str, words: list[str]) -> list[str]:
    return [w for w in words if w in (text or "")]


def author_gate(p: Product) -> dict:
    """达人号销售额 ≥2.5 万。渠道未标注时用商品近 7 天销售额下限近似，并注明。"""
    value = p.author_channel_sales_7d
    bounds = interval_bounds(value)
    lower = bounds[0] if bounds else None
    channel_raw = str(p.channel or "")
    channel_known = channel_raw.startswith("达人号") and "未标注" not in channel_raw
    if not channel_known or lower is None or (lower < AUTHOR_SALES_THRESHOLD <= bounds[1]):
        return {"pass": None, "value": value, "lower": lower,
                "text": f"达人号销售额 {value or '暂无'}：渠道未核实、区间跨线或数据缺失，待核验"}
    channel_note = "达人号渠道已标注"
    ok = lower >= AUTHOR_SALES_THRESHOLD
    return {
        "pass": ok,
        "value": value,
        "lower": lower,
        "text": (
            f"达人号销售额区间 {value}（下限 {lower:g} 元）"
            f"{'≥' if ok else '<'} 2.5 万门槛：{'通过' if ok else '未达'}"
            f"；{channel_note}。区间近似值，带+为截断上限，非真实值。"
        ),
    }


def _chanxuan_rate(p: Product):
    # Only explicit Chanxuan fields, never activity rates or public amounts.
    for name in ("chanxuan_commission_rate", "cmm_commission"):
        meta = (p.field_meta or {}).get(name) or {}
        if meta.get("status") in ("unverified", "not_returned"):
            continue
        rate = _commission_num(str(meta.get("value", getattr(p, name))).replace("％", "%"))
        if rate is not None and rate > 0:
            return rate
    return None


def four_gates(p: Product) -> dict:
    """四关结论。任一 ❌ 不得占推荐位第一；⚠️/🟡 必须附原因。"""
    text = " ".join([p.title, p.main_efficacy, " ".join(p.selling_points)])
    d_hit = _hits(text, D_WORDS)
    b_hit = _hits(text, B_WORDS)
    e_hit = _hits(text, E_WORDS)
    a_hit = _hits(text, A_WORDS)

    # 能赚
    from app.workflow.qualification import _commission_baseline
    comm = _commission_baseline(p)
    public_known = comm is not None
    if comm is None and not (p.is_live or p.data_source or p.search_commission_status):
        comm = _commission_num(p.commission_rate)  # legacy display for explicit demo fixtures
    bounds = interval_bounds(p.sales_amount_7d)
    lower = bounds[0] if bounds else None
    try:
        authors = int(float(p.author_count_7d))
    except (TypeError, ValueError):
        authors = None
    cx = _chanxuan_rate(p) if comm is None else None
    if cx is not None:
        comparison = (f"达到四关 {MIN_COMMISSION:g}% 参考线" if cx >= MIN_COMMISSION
                      else f"低于四关 {MIN_COMMISSION:g}% 参考线")
        reason = f"蝉选佣金率 {cx:g}%，{comparison}；常规公开佣金率待核实"
        if cx >= HIGH_COMMISSION and ((authors is not None and authors < 3)
                                      or (lower is not None and lower < AUTHOR_SALES_THRESHOLD)):
            reason += "；高佣陷阱风险：关联达人或近7天销售额偏低"
        earn = {"status": "🟡", "reason": reason}
    elif comm is None:
        earn = {"status": "🟡", "reason": "佣金率缺失或异常，待商家确认"}
    elif comm < MIN_COMMISSION:
        earn = {"status": "❌", "reason": f"佣金 {comm:g}% 低于 {MIN_COMMISSION:g}% 下限"}
    elif comm >= HIGH_COMMISSION and (authors is not None and authors < 3 or (lower is not None and lower < AUTHOR_SALES_THRESHOLD)):
        earn = {"status": "⚠️", "reason": f"高佣陷阱：佣金 {comm:g}% 但关联达人 {authors}、销售额区间 {p.sales_amount_7d}，量撑不起拍摄"}
    elif lower is not None and lower < AUTHOR_SALES_THRESHOLD:
        earn = {"status": "⚠️", "reason": f"近7天销售额区间 {p.sales_amount_7d} 偏低，佣金虽达标但收益不确定"}
    else:
        earn = {"status": "✅", "reason": f"佣金 {comm:g}%，近7天销售额区间 {p.sales_amount_7d}"}

    if public_known:
        earn["reason"] = "常规公开口径：" + earn["reason"]

    # 能卖
    level = competition_level(p.author_count_7d)
    if level == "空位":
        sell = {"status": "✅", "reason": f"关联达人 {p.author_count_7d}、视频 {p.video_count_7d}，竞争度空位"}
    elif level == "拥挤":
        sell = {"status": "⚠️", "reason": f"关联达人 {p.author_count_7d}，竞争度拥挤，需吃时间差"}
    elif level == "饱和":
        sell = {"status": "❌", "reason": f"关联达人 {p.author_count_7d}，竞争度饱和，新人无位置"}
    else:
        sell = {"status": "🟡", "reason": "关联达人数缺失，竞争度待核验"}

    # Period totals are supplementary evidence, never a substitute for the 7-day gate.
    metrics = (p.channel_metrics or {}).get("metrics") or {}
    window = (p.channel_metrics or {}).get("window") or {}
    if metrics and window.get("start_date") and window.get("end_date"):
        facts = [f"{key} {metrics[key]}" for key in ("达人号销售额", "达人号销售额占比", "商家自营号销售额占比",
                                                   "品牌自营号销售额占比", "关联带货达人数")
                 if metrics.get(key) not in (None, "")]
        if facts:
            sell["reason"] += f"；渠道参考（{window['start_date']} 至 {window['end_date']}）：" + "，".join(facts)
    if p.order_profile_status == "returned" and p.single_product_audience:
        sell["reason"] += "；已获取单品成交画像"
    if p.commerce_authors:
        sell["reason"] += f"；带货达人样本 {len(p.commerce_authors)} 条（非总人数）"

    # 能交付
    try:
        score = float(p.shop_score)
    except (TypeError, ValueError):
        score = None
    good_text = str(p.good_rate).strip().replace("％", "%").removesuffix("%").strip()
    try:
        good = float(good_text)
    except ValueError:
        good = None
    guarantees = p.service_guarantees or []
    if score is None or score == 0 or good is None or not 0 < good <= 100:
        deliver = {"status": "🟡", "reason": f"店铺评分/好评率接口未返回（评分 {p.shop_score or '待核实'}，好评率 {p.good_rate or '待核实'}，备案号 {p.filing_no or '待核实'}），需人工核验"}
    elif score < SHOP_SCORE_MIN or good < GOOD_RATE_MIN:
        deliver = {"status": "❌", "reason": f"体验评分 {score} 或好评率 {good}% 低于门槛，易造成账号差评"}
    elif "7天无理由退货" not in guarantees and "运费险" not in guarantees:
        deliver = {"status": "⚠️", "reason": f"售后保障不完整：{guarantees or '无'}，需索要保证明"}
    else:
        deliver = {"status": "✅", "reason": f"评分 {score}，好评率 {good}%，保障 {guarantees}"}

    # 能合规（先扫商品标题自带词，再扫卖点与功效标签）
    if d_hit or b_hit:
        status = "❌"
        reason = (f"标题/卖点命中 {'、'.join(d_hit + b_hit)}："
                  "D 类无注册证必删、B 类医疗用语删除，不得换近义词")
    elif e_hit:
        status = "🟡"
        reason = (f"命中 E 类需功效评价词 {'、'.join(e_hit)}："
                  "未拿到对应报告前只能保留“用着舒服、不紧绷、摸着软、上妆服帖、凉凉的”体感")
    elif a_hit:
        status = "⚠️"
        reason = f"命中 A 类极限词 {'、'.join(a_hit)}，须改相对表述"
    else:
        status = "✅"
        reason = "标题与卖点未命中五类违规词（仍需发布前人工终审）"
    compliance = {"status": status, "reason": reason, "d_hits": d_hit,
                  "e_hits": e_hit, "b_hits": b_hit, "a_hits": a_hit}

    return {
        "earn": earn, "sell": sell, "deliver": deliver, "compliance": compliance,
        "competition": level,
        "author": author_gate(p),
        "summary": " ".join([
            f"能赚{earn['status']}", f"能卖{sell['status']}",
            f"交付{deliver['status']}", f"合规{status}",
        ]),
    }


def commission_conflicts(p: Product) -> list[str]:
    """佣金口径提示（2026-12-06 修正）。

    商品公开佣金的单位是元（单件预估佣金金额），不是率；接口不返回公开
    佣金率，唯一可核实口径是蝉选佣金率。旧的「公开 vs 蝉选差值≥5 判冲突」
    是拿元减 %，在真实数据下 100% 误判，已废除。
    """
    out: list[str] = []
    rate = _commission_num(p.commission_rate)
    if rate is None:
        out.append(
            "佣金率待核实：未参加蝉选且接口不返回公开佣金率；"
            "禁止按单一口径估算收益，出稿前找商家确认实际结算比例"
        )
    lower = interval_lower(p.sales_amount_7d)
    if rate is not None and rate >= HIGH_COMMISSION and (lower is None or lower < AUTHOR_SALES_THRESHOLD):
        out.append(f"高佣陷阱：佣金 {rate:g}% 但近7天销售额区间 {p.sales_amount_7d}，先看能不能卖，不直接推第 1")
    out.extend([f"达人号门槛：{author_gate(p)['text']}"])
    return out


def benchmark_creator_tracks(samples=None):
    import json
    from app.config import settings

    if samples is None:
        try:
            samples = json.loads(settings.benchmark_creator_samples_json)
        except (ValueError, TypeError):
            samples = []
        if not isinstance(samples, list):
            samples = []

    cutoffs = settings.benchmark_fan_cutoffs
    if len(cutoffs) != 3 or tuple(sorted(set(cutoffs))) != cutoffs or cutoffs[0] <= 0:
        raise ValueError("对标达人粉丝分档必须为三个递增正整数")
    rows = [{"tier": name, "fans_min": lo, "fans_max_exclusive": hi, "samples": []}
            for name, lo, hi in zip(("起步", "潜力", "中腰部", "头部"), (0, *cutoffs), (*cutoffs, None))]
    # The caller must supply independent, provenance-bearing author rows, not product rows.
    by_id = {}
    for item in samples:
        if not isinstance(item, dict):
            continue
        identifier = item.get("author_id")
        source = item.get("source")
        fans = item.get("fan_count")
        if not identifier or not isinstance(source, str) or not source.strip() or type(fans) is not int or fans < 0:
            continue
        identity = (str(item.get("platform") or "douyin"), str(identifier))
        clean = {"author_id": str(identifier), "name": str(item.get("name") or ""), "source": source, "fan_count": fans}
        by_id.setdefault(identity, []).append(clean)
    for identity, records in sorted(by_id.items()):
        if len({r["fan_count"] for r in records}) != 1:
            continue
        item = min(records, key=lambda r: (r["source"], r["name"]))
        rows[sum(item["fan_count"] >= boundary for boundary in cutoffs)]["samples"].append(item)
    return rows


def talent_tiers(products: list[Product], gates: dict[str, dict]) -> list[dict]:
    """达人分层分派建议（只给判断依据，人员由团队填写）。"""
    rows: list[dict] = []
    tiers = [
        ("头部", "3-5 人", "认知度高、转化稳、佣金偏低", "撑 GMV 与权重", "讲信任与长期使用，弱促销"),
        ("腰部", "约 10 人", "近7天放量、关联达人还不多的空位品", "吃时间差", "讲新发现与实测过程"),
        ("新人", "约 10 人", "低竞争、高佣金、低客单", "跑出单量与权重", "讲容错、好上手、价格门槛低"),
    ]
    for name, scale, pick, goal, focus in tiers:
        matched = []
        for p in products:
            g = gates.get(p.full_name, {})
            level = g.get("competition")
            comm = _commission_num(p.commission_rate)
            if name == "头部" and (level == "拥挤" or (comm is not None and comm < 20)):
                matched.append(p)
            elif name == "腰部" and level == "空位":
                matched.append(p)
            elif name == "新人" and level in ("空位", "拥挤") and (comm is not None and comm >= 15) and p.price and p.price <= 150:
                matched.append(p)
        if not matched:
            matched = products[:1]
        names = "、".join(p.full_name for p in matched[:3])
        rows.append({
            "tier": name, "scale": scale, "pick": pick, "goal": goal, "focus": focus,
            "products": names,
            "reason": f"按竞争度/佣金/客单匹配：{names}（价格缺失的品不进新人档）",
            "cadence": {"头部": "每周 1 条，重质", "腰部": "3 天内跟进，抢空位", "新人": "同品 3 版轮投，7 天内不重复同版"}[name],
            "not_recommend": "合规❌或饱和品不建议本层使用；具体人员能力由团队填写",
        })
    return rows


def rank_candidates(products: list[Product]) -> list[tuple[Product, dict]]:
    """确定性排序：合规/饱和/未达门槛的品不占第一。"""
    scored = []
    for p in products:
        g = four_gates(p)
        penalty = 0
        penalty += {"❌": 100, "🟡": 20, "⚠️": 8, "✅": 0}.get(g["compliance"]["status"], 20)
        penalty += {"❌": 60, "🟡": 15, "⚠️": 6, "✅": 0}.get(g["sell"]["status"], 15)
        penalty += {"❌": 50, "🟡": 10, "⚠️": 5, "✅": 0}.get(g["deliver"]["status"], 10)
        penalty += 30 if g["author"]["pass"] is False else 0
        scored.append((p, g, penalty))
    scored.sort(key=lambda x: (x[2], -(interval_lower(x[0].sales_amount_7d) or 0)))
    return [(p, g) for p, g, _ in scored]
