# -*- coding: utf-8 -*-
"""第 31 轮闭环离线单测：词库闭环 + Plan A/B1/B2/C 渐进选品。

全部使用临时库 / Mock 响应 / 纯本地对象，0 积分、不联网、不启动工作台。
"""
import json
import re
import sqlite3
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.chanmama import client as cm
from app.db.base import ensure_schema
from app.db.init_db import _seed_banned_words
from app.workflow import prompts, rules, sanitize, selection_plan, surfaces, validate
from app.workflow.banned_words import load_patterns
from app.workflow.products import Product, parse_candidates

passed = failed = 0


def check(name, ok, detail=""):
    global passed, failed
    if ok:
        passed += 1
        print("PASS", name)
    else:
        failed += 1
        print("FAIL", name, detail)


conn = sqlite3.connect(":memory:")
conn.row_factory = sqlite3.Row
ensure_schema(conn)
_seed_banned_words(conn)
patterns = load_patterns(conn)

# ---------------------------------------------------------------- ① 词库闭环
RUN31_NAME = "KAZOO/可逐【超值旅行装】可逐KAZOO紧致淡纹冻干法令纹膜 抗皱提拉紧致"
RUN31_EDIT_C = """# 剪辑清单｜KAZOO/可逐紧致淡纹冻干法令纹膜（模板C）
- BGM：轻快治愈系钢琴+吉他轻扫，前 3 秒音量压低至 -18dB 做氛围铺垫
- BGM：轻快治愈系钢琴+吉他正式起拍（3s 处 fade in 至 -12dB）
- BGM：轻快治愈系持续（-12dB），节奏不变
- BGM：轻快治愈系持续（-12dB），节奏不变
- BGM：轻快治愈系收尾（50s 处 fade out 至 -20dB）
- BGM：轻快治愈系钢琴+吉他，全程贯穿
| BGM01 | 轻快治愈系钢琴+吉他 BGM | 全片背景音乐 | 复用 |"""
outputs = {
    "edit_list_C": RUN31_EDIT_C,
    "script_final": "【纯口播台词】治疗痘痘三天见效，真的可以试试。",
    "final_deliverable": "花字：治愈肌肤问题；口播：这支药妆很好用。",
    "script_variants": "===== A 版 =====\n【纯口播台词】这条能去红血丝。",
}
extras = {"variants": {"A": "【纯口播台词】这条能去红血丝。"}}
fixes = sanitize.sanitize_outputs(
    outputs, extras, protect=[RUN31_NAME, "KAZOO/可逐紧致淡纹冻干法令纹膜"], patterns=patterns
)
check("06 剪辑方案 7 处「治愈系」被自动改写",
      "治愈" not in outputs["edit_list_C"] and "温暖系" in outputs["edit_list_C"],
      outputs["edit_list_C"][:120])
check("措辞闸日志记录了 B 类改写",
      any(f["from"] == "治愈系" for f in fixes), str(fixes))
report = sanitize.final_guard(outputs, extras, patterns=patterns,
                              protect=[RUN31_NAME])
check("静默自检清除脚本/花字/汇总中的 B 类词",
      all("治愈" not in outputs[k] and "治疗" not in outputs[k] and "药妆" not in outputs[k]
          for k in ("script_final", "final_deliverable", "script_variants"))
      and report["clean"], str(report))
product31 = Product(title=RUN31_NAME, commission_rate="25%",
                    sales_amount_7d="25w~50w", author_channel_sales_7d="10w~20w")
hits = surfaces.scan_surfaces(product31, outputs, patterns)["hits"]
check("09 章复扫 B 类红线归零",
      not [h for h in hits if str(h.get("category", "")).startswith("B")],
      str([h for h in hits if str(h.get("category", "")).startswith("B")]))

for node in ("rewrite", "tpl_a", "tpl_b", "tpl_c"):
    spec = prompts.NODE_PROMPTS[node]
    variables = set(re.findall(r"\{\{(\w+)\}\}", spec["system"] + spec["user"]))
    ctx = {v: "" for v in variables}
    system = prompts.messages_for(node, ctx)[0]["content"]
    check(f"04/06 生成提示词前置注入 B 类禁用约束：{node}",
          prompts.B_BAN_RULE in system and "治愈" in system)

