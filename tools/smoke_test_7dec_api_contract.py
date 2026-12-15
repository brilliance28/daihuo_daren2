# -*- coding: utf-8 -*-
"""《蝉妈妈AI接口反馈_7DEC26》全量接口契约与积分熔断离线冒烟测试（0 积分、全临时库）。

覆盖 8 大已知坑与封装要求：
1. ID 字段区分（promotion_id vs product_id）与错传拦截
2. 三套日期字段（day_type vs start_date/end_date vs create_start_time/create_end_time）与错传拦截 + last_complete_week / day_type=1/7/30 窗口
3. 佣金筛选穿透二次校验（"-" / "--" / "" / None / "12%" / "20%" / "30.00"）
4. 官方拼写保留（mulit_commission_rate / aweme_careate_time）与非法字段拦截（multi_commission_rate / aweme_create_time / sort_type / category_level）
5. 分页硬上限（MAX_PAGES_BY_API: 4/3/1/3/4）+ safe_max_page 探顶 + _post 发送前超页拦截
6. PointsBudget 离线 preflight / 单轮熔断 BudgetExceeded / force=True / credits_log 实测 delta 校准
7. 毫秒时长归一化与三级视频漏斗契约校验
8. admin/router.py 保存 chanmama Key 自动剥离 CMM_API_KEY= 前缀 + /api/chanmama/preflight
"""
import sys
import tempfile
from datetime import date
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

TMP = Path(tempfile.mkdtemp(prefix="wb-7dec-"))

import app.config as cfg  # noqa: E402

cfg.settings.data_dir = TMP
cfg.settings.db_path = TMP / "workbench.db"
cfg.settings.jwt_secret_file = TMP / ".jwt.key"
cfg.settings.fernet_key_file = TMP / ".fernet.key"

from app.admin import router as admin_router  # noqa: E402
from app.chanmama import client as cm  # noqa: E402
from app.chanmama import router as cm_router  # noqa: E402
from app.chanmama import schema as sc  # noqa: E402
from app.chanmama import videos as cv  # noqa: E402
from app.db.base import connect, ensure_schema  # noqa: E402
from app.workflow.products import Product  # noqa: E402

passed = failed = 0
failures: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    global passed, failed
    if ok:
        passed += 1
        print(f"PASS {name}")
    else:
        failed += 1
        print(f"FAIL {name} — {detail}")
        failures.append(f"{name}: {detail}")


def expect_raises(name: str, exc_type, fn) -> None:
    try:
        fn()
    except exc_type:
        check(name, True)
    except Exception as exc:
        check(name, False, f"expected {exc_type.__name__}, got {type(exc).__name__}: {exc}")
    else:
        check(name, False, f"expected {exc_type.__name__}, did not raise")


conn = connect()
ensure_schema(conn)
conn.execute("INSERT INTO users (username, password_hash, role) VALUES ('admin', 'x', 'admin')")
conn.commit()

# ============================================================ 1. ID 字段映射与拦截
q_vid = sc.build_query(
    "product_related_commerce_video_list",
    product_id="P123", start="2026-11-29", end="2026-12-05", page=1, sort="volume",
)
check("关联视频映射为 promotion_id",
      q_vid.get("promotion_id") == "P123" and "product_id" not in q_vid, str(q_vid))

q_daily = sc.build_query(
    "product_key_metrics_live_video_author_sales_data_daily_detail",
    product_id="P123", start="2026-11-06", end="2026-12-05", page=1,
)
check("30天趋势映射为 promotion_id",
      q_daily.get("promotion_id") == "P123" and "product_id" not in q_daily, str(q_daily))

q_author = sc.build_query(
    "product_related_commerce_author_list",
    product_id="P123", start="2026-11-06", end="2026-12-05", page=1, sort="volume",
)
check("关联达人映射为 product_id",
      q_author.get("product_id") == "P123" and "promotion_id" not in q_author, str(q_author))

