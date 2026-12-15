# -*- coding: utf-8 -*-
"""管理后台 API：认证、账号、模型配置、设置、违禁词库、审计日志。

安全要点：
- Key 只在入库时加密（Fernet），出库一律掩码，绝不返回明文；
- 更新配置时 api_key 留空表示“不改”，避免前端回传掩码串覆盖真 Key；
- 所有管理操作记 audit_log。
"""
import json
import sqlite3
import time

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, StrictBool, StrictInt

from app import deps
from app.chanmama import client as cm_client
from app.chanmama.client import normalize_api_key
from app.industry_profiles import get_profile
from app.llm import client as llm_client
from app.llm.providers import PRESETS
from app.workflow.run import get_failover_settings, get_lockable_model, get_model_lock
from app.security import (
    decrypt_secret,
    encrypt_secret,
    hash_password,
    mask_stored,
    verify_password,
)

router = APIRouter()
auth_router = APIRouter()


def _audit(conn: sqlite3.Connection, user_id: int | None, action: str, detail: str = "") -> None:
    conn.execute(
        "INSERT INTO audit_log (user_id, action, detail) VALUES (?, ?, ?)",
        (user_id, action, detail),
    )
    conn.commit()


# ---------------------------------------------------------------- 认证
class LoginIn(BaseModel):
    username: str
    password: str


@auth_router.post("/auth/login")
def login(body: LoginIn, conn: sqlite3.Connection = Depends(deps.get_db)):
    conn.execute("BEGIN IMMEDIATE")
    row = conn.execute(
        "SELECT id, username, password_hash, role, is_active, must_change_password"
        " FROM users WHERE username = ?",
        (body.username,),
    ).fetchone()
    if not row or not row["is_active"] or not verify_password(body.password, row["password_hash"]):
        raise deps.api_error(401, "INVALID_CREDENTIALS", "用户名或密码错误")
    conn.execute("UPDATE users SET last_login_at = datetime('now') WHERE id = ?", (row["id"],))
    token = deps.issue_session(conn, row["id"])
    _audit(conn, row["id"], "login", f"用户 {row['username']} 登录")
    return {
        "token": token,
        "username": row["username"],
        "role": row["role"],
        "must_change_password": bool(row["must_change_password"]),
    }


@auth_router.post("/auth/logout")
def logout(user: dict = Depends(deps.get_current_user), conn=Depends(deps.get_db)):
    conn.execute("DELETE FROM user_sessions WHERE token_digest = ?", (user["session_digest"],))
    conn.commit()
    return {"ok": True}


class ChangePasswordIn(BaseModel):
    old_password: str
    new_password: str = Field(min_length=6, max_length=64)


@auth_router.post("/auth/change-password")
def change_password(
    body: ChangePasswordIn,
    user: dict = Depends(deps.get_current_user),
    conn: sqlite3.Connection = Depends(deps.get_db),
):
    conn.execute("BEGIN IMMEDIATE")
    row = conn.execute(
        "SELECT u.password_hash FROM users u JOIN user_sessions s ON s.user_id = u.id"
        " WHERE s.token_digest = ? AND u.is_active = 1 AND s.expires_at > ?",
        (user["session_digest"], int(time.time())),
    ).fetchone()
    if not row:
        raise deps.api_error(401, "INVALID_SESSION", "登录已失效，请重新登录")
    if not verify_password(body.old_password, row["password_hash"]):
        raise deps.api_error(400, "INVALID_OLD_PASSWORD", "原密码不正确")
    if body.new_password == body.old_password:
        raise deps.api_error(400, "PASSWORD_UNCHANGED", "新密码不能与原密码相同")
    conn.execute(
        "UPDATE users SET password_hash = ?, must_change_password = 0 WHERE id = ?",
        (hash_password(body.new_password), user["id"]),
    )
    conn.execute("DELETE FROM user_sessions WHERE user_id = ? AND token_digest <> ?",
                 (user["id"], user["session_digest"]))
    _audit(conn, user["id"], "change_password", "用户修改了密码")
    return {"ok": True, "must_change_password": False}