run31_script = "【纯口播台词】这就是可逐这款冻干法令纹膜，旅行装放包里不占地方。"
check("第31轮品名误判修复：冻干法令纹膜通过校验",
      validate.check_main_name(run31_script, RUN31_NAME, "script_final") == [],
      str(validate.check_main_name(run31_script, RUN31_NAME, "script_final")))

# ---------------------------------------------------------------- ② Plan A/B1/B2
def mk(name, rate, sales="10w~20w", video="2w~3w"):
    return Product(
        title=name, commission_rate=f"{rate}%", confirmed_commission_rate=f"{rate}%",
        sales_amount_7d=sales, author_channel_sales_7d=video,
        filing_no="粤G妆网备字20260001", selling_points=[],
        promotion_id=name, product_id=name,
    )


gates = {p.full_name: rules.four_gates(p) for p in [
    mk("十五点", 15, "1w~2w"), mk("十四点", 14), mk("十三点五", 13.5),
    mk("十二点", 12), mk("九点五", 9.5), mk("低销", 15, "8000~9000"),
    mk("无视频", 15, "10w~20w", "0"),
]}

b1 = selection_plan.select_plan(
    [mk("十五点", 15, "1w~2w"), mk("十四点", 14)],
    gates, min_sales=25000, min_commission=15,
)
check("Plan B1：佣金严卡 15%，销售额放宽至 1w",
      b1.plan == "B1" and [p.title for p in b1.products] == ["十五点"]
      and "Plan B1" in b1.notice and "10000" in b1.notice,
      b1.notice)

b2 = selection_plan.select_plan(
    [mk("十三点五", 13.5), mk("十二点", 12), mk("九点五", 9.5)],
    gates, min_sales=25000, min_commission=15,
)
check("Plan B2：选低于 15% 但最接近 15% 的商品（最多 3 款）",
      b2.plan == "B2" and b2.products[0].title == "十三点五"
      and len(b2.products) <= 3
      and "13.5" in b2.notice and "Plan B2" in b2.notice,
      b2.notice + " / " + str([p.title for p in b2.products]))
check("Plan B2：低于 10% 佣金坚决淘汰",
      all(p.title != "九点五" for p in b2.products), str(b2.as_dict()))

# 首轮 50 条只请求一次；Plan A 池空、弹性池保留 13.5% 品。
conn2 = sqlite3.connect(":memory:")
conn2.row_factory = sqlite3.Row
ensure_schema(conn2)
conn2.execute("INSERT INTO settings(key,value) VALUES('chanmama_min_commission','15')")
conn2.execute("INSERT INTO settings(key,value) VALUES('chanmama_min_sales_amount','25000')")
conn2.commit()
rows = []
for i in range(50):
    rows.append({
        "商品的标题": f"同池品{i}", "商品 ID": f"p{i}", "product_id": f"p{i}",
        "蝉选佣金比例": "13.5" if i < 20 else "9",
        "周期内销售额": "10w~20w", "周期内销量": "1000~2000",
        "周期内的视频销售额": "2w~3w", "周期内视频销量": "100~200",
    })
client = cm.ChanmamaClient(conn2)
post_calls = []


def fake_post(cfg, api, query, timeout, connection=None):
    post_calls.append((api, dict(query)))
    return {"code": 0, "data": {"data": {"list": rows}}}


client._post = fake_post
client._precise_category_id = lambda *a: "cat3"
client._category_id = lambda *a: "cat3"
fetch_params = {"precise": "", "category": "美妆护肤", "price_range": "39-159元",
                "rank": "video", "period": "week"}
strict = client._fetch_live({"api_key": "fake"}, fetch_params, 1.0, conn2)
flex = parse_candidates(json.dumps(fetch_params["_flex_candidates"], ensure_ascii=False))
b2_from_first_fetch = selection_plan.select_plan(flex, min_sales=25000, min_commission=15)
check("Plan A 归零时 0 积分复用首轮 50 条",
      not strict and len(flex) == 20 and len(post_calls) == 1
      and b2_from_first_fetch.plan == "B2"
      and b2_from_first_fetch.products[0].commission_rate == "13.5%",
      f"strict={len(strict)} flex={len(flex)} calls={len(post_calls)} {b2_from_first_fetch.notice}")

# ---------------------------------------------------------------- ③ 硬底线淘汰
floor_pool = [mk("九点五", 9.5), mk("低销", 15, "8000~9000"),
              mk("无视频", 15, "10w~20w", "0")]
