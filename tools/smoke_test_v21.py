# -*- coding: utf-8 -*-
"""v2.1 九项零积分回归：全部使用临时库、Mock 响应与源码/渲染断言。"""
import asyncio
import hashlib
import json
import sqlite3
import sys
import time
from pathlib import Path
from unittest.mock import patch

import httpx

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.chanmama import client as cm
from app.chanmama import videos as cv
from app.chanmama.permissions import (OFFICIAL_VIDEO_PRODUCT_RANK, capabilities,
                                      load_snapshot, store_snapshot)
from app.db.base import ensure_schema
from app.workflow.products import Product, merge_product_facts
from app.workflow.qualification import is_qualified, partition, sort_for_stage
from app.workflow import rules, variants, surfaces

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

# 1 动态权限：79/97 与换 Key 自动失效。
p79 = store_snapshot(conn, "key79", {"rights": {f"m{i}": True for i in range(79)}})
p97 = store_snapshot(conn, "key97", {"rights": {**{f"m{i}": True for i in range(79)},
                                                  OFFICIAL_VIDEO_PRODUCT_RANK: True}})
check("79模块快照精确绑定", len(capabilities(conn, "key79")) == 79)
check("97模块解锁官方视频商品榜", OFFICIAL_VIDEO_PRODUCT_RANK in capabilities(conn, "key97"))
check("换Key不串用旧权限", load_snapshot(conn, "key79")["module_count"] == 79
      and OFFICIAL_VIDEO_PRODUCT_RANK not in capabilities(conn, "key79"))
conn.execute("DELETE FROM settings WHERE key LIKE 'chanmama_permission_snapshot_%'"); conn.commit()
check("换Key作废旧快照", load_snapshot(conn, "key97") is None and not capabilities(conn, "key97"))

# 2 搜索池 page=1 全量先过滤再截断（直接验证实际 _fetch_live，Mock _post）。
rows = []
for i in range(50):
    rows.append({"商品的标题": f"商品{i}", "商品 ID": f"id{i}", "product_id": f"id{i}",
                 "蝉选佣金比例": "-" if i < 10 else (10 if i < 20 else 20),
                 "周期内销售额": "1w~2w" if i < 30 else "10w~20w",
                 "周期内销量": "100~200" if i < 30 else "1000~2000",
                 "周期内的视频销售额": "1w~2w" if i < 30 else "10w~20w",
                 "周期内视频销量": "100~200" if i < 30 else "1000~2000"})
conn.execute("INSERT INTO settings(key,value) VALUES('chanmama_min_commission','15.0')"
             " ON CONFLICT(key) DO UPDATE SET value='15.0'")
conn.commit()
client = cm.ChanmamaClient(conn)
calls = []
def fake_post(cfg, api, query, timeout, connection=None):
    calls.append((api, query))
    return {"code": 0, "data": {"data": {"list": rows}}}
client._post = fake_post
client._precise_category_id = lambda *a: "cat3"
client._category_id = lambda *a: "cat3"
params = {"precise": "", "category": "美妆护肤", "price_range": "90.0-110.00元",
          "rank": "video", "period": "week"}
out = client._fetch_live({"api_key": "key79"}, params, 1.0, conn)
check("50条先过滤再截断", params["candidate_filter_stats"]["raw_count"] == 50
      and params["candidate_filter_stats"]["qualified_count"] == 20
      and len(out) == min(20, cm.MAX_CANDIDATES), str(params["candidate_filter_stats"]) + f" out={len(out)}")
check("79模块视频榜降级自定义搜索", calls[-1][0] == "product_library_custom_search_product"
      and calls[-1][1]["page"] == 1 and "sort_type" not in calls[-1][1])
check("15.0佣金格式化为15-且价格整数去.0",
      calls[-1][1]["mulit_commission_rate"] == "15-" and calls[-1][1]["price"] == "90-110",
      str(calls[-1][1]))
check("自定义搜索类型与历史成功快照一致",
      isinstance(calls[-1][1]["day_type"], int) and calls[-1][1]["day_type"] == 7
      and isinstance(calls[-1][1]["multi_category_id"], str)
      and calls[-1][1]["multi_category_id"] == "176"
      and calls[-1][1]["sort"] == "duration_aweme_amount"
      and "most_volume" not in calls[-1][1]
      and isinstance(calls[-1][1]["page"], int),
      str(calls[-1][1]))
conn.execute("UPDATE settings SET value='15.50' WHERE key='chanmama_min_commission'"); conn.commit()
client._fetch_live({"api_key": "key79"}, params, 1.0, conn)
check("非零小数佣金保留必要精度", calls[-1][1]["mulit_commission_rate"] == "15.5-",
      str(calls[-1][1]))
