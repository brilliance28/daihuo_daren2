# -*- coding: utf-8 -*-
"""SOP v2.0 对齐自测：准入闸 / 限制清单 / 口径声明 / 交付回流 / 顺序。

不联网、不消耗积分；用纯函数与源码断言验证新增约束确实落地。
"""
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import app.config as cfg

TMP = Path(tempfile.mkdtemp(prefix="wb-sopv2-"))
cfg.settings.data_dir = TMP
cfg.settings.db_path = TMP / "workbench.db"
cfg.settings.jwt_secret_file = TMP / ".jwt.key"
cfg.settings.fernet_key_file = TMP / ".fernet.key"

from app.db.base import connect  # noqa: E402
from app.db.init_db import init_db  # noqa: E402
from app.chanmama import client as cm  # noqa: E402
from app.chanmama import videos as v  # noqa: E402
from app.workflow.admission import evaluate_admission, format_admission_facts  # noqa: E402
from app.workflow.banned_words import load_patterns, screen  # noqa: E402
from app.workflow.products import Product  # noqa: E402
from app.workflow.prompts import NODE_PROMPTS  # noqa: E402

passed = failed = 0


def check(name: str, ok: bool, detail: str = "") -> None:
    global passed, failed
    if ok:
        passed += 1
        print(f"PASS {name}")
    else:
        failed += 1
        print(f"FAIL {name} — {detail}")


init_db()
conn = connect()
os.environ.setdefault("CMM_API_KEY", "unit-test-key")

# ---------- 商品准入闸 ----------
risky = Product(
    title="某品牌素颜霜 养肤修颜 美白提亮",
    brand="某品牌",
    price=0,
    commission_rate="5%",
    open_commission="5%",
    cmm_commission="0%",
    filing_no="",
    main_efficacy="美白提亮、紧致",
    selling_points=["美白", "提亮肤色", "紧致"],
    good_rate="92.16",
    shop_score="4.5",
    coupon_activity="券满60减40",
)
warn = evaluate_admission(risky, mode="sample")
check("样例模式不阻断", warn["blocked"] is False, str(warn["summary"]))
check("样例模式输出限制清单", len(warn["restrictions"]) >= 3, str(warn["restrictions"]))
check("样例模式输出商家核实清单", len(warn["merchant_checklist"]) >= 2, str(warn["merchant_checklist"]))
check("备案号为空禁用功效", any("禁用一切功效表述" in x for x in warn["restrictions"]), str(warn["restrictions"]))
check("D 类词无特妆证禁用", any("无特妆证" in x for x in warn["restrictions"]), str(warn["restrictions"]))
check("E 类词降级体感", any("降级为个人体感表述" in x for x in warn["restrictions"]), str(warn["restrictions"]))
check("佣金不达标进限制清单", any("低于 15% 门槛" in x or "实际结算佣金率未确认" in x for x in warn["restrictions"]), str(warn["restrictions"]))
check("到手价缺失不得虚构", any("不得虚构具体到手价" in x for x in warn["restrictions"]), str(warn["restrictions"]))

# 佣金率未核实（低于门槛/缺口径）：2026-12-06 新规格——只进商家清单，不阻断；
# 仅「已核实佣金率 <15%」或备案/特妆证确认为空才阻断。
conflict_only = Product(title="某品牌保湿面霜", brand="某品牌", price=0,
                        commission_rate="20%", open_commission="5.00", open_commission_unit="元",
                        cmm_commission="20%", filing_no="", selling_points=[])
strict = evaluate_admission(conflict_only, mode="chanmama", gate_mode="strict")
check("已核实佣金率20%不阻断（公开佣金额不再判冲突）", strict["blocked"] is False, str(strict["summary"]))
low_rate = Product(title="某品牌保湿面霜", brand="某品牌", price=0,
                   commission_rate="5%", cmm_commission="5%",
                   chanxuan_commission_rate="5%", confirmed_commission_rate="5%",
                   filing_no="", selling_points=[])
