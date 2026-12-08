# -*- coding: utf-8 -*-
"""账号权限自测：员工不能进后台、不能看审计日志、不能改 Key；
管理员全部可用；员工可以正常使用工作台与只读数据源状态。
"""
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import app.config as cfg

TMP = Path(tempfile.mkdtemp(prefix="wb-perm-"))
cfg.settings.data_dir = TMP
cfg.settings.db_path = TMP / "workbench.db"
cfg.settings.jwt_secret_file = TMP / ".jwt.key"
cfg.settings.fernet_key_file = TMP / ".fernet.key"

from app.db.base import connect  # noqa: E402
from app.db.init_db import init_db  # noqa: E402
from app.security import hash_password  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from app.main import app  # noqa: E402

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
conn.execute(
    "INSERT INTO users (username, password_hash, role, must_change_password)"
    " VALUES (?, ?, 'staff', 0)",
    ("staff", hash_password("Staff2026!")),
)
conn.commit()
conn.close()

c = TestClient(app)
a = c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
check("管理员登录", a.status_code == 200, str(a.status_code))
ah = {"Authorization": "Bearer " + a.json()["token"]}
c.post("/api/auth/change-password", json={"old_password": "admin123", "new_password": "Admin2026!"}, headers=ah)
a = c.post("/api/auth/login", json={"username": "admin", "password": "Admin2026!"})
ah = {"Authorization": "Bearer " + a.json()["token"]}
s = c.post("/api/auth/login", json={"username": "staff", "password": "Staff2026!"})
check("员工登录", s.status_code == 200, str(s.status_code))
sh = {"Authorization": "Bearer " + s.json()["token"]}

admin_paths = [
    ("审计日志", "get", "/api/admin/audit-log"),
    ("账号列表", "get", "/api/admin/users"),
    ("模型配置", "get", "/api/admin/llm-configs"),
    ("违禁词库", "get", "/api/admin/banned-words"),
    ("蝉妈妈连接测试", "post", "/api/chanmama/test"),
]
for name, method, path in admin_paths:
    fn = getattr(c, method)
    ok_admin = fn(path, headers=ah)
    ok_staff = fn(path, headers=sh)
    check(f"{name}：管理员可用", ok_admin.status_code == 200, str(ok_admin.status_code))
    check(f"{name}：员工被拒绝", ok_staff.status_code == 403, str(ok_staff.status_code))

staff_ok = [
    ("数据源状态", "get", "/api/chanmama/status"),
    ("历史记录", "get", "/api/runs"),
    ("参数解析", "post", "/api/parse-request"),
]
for name, method, path in staff_ok:
    body = {"text": "看100-200元的爆款美妆即可"} if method == "post" else None
    r = getattr(c, method)(path, json=body, headers=sh) if body else getattr(c, method)(path, headers=sh)
    check(f"{name}：员工可用", r.status_code == 200, str(r.status_code))

r = c.post("/api/chanmama/config", json={"api_key": "should-not-change"}, headers=sh)
check("员工不能改蝉妈妈 Key", r.status_code == 403, str(r.status_code))
r = c.post("/api/chanmama/refresh", json={}, headers=sh)
check("员工不能强制刷新实时数据", r.status_code == 403, str(r.status_code))

# ---- 密钥字段对员工完全隐藏（含掩码） ----
st = c.get("/api/chanmama/status", headers=sh).json()
check("员工看不到 Key 掩码", "key_masked" not in st, str(st))
check("员工看不到 Key 来源", "key_source" not in st, str(st))
check("员工仍可见数据源模式", "mode" in st and "live_configured" in st, str(st))
ast = c.get("/api/chanmama/status", headers=ah).json()
check("管理员可见 Key 掩码", "key_masked" in ast, str(ast))

# ---- 一台机器多员工：历史记录按员工号隔离 ----
conn = connect()
conn.execute(
    "INSERT INTO users (username, password_hash, role, must_change_password)"
    " VALUES (?, ?, 'staff', 0)",
    ("staff_b", hash_password("StaffB2026!")),
)
conn.commit()
conn.close()
sb = c.post("/api/auth/login", json={"username": "staff_b", "password": "StaffB2026!"})
bh = {"Authorization": "Bearer " + sb.json()["token"]}
conn = connect()
id_a = conn.execute("SELECT id FROM users WHERE username='staff'").fetchone()[0]
id_b = conn.execute("SELECT id FROM users WHERE username='staff_b'").fetchone()[0]
for uid, uname in ((id_a, "员工A"), (id_b, "员工B")):
    conn.execute(
        "INSERT INTO runs (user_id, status, inputs_json) VALUES (?, 'success', ?)",
        (uid, '{"note":"' + uname + '"}'),
    )
conn.commit()
conn.close()
ra = c.get("/api/runs", headers=sh).json()
rb = c.get("/api/runs", headers=bh).json()
check("员工A只看自己的记录", len(ra) == 1 and ra[0]["user_id"] == id_a, str(ra))
check("员工B只看自己的记录", len(rb) == 1 and rb[0]["user_id"] == id_b, str(rb))
other_run_id = ra[0]["id"]
check("员工不能看他人记录详情", c.get("/api/runs/" + str(other_run_id), headers=bh).status_code == 403)
check("员工不能下载他人看板", c.get("/api/runs/" + str(other_run_id) + "/board", headers=bh).status_code == 403)
adm = c.get("/api/runs", headers=ah).json()
check("管理员可见全部记录", len(adm) >= 2, str(len(adm)))

home = c.get("/")
admin_page = c.get("/admin")
check("工作台首页匿名可见（登录页）", home.status_code == 200, str(home.status_code))
check("后台页面本身可加载但前端会校验角色", admin_page.status_code == 200, str(admin_page.status_code))

print(f"\n通过 {passed} 项，失败 {failed} 项（临时库：{TMP}）")
sys.exit(1 if failed else 0)