conn.execute("UPDATE settings SET value='15.0' WHERE key='chanmama_min_commission'"); conn.commit()
store_snapshot(conn, "key79", {"rights": {OFFICIAL_VIDEO_PRODUCT_RANK: True}})
client._fetch_live({"api_key": "key79"}, params, 1.0, conn)
check("97模块视频榜走官方接口", calls[-1][0] == OFFICIAL_VIDEO_PRODUCT_RANK)

# 2b 佣金三级回退（2026-12-07）：无蝉选不再误杀，来源仅标注不改门槛。
best_rate, best_src, best_note = cm._pick_commission({"蝉选佣金比例": "20"})
check("蝉选仍为第一优先", best_rate == "20%" and best_src == "蝉选佣金")
rate, src, note = cm._pick_commission({"相似高佣": "20%~50%"})
check("相似高佣区间取下限20%", rate == "20%" and src == "相似高佣" and "申领团长高佣" in note,
      str((rate, src, note)))
rate, src, note = cm._pick_commission({"最高可用佣金": "25%"})
check("最高可用佣金别名生效", rate == "25%" and src == "相似高佣")
rate, src, note = cm._pick_commission({"公开佣金率": "18%"})
check("公开佣金率作为第三级", rate == "18%" and src == "公开佣金" and "核实" in note)
rate, _, _ = cm._pick_commission({"公开佣金": "1%~5%"})
check("公开佣金带百分号可当率", rate == "1%")
check("公开佣金额(元)不当率", cm._pick_commission({"公开佣金": "5"})[0] == "")
check("蝉选空串不误杀回退到相似高佣",
      cm._pick_commission({"蝉选佣金比例": "-", "相似高佣": "30%~50%"})[:2] == ("30%", "相似高佣"))

# 端到端：50 条全无蝉选、只有相似高佣，应全部入选且标注来源。
rows_nocmm = []
for i in range(50):
    rows_nocmm.append({"商品的标题": f"无蝉选品{i}", "商品 ID": f"nc{i}", "product_id": f"nc{i}",
                       "相似高佣": "20%~50%", "周期内销售额": "50w~100w", "周期内销量": "5000~1w",
                       "周期内的视频销售额": "50w~100w", "周期内视频销量": "5000~1w"})
def fake_post_nocmm(cfg, api, query, timeout, connection=None):
    return {"code": 0, "data": {"data": {"list": rows_nocmm}}}
client._post = fake_post_nocmm
stats_params = {"precise": "", "category": "美妆护肤", "price_range": "39-159元",
                "rank": "video", "period": "week"}
out_nocmm = client._fetch_live({"api_key": "key79"}, stats_params, 1.0, conn)
st = stats_params["candidate_filter_stats"]
check("无蝉选用相似高佣不误杀", st["qualified_count"] == 50 and st["rejected"]["commission"] == 0,
      str(st))
check("相似高佣来源进看板标注",
      all("申领团长高佣" in (p.get("commission_rate_status") or "") for p in out_nocmm),
      str(out_nocmm[0].get("commission_rate_status")) if out_nocmm else "empty")
check("相似高佣不冒充蝉选字段",
      all(not p.get("chanxuan_commission_rate") for p in out_nocmm))
# 销售额区间下限兼容：w/万/~/-/+ 全部取下限。
check("销售额区间下限解析", cm.interval_lower("100w+") == 1000000
      and cm.interval_lower("50w~100w") == 500000
      and cm.interval_lower("5000~1w") == 5000
      and cm.interval_lower("1万-2万") == 10000,
      str([cm.interval_lower(x) for x in ("100w+", "50w~100w", "5000~1w", "1万-2万")]))
# 恢复原 fake_post，避免影响后续用例
client._post = fake_post

# 3 硬准入与无合格品；达人阶段只改达标池顺序。
def product(name, sales="10w~20w", rate="20%", efficacy=""):
    return Product(title=name, brand="测试品牌", price="99", sales_amount_7d=sales,
                   commission_rate=rate, confirmed_commission_rate=rate,
                   filing_no="粤G妆网备字20260001", main_efficacy=efficacy,
                   selling_points=[], promotion_id=name, product_id=name)
good = product("优质品")
low = product("低销量", "1w~2w")
no_rate = product("无佣金", rate="-")
risky = product("违规品", efficacy="美白祛斑")
gate_map = {p.full_name: rules.four_gates(p) for p in (good, low, no_rate, risky)}
qualified, rejected = partition([good, low, no_rate, risky], gate_map)
check("低销量硬拦截", any(p is low for p, g, r in rejected))
check("无核实佣金硬拦截", any(p is no_rate for p, g, r in rejected))
check("合规不通过硬拦截", any(p is risky for p, g, r in rejected))
check("无合格品显式状态", not partition([low, no_rate], gate_map)[0]
      and not is_qualified(low))
from app.workflow.qualification import NoQualifiedProduct
check("无合格品状态码可被前端识别", NoQualifiedProduct.status == "no_qualified_product"
      and "未找到达标热销主推" in str(NoQualifiedProduct()))
