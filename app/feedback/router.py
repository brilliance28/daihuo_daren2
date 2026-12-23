# -*- coding: utf-8 -*-
"""全局反馈悬浮球 API：登录用户提交反馈/读取开关；管理员查看、改状态、切开关。

来源统一走 SQLite（同一 workbench.db），但它只读 settings / user_feedback，
不触碰任何蝉妈妈或大模型上游；截图以 data URL 存库，前端已用 Canvas 压缩。
"""
import json
import sqlite3

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from app import deps
from app.workflow.run import get_setting

router = APIRouter()

WIDGET_KEY = "feedback_widget_enabled"
# 单条截图 data URL 上限（约 1.5MB 二进制），防滥用；前端 Canvas 压缩后远小于此。
MAX_SCREENSHOT_CHARS = 2_000_000
MAX_CONTEXT_CHARS = 20_000


def _enabled(conn: sqlite3.Connection) -> bool:
    return get_setting(conn, WIDGET_KEY, "1") == "1"


class FeedbackIn(BaseModel):
    page_url: str = Field(default="", max_length=2000)
    page_module: str = Field(default="", max_length=200)
    description: str = Field(default="", max_length=4000)
    screenshot_data: str = Field(default="", max_length=MAX_SCREENSHOT_CHARS)
    context_json: dict = Field(default_factory=dict)


class FeedbackOut(BaseModel):
    ok: bool
    id: int


@router.get("/feedback/config")
def feedback_config(
    user: dict = Depends(deps.require_password_changed),
    conn: sqlite3.Connection = Depends(deps.get_db),
):
    """登录用户读取悬浮球总开关（关闭时前端不渲染）。"""
    return {"enabled": _enabled(conn)}


@router.post("/feedback", response_model=FeedbackOut)
def submit_feedback(
    body: FeedbackIn,
    user: dict = Depends(deps.require_password_changed),
    conn: sqlite3.Connection = Depends(deps.get_db),
):
    """登录用户提交反馈：描述或截图至少填一项；截图超限直接拒绝。"""
    description = (body.description or "").strip()
    screenshot = (body.screenshot_data or "").strip()
    if not description and not screenshot:
        raise deps.api_error(422, "FEEDBACK_EMPTY", "请至少填写一句话描述或附上一张截图")
    if len(screenshot) > MAX_SCREENSHOT_CHARS:
        raise deps.api_error(413, "FEEDBACK_SCREENSHOT_TOO_LARGE", "截图过大，请重新截取或压缩后再提交")
    try:
        context = json.dumps(body.context_json or {}, ensure_ascii=False)
    except (TypeError, ValueError):
        context = "{}"
    context = context[:MAX_CONTEXT_CHARS]
    cur = conn.execute(
        "INSERT INTO user_feedback (user_id, username, page_url, page_module, description,"
        " screenshot_data, context_json, status, created_at, updated_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, 'open', datetime('now'), datetime('now'))",
        (user["id"], user["username"], body.page_url[:2000], body.page_module[:200],
         description, screenshot, context),
    )
    conn.commit()
    return {"ok": True, "id": cur.lastrowid}


def _public(row: sqlite3.Row) -> dict:
    data = dict(row)
    # 大图只在点击时按 id 单独取；列表仍带 screenshot_data 供缩略图展示（已压缩）。
    return data


@router.get("/admin/feedback")
def list_feedback(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    status: str | None = Query(default=None),
    admin: dict = Depends(deps.require_admin),
    conn: sqlite3.Connection = Depends(deps.get_db),
):
    """管理员分页查看反馈；普通用户经 require_admin 拦截返回 403。"""
    clauses, args = [], []
    if status in ("open", "resolved"):
        clauses.append("status = ?")
        args.append(status)
    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    total = conn.execute(f"SELECT COUNT(*) FROM user_feedback{where}", args).fetchone()[0]
    rows = conn.execute(
        f"SELECT * FROM user_feedback{where} ORDER BY id DESC LIMIT ? OFFSET ?",
        (*args, page_size, (page - 1) * page_size),
    ).fetchall()
    return {
        "total": total,
        "page": page,
        "page_size": page_size,
        "enabled": _enabled(conn),
        "items": [_public(r) for r in rows],
    }


class WidgetIn(BaseModel):
    enabled: bool


@router.patch("/admin/feedback/widget-enabled")
def patch_widget_enabled(
    body: WidgetIn,
    admin: dict = Depends(deps.require_admin),
    conn: sqlite3.Connection = Depends(deps.get_db),
):
    """后台一键显隐全局悬浮球。"""
    conn.execute(
        "INSERT INTO settings (key, value) VALUES (?, ?)"
        " ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (WIDGET_KEY, "1" if body.enabled else "0"),
    )
    conn.commit()
    return {"ok": True, "enabled": body.enabled}


@router.get("/admin/feedback/{feedback_id}")
def get_feedback(
    feedback_id: int,
    admin: dict = Depends(deps.require_admin),
    conn: sqlite3.Connection = Depends(deps.get_db),
):
    row = conn.execute("SELECT * FROM user_feedback WHERE id = ?", (feedback_id,)).fetchone()
    if not row:
        raise deps.api_error(404, "FEEDBACK_NOT_FOUND", "反馈不存在")
    return _public(row)


class StatusIn(BaseModel):
    status: str = Field(pattern="^(open|resolved)$")


@router.patch("/admin/feedback/{feedback_id}")
def patch_feedback_status(
    feedback_id: int,
    body: StatusIn,
    admin: dict = Depends(deps.require_admin),
    conn: sqlite3.Connection = Depends(deps.get_db),
):
    """切换单条状态：open=待处理 / resolved=已修复。"""
    cur = conn.execute(
        "UPDATE user_feedback SET status = ?, updated_at = datetime('now') WHERE id = ?",
        (body.status, feedback_id),
    )
    if not cur.rowcount:
        raise deps.api_error(404, "FEEDBACK_NOT_FOUND", "反馈不存在")
    conn.commit()
    return {"ok": True, "id": feedback_id, "status": body.status}
