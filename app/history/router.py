# -*- coding: utf-8 -*-
"""管理员历史查询；工作台只读取本次交付结果与看板。"""
import json
import re
import sqlite3
import urllib.parse
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, Response

from app import deps
from app.export.jianying_zip import Plan, build_jianying_zip
from app.workflow.confirmation import AWAITING, TWO_STAGE

router = APIRouter()


def _board_filename(result: dict, run_id: int) -> str:
    """下载文件名：带货全案看板-<主推品名>-<日期>.html，取不到品名才回退 run id。"""
    sel = result.get("selection") or (result.get("outputs") or {}).get("selection") or {}
    prim = sel.get("primary") or {}
    name = str(prim.get("title") or prim.get("full_name") or "")
    name = re.sub(r"\s+", " ", name).strip()
    name = re.sub(r'[\\/:*?"<>|\r\n\t]', "", name)[:24].strip(" ._、，,")
    date = datetime.now().strftime("%Y%m%d")
    return f"带货全案看板-{name}-{date}.html" if name else f"board-run-{run_id}.html"


@router.get("/runs")
def list_runs(
    status: str | None = Query(default=None),
    q: str | None = Query(default=None),
    limit: int = Query(default=50, le=200),
    user: dict = Depends(deps.require_admin),
    conn: sqlite3.Connection = Depends(deps.get_db),
):
    where = []
    params: list = []
    if status:
        where.append("status = ?")
        params.append(status)
    if q:
        where.append("(inputs_json LIKE ? OR result_json LIKE ?)")
        params += [f"%{q}%", f"%{q}%"]
    sql = "SELECT id, user_id, status, duration_ms, total_tokens, error, created_at FROM runs"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY id DESC LIMIT ?"
    params.append(limit)
    rows = conn.execute(sql, params).fetchall()
    return [dict(r) for r in rows]


@router.get("/runs/{run_id}")
def get_run(
    run_id: int,
    user: dict = Depends(deps.require_admin),
    conn: sqlite3.Connection = Depends(deps.get_db),
):
    row = conn.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
    if not row:
        raise deps.api_error(404, "RUN_NOT_FOUND", "记录不存在")
    steps = conn.execute(
        "SELECT * FROM run_steps WHERE run_id = ? ORDER BY id", (run_id,)
    ).fetchall()
    pull = None
    try:
        pull = conn.execute(
            "SELECT run_id, mode, products_json, video_json, created_at"
            " FROM run_pulls WHERE run_id = ?", (run_id,)
        ).fetchone()
    except Exception:
        pull = None
    pull_info = None
    if pull:
        try:
            prod_n = len(json.loads(pull["products_json"] or "[]"))
            vid = json.loads(pull["video_json"] or "{}")
            pull_info = {
                "products": prod_n,
                "videos": len(vid.get("videos") or []),
                "created_at": pull["created_at"],
            }
        except Exception:
            pull_info = {"products": 0, "videos": 0, "created_at": pull["created_at"]}
    d = dict(row)
    d.pop("selection_checkpoint_json", None)
    d["inputs"] = json.loads(d.pop("inputs_json") or "{}")
    d["result"] = json.loads(d.pop("result_json") or "{}")
    d["steps"] = []
    for row in steps:
        step = dict(row)
        step["model_calls"] = json.loads(step.pop("model_calls_json"))
        d["steps"].append(step)
    from app.workflow.run import RUN_PROGRESS_STEPS

    terminal = {s["step"] for s in steps if s["status"] in {"success", "done", "failed"}}
    is_two_stage = d["inputs"].get("selection_mode") == TWO_STAGE
    planned = () if d["inputs"].get("query_scope") == "trend" else RUN_PROGRESS_STEPS
    if is_two_stage:
        planned = tuple("manual_selection" if step == "auto_select" else step for step in planned)
    # 视频基准允许降级：失败的可选步骤仍已结束，其状态在步骤表中保留。
    d["progress"] = {
        "completed": len(terminal.intersection(planned)),
        "total": len(planned),
        "duration_ms": sum(s["duration_ms"] or 0 for s in steps),
        "tokens": sum(s["tokens"] or 0 for s in steps),
    }
    # 前端据此把「一键重试」标成「复用已取数、0 积分」或「会重新取数」
    d["can_resume"] = not is_two_stage and bool(pull_info and pull_info["products"])
    d["pull"] = pull_info
    return d


def visible_run(conn, run_id: int, user: dict):
    row = conn.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
    if not row or (user["role"] != "admin" and row["user_id"] != user["id"]):
        raise deps.api_error(404, "RUN_NOT_FOUND", "记录不存在")
    return row


def _is_two_stage(row):
    return bool(row["selection_checkpoint_json"]) or json.loads(row["inputs_json"] or "{}").get("selection_mode") == TWO_STAGE


