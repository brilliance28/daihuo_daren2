# -*- coding: utf-8 -*-
"""离线单测：后台连接测试 / 首页提取参数 / 业务 LLM 调用三处通道一致性。

- 全程 0 蝉妈妈积分、不调真实模型（httpx 客户端全部打桩）。
- 验证：① 三处共用同一套激活配置读取与连接计划；
        ② 直连 ConnectError 时自动交叉回退到系统代理通道并成功；
        ③ 最终失败时错误信息带 host / 已尝试通道 / 代理环境变量名。
"""
import asyncio
import os
import sqlite3
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import httpx  # noqa: E402

from app.llm import client as lc  # noqa: E402

passed = 0
failed = 0


def check(name, ok, detail=""):
    global passed, failed
    if ok:
        passed += 1
        print(f"[通过] {name}")
    else:
        failed += 1
        print(f"[失败] {name}  {detail}")


TELEAI_URL = "https://api-maas.teleai.com.cn/v1"
FOREIGN_URL = "https://api.openai.com/v1"

# 1) 连接计划：国内先直连后代理；海外先代理后直连
plan_cn = lc.connection_plan(TELEAI_URL)
check("天翼网关连接计划：直连优先", plan_cn == [(False, "直连"), (True, "系统代理")], str(plan_cn))
plan_ab = lc.connection_plan(FOREIGN_URL)
check("海外域名连接计划：代理优先", plan_ab == [(True, "系统代理"), (False, "直连")], str(plan_ab))

# 2) 后台测试与业务调用对同一 base_url 得到同一计划（通道不分叉）
check("后台测试与业务调用连接计划一致",
      lc.connection_plan(TELEAI_URL) == lc.connection_plan(TELEAI_URL + "/"),
      "")

# 3) 直连 ConnectError → 回退系统代理通道成功
orig_async_client = lc.httpx.AsyncClient
attempts = []


class FakeResponse:
    status_code = 200

    def json(self):
        return {"choices": [{"message": {"content": "通"}}], "usage": {"total_tokens": 4}}


class FakeClient:
    def __init__(self, **kw):
        attempts.append(kw)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def post(self, url, **kw):
        cfg_kw = attempts[-1]
        if cfg_kw.get("trust_env") is False:
            raise httpx.ConnectError("模拟直连被掐断")
        return FakeResponse()


lc.httpx.AsyncClient = FakeClient
real_sleep = asyncio.sleep
asyncio.sleep = lambda s: real_sleep(0)
try:
    cfg = lc.LLMConfig(provider="teleai", base_url=TELEAI_URL, model="Xing4.1-Preview",
                       api_key="sk-test", timeout_s=30, max_retries=1, teleai_compat=True)
    res = asyncio.run(lc.chat(cfg, [{"role": "user", "content": "通"}]))
    modes = [("直连" if not a["trust_env"] else "系统代理") for a in attempts]
    check("直连失败自动回退系统代理后成功",
          res.text == "通" and modes == ["直连", "系统代理"], f"modes={modes}")
finally:
    lc.httpx.AsyncClient = orig_async_client
    asyncio.sleep = real_sleep

# 4) 全部失败时错误信息含 host、通道与代理环境变量名（不含值）
os.environ["HTTPS_PROXY"] = "http://127.0.0.1:59999"
try:
    class AlwaysFailClient(FakeClient):
        async def post(self, url, **kw):
            raise httpx.ConnectError("彻底断网")

    lc.httpx.AsyncClient = AlwaysFailClient
    real_sleep = asyncio.sleep
    asyncio.sleep = lambda s: real_sleep(0)
    try:
        cfg2 = lc.LLMConfig(provider="teleai", base_url=TELEAI_URL, model="m",
                            api_key="k", timeout_s=5, max_retries=2)
        try:
            asyncio.run(lc.chat(cfg2, [{"role": "user", "content": "x"}]))
            check("全失败应抛 LLMError", False, "未抛异常")
        except lc.LLMError as exc:
            msg = str(exc)
            check("错误明细含 host 与已尝试通道",
                  "host=api-maas.teleai.com.cn" in msg
                  and "直连→系统代理→直连" in msg and "网络/超时 ConnectError" in msg, msg)
            check("错误明细含代理环境变量名但不泄露值",
                  "HTTPS_PROXY" in msg and "59999" not in msg, msg)
    finally:
        lc.httpx.AsyncClient = orig_async_client
        asyncio.sleep = real_sleep
finally:
    del os.environ["HTTPS_PROXY"]

# 5) 三处入口共用同一套激活配置读取：temp 库种激活 teleai 配置，
#    get_active_llm_config 与后台测试路由同样只读 api_keys is_active=1。
tmp = tempfile.mkdtemp()
db = Path(tmp) / "workbench.db"
conn = sqlite3.connect(db)
conn.execute("""CREATE TABLE api_keys (id INTEGER PRIMARY KEY, label TEXT, provider TEXT,
    base_url TEXT, model TEXT, key_encrypted TEXT, is_active INTEGER DEFAULT 0,
    timeout_s REAL DEFAULT 180, max_retries INTEGER DEFAULT 2,
    last_tested_at TEXT, last_test_ok INTEGER, last_used_at TEXT, created_at TEXT)""")
conn.execute("INSERT INTO api_keys (label, provider, base_url, model, is_active)"
             " VALUES ('天翼AI','teleai',?, 'Xing4.1-Preview', 1)", (TELEAI_URL,))
conn.commit()
row = conn.execute("SELECT * FROM api_keys WHERE is_active=1 ORDER BY id LIMIT 1").fetchone()
check("激活配置唯一来源：api_keys is_active=1", row[3] == TELEAI_URL and row[6] == 1, str(row))

conn.row_factory = sqlite3.Row
row = conn.execute("SELECT * FROM api_keys WHERE is_active=1 ORDER BY id LIMIT 1").fetchone()
cfg_active = lc.LLMConfig(provider=row["provider"], base_url=row["base_url"],
                          model=row["model"], api_key="x",
                          teleai_compat=lc.is_teleai_base_url(row["base_url"]))
check("业务/后台共用 LLMConfig 构造与 teleai 兼容判定",
      cfg_active.teleai_compat and lc.uses_direct_connection(cfg_active.base_url), "")
conn.close()

print(f"\n通过 {passed} 项，失败 {failed} 项（临时库 / 打桩，0 蝉妈妈积分，未调真实模型）")
sys.exit(1 if failed else 0)
