# -*- coding: utf-8 -*-
"""商品准入闸（SOP v2.0 环节①·5，阻断式）。

目的不是改文案，而是先确认「我能说什么」：
备案号 / 特妆证 / 功效报告 / 实际结算佣金 / 标题自带功效词 /
好评率与体验分 / 活动机制，逐项给出通过、待核实或阻断结论，
并输出**限制清单**供脚本与措辞闸消费。

数据纪律：只读商品结构化字段，不推断、不补值。接口没返回就写
“待核实”，不把区间值或上限标识当精确数值。
"""
from __future__ import annotations

from app.workflow.rules import (
    A_WORDS,
    B_WORDS,
    D_WORDS,
    E_WORDS,
    _commission_num,
    _hits,
)


class AdmissionBlocked(Exception):
    """准入闸未通过：不得进入脚本/拍摄/剪辑环节。"""


def _field(p, name: str, default=""):
    return getattr(p, name, default)


def _truthy(value: object) -> bool:
    s = str(value or "").strip()
    return bool(s) and s.lower() not in ("-", "null", "none", "暂无", "0", "无")


def _num(value: object):
    try:
        if value is None or not str(value).strip() or str(value).strip().lower() in ("暂无", "未返回", "—", "-"):
            return None
        return float(str(value).replace("%", "").strip())
    except (TypeError, ValueError):
        return None