ordered = sort_for_stage([(good, gate_map[good.full_name], [])], "head")
check("达人阶段只排序达标池", len(ordered) == 1 and ordered[0][0] is good)

# 4 02 回填与 08 四关使用同一对象。
source = product("回填品")
target = product("回填品")
target.shop_score = ""
target.filing_no = ""
source.shop_score = "4.7"
source.filing_no = "粤G妆网备字20260002"
merge_product_facts(target, source)
g = rules.four_gates(target)
check("02备案号与体验分4.7回填", target.shop_score == "4.7" and target.filing_no == source.filing_no)
check("08四关与02同源", "4.7" in json.dumps(g, ensure_ascii=False)
      and source.filing_no in json.dumps(g, ensure_ascii=False))

# 5 同款视频参数 + 达人去重。
cv._live_config = lambda c: {"api_key": "k", "base_url": "http://stub", "key_source": "mock"}
class FakeClient:
    def _precise_category_id(self, *a): return "cat3"
    def _category_id(self, *a): return "cat3"
same_rows = []
for author in ("a1", "a1", "a2"):
    same_rows.append({"视频信息": {"视频标题": "同款视频" + author, "视频ID": author},
                      "达人信息": {"达人名称": author, "达人ID": author},
                      "带货商品信息": {"商品标题": "同款", "商品ID": "p1"}})
queries = []
def video_post(cfg, api, query, timeout):
    queries.append((api, query))
    if api == "product_related_commerce_video_list":
        return {"code": 0, "data": {"data": {"list": same_rows}}}
    return {"code": 0, "data": {"data": {"list": []}}}
vr = cv.resolve_product_video_funnel("chanmama", product("同款"), conn, client=FakeClient(), post_fn=video_post)
q1 = next(q for api, q in queries if api == "product_related_commerce_video_list")
check("同款接口promotion_id与日期page=1", q1["promotion_id"] == "同款" and q1["page"] == 1
      and "start_date" in q1 and "end_date" in q1 and q1["sort"] == "volume")
check("同款样本按author_id去重", len(vr.videos) == 2 and len({v["author_id"] for v in vr.videos}) == 2)
check("同款样本标注产生销量口径", "非视频发布日" in vr.videos[0]["source"])

# 6 达人接口 product_id + page=1，默认关闭/低余额跳过。
from app.workflow import reproducibility as rp
r = rp.check_primary(conn, good)
check("复现核验默认关闭", r["enabled"] is False and "待人工复核" in r["note"])
conn.execute("INSERT INTO settings(key,value) VALUES('enable_trend_and_author_check','1')"); conn.commit()
orig_credit, orig_live, orig_post = cm.credit_snapshot, cm._live_config, cm.ChanmamaClient._post
orig_resolve = cm.resolve_key
cm.resolve_key = lambda c: ("k", "mock")
try:
    cm.credit_snapshot = lambda c: {"total": 29}
    cm._live_config = lambda c: {"api_key": "k", "base_url": "http://stub"}
    r = rp.check_primary(conn, good)
    check("余额低于30自动跳过", not r["enabled"] and "30" in r["note"])
    store_snapshot(conn, "k", {"rights": {
        "product_key_metrics_live_video_author_sales_data_daily_detail": True,
        "product_related_commerce_author_list": True}})
    cm.credit_snapshot = lambda c: {"total": 100}
    author_calls = []
    def author_post(self, cfg, api, query, timeout, connection=None):
        author_calls.append((api, query))
        return {"code": 0, "data": {"data": {"list": []}}}
    cm.ChanmamaClient._post = author_post
    rp.check_primary(conn, good)
    aq = next(q for api, q in author_calls if api == "product_related_commerce_author_list")
    check("达人接口传product_id非promotion_id", aq["product_id"] == "优质品" and "promotion_id" not in aq and aq["page"] == 1)
finally:
    cm.credit_snapshot, cm._live_config, cm.ChanmamaClient._post = orig_credit, orig_live, orig_post
    cm.resolve_key = orig_resolve

# 7 Tier 3 精确参数与跨类脏样本守卫。
conn.execute("DELETE FROM chanmama_cache"); conn.commit()
queries.clear()
def tier3_post(cfg, api, query, timeout):
    queries.append((api, query))
    if api == "product_related_commerce_video_list":
        return {"code": 0, "data": {"data": {"list": []}}}
    return {"code": 0, "data": {"data": {"list": [
        {"视频信息": {"视频标题": "男士裤子穿搭", "视频ID": "dirty"},
         "达人信息": {"达人名称": "达人", "达人ID": "d"}},
        {"视频信息": {"视频标题": "护肤品质地演示", "视频ID": "clean"},
         "达人信息": {"达人名称": "达人2", "达人ID": "d2"}}]}}}
