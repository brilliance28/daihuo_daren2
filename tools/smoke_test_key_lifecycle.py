# -*- coding: utf-8 -*-
"""回归自测：蝉妈妈 Key 生命周期 + 安装脚本不毁本机数据（全程离线，绝不联网）。

背景（2026-12-05 实测踩到）：
1. 用户填了 130 积分的新 Key 点「连接测试」，仍返回 0.58 积分的旧账号余额。
   根因：/chanmama/test 只读数据库里的 Key，不读输入框；必须先保存。
2. 「填一次 Key 长期有效」被安装脚本破坏：重装要么 rmtree 删掉 data/，
   要么兜底分支把源目录的 data/ 复制过来覆盖本机库。

验证点：
A. 安装脚本：首次安装不带 data/；覆盖安装保留本机 data/ 且程序文件照常更新；
   只跳顶层 data/，runtime 内部的 data 目录照常复制；源 data/ 永不进安装目录。
B. Key 生命周期：录入 → 不传不改 → 空串不改 → 填新值覆盖 → 显式清除 → 审计留痕。
C. 连接测试回传本次实际使用的 Key 掩码（绝不明文），成功与失败分支都有。
D. 前端：测试前先保存输入框里的新 Key；提供「清除 Key」入口。
"""
import os
import sqlite3
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

TMP = Path(tempfile.mkdtemp(prefix="wb-key-"))

import app.config as cfg  # noqa: E402

cfg.settings.data_dir = TMP
cfg.settings.db_path = TMP / "workbench.db"
cfg.settings.jwt_secret_file = TMP / ".jwt.key"
cfg.settings.fernet_key_file = TMP / ".fernet.key"

# 环境变量 Key 会让「已清除」判断失真，全程禁用
os.environ.pop("CMM_API_KEY", None)

from app.chanmama import client as cm  # noqa: E402
from app.chanmama import router as cm_router  # noqa: E402
from app.db.base import connect, ensure_schema  # noqa: E402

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


ADMIN = {"id": 1, "username": "admin", "role": "admin"}


# ============================================================ A. 安装脚本
def test_install() -> None:
    import install as I

    src = TMP / "pkg"
    dst = TMP / "installed"
    (src / "app").mkdir(parents=True)
    (src / "data").mkdir(parents=True)
    (src / "dist").mkdir(parents=True)
    (src / "outputs").mkdir(parents=True)
    (src / "app" / "__pycache__").mkdir(parents=True)
    (src / "runtime" / "Lib" / "site-packages" / "pkg" / "data").mkdir(parents=True)

    (src / "start.bat").write_text("start", encoding="utf-8")
    (src / "run.py").write_text("v1", encoding="utf-8")
    (src / "app" / "main.py").write_text("app-v1", encoding="utf-8")
    (src / "app" / "__pycache__" / "main.pyc").write_text("pyc", encoding="utf-8")
    (src / "data" / "workbench.db").write_text("SOURCE_DB", encoding="utf-8")
    (src / "data" / "extra.json").write_text("SOURCE_EXTRA", encoding="utf-8")
    (src / "dist" / "pack.zip").write_text("zip", encoding="utf-8")
    (src / "outputs" / "board.html").write_text("html", encoding="utf-8")
    (src / "runtime" / "Lib" / "site-packages" / "pkg" / "data" / "f.txt").write_text(
        "NESTED", encoding="utf-8"
    )

    I.SOURCE = src
    I.INSTALL_DIR = dst

    # --- 首次安装 ---
    ok = I.copy_files()
    check("首次安装返回成功", ok is True)
    check("首次安装不创建 data/（不把源库带过来）", not (dst / "data").exists())
    check("首次安装复制程序文件", (dst / "run.py").read_text(encoding="utf-8") == "v1")
    check("首次安装复制 app/main.py",
          (dst / "app" / "main.py").read_text(encoding="utf-8") == "app-v1")
    check("不复制 __pycache__", not (dst / "app" / "__pycache__").exists())
    check("不复制顶层 dist/", not (dst / "dist").exists())
    check("不复制顶层 outputs/", not (dst / "outputs").exists())
    check("runtime 内部的 data 目录照常复制（只跳顶层 data/）",
          (dst / "runtime" / "Lib" / "site-packages" / "pkg" / "data" / "f.txt")
          .read_text(encoding="utf-8") == "NESTED")

    # --- 覆盖安装：本机已有 data/ ---
    (dst / "data").mkdir(parents=True, exist_ok=True)
    (dst / "data" / "workbench.db").write_text("LOCAL_DB", encoding="utf-8")
    (dst / "data" / "local_only.txt").write_text("LOCAL_ONLY", encoding="utf-8")
    (src / "run.py").write_text("v2", encoding="utf-8")

    ok2 = I.copy_files()
    check("覆盖安装返回成功", ok2 is True)
    check("覆盖安装保留本机数据库（Key/账号/历史不丢）",
          (dst / "data" / "workbench.db").read_text(encoding="utf-8") == "LOCAL_DB")
    check("覆盖安装保留本机独有文件",
          (dst / "data" / "local_only.txt").read_text(encoding="utf-8") == "LOCAL_ONLY")
    check("源目录 data/ 的新文件不会污染本机库",
          not (dst / "data" / "extra.json").exists())
    check("覆盖安装仍会更新程序文件",
          (dst / "run.py").read_text(encoding="utf-8") == "v2")

    # --- 目标缺 start.bat 视为失败（全新目标目录，源里也没有 start.bat） ---
    (src / "start.bat").unlink()
    dst2 = TMP / "installed-broken"
    I.INSTALL_DIR = dst2
    ok3 = I.copy_files()
    check("缺 start.bat 时判定安装失败", ok3 is False)