q_order = sc.build_query("product_order_profile", product_id="3712345678")
check("购买画像映射为 product_id",
      q_order.get("product_id") == "3712345678" and "promotion_id" not in q_order, str(q_order))

expect_raises(
    "关联达人误传 promotion_id 拦截", sc.SchemaViolationError,
    lambda: sc.validate_query("product_related_commerce_author_list", {
        "promotion_id": "P123", "start_date": "2026-11-06", "end_date": "2026-12-05", "page": 1,
    }),
)
expect_raises(
    "购买画像误传 promotion_id 拦截", sc.SchemaViolationError,
    lambda: sc.validate_query("product_order_profile", {"promotion_id": "P123"}),
)
expect_raises(
    "关联视频误传 product_id 拦截", sc.SchemaViolationError,
    lambda: sc.validate_query("product_related_commerce_video_list", {
        "product_id": "P123", "start_date": "2026-11-29", "end_date": "2026-12-05", "page": 1,
    }),
)

# ============================================================ 2. 三套日期字段与窗口工具
q_vlib = sc.build_query(
    "video_commerce_video_library_custom_search_top_selling_video",
    start="2026-11-29", end="2026-12-05", page=1, category_id="cat3", sort="product_volume",
)
check("带货视频库使用 create_start_time/create_end_time",
      q_vlib.get("create_start_time") == "2026-11-29"
      and q_vlib.get("create_end_time") == "2026-12-05"
      and "start_date" not in q_vlib, str(q_vlib))

expect_raises(
    "商品库误传 start/end 拦截", sc.SchemaViolationError,
    lambda: sc.build_query(
        "product_library_custom_search_product",
        start="2026-11-29", end="2026-12-05", page=1,
    ),
)
expect_raises(
    "带货视频库误传 start_date 拦截", sc.SchemaViolationError,
    lambda: sc.validate_query(
        "video_commerce_video_library_custom_search_top_selling_video",
        {"start_date": "2026-11-29", "end_date": "2026-12-05", "page": 1},
    ),
)
check("last_complete_week 周日基准",
      sc.last_complete_week(date(2026, 12, 6)) == ("2026-11-23", "2026-11-29"),
      str(sc.last_complete_week(date(2026, 12, 6))))
check("last_complete_week 周一基准",
      sc.last_complete_week(date(2026, 12, 7)) == ("2026-11-30", "2026-12-06"),
      str(sc.last_complete_week(date(2026, 12, 7))))
check("t_plus_one_range(1) 为昨日单日",
      sc.t_plus_one_range(1, date(2026, 12, 6)) == ("2026-12-05", "2026-12-05"))
check("t_plus_one_range(7) 含 7 天",
      sc.t_plus_one_range(7, date(2026, 12, 6)) == ("2026-11-29", "2026-12-05"))
check("t_plus_one_range(30) 含 30 天",
      sc.t_plus_one_range(30, date(2026, 12, 6)) == ("2026-11-06", "2026-12-05"))

# ============================================================ 3. 佣金穿透与 % 后缀兼容
check("parse_commission_rate 兼容 20%", sc.parse_commission_rate("20%") == 20.0)
check("parse_commission_rate 兼容 20.50%", sc.parse_commission_rate("20.50%") == 20.5)
check("parse_commission_rate 拦截 -/--/空/None",
      all(sc.parse_commission_rate(x) is None for x in ("-", "--", "", "暂无", None, 0, 150)))
check("client._pct 兼容 20%", cm._pct("20%") == "20%", cm._pct("20%"))