tier3_result = cv.resolve_product_video_funnel("chanmama", product("同款"), conn, client=FakeClient(), post_fn=tier3_post)
tq = next(q for api, q in queries if api == cv.VIDEO_SEARCH_API)
check("Tier3只传category_id和create日期", tq["category_id"] == "cat3" and tq["page"] == 1
      and tq["sort"] == "product_volume" and "create_start_time" in tq and "create_end_time" in tq
      and "keyword" not in tq and "category_level" not in tq)
check("Tier3拦截非美妆脏样本", all("裤子" not in v["title"] for v in tier3_result.videos)
      and all(v["sample_level"] == "类目形式兜底" for v in tier3_result.videos))
tier3_post_clean = cv.resolve_product_video_funnel(
    "chanmama", product("同款"), conn, client=FakeClient(),
    post_fn=lambda cfg, api, query, timeout: {"code": 0, "data": {"data": {"list": (
        [] if api == "product_related_commerce_video_list" else [
        {"视频信息": {"视频标题": "零食开箱", "视频ID": "food"},
         "达人信息": {"达人名称": "美食达人", "达人ID": "food"}}])}}})
check("Tier3白名单拦截无美妆信号样本", not tier3_post_clean.videos)

# 8 贴片面膜形态与 06 说明不误报。
mask = product("某品牌贴片面膜")
versions = variants.build_variants(mask)
check("贴片面膜不再出现这罐面霜", all("这罐面霜" not in text for text in versions.values())
      and "这片面膜" in versions["A"])
patterns = [{"pattern": "完全不", "replacement": "相对说法", "category": "A类"}]
s = surfaces.scan_surfaces(good, {"edit_list_A": "合规口径说明：完全不承诺功效", "edit_list_B": "", "edit_list_C": ""}, patterns)
check("09不扫描06合规口径说明", not any(h["surface"] == "剪辑方案文案" and h["word"] == "完全不" for h in s["hits"]))

# 9 默认达人版隐藏运营块，运营版显示；下载/打印沿用当前视图。
from app.board.render import _env
html = _env.get_template("board.html.j2").render({
    "meta": {"download_name": "test.html"}, "cards": [], "admission": {},
    "price_card": {}, "script": [],
    "shooting": {"material_rows": [{"no": "1", "picture": "质地特写", "timecode": "15-35s",
                                    "requirement": "原相机", "shared": "共用", "tpl": "A、B、C"}]},
    "plans": [], "variants": [],
    "chart": {"rows": []}, "copy_txt": "",
    "gates": [], "backup_scenarios": [], "timeline": [], "cross_hypotheses": [],
})
check("看板默认达人版", 'body data-view="creator"' in html)
check("默认隐藏运营块", 'body[data-view="creator"] .ops-only{display:none !important}' in html)
check("切运营版完整显示", 'data-view-btn="ops"' in html and 'document.body.setAttribute("data-view", view)' in html)
check("运营复盘不自动拉数", "运营人工填写，不自动拉数" in html and "核心转化帧点击与停留" not in html)
check("5列素材表与打印固定布局", "使用片段/时间码" in html and "table.md-table.material-table,table.md-table.timeline-table" in html and "table.md-table.tbl-fixed{table-layout:fixed}" in html)

# 10 复盘表可编辑、离线暂存、CSV 导出与打印保真；响应式规则不得污染打印。
check("复盘表18个指标可编辑控件", html.count('data-review-field data-version=') == 18
      and html.count('<textarea class="review-textarea"') == 3
      and html.count('aria-label="') >= 18)
check("复盘表选品周期只读、节点为固定下拉", 'id="selectionPeriod"' in html and '<select class="review-input" id="reviewNode">' in html)
check("复盘表清空与CSV导出按钮", 'id="clearReviewBtn"' in html and 'id="exportReviewBtn"' in html)
check("复盘表按商品运行隔离本地暂存", "localStorage.setItem(REVIEW_KEY" in html
      and "localStorage.getItem(REVIEW_KEY" in html and "localStorage.removeItem(REVIEW_KEY" in html
      and 'REVIEW_META.generatedAt' in html and "meika_ops_review_v1:" in html)
check("CSV带UTF8_BOM且列完整", r'"\uFEFF" + rows.map' in html
      and '["商品名", "选品周期（只读）", "发布后复盘节点", "版本", "播放", "互动", "商品点击", "成交", "退款", "评论新增疑问"]' in html
      and 'a.download = "运营复盘-"' in html and "charset=utf-8" in html)
check("打印显示复盘镜像与勾选状态", "syncReviewMirrors" in html
      and 'data-print-check=' in html and '.review-print-value,.review-print-check{display:inline !important' in html
      and '.review-input,.review-textarea,.check input{display:none !important}' in html)
import re
media_queries = re.findall(r"@media\s*([^{]+)\{", html)
narrow_queries = [q for q in media_queries if "max-width" in q]
check("窄屏断点全部限定screen", len(narrow_queries) == 3
      and all(q.strip().startswith("screen and") for q in narrow_queries), str(narrow_queries))