def evaluate_admission(p, mode: str = "sample", gate_mode: str = "strict",
                       basic_info_verified: bool = False, *, selection_v2=False, min_commission=15.0) -> dict:
    """评估单个商品准入。返回结构化结论。

    mode=sample（测试样例）只提示不阻断，保证离线演练可跑通；
    mode=chanmama 且 gate_mode=strict 时，备案/特妆证确认为空、或已核实佣金率
    低于 15% 会阻断；佣金率未核实（未参加蝉选）只进商家清单，不阻断。
    basic_info_verified：是否已成功拉取 product_basic_info。基础信息接口没拉到时，
    备案号/特妆证为空属于“无法核实”而非“确认为空”，只提示进商家核实清单，不阻断，
    避免因为接口没返回就把所有实时单拦死。
    """
    strict = mode == "chanmama" and str(gate_mode or "strict").lower() == "strict"
    title = " ".join([
        str(_field(p, "title", "") or ""),
        str(_field(p, "main_efficacy", "") or ""),
        " ".join(str(x) for x in (_field(p, "selling_points", []) or [])),
    ])
    d_hits = _hits(title, D_WORDS)
    b_hits = _hits(title, B_WORDS)
    e_hits = _hits(title, E_WORDS)
    a_hits = _hits(title, A_WORDS)

    checks: list[dict] = []
    restrictions: list[str] = []
    merchant: list[str] = []

    # 1 备案号
    filing = str(_field(p, "filing_no", "") or "").strip()
    ok_filing = _truthy(filing)
    filing_known = basic_info_verified
    checks.append({
        "item": "备案号", "value": filing or ("已拉取基础信息但为空" if filing_known else "基础信息接口未返回/为空"),
        "status": "通过" if ok_filing else ("确认为空" if filing_known else "待核实"),
        "action": "已确认" if ok_filing else (
            "基础信息已核实为空：禁用一切功效表述，进商家核实清单"
            if filing_known else "基础信息未拉到：向商家索取备案编号与药监局查询截图后再定"
        ),
    })
    if not ok_filing:
        restrictions.append(
            "备案号未核实：本次脚本禁用一切功效表述，只写个人体感与使用场景。"
            + ("基础信息已确认为空。" if filing_known else "基础信息接口未返回，先补核实。")
        )
        merchant.append("提供国产普通化妆品备案编号、国家药监局查询截图与包装实拍图。")

    # 2 特妆证：标题/卖点出现 D 类词即需注册证
    cert = str(_field(p, "special_cert_no", "") or "").strip()
    need_cert = bool(d_hits)
    cert_known = basic_info_verified
    ok_cert = (not need_cert) or _truthy(cert)
    checks.append({
        "item": "特妆证", "value": cert or ("命中 D 类词但未返回注册证号" if need_cert else "不涉及特殊化妆品宣称"),
        "status": "通过" if ok_cert else ("确认为空" if cert_known else "待核实"),
        "action": "已确认" if ok_cert else (
            "基础信息已核实无注册证：禁用对应宣称，不得换近义词"
            if cert_known else "基础信息未拉到：向商家索取特殊化妆品注册证后再定"
        ),
    })
    if need_cert and not _truthy(cert):
        restrictions.append(
            "D 类词（" + "、".join(d_hits) + "）无特妆证：一律禁用，且不得换近义词。"
            + ("基础信息已确认为空。" if cert_known else "基础信息接口未返回，需商家补注册证。")
        )
        merchant.append("确认是否属于特殊化妆品；如是，提供注册证号与复印件。")

    # 3 功效报告：E 类词无报告降级为体感
    report = str(_field(p, "efficacy_report_status", "") or "").strip()
    has_report = _truthy(report) and "无" not in report and "未提供" not in report
    if e_hits and not has_report:
        restrictions.append(
            "E 类词（" + "、".join(e_hits) + "）无对应功效评价报告：一律降级为个人体感表述，"
            "只用「我自己用下来觉得…」「我上脸看着…」「我摸着…」。"
        )
        merchant.append("如脚本需保留上述功效，提供化妆品功效评价报告首页与结论页；否则书面确认不宣称。")
    checks.append({
        "item": "功效报告", "value": report or ("命中 E 类词，报告状态未确认" if e_hits else "脚本未使用需报告功效"),
        "status": "通过" if (not e_hits or has_report) else "待商家核实",
        "owner": "商家" if e_hits and not has_report else "",
        "action": "按证据口径执行" if (not e_hits or has_report) else "商家补功效报告；核实前降级为个人体感表述",
    })

    # 4 佣金：以「已核实佣金率」为准（蝉选口径，%）。
    # 2026-12-06 修正：商品公开佣金的单位是元（单件预估佣金金额），不是率；
    # 接口不返回公开佣金率。旧的「公开 vs 蝉选差值≥5 判冲突」是拿元减 %，
    # 在真实数据下 100% 误判。现在：
    #   - 采用 confirmed/commission_rate ≥ 15% 判通过；
    #   - 未核实（未参加蝉选、无任何率）→ 待核实，进商家清单，不阻断；
    #   - 公开佣金金额与蝉选率的差异不再算冲突（单位不同，无比较意义）。
    v2_nonblocking_notes: list[str] = []
    if selection_v2:
        from app.workflow import qualification
        allow_pending = str(_field(p, "selection_status", "") or "") == "pending_verification"
        v2_reasons = qualification.rejection_details(
            p, None, min_commission, demo=mode == "sample",
            allow_pending_commission=allow_pending)
        v2_reasons = {k: v for k, v in v2_reasons.items() if k.startswith(("commission", "search_commission", "compliance"))}
        if (allow_pending and "commission_missing" in v2_reasons
                and "search_commission_missing" not in v2_reasons
                and "commission_below_minimum" not in v2_reasons):
            v2_nonblocking_notes.append(v2_reasons.pop("commission_missing"))
        conf_rate = qualification._commission_baseline(p)
        if conf_rate is None and mode == "sample" and not p.data_source and not p.search_commission_status:
            conf_rate = qualification._rate(p.commission_rate)
        # 若商品已确认处于蝉选高佣生效状态（jx_status == 2 / is_chanxuan_high_commission == True），
        # 且活动/蝉选高佣率满足门槛，则准入闸按生效的蝉选高佣率放行，同时保留常规低佣落差提醒，避免误杀真高佣爆款。
        is_cx_high = bool(_field(p, "is_chanxuan_high_commission", False)) or str(_field(p, "jx_status", "")).strip() == "2"
        act_rate = (
            qualification._rate(_field(p, "activity_commission_rate", ""))
            or qualification._rate(_field(p, "chanxuan_commission_rate", ""))
            or qualification._rate(_field(p, "cmm_commission", ""))
        )
        eff_floor = min_commission if min_commission is not None else 15.0
        if is_cx_high and act_rate is not None and act_rate >= eff_floor and conf_rate is not None and conf_rate < eff_floor:
            v2_reasons.pop("commission_below_minimum", None)
            v2_nonblocking_notes.append(
                f"常规公开佣金率仅 {conf_rate:g}%，当前靠蝉选高佣 {act_rate:g}% 达标；开拍前务必核实活动高佣有效期与适用门槛。"
            )
            merchant.append("常规公开佣金率低于门槛，开拍前需向商家或蝉选团长确认活动高佣到期时间。")
            conf_rate = act_rate
            cx_high_override = True
        else:
            cx_high_override = False
    else:
        v2_reasons = {}
        conf_rate = _commission_num(_field(p, "commission_rate", ""))
        cx_high_override = False
    floor = min_commission if selection_v2 else 15
    too_low = conf_rate is not None and floor is not None and conf_rate < floor
    rate_basis = ("蝉选高佣生效口径" if cx_high_override else ("常规公开口径" if selection_v2 else "蝉选口径"))
    pub_amt = str(_field(p, "public_commission_amount", "") or "").strip()
    ok_c = conf_rate is not None and not too_low
    checks.append({
        "item": "佣金",
        "value": (
            f"已核实佣金率 {conf_rate:g}%（{rate_basis}）" if conf_rate is not None
            else f"佣金率待核实（公开单件佣金 {pub_amt or '暂无'} 元，金额不能作为比例）"
        ),
        "status": "通过" if ok_c else "待核实",
        "action": "已确认" if ok_c else (
            f"佣金率低于 {floor:g}% 门槛：不进排产" if too_low
            else "无已核实佣金率：先找商家确认实际结算比例，CTA 不承诺具体收益金额"
        ),
    })
    if too_low:
        restrictions.append(f"已核实佣金率 {conf_rate:g}% 低于 {floor:g}% 门槛：不进排产，先与商家确认结算口径。")
        merchant.append("提供精选联盟后台佣金设置截图（含商品 ID 与截图时间），书面说明实际结算比例及是否扣平台点。")
    elif conf_rate is None:
        restrictions.append("实际结算佣金率未确认：不得按单一口径测算收益，CTA 不得承诺具体优惠金额。")
        merchant.append("确认是否参加蝉选高佣计划并提供后台佣金率截图；未参加则书面说明实际结算比例及是否扣平台点。")

    # 5 标题自带功效词
    title_hits = d_hits + b_hits + e_hits + a_hits
    checks.append({
        "item": "商品标题自带表述", "value": "、".join(title_hits) or "未命中",
        "status": "待商家核实" if title_hits else "通过",
        "owner": "商家" if title_hits else "",
        "action": "商家核实标题表述依据；列入限制清单，脚本不得延展使用" if title_hits else "无额外限制",
    })
    if title_hits:
        restrictions.append("商品标题自带「" + "、".join(title_hits) + "」：仅为商品原文，脚本不得延展为新功效承诺。")
        merchant.append("核实商品标题所含表述的依据及允许使用的口径。")

    # 6 好评率 / 体验分
    good = _num(_field(p, "good_rate", ""))
    score = _num(_field(p, "shop_score", ""))
    # 0 / 0.0 为接口缺值占位，不作为有效评分；其余数值按真实数据判定。
    if good == 0:
        good = None
    if score == 0:
        score = None
    low = (good is not None and good < 95) or (score is not None and score < 4.5)
    good_text = f"{good:g}%" if good is not None else "暂无"
    score_text = f"{score:g}" if score is not None else "暂无"
    checks.append({
        "item": "好评率 / 体验分", "value": f"好评率 {good_text} / 体验分 {score_text}",
        "status": "偏低" if low else "通过",
        "action": "模板 B 测评答疑型必做，正面回应差评集中问题" if low else "常规执行",
    })

    # 7 活动机制 / 到手价
    promo = str(_field(p, "coupon_activity", "") or "").strip()
    price = _num(_field(p, "price", ""))
    if price is None or price <= 0:
        restrictions.append(
            "接口未返回到手价：字幕/口播只写活动机制（以页面实时为准），不得虚构具体到手价。"
        )
    checks.append({
        "item": "活动机制与实时到手价", "value": promo or "接口未返回活动机制",
        "status": "待达人/运营开拍前核对商品页",
        "owner": "达人/运营",
        "action": "达人/运营开拍前核对商品页活动与实时到手价；无已核对价格时不在口播或字幕报具体价",
    })

    # 只有“已核实为空”才阻断；接口没拉到属于无法核实，只提示进商家清单。
    # 佣金阻断条件（2026-12-06）：仅当已核实佣金率 <15% 时阻断；未核实不阻断。
    commission_block = too_low
    if v2_nonblocking_notes:
        restrictions.extend(v2_nonblocking_notes)
    if v2_reasons:
        restrictions.extend(v2_reasons.values())
    blocked = bool(v2_reasons) or strict and (
        (not selection_v2 and filing_known and not ok_filing)
        or (cert_known and need_cert and not _truthy(cert))
        or commission_block
    )
    if not blocked and not strict and (not ok_filing or not ok_c or (need_cert and not _truthy(cert))):
        status = "待核实（样例/提示模式不阻断）"
    else:
        status = "阻断" if blocked else ("通过" if all(
            c["status"] in ("通过", "降级") for c in checks) else "待核实")

    if not restrictions:
        restrictions.append("本次未发现准入限制；发布前仍需人工终审。")
    if not merchant:
        merchant.append("无需商家补充材料。")

    summary = (
        f"商品准入闸：{status}｜备案号：{'有' if ok_filing else '待核实'}｜"
        f"特妆证：{'通过' if ok_cert else '待核实'}｜"
        f"佣金：{'通过' if ok_c else '待核实'}｜"
        f"限制清单 {len(restrictions)} 条｜商家核实 {len(merchant)} 条｜"
        "待达人/运营开拍前核对商品页（活动机制与实时到手价）"
    )
    return {
        "status": status,
        "blocked": blocked,
        "strict": strict,
        "checks": checks,
        "restrictions": restrictions,
        "merchant_checklist": merchant,
        "summary": summary,
        "note": (
            "实时模式严格阻断：备案号/特妆证确认为空、或已核实佣金率低于 15% 不出脚本；佣金率未核实进商家清单。"
            if strict else
            "样例模式或提示模式：只输出核实清单与限制清单，不阻断演示。"
        ),
    }


def format_admission_facts(gate: dict) -> str:
    """注入提示词的限制清单（后端真值）。"""
    return (
        "\n【商品准入闸限制清单（后端真值，硬性）】\n"
        + "\n".join("- " + x for x in (gate.get("restrictions") or []))
        + "\n商家核实清单："
        + "；".join(gate.get("merchant_checklist") or [])
        + "\n以上约束优先于卖点；违反任一条视为不合格。"
    )


def block_message(gate: dict, product_name: str) -> str:
    """阻断时给用户的可执行说明。"""
    return (
        f"商品准入闸未通过：{product_name}。{gate['summary']}\n"
        "请先按商家核实清单补齐备案号/特妆证/佣金口径，或在后台把准入闸切到「提示模式」后再运行。"
        "按 SOP v2.0，准入闸不通过不得进入脚本、拍摄与剪辑环节。"
    )