c_test = cm.ChanmamaClient(conn)
c_test._precise_category_id = lambda *a: "cat3"
c_test._category_id = lambda *a: "cat3"
mock_products = [
    {"商品的标题": "穿透空佣品", "商品 ID": "p0", "蝉选佣金比例": "-", "周期内销售额": "10w~25w", "周期内的视频销售额": "5w~10w"},
    {"商品的标题": "穿透双杠品", "商品 ID": "p1", "蝉选佣金比例": "--", "周期内销售额": "10w~25w", "周期内的视频销售额": "5w~10w"},
    {"商品的标题": "低佣百分号品", "商品 ID": "p2", "蝉选佣金比例": "12%", "周期内销售额": "10w~25w", "周期内的视频销售额": "5w~10w"},
    {"商品的标题": "达标百分号品", "商品 ID": "p3", "蝉选佣金比例": "20%", "周期内销售额": "10w~25w", "周期内的视频销售额": "5w~10w"},
    {"商品的标题": "达标数字品", "商品 ID": "p4", "蝉选佣金比例": "30.00", "周期内销售额": "10w~25w", "周期内的视频销售额": "5w~10w"},
]
c_test._post = lambda cfg_, api, query, timeout, conn_=None: {
    "code": 0, "data": {"data": {"list": mock_products}},
}
params30 = {"precise": "", "category": "美妆护肤", "price_range": "59-299", "rank": "auto", "period": "month"}
out30 = c_test._fetch_live({"api_key": "k"}, params30, 5.0, conn)
check("佣金穿透二次校验：剔除 -/--/12% 且保留 20%/30.00",
      [x["title"] for x in out30] == ["达标百分号品", "达标数字品"],
      str([x["title"] for x in out30]))
check("day_type=30 统计窗口标注近30天",
      "近30天" in out30[0]["stat_window"],
      out30[0]["stat_window"])

# ============================================================ 4. 官方拼写怪癖与非法字段拦截
expect_raises(
    "商品库拦截 multi_commission_rate 错拼", sc.SchemaViolationError,
    lambda: sc.validate_query("product_library_custom_search_product", {
        "day_type": 7, "multi_commission_rate": "15-", "page": 1,
    }),
)
expect_raises(
    "商品库拦截不存在的 sort_type", sc.SchemaViolationError,
    lambda: sc.validate_query("product_library_custom_search_product", {
        "day_type": 7, "sort_type": "desc", "page": 1,
    }),
)
expect_raises(
    "带货视频库拦截 category_level", sc.SchemaViolationError,
    lambda: sc.validate_query("video_commerce_video_library_custom_search_top_selling_video", {
        "create_start_time": "2026-11-29", "create_end_time": "2026-12-05",
        "category_id": "cat3", "category_level": 3, "page": 1,
    }),
)
expect_raises(
    "关联视频拦截 aweme_create_time 错拼", sc.SchemaViolationError,
    lambda: sc.validate_query("product_related_commerce_video_list", {
        "promotion_id": "P1", "start_date": "2026-11-29", "end_date": "2026-12-05",
        "sort": "aweme_create_time", "page": 1,
    }),
)
check("关联视频放行官方拼写 aweme_careate_time",
      sc.validate_query("product_related_commerce_video_list", {
          "promotion_id": "P1", "start_date": "2026-11-29", "end_date": "2026-12-05",
          "sort": "aweme_careate_time", "page": 1,
      })["sort"] == "aweme_careate_time")

# ============================================================ 5. 分页硬上限与发送前拦截
check("5接口硬上限符合7DEC26规范",
      sc.MAX_PAGES_BY_API["product_library_custom_search_product"] == 4
      and sc.MAX_PAGES_BY_API["product_related_commerce_video_list"] == 3
      and sc.MAX_PAGES_BY_API["product_key_metrics_live_video_author_sales_data_daily_detail"] == 1
      and sc.MAX_PAGES_BY_API["product_related_commerce_author_list"] == 3
      and sc.MAX_PAGES_BY_API["video_commerce_video_library_custom_search_top_selling_video"] == 4)
check("safe_max_page 按 min(请求, 硬上限, 总页数) 截断",
      sc.safe_max_page("product_related_commerce_video_list", 10, 133) == 3
      and sc.safe_max_page("product_related_commerce_video_list", 10, 2) == 2
      and sc.safe_max_page("product_key_metrics_live_video_author_sales_data_daily_detail", 5, 1) == 1)