check("打印显式A4与桌面宽排", re.search(r"@page\{size:A4;margin:10mm\}", html) is not None
      and ".goods{grid-template-columns:repeat(3,minmax(0,1fr))" in html
      and ".grid2,.two,.mpair{grid-template-columns:repeat(2,minmax(0,1fr))" in html
      and "print-color-adjust:exact" in html)

# 11 Key 前缀清洗（保存/读取双保险）、失败完整报文、国内接口禁用系统代理。
from app.chanmama import router as cm_router

check("Key循环剥离赋值与Bearer前缀",
      cm.normalize_api_key("  CMM_API_KEY=Bearer cmm_api_key= ak_test_v21  ") == "ak_test_v21",
      cm.normalize_api_key("CMM_API_KEY=Bearer cmm_api_key=ak_test_v21"))

original_connect = cm_router.connect
router_conn = sqlite3.connect("file:v21_router?mode=memory&cache=shared", uri=True)
router_conn.row_factory = sqlite3.Row
ensure_schema(router_conn)
def router_connect():
    c = sqlite3.connect("file:v21_router?mode=memory&cache=shared", uri=True)
    c.row_factory = sqlite3.Row
    return c
cm_router.connect = router_connect
try:
    with patch("app.security.encrypt_secret", side_effect=lambda value: "enc:" + value), \
         patch("app.security.decrypt_secret", side_effect=lambda value: value.removeprefix("enc:")):
        saved = cm_router.chanmama_config(
            {"api_key": " CMM_API_KEY=Bearer ak_test_v21 "},
            {"id": 1, "username": "admin", "role": "admin"},
        )
    encrypted = router_conn.execute(
        "SELECT key_encrypted FROM api_keys WHERE provider='chanmama' ORDER BY id DESC LIMIT 1"
    ).fetchone()[0]
    check("后台保存Key时同步清洗", saved["key_action"] == "set" and encrypted == "enc:ak_test_v21",
          encrypted)
    # 模拟旧版本已加密存盘的带前缀 Key：读取路径必须再次清洗。
    router_conn.execute("UPDATE api_keys SET key_encrypted='legacy' WHERE provider='chanmama'")
    router_conn.commit()
    with patch("app.security.decrypt_secret", return_value="CMM_API_KEY=Bearer ak_legacy_v21"):
        check("兼容旧加密Key读取时自动剥离", cm.resolve_key(router_conn)[0] == "ak_legacy_v21")
finally:
    cm_router.connect = original_connect
    router_conn.close()

class FakeResponse:
    status_code = 200
    text = '{"code":-1,"msg":"API 执行失败","data":{"gateway":"原话","detail":{"reason":"mock"}}}'

    def json(self):
        return json.loads(self.text)

http_calls = []
def fake_post(url, **kwargs):
    http_calls.append({"url": url, **kwargs})
    return FakeResponse()

failure_query = {"multi_category_id": "8", "day_type": 7, "price": "90-110",
                 "mulit_commission_rate": "15-", "page": 1}
real_post = cm.httpx.post
try:
    cm.httpx.post = fake_post
    try:
        cm.ChanmamaClient(conn)._post(
            {"base_url": "https://ai-api.chanmama.com", "api_key": "CMM_API_KEY=Bearer ak_test_v21"},
            "product_library_custom_search_product", failure_query, 1.0, conn,
        )
        check("非0响应抛错", False, "没有抛错")
    except cm.ChanmamaError:
        check("非0响应抛错", True)
finally:
    cm.httpx.post = real_post

check("构造Header时再次清洗Key", http_calls
      and http_calls[0]["headers"]["Authorization"] == "Bearer ak_test_v21",
      str(http_calls[0]["headers"]) if http_calls else "无请求")
check("蝉妈妈国内接口禁用系统代理", http_calls and http_calls[0].get("trust_env") is False,
      str(http_calls[0].get("trust_env")) if http_calls else "无请求")
row = conn.execute("SELECT endpoint,status,error FROM chanmama_calls ORDER BY id DESC LIMIT 1").fetchone()
detail = json.loads(row["error"]) if row else {}
check("失败日志记录真实api与完整原始报文", row and row["endpoint"] == "product_library_custom_search_product"
      and row["status"] == "error" and detail.get("api") == row["endpoint"]
      and detail.get("query") == failure_query
      and detail.get("response") == json.loads(FakeResponse.text)
      and detail.get("response", {}).get("msg") == "API 执行失败"
      and detail.get("response", {}).get("data", {}).get("detail", {}).get("reason") == "mock",
      row["error"] if row else "无日志")

class FakePermissionResponse:
    status_code = 200
    text = '{"code":0,"data":{"rights":{}}}'

    def json(self):
        return json.loads(self.text)

permission_calls = []
def fake_get(url, **kwargs):
    permission_calls.append(kwargs)
    return FakePermissionResponse()