# ============================================================ B/C. Key 生命周期
def test_key_lifecycle() -> None:
    conn = connect()
    ensure_schema(conn)
    conn.execute(
        "INSERT INTO users (username, password_hash, role) VALUES ('admin', 'x', 'admin')"
    )
    conn.commit()
    conn.close()

    # 1. 未配置
    try:
        cm.resolve_key(connect())
        check("未录入 Key 时 resolve_key 报错", False, "没有抛异常")
    except cm.NotConfiguredError:
        check("未录入 Key 时 resolve_key 报错", True)

    # 2. 首次录入
    r = cm_router.chanmama_config({"api_key": "CMM-OLD-KEY-0001"}, ADMIN)
    check("首次录入 key_action=set", r["key_action"] == "set", str(r))
    check("录入后实时接口视为已配置", r["live_configured"] is True, str(r))
    key, source = cm.resolve_key(connect())
    check("录入后 resolve_key 取到新 Key", key == "CMM-OLD-KEY-0001", key)
    check("Key 来源标记为后台加密存储", source == "后台加密存储", source)

    # 3. 不传 api_key = 不改
    r2 = cm_router.chanmama_config({"base_url": "https://ai-api.chanmama.com"}, ADMIN)
    check("只传 base_url 时 key_action 为空（不改 Key）", r2["key_action"] == "", str(r2))
    check("不传 api_key 时旧 Key 保持不变",
          cm.resolve_key(connect())[0] == "CMM-OLD-KEY-0001")

    # 4. 空串 = 不改（防止前端回传空值把 Key 洗掉）
    r3 = cm_router.chanmama_config({"api_key": ""}, ADMIN)
    check("空串 api_key 不改 Key", r3["key_action"] == "", str(r3))
    check("空串后旧 Key 仍在",
          cm.resolve_key(connect())[0] == "CMM-OLD-KEY-0001")

    # 5. 填新值 = 覆盖（换账号场景）
    r4 = cm_router.chanmama_config({"api_key": "CMM-NEW-KEY-130"}, ADMIN)
    check("填新值 key_action=set", r4["key_action"] == "set", str(r4))
    check("填新值后 resolve_key 拿到的是新 Key",
          cm.resolve_key(connect())[0] == "CMM-NEW-KEY-130")

    # 6. 掩码不含明文
    masked = cm.stored_key_masked(connect())
    check("掩码非空", bool(masked), masked)
    check("掩码不等于明文", masked != "CMM-NEW-KEY-130", masked)
    check("掩码含遮蔽符", "*" in masked, masked)

    # 7. 显式清除
    r5 = cm_router.chanmama_config({"clear_key": True}, ADMIN)
    check("clear_key 的 key_action=clear", r5["key_action"] == "clear", str(r5))
    check("清除后实时接口视为未配置", r5["live_configured"] is False, str(r5))
    try:
        cm.resolve_key(connect())
        check("清除后 resolve_key 报错", False, "仍取到了 Key")
    except cm.NotConfiguredError:
        check("清除后 resolve_key 报错", True)
    check("清除后掩码为空", cm.stored_key_masked(connect()) == "")

    # 8. 审计留痕
    c = connect()
    rows = c.execute(
        "SELECT action FROM audit_log WHERE action LIKE 'chanmama_key_%' ORDER BY id"
    ).fetchall()
    actions = [r[0] for r in rows]
    c.close()
    check("审计记录了 set/set/clear 三次操作",
          actions == ["chanmama_key_set", "chanmama_key_set", "chanmama_key_clear"],
          str(actions))

    # 9. 重新录入后可继续使用（清除不破坏后续录入）
    cm_router.chanmama_config({"api_key": "CMM-THIRD-KEY"}, ADMIN)
    check("清除后可重新录入",
          cm.resolve_key(connect())[0] == "CMM-THIRD-KEY")


