# -*- coding: utf-8 -*-
"""蝉妈妈数据源 API：状态查询、手动刷新、当前候选表。

- GET /api/chanmama/status：当前模式、是否已配置实时接口、缓存情况。
- POST /api/chanmama/refresh（管理员）：强制刷新实时数据；
  样例模式下返回样例候选表（不伪装成实时）。
- GET /api/chanmama/candidates：当前模式下的候选表（带来源标注）。
"""
import json
import time
from fastapi import APIRouter, Depends

from app import deps
from app.beauty_profile import BEAUTY_BRANCHES, BEAUTY_BRANCH_LEGACY, BEAUTY_ROOT, BEAUTY_ROOT_ID
from app.chanmama import client as cm
from app.chanmama.schema import preflight_run_estimate
from app.chanmama.taxonomy import DEFAULT_PRICE, product_taxonomy
from app.db.base import connect
from app.workflow.inputs import RunInput
from app.workflow.products import parse_candidates, public_dict

router = APIRouter()


@router.get("/chanmama/taxonomy")
def chanmama_taxonomy(user: dict = Depends(deps.require_password_changed)):
    """返回内置 1 -> 3 -> 29 美妆三级标准类目树及俗称/痛点词库（0 网络请求、0 积分）。"""
    branches_out = []
    total_leaves = 0
    form_cat_map = {
        "护肤品": "美妆护肤",
        "彩妆/香水": "彩妆香氛",
        "美妆工具/美容仪器": "美妆全类",
    }
    for branch_name, (official_id, leaves) in BEAUTY_BRANCHES.items():
        leaf_items = []
        for leaf in leaves:
            total_leaves += 1
            leaf_items.append({
                "name": leaf.name,
                "official_id": leaf.official_id,
                "aliases": list(leaf.aliases),
                "pain_points": list(leaf.pain_points),
                "crowd_scenes": list(leaf.crowd_scenes),
                "compliance_strict": bool(leaf.compliance_strict),
            })
        branches_out.append({
            "name": branch_name,
            "official_id": official_id,
            "legacy_category": BEAUTY_BRANCH_LEGACY.get(branch_name, "美妆全类"),
            "form_category": form_cat_map.get(branch_name, "美妆全类"),
            "leaf_count": len(leaf_items),
            "leaves": leaf_items,
        })
    return {
        "root": {"name": BEAUTY_ROOT, "official_id": BEAUTY_ROOT_ID},
        "total_leaves": total_leaves,
        "branches": branches_out,
    }


@router.get("/chanmama/pool")
def chanmama_local_pool(user: dict = Depends(deps.require_password_changed)):
    """读取本地真实历史缓存商品池供前端 0 积分二次筛洗（绝不发起外部联网请求，绝不混入测试样例）。"""
    conn = connect()
    try:
        pool = cm.read_product_pool(conn)
        raw_items = pool.get("payload") or []
        products_out = []
        if raw_items:
            try:
                parsed = parse_candidates(json.dumps(raw_items, ensure_ascii=False))
            except Exception:
                parsed = []
            for p in parsed:
                d = public_dict(p)
                branches, leaves, blocked = product_taxonomy(p)
                if blocked:
                    continue
                d["taxonomy_branches"] = sorted(branches)
                d["taxonomy_leaves"] = sorted(leaves)
                products_out.append(d)
        fetched_at = float(pool.get("fetched_at") or 0.0)
        fetched_str = time.strftime("%Y-%m-%d %H:%M", time.localtime(fetched_at)) if fetched_at > 0 else ""
        note = (
            f"本地商品池共沉淀 {len(products_out)} 件真实历史美妆商品（来自 {pool.get('batch_count', 0)} 批缓存，"
            f"最近抓取 {fetched_str}）· 在此筛选与带入条件全程 0 蝉妈妈积分。"
            if products_out
            else "当前本地商品池暂无真实历史缓存记录；完成一次实时选品拉取后，拉回的商品会自动沉淀到此处供 0 积分二次筛洗。"
        )
        return {
            "count": len(products_out),
            "batch_count": int(pool.get("batch_count") or 0),
            "fetched_at": fetched_at,
            "fetched_at_text": fetched_str,
            "note": note,
            "products": products_out,
        }
    finally:
        conn.close()