conn.execute(
    "INSERT INTO api_keys(label,provider,key_encrypted,is_active) VALUES('test','chanmama','enc:ak_test_v21',0)"
)
conn.commit()
real_get = cm.httpx.get
try:
    cm.httpx.get = fake_get
    with patch("app.security.decrypt_secret", side_effect=lambda value: value.removeprefix("enc:")):
        cm.permission_check(conn)
finally:
    cm.httpx.get = real_get
check("权限连通性检查同样禁用系统代理", permission_calls
      and permission_calls[0].get("trust_env") is False)

# 12 数值枚举、跨类重名、余额、TLS 重试与国内 LLM 直连（全部离线）。
from app.chanmama import rankings as rk
from app.chanmama import taxonomy as tx

for rank in ("auto", "video"):
    opts = rk.product_query_options(rank, "week")["opts"]
    check(f"短视频优先{rank}不传most_volume且按视频销售额排序",
          "most_volume" not in opts and opts["sort"] == "duration_aweme_amount", str(opts))
for rank, expected in (("live", 2), ("card", 3)):
    value = rk.product_query_options(rank, "week")["opts"].get("most_volume")
    check(f"非短视频渠道{rank}枚举为int", type(value) is int and value == expected, repr(value))
for period, expected in (("day", 1), ("week", 7), ("month", 30)):
    check(f"商品周期枚举{period}为int",
          type(rk.product_query_options("sales", period)["day_type"]) is int
          and rk.product_query_options("sales", period)["day_type"] == expected)
for rank, field in (("image", "aweme_graph_type"), ("ai", "is_ai"), ("official_hot", "is_hot")):
    value = rk.video_query_options(rank)["opts"][field]
    check(f"视频枚举{field}为int", type(value) is int and value == 1, repr(value))

mask_match = tx.detect_precise("查贴片面膜")
check("贴片面膜保留长词不折叠", mask_match and mask_match.word == "贴片面膜"
      and tx.search_terms("贴片面膜") == ["贴片面膜"], str(mask_match))
poison_key = "chanmama_catp_" + hashlib.sha256("面膜".encode()).hexdigest()[:12]
check("真机毒缓存键与样本一致", poison_key == "chanmama_catp_d6d4f4b9a22c", poison_key)
conn.execute("INSERT INTO settings(key,value) VALUES(?,'{\"id\":\"30655\",\"at\":\"2099-01-01T00:00:00+00:00\"')"
             " ON CONFLICT(key) DO UPDATE SET value=excluded.value", (poison_key,))
conn.commit()
mask_client = cm.ChanmamaClient(conn)
mask_client._post = lambda *a, **k: (_ for _ in ()).throw(AssertionError("面膜不应请求无层级类目接口"))
check("面膜毒缓存30655被拦截", mask_client._precise_category_id(conn, {}, "面膜", 1) == "176")
check("贴片面膜跳过无层级类目接口", mask_client._precise_category_id(conn, {}, "贴片面膜", 1) == "176")
check("贴片面膜精准子类目白名单27321", tx.SAFE_SUB_CATEGORY_IDS.get("贴片面膜") == "27321")
mask_queries = []
def mask_post(cfg, api, query, timeout, connection=None):
    mask_queries.append((api, dict(query)))
    return {"code": 0, "data": {"data": {"list": [{
        "商品的标题": "保湿贴片面膜", "商品 ID": "mask1", "product_id": "mask1",
        "蝉选佣金比例": 20, "周期内销售额": "10w+", "周期内销量": "1000+",
        "周期内的视频销售额": "10w+", "周期内视频销量": "1000+"}]}}}
mask_client._post = mask_post
mask_params = {"precise": "贴片面膜", "category": "美妆护肤", "price_range": "59-299"}
mask_out = mask_client._fetch_live({"api_key": "k"}, mask_params, 1, conn)
mask_query = mask_queries[-1][1]
check("贴片面膜优先精准类目27321且不传keyword",
      mask_query["multi_category_id"] == "27321"
      and "keyword" not in mask_query and "30655" not in str(mask_query), str(mask_query))
check("贴片面膜不传most_volume且按视频销售额倒序",
      "most_volume" not in mask_query and mask_query["sort"] == "duration_aweme_amount",
      str(mask_query))
check("贴片面膜候选不漂移", len(mask_out) == 1 and mask_out[0]["title"] == "保湿贴片面膜")
check("贴片面膜本地过滤命中仅含面膜的标题",
      tx.match_precise({"商品的标题": "补水保湿面膜"}, "贴片面膜") is True)
for _bad in ("孕妇", "孕产妇", "涂抹", "泥膜", "撕拉", "睡眠", "眼膜", "唇膜"):
    check("贴片面膜本地过滤排除" + _bad,
          tx.match_precise({"商品的标题": _bad + "护理面膜"}, "贴片面膜") is False, _bad)