class _FakeResp:
    def __init__(self, payload: dict):
        self._p = payload

    def json(self) -> dict:
        return self._p


class _FakeHttpx:
    def __init__(self, payload: dict):
        self.payload = payload
        self.headers: dict = {}

    def get(self, url, params=None, headers=None, timeout=None, trust_env=None):
        self.headers = headers or {}
        self.trust_env = trust_env
        return _FakeResp(self.payload)


def test_permission_check_masked() -> None:
    ok_payload = {
        "code": 0,
        "data": {
            "rights": {"video": 1, "product": 1},
            "group_id": 5,
            "version": "2026-11-17",
            "remaining_ai_score": 130,
            "remaining_ai_score_decimal": "130.0",
        },
    }
    real = cm.httpx
    try:
        fake = _FakeHttpx(ok_payload)
        cm.httpx = fake
        r = cm.permission_check()
        check("连接测试成功", r["ok"] is True, str(r))
        check("连接测试回传 key_masked", bool(r.get("key_masked")), str(r))
        check("key_masked 不含明文", r["key_masked"] != "CMM-THIRD-KEY", r["key_masked"])
        check("连接测试带的是库里那条 Key",
              fake.headers.get("Authorization") == "Bearer CMM-THIRD-KEY",
              str(fake.headers))
        check("连接测试禁用系统代理", fake.trust_env is False)
        check("余额按接口返回值计算", r["remaining_total"] == 130.0, str(r))

        cm.httpx = _FakeHttpx({"code": 401, "msg": "key invalid"})
        r2 = cm.permission_check()
        check("失败分支也回传 key_masked", bool(r2.get("key_masked")), str(r2))
        check("失败分支 ok=False", r2["ok"] is False, str(r2))
    finally:
        cm.httpx = real


# ============================================================ D. 前端静态检查
def test_frontend() -> None:
    js = (ROOT / "app" / "static" / "admin.js").read_text(encoding="utf-8")
    html = (ROOT / "app" / "templates" / "admin.html").read_text(encoding="utf-8")

    check("前端：连接测试前会先保存输入框里的新 Key",
          "pendingKey" in js and "/api/chanmama/config" in js)
    check("前端：测试结果提示「已先保存输入框里的新 Key 再测试」",
          "已先保存输入框里的新 Key 再测试" in js)
    check("前端：测试结果展示本次使用的 Key 掩码",
          "本次使用的 Key" in js and "key_masked" in js)
    check("前端：提供清除 Key 动作", "clear_key: true" in js)
    check("前端：清除按钮已挂在页面上", 'id="clearChanmamaKeyBtn"' in html)
    check("前端：清除按钮有二次确认", "confirm(" in js)
    check("页面文案说明「填新值 = 覆盖旧 Key」", "填新值 = 覆盖旧 Key" in html)
    check("页面文案说明重装不丢 Key", "重装也不会丢" in html)


def main() -> int:
    test_install()
    test_key_lifecycle()
    test_permission_check_masked()
    test_frontend()
    print(f"\n通过 {passed} 项，失败 {failed} 项")
    if notes:
        print("失败项：" + "；".join(notes))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
