# -*- coding: utf-8 -*-
"""工作流运行 API：发起一轮全链路（后台任务），前端轮询查状态；
对话提需求 → 自动提取运行参数（双入口之一）。

省积分护栏：
- POST /runs 在实时模式发起前检查余额，低于阈值返回 409，前端二次确认后
  带 allow_low_credit=1 重发；
- POST /runs/{id}/retry 优先复用该轮 run_pulls（已取数快照），
  从大模型步骤续跑，绝不二次调用蝉妈妈扣分。
"""
import json
from contextlib import closing

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app import deps
from app.chanmama import client as cm
from app.db.base import connect
from app.llm.client import FailoverError
from app.workflow import confirmation
from app.workflow.chat import ChatRequestIn, run_advisor_chat
from app.workflow.inputs import RunInput
from app.workflow.parse_request import parse_request
from app.workflow.partial_edit import PartialEditIn, run_partial_edit
from app.workflow.persona import PersonaIn, load_user_persona, save_user_persona
from app.workflow.run import load_pull_snapshot, start_confirmed_run, start_run

router = APIRouter()


def _guard_low_credit(body: RunInput, user_id: int | None = None) -> None:
    """实时模式、未复用缓存时：余额低于阈值 → 409（不计费，只是提示）。"""
    if str(getattr(body, "reuse_cache", "") or "") == "1":
        return
    conn = connect()
    try:
        with cm.user_key_context(user_id):
            if cm.get_mode(conn) != "chanmama":
                return
            threshold = cm.low_credit_threshold(conn)
            snap = cm.credit_snapshot(conn, ttl=30)
            if not snap or snap.get("total") is None:
                return
            total = float(snap["total"])
            if total < threshold and str(getattr(body, "allow_low_credit", "") or "") != "1":
                raise HTTPException(
                    status_code=409,
                    detail=(
                        f"蝉妈妈剩余积分约 {total:g} 分，低于安全阈值 {threshold:g} 分。"
                        "继续实时取数可能中途失败并浪费积分。建议先勾选「复用本地缓存数据」"
                        "或切到测试样例模式；确需继续请二次确认。"
                    ),
                )
    finally:
        conn.close()


@router.post("/runs")
def create_run(
    body: RunInput,
    user: dict = Depends(deps.require_password_changed),
):
    if body.selection_mode == confirmation.TWO_STAGE and body.query_scope != "selection":
        raise deps.api_error(422, "INVALID_SELECTION_SCOPE", "两阶段模式仅支持选品任务")
    if body.parent_run_id is not None:
        with closing(connect()) as conn:
            parent = conn.execute("SELECT 1 FROM runs WHERE id=? AND user_id=?", (body.parent_run_id, user["id"])).fetchone()
        if not parent:
            raise deps.api_error(404, "PARENT_RUN_NOT_FOUND", "上一轮选品不存在或不属于当前用户")
    _guard_low_credit(body, user_id=user["id"])
    run_id = start_run(user["id"], body)
    return {"run_id": run_id, "status": "running", "resumed": False}


def _owned_run(conn, run_id: int, user: dict):
    row = conn.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="记录不存在")
    if user["role"] != "admin" and row["user_id"] != user["id"]:
        raise HTTPException(status_code=403, detail="无权操作他人记录")
    return row


@router.post("/runs/{run_id}/partial-edit")
async def partial_edit(
    run_id: int,
    body: PartialEditIn,
    user: dict = Depends(deps.require_password_changed),
    conn=Depends(deps.get_db),
):
    return await run_partial_edit(conn, run_id, user, body)


class ConfirmSelectionIn(BaseModel):
    candidate_id: str = Field(min_length=1, max_length=128)
    verified_fields: dict[str, object] = Field(default_factory=dict)


@router.post("/runs/{run_id}/confirm-selection", status_code=202)
def confirm_selection(
    run_id: int,
    body: ConfirmSelectionIn,
    user: dict = Depends(deps.require_password_changed),
):
    try:
        inputs, checkpoint = confirmation.claim_confirmation(
            run_id, user["id"], body.candidate_id, body.verified_fields,
        )
    except confirmation.ConfirmationError as exc:
        raise deps.api_error(exc.status, exc.code, str(exc)) from exc
    try:
        start_confirmed_run(run_id, user["id"], inputs, checkpoint)
    except Exception as exc:
        raise deps.api_error(503, "RUN_DISPATCH_FAILED", "生成任务未能启动") from exc
    return {"run_id": run_id, "status": "running", "resumed": True}


@router.post("/runs/{run_id}/retry")
def retry_run(
    run_id: int,
    body: dict | None = None,
    user: dict = Depends(deps.require_password_changed),
):
    """一键重试：有已取数快照就断点续跑（0 积分），没有才重新取数。"""
    conn = connect()
    try:
        row = _owned_run(conn, run_id, user)
        try:
            inputs = json.loads(row["inputs_json"] or "{}")
        except Exception:
            inputs = {}
        if inputs.get("selection_mode") == confirmation.TWO_STAGE:
            raise deps.api_error(409, "TWO_STAGE_RETRY_DISABLED", "两阶段任务不能使用通用重试")
        pull = load_pull_snapshot(conn, run_id)
        allowed = set(RunInput.model_fields)
        inp = RunInput(**{k: v for k, v in inputs.items() if k in allowed})
    finally:
        conn.close()
    if body and body.get("allow_low_credit") in ("1", 1, True):
        inp.allow_low_credit = "1"
    if pull is None:
        # 没有快照：只能重新取数，仍要过余额闸
        _guard_low_credit(inp, user_id=user["id"])
    new_id = start_run(user["id"], inp, resume_from=run_id if pull else None)
    return {
        "run_id": new_id,
        "status": "running",
        "resumed": pull is not None,
        "source_run": run_id,
        "note": (
            f"已复用第 {run_id} 轮取数快照，从大模型步骤继续，本轮 0 蝉妈妈积分"
            if pull else
            "该轮没有已取数快照，将重新取数（可能消耗积分）"
        ),
    }


class ParseRequestIn(BaseModel):
    text: str = Field(min_length=2, max_length=2000)


@router.post("/parse-request")
async def parse_request_endpoint(
    body: ParseRequestIn,
    user: dict = Depends(deps.require_password_changed),
):
    try:
        return await parse_request(body.text, user_id=user["id"])
    except FailoverError as exc:
        raise deps.api_error(503, "MODEL_FAILOVER_FAILED", str(exc)) from exc


@router.post("/chat")
async def advisor_chat_endpoint(
    body: ChatRequestIn,
    user: dict = Depends(deps.require_password_changed),
):
    """Step 2.5A：无状态美妆带货选品顾问多轮对话（最近 10 轮截断、三档意图、0 蝉妈妈积分）。"""
    return await run_advisor_chat(body, user_id=user["id"])


@router.get("/persona")
def get_persona_endpoint(
    user: dict = Depends(deps.require_password_changed),
    conn=Depends(deps.get_db),
):
    """读取当前达人账号专属人设声纹记忆（0 积分）。"""
    return load_user_persona(conn, user["id"])


@router.put("/persona")
def update_persona_endpoint(
    body: PersonaIn,
    user: dict = Depends(deps.require_password_changed),
    conn=Depends(deps.get_db),
):
    """保存当前达人账号专属人设声纹记忆（0 积分）。"""
    return save_user_persona(conn, user["id"], body)
