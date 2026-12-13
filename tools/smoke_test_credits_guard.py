# -*- coding: utf-8 -*-
"""省积分 5 项硬护栏自测（全程 Mock，绝不联网、绝不消耗蝉妈妈积分）。

覆盖：
1. 单轮取数硬封顶：商品搜索固定第 1 页；基础信息≤3；视频样本/详情可配；
   黄金 3 秒榜不重复调详情。
2. 缓存落盘 + 复用：SQLite 重启后仍在；过期缓存 0 积分复用；无缓存明确报错；
   缓存时长 60/1440/10080 生效。
3. 断点续跑：取数成功即落 run_pulls；重试复用商品/视频，大模型续跑。
4. 积分台账：解析 remaining_ai_score_decimal，算本轮实耗；低余额 409 二次确认。
5. 一键固化快照：脱敏、不含 Key、可回填样例。
"""
import asyncio
import json
import sqlite3
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import app.config as cfg

TMP = Path(tempfile.mkdtemp(prefix="wb-guard-"))
cfg.settings.data_dir = TMP
cfg.settings.db_path = TMP / "workbench.db"
cfg.settings.jwt_secret_file = TMP / ".jwt.key"
cfg.settings.fernet_key_file = TMP / ".fernet.key"

from app.chanmama import client as cm  # noqa: E402
from app.chanmama import videos as vd  # noqa: E402
from app.chanmama.client import ChanmamaResult  # noqa: E402
from app.chanmama.videos import VideoBenchmarkResult  # noqa: E402
from app.db.base import connect, ensure_schema  # noqa: E402
from app.security import hash_password  # noqa: E402
from app.snapshot import save_run_snapshot  # noqa: E402
from app.workflow.inputs import RunInput  # noqa: E402
from app.workflow.products import parse_candidates  # noqa: E402

passed = failed = 0
notes: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    global passed, failed
    if ok:
        passed += 1
        print(f"PASS {name}")
    else:
        failed += 1
        print(f"FAIL {name} — {detail}")
        notes.append(name)


def set_setting(conn, key: str, value) -> None:
    conn.execute(
        "INSERT INTO settings (key, value) VALUES (?, ?)"
        " ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, str(value)),
    )
    conn.commit()


def del_setting(conn, key: str) -> None:
    conn.execute("DELETE FROM settings WHERE key = ?", (key,))
    conn.commit()


def db() -> sqlite3.Connection:
    conn = connect()
    conn.row_factory = sqlite3.Row
    return conn


BOOM_CALLS = {"n": 0}


def boom(*args, **kwargs):
    BOOM_CALLS["n"] += 1
    raise AssertionError("测试中出现了真实网络请求（可能扣积分）")


def fake_resp(payload, status_code=200):
    class R:
        def __init__(self):
            self.status_code = status_code

        def json(self):
            return payload

    return R()


# ---------------------------------------------------------------- 初始化
conn = db()
ensure_schema(conn)
conn.execute(
    "INSERT OR IGNORE INTO users (username, password_hash, role, must_change_password)"
    " VALUES ('admin', ?, 'admin', 0)",
    (hash_password("Admin2026!"),),
)
conn.commit()