def _status_payload(conn) -> dict:
    mode = cm.get_mode(conn)
    configured = False
    key_source = ""
    key_masked = ""
    try:
        cfg = cm._live_config(conn)
        configured = True
        key_source = cfg.get("key_source", "")
        key_masked = cm.stored_key_masked(conn) or "（环境变量，未落库）"
    except Exception:
        configured = False
    row = conn.execute(
        "SELECT cache_key, fetched_at, expires_at FROM chanmama_cache"
        " ORDER BY fetched_at DESC LIMIT 1"
    ).fetchone()
    last_call = conn.execute(
        "SELECT endpoint, status, duration_ms, error, created_at FROM chanmama_calls"
        " ORDER BY id DESC LIMIT 1"
    ).fetchone()
    # 实时模式下载入剩余积分：员工点「生成内容」前就能看到够不够，不用等失败。
    credits = None
    if mode == "chanmama" and configured:
        credits = cm.credit_snapshot(conn)
    # 最近一轮积分台账：展示「本轮/最近一轮实耗」，并给前端做低余额提示
    credit_ledger = None
    try:
        last = conn.execute(
            "SELECT run_id FROM credits_log WHERE run_id IS NOT NULL"
            " ORDER BY id DESC LIMIT 1"
        ).fetchone()
        if last:
            summary = cm.ledger_summary(conn, last["run_id"])
            credit_ledger = {**summary, "run_id": last["run_id"]}
    except Exception:
        credit_ledger = None
    preflight = preflight_run_estimate(
        conn,
        basic_info_limit=cm.basic_info_limit(conn),
        video_detail_limit=cm._int_setting(conn, "chanmama_video_detail_limit", 2),
        enable_repro=(cm._setting(conn, "enable_trend_and_author_check", "0") == "1"),
        remaining_credits=(credits.get("total") if isinstance(credits, dict) else None),
    )
    return {
        "mode": mode,
        "live_configured": configured,
        "credits": credits,
        "credit_ledger": credit_ledger,
        "preflight": preflight,
        "low_credit_threshold": cm.low_credit_threshold(conn),
        "key_source": key_source,
        "key_masked": key_masked,
        "min_commission": cm._setting(conn, "chanmama_min_commission", "15"),
        "guard": {
            "cache_ttl_min": cm.cache_ttl_minutes(conn),
            "ttl_presets": list(cm.TTL_PRESETS),
            "video_limit": cm._int_setting(conn, "chanmama_video_limit", 3),
            "video_detail_limit": cm._int_setting(conn, "chanmama_video_detail_limit", 2),
            "basic_info_limit": cm.basic_info_limit(conn),
            "low_credit_threshold": cm.low_credit_threshold(conn),
            "run_budget_max": cm.run_budget_max(conn),
            "price_default_mode": cm.price_default_mode(conn),
            "price_defaults": dict(DEFAULT_PRICE),
        },
        "cache": (
            {
                "fetched_at": row["fetched_at"],
                "expires_in_min": max(0, int((row["expires_at"] - time.time()) // 60)),
            }
            if row
            else None
        ),
        "last_call": dict(last_call) if last_call else None,
        "note": (
            "实时接口未接通：请管理员录入 API Key" if mode == "chanmama" and not configured
            else (
                "样例模式：本地真实快照样例（非实时），禁止冒充实时结果" if mode == "sample"
                else (
                    "缓存回放模式：用本机历史真实数据重放流程，不联网、不计积分、非实时"
                    if mode == "replay"
                    else "实时接口已配置（每次运行重新拉数）"
                )
            )
        ),
    }


@router.get("/chanmama/status")
def chanmama_status(user: dict = Depends(deps.require_password_changed)):
    conn = connect()
    try:
        with cm.user_key_context(user.get("id")):
            payload = _status_payload(conn)
        # 员工可见“是否已配置/当前模式/缓存”，但不暴露任何 Key 相关字段（含掩码）
        if user["role"] != "admin":
            for key in ("key_masked", "key_source", "last_call", "credit_ledger", "guard", "min_commission", "preflight"):
                payload.pop(key, None)
        return payload
    finally:
        conn.close()


@router.get("/chanmama/preflight")
def chanmama_preflight(
    dual_category: bool = False,
    enable_repro: bool = False,
    user: dict = Depends(deps.require_password_changed),
):
    """离线算账：按当前省积分配置与历史 credits_log 校准值估算本轮保守积分上限（0 网络请求）。"""
    conn = connect()
    try:
        with cm.user_key_context(user.get("id")):
            credits = cm.credit_snapshot(conn, ttl=300, force=False) if cm.get_mode(conn) == "chanmama" else None
            return preflight_run_estimate(
                conn,
                dual_category=dual_category,
                basic_info_limit=cm.basic_info_limit(conn),
                video_detail_limit=cm._int_setting(conn, "chanmama_video_detail_limit", 2),
                enable_repro=enable_repro or (cm._setting(conn, "enable_trend_and_author_check", "0") == "1"),
                remaining_credits=(credits.get("total") if isinstance(credits, dict) else None),
            )
    finally:
        conn.close()


@router.get("/chanmama/candidates")
def chanmama_candidates(user: dict = Depends(deps.require_password_changed)):
    conn = connect()
    try:
        with cm.user_key_context(user.get("id")):
            mode = cm.get_mode(conn)
            inp = RunInput()
            result = cm.resolve_candidates(mode, inp, conn)
        return {
            "source": result.source,
            "from_cache": result.from_cache,
            "note": result.note,
            "products": [
                public_dict(p)
                for p in result.products
            ],
        }
    finally:
        conn.close()


@router.post("/chanmama/config")
def chanmama_config(
    body: dict,
    user: dict = Depends(deps.require_admin),
):
    """录入蝉妈妈实时接口配置（管理员）。

    Key 加密存入 api_keys 表 provider='chanmama' 的专用行（永不激活为模型），
    接口地址存入 settings。两者缺一不可，未配齐时实时模式仍报未接通。

    body:
    - base_url?: 只传才更新
    - api_key?:  有值即覆盖旧 Key（换账号/换会员）；不传或空串 = 不改
    - clear_key: true = 显式清空已存的 Key（换人、Key 泄露作废时用）

    注意：前端「连接测试」走 /chanmama/test，只读数据库里的 Key，不读输入框。
    所以填了新 Key 必须先调本接口保存，否则测到的仍是旧 Key。
    """
    from app.security import encrypt_secret

    conn = connect()
    try:
        base_url = (body.get("base_url") or "").strip()
        api_key = cm.normalize_api_key(body.get("api_key"))
        clear_key = bool(body.get("clear_key"))
        if base_url:
            conn.execute(
                "INSERT INTO settings (key, value) VALUES ('chanmama_base_url', ?)"
                " ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (base_url,),
            )
        row = conn.execute(
            "SELECT id FROM api_keys WHERE provider = 'chanmama' ORDER BY id DESC LIMIT 1"
        ).fetchone()
        action = ""
        if clear_key:
            if row:
                conn.execute(
                    "UPDATE api_keys SET key_encrypted = '' WHERE id = ?", (row["id"],)
                )
            action = "clear"
        elif api_key:
            enc = encrypt_secret(api_key)
            if row:
                conn.execute(
                    "UPDATE api_keys SET key_encrypted = ? WHERE id = ?",
                    (enc, row["id"]),
                )
            else:
                conn.execute(
                    "INSERT INTO api_keys (label, provider, base_url, model, key_encrypted, is_active)"
                    " VALUES ('Chanmama 实时接口', 'chanmama', '', '', ?, 0)",
                    (enc,),
                )
            action = "set"
        conn.commit()
        if action:
            # 换 Key/清 Key 立即作废旧能力快照，旧账号权限不得串用。
            conn.execute("DELETE FROM settings WHERE key LIKE 'chanmama_permission_snapshot_%'")
            conn.commit()
            # 之前这里不记审计，导致「填了新 Key 却还在用旧 Key」无法从日志定位
            conn.execute(
                "INSERT INTO audit_log (user_id, action, detail) VALUES (?, ?, ?)",
                (
                    user["id"],
                    "chanmama_key_" + action,
                    "蝉妈妈 Key 已" + ("清除" if action == "clear" else "更新"),
                ),
            )
            conn.commit()
        try:
            cm._live_config(conn)
            configured = True
        except Exception:
            configured = False
        return {"ok": True, "live_configured": configured, "key_action": action}
    finally:
        conn.close()


@router.post("/chanmama/test")
def chanmama_test(user: dict = Depends(deps.require_admin)):
    """管理员连接测试：只返回权限摘要与掩码来源，绝不返回 Key 明文。"""
    conn = connect()
    try:
        return cm.permission_check(conn)
    finally:
        conn.close()


@router.post("/chanmama/refresh")
def chanmama_refresh(
    body: dict | None = None,
    user: dict = Depends(deps.require_admin),
):
    conn = connect()
    try:
        mode = cm.get_mode(conn)
        inp = RunInput(**(body or {}).get("inputs", {})) if body else RunInput()
        result = cm.resolve_candidates(mode, inp, conn, force_refresh=True)
        return {
            "source": result.source,
            "from_cache": result.from_cache,
            "note": result.note,
            "count": len(result.products),
        }
    finally:
        conn.close()