@router.get("/runs/{run_id}/result")
def get_result(
    run_id: int,
    user: dict = Depends(deps.require_password_changed),
    conn: sqlite3.Connection = Depends(deps.get_db),
):
    row = visible_run(conn, run_id, user)
    data = json.loads(row["result_json"] or "{}")
    status = row["status"]
    errors = {
        "failed": ("RUN_FAILED", "生成失败，可重试或联系管理员"),
        "validation_failed": ("RUN_VALIDATION_FAILED", "生成结果未通过校验"),
        "no_qualified_product": ("NO_QUALIFIED_PRODUCT", "没有符合条件的商品"),
    }
    error = dict(zip(("code", "message"), errors[status])) if status in errors else None
    is_two_stage = _is_two_stage(row)
    fields = ("dashboard_html", "guide_tip", "final_deliverable", "query_scope", "suggestions")
    if is_two_stage and status == AWAITING:
        fields = ("query_scope", "selection")
    elif is_two_stage and status == "success":
        fields += ("selection",)
    elif is_two_stage:
        fields = ("query_scope", "suggestions")
    result = {key: data[key] for key in fields if key in data} if data else None
    if is_two_stage and not result:
        result = None
    return {"run_id": run_id, "status": status, "duration_ms": row["duration_ms"],
            "board_available": bool(data.get("dashboard_html")) and (not is_two_stage or status == "success"),
            "result": result, "error": error}


@router.post("/runs/{run_id}/snapshot")
def snapshot_run(
    run_id: int,
    user: dict = Depends(deps.require_admin),
    conn: sqlite3.Connection = Depends(deps.get_db),
):
    """把本轮真实取数固化为本地样例快照（管理员；严格脱敏，不含 Key）。"""
    from app.snapshot import save_run_snapshot

    row = conn.execute("SELECT id, user_id FROM runs WHERE id = ?", (run_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="记录不存在")
    try:
        return save_run_snapshot(run_id, conn=conn)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/runs/{run_id}/jianying-pack", response_class=Response,
            responses={200: {"content": {"application/zip": {"schema": {"type": "string", "format": "binary"}}}}})
def download_jianying_pack(
    run_id: int,
    plan: Plan = "A",
    user: dict = Depends(deps.require_password_changed),
    conn: sqlite3.Connection = Depends(deps.get_db),
):
    """只读单次运行结果，下载指定方案的剪映工程骨架包。"""
    row = visible_run(conn, run_id, user)
    if _is_two_stage(row) and row["status"] != "success":
        raise deps.api_error(404, "JIANYING_PACK_NOT_AVAILABLE", "本次运行还没有通过终检的剪映工程包")
    result = json.loads(row["result_json"] or "{}")
    if not isinstance(result, dict):
        result = {}
    selection = result.get("selection")
    primary = selection.get("primary") if isinstance(selection, dict) else None
    primary = primary if isinstance(primary, dict) else {}
    name = re.sub(r"\s+", " ", str(primary.get("title") or primary.get("full_name") or "")).strip()
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "", name)[:24].strip(" ._、，,") or f"run-{run_id}"
    filename = f"剪映工程包-{name}-{datetime.now():%Y%m%d}.zip"
    return Response(
        content=build_jianying_zip(result, plan, created_at=row["created_at"]),
        media_type="application/zip",
        headers={
            "Content-Disposition": (
                f'attachment; filename="jianying-run-{run_id}-{plan}.zip"; '
                f"filename*=UTF-8''{urllib.parse.quote(filename, safe='')}"
            ),
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/runs/{run_id}/board")
def download_board(
    run_id: int,
    user: dict = Depends(deps.require_password_changed),
    conn: sqlite3.Connection = Depends(deps.get_db),
):
    """下载某次运行的独立看板 .html（步骤 ④ 生成后可用）。"""
    from fastapi.responses import HTMLResponse

    row = visible_run(conn, run_id, user)
    if _is_two_stage(row) and row["status"] != "success":
        raise deps.api_error(404, "BOARD_NOT_AVAILABLE", "本次运行还没有通过终检的看板")
    result = json.loads(row["result_json"] or "{}")
    html = result.get("dashboard_html", "")
    if not html:
        raise deps.api_error(404, "BOARD_NOT_AVAILABLE", "本次运行没有看板")
    return HTMLResponse(
        content=html,
        headers={
            # 中文名走 RFC 5987；filename 给 ASCII 回退，老浏览器也不会下成怪名字
            "Content-Disposition": (
                f'attachment; filename="board-run-{run_id}.html"; '
                f"filename*=UTF-8''{urllib.parse.quote(_board_filename(result, run_id))}"
            )
        },
    )
