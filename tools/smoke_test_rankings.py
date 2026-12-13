# -*- coding: utf-8 -*-
"""榜单关键词锁定自测：关键词 → 榜单 → 官方查询参数 → 缓存隔离。

不联网：用注入的 fetch_fn / post_fn 模拟官方响应，重点验证：
- 截图里的商品榜、视频榜名称都能识别；
- 各榜单落到正确的 sort / 筛选字段 / API；
- 日周月周期、缓存 key 隔离；
- 黄金 3 秒台词榜走官方榜单 API 且展开关联视频与首句台词。
"""
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import app.config as cfg

TMP = Path(tempfile.mkdtemp(prefix="wb-ranks-"))
cfg.settings.data_dir = TMP
cfg.settings.db_path = TMP / "workbench.db"
cfg.settings.jwt_secret_file = TMP / ".jwt.key"
cfg.settings.fernet_key_file = TMP / ".fernet.key"

from app.chanmama import client as cm  # noqa: E402
from app.chanmama import rankings as rk  # noqa: E402
from app.chanmama import videos as v  # noqa: E402
from app.db.base import connect  # noqa: E402
from app.db.init_db import init_db  # noqa: E402
from app.workflow.inputs import RunInput  # noqa: E402
from app.workflow.parse_request import extract_by_rules  # noqa: E402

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
os.environ["CMM_API_KEY"] = "unit-test-key"

# ---------- 关键词识别：截图中的榜单名 ----------
product_phrases = {
    "查看一周美妆榜单": "",
    "抖音销量榜，100-200元": "sales",
    "近7日商品销量榜": "sales",
    "抖音热推榜": "hot",
    "潜力爆品榜": "potential",
    "持续好货榜": "steady",
    "直播商品榜": "live",
    "视频商品榜": "video",
    "商品卡榜": "card",
}
for text, expect in product_phrases.items():
    check(f"商品榜识别：{text}", rk.detect_product_rank(text) == expect,
          rk.detect_product_rank(text))

video_phrases = {
    "参考带货视频榜": "commerce",
    "帮我拆图文带货榜": "image",
    "AI带货号": "ai",
    "热门视频榜": "hot_video",
    "黄金3秒台词榜": "golden",
    "黄金三秒榜": "golden",
    "官方热点榜": "official_hot",
    "热门话题榜": "topic",
    # 长别名优先，不能被"视频榜"抢先命中
    "拆解带货视频榜的手法": "commerce",
}
for text, expect in video_phrases.items():
    check(f"视频榜识别：{text}", rk.detect_video_rank(text) == expect,
          rk.detect_video_rank(text))

for text, expect in [("日榜", "day"), ("近7天", "week"), ("月榜", "month"),
                     ("近30天销量高", "month"), ("一周爆款", "week")]:
    check(f"周期识别：{text}", rk.detect_period(text) == expect,
          rk.detect_period(text))

check("未提榜单不误锁", rk.detect_product_rank("看100-200元的爆款美妆") == ""
      and rk.detect_video_rank("看100-200元的爆款美妆") == "", "")

# ---------- 榜单 → 官方查询参数 ----------
check("销量榜按周期销量排序",
      rk.product_query_options("sales", "week")["opts"]["sort"] == "duration_volume", "")
check("销量榜周榜 day_type=7",
      rk.product_query_options("sales", "week")["day_type"] == 7, "")
check("热推榜按关联达人数排序",
      rk.product_query_options("hot")["opts"]["sort"] == "duration_author_count", "")
check("潜力爆品榜带新上架筛选",
      rk.product_query_options("potential")["opts"].get("is_new_product") == 1, "")
check("直播商品榜限定直播渠道",
      rk.product_query_options("live")["opts"].get("most_volume") == 2, "")
check("视频商品榜不按单一销售方式硬剔除",
      rk.product_query_options("video")["opts"]["sort"] == "duration_aweme_amount"
      and "most_volume" not in rk.product_query_options("video")["opts"],
      str(rk.product_query_options("video")["opts"]))
check("商品卡榜限定商品卡渠道",
      rk.product_query_options("card")["opts"].get("most_volume") == 3, "")
check("未锁榜时默认按短视频带货优先（视频销售额倒序、不传most_volume）",
      rk.product_query_options("")["opts"]["sort"] == "duration_aweme_amount"
      and "most_volume" not in rk.product_query_options("")["opts"],
      str(rk.product_query_options("")["opts"]))