@auth_router.get("/auth/me")
def me(user: dict = Depends(deps.get_current_user)):
    return {
        "id": user["id"],
        "username": user["username"],
        "role": user["role"],
        "must_change_password": bool(user["must_change_password"]),
    }


# ---------------------------------------------------------------- 账号管理
class UserCreateIn(BaseModel):
    username: str = Field(min_length=2, max_length=32)
    password: str = Field(min_length=6, max_length=64)
    role: str = "staff"
    chanmama_key: str | None = None


@router.get("/admin/users")
def list_users(
    admin: dict = Depends(deps.require_admin),
    conn: sqlite3.Connection = Depends(deps.get_db),
):
    rows = conn.execute(
        "SELECT id, username, role, is_active, must_change_password,"
        " COALESCE(chanmama_key_encrypted, '') AS chanmama_key_encrypted,"
        " created_at, last_login_at"
        " FROM users ORDER BY id"
    ).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        enc = d.pop("chanmama_key_encrypted", "") or ""
        d["is_active"] = bool(d["is_active"])
        d["must_change_password"] = bool(d["must_change_password"])
        d["has_chanmama_key"] = bool(enc)
        d["chanmama_key_masked"] = mask_stored(enc) if enc else ""
        out.append(d)
    return out


@router.post("/admin/users")
def create_user(
    body: UserCreateIn,
    admin: dict = Depends(deps.require_admin),
    conn: sqlite3.Connection = Depends(deps.get_db),
):
    if body.role not in ("admin", "staff"):
        raise deps.api_error(400, "INVALID_ROLE", "角色只能是 admin 或 staff")
    username = body.username.strip()
    if len(username) < 2:
        raise deps.api_error(400, "INVALID_USERNAME", "用户名至少需要 2 个字符")
    clean_cmm = normalize_api_key(body.chanmama_key) if body.chanmama_key else ""
    enc_cmm = encrypt_secret(clean_cmm) if clean_cmm else ""
    try:
        cur = conn.execute(
            "INSERT INTO users (username, password_hash, role, must_change_password,"
            " chanmama_key_encrypted, created_at)"
            " VALUES (?, ?, ?, 1, ?, datetime('now'))",
            (username, hash_password(body.password), body.role, enc_cmm),
        )
    except sqlite3.IntegrityError as exc:
        raise deps.api_error(400, "USERNAME_EXISTS", "用户名已存在") from exc
    _audit(conn, admin["id"], "create_user", f"新增账号 {username}（{body.role}，专属Key={'已绑' if enc_cmm else '未绑'}）")
    return {
        "id": cur.lastrowid,
        "username": username,
        "role": body.role,
        "is_active": True,
        "must_change_password": True,
        "has_chanmama_key": bool(enc_cmm),
        "chanmama_key_masked": mask_stored(enc_cmm) if enc_cmm else "",
    }


class UserPatchIn(BaseModel):
    is_active: bool | None = None


@router.patch("/admin/users/{user_id}")
def patch_user(
    user_id: int,
    body: UserPatchIn,
    admin: dict = Depends(deps.require_admin),
    conn: sqlite3.Connection = Depends(deps.get_db),
):
    conn.execute("BEGIN IMMEDIATE")
    row = conn.execute("SELECT role, is_active FROM users WHERE id = ?", (user_id,)).fetchone()
    if not row:
        raise deps.api_error(404, "USER_NOT_FOUND", "账号不存在")
    if body.is_active is False:
        if user_id == admin["id"]:
            raise deps.api_error(400, "CANNOT_DISABLE_SELF", "不能停用自己的账号")
        if row["role"] == "admin" and row["is_active"] and not conn.execute(
            "SELECT 1 FROM users WHERE id <> ? AND role = 'admin' AND is_active = 1 LIMIT 1",
            (user_id,),
        ).fetchone():
            raise deps.api_error(409, "LAST_ACTIVE_ADMIN", "不能停用最后一个活跃管理员")
    if body.is_active is not None:
        conn.execute("UPDATE users SET is_active = ? WHERE id = ?", (int(body.is_active), user_id))
        if not body.is_active:
            conn.execute("DELETE FROM user_sessions WHERE user_id = ?", (user_id,))
        _audit(conn, admin["id"], "toggle_user", f"账号 {user_id} 启停 -> {body.is_active}")
    return {"ok": True, "is_active": bool(row["is_active"]) if body.is_active is None else body.is_active}