low = evaluate_admission(low_rate, mode="chanmama", gate_mode="strict")
check("已核实佣金率低于15%阻断", low["blocked"] is True, str(low["summary"]))
no_rate = Product(title="某品牌保湿面霜", brand="某品牌", price=0,
                  commission_rate="", public_commission_amount="5.00",
                  open_commission="5.00", open_commission_unit="元",
                  filing_no="", selling_points=[])
unverified = evaluate_admission(no_rate, mode="chanmama", gate_mode="strict")
check("佣金率未核实不阻断只进商家清单", unverified["blocked"] is False and any("佣金率截图" in x for x in unverified["merchant_checklist"]), str(unverified["summary"]))

# 备案号为空但无佣金冲突：没拉基础信息时只提示，拉到且为空才阻断
no_cert = Product(title="某品牌保湿面霜", brand="某品牌", price=0,
                  commission_rate="20%", open_commission="20%", cmm_commission="20%",
                  filing_no="", selling_points=[])
loose = evaluate_admission(no_cert, mode="chanmama", gate_mode="strict")
check("未拉基础信息时备案为空仅提示", loose["blocked"] is False, str(loose["summary"]))
verified_block = evaluate_admission(no_cert, mode="chanmama", gate_mode="strict",
                                   basic_info_verified=True)
check("基础信息已核实为空才阻断", verified_block["blocked"] is True, str(verified_block["summary"]))
loose = evaluate_admission(risky, mode="chanmama", gate_mode="warn")
check("实时提示模式不阻断", loose["blocked"] is False, str(loose["summary"]))

clean = Product(
    title="某品牌保湿喷雾", brand="某品牌", price=0,
    commission_rate="20%", open_commission="20%", cmm_commission="20%",
    filing_no="粤G妆网备字2024XXXXXX", main_efficacy="", selling_points=[],
    coupon_activity="以活动页为准",
)
ok = evaluate_admission(clean, mode="chanmama", gate_mode="strict")
check("材料齐全不阻断", ok["blocked"] is False, str(ok["summary"]))
facts = format_admission_facts(ok)
check("限制清单可注入提示词", "【商品准入闸限制清单" in facts and "商家核实清单" in facts, facts[:200])

# ---------- 五类词补齐 ----------
patterns = load_patterns(conn)
check("词库含 A 类完全不", any("完全不" in p["pattern"] for p in patterns), "")
check("词库含 C 类素颜神器", any("素颜神器" in p["pattern"] for p in patterns), "")
check("词库含 C 类妈生好皮", any("妈生好皮" in p["pattern"] for p in patterns), "")
hits = screen("完全不用担心卡粉搓泥，素颜神器，妈生好皮", patterns)
check("SOP 实证违规词能命中", len(hits) >= 3, str(hits))

# ---------- 提示词：不编造价格 / 8 小节 / 8 变量 ----------
all_prompt = "".join(v["system"] + v["user"] for v in NODE_PROMPTS.values())
check("提示词不再声称 API 未接入", "尚未接入" not in all_prompt, "")
check("提示词允许待核对价格", "待核对（接口未返回）" in all_prompt, "")
check("提示词不再强制 129 元", "129 元" not in all_prompt, "")
check("拆解要求 8 小节", "严格 8 个【】小节" in NODE_PROMPTS["breakdown"]["system"], "")
check("拆解要求决策障碍清单", "决策障碍与可迁移判定" in NODE_PROMPTS["breakdown"]["system"], "")
check("拍摄要求 8 变量锁定", "8 变量锁定表" in NODE_PROMPTS["shooting"]["system"], "")
check("拍摄要求覆盖三套模板", "服务于哪套模板" in NODE_PROMPTS["shooting"]["system"], "")

# ---------- 步骤顺序：剪辑骨架先于拍摄单 ----------
run_src = (ROOT / "app/workflow/run.py").read_text(encoding="utf-8")
check("templates 调用早于 shooting", run_src.find("step_templates.build_templates") < run_src.find("step_shooting.shooting_guide"), "")
check("准入闸在脚本之前", run_src.find("evaluate_admission") < run_src.find("step_script.rewrite_script"), "")
check("终稿含口径声明", "口径声明与数据红线" in run_src, "")
check("终稿含交付回流", "交付清单与效果回流" in run_src, "")

