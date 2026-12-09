# -*- coding: utf-8 -*-
"""请求依赖：DB 会话、当前用户、角色校验。"""
import hashlib
import secrets
import time
from contextlib import closing

from fastapi import Depends, HTTPException, Request

from app.db.base import connect


def api_error(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status, detail={"code": code, "message": message})


def get_db():
    conn = connect()
    try:
        yield conn
    finally:
        conn.close()


def token_digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def issue_session(conn, user_id: int) -> str:
    now = int(time.time())
    token = secrets.token_urlsafe(32)
    conn.execute("DELETE FROM user_sessions WHERE expires_at <= ?", (now,))
    conn.execute(
        "INSERT INTO user_sessions (token_digest, user_id, expires_at) VALUES (?, ?, ?)",
        (token_digest(token), user_id, now + 12 * 3600),
    )
    return token


def get_current_user(request: Request):
    scheme, _, token = request.headers.get("Authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        raise api_error(401, "AUTH_REQUIRED", "请先登录")
    digest = token_digest(token.strip())
    with closing(connect()) as conn:
        row = conn.execute(
            "SELECT u.id, u.username, u.role, u.must_change_password FROM user_sessions s"
            " JOIN users u ON u.id = s.user_id"
            " WHERE s.token_digest = ? AND s.expires_at > ? AND u.is_active = 1",
            (digest, int(time.time())),
        ).fetchone()
    if not row:
        raise api_error(401, "INVALID_SESSION", "登录已失效，请重新登录")
    return {**dict(row), "session_digest": digest}


def require_password_changed(user: dict = Depends(get_current_user)) -> dict:
    if user["must_change_password"]:
        raise api_error(403, "MUST_CHANGE_PASSWORD", "请先修改初始密码")
    return user


def require_admin(user: dict = Depends(require_password_changed)) -> dict:
    if user["role"] != "admin":
        raise api_error(403, "ADMIN_REQUIRED", "需要管理员权限")
    return user
