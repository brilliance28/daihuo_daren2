#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""步骤 ① 自测：后端骨架冒烟测试。

用隔离的临时数据库跑 TestClient，覆盖：
健康检查 / 登录 / 强制改密码 / 账号管理 / 模型配置掩码 /
连接测试（mock）/ 词库 / 设置 / 历史空列表。
退出码 0 = 全部通过。
"""
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

TMP = Path(tempfile.mkdtemp(prefix="wb-test-"))
os.environ["DATA_DIR_OVERRIDE"] = str(TMP)  # 仅测试用，见下方 monkeypatch

# 在 import app 之前把 data 目录指向临时目录
import app.config as cfg

cfg.settings.data_dir = TMP
cfg.settings.db_path = TMP / "workbench.db"
cfg.settings.jwt_secret_file = TMP / ".jwt.key"
cfg.settings.fernet_key_file = TMP / ".fernet.key"
import app.security as sec

sec.settings.data_dir = TMP
sec.settings.jwt_secret_file = TMP / ".jwt.key"
sec.settings.fernet_key_file = TMP / ".fernet.key"
import app.db.base as db_base

db_base.settings.data_dir = TMP
db_base.settings.db_path = TMP / "workbench.db"
import app.db.init_db as init_db

init_db.settings.data_dir = TMP
init_db.settings.db_path = TMP / "workbench.db"

from fastapi.testclient import TestClient

from app.db.init_db import init_db as _init
from app.main import app

PASS = []
FAIL = []


def check(name, cond, extra=""):
    (PASS if cond else FAIL).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" — {extra}" if extra and not cond else ""))


def main():
    first = _init()
    check("首次建表", first is True)
    c = TestClient(app)

    r = c.get("/health")
    check("健康检查", r.status_code == 200 and r.json().get("ok") is True, str(r.status_code))

    # 登录：错误密码应 401
    r = c.post("/api/auth/login", json={"username": "admin", "password": "wrong"})
    check("错误密码拒绝", r.status_code == 401)
    # 正确登录
    r = c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
    check("管理员登录", r.status_code == 200, r.text[:200])
    token = r.json()["token"]
    check("首次登录强制改密码标记", r.json()["must_change_password"] is True)
    h = {"Authorization": f"Bearer {token}"}

    # 未改密码前，管理接口应被拦
    r = c.get("/api/admin/users", headers=h)
    check("未改密码拦管理接口", r.status_code == 403, str(r.status_code))

    # 改密码
    r = c.post(
        "/api/auth/change-password",
        json={"old_password": "admin123", "new_password": "Admin2026!"},
        headers=h,
    )
    check("改密码", r.status_code == 200, r.text[:200])
    r = c.post("/api/auth/login", json={"username": "admin", "password": "Admin2026!"})
    token = r.json()["token"]
    h = {"Authorization": f"Bearer {token}"}
    check("改密码后登录", r.status_code == 200 and r.json()["must_change_password"] is False)

    # 账号管理
    r = c.get("/api/admin/users", headers=h)
    check("列出账号", r.status_code == 200 and len(r.json()) == 2, str(r.status_code))
    r = c.post(
        "/api/admin/users",
        json={"username": "zhang", "password": "Zhang123!", "role": "staff"},
        headers=h,
    )
    check("新增员工账号", r.status_code == 200, r.text[:200])
    uid = r.json()["id"]
    r = c.patch(f"/api/admin/users/{uid}", json={"is_active": False}, headers=h)
    check("停用账号", r.status_code == 200)
    r = c.post(
        f"/api/admin/users/{uid}/reset-password",
        json={"new_password": "Zhang456!"},
        headers=h,
    )
    check("重置密码", r.status_code == 200)

    # 员工登录后只能看自己（无管理权限）；先改初始密码
    r = c.post("/api/auth/login", json={"username": "tester", "password": "tester123"})
    t_token = r.json()["token"]
    th = {"Authorization": f"Bearer {t_token}"}
    r = c.post(
        "/api/auth/change-password",
        json={"old_password": "tester123", "new_password": "Tester2026!"},
        headers=th,
    )
    check("员工改初始密码", r.status_code == 200, r.text[:200])
    r = c.post("/api/auth/login", json={"username": "tester", "password": "Tester2026!"})
    th = {"Authorization": f"Bearer {r.json()['token']}"}
    r = c.get("/api/admin/users", headers=th)
    check("员工无管理权限", r.status_code == 403, str(r.status_code))
    r = c.get("/api/runs", headers=th)
    check("历史列表仅管理员，员工被拒", r.status_code == 403 and r.json()["detail"]["code"] == "ADMIN_REQUIRED",
          f"{r.status_code} {r.text[:120]}")

    # 模型配置：默认四行（含天翼 AI 预设），Key 为空、掩码为空
    r = c.get("/api/admin/llm-configs", headers=h)
    cfgs = r.json()
    check("默认四行模型配置", len(cfgs) == 4, str(len(cfgs)))
    doubao = next(x for x in cfgs if x["provider"] == "doubao")
    check("豆包默认激活", doubao["is_active"] == 1)
    check("Key 默认未配置", doubao["has_key"] is False and doubao["api_key_masked"] == "")
    teleai = next((x for x in cfgs if x["provider"] == "teleai"), None)
    check("天翼 AI 预设存在", bool(teleai) and teleai["model"] == "Xing4.1-Preview"
          and "api-maas.teleai.com.cn" in teleai["base_url"], str(teleai))

    # 录入 mock Key 并测试连接（mock 不联网）
    r = c.post(
        "/api/admin/llm-configs",
        json={
            "label": "Mock 测试",
            "provider": "mock",
            "base_url": "",
            "model": "mock",
            "api_key": "test-key-12345678",
            "is_active": True,
        },
        headers=h,
    )
    check("新增 mock 配置", r.status_code == 200, r.text[:200])
    mock_id = r.json()["id"]
    r = c.get("/api/admin/llm-configs", headers=h)
    mock = next(x for x in r.json() if x["id"] == mock_id)
    check("Key 掩码显示", mock["api_key_masked"] == "test****5678", mock["api_key_masked"])
    check("Key 明文不回传", "test-key-12345678" not in r.text)
    r = c.post(f"/api/admin/llm-configs/{mock_id}/test", headers=h)
    check("Mock 连接测试通过", r.status_code == 200 and r.json().get("ok") is True, r.text[:200])

    # 词库与设置
    r = c.get("/api/admin/banned-words", headers=h)
    check("默认词库已播种", r.status_code == 200 and len(r.json()) >= 20, str(len(r.json())))
    r = c.post(
        "/api/admin/banned-words",
        json={"word": "测试违禁词", "category": "其他", "replacement": "删掉"},
        headers=h,
    )
    check("新增违禁词", r.status_code == 200, r.text[:200])
    wid = r.json()["id"]
    r = c.delete(f"/api/admin/banned-words/{wid}", headers=h)
    check("删除违禁词", r.status_code == 200)
    r = c.get("/api/admin/settings", headers=h)
    check("默认数据源为 sample", r.json().get("data_source_mode") == "sample", str(r.json()))
    r = c.patch("/api/admin/settings", json={"chanmama_cache_ttl_min": 30}, headers=h)
    check("修改设置", r.status_code == 200)

    # 审计日志
    r = c.get("/api/admin/audit-log", headers=h)
    check("审计日志有记录", r.status_code == 200 and len(r.json()) > 0)

    print(f"\n通过 {len(PASS)} 项，失败 {len(FAIL)} 项")
    if FAIL:
        print("失败项：", FAIL)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