# 12b 精准子类目安全回退：网关 -1 / 空列表都只回退一次到美妆大类 8。
def _mask_goods():
    return [{"商品的标题": "回退后贴片面膜", "商品 ID": "m2", "product_id": "m2",
             "蝉选佣金比例": 20, "周期内销售额": "10w+", "周期内销量": "1000+",
             "周期内的视频销售额": "10w+", "周期内视频销量": "1000+"}]

for case in ("minus1", "empty"):
    fb_queries = []
    def fallback_post(cfg, api, query, timeout, connection=None, _case=case):
        fb_queries.append(dict(query))
        cid = str(query.get("multi_category_id") or "")
        if cid == "27321":
            if _case == "minus1":
                err = cm.ChanmamaError("蝉妈妈接口返回错误：-1 子类目不可用")
                err.api_code = -1
                raise err
            return {"code": 0, "data": {"data": {"list": []}}}
        return {"code": 0, "data": {"data": {"list": _mask_goods()}}}
    fb_client = cm.ChanmamaClient(conn)
    fb_client._post = fallback_post
    fb_params = {"precise": "贴片面膜", "category": "美妆护肤", "price_range": "59-299",
                 "rank": "auto", "period": "week"}
    fb_out = fb_client._fetch_live({"api_key": "k"}, fb_params, 1, conn)
    check(f"子类目{case}先请求27321再回退8",
          [q["multi_category_id"] for q in fb_queries] == ["27321", "8"], str(fb_queries))
    check(f"子类目{case}回退后仍不传most_volume且按视频销售额倒序",
          all("most_volume" not in q and q["sort"] == "duration_aweme_amount"
              for q in fb_queries), str(fb_queries))
    check(f"子类目{case}回退后拿到商品并标注原因",
          len(fb_out) == 1 and "回退" in (fb_params.get("category_fallback_reason") or ""),
          str(fb_params.get("category_fallback_reason")))

# 12c 本地视频出单保底：保留直播+视频双驱动高销品，剔除纯直播 0 视频品；
# 25,000 元销售额硬门槛不变（1w 的低销品仍被剔除）。
video_first_rows = [
    {"商品的标题": "直播+视频双驱动爆款", "商品 ID": "v1", "蝉选佣金比例": 20,
     "周期内销售额": "10w+", "周期内销量": "5000+",
     "周期内的视频销售额": "5w+", "周期内视频销量": "2000+",
     "周期内直播销售额": "5w+", "周期内直播销量": "2000+"},
    {"商品的标题": "纯直播0视频", "商品 ID": "v2", "蝉选佣金比例": 20,
     "周期内销售额": "10w+", "周期内销量": "5000+",
     "周期内的视频销售额": "0", "周期内视频销量": "0",
     "周期内直播销售额": "10w+", "周期内直播销量": "5000+"},
    {"商品的标题": "视频主推", "商品 ID": "v3", "蝉选佣金比例": 20,
     "周期内销售额": "5w+", "周期内销量": "2000+",
     "周期内的视频销售额": "5w+", "周期内视频销量": "2000+"},
    {"商品的标题": "低销品", "商品 ID": "v4", "蝉选佣金比例": 20,
     "周期内销售额": "1w~2w", "周期内销量": "500~1000",
     "周期内的视频销售额": "1w~2w", "周期内视频销量": "500~1000"},
]
vf_client = cm.ChanmamaClient(conn)
vf_client._category_id = lambda *a, **k: "8"
vf_client._post = lambda cfg, api, query, timeout, connection=None: {
    "code": 0, "data": {"data": {"list": video_first_rows}}}
vf_params = {"precise": "", "category": "美妆护肤", "price_range": "59-299",
             "rank": "auto", "period": "week"}
vf_out = vf_client._fetch_live({"api_key": "k"}, vf_params, 1, conn)
vf_stats = vf_params["candidate_filter_stats"]
check("25000门槛不降低：1w低销品仍剔除", vf_stats["rejected"]["sales"] == 1, str(vf_stats))
check("纯直播0视频品被剔除", vf_stats["rejected"]["video"] == 1, str(vf_stats))
check("直播+视频双驱动高销爆款保留",
      {p["title"] for p in vf_out} == {"直播+视频双驱动爆款", "视频主推"},
      str([p["title"] for p in vf_out]))
check("区间0~250视为有视频出单而非0",
      cm._positive_interval("0~250") and cm._positive_interval("1w~2.5w")
      and not cm._positive_interval("0") and not cm._positive_interval("暂无"), "")

black_client = cm.ChanmamaClient(conn)
black_calls = []
def black_post(cfg, api, query, timeout, connection=None):
    black_calls.append(query)
    return {"code": 0, "data": {"data": [{"category_id": "30655", "category_name": "面膜"}]}}
black_client._post = black_post
check("普通细分命中黑名单回退安全彩妆ID", black_client._precise_category_id(conn, {}, "口红", 1) == "20574")

