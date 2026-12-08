# -*- coding: utf-8 -*-
"""步骤 ③ 自测：蝉妈妈双模式 + 缓存/节流/重试（不联网）。

实时接口用注入的 fake fetch_fn 代替；未接通时必须明确报错、不伪装。
"""
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import app.config as cfg

TMP = Path(tempfile.mkdtemp(prefix="wb-step3-"))
cfg.settings.data_dir = TMP
cfg.settings.db_path = TMP / "workbench.db"
cfg.settings.jwt_secret_file = TMP / ".jwt.key"
cfg.settings.fernet_key_file = TMP / ".fernet.key"

from app.chanmama import client as cm  # noqa: E402
from app.db.base import connect  # noqa: E402
from app.db.init_db import init_db  # noqa: E402
from app.workflow.inputs import RunInput  # noqa: E402

passed = failed = 0


def check(name: str, ok: bool, detail: str = "") -> None:
    global passed, failed
    if ok:
        passed += 1
        print(f"PASS {name}")
    else:
        failed += 1
        print(f"FAIL {name} — {detail}")


FAKE_LIVE = [
    {"title": "实时商品A", "brand": "珀莱雅", "price": "99",
     "sales_trend": "近7日销量环比上升10%", "commission_rate": "20%",
     "selling_points_raw": "实时卖点1、实时卖点2"},
    {"title": "实时商品B", "brand": "珀莱雅", "price": "199",
     "sales_trend": "近7日销量环比上升5%", "commission_rate": "18%",
     "selling_points_raw": "实时卖点3"},
]


