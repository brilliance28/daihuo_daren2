# -*- coding: utf-8 -*-
"""缓存回放模式自测：不联网、不计积分、缺缓存要说清楚。

设计意图：蝉妈妈积分耗尽时，仍要用**真实历史数据**把 8 环节流程跑通，
而不是被迫用编造的样例。回放必须满足三条硬约束：
1. 绝不发起任何 HTTP 请求（否则可能扣积分）；
2. 数据来源标注清楚（抓取时间、是否同条件、非实时）；
3. 没有缓存时明确报错，不许悄悄换成样例冒充实数据。
"""
import json
import sqlite3
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.chanmama import client as cm  # noqa: E402
from app.chanmama import videos as vd  # noqa: E402

passed = 0
failed = 0
notes: list[str] = []


def check(name: str, cond: bool, note: str = ""):
    global passed, failed
    if cond:
        passed += 1
    else:
        failed += 1
        notes.append(f"{name} {note}")


def make_db(rows):
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute(
        "CREATE TABLE chanmama_cache (cache_key TEXT PRIMARY KEY, payload_json TEXT,"
        " fetched_at REAL, expires_at REAL)"
    )
    for key, payload, fetched in rows:
        conn.execute(
            "INSERT INTO chanmama_cache VALUES (?,?,?,?)",
            (key, json.dumps(payload, ensure_ascii=False), fetched, fetched + 3600),
        )
    conn.commit()
    return conn


def product_payload(n=3):
    return [
        {"title": f"口红{i}", "brand": "TEST", "promotion_id": f"p{i}"}
        for i in range(n)
    ]


# 任何真实网络调用都视为失败（回放不许花钱）
def _boom(*a, **k):
    raise AssertionError("回放模式发起了网络请求，可能扣积分！")


_orig_get, _orig_post = cm.httpx.get, cm.httpx.post
cm.httpx.get = _boom
cm.httpx.post = _boom
try:
    now = time.time()

    # 1) 精确命中：同条件缓存
    key_hit = cm.cache_key("彩妆香氛", "", "100-200元", "", "", "sales", "week")
    conn = make_db([(key_hit, product_payload(3), now - 600)])
    inp_hit = type("I", (), {
        "category": "彩妆香氛", "target_categories": "彩妆香氛", "category_explicit": "1",
        "filter_sales_period": "", "filter_price_range": "100-200元", "filter_efficacy": "",
    })()
    r = cm.resolve_candidates("replay", inp_hit, conn, rank="sales", period="week")
    check("精确命中返回商品", len(r.products) == 3, str(len(r.products)))
    check("来源标记为回放", r.source == "chanmama_replay", r.source)
    check("from_cache=True", r.from_cache is True)
    check("说明含“非实时”", "非实时" in r.note, r.note[:80])
    check("说明含“不计积分”", "不计积分" in r.note, r.note[:80])
    check("精确命中标注“条件与本次一致”", "条件与本次一致" in r.note, r.note[:80])

    # 2) 条件不同：跨批、跨 TTL 聚合，并声明不一致。
    older = [{"title": "旧批气垫", "promotion_id": "old"}, *product_payload(1)]
    conn2 = make_db([("older_key", older, now - 8000), ("other_key_abc", product_payload(5), now - 4000)])
    r2 = cm.resolve_candidates("replay", inp_hit, conn2, rank="sales", period="week")
    check("跨批包含旧商品并去重", len(r2.products) == 6 and any(p.title == "旧批气垫" for p in r2.products))
    check("明确标注两批和条件不一致", "2 批" in r2.note and "不完全一致" in r2.note, r2.note[:80])
    check("回退时仍标注非实时", "非实时" in r2.note)

    # 3) 完全没缓存：必须报错，不许拿样例冒充
    conn3 = make_db([])
    err = ""
    try:
        cm.resolve_candidates("replay", inp_hit, conn3, rank="sales", period="week")
    except cm.ChanmamaError as exc:
        err = str(exc)
    check("无缓存时报 ChanmamaError", "本地没有可回放的缓存" in err, err[:80])
    check("报错给出两条替代路径", "实时模式" in err and "测试样例模式" in err)

    # 4) 视频回放：命中缓存
    vkey = vd._cache_key("彩妆香氛", "commerce", "week")
    vids = [{"title": "爆款视频A", "rank_value": 10, "stat_window": "近30天"}]
    conn4 = make_db([(vkey, vids, now - 600)])
    vr = vd.resolve_video_benchmarks("replay", conn=conn4, keyword="彩妆香氛",
                                    rank="commerce", period="week")
    check("视频回放命中", len(vr.videos) == 1, str(len(vr.videos)))
    check("视频来源标记回放", vr.source == "chanmama_replay", vr.source)
    check("视频说明含不计积分", "不计积分" in (vr.note or ""), (vr.note or "")[:80])

    # 5) 视频精确键未命中：复用历史真实视频；库内无真实记录才退回样例
    conn5 = make_db([("vmethod_old", [{"title": "历史真实视频", "url": "https://v.douyin.com/real"}], now - 90000)])
    vr2 = vd.resolve_video_benchmarks("replay", conn=conn5, keyword="未命中关键词",
                                     rank="commerce", period="week")
    check("视频未命中复用历史真实缓存", vr2.source == "chanmama_replay" and len(vr2.videos) == 1)
    check("历史缓存保留抖音链接", vr2.videos[0].get("url") == "https://v.douyin.com/real")
    check("历史复用说明透明", "未命中精确视频缓存" in vr2.note and "0 积分" in vr2.note)
    from app.chanmama.client import read_product_pool
    check("视频商品缓存严格隔离", read_product_pool(conn5)["payload"] == [])
    conn6 = make_db([])
    vr3 = vd.resolve_video_benchmarks("replay", conn=conn6, keyword="无缓存",
                                     rank="commerce", period="week")
    check("视频库无缓存退回样例", vr3.source == "sample", vr3.source)
    check("退回样例时说明原因", "没有真实视频缓存" in (vr3.note or ""), vr3.note)
finally:
    cm.httpx.get, cm.httpx.post = _orig_get, _orig_post

print(f"通过 {passed} 项，失败 {failed} 项")
for n in notes:
    print("  失败：", n)
sys.exit(1 if failed else 0)