check("带货视频榜按销售额排序",
      rk.video_query_options("commerce")["opts"]["sort"] == "product_amount", "")
check("图文榜筛选图文视频",
      rk.video_query_options("image")["opts"].get("aweme_graph_type") == 1, "")
check("AI带货号筛选 AI 视频",
      rk.video_query_options("ai")["opts"].get("is_ai") == 1, "")
check("热门视频榜按点赞排序",
      rk.video_query_options("hot_video")["opts"]["sort"] == "digg_count", "")
check("热门视频榜走视频库接口",
      rk.video_query_options("hot_video")["api"] == "video_library_custom_search_video", "")
check("黄金3秒榜走官方榜单 API",
      rk.video_query_options("golden")["api"] == "video_golden_three_second_rank", "")
check("黄金3秒榜周榜 date_type=7",
      rk.video_query_options("golden", "week")["opts"]["date_type"] == 7, "")
check("黄金3秒榜默认按关联视频数",
      rk.video_query_options("golden")["opts"]["sort_type"] == "ac", "")
check("官方热点榜筛选热点视频",
      rk.video_query_options("official_hot")["opts"].get("is_hot") == 1, "")

# ---------- 缓存 key 隔离 ----------
keys = [
    cm.cache_key("美妆护肤", "近7日", "100-200", "", "", "sales", "week"),
    cm.cache_key("美妆护肤", "近7日", "100-200", "", "", "hot", "week"),
    cm.cache_key("美妆护肤", "近7日", "100-200", "", "", "sales", "month"),
]
check("榜单与周期互不串缓存", len(set(keys)) == 3, str(keys))
check("旧调用缓存 key 保持兼容", cm.cache_key("美妆护肤", "近7日", "100-200", "", "")
      == cm.cache_key("美妆护肤", "近7日", "100-200", "", "", "auto", "auto"), "")
check("视频榜与黄金3秒榜缓存隔离",
      v._cache_key("美妆护肤", "commerce", "week") != v._cache_key("美妆护肤", "golden", "week"), "")

# ---------- 参数提取落地 ----------
parsed = extract_by_rules("用抖音销量榜选品，参考黄金3秒台词榜，近7天，100-200元")
check("规则提取商品榜", parsed["product_rank"] == "sales", parsed["product_rank"])
check("规则提取视频榜", parsed["video_rank"] == "golden", parsed["video_rank"])
check("规则提取周期", parsed["rank_period"] == "week", parsed["rank_period"])
ctx = rk.resolve_ranking_context(RunInput(
    product_rank="sales",
    selection_criteria="参考直播商品榜",
    filter_sales_period="近7日销量高增长",
    rank_period="month",
))
check("显式字段优先于原文", ctx["product_rank"] == "sales" and ctx["period"] == "month", str(ctx))
ctx2 = rk.resolve_ranking_context(RunInput(selection_criteria="参考热门话题榜，近7天"))
check("原文兜底锁视频榜", ctx2["video_rank"] == "topic" and ctx2["period"] == "week", str(ctx2))
check("不支持榜单给明确提示",
      "暂无开放 API 口径" in rk.resolve_ranking_context(
          RunInput(selection_criteria="看历史同期榜"))["notice"], "")

# ---------- 商品链路：榜单参数真的进接口 ----------
captured = []


def fake_product_post(cfg, api, query, timeout_s, conn=None):
    captured.append((api, query))
    if api == "product_category_search":
        return {"code": 0, "data": {"data": [{"category_id": "cat-1"}]}}
    if api == "product_library_custom_search_product":
        return {"code": 0, "data": {"data": {"list": [{
            "商品的标题": "自测商品", "商品 ID": "p1", "所属品牌名称": "自测品牌",
            "周期内销售额": "5w~10w", "周期内销量": "1000~5000", "蝉选佣金比例": 20,
        }]}}}
    raise AssertionError("不应调用：" + api)


# This case verifies the explicitly unentitled (search-ordering) route.
from app.chanmama.permissions import store_snapshot
store_snapshot(conn, cm._live_config(conn)["api_key"], {"rights": {"product_library_custom_search_product": {}}})
c = cm.ChanmamaClient(conn)
c._post = fake_product_post
result = c.get_candidates(category="美妆护肤", sales_period="近7日销量高增长",
                          price_range="100-200", efficacy="", brand="",
                          rank="sales", period="week")