def main() -> int:
    init_db()
    conn = connect()
    inp = RunInput()

    # ---------- 样例模式 ----------
    r = cm.resolve_candidates("sample", inp, conn)
    check("样例模式至少 3 款", len(r.products) >= 3, str(len(r.products)))
    check("样例模式 source=sample", r.source == "sample", r.source)
    check("样例模式标注非实时", "快照" in r.note and "非实时" in r.note, r.note)
    check("样例价格缺失不臆造", all(p.price == 0 and p.price_status for p in r.products))

    # ---------- 实时模式未配置 ----------
    try:
        cm.resolve_candidates("chanmama", inp, conn)
        check("未接通应抛错", False, "未抛错")
    except cm.NotConfiguredError as exc:
        check("未接通应抛错", "未接通" in str(exc), str(exc)[:80])
    check("未接通不写假缓存",
          conn.execute("SELECT COUNT(*) c FROM chanmama_cache").fetchone()["c"] == 0)

    # ---------- 配置实时接口（fake fetch） ----------
    from app.security import encrypt_secret

    conn.execute(
        "INSERT INTO api_keys (label, provider, base_url, model, key_encrypted, is_active)"
        " VALUES ('Chanmama', 'chanmama', '', '', ?, 1)",
        (encrypt_secret("fake-key-1234"),),
    )
    conn.execute(
        "INSERT INTO settings (key, value) VALUES ('chanmama_base_url', 'https://fake.chanmama.test')"
        " ON CONFLICT(key) DO UPDATE SET value=excluded.value"
    )
    conn.commit()

    calls = {"n": 0}

    def fake_fetch(base_url, api_key, params):
        calls["n"] += 1
        assert api_key == "fake-key-1234", "Key 应解密后传入，不含明文存储值以外的东西"
        return FAKE_LIVE

    client = cm.ChanmamaClient(conn, fetch_fn=fake_fetch)
    r1 = client.get_candidates(category="美妆护肤", sales_period="近7日",
                               price_range="100-200元", efficacy="修护",
                               brand="珀莱雅")
    check("首次实时拉取 2 款", len(r1.products) == 2, str(len(r1.products)))
    check("首次 source=chanmama", r1.source == "chanmama", r1.source)
    check("首次未走缓存", r1.from_cache is False)
    check("实时价来自接口", [p.price for p in r1.products] == [99, 199])
    check("只发一次请求", calls["n"] == 1, str(calls["n"]))

    r2 = client.get_candidates(category="美妆护肤", sales_period="近7日",
                               price_range="100-200元", efficacy="修护",
                               brand="珀莱雅")
    check("二次命中缓存", r2.from_cache is True and r2.source == "chanmama_cache")
    check("缓存不重复请求", calls["n"] == 1, str(calls["n"]))

    r3 = client.get_candidates(category="美妆护肤", sales_period="近7日",
                               price_range="100-200元", efficacy="修护",
                               brand="珀莱雅", force_refresh=True)
    check("强制刷新重新请求", calls["n"] == 2, str(calls["n"]))
    check("强制刷新不走缓存", r3.from_cache is False)

    # ---------- TTL 过期后重新拉取 ----------
    # 先把最小间隔清零，否则节流会拦截过期后的重新拉取
    conn.execute(
        "INSERT INTO settings (key, value) VALUES ('chanmama_min_interval_s', '0')"
        " ON CONFLICT(key) DO UPDATE SET value=excluded.value"
    )
    conn.execute("UPDATE chanmama_cache SET expires_at = ?", (time.time() - 1,))
    conn.commit()
    r4 = client.get_candidates(category="美妆护肤", sales_period="近7日",
                               price_range="100-200元", efficacy="修护",
                               brand="珀莱雅")
    check("过期后重新请求", calls["n"] == 3, str(calls["n"]))

    # ---------- 调用日志 ----------
    n_calls = conn.execute("SELECT COUNT(*) c FROM chanmama_calls").fetchone()["c"]
    check("调用日志有记录", n_calls >= 3, str(n_calls))

    # ---------- 节流：最小间隔内返回缓存（即使过期） ----------
    conn.execute("UPDATE settings SET value='3600' WHERE key='chanmama_min_interval_s'")
    conn.execute(
        "INSERT INTO settings (key, value) VALUES ('chanmama_min_interval_s', '3600')"
        " ON CONFLICT(key) DO UPDATE SET value=excluded.value"
    )
    conn.execute("UPDATE chanmama_cache SET expires_at = ?", (time.time() - 1,))
    conn.commit()
    before = calls["n"]
    r5 = client.get_candidates(category="美妆护肤", sales_period="近7日",
                               price_range="100-200元", efficacy="修护",
                               brand="珀莱雅")
    check("节流期内不发新请求", calls["n"] == before, f"{calls['n']} vs {before}")
    check("节流返回缓存并注明", r5.from_cache is True and "节流" in r5.note, r5.note)
    conn.execute("UPDATE settings SET value='0' WHERE key='chanmama_min_interval_s'")
    conn.commit()

    # ---------- 重试：前两次 429/5xx，第三次成功 ----------
    attempts = {"n": 0}

    def flaky_fetch(base_url, api_key, params):
        attempts["n"] += 1
        if attempts["n"] < 3:
            raise cm.RetryableError(f"模拟 503（第 {attempts['n']} 次）")
        return FAKE_LIVE

    client2 = cm.ChanmamaClient(conn, fetch_fn=flaky_fetch)
    r6 = client2.get_candidates(category="彩妆香氛", sales_period="近7日",
                                price_range="100-200元", efficacy="修护",
                                brand="珀莱雅", force_refresh=True)
    check("重试后成功", len(r6.products) == 2 and attempts["n"] == 3, str(attempts["n"]))

    # ---------- 单飞：并发只发一次 ----------
    conn.execute("DELETE FROM chanmama_cache")
    conn.commit()
    calls["n"] = 0
    results = []

    def _worker():
        results.append(client.get_candidates(
            category="单飞类目", sales_period="近7日", price_range="100-200元",
            efficacy="修护", brand="珀莱雅"))

    threads = [threading.Thread(target=_worker) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    check("并发单飞只发一次请求", calls["n"] == 1, str(calls["n"]))
    check("并发结果一致", len(results) == 4 and all(len(r.products) == 2 for r in results))

    # ---------- 空结果严禁写缓存（2026-12-07）：防止 0 条被缓存 60 分钟致重试死循环 ----------
    conn.execute("DELETE FROM chanmama_cache")
    conn.commit()
    empty_calls = {"n": 0}

    def fake_empty_fetch(base_url, api_key, params):
        empty_calls["n"] += 1
        return {"code": 0, "data": {"data": {"list": []}}}

    empty_client = cm.ChanmamaClient(conn, fetch_fn=fake_empty_fetch)
    empty_result = empty_client.get_candidates(
        category="空结果类目", sales_period="近7日", price_range="39-159元",
        efficacy="", brand="")
    check("空结果返回 0 商品", len(empty_result.products) == 0)
    empty_cache = conn.execute(
        "SELECT payload_json FROM chanmama_cache WHERE payload_json = '[]' OR payload_json = '[ ]'"
    ).fetchall()
    check("空结果不写入空缓存", len(empty_cache) == 0,
          f"发现空缓存 {len(empty_cache)} 条")
    again = empty_client.get_candidates(
        category="空结果类目", sales_period="近7日", price_range="39-159元",
        efficacy="", brand="", force_refresh=True)
    check("空结果重试会真正重新取数", len(again.products) == 0 and empty_calls["n"] >= 2,
          f"fetch 调用 {empty_calls['n']} 次")

    # ---------- 类目关键词兜底：需求措辞不直接进类目接口 ----------
    cat_client = cm.ChanmamaClient(conn)
    cat_seen = []

    def fake_cat_post(cfg, api, query, timeout, conn=None):
        cat_seen.append(query.get("keyword"))
        if query.get("keyword") == "护肤品":
            return {"code": 0, "data": {"data": [{"category_id": 176, "category_name": "护肤品"}]}}
        return {"code": 0, "data": {"data": []}}

    cat_client._post = fake_cat_post
    cid = cat_client._category_id(conn, {}, "美妆榜单", 1)
    check("脏类目先收敛为护肤品", cat_seen[0] == "护肤品", str(cat_seen))
    check("类目 ID 命中", cid == "176", cid)

    # ---------- 模拟网关调用失败，校验不回传测试 Key ----------
    from unittest.mock import patch

    with patch.object(cm.httpx, "get", side_effect=cm.httpx.ConnectError("offline fixture")):
        perm = cm.permission_check(conn)
    check("权限测试失败不回传 Key", perm.get("ok") is False and "fake-key-1234" not in str(perm),
          str(perm)[:120])

    # ---------- 路由层 ----------
    from fastapi.testclient import TestClient

    from app.main import app

    c = TestClient(app)
    r = c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
    tok = r.json()["token"]
    h = {"Authorization": f"Bearer {tok}"}
    c.post("/api/auth/change-password",
           json={"old_password": "admin123", "new_password": "Admin2026!"}, headers=h)
    r = c.post("/api/auth/login", json={"username": "admin", "password": "Admin2026!"})
    h = {"Authorization": f"Bearer {r.json()['token']}"}
    st = c.get("/api/chanmama/status", headers=h).json()
    check("状态接口 mode=sample", st["mode"] == "sample", str(st))
    check("状态接口已配置实时（前面已录入）", st["live_configured"] is True)
    cands = c.get("/api/chanmama/candidates", headers=h).json()
    check("候选接口返回快照样例", len(cands["products"]) >= 3, str(cands)[:120])
    check("候选接口标注 sample", cands["source"] == "sample", cands["source"])
    ref = c.post("/api/chanmama/refresh", json={}, headers=h).json()
    check("刷新接口样例模式可用", ref["count"] >= 3, str(ref))

    # ---------- 全链路在 chanmama 未接通模式下明确失败 ----------
    import asyncio

    from app.workflow.run import execute_run

    conn.execute("UPDATE api_keys SET is_active = 0")
    conn.execute(
        "INSERT INTO api_keys (label, provider, base_url, model, key_encrypted, is_active)"
        " VALUES ('Mock 测试', 'mock', '', 'mock', '', 1)"
    )
    conn.execute("UPDATE settings SET value='chanmama' WHERE key='data_source_mode'")
    conn.commit()
    conn.execute("DELETE FROM api_keys WHERE provider='chanmama'")
    conn.commit()
    conn.execute("INSERT INTO runs (user_id, status, inputs_json) VALUES (1, 'running', '{}')")
    run_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
    conn.commit()
    conn.close()
    res = asyncio.run(execute_run(run_id, 1, RunInput(), chat_fn=None))
    check("chanmama 未接通时运行失败且报错清晰",
          res["status"] == "failed" and "未接通" in res.get("error", ""),
          f"{res.get('status')} {res.get('error', '')[:100]}")

    print(f"\n通过 {passed} 项，失败 {failed} 项（临时库：{TMP}）")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