class ResetPasswordIn(BaseModel):
    new_password: str = Field(min_length=6, max_length=64)


@router.post("/admin/users/{user_id}/reset-password")
def reset_password(
    user_id: int,
    body: ResetPasswordIn,
    admin: dict = Depends(deps.require_admin),
    conn: sqlite3.Connection = Depends(deps.get_db),
):
    cur = conn.execute(
        "UPDATE users SET password_hash = ?, must_change_password = 1 WHERE id = ?",
        (hash_password(body.new_password), user_id),
    )
    if not cur.rowcount:
        raise deps.api_error(404, "USER_NOT_FOUND", "账号不存在")
    conn.execute("DELETE FROM user_sessions WHERE user_id = ?", (user_id,))
    _audit(conn, admin["id"], "reset_password", f"重置账号 {user_id} 的密码")
    return {"ok": True, "must_change_password": True}


class UserChanmamaKeyIn(BaseModel):
    api_key: str | None = None
    clear_key: bool = False


@router.post("/admin/users/{user_id}/chanmama-key")
def set_user_chanmama_key(
    user_id: int,
    body: UserChanmamaKeyIn,
    admin: dict = Depends(deps.require_admin),
    conn: sqlite3.Connection = Depends(deps.get_db),
):
    """管理员为指定账号绑定/更新/清除专属蝉妈妈子账号 Key（1 主 + 6 子各自独立额度）。"""
    row = conn.execute("SELECT id, username FROM users WHERE id = ?", (user_id,)).fetchone()
    if not row:
        raise deps.api_error(404, "USER_NOT_FOUND", "账号不存在")
    if body.clear_key:
        conn.execute("UPDATE users SET chanmama_key_encrypted = '' WHERE id = ?", (user_id,))
        conn.commit()
        _audit(conn, admin["id"], "clear_user_cmm_key", f"清除账号 {row['username']} 的专属蝉妈妈 Key")
        return {"ok": True, "has_chanmama_key": False, "chanmama_key_masked": ""}
    clean_key = normalize_api_key(body.api_key)
    if not clean_key:
        raise deps.api_error(400, "EMPTY_API_KEY", "请输入有效的蝉妈妈 API Key")
    enc = encrypt_secret(clean_key)
    conn.execute("UPDATE users SET chanmama_key_encrypted = ? WHERE id = ?", (enc, user_id))
    conn.commit()
    _audit(conn, admin["id"], "set_user_cmm_key", f"绑定账号 {row['username']} 的专属蝉妈妈 Key")
    return {
        "ok": True,
        "has_chanmama_key": True,
        "chanmama_key_masked": mask_stored(enc),
    }


@router.post("/admin/users/{user_id}/test-chanmama-key")
def test_user_chanmama_key(
    user_id: int,
    admin: dict = Depends(deps.require_admin),
    conn: sqlite3.Connection = Depends(deps.get_db),
):
    """测试该员工绑定的专属蝉妈妈 Key（未绑则测其回退生效的全局 Key），0 积分。"""
    row = conn.execute("SELECT id, username FROM users WHERE id = ?", (user_id,)).fetchone()
    if not row:
        raise deps.api_error(404, "USER_NOT_FOUND", "账号不存在")
    with cm_client.user_key_context(user_id):
        return cm_client.permission_check(conn)


# ---------------------------------------------------------------- 模型配置
def _llm_row_public(row: sqlite3.Row) -> dict:
    d = dict(row)
    d["api_key_masked"] = mask_stored(row["key_encrypted"]) if row["key_encrypted"] else ""
    d["has_key"] = bool(row["key_encrypted"])
    d.pop("key_encrypted", None)
    return d