product_query = [q for api, q in captured if api == "product_library_custom_search_product"][0]
check("商品榜 sort 进入接口", product_query.get("sort") == "duration_volume", str(product_query))
check("商品榜周期 day_type 进入接口", product_query.get("day_type") == 7, str(product_query))
check("商品榜取到商品", len(result.products) == 1, str(len(result.products)))
check("商品榜说明写明榜单名", "抖音销量榜" in result.note, result.note)

# ---------- 视频黄金3秒榜：官方榜单 API + 展开关联视频 ----------
calls = []


def fake_post(cfg, api, query, timeout_s, conn=None):
    calls.append((api, query))
    if api == "product_category_search":
        return {"code": 0, "data": {"data": [{"category_id": "cat-1"}]}}
    if api == "video_golden_three_second_rank":
        return {"code": 0, "data": {"data": {"list": [{
            "排名": "1",
            "黄金 3 秒台词": "男生不擦面霜怎么知道自己有多帅",
            "关联视频TOP3": [
                {"视频ID": "aweme-1", "视频标题": "面霜钩子", "点赞数": "1000",
                 "销售额": "5w~10w", "销售额指数": "10799", "销量": "500~1000",
                 "达人昵称": "达人A", "达人粉丝数": "10000", "商品标题": "别家面霜"}
            ],
        }]}}}
    raise AssertionError("不应调用其他接口：" + api)


c2 = cm.ChanmamaClient(conn)
c2._post = fake_post
golden = v.resolve_video_benchmarks(
    "chanmama", conn=conn, client=c2, post_fn=fake_post,
    keyword="美妆护肤", rank="golden", period="week",
)
golden_query = [q for api, q in calls if api == "video_golden_three_second_rank"][0]
check("黄金3秒榜 category_id 来自类目接口",
      golden_query.get("category_id") == "cat-1", str(golden_query))
check("黄金3秒榜 date_type=7", golden_query.get("date_type") == 7, str(golden_query))
check("黄金3秒榜 sort_type=ac", golden_query.get("sort_type") == "ac", str(golden_query))
check("黄金3秒榜展开关联视频", len(golden.videos) == 1, str(len(golden.videos)))
check("黄金3秒榜保留首句台词",
      golden.videos[0].get("hook_line", "").startswith("男生"), str(golden.videos[0]))
check("手法线索包含首句台词",
      "开头首句台词" in golden.method, golden.method[:300])
check("黄金3秒榜说明写明榜单名", "黄金3秒台词榜" in golden.note, golden.note)
check("黄金3秒榜不重复调详情接口",
      all(api != "video_detail_info" for api, _ in calls), str(calls))

# ---------- 热门视频榜：视频库接口 + 点赞排序 ----------
hot_calls = []


def fake_hot_post(cfg, api, query, timeout_s, conn=None):
    hot_calls.append((api, query))
    if api != "video_library_custom_search_video":
        raise AssertionError("不应调用：" + api)
    return {"code": 0, "data": {"data": {"list": [{
        "视频信息": {
            "视频ID": "aweme-hot", "视频标题": "热门钩子", "点赞数": "500000",
            "评论数": "1000", "转发数": "2000", "视频销售额": "0",
            "视频销售额指数": "-", "视频销量": "0", "视频时长": 20,
            "看后搜小蓝词": ["热点词"],
        },
        "达人信息": {"达人名称": "热门达人", "粉丝数": "1000000"},
    }]}}}


hot = v.resolve_video_benchmarks(
    "chanmama", conn=conn, post_fn=fake_hot_post,
    keyword="美妆护肤", rank="hot_video", period="week",
)
check("热门视频榜调视频库接口",
      hot_calls and hot_calls[0][0] == "video_library_custom_search_video", str(hot_calls))
check("热门视频榜按点赞排序",
      hot_calls and hot_calls[0][1]["sort"] == "digg_count", str(hot_calls))
check("热门视频榜带周期窗口",
      hot_calls and bool(hot_calls[0][1].get("create_start_time")), str(hot_calls))
check("热门视频榜说明写明榜单名", "热门视频榜" in hot.note, hot.note)
check("热门视频榜样本可用", len(hot.videos) == 1, str(len(hot.videos)))

print(f"通过 {passed} 项，失败 {failed} 项")
sys.exit(1 if failed else 0)