expect_raises(
    "30天趋势请求第2页被硬拦截", sc.SchemaViolationError,
    lambda: sc.validate_query(
        "product_key_metrics_live_video_author_sales_data_daily_detail",
        {"promotion_id": "P1", "start_date": "2026-11-06", "end_date": "2026-12-05", "page": 2},
    ),
)

net_hits = {"n": 0}
orig_http_post = cm.httpx.post
try:
    def _boom_post(*a, **k):
        net_hits["n"] += 1
        raise AssertionError("不应发出 HTTP 请求")
    cm.httpx.post = _boom_post
    expect_raises(
        "_post 发送前拦截超页且 0 网络请求", cm.ChanmamaError,
        lambda: cm.ChanmamaClient(conn)._post(
            {"base_url": "https://ai-api.chanmama.com", "api_key": "k"},
            "product_related_commerce_video_list",
            {"promotion_id": "P1", "start_date": "2026-11-29", "end_date": "2026-12-05", "page": 4},
            5.0, conn,
        ),
    )
    check("超页拦截期间 0 HTTP 请求", net_hits["n"] == 0)
finally:
    cm.httpx.post = orig_http_post

# ============================================================ 6. PointsBudget 与熔断 + 台账校准
budget = sc.PointsBudget(limit=10.0)
pf = budget.preflight([
    ("product_category_search", 1),
    ("product_library_custom_search_product", 1),
    ("product_basic_info", 1),
])
check("preflight 保守估算上界", pf["min_cost"] == 2.0 and pf["max_cost"] == 10.0 and pf["affordable"] is True, str(pf))
budget.charge("product_library_custom_search_product", actual_delta=2.0)
check("真实 delta 写入并更新单价校准",
      budget.spent == 2.0 and budget.cost_override.get("product_library_custom_search_product") == 2.0)
expect_raises(
    "单次视频调用保守上界 10 超出剩余 8 触发 BudgetExceeded", sc.BudgetExceeded,
    lambda: budget.check_before_call("video_detail_info"),
)
check("force=True 可强制绕过熔断", budget.check_before_call("video_detail_info", force=True) == 10.0)

conn.execute(
    "INSERT INTO credits_log (run_id, source, remaining_total, delta, note) VALUES (1, 'product_basic_info', 99, 1.0, '')"
)
conn.execute(
    "INSERT INTO credits_log (run_id, source, remaining_total, delta, note) VALUES (1, 'video_detail_info', 97, 2.0, '')"
)
conn.commit()
est_db = sc.preflight_run_estimate(conn, basic_info_limit=1, video_detail_limit=2, remaining_credits=97.0)
check("preflight 自动学习 credits_log 实测单价",
      "product_basic_info" in est_db["calibrated_apis"]
      and "video_detail_info" in est_db["calibrated_apis"]
      and est_db["affordable"] is True, str(est_db))

conn.execute(
    "INSERT INTO settings (key, value) VALUES ('chanmama_run_budget_max', '3')"
    " ON CONFLICT(key) DO UPDATE SET value='3'"
)
conn.commit()
cm.ledger_begin(conn, 999, snapshot=False)
try:
    cm.httpx.post = _boom_post
    net_hits["n"] = 0
    expect_raises(
        "单轮积分上限=3 时调用保守上界=10 的视频搜索被熔断", cm.ChanmamaError,
        lambda: cm.ChanmamaClient(conn)._post(
            {"base_url": "https://ai-api.chanmama.com", "api_key": "k"},
            "video_commerce_video_library_custom_search_top_selling_video",
            {"create_start_time": "2026-11-29", "create_end_time": "2026-12-05", "category_id": "cat3", "page": 1},
            5.0, conn,
        ),
    )
    check("预算熔断期间 0 HTTP 请求", net_hits["n"] == 0)