# ---------- 看板：准入闸 + 口径 + 交付回流 ----------
tpl = (ROOT / "app/board/templates/board.html.j2").read_text(encoding="utf-8")
check("看板含准入闸卡片", 'id="s9"' in tpl and "限制清单" in tpl, "")
check("看板含口径与回流卡片", 'id="s10"' in tpl and "运营人工复盘表" in tpl, "")

# ---------- 视频详情：决策障碍线索 ----------
detail = {"data": {"data": {
    "视频脚本文案": "为什么面膜这么难受？",
    "视频信息": {
        "评论热词": [{"word": "广告"}, {"word": "买了"}],
        "看后搜小蓝词": ["咖啡因面膜", "面膜测评"],
        "视频评论": [{"评论内容": "黄皮能用吗？"}, {"评论内容": "好看"}],
    },
}}}
script, hot, blue, questions = v._extract_detail_extras(detail)
check("详情提取脚本文案", "为什么面膜" in script, script)
check("详情提取评论热词", "广告" in hot, str(hot))
check("详情提取小蓝词", "咖啡因面膜" in blue, str(blue))
check("详情提取高频疑问", any("黄皮" in q for q in questions), str(questions))
sample = {"title": "样本", "comment_hotwords": ["广告"], "blue_words": ["咖啡因面膜"], "comment_questions": ["黄皮能用吗？"]}
clues = v.build_method_clues([sample])
check("手法线索卡含决策障碍", "决策障碍线索" in clues, clues[:300])

# ---------- 客户端映射备案号/好评率 ----------
client_src = (ROOT / "app/chanmama/client.py").read_text(encoding="utf-8")
check("实时商品映射备案号", "备案号（仅美妆）" in client_src, "")
check("基础信息接口单独拉取", "product_basic_info" in client_src and "fetch_basic_info" in client_src, "")


def _fake_post(cfg, api, query, timeout):
    if api == "product_basic_info":
        return {"data": {"data": {
            "商品": {"备案号（仅美妆）": "粤G妆网备字2024XXXXXX", "公开佣金": "20.00"},
            "其他信息": {"好评率": 92.85, "服务保障": ["7天无理由退货"]},
            "蝉选信息": {"蝉选佣金": "20"},
            "商品的优惠券列表": "券满60减40",
        }}}
    return {"data": {"data": {"list": []}}}


basic = cm.fetch_basic_info("PID-1", conn, post_fn=_fake_post)
check("基础信息提取备案号", basic.get("filing_no") == "粤G妆网备字2024XXXXXX", str(basic))
check("基础信息提取好评率", basic.get("good_rate") == 92.85, str(basic))
check("基础信息提取优惠券", "券满60减40" in str(basic.get("coupon_activity")), str(basic))
check("基础信息缺失返回空", cm.fetch_basic_info("", conn, post_fn=_fake_post) == {}, "")

# ---------- 环节⑤ 三套模板 SOP 规格 ----------
prompts_src = (ROOT / "app/workflow/prompts.py").read_text(encoding="utf-8")
check("三套模板均含 PR 工程适配说明", prompts_src.count("PR 工程适配说明") >= 3,
      str(prompts_src.count("PR 工程适配说明")))
check("三套模板均要求 2 个核心转化帧", prompts_src.count("2 个核心转化帧") >= 3,
      str(prompts_src.count("2 个核心转化帧")))
check("三套模板均要求素材需求清单", prompts_src.count("素材需求清单") >= 3,
      str(prompts_src.count("素材需求清单")))
check("转化帧角标禁用功效词", "角标只用中性描述，不得写功效词" in prompts_src, "")

# ---------- 积分不足的可操作提示 ----------
client_src = (ROOT / "app/chanmama/client.py").read_text(encoding="utf-8")
check("积分不足给出切换样例模式指引",
      "积分不足" in client_src and "测试样例模式" in client_src, "")
check("权限不足给出权限检查指引",
      "权限不足" in client_src and "权限检查" in client_src, "")

conn.close()
print(f"\n通过 {passed} 项，失败 {failed} 项（临时库：{TMP}）")
raise SystemExit(1 if failed else 0)
