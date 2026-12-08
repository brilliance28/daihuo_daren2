# -*- coding: utf-8 -*-
"""积分可见性自测：连接测试必须报余额、余额不足要说清楚、状态接口要带积分。

背景（2026-12-05 线上问题）：管理员点「连接测试」显示“连接成功、97 模块全开”，
但点「生成内容」必失败，报“积分不足”。原因：连通性测试只读权限列表，
从未看 remaining_ai_score，等于把“有权限”冒充成“能取数”。
"""
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# 无 conn 的 permission_check 会使用默认库；必须隔离到临时目录，避免污染安装库。
import app.config as cfg  # noqa: E402

TMP = Path(tempfile.mkdtemp(prefix="wb-credit-"))
cfg.settings.data_dir = TMP
cfg.settings.db_path = TMP / "workbench.db"
cfg.settings.jwt_secret_file = TMP / ".jwt.key"
cfg.settings.fernet_key_file = TMP / ".fernet.key"

from app.chanmama import client as cm  # noqa: E402
from app.db.base import connect, ensure_schema  # noqa: E402

ensure_schema(connect())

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


class FakeResp:
    def __init__(self, payload):
        self._payload = payload

    def json(self):
        return self._payload


def stub_permission(score, decimal, code=0, msg="success"):
    """替换权限接口，不联网、不消耗积分。"""
    def fake_get(url, params=None, headers=None, timeout=None, trust_env=None):
        return FakeResp({
            "code": code,
            "msg": msg,
            "data": {
                "group_id": 5,
                "version": "2026-11-17",
                "rights": {f"m{i}": {} for i in range(97)},
                "remaining_ai_score": score,
                "remaining_ai_score_decimal": decimal,
            },
        })
    return fake_get


class FakeConn:
    """只满足 _live_config 的最小连接：直接注入 Key 查询结果。"""

    def execute(self, sql, params=()):
        class _Row(dict):
            def __getitem__(self, k):
                return dict.__getitem__(self, k) if k in self else None
        if "api_keys" in sql:
            return type("C", (), {"fetchone": lambda self: _Row(key_encrypted="")})()
        return type("C", (), {"fetchone": lambda self: None})()

    def commit(self):
        pass


_orig_get = cm.httpx.get
_orig_live_config = cm._live_config

try:
    cm._live_config = lambda conn: {"base_url": "http://stub", "api_key": "k", "key_source": "db"}

    # 0) 真机同余额双字段（103 / 103.18）绝不能翻倍；缺小数才回退整数。
    cm.httpx.get = stub_permission(103, "103.18")
    same_balance = cm.permission_check(None)
    check("权限测试同余额不翻倍", same_balance.get("remaining_total") == 103.18,
          str(same_balance.get("remaining_total")))
    check("整数仅在缺小数时回退", cm.credit_total_from_fields(103, None) == 103.0)
    check("小数字段0优先于整数", cm.credit_total_from_fields(103, "0") == 0.0)

    # 1) 余额为 0.58 时，权限接口仍“成功”，但 credit_ok 必须为 False
    cm.httpx.get = stub_permission(0, 0.58)
    info = cm.permission_check(None)
    check("权限测试仍返回 ok", info.get("ok") is True, str(info)[:80])
    check("解析出整数余额 0", info.get("remaining_score") == 0)
    check("解析出小数余额 0.58", float(info.get("remaining_decimal") or 0) == 0.58)
    check("合计余额 0.58", abs(float(info.get("remaining_total")) - 0.58) < 1e-6)
    check("credit_ok=False（不足）", info.get("credit_ok") is False)
    check("note 里写明余额", "0.58" in (info.get("note") or ""), info.get("note") or "")

    # 2) 余额充足时 credit_ok=True
    cm.httpx.get = stub_permission(120, "120.0")
    info2 = cm.permission_check(None)
    check("余额充足 credit_ok=True", info2.get("credit_ok") is True)
    check("余额 120 分", float(info2.get("remaining_total")) == 120.0)

    # 3) 余额字段缺失时不能误判成不足（老版本接口兼容）
    def no_credit(url, params=None, headers=None, timeout=None, trust_env=None):
        return FakeResp({"code": 0, "msg": "success",
                         "data": {"group_id": 5, "rights": {"a": {}}, "version": "x"}})
    cm.httpx.get = no_credit
    info3 = cm.permission_check(None)
    check("缺余额字段时 total=None", info3.get("remaining_total") is None)
    check("缺余额字段不阻断 credit_ok=True", info3.get("credit_ok") is True)
    check("缺余额时 note 不编造数字", "剩余积分" not in (info3.get("note") or ""))

    # 4) credit_snapshot 缓存：90 秒内只打一次接口
    calls = {"n": 0}

    def counting_get(url, params=None, headers=None, timeout=None, trust_env=None):
        calls["n"] += 1
        return stub_permission(0, 0.58)(url, params, headers, timeout, trust_env)

    cm.httpx.get = counting_get
    cm._CREDIT_CACHE.update(ts=0.0, data=None)
    s1 = cm.credit_snapshot(None)
    s2 = cm.credit_snapshot(None)
    check("首次取到余额", s1 and abs(s1["total"] - 0.58) < 1e-6, str(s1))
    check("90 秒内复用缓存（只请求 1 次）", calls["n"] == 1, f"实际 {calls['n']} 次")
    check("缓存返回同一结果", s1 == s2)

    # 5) 积分不足的报错必须带出具体余额，不能只说“积分不足”
    cm._CREDIT_CACHE.update(ts=time.time(), data={"score": 0, "decimal": "0.58", "total": 0.58})
    err_txt = ""
    client = cm.ChanmamaClient(conn=None)
    try:
        # 直接触发 _post 的业务错误分支
        class FakePostResp:
            status_code = 200

            def json(self):
                return {"code": 401, "msg": "当前积分不足，升级会员或购买积分即可继续使用"}

        _orig_post = cm.httpx.post
        cm.httpx.post = lambda *a, **k: FakePostResp()
        try:
            client._post({"base_url": "http://stub", "api_key": "k"}, "x", {}, 5)
        finally:
            cm.httpx.post = _orig_post
    except cm.ChanmamaError as exc:
        err_txt = str(exc)
    check("积分不足抛出可读错误", "积分不足" in err_txt, err_txt[:80])
    check("错误里带出当前余额 0.58", "0.58" in err_txt, err_txt[:120])
    check("错误里给出三条出路", "测试样例模式" in err_txt and "充值" in err_txt)

    # 6) 状态接口负载必须带 credits，前端才可能提前提示
    from app.chanmama.router import _status_payload
    cm.httpx.get = stub_permission(0, 0.58)
    cm._CREDIT_CACHE.update(ts=0.0, data=None)
    _orig_mode = cm.get_mode
    cm.get_mode = lambda conn: "chanmama"
    try:
        payload = _status_payload(FakeConn())
    finally:
        cm.get_mode = _orig_mode
    check("status 带 credits 字段", "credits" in payload)
    check("status.credits.total=0.58", payload["credits"] and abs(payload["credits"]["total"] - 0.58) < 1e-6,
          str(payload.get("credits")))
finally:
    cm.httpx.get = _orig_get
    cm._live_config = _orig_live_config
    cm._CREDIT_CACHE.update(ts=0.0, data=None)

print(f"通过 {passed} 项，失败 {failed} 项")
for n in notes:
    print("  失败：", n)
sys.exit(1 if failed else 0)