check("103与103.18为同一余额不翻倍", cm.credit_total_from_response(
    {"data": {"remaining_ai_score": 103, "remaining_ai_score_decimal": "103.18"}}) == 103.18)
check("缺小数时整数回退", cm.credit_total_from_response(
    {"data": {"remaining_ai_score": 103}}) == 103.0)
check("嵌套余额同样不翻倍", cm.credit_total_from_response(
    {"result": {"data": {"remaining_ai_score": 103, "remaining_ai_score_decimal": "103.18"}}}) == 103.18)
conn.execute("DELETE FROM credits_log"); conn.commit()
conn.execute("INSERT INTO credits_log(run_id,source,remaining_total,delta,note)"
             " VALUES(901,'baseline',103.18,NULL,'测试')"); conn.commit()
credit_call = cm._record_credit(conn, {"data": {"remaining_ai_score": 102,
    "remaining_ai_score_decimal": "102.18"}}, "product_library_custom_search_product", 901)
check("单次商品搜索实耗1分", credit_call["remaining_total"] == 102.18
      and credit_call["delta"] == 1.0, str(credit_call))

class SuccessResponse:
    status_code = 200
    text = '{"code":0,"data":{"rights":{},"remaining_ai_score":103,"remaining_ai_score_decimal":"103.18"}}'
    def json(self):
        return json.loads(self.text)

real_get, real_post, real_sleep = cm.httpx.get, cm.httpx.post, cm.time.sleep
real_live_config = cm._live_config
try:
    cm._live_config = lambda c: {"base_url": "https://offline.test", "api_key": "k", "key_source": "mock"}
    get_attempts = []
    def flaky_get(url, **kwargs):
        get_attempts.append(kwargs)
        if len(get_attempts) < 4:
            raise httpx.ConnectError("SSL: UNEXPECTED_EOF_WHILE_READING")
        return SuccessResponse()
    cm.httpx.get = flaky_get
    sleeps = []
    cm.time.sleep = sleeps.append
    permission_result = cm.permission_check(conn)
    check("连接测试TLS EOF重试3次后成功", permission_result.get("ok") is True
          and len(get_attempts) == 4 and permission_result.get("remaining_total") == 103.18,
          str(permission_result))
    check("TLS重试退避0.5/1.0/1.5且新建短连接", sleeps == [0.5, 1.0, 1.5]
          and all(call.get("trust_env") is False for call in get_attempts), str(sleeps))

    post_attempts = []
    def flaky_post(url, **kwargs):
        post_attempts.append(kwargs)
        if len(post_attempts) < 4:
            raise httpx.RemoteProtocolError("SSL: UNEXPECTED_EOF_WHILE_READING")
        return SuccessResponse()
    cm.httpx.post = flaky_post
    sleeps.clear()
    cm.ChanmamaClient(conn)._post({"base_url": "https://offline.test", "api_key": "k"},
                                  "offline_probe", {"page": 1}, 1, conn)
    check("execute TLS EOF同样重试3次", len(post_attempts) == 4 and sleeps == [0.5, 1.0, 1.5]
          and all(call.get("trust_env") is False for call in post_attempts), str(sleeps))
finally:
    cm.httpx.get, cm.httpx.post, cm.time.sleep = real_get, real_post, real_sleep
    cm._live_config = real_live_config

from app.llm import client as lc
llm_clients = []
class FakeAsyncClient:
    def __init__(self, **kwargs):
        self.kwargs = kwargs
        llm_clients.append(kwargs)
    async def __aenter__(self):
        return self
    async def __aexit__(self, *args):
        return False
    async def post(self, *args, **kwargs):
        class R:
            status_code = 200
            def json(self):
                return {"choices": [{"message": {"content": "ok"}}], "usage": {}}
        return R()
real_async_client = lc.httpx.AsyncClient
try:
    lc.httpx.AsyncClient = FakeAsyncClient
    domestic = ("api.example.cn", "api.teleai.com.cn", "dashscope.aliyuncs.com",
                "api.deepseek.com", "ark.cn-beijing.volces.com", "open.bigmodel.cn",
                "api.moonshot.cn", "aip.baidubce.com", "hunyuan.tencent.com")
    for host in domestic:
        asyncio.run(lc.chat(lc.LLMConfig("test", "https://" + host, "m", "k"), []))
    check("国内LLM全部显式trust_env=False", len(llm_clients) == len(domestic)
          and all(c["trust_env"] is False for c in llm_clients), str(llm_clients))
    asyncio.run(lc.chat(lc.LLMConfig("test", "https://api.openai.com", "m", "k"), []))
    check("海外LLM保留默认代理支持", llm_clients[-1]["trust_env"] is True, str(llm_clients[-1]))
finally:
    lc.httpx.AsyncClient = real_async_client

print(f"\n通过 {passed} 项，失败 {failed} 项（全 Mock/临时库，0 积分）")
sys.exit(1 if failed else 0)