@router.get("/admin/llm-configs")
def list_llm_configs(
    admin: dict = Depends(deps.require_admin),
    conn: sqlite3.Connection = Depends(deps.get_db),
):
    rows = conn.execute("SELECT * FROM api_keys ORDER BY id").fetchall()
    out = []
    for r in rows:
        d = _llm_row_public(r)
        preset = PRESETS.get(r["provider"])
        d["note"] = preset.note if preset else ""
        out.append(d)
    return out


class LLMConfigIn(BaseModel):
    label: str
    provider: str
    base_url: str = ""
    model: str = ""
    api_key: str = ""
    is_active: bool = False
    timeout_s: float = 180
    max_retries: int = 2


@router.post("/admin/llm-configs")
def create_llm_config(
    body: LLMConfigIn,
    admin: dict = Depends(deps.require_admin),
    conn: sqlite3.Connection = Depends(deps.get_db),
):
    # 蝉妈妈接口 Key 不走模型配置：provider='chanmama' 的行只存 Key，
    # 永不激活为模型（见 patch_llm_config 的拦截），由 chanmama 模块专用。
    if body.provider not in PRESETS and body.provider != "chanmama":
        raise HTTPException(status_code=400, detail="不支持的供应商")
    if body.provider == "chanmama":
        body.is_active = False
    if body.is_active:
        conn.execute("UPDATE api_keys SET is_active = 0")
    raw_key = normalize_api_key(body.api_key) if body.provider == "chanmama" else body.api_key
    cur = conn.execute(
        """INSERT INTO api_keys (label, provider, base_url, model, key_encrypted,
               is_active, timeout_s, max_retries)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            body.label,
            body.provider,
            body.base_url,
            body.model,
            encrypt_secret(raw_key) if raw_key else "",
            1 if body.is_active else 0,
            body.timeout_s,
            body.max_retries,
        ),
    )
    conn.commit()
    if body.provider == "chanmama" and body.api_key:
        conn.execute("DELETE FROM settings WHERE key LIKE 'chanmama_permission_snapshot_%'")
        conn.commit()
    _audit(conn, admin["id"], "create_llm_config", f"新增模型配置 {body.label}（{body.provider}）")
    return {"id": cur.lastrowid}


class LLMConfigPatchIn(BaseModel):
    label: str | None = None
    base_url: str | None = None
    model: str | None = None
    api_key: str | None = None  # 留空/不传 = 不改
    is_active: bool | None = None
    timeout_s: float | None = None
    max_retries: int | None = None


@router.patch("/admin/llm-configs/{cfg_id}")
def patch_llm_config(
    cfg_id: int,
    body: LLMConfigPatchIn,
    admin: dict = Depends(deps.require_admin),
    conn: sqlite3.Connection = Depends(deps.get_db),
):
    conn.execute("BEGIN IMMEDIATE")
    if body.model is not None and not body.model.strip() and get_model_lock(conn) == (True, cfg_id):
        raise deps.api_error(409, "LOCKED_MODEL_IN_USE", "请先关闭模型锁或选择其他模型")
    if body.model is not None and not body.model.strip() and _failover_references(conn, cfg_id):
        raise deps.api_error(409, "FAILOVER_MODEL_IN_USE", "请先从备用模型顺延列表移除此配置")
    row = conn.execute("SELECT * FROM api_keys WHERE id = ?", (cfg_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="配置不存在")
    if row["provider"] == "chanmama" and body.is_active:
        raise HTTPException(
            status_code=400,
            detail="蝉妈妈配置行只存接口 Key，不参与模型调用，不能激活",
        )
    if body.is_active:
        conn.execute("UPDATE api_keys SET is_active = 0")
    updates: dict = {}
    if body.label is not None:
        updates["label"] = body.label
    if body.base_url is not None:
        updates["base_url"] = body.base_url
    if body.model is not None:
        updates["model"] = body.model
    if body.api_key:
        raw_key = normalize_api_key(body.api_key) if row["provider"] == "chanmama" else body.api_key
        if raw_key:
            updates["key_encrypted"] = encrypt_secret(raw_key)
    if body.is_active is not None:
        updates["is_active"] = 1 if body.is_active else 0
    if body.timeout_s is not None:
        updates["timeout_s"] = body.timeout_s
    if body.max_retries is not None:
        updates["max_retries"] = body.max_retries
    if updates:
        sets = ", ".join(f"{k} = ?" for k in updates)
        conn.execute(f"UPDATE api_keys SET {sets} WHERE id = ?", (*updates.values(), cfg_id))
        conn.commit()
    if row["provider"] == "chanmama" and body.api_key:
        conn.execute("DELETE FROM settings WHERE key LIKE 'chanmama_permission_snapshot_%'")
        conn.commit()
    _audit(conn, admin["id"], "update_llm_config", f"修改模型配置 {cfg_id}")
    return {"ok": True}


def _failover_references(conn: sqlite3.Connection, cfg_id: int) -> bool:
    return cfg_id in get_failover_settings(conn)[1]


@router.delete("/admin/llm-configs/{cfg_id}")
def delete_llm_config(
    cfg_id: int,
    admin: dict = Depends(deps.require_admin),
    conn: sqlite3.Connection = Depends(deps.get_db),
):
    conn.execute("BEGIN IMMEDIATE")
    if get_model_lock(conn) == (True, cfg_id):
        raise deps.api_error(409, "LOCKED_MODEL_IN_USE", "请先关闭模型锁或选择其他模型")
    if _failover_references(conn, cfg_id):
        raise deps.api_error(409, "FAILOVER_MODEL_IN_USE", "请先从备用模型顺延列表移除此配置")
    conn.execute("DELETE FROM api_keys WHERE id = ?", (cfg_id,))
    conn.commit()
    _audit(conn, admin["id"], "delete_llm_config", f"删除模型配置 {cfg_id}")
    return {"ok": True}


@router.post("/admin/llm-configs/{cfg_id}/test")
async def test_llm_config(
    cfg_id: int,
    admin: dict = Depends(deps.require_admin),
    conn: sqlite3.Connection = Depends(deps.get_db),
):
    """连接测试：只发一次轻量 ping，不跑全链路。"""
    row = conn.execute("SELECT * FROM api_keys WHERE id = ?", (cfg_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="配置不存在")
    api_key = ""
    if row["key_encrypted"]:
        try:
            api_key = decrypt_secret(row["key_encrypted"])
        except Exception:
            raise HTTPException(status_code=400, detail="Key 解密失败，请重新录入")
    cfg = llm_client.LLMConfig(
        provider=row["provider"],
        base_url=row["base_url"],
        model=row["model"],
        api_key=api_key,
        timeout_s=30,
        max_retries=0,
        teleai_compat=llm_client.is_teleai_base_url(row["base_url"]),
    )
    started = time.perf_counter()
    try:
        res = await llm_client.chat(
            cfg,
            [
                {"role": "system", "content": "你是测试助手。"},
                {"role": "user", "content": "只回复“通”字，不要多说。"},
            ],
            max_tokens=16,
        )
        ok = bool(res.text.strip())
        latency_ms = int((time.perf_counter() - started) * 1000)
        conn.execute(
            "UPDATE api_keys SET last_tested_at = datetime('now'), last_test_ok = ? WHERE id = ?",
            (1 if ok else 0, cfg_id),
        )
        conn.commit()
        return {"ok": ok, "latency_ms": latency_ms, "reply": res.text[:50]}
    except llm_client.LLMError as exc:
        conn.execute(
            "UPDATE api_keys SET last_tested_at = datetime('now'), last_test_ok = 0 WHERE id = ?",
            (cfg_id,),
        )
        conn.commit()
        return {"ok": False, "error": str(exc)}


@router.get("/admin/llm-configs/active")
def active_llm_config(
    admin: dict = Depends(deps.require_admin),
    conn: sqlite3.Connection = Depends(deps.get_db),
):
    row = conn.execute(
        "SELECT * FROM api_keys WHERE is_active = 1 ORDER BY id LIMIT 1"
    ).fetchone()
    if not row:
        return {"active": None}
    return {"active": _llm_row_public(row)}


# ---------------------------------------------------------------- 设置
@router.get("/admin/settings")
def get_settings(
    admin: dict = Depends(deps.require_admin),
    conn: sqlite3.Connection = Depends(deps.get_db),
):
    rows = conn.execute("SELECT key, value FROM settings").fetchall()
    locked, config_id = get_model_lock(conn)
    failover, failover_ids = get_failover_settings(conn)
    return {**{r["key"]: r["value"] for r in rows},
            "model_lock_enabled": locked, "locked_model_config_id": config_id,
            "failover_enabled": failover, "failover_model_config_ids": list(failover_ids)}


class SettingsIn(BaseModel):
    model_lock_enabled: bool | None = None
    locked_model_config_id: int | None = Field(default=None, gt=0)
    failover_enabled: StrictBool | None = None
    failover_model_config_ids: list[StrictInt] | None = Field(default=None, max_length=4)
    industry_profile: str | None = None
    data_source_mode: str | None = None
    chanmama_cache_ttl_min: int | None = None
    chanmama_min_interval_s: float | None = None
    chanmama_base_url: str | None = None
    chanmama_min_commission: float | None = None
    admission_gate_mode: str | None = None
    # —— 省积分硬护栏 ——
    chanmama_video_limit: int | None = None          # 视频样本上限（1~6）
    chanmama_video_detail_limit: int | None = None   # 详情上限（0~3）
    chanmama_basic_info_limit: int | None = None     # 单品基础信息上限（1~3）
    chanmama_low_credit_threshold: float | None = None  # 低余额阈值（分）
    chanmama_price_default_mode: str | None = None   # 未提价格：auto / none
    chanmama_default_video_cover: str | None = None  # 统一默认视频封面（本地路径或图片URL）
    enable_trend_and_author_check: str | None = None  # 默认关闭；仅主推1品最多2次
    chanmama_min_sales_amount: float | None = None   # 近7天销售额区间下限硬门槛
    chanmama_run_budget_max: float | None = None     # 单轮实时取数积分熔断上限（0 = 不限）


@router.patch("/admin/settings")
def patch_settings(
    body: SettingsIn,
    admin: dict = Depends(deps.require_admin),
    conn: sqlite3.Connection = Depends(deps.get_db),
):
    if body.data_source_mode is not None and body.data_source_mode not in (
        "sample", "chanmama", "replay"
    ):
        raise HTTPException(status_code=400, detail="数据源只能是 sample / chanmama / replay")
    if body.admission_gate_mode is not None and body.admission_gate_mode not in ("strict", "warn"):
        raise HTTPException(status_code=400, detail="准入闸模式只能是 strict 或 warn")
    if body.chanmama_cache_ttl_min is not None and not (1 <= body.chanmama_cache_ttl_min <= 10080):
        raise HTTPException(status_code=400, detail="缓存时长须在 1~10080 分钟之间")
    if body.chanmama_video_limit is not None and not (1 <= body.chanmama_video_limit <= 6):
        raise HTTPException(status_code=400, detail="单轮视频样本上限须在 1~6 条之间")
    if body.chanmama_video_detail_limit is not None and not (0 <= body.chanmama_video_detail_limit <= 3):
        raise HTTPException(status_code=400, detail="单轮视频详情上限须在 0~3 条之间")
    if body.chanmama_basic_info_limit is not None and not (1 <= body.chanmama_basic_info_limit <= 3):
        raise HTTPException(status_code=400, detail="单轮商品基础信息上限须在 1~3 个之间")
    if body.chanmama_low_credit_threshold is not None and not (0 <= body.chanmama_low_credit_threshold <= 100000):
        raise HTTPException(status_code=400, detail="低余额阈值须在 0~100000 分之间")
    if body.chanmama_price_default_mode is not None and body.chanmama_price_default_mode not in ("auto", "none"):
        raise HTTPException(status_code=400, detail="未提价格策略只能是 auto 或 none")
    if body.chanmama_default_video_cover is not None:
        cover = body.chanmama_default_video_cover.strip()
        if len(cover) > 500:
            raise HTTPException(status_code=400, detail="统一封面路径/链接过长（≤500 字符）")
        if cover and not (cover.lower().startswith(("http://", "https://"))
                          or __import__("pathlib").Path(cover).is_file()):
            raise HTTPException(status_code=400, detail="封面需为本地图片文件路径或 http(s) 图片链接")
    if body.enable_trend_and_author_check is not None and body.enable_trend_and_author_check not in ("0", "1", "on", "off"):
        raise HTTPException(status_code=400, detail="复现核验开关只能是 0/1")
    if body.chanmama_min_sales_amount is not None and body.chanmama_min_sales_amount < 0:
        raise HTTPException(status_code=400, detail="销售额门槛不能为负数")
    if body.chanmama_run_budget_max is not None and body.chanmama_run_budget_max < 0:
        raise HTTPException(status_code=400, detail="单轮积分预算上限不能为负数")
    if body.industry_profile is not None:
        try:
            get_profile(body.industry_profile)
        except KeyError as exc:
            raise deps.api_error(400, "INVALID_INDUSTRY_PROFILE", "行业配置未注册") from exc
    updates = body.model_dump(exclude_none=True)
    lock_fields = {"model_lock_enabled", "locked_model_config_id"}
    if body.model_fields_set & (lock_fields | {"failover_enabled", "failover_model_config_ids"}):
        conn.execute("BEGIN IMMEDIATE")
    if body.failover_model_config_ids is not None:
        ids = body.failover_model_config_ids
        if len(ids) != len(set(ids)):
            raise deps.api_error(400, "INVALID_FAILOVER_MODELS", "备用模型配置 ID 不得重复")
        for config_id in ids:
            row = get_lockable_model(conn, config_id) if 0 < config_id < 2**63 else None
            if not row or row["provider"] == "mock" or not row["base_url"].strip():
                raise deps.api_error(400, "INVALID_FAILOVER_MODELS", "备用列表包含不存在或不可用的真实模型配置")
            try:
                if not decrypt_secret(row["key_encrypted"]):
                    raise ValueError("empty key")
            except Exception as exc:
                raise deps.api_error(400, "INVALID_FAILOVER_MODELS", "备用模型密钥不可用") from exc
        updates["failover_model_config_ids"] = json.dumps(ids)
    if body.failover_enabled is not None:
        updates["failover_enabled"] = int(body.failover_enabled)
    if body.model_fields_set & lock_fields:
        enabled, config_id = get_model_lock(conn)
        enabled = enabled if body.model_lock_enabled is None else body.model_lock_enabled
        if "locked_model_config_id" in body.model_fields_set:
            config_id = body.locked_model_config_id
        if (enabled or (config_id is not None and "locked_model_config_id" in body.model_fields_set)) and not get_lockable_model(conn, config_id):
            raise deps.api_error(400, "INVALID_LOCKED_MODEL", "请选择可用的模型配置")
        updates.update(model_lock_enabled=int(enabled), locked_model_config_id=config_id or "")
    for key, value in updates.items():
        conn.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, str(value)),
        )
    _audit(conn, admin["id"], "update_settings", f"修改设置 {updates}")
    return {"ok": True}


# ---------------------------------------------------------------- 违禁词库
@router.get("/admin/banned-words")
def list_banned_words(
    admin: dict = Depends(deps.require_admin),
    conn: sqlite3.Connection = Depends(deps.get_db),
):
    rows = conn.execute("SELECT * FROM banned_words ORDER BY id").fetchall()
    return [dict(r) for r in rows]


class BannedWordIn(BaseModel):
    word: str
    category: str = "其他"
    replacement: str = ""


@router.post("/admin/banned-words")
def add_banned_word(
    body: BannedWordIn,
    admin: dict = Depends(deps.require_admin),
    conn: sqlite3.Connection = Depends(deps.get_db),
):
    word = (body.word or "").strip()
    if not word:
        raise HTTPException(status_code=400, detail="违禁词不能为空")
    try:
        cur = conn.execute(
            "INSERT INTO banned_words (word, category, replacement) VALUES (?, ?, ?)",
            (word, body.category, body.replacement),
        )
        conn.commit()
    except sqlite3.IntegrityError:
        raise HTTPException(status_code=400, detail="该词已存在")
    _audit(conn, admin["id"], "add_banned_word", f"新增违禁词 {word}")
    return {"id": cur.lastrowid}


class BannedWordPatchIn(BaseModel):
    category: str | None = None
    replacement: str | None = None
    is_active: bool | None = None


@router.patch("/admin/banned-words/{word_id}")
def patch_banned_word(
    word_id: int,
    body: BannedWordPatchIn,
    admin: dict = Depends(deps.require_admin),
    conn: sqlite3.Connection = Depends(deps.get_db),
):
    updates = {k: v for k, v in body.model_dump(exclude_none=True).items()}
    if "is_active" in updates:
        updates["is_active"] = 1 if updates["is_active"] else 0
    if updates:
        sets = ", ".join(f"{k} = ?" for k in updates)
        conn.execute(f"UPDATE banned_words SET {sets} WHERE id = ?", (*updates.values(), word_id))
        conn.commit()
    return {"ok": True}


@router.delete("/admin/banned-words/{word_id}")
def delete_banned_word(
    word_id: int,
    admin: dict = Depends(deps.require_admin),
    conn: sqlite3.Connection = Depends(deps.get_db),
):
    conn.execute("DELETE FROM banned_words WHERE id = ?", (word_id,))
    conn.commit()
    _audit(conn, admin["id"], "delete_banned_word", f"删除违禁词 {word_id}")
    return {"ok": True}


# ---------------------------------------------------------------- 流程与运行记录（仅管理员）
@router.get("/admin/process-logs")
def admin_process_logs(
    limit: int = 30,
    admin: dict = Depends(deps.require_admin),
    conn: sqlite3.Connection = Depends(deps.get_db),
):
    """管理员专属：全员运行历史 + 每步执行耗时/Token + 蝉妈妈接口调用过程记录（纯本机 SQLite）。"""
    cap = max(1, min(100, int(limit or 30)))
    run_rows = conn.execute(
        """SELECT r.id, r.user_id, u.username, r.status, r.duration_ms, r.total_tokens,
                  r.error, r.inputs_json, r.created_at
           FROM runs r
           LEFT JOIN users u ON u.id = r.user_id
           ORDER BY r.id DESC LIMIT ?""",
        (cap,),
    ).fetchall()
    runs_out = []
    for r in run_rows:
        d = dict(r)
        try:
            inp = json.loads(d.pop("inputs_json") or "{}")
        except Exception:
            inp = {}
        d["summary_criteria"] = str(inp.get("selection_criteria") or inp.get("category") or "")[:120]
        d["category"] = str(inp.get("category") or "")
        steps = conn.execute(
            "SELECT step, status, duration_ms, tokens, error FROM run_steps WHERE run_id = ? ORDER BY id",
            (r["id"],),
        ).fetchall()
        d["steps"] = [dict(s) for s in steps]
        ledger = cm_client.ledger_summary(conn, r["id"])
        d["credits_spent"] = ledger.get("spent")
        d["credit_calls"] = ledger.get("calls")
        runs_out.append(d)

    call_rows = conn.execute(
        "SELECT id, endpoint, status, duration_ms, error, created_at"
        " FROM chanmama_calls ORDER BY id DESC LIMIT ?",
        (min(80, cap * 2),),
    ).fetchall()
    return {
        "storage": "本机 SQLite（data/workbench.db，零云服务器上传）",
        "runs": runs_out,
        "chanmama_calls": [dict(c) for c in call_rows],
    }


# ---------------------------------------------------------------- 审计日志
@router.get("/admin/audit-log")
def audit_log(
    admin: dict = Depends(deps.require_admin),
    conn: sqlite3.Connection = Depends(deps.get_db),
):
    rows = conn.execute(
        "SELECT a.*, u.username FROM audit_log a LEFT JOIN users u ON u.id = a.user_id"
        " ORDER BY a.id DESC LIMIT 100"
    ).fetchall()
    return [dict(r) for r in rows]
