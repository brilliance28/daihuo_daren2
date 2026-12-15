# -*- coding: utf-8 -*-
"""蝉选 MCP 管理路由：管理员一键 OAuth 2.1 扫码授权、状态查询、连接测试与自动补价开关。"""
from __future__ import annotations

import html
from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

from app import deps
from app.chanxuan import client as cx
from app.db.base import connect

router = APIRouter()
public_router = APIRouter()


class ChanxuanOAuthStartIn(BaseModel):
    redirect_uri: str | None = None


class ChanxuanConfigIn(BaseModel):
    access_token: str | None = None
    refresh_token: str | None = None
    expires_in: int = 86400
    auto_enrich: bool | None = None
    clear_token: bool = False


@router.get("/chanxuan/status")
def chanxuan_status(admin: dict = Depends(deps.require_admin)):
    conn = connect()
    try:
        return cx.get_status(conn)
    finally:
        conn.close()


@router.post("/chanxuan/oauth/start")
def chanxuan_oauth_start(
    body: ChanxuanOAuthStartIn,
    request: Request,
    admin: dict = Depends(deps.require_admin),
):
    conn = connect()
    try:
        base = str(request.base_url).rstrip("/")
        redirect_uri = (body.redirect_uri or f"{base}/api/chanxuan/oauth/callback").strip()
        try:
            res = cx.start_oauth(conn, redirect_uri)
        except cx.ChanxuanError as exc:
            raise deps.api_error(502, "CHANXUAN_OAUTH_START_FAILED", str(exc)) from exc
        conn.execute(
            "INSERT INTO audit_log (user_id, action, detail) VALUES (?, 'chanxuan_oauth_start', ?)",
            (admin["id"], f"发起蝉选 OAuth 授权 ({redirect_uri})"),
        )
        conn.commit()
        return res
    finally:
        conn.close()


@public_router.get("/chanxuan/oauth/callback", response_class=HTMLResponse)
def chanxuan_oauth_callback(
    code: str = "",
    state: str = "",
    error: str = "",
    error_description: str = "",
):
    """浏览器完成蝉选登录授权后的回调页（凭单次加密 PKCE state 校验，自动回传给后台页）。"""
    conn = connect()
    try:
        if error:
            msg = html.escape(f"蝉选授权被拒绝或失败：{error} {error_description}".strip())
            ok = False
        elif not code or not state:
            msg = "缺少授权码 code 或 state 参数，请从后台管理页重新点击「一键授权连接蝉选」。"
            ok = False
        else:
            try:
                cx.complete_oauth_callback(conn, code, state)
                conn.execute(
                    "INSERT INTO audit_log (user_id, action, detail) VALUES (NULL, 'chanxuan_oauth_connected', '蝉选 OAuth 授权连接成功')"
                )
                conn.commit()
                msg = "蝉选货盘授权连接成功！全员选品将自动补齐真实售价与公开/高佣双佣金（0 蝉妈妈积分）。"
                ok = True
            except Exception as exc:
                msg = html.escape(str(exc))
                ok = False
        color = "#15803d" if ok else "#be123c"
        title = "蝉选连接成功" if ok else "蝉选连接未完成"
        page = f"""<!DOCTYPE html><html lang="zh-CN"><head><meta charset="UTF-8">
<title>{title}</title>
<style>body{{font:14px/1.6 -apple-system,BlinkMacSystemFont,"Microsoft YaHei",sans-serif;background:#faf5f8;color:#2d1f2b;display:flex;align-items:center;justify-content:center;min-height:100vh;margin:0}}
.box{{background:#fff;border:1px solid #eadce6;border-radius:16px;padding:28px 32px;max-width:460px;box-shadow:0 12px 30px rgba(96,52,108,.10);text-align:center}}
h2{{margin:0 0 10px;color:{color}}}p{{margin:0 0 18px;color:#5e4f5c}}
a{{display:inline-block;padding:8px 18px;border-radius:10px;background:#c23b6d;color:#fff;text-decoration:none;font-weight:600}}</style></head>
<body><div class="box"><h2>{title}</h2><p>{msg}</p><a href="/admin">返回后台管理</a></div>
<script>
try {{
  if (window.opener) {{
    window.opener.postMessage({{ type: "chanxuan_oauth_done", ok: {"true" if ok else "false"} }}, "*");
    if ({"true" if ok else "false"}) setTimeout(() => window.close(), 1200);
  }}
}} catch (e) {{}}
</script></body></html>"""
        return HTMLResponse(content=page, status_code=200 if ok else 400)
    finally:
        conn.close()


@router.post("/chanxuan/config")
def chanxuan_config(
    body: ChanxuanConfigIn,
    admin: dict = Depends(deps.require_admin),
):
    conn = connect()
    try:
        if body.auto_enrich is not None:
            cx._set_setting(conn, cx.SETTING_ENABLED, "on" if body.auto_enrich else "off")
        if body.clear_token:
            cx.clear_auth(conn)
            conn.execute(
                "INSERT INTO audit_log (user_id, action, detail) VALUES (?, 'chanxuan_clear', '已清除蝉选授权连接')",
                (admin["id"],),
            )
            conn.commit()
        elif body.access_token and body.access_token.strip():
            try:
                cx.save_manual_token(
                    conn,
                    body.access_token,
                    refresh_token=body.refresh_token or "",
                    expires_in=body.expires_in,
                )
            except cx.ChanxuanError as exc:
                raise deps.api_error(400, "INVALID_CHANXUAN_TOKEN", str(exc)) from exc
            conn.execute(
                "INSERT INTO audit_log (user_id, action, detail) VALUES (?, 'chanxuan_manual_token', '手动录入蝉选授权凭证')",
                (admin["id"],),
            )
            conn.commit()
        return {"ok": True, **cx.get_status(conn)}
    finally:
        conn.close()


@router.post("/chanxuan/test")
def chanxuan_test(admin: dict = Depends(deps.require_admin)):
    conn = connect()
    try:
        try:
            return cx.test_connection(conn)
        except cx.ChanxuanError as exc:
            return {"ok": False, "error": str(exc), "status": cx.get_status(conn)}
    finally:
        conn.close()