finally:
    cm.ledger_end()
    cm.httpx.post = orig_http_post
    conn.execute("UPDATE settings SET value='0' WHERE key='chanmama_run_budget_max'")
    conn.commit()

# ============================================================ 7. 时长工具与视频漏斗离线契约
check("毫秒时长自动归一化为秒",
      sc.normalize_duration_seconds(45200) == "45.2"
      and sc.normalize_duration_seconds("38") == "38"
      and sc.normalize_duration_seconds(0) == "")

cv._live_config = lambda c: {"api_key": "k", "base_url": "http://stub", "key_source": "mock"}
p_sample = Product(title="保湿霜", brand="测试", promotion_id="P777", product_id="P777", category="面霜")
conn.execute("DELETE FROM chanmama_cache")
conn.commit()

def funnel_post(cfg_, api, query, timeout):
    if api == "product_related_commerce_video_list":
        return {"code": 0, "data": {"data": {
            "total_count": 1323, "total_pages": 133,
            "list": [
                {"视频信息": {"视频标题": "同款测试视频", "视频ID": "vid777", "视频时长": 32},
                 "达人信息": {"达人名称": "达人A", "达人ID": "authA"},
                 "带货商品信息": {"商品标题": "保湿霜", "商品ID": "P777"}},
                {"视频信息": {"视频标题": "同款测试视频2", "视频ID": "vid778", "视频时长": 42},
                 "达人信息": {"达人名称": "达人B", "达人ID": "authB"},
                 "带货商品信息": {"商品标题": "保湿霜", "商品ID": "P777"}},
            ],
        }}}
    if api == "video_detail_info":
        return {"code": 0, "data": {"data": {
            "视频脚本文案": "实测文案",
            "视频信息": {
                "评论热词 TOP10": [{"评论热词": "控油", "热词出现次数": 9}],
                "看后搜（小蓝词）": ["干皮面霜推荐"],
            },
        }}}
    return {"code": 0, "data": {"data": {"list": []}}}

vr = cv.resolve_product_video_funnel("chanmama", p_sample, conn, post_fn=funnel_post)
check("三级视频漏斗返回去重后达人视频",
      vr.source == "chanmama_funnel" and len(vr.videos) >= 2 and "有效 2 位达人" in vr.note,
      vr.note)
check("视频详情回填 comment_hotwords",
      "控油" in str(vr.videos[0].get("comment_hotwords") or ""),
      str(vr.videos[0]))

# ============================================================ 8. admin/router.py Key 清洗 + preflight 接口
with patch("app.admin.router.encrypt_secret", side_effect=lambda v: "enc:" + v):
    created = admin_router.create_llm_config(
        admin_router.LLMConfigIn(
            label="cmm-admin-path", provider="chanmama",
            api_key="  CMM_API_KEY=Bearer ak_clean_me_001  ",
        ),
        {"id": 1, "username": "admin", "role": "admin"},
        conn,
    )
stored_enc = conn.execute("SELECT key_encrypted FROM api_keys WHERE id = ?", (created["id"],)).fetchone()[0]
check("admin/llm-configs 创建 chanmama Key 也自动剥离前缀", stored_enc == "enc:ak_clean_me_001", stored_enc)

preflight_resp = cm_router.chanmama_preflight(
    dual_category=True,
    user={"id": 1, "username": "admin", "role": "admin"},
)
check("/api/chanmama/preflight 返回保守预估与分页上限表",
      "min_cost" in preflight_resp and "max_cost" in preflight_resp
      and preflight_resp["max_pages_by_api"]["product_related_commerce_video_list"] == 3,
      str(preflight_resp))

conn.close()
print(f"\n通过 {passed} 项，失败 {failed} 项（全 Mock/临时库，0 积分）")
if failures:
    print("失败明细：" + "；".join(failures))
sys.exit(1 if failed else 0)