# 0) 新表存在
tables = {r["name"] for r in conn.execute(
    "SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
check("表 run_pulls 已建", "run_pulls" in tables)
check("表 credits_log 已建", "credits_log" in tables)
cols = {r["name"] for r in conn.execute("PRAGMA table_info(run_pulls)").fetchall()}
check("run_pulls 存商品/视频/基础信息",
      {"products_json", "video_json", "basic_json"}.issubset(cols), str(cols))

_orig_get, _orig_post = cm.httpx.get, cm.httpx.post
cm.httpx.get = boom
cm.httpx.post = boom
try:
    # ------------------------------------------------------------ 1) 缓存隔离
    now = 1000000.0
    conn.execute("DELETE FROM chanmama_cache")
    conn.execute(
        "INSERT INTO chanmama_cache VALUES (?,?,?,?)",
        ("vmethod_video1", json.dumps([{"title": "视频样本"}]), now, now + 60),
    )
    conn.execute(
        "INSERT INTO chanmama_cache VALUES (?,?,?,?)",
        ("basic_p1", json.dumps({"filing_no": "X"}), now, now + 60),
    )
    conn.execute(
        "INSERT INTO chanmama_cache VALUES (?,?,?,?)",
        ("prodkey1", json.dumps([{"title": "口红A", "promotion_id": "p1"}]), now, now + 60),
    )
    conn.commit()
    hit = cm._read_any_cache(conn, "no_such_key", video=False)
    check("商品回退不吃 basic_ 单品信息", isinstance(hit["payload"], list), str(type(hit["payload"])))
    check("商品回退命中最近商品缓存", hit["payload"][0]["title"] == "口红A")
    check("非精确命中标记 exact=False", hit["exact"] is False)
    vhit = cm._read_any_cache(conn, "no_such_key", video=True)
    check("视频不允许跨键回退", vhit is None)

    # ------------------------------------------------------------ 2) 复用缓存 0 积分
    class FakeInput:
        category = "彩妆香氛"
        target_categories = "彩妆香氛"
        category_explicit = "1"
        filter_sales_period = ""
        filter_price_range = "100-200元"
        filter_efficacy = ""
        reference_brand = ""

    key = cm.cache_key("彩妆香氛", "", "100-200元", "", "", "sales", "week")
    expired = now - 7200
    conn.execute("DELETE FROM chanmama_cache")
    conn.execute(
        "INSERT INTO chanmama_cache VALUES (?,?,?,?)",
        (key, json.dumps([{"title": "口红B", "promotion_id": "p9", "price": "139"}],
                         ensure_ascii=False), expired, expired + 60),
    )
    conn.commit()
    BOOM_CALLS["n"] = 0
    res = cm.resolve_candidates("chanmama", FakeInput(), conn, rank="sales",
                                period="week", reuse_cache=True)
    check("复用过期缓存仍取到商品", len(res.products) == 1 and res.products[0].title == "口红B")
    check("复用来源标记 chanmama_reuse", res.source == "chanmama_reuse", res.source)
    check("复用说明写明 0 积分", "0 积分" in res.note, res.note[:60])
    check("复用缓存全程 0 网络请求", BOOM_CALLS["n"] == 0, f"实际 {BOOM_CALLS['n']} 次")

    empty = cm.ChanmamaResult(products=parse_candidates(
        json.dumps([{"title": "口红C", "price": "99"}], ensure_ascii=False)))
    conn.execute("DELETE FROM chanmama_cache")
    conn.commit()
    err = ""
    try:
        cm.resolve_candidates("chanmama", FakeInput(), conn, rank="sales",
                              period="week", reuse_cache=True)
    except cm.ChanmamaError as exc:
        err = str(exc)
    check("复用无缓存时明确报错", "没有可回放的缓存" in err, err[:80])
    check("无缓存报错不联网", BOOM_CALLS["n"] == 0, f"实际 {BOOM_CALLS['n']} 次")

    # ------------------------------------------------------------ 3) 缓存时长三档
    for ttl, label in ((60, "60 分钟"), (1440, "24 小时"), (10080, "7 天")):
        set_setting(conn, "chanmama_cache_ttl_min", ttl)
        check(f"缓存时长 {label} 生效", cm.cache_ttl_minutes(conn) == ttl,
              str(cm.cache_ttl_minutes(conn)))
    set_setting(conn, "chanmama_cache_ttl_min", 1440)
    cm._write_cache(conn, "ttl_probe", parse_candidates(
        json.dumps([{"title": "缓存持久化探针"}], ensure_ascii=False)), 1440)
    row = conn.execute(
        "SELECT expires_at, fetched_at FROM chanmama_cache WHERE cache_key='ttl_probe'"
    ).fetchone()
    check("TTL 写入为 24 小时", abs((row["expires_at"] - row["fetched_at"]) - 86400) < 5)
    conn.close()
    conn2 = db()
    re = cm._read_cache(conn2, "ttl_probe")
    check("重开连接（模拟重启）缓存仍在", bool(re and re["payload"]))
    check("重启后缓存未过期", bool(re and re["fresh"]))
    check("重启后仍可 0 积分命中", cm.cache_ttl_minutes(conn2) == 1440)
    conn2.close()
    conn = db()

    # ------------------------------------------------------------ 4) 基础信息封顶
    for v, expect in ((1, 1), (2, 2), (3, 3), (9, 3), (0, 1)):
        set_setting(conn, "chanmama_basic_info_limit", v)
        check(f"基础信息上限 {v}→{expect}", cm.basic_info_limit(conn) == expect,
              str(cm.basic_info_limit(conn)))
    set_setting(conn, "chanmama_basic_info_limit", 3)
    BOOM_CALLS["n"] = 0
    blank = cm.fetch_basic_info("p_no_live", conn, allow_live=False)
    check("allow_live=False 只读缓存", blank == {})
    check("allow_live=False 不联网", BOOM_CALLS["n"] == 0, f"实际 {BOOM_CALLS['n']} 次")

    # ------------------------------------------------------------ 5) 视频封顶 + 黄金榜
    def video_list(n=5):
        return [
            {"视频信息": {"视频标题": f"样本{i}", "视频ID": f"v{i}",
                          "视频销售额指数": str(1000 - i), "视频封面": "https://x/cover.jpg"},
             "带货商品信息": {"商品标题": "样本品"}}
            for i in range(n)
        ]

    detail_calls = {"n": 0}

    def fake_post(cfg_, api_name, query, timeout_s):
        # 与真实 _post 一致：返回已解析的 dict，而不是响应对象
        if api_name == "product_category_search":
            return {"code": 0, "data": {"data": [{"category_id": "cid1"}]}}
        if api_name == "video_detail_info":
            detail_calls["n"] += 1
            return {"code": 0, "data": {"data": {
                "视频脚本文案": f"详情台词{detail_calls['n']}",
                "视频信息": {"评论热词 TOP10": [{"评论热词": "好用", "热词出现次数": 3}]},
            }}}
        if api_name == "video_golden_three_second_rank":
            return {"code": 0, "data": {"data": {"list": [
                {"黄金 3 秒台词": "停！别划走", "排名": 1,
                 "关联视频TOP3": [{"视频标题": "黄金样本", "视频 ID": "g1",
                                   "销售额指数": 999}]}
            ]}}}
        return {"code": 0, "data": {"data": {"list": video_list()}}}

    vd._live_config = lambda c: {"base_url": "http://stub", "api_key": "k", "key_source": "db"}
    _vclient = cm.ChanmamaClient(conn)
    _vclient._post = lambda cfg_, api, query, t, conn_=None: fake_post(cfg_, api, query, t)
    set_setting(conn, "chanmama_video_limit", 3)
    set_setting(conn, "chanmama_video_detail_limit", 2)
    conn.execute("DELETE FROM chanmama_cache")
    conn.commit()
    detail_calls["n"] = 0
    rv = vd.resolve_video_benchmarks("chanmama", conn=conn, keyword="美妆",
                                     rank="", period="", post_fn=fake_post,
                                     client=_vclient)
    check("视频样本默认上限 3", len(rv.videos) == 3, str(len(rv.videos)))
    check("视频详情默认 2 条", detail_calls["n"] == 2, str(detail_calls["n"]))

    set_setting(conn, "chanmama_video_detail_limit", 1)
    conn.execute("DELETE FROM chanmama_cache")
    conn.commit()
    detail_calls["n"] = 0
    rv1 = vd.resolve_video_benchmarks("chanmama", conn=conn, keyword="彩妆香氛",
                                      rank="commerce", period="week", post_fn=fake_post,
                                      client=_vclient)
    check("视频详情可下调到 1 条", detail_calls["n"] == 1, str(detail_calls["n"]))
    check("详情下调不影响样本数", len(rv1.videos) == 3, str(len(rv1.videos)))

    set_setting(conn, "chanmama_video_detail_limit", 2)
    conn.execute("DELETE FROM chanmama_cache")
    conn.commit()
    detail_calls["n"] = 0
    rg = vd.resolve_video_benchmarks("chanmama", conn=conn, keyword="彩妆",
                                     rank="golden", period="week", post_fn=fake_post,
                                     client=_vclient)
    check("黄金 3 秒榜不重复调详情", detail_calls["n"] == 0, str(detail_calls["n"]))
    check("黄金榜仍取得样本", len(rg.videos) >= 1, str(len(rg.videos)))
    check("黄金榜首句台词保留", bool(rg.videos and rg.videos[0].get("hook_line")))

    # ------------------------------------------------------------ 6) 视频缓存复用
    key_v = vd._cache_key("美妆", "", "")
    expired = now - 99999
    conn.execute("DELETE FROM chanmama_cache")
    conn.execute(
        "INSERT INTO chanmama_cache VALUES (?,?,?,?)",
        (key_v, json.dumps([{"title": "缓存视频", "video_id": "cv1", "stat_window": "近7天"}]),
         expired, expired + 60),
    )
    conn.commit()
    BOOM_CALLS["n"] = 0
    vr = vd.resolve_video_benchmarks("chanmama", conn=conn, keyword="美妆",
                                     reuse_cache=True)
    check("复用视频缓存成功", vr.source == "chanmama_reuse" and len(vr.videos) == 1, vr.source)
    check("复用视频缓存 0 请求", BOOM_CALLS["n"] == 0, f"实际 {BOOM_CALLS['n']} 次")
    conn.execute("DELETE FROM chanmama_cache")
    conn.commit()
    vn = vd.resolve_video_benchmarks("chanmama", conn=conn, keyword="防晒",
                                     reuse_cache=True)
    check("无视频缓存不偷偷联网", BOOM_CALLS["n"] == 0 and vn.source == "unavailable",
          f"{vn.source}/{BOOM_CALLS['n']}")

    # ------------------------------------------------------------ 7) 积分台账
    conn.execute("DELETE FROM credits_log")
    conn.commit()
    cm.ledger_begin(conn, 42, snapshot=False)
    check("台账上下文绑定 run_id", cm.current_run_id() == 42)
    check("余额解析（小数全量值优先，不相加）", cm.credit_total_from_response(
        {"data": {"remaining_ai_score": 97, "remaining_ai_score_decimal": 97.5}}) == 97.5)
    check("余额字段缺失返回 None", cm.credit_total_from_response({"data": {"x": 1}}) is None)
    conn.execute(
        "INSERT INTO credits_log (run_id, source, remaining_total, delta, note)"
        " VALUES (42, 'baseline', 100, NULL, '测试基线')")
    conn.commit()
    cm.httpx.post = lambda *a, **k: fake_resp(
        {"code": 0, "msg": "ok", "data": {"list": [], "remaining_ai_score": 97,
                                          "remaining_ai_score_decimal": 97.5}})
    cm.ChanmamaClient(conn)._post({"base_url": "http://stub", "api_key": "k"}, "probe", {}, 5, conn)
    row = conn.execute("SELECT remaining_total, delta FROM credits_log ORDER BY id DESC LIMIT 1").fetchone()
    check("调用后落台账余额 97.5", abs(float(row["remaining_total"]) - 97.5) < 1e-6)
    check("单次实扣 2.5 分", abs(float(row["delta"]) - 2.5) < 1e-6, str(row["delta"]))
    s = cm.ledger_summary(conn, 42)
    check("本轮实耗汇总 2.5", abs(float(s["spent"]) - 2.5) < 1e-6, str(s))
    check("本轮结束后余额 97.5", abs(float(s["remaining_after"]) - 97.5) < 1e-6)
    check("本轮开始前余额 100", abs(float(s["remaining_before"]) - 100) < 1e-6)
    check("计费调用次数 1", s["calls"] == 1, str(s["calls"]))
    check("余额同步到状态缓存", abs(float(cm._CREDIT_CACHE["data"]["total"]) - 97.5) < 1e-6)
    cm.httpx.post = boom
    cm.ledger_end()

    # ------------------------------------------------------------ 8) 商品搜索固定第 1 页
    client = cm.ChanmamaClient(conn)
    captured = {}

    def fake_fetch_post(cfg_, api, query, timeout, conn_=None):
        captured.update({"api": api, "query": query})
        return {"code": 0, "data": {"data": {"list": [
            {"商品的标题": "固定页商品", "商品 ID": "p1",
             "蝉选佣金比例": "30", "周期内销售额": "100w+"}]}}}

    client._category_id = lambda *a, **k: "cid1"
    client._post = fake_fetch_post
    client._fetch_live({"base_url": "http://stub", "api_key": "k"}, {
        "category": "美妆护肤", "sales_period": "", "price_range": "100-200元",
        "efficacy": "", "brand": "", "rank": "sales", "period": "week",
    }, 5, conn)
    check("商品搜索 page 固定为 1", captured["query"].get("page") == 1,
          str(captured["query"].get("page")))
    check("商品搜索只有一个请求", captured["api"] == "product_library_custom_search_product")

    print(f"\n通过 {passed} 项，失败 {failed} 项（临时库：{TMP}）")
finally:
    cm.httpx.get, cm.httpx.post = _orig_get, _orig_post
    try:
        conn.close()
    except Exception:
        pass


# ================================================================ 运行级测试
def run_level() -> None:
    """断点续跑 + 低余额 + 快照 + 设置校验 + 前端标记。"""
    global passed, failed
    from fastapi.testclient import TestClient

    import app.workflow.router as wf_router
    from app.db.base import connect as db_connect
    from app.workflow.run import execute_run
    from tools.fake_llm import fake_chat

    conn = db_connect()
    set_setting(conn, "data_source_mode", "chanmama")
    set_setting(conn, "admission_gate_mode", "warn")
    set_setting(conn, "chanmama_basic_info_limit", 2)
    conn.execute("UPDATE api_keys SET is_active = 0")
    conn.execute(
        "INSERT INTO api_keys (label, provider, base_url, model, key_encrypted, is_active)"
        " VALUES ('Mock 测试', 'mock', '', 'mock', '', 1)")
    conn.commit()

    cand_json = json.dumps([
        {"title": "水感舒缓修护精华液", "price": "129", "commission_rate": "25%", "sales_amount_7d": "10w~20w",
         "promotion_id": "p1", "shop_name": "店A"},
        {"title": "双抗紧致精华液", "price": "179", "commission_rate": "22%", "sales_amount_7d": "10w~20w",
         "promotion_id": "p2"},
        {"title": "温和保湿眼霜", "price": "129", "commission_rate": "26%", "sales_amount_7d": "10w~20w",
         "promotion_id": "p3"},
        {"title": "第四款精华", "price": "159", "promotion_id": "p4"},
        {"title": "第五款面霜", "price": "199", "promotion_id": "p5"},
    ], ensure_ascii=False)
    rows = json.loads(cand_json)
    for row in rows[:3]:
        row.update(public_commission_rate=row["commission_rate"], chanxuan_commission_rate=row["commission_rate"],
                   search_commission_status="returned", stat_period="week", actual_price=int(row["price"]),
                   total_stock=100, filing_no="TEST-FILING")
    products = parse_candidates(json.dumps(rows, ensure_ascii=False))
    calls = {"resolve": 0, "video": 0, "basic": 0, "basic_live": 0}

    async def fake_exec(run_id, user_id, inp, chat_fn=None, resume_from=None):
        return await execute_run(run_id, user_id, inp, chat_fn, resume_from=resume_from)

    orig_resolve, orig_video, orig_basic = (
        cm.resolve_candidates, vd.resolve_video_benchmarks, cm.fetch_basic_info
    )
    orig_funnel = vd.resolve_product_video_funnel

    def fake_resolve(*a, **k):
        calls["resolve"] += 1
        return ChanmamaResult(products=products, source="chanmama", from_cache=False,
                              fetched_at=1.0, note="实时测试数据")

    def fake_video(*a, **k):
        calls["video"] += 1
        return VideoBenchmarkResult(
            videos=[{"title": "测试视频", "video_id": "v1", "sales_range": "1w~2w"}],
            source="chanmama", note="实时测试视频", evidence="证据", method="手法",
            stat_window="近7天",
        )

    def fake_basic(pid, c, client=None, post_fn=None, use_cache=True, allow_live=True):
        calls["basic"] += 1
        if allow_live:
            calls["basic_live"] += 1
        return {"filing_no": "粤G妆网备字2026", "main_image": "https://x/i.jpg",
                "product_link": "https://x/p.html", "good_rate": 98}

    cm.resolve_candidates = fake_resolve
    vd.resolve_video_benchmarks = fake_video
    vd.resolve_product_video_funnel = fake_video
    cm.fetch_basic_info = fake_basic
    cm.httpx.get = boom
    cm.httpx.post = boom
    try:
        conn.execute("INSERT INTO runs (user_id, status, inputs_json) VALUES (1,'running','{}')")
        run1 = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
        conn.commit()
        inp = RunInput(candidate_products=cand_json, reference_brand="珀莱雅")
        r1 = asyncio.run(execute_run(run1, 1, inp, chat_fn=fake_chat))
        check("实时轮成功", r1["status"] == "success", f"{r1.get('status')} {r1.get('error','')}")
        check("基础信息实时拉取只拉封顶数（≤2）", calls["basic_live"] <= 2, str(calls["basic_live"]))
        check("基础信息确有实时拉取", calls["basic_live"] >= 1, str(calls["basic_live"]))
        pull = conn.execute("SELECT * FROM run_pulls WHERE run_id = ?", (run1,)).fetchone()
        check("取数成功即写 run_pulls", bool(pull))
        check("run_pulls 存商品 JSON", bool(pull and json.loads(pull["products_json"])))
        check("run_pulls 存视频 JSON",
              bool(pull and json.loads(pull["video_json"]).get("videos")))
        check("run_pulls 存基础信息", bool(pull and json.loads(pull["basic_json"])))
        check("结果带本轮积分台账", "credits" in (r1.get("data_source") or {}))

        # 断点续跑：同参数、不带任何缓存，必须 0 次取数调用
        calls.update({"resolve": 0, "video": 0, "basic": 0, "basic_live": 0})
        conn.execute("INSERT INTO runs (user_id, status, inputs_json) VALUES (1,'running','{}')")
        run2 = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
        conn.commit()
        r2 = asyncio.run(execute_run(run2, 1, inp, chat_fn=fake_chat, resume_from=run1))
        check("断点续跑成功", r2["status"] == "success", f"{r2.get('status')} {r2.get('error','')}")
        check("续跑不重新取商品", calls["resolve"] == 0, str(calls["resolve"]))
        check("续跑不重新取视频", calls["video"] == 0, str(calls["video"]))
        check("续跑不实时拉基础信息", calls["basic_live"] == 0, str(calls["basic_live"]))
        check("续跑来源标注", (r2.get("data_source") or {}).get("source") == "chanmama_resume",
              str((r2.get("data_source") or {}).get("source")))
        check("续跑说明 0 积分", "0 积分" in ((r2.get("data_source") or {}).get("note") or ""))

        # 无快照的重试：退回重新取数（并在 note 里说清楚）
        conn.execute("INSERT INTO runs (user_id, status, inputs_json) VALUES (1,'failed','{}')")
        run3 = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
        conn.commit()
        r3 = asyncio.run(execute_run(run3, 1, inp, chat_fn=fake_chat, resume_from=99999))
        check("无快照续跑自动退回取数", calls["resolve"] >= 1, str(calls["resolve"]))
        check("无快照仍能跑通", r3["status"] == "success", str(r3.get("status")))

        # 设置保存：replay 必须被接受（旧版 400 bug）
        from app.main import app

        c = TestClient(app)
        tok = c.post("/api/auth/login",
                     json={"username": "admin", "password": "Admin2026!"}).json()["token"]
        h = {"Authorization": f"Bearer {tok}"}
        r = c.patch("/api/admin/settings", json={"data_source_mode": "replay"}, headers=h)
        check("设置接受 replay 模式", r.status_code == 200, f"{r.status_code} {r.text[:80]}")
        set_setting(conn, "data_source_mode", "chanmama")
        r = c.patch("/api/admin/settings", json={"chanmama_video_limit": 9}, headers=h)
        check("非法视频上限被拒", r.status_code == 400, str(r.status_code))
        r = c.patch("/api/admin/settings",
                    json={"chanmama_cache_ttl_min": 10080,
                          "chanmama_video_detail_limit": 1,
                          "chanmama_basic_info_limit": 2,
                          "chanmama_low_credit_threshold": 20}, headers=h)
        check("护栏设置保存成功", r.status_code == 200, r.text[:80])
        ck = c.get("/api/chanmama/status", headers=h).json()
        check("状态带缓存时长 10080", ck["guard"]["cache_ttl_min"] == 10080, str(ck.get("guard")))
        check("状态带详情上限 1", ck["guard"]["video_detail_limit"] == 1, str(ck.get("guard")))
        check("状态带低余额阈值 20", abs(ck["guard"]["low_credit_threshold"] - 20) < 1e-6)
        check("状态带积分台账字段", "credit_ledger" in ck)

        # 低余额 409 + 二次确认后放行
        orig_snap = cm.credit_snapshot
        orig_start = wf_router.start_run
        started = {}

        def fake_start(user_id, inp_, chat_fn=None, resume_from=None):
            started["resume_from"] = resume_from
            return 999

        cm.credit_snapshot = lambda *a, **k: {"score": 5, "decimal": 0, "total": 5.0}
        wf_router.start_run = fake_start
        try:
            body = {"category": "美妆护肤", "selection_criteria": "测试"}
            r = c.post("/api/runs", json=body, headers=h)
            check("低余额返回 409", r.status_code == 409, str(r.status_code))
            check("409 说明阈值与余额", "低于安全阈值" in r.text and "5" in r.text, r.text[:120])
            r2 = c.post("/api/runs", json={**body, "allow_low_credit": "1"}, headers=h)
            check("二次确认后放行", r2.status_code == 200 and r2.json()["run_id"] == 999,
                  r2.text[:120])
            # 勾选复用缓存时不做余额拦截
            r3 = c.post("/api/runs", json={**body, "reuse_cache": "1"}, headers=h)
            check("复用缓存不拦截", r3.status_code == 200, str(r3.status_code))
        finally:
            cm.credit_snapshot = orig_snap
            wf_router.start_run = orig_start

        # 历史接口暴露 can_resume 与快照摘要
        d = c.get(f"/api/runs/{run1}", headers=h).json()
        check("历史详情带 can_resume", d.get("can_resume") is True, str(d.get("can_resume")))
        check("历史详情带 pull 摘要", d.get("pull", {}).get("products", 0) >= 3, str(d.get("pull")))

        # 重试接口：有快照 → resume_from=源轮次
        wf_router.start_run = fake_start
        try:
            r = c.post(f"/api/runs/{run1}/retry", json={}, headers=h)
            check("重试接口 200", r.status_code == 200, r.text[:80])
            check("重试复用快照", r.json().get("resumed") is True)
            check("重试传 resume_from", started.get("resume_from") == run1, str(started))
            conn.execute(
                "INSERT INTO runs (user_id, status, inputs_json) VALUES (1,'failed', ?)",
                (json.dumps(inp.model_dump(), ensure_ascii=False),))
            run_empty = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
            conn.commit()
            r = c.post(f"/api/runs/{run_empty}/retry", json={}, headers=h)
            check("无快照重试标记 resumed=False", r.json().get("resumed") is False, r.text[:80])
        finally:
            wf_router.start_run = orig_start

        # 快照固化：脱敏 + 回填样例
        # 故意往快照里塞凭证字段，验证固化时会被剔除
        _prods = json.loads(pull["products_json"] or "[]")
        _prods[0]["api_key"] = "SECRET-KEY-123"
        _prods[0]["source_note"] = "Bearer SECRET"
        _prods[0]["token"] = "SECRET"
        conn.execute("UPDATE run_pulls SET products_json = ? WHERE run_id = ?",
                     (json.dumps(_prods, ensure_ascii=False), run1))
        conn.commit()
        seeds = TMP / "seeds"
        data_root = TMP / "data"
        snap = save_run_snapshot(run1, data_dir=data_root, seeds_dir=seeds, conn=conn)
        check("快照固化成功", snap["ok"] and snap["products"] >= 3, str(snap))
        arc = Path(snap["archive"])
        check("快照归档文件存在", arc.exists())
        text = arc.read_text(encoding="utf-8")
        check("快照不含 api_key 字段", '"api_key":' not in text.lower())
        check("快照不含 Key 明文", "SECRET" not in text)
        check("快照元信息声明未写 Key", '"api_key_written_to_file": false' in text)
        check("样例商品文件已回填", (seeds / "sample_products.json").exists())
        check("样例视频文件已回填", (seeds / "sample_videos.json").exists())
        check("快照视频数正确", snap["videos"] == 1, str(snap["videos"]))

        # 快照接口（管理员）——换成替身，避免覆盖仓库种子
        import app.snapshot as snap_mod
        orig_save = snap_mod.save_run_snapshot
        snap_mod.save_run_snapshot = lambda rid, **k: {"ok": True, "run_id": rid,
                                                       "products": 3, "videos": 1,
                                                       "note": "替身"}
        try:
            r = c.post(f"/api/runs/{run1}/snapshot", headers=h)
            check("快照接口 200", r.status_code == 200 and r.json()["ok"], r.text[:80])
        finally:
            snap_mod.save_run_snapshot = orig_save

        # 前端标记
        home = c.get("/").text
        check("工作台有复用缓存勾选框", 'id="reuseCache"' in home)
        check("工作台有本轮耗分位", 'id="runCredits"' in home)
        check("工作台有快照按钮", 'id="snapshotBtn"' in home)
        admin = c.get("/admin").text
        check("后台有缓存时长下拉", 'id="cacheTtl"' in admin)
        check("后台有详情上限下拉", 'id="videoDetailLimit"' in admin)
        check("后台有低余额阈值", 'id="lowCreditThreshold"' in admin)
        js = c.get("/static/app.js").text
        check("前端走重试接口", "/retry" in js)
        check("前端带低余额确认", "allow_low_credit" in js)
        check("前端提交复用缓存", "reuse_cache" in js)
    finally:
        cm.resolve_candidates = orig_resolve
        vd.resolve_video_benchmarks = orig_video
        vd.resolve_product_video_funnel = orig_funnel
        cm.fetch_basic_info = orig_basic
        cm.httpx.get, cm.httpx.post = boom, boom
        try:
            conn.close()
        except Exception:
            pass


try:
    run_level()
except Exception as exc:
    failed += 1
    print(f"FAIL 运行级测试异常 — {type(exc).__name__}: {exc}")
    import traceback
    traceback.print_exc()

print(f"\n总计：通过 {passed} 项，失败 {failed} 项")
for n in notes:
    print("  失败：", n)
sys.exit(1 if failed else 0)