floor_decision = selection_plan.select_plan(floor_pool, gates, min_sales=25000, min_commission=15)
check("低佣/低销/无视频在 B/C 中仍被淘汰",
      floor_decision.exhausted and not floor_decision.products
      and floor_decision.as_dict()["rejection_distribution"] == {
          "commission_below_minimum": 1, "sales_below_minimum": 1, "video_no_orders": 1}
      and len(floor_decision.as_dict()["suggestions"]) == 3,
      str(floor_decision.as_dict()))

# ---------------------------------------------------------------- ④ Plan C
inp = SimpleNamespace(
    category="美妆护肤", target_categories="", selection_criteria="贴片面膜，近7天，佣金15%",
    sub_category="贴片面膜", ranking_keyword="", filter_sales_period="近7天",
    filter_price_range="39-159元", filter_efficacy="", price_is_default="",
)


class StubClient:
    def __init__(self):
        self.calls = []

    def get_candidates(self, **kwargs):
        self.calls.append(kwargs)
        return cm.ChanmamaResult(products=[mk("大类高佣", 16)], source="plan_c_stub")


stub = StubClient()
plan_c_result = cm.resolve_plan_c(inp, conn2, client=stub, allow_live=True)
check("Plan C 仅一次回退一级大类 8",
      len(stub.calls) == 1
      and stub.calls[0]["category_id_override"] == "8"
      and stub.calls[0]["relaxed_gate"] is True
      and stub.calls[0]["precise"] == ""
      and stub.calls[0]["cache_suffix"] == "plan_c",
      str(stub.calls))
c_decision = selection_plan.select_plan(
    plan_c_result.products, min_sales=25000, min_commission=15, prefix="C"
)
check("Plan C 重拉后按 A→B 重筛",
      c_decision.plan == "C_A" and "Plan A" in c_decision.notice
      and plan_c_result.products[0].title == "大类高佣",
      c_decision.notice)
exhausted_c = selection_plan.select_plan([], prefix="C")
check("Plan C 触底给明确放宽建议",
      exhausted_c.exhausted and "无可用快照" in exhausted_c.suggestion)

# Plan C 真实客户端参数：佣金查参降到 10-，排序仍为 duration_aweme_amount。
c_params = {"precise": "", "category": "美妆护肤", "price_range": "39-159元",
            "rank": "video", "period": "week", "relaxed_gate": True,
            "category_id_override": "8"}
c_calls = []
client2 = cm.ChanmamaClient(conn2)


def fake_post_c(cfg, api, query, timeout, connection=None):
    c_calls.append((api, dict(query)))
    return {"code": 0, "data": {"data": {"list": [{
        "商品的标题": "大类13点5", "商品 ID": "c1", "product_id": "c1",
        "蝉选佣金比例": "13.5", "周期内销售额": "1w~2w",
        "周期内销量": "100~200", "周期内的视频销售额": "5000~1w",
        "周期内视频销量": "50~100",
    }]}}}


client2._post = fake_post_c
client2._precise_category_id = lambda *a: ""
client2._category_id = lambda *a: "8"
client2._fetch_live({"api_key": "fake"}, c_params, 1.0, conn2)
q = c_calls[-1][1]
check("Plan C 接口查参 10- + 视频销售额倒序 + 大类 8",
      q["mulit_commission_rate"] == "10-" and q["sort"] == "duration_aweme_amount"
      and q["multi_category_id"] == "8" and "most_volume" not in q,
      str(q))

# 看板顶部必须展示选品决策（Plan B/C 触发时尤其不能藏在日志里）。
from app.board.render import render_board

board_result = {
    "selection": {"primary": product31.as_dict(), "backups": [],
                  "opportunities": [], "risks": []},
    "outputs": {},
    "extras": {"selection_decision": b2.as_dict()},
    "data_source": {"mode": "chanmama", "note": "离线单测"},
}
board = render_board(board_result, SimpleNamespace(primary=product31, backups=[]))
check("看板顶部「选品决策」展示 Plan B 告知文案",
      "选品决策" in board["dashboard_html"] and b2.notice in board["dashboard_html"],
      board["dashboard_html"][:200])

conn.close()
conn2.close()
print(f"\n通过 {passed} 项，失败 {failed} 项（临时库 / Mock，0 积分）")
sys.exit(1 if failed else 0)
