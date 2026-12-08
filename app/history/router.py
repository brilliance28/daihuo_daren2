# -*- coding: utf-8 -*-
"""历史记录查询：员工只看自己的，管理员看全部。"""
import json
import re
import sqlite3
import urllib.parse
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query

from app import deps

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
    user: dict = Depends(deps.get_current_user),
    conn: sqlite3.Connection = Depends(deps.get_db),
):
    where = []
    params: list = []
    if user["role"] != "admin":
        where.append("user_id = ?")
        params.append(user["id"])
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
    user: dict = Depends(deps.get_current_user),
    conn: sqlite3.Connection = Depends(deps.get_db),
):
    row = conn.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="记录不存在")
    if user["role"] != "admin" and row["user_id"] != user["id"]:
        raise HTTPException(status_code=403, detail="无权查看他人记录")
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
    d["inputs"] = json.loads(d.pop("inputs_json") or "{}")
    d["result"] = json.loads(d.pop("result_json") or "{}")
    d["steps"] = [dict(s) for s in steps]
    from app.workflow.run import RUN_PROGRESS_STEPS

    terminal = {s["step"] for s in steps if s["status"] in {"success", "done", "failed"}}
    planned = () if d["inputs"].get("query_scope") == "trend" else RUN_PROGRESS_STEPS
    # 视频基准允许降级：失败的可选步骤仍已结束，其状态在步骤表中保留。
    d["progress"] = {
        "completed": len(terminal.intersection(planned)),
        "total": len(planned),
        "duration_ms": sum(s["duration_ms"] or 0 for s in steps),
        "tokens": sum(s["tokens"] or 0 for s in steps),
    }
    # 前端据此把「一键重试」标成「复用已取数、0 积分」或「会重新取数」
    d["can_resume"] = bool(pull_info and pull_info["products"])
    d["pull"] = pull_info
    return d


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


@router.get("/runs/{run_id}/board")
def download_board(
    run_id: int,
    user: dict = Depends(deps.get_current_user),
    conn: sqlite3.Connection = Depends(deps.get_db),
):
    """下载某次运行的独立看板 .html（步骤 ④ 生成后可用）。"""
    from fastapi.responses import HTMLResponse

    row = conn.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="记录不存在")
    if user["role"] != "admin" and row["user_id"] != user["id"]:
        raise HTTPException(status_code=403, detail="无权查看他人记录")
    result = json.loads(row["result_json"] or "{}")
    html = result.get("dashboard_html", "")
    if not html:
        raise HTTPException(status_code=404, detail="本次运行没有看板")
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
