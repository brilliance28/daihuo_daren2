# -*- coding: utf-8 -*-
"""请求依赖：DB 会话、当前用户、角色校验、LLM 配置。"""
from fastapi import Depends, HTTPException, Request

from app.db.base import connect


def get_db():
    conn = connect()
    try:
        yield conn
    finally:
        conn.close()


def _bearer_token(request: Request) -> str | None:
    auth = request.headers.get("Authorization", "")
    if auth.startswith("Bearer "):
        return auth[7:].strip()
    return None


def get_current_user(request: Request):
    from app.security import decode_token

    token = _bearer_token(request)
    if not token:
        raise HTTPException(status_code=401, detail="未登录")
    payload = decode_token(token)
    if not payload:
        raise HTTPException(status_code=401, detail="登录已过期，请重新登录")
    conn = connect()
    try:
        row = conn.execute(
            "SELECT id, username, role, is_active, must_change_password FROM users WHERE id = ?",
            (payload["sub"],),
        ).fetchone()
    finally:
        conn.close()
    if not row or not row["is_active"]:
        raise HTTPException(status_code=401, detail="账号已停用")
    return dict(row)


def require_admin(user: dict = Depends(get_current_user)) -> dict:
    if user["role"] != "admin":
        raise HTTPException(status_code=403, detail="需要管理员权限")
    return user


def require_password_changed(user: dict = Depends(get_current_user)) -> dict:
    """首次登录强制改密码：未改密码前，除改密码接口外全部拒绝。"""
    if user.get("must_change_password"):
        raise HTTPException(status_code=403, detail="请先修改初始密码")
    return user
