# -*- coding: utf-8 -*-
"""工作流编排器：顺序执行 + 三模板并行 + 价格修正 + 校验门禁。

链路（与 YAML 一致）：
自动选品 → 选品分析 → 爆款拆解 → 重写脚本 → 违规词初筛（代码）
→ 去违规词 → 拍摄提示 → 三模板并行 → 最终汇总 → 价格修正 → 校验
→（步骤 ④：看板渲染）→ 入库。

每步记耗时与 Token（runs / run_steps 表）。失败即停，不重跑整链。
校验不通过时状态为 validation_failed，看板不生成，问题逐条返回。
"""
import asyncio
import json
import logging
import sqlite3
import threading
import time

from contextlib import closing
from dataclasses import replace
from types import SimpleNamespace

from app.chanmama import product_details
from app.chanmama import videos as cm_videos
from app.config import settings
from app.db.base import connect
from app.industry_profiles import get_profile, use_profile
from app.llm import client as llm_client
from app.security import decrypt_secret
from app.workflow import aggregate as agg
from app.workflow import confirmation
from app.workflow.admission import (
    AdmissionBlocked,
    block_message,
    evaluate_admission,
    format_admission_facts,
)
from app.workflow.banned_words import load_patterns
from app.workflow.inputs import RunInput
from app.workflow.products import (
    CandidateError,
    Product,
    parse_candidates as parse_product_candidates,
    public_dict as product_public,
    merge_product_facts,
)
from app.workflow.repair import repair_prices
from app.workflow import rules as biz_rules
from app.workflow import qualification
from app.workflow import sanitize as compliance_sanitize
from app.workflow import surfaces as compliance_surfaces
from app.workflow import variants as script_variants
from app.workflow.steps import analyze as step_analyze
from app.workflow.steps import breakdown as step_breakdown
from app.workflow.steps import compliance as step_compliance
from app.workflow.steps import script as step_script
from app.workflow.steps import select as step_select
from app.workflow.steps import shooting as step_shooting
from app.workflow.steps import templates as step_templates
from app.workflow.validate import validate_run

TASKS: dict[int, threading.Thread] = {}
_TASKS_LOCK = threading.Lock()
RUN_PROGRESS_STEPS = (
    "auto_select", "video_benchmark", "analyze", "breakdown", "rewrite_script",
    "risk_screen", "compliance", "templates", "shooting", "aggregate",
)


def get_setting(conn: sqlite3.Connection, key: str, default: str = "") -> str:
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else default


def get_model_lock(conn: sqlite3.Connection) -> tuple[bool, int | None]:
    values = dict(conn.execute(
        "SELECT key, value FROM settings WHERE key IN ('model_lock_enabled', 'locked_model_config_id')"
    ).fetchall())
    configured_id = values.get("locked_model_config_id", "")
    try:
        config_id = int(configured_id)
    except ValueError:
        config_id = None
    return values.get("model_lock_enabled") == "1", config_id


def get_lockable_model(conn: sqlite3.Connection, config_id: int | None):
    return conn.execute(
        "SELECT * FROM api_keys WHERE id = ? AND provider <> 'chanmama'"
        " AND trim(model) <> '' AND (provider = 'mock' OR key_encrypted <> '')",
        (config_id,),
    ).fetchone()


def get_active_llm_config(conn: sqlite3.Connection) -> llm_client.LLMConfig:
    locked, config_id = get_model_lock(conn)
    if locked:
        row = get_lockable_model(conn, config_id)
        if not row:
            raise llm_client.LLMError("全局锁定的模型不可用，请管理员检查模型配置")
    else:
        row = conn.execute(
            "SELECT * FROM api_keys WHERE is_active = 1 AND provider <> 'chanmama' ORDER BY id LIMIT 1"
        ).fetchone()
        if not row:
            raise llm_client.LLMError("未配置模型：请管理员在后台录入 API Key 并激活一个模型配置")
    return _llm_config_from_row(row)


def get_failover_settings(conn):
    values = dict(conn.execute("SELECT key,value FROM settings WHERE key IN "
                               "('failover_enabled','failover_model_config_ids')").fetchall())
    try:
        ids = json.loads(values.get("failover_model_config_ids", "[]"))
        ids = tuple(dict.fromkeys(x for x in ids if type(x) is int and x > 0)) if isinstance(ids, list) else ()
    except ValueError:
        ids = ()
    return values.get("failover_enabled") == "1", ids


def get_model_chain(conn):
    # Read both settings and model rows from a single SQLite snapshot.
    conn.execute("BEGIN")
    try:
        primary = get_active_llm_config(conn)
        enabled, ids = get_failover_settings(conn)
        backups = []
        skip_reasons = []
        locked, _ = get_model_lock(conn)
        if enabled and not locked and primary.provider != "mock":
            for config_id in ids:
                if config_id == primary.config_id:
                    continue
                row = conn.execute(
                    "SELECT * FROM api_keys WHERE id = ? AND provider <> 'chanmama'",
                    (config_id,),
                ).fetchone()
                if not row:
                    skip_reasons.append({"model_config_id": config_id, "reason": "MODEL_DISABLED_OR_MISSING"})
                    continue
                if not row["is_active"]:
                    skip_reasons.append({"model_config_id": config_id, "reason": "MODEL_DISABLED"})
                    continue
                if row["provider"] != "mock" and not row["key_encrypted"]:
                    skip_reasons.append({"model_config_id": config_id, "reason": "API_KEY_MISSING"})
                    continue
                try:
                    backups.append(_llm_config_from_row(row))
                except llm_client.LLMError:
                    skip_reasons.append({"model_config_id": config_id, "reason": "API_KEY_INVALID"})
        elif enabled and locked:
            skip_reasons.append({"model_config_id": None, "reason": "GLOBAL_MODEL_LOCKED"})
        chain = (primary, *backups)
        chain[0].failover_setup_reasons = skip_reasons
        return chain
    finally:
        conn.rollback()


def _llm_config_from_row(row):
    try:
        api_key = decrypt_secret(row["key_encrypted"]) if row["key_encrypted"] else ""
    except Exception as exc:
        raise llm_client.LLMError("模型配置密钥无法解密，请重新录入") from exc
    if row["provider"] != "mock" and not api_key:
        raise llm_client.LLMError(
            f"模型配置“{row['label']}”没有录入 API Key，请管理员在后台录入"
        )
    return llm_client.LLMConfig(
        provider=row["provider"],
        base_url=row["base_url"],
        model=row["model"],
        api_key=api_key,
        timeout_s=float(row["timeout_s"] or 180),
        max_retries=int(row["max_retries"] if row["max_retries"] is not None else 2),
        config_id=row["id"],
        teleai_compat=llm_client.is_teleai_base_url(row["base_url"]),
    )


def _record_step(
    conn: sqlite3.Connection,
    run_id: int,
    step: str,
    status: str,
    duration_ms: int,
    tokens: int,
    error: str = "",
    model_calls=(),
) -> None:
    conn.execute(
        "INSERT INTO run_steps (run_id, step, status, duration_ms, tokens, error, model_calls_json)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        (run_id, step, status, duration_ms, tokens, error, json.dumps(model_calls, ensure_ascii=False)),
    )
    conn.commit()


def _update_run(conn: sqlite3.Connection, run_id: int, **fields) -> None:
    sets = ", ".join(f"{k} = ?" for k in fields)
    conn.execute(f"UPDATE runs SET {sets} WHERE id = ?", (*fields.values(), run_id))
    conn.commit()


def _setting_str(conn: sqlite3.Connection, key: str, default: str) -> str:
    try:
        row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        return str(row[0]).strip() if row and str(row[0] or "").strip() else default
    except Exception:
        return default


def _maybe_embed_image(conn: sqlite3.Connection, product) -> None:
    """主图内嵌开关（settings.chanmama_embed_images=1 时启用，默认关）。

    看板承诺「离线单文件」，但主图默认是蝉妈妈 CDN 外链——断网、换电脑、
    防盗链都会空白。开启后把主图下载为 base64 data URI 写回 main_image；
    任何失败都保持外链不动，绝不影响整轮生成。主推和备选都处理：
    只要基础信息补拉过（回填了 main_image），就一并内嵌，否则备选卡片
    在浏览器里会因防盗链显示空白。
    """
    url = str(getattr(product, "main_image", "") or "")
    if not url or url.startswith("data:"):
        return
    if _setting_str(conn, "chanmama_embed_images", "0") != "1":
        return
    embedded = _download_image_uri(url, product_image=True)
    if embedded:
        product.main_image = embedded


def _download_image_uri(url: str, *, product_image: bool = False) -> str:
    """图片拉取失败时有限重试；商品主图另试来源站 Referer。"""
    import base64
    from urllib.parse import urlsplit

    import httpx

    try:
        parts = urlsplit(url)
    except ValueError:
        return ""
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return ""
    referers = ("", "https://www.chanmama.com/", f"{parts.scheme}://{parts.netloc}/") if product_image else ("",)
    for referer in dict.fromkeys(referers):
        try:
            resp = httpx.get(url, timeout=5.0 if product_image else 10.0, follow_redirects=True,
                             headers={"User-Agent": "Mozilla/5.0", "Referer": referer})
            resp.raise_for_status()
            ctype = (resp.headers.get("content-type") or "image/jpeg").split(";")[0].strip().lower()
            if 0 < len(resp.content) <= 800 * 1024 and ctype.startswith("image/"):
                return f"data:{ctype};base64," + base64.b64encode(resp.content).decode("ascii")
        except (httpx.HTTPError, ValueError, RuntimeError):
            continue
    return ""


def _default_video_cover_uri(conn: sqlite3.Connection) -> str:
    """统一默认视频封面（settings.chanmama_default_video_cover）。

    值可以是本地图片文件路径，也可以是 http(s) 图片链接；转成 base64
    data URI 内嵌进看板，保证「离线单文件」承诺。读取失败返回空串，
    绝不影响整轮生成。
    """
    value = _setting_str(conn, "chanmama_default_video_cover", "").strip()
    if not value:
        return ""
    try:
        import base64
        from pathlib import Path

        if value.lower().startswith(("http://", "https://")):
            return _download_image_uri(value)
        p = Path(value).expanduser()
        if not p.is_file():
            return ""
        data = p.read_bytes()
        if not data or len(data) > 800 * 1024:
            return ""
        ctype = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png",
                 ".webp": "image/webp", ".gif": "image/gif"}.get(p.suffix.lower(), "image/jpeg")
        return "data:%s;base64,%s" % (ctype, base64.b64encode(data).decode("ascii"))
    except Exception:
        return ""


def _apply_video_covers(conn: sqlite3.Connection, videos: list) -> None:
    """视频封面兜底（2026-12 实测口径）：

    带货视频榜列表接口不返回封面；封面只在上限 2 条的
    video_detail_info 详情里带回（cdn-images 外链）。剩余样本
    （第 3 条起）套后台设置的统一默认封面，避免看板成片空白。
    幂等：已有封面的不动，断点续跑重复调用无副作用。
    """
    if not videos:
        return
    embed_on = _setting_str(conn, "chanmama_embed_images", "0") == "1"
    default_uri = ""
    for v in videos:
        if not isinstance(v, dict):
            continue
        cover = str(v.get("cover") or "").strip()
        if cover.startswith("//"):
            cover = "https:" + cover
        if cover and embed_on and cover.startswith(("http://", "https://")):
            # 与主图同口径内嵌：外链封面断网/防盗链时会空白
            uri = _download_image_uri(cover)
            if uri:
                cover = uri
        if not cover:
            if not default_uri:
                default_uri = _default_video_cover_uri(conn)
            if default_uri:
                cover = default_uri
                v["cover_source"] = "统一默认封面"
        if cover:
            v["cover"] = cover


# ---------------------------------------------------------------- 断点续跑
def save_pull_snapshot(conn: sqlite3.Connection, run_id: int, mode: str,
                       products: list, video_result, basic_map: dict | None = None) -> None:
    """把本轮已取到的商品/视频/基础信息 JSON 落到 run_pulls。

    只要蝉妈妈取数成功就写一次；后续大模型或规则校验失败时，
    「一键重试」可直接复用，绝不二次调用蝉妈妈扣分。
    """
    from dataclasses import asdict

    try:
        video_payload = {
            "videos": list(video_result.videos or []),
            "source": video_result.source,
            "note": video_result.note,
            "evidence": video_result.evidence,
            "method": video_result.method,
            "stat_window": video_result.stat_window,
            "from_cache": bool(video_result.from_cache),
        } if video_result is not None else {}
        conn.execute(
            "INSERT INTO run_pulls (run_id, mode, products_json, video_json, basic_json)"
            " VALUES (?, ?, ?, ?, ?)"
            " ON CONFLICT(run_id) DO UPDATE SET mode=excluded.mode,"
            " products_json=excluded.products_json, video_json=excluded.video_json,"
            " basic_json=excluded.basic_json",
            (
                run_id,
                mode,
                json.dumps([asdict(p) for p in products], ensure_ascii=False),
                json.dumps(video_payload, ensure_ascii=False),
                json.dumps(basic_map or {}, ensure_ascii=False),
            ),
        )
        conn.commit()
    except Exception:
        # 快照失败不能拖垮主流程（老库缺表也能继续跑）
        pass


def load_pull_snapshot(conn: sqlite3.Connection, run_id: int) -> dict | None:
    try:
        row = conn.execute("SELECT * FROM run_pulls WHERE run_id = ?", (run_id,)).fetchone()
    except Exception:
        return None
    if not row:
        return None
    try:
        products = json.loads(row["products_json"] or "[]")
        video = json.loads(row["video_json"] or "{}")
        basic = json.loads(row["basic_json"] or "{}")
    except Exception:
        return None
    if not products:
        return None
    return {
        "run_id": row["run_id"],
        "mode": row["mode"],
        "products": products,
        "video": video if isinstance(video, dict) else {},
        "basic": basic if isinstance(basic, dict) else {},
        "created_at": row["created_at"],
    }


def _basic_for_product(conn, pull, promotion_id, *, allow_live):
    from app.chanmama import client as cm

    snapshots = pull.get("basic") if isinstance(pull, dict) else None
    saved = snapshots.get(promotion_id) if isinstance(snapshots, dict) else None
    if isinstance(saved, dict) and saved:
        return saved
    try:
        return cm.fetch_basic_info(promotion_id, conn, allow_live=allow_live)
    except Exception as exc:
        logging.getLogger(__name__).warning("product_basic_info: %s", type(exc).__name__)
        return {}


def _video_result_from_pull(pull: dict):
    from app.chanmama.videos import VideoBenchmarkResult, build_method_clues, filter_beauty_videos, format_evidence

    v = pull.get("video") or {}
    videos = filter_beauty_videos(v.get("videos") or [])
    note = str(v.get("note") or "") if videos else "本轮快照无有效视频样本，仅提供共性方法。"
    window = str(v.get("stat_window") or "")
    return VideoBenchmarkResult(
        videos=videos,
        source=str(v.get("source") or "chanmama_resume") if videos else "unavailable",
        from_cache=True,
        note=note,
        evidence=format_evidence(videos, note, window),
        stat_window=window,
        method=build_method_clues(videos),
    )


def _credit_summary(conn: sqlite3.Connection, run_id: int) -> dict:
    from app.chanmama import client as cm

    try:
        return cm.ledger_summary(conn, run_id)
    except Exception:
        return {"spent": None, "remaining_after": None,
                "remaining_before": None, "calls": 0}


def _screen_candidates(conn, inp, mode, rank_ctx, pull, resume_from, reuse_cache, replay_no_spend):
    from app.chanmama import client as cm
    from app.workflow import selection_plan as plan_select
    from app.chanmama import taxonomy
    from app.workflow.inputs import CATEGORY_FIELDS, input_values, resolve_selection_conditions
    from app.chanmama.rankings import detect_period

    def numeric_setting(key, default):
        try:
            return float(get_setting(conn, key, str(default)))
        except (TypeError, ValueError):
            return default

    explicit_conditions = input_values(inp)
    reset_slots = set(inp.reset_selection_slots)
    defaults = {"min_sales": numeric_setting("chanmama_min_sales_amount", qualification.DEFAULT_MIN_SALES),
                "min_commission": numeric_setting("chanmama_min_commission", qualification.DEFAULT_MIN_COMMISSION)}
    if "min_volume" in explicit_conditions and "min_sales" not in explicit_conditions:
        defaults.pop("min_sales")
    conditions = resolve_selection_conditions(explicit_conditions, system_defaults=defaults,
                                              reset_slots=reset_slots, reset_all=inp.reset_selection_all)
    if conditions["category"]["source"] == "meeting_baseline":
        category_updates = {k: RunInput.model_fields[k].get_default(call_default_factory=True) for k in CATEGORY_FIELDS}
        category_updates.update(category=conditions["category"]["value"], category_explicit="1", selection_criteria="")
        inp = inp.model_copy(update=category_updates)
    if conditions["sales_period"]["source"] == "meeting_baseline":
        rank_ctx["period"] = detect_period(conditions["sales_period"]["value"]) or rank_ctx["period"]
    fetch_error = None
    try:
        if pull is not None:
            candidates = parse_product_candidates(json.dumps(pull["products"], ensure_ascii=False), inp.reference_brand)
            source = cm.ChanmamaResult(
                products=candidates, source="chanmama_resume", from_cache=True, fetched_at=time.time(),
                note=(f"断点续跑：复用第 {resume_from} 轮已取数快照（{pull['created_at']}），"
                      "从大模型步骤继续；本轮未调用蝉妈妈、0 积分"),
            )
        else:
            source = cm.resolve_candidates(mode, inp, conn, rank=rank_ctx["product_rank"],
                                           period=rank_ctx["period"], reuse_cache=reuse_cache)
    except (cm.CandidateFilterError, cm.LocalPoolEmptyError) as exc:
        fetch_error = str(exc)
        source = cm.ChanmamaResult(products=[], source="local_pool_empty", from_cache=True, note=fetch_error)

    def combined_pool(result):
        products = list(result.products)
        seen = {p.promotion_id or p.full_name for p in products}
        for p in getattr(result, "flex_products", None) or []:
            key = p.promotion_id or p.full_name
            if key not in seen:
                products.append(p)
                seen.add(key)
        return products

    pool = combined_pool(source)
    official_trend = (inp.query_scope == "trend" and rank_ctx["product_rank"] == "sales"
                      and any(p.stat_period and (p.search_commission_status == "independent" or "官方商品热销榜" in p.source_note) for p in pool))
    if official_trend:
        pool = [p for p in pool if p.stat_period == (rank_ctx["period"] or "week")
                and (p.search_commission_status == "independent" or "官方商品热销榜" in p.source_note)
                and qualification.compliance_category(p) is None]
        if pool:
            decision = plan_select.PlanDecision("OFFICIAL_RANK", source.note, products=pool, pool_size=len(pool))
            return source, decision, pool, {}, {}, str(inp.audience_stage or "newbie")
    category_scope = taxonomy.selection_for(inp) if get_profile().name == "beauty" else None
    stage = str(inp.audience_stage or "newbie")
    if stage not in qualification.STAGE_LABELS:
        stage = "newbie"

    values = {key: item["value"] for key, item in conditions.items()}
    demo = mode == "sample"
    period = rank_ctx["period"] or "week"
    metric = "volume" if values["min_volume"] is not None else "amount"
    threshold = values["min_volume"] if metric == "volume" else values["min_sales"]
    other_threshold = values["min_sales"] if metric == "volume" else None

    def decide(products, prefix="", scope=category_scope, cross_level=False):
        gates = {p.full_name: gate for p, gate in biz_rules.rank_candidates(products)}
        outcome = plan_select.select_plan(
            products, gates, threshold, values["min_commission"], stage, prefix=prefix,
            price_range=values["price_range"], category=None if cross_level else values["category"],
            efficacy=values["efficacy"], category_scope=scope, period=period, metric=metric,
            commission_source=conditions["min_commission"]["source"], demo=demo,
            cross_level=cross_level, allow_cross_period=bool(prefix), min_other_sales=other_threshold,
            allow_pending_commission=inp.selection_mode == confirmation.TWO_STAGE,
        )
        return outcome, gates

    decision, gates = decide(pool)
    attempts = [decision]
    if decision.exhausted and mode in ("chanmama", "replay"):
        cached = cm.resolve_plan_c(inp, conn, allow_live=False)
        cached_pool = cached.products
        scopes = [(category_scope, False)]
        if category_scope and (category_scope.leaves or category_scope.keywords):
            scopes.append((taxonomy.BeautySelection(category_scope.branches), True))
        if category_scope and (category_scope.branches or category_scope.leaves or category_scope.keywords):
            scopes.append((taxonomy.BeautySelection(), True))
        for scope, cross_level in scopes:
            c_decision, c_gates = decide(cached_pool, "C", scope, cross_level)
            attempts.append(c_decision)
            if not c_decision.exhausted:
                decision, gates, pool = c_decision, c_gates, cached_pool
                source = cm.ChanmamaResult(products=pool, source="plan_c_cache", from_cache=True,
                                           fetched_at=cached.fetched_at, note=decision.notice)
                break
    plan_select.finalize_diagnostics(decision, attempts)
    if not decision.exhausted and inp.selection_mode != confirmation.TWO_STAGE and inp.query_scope != "trend":
        manual_candidates = [product_public(p) for p in decision.products if p.selection_status in {"reference", "pending_verification"}]
        decision.products = [p for p in decision.products if p.selection_status not in {"reference", "pending_verification"}]
        decision.extra["pending_candidates"] = manual_candidates
        if manual_candidates and not decision.products:
            decision.extra["suggestions"].append("有待核验候选或缓存参考；请使用两阶段定品，不自动生成主推。")
            decision.exhausted = True
    if decision.exhausted:
        decision.extra["effective_conditions"] = conditions
        raise qualification.NoQualifiedProduct(fetch_error or decision.notice, detail=decision.as_dict())
    return source, decision, pool, gates, conditions, stage


def _original_price_ok(product, conditions):
    band = conditions.get("price_range", {}).get("value")
    if not band:
        return True
    price = qualification.actual_price(product)
    if price is None:
        return True  # ordinary, explicitly pending facts remain for manual review
    if band.get("kind") == "single" and any("容差放宽" in s for s in product.selection_reasons):
        t = min(0.15, settings.selection_plan_b_price_tolerance)
        return round(band["target"] * (1-t), 10) <= price <= round(band["target"] * (1+t), 10)
    return band["min"] <= price <= band["max"]


async def execute_run(
    run_id: int,
    user_id: int,
    inp: RunInput,
    chat_fn=None,
    resume_from: int | None = None,
    *, confirmed: dict | None = None,
) -> dict:
    """执行一轮全链路。返回结果 dict（同时写库）。

    resume_from：断点续跑源轮次。若该轮 run_pulls 有已取数快照，
    本轮直接复用商品/视频 JSON，从大模型步骤继续，不再调用蝉妈妈。
    """
    from app import observability
    observability.begin_capture()
    started = time.perf_counter()
    conn = connect()
    total_tokens = 0
    actual_models: list[dict] = []
    outputs: dict = {}
    repairs: list[str] = []
    ledger_on = False
    profile_scope = None
    pending_checkpoint = None
    two_stage = inp.selection_mode == confirmation.TWO_STAGE
    screening_ms = confirmed["screening_duration_ms"] if confirmed else 0
    mode = inp.data_source_mode or "sample"
    async def _without_db(awaitable):
        nonlocal conn
        conn.close()
        try:
            return await awaitable
        finally:
            conn = connect()

    async def failover_chat(active_cfg, messages, **kwargs):
        try:
            res, effective, attempts = await llm_client.chat_with_failover(
                chain, messages, chat_fn=chat_fn, **kwargs)
        except Exception as exc:
            attempts = getattr(exc, "attempts", None) or [{
                "model_config_id": active_cfg.config_id,
                "reason": llm_client.failure_reason(exc) or "MODEL_REQUEST_FAILED",
            }]
            attempts = [*getattr(chain[0], "failover_setup_reasons", ()), *attempts]
            actual_models.append(llm_client.call_metadata(None, attempts))
            raise
        actual_models.append(llm_client.call_metadata(effective, attempts))
        return res

    try:
        from app.chanmama import client as cm_user_ctx
        cm_user_ctx.set_current_user_id(user_id)
        scope = use_profile(confirmed["profile"] if confirmed else get_setting(conn, "industry_profile", "beauty"))
        scope.__enter__()
        profile_scope = scope
        profile = get_profile()
        if profile.name != "beauty":
            defaults = {"category": profile.default_category,
                        "target_categories": profile.default_category}
            inp = inp.model_copy(update={key: value for key, value in defaults.items()
                if key not in inp.model_fields_set})
        if not confirmed and inp.query_scope == "selection":
            from app.workflow.inputs import merge_run_input

            previous = None
            if inp.parent_run_id is not None:
                parent = conn.execute("SELECT inputs_json FROM runs WHERE id=? AND user_id=? AND id<?",
                                      (inp.parent_run_id, user_id, run_id)).fetchone()
                if parent is None:
                    raise ValueError("上一轮选品不存在或不属于当前用户")
                previous = json.loads(parent["inputs_json"])
            inp = merge_run_input(inp, previous)
            persisted = inp.model_dump(exclude_unset=True)
            persisted.pop("selection_api_key", None)
            _update_run(conn, run_id, inputs_json=json.dumps(persisted, ensure_ascii=False))
        if not two_stage or confirmed:
            chain = get_model_chain(conn)
            cfg = chain[0]
        mode = confirmed["mode"] if confirmed else (get_setting(conn, "data_source_mode", "sample") or inp.data_source_mode)
        reuse_cache = confirmed is not None or (str(getattr(inp, "reuse_cache", "") or "") == "1")
        pull = load_pull_snapshot(conn, resume_from) if resume_from else None
        if resume_from and pull is None:
            # 源轮次没有已取数快照：退回正常取数，但要在结果里说清楚，
            # 避免用户以为“重试一定不扣分”。
            resume_from = None
        replay_no_spend = mode == "replay" or reuse_cache or pull is not None
        confirmed_live = (bool(confirmed and confirmed.get("allow_primary_live")) and mode == "chanmama"
                          and not resume_from and get_setting(conn, "data_source_mode", "sample") == "chanmama")
        if mode == "chanmama" and (not confirmed or confirmed_live):
            from app.chanmama import client as cm_ledger

            cm_ledger.ledger_begin(conn, run_id, snapshot=not replay_no_spend)
            ledger_on = True
        # --- 候选表：按数据源模式解析（sample 用表单/种子；chanmama 走缓存+节流+重试）
        from app.chanmama import client as cm
        from app.chanmama.rankings import (
            period_label, product_label, resolve_ranking_context, video_label,
        )

        # 榜单关键词锁定：商品榜与视频榜独立解析，周期共用
        rank_ctx = dict(confirmed["rank_context"]) if confirmed else resolve_ranking_context(inp)
        if not confirmed and getattr(inp, "query_scope", "selection") == "trend":
            rank_ctx["product_rank"] = "sales"
            rank_ctx["notice"] += "｜大盘趋势速览：商品销量榜口径，不强行包装拍摄主推。"
        if not confirmed and not replay_no_spend and mode == "chanmama" and rank_ctx.get("product_rank") == "video":
            from app.chanmama.permissions import OFFICIAL_VIDEO_PRODUCT_RANK, capabilities
            if OFFICIAL_VIDEO_PRODUCT_RANK not in capabilities(conn):
                rank_ctx["notice"] += "｜当前 Key 未列出官方视频商品榜权限；自定义搜索不等同官方榜。"
        if confirmed:
            candidates = [Product(**row["product"]) for row in confirmed["candidates"]]
            primary_index = next(i for i, row in enumerate(confirmed["candidates"])
                                 if row["candidate_id"] == confirmed["confirmed_candidate_id"])
            decision_data = confirmed["decision"]
            decision = SimpleNamespace(plan=decision_data["plan"], notice=decision_data["notice"])
            ranked = [(p, biz_rules.four_gates(p)) for p in candidates]
            gates_map = {p.full_name: gate for p, gate in ranked}
            effective_conditions = confirmed["effective_conditions"]
            stage = confirmed["stage"]
            chanmama_result = cm.ChanmamaResult(products=candidates, **confirmed["data_source"])
        else:
            chanmama_result, decision, pool, gates_map, effective_conditions, stage = _screen_candidates(
                conn, inp, mode, rank_ctx, pull, resume_from, reuse_cache, replay_no_spend,
            )
            candidates = decision.products
            if mode == "chanmama" and not replay_no_spend and inp.query_scope == "selection" and candidates:
                try:
                    from app.chanxuan import client as cx_client
                    if cx_client.enrich_candidates(conn, candidates, max_items=5) > 0:
                        gates_map = {p.full_name: biz_rules.four_gates(p) for p in candidates}
                except Exception:
                    pass
            ranked = [(p, gates_map.get(p.full_name) or biz_rules.four_gates(p)) for p in candidates]
            decision_data = decision.as_dict()
        inp.effective_selection_conditions = effective_conditions
        if not confirmed:
            decision_data["benchmark_creator_tracks"] = biz_rules.benchmark_creator_tracks()
        if two_stage and not confirmed and inp.query_scope != "trend":
            if mode == "chanmama" and pull is None:
                save_pull_snapshot(conn, run_id, mode, pool, None)
            gate_mode = get_setting(conn, "admission_gate_mode", "strict") or "strict"
            pending_checkpoint = confirmation.checkpoint_for(
                candidates, decision_data, effective_conditions, stage=stage, mode=mode,
                profile=profile.name, gate_mode=gate_mode, rank_context=rank_ctx,
                allow_primary_live=(mode == "chanmama" and not replay_no_spend and not resume_from
                                    and chanmama_result.source in {"chanmama", "chanmama_cache"}),
                data_source={key: getattr(chanmama_result, key) for key in ("source", "note", "from_cache", "fetched_at")},
            )
            return {"run_id": run_id, "status": confirmation.AWAITING}
        patterns = load_patterns(conn)
        if get_profile().name != "beauty":
            from app.workflow.redlines import seed_patterns

            existing = {p["pattern"] for p in patterns}
            patterns.extend(p for p in seed_patterns() if p["pattern"] not in existing)
        # 旧链路保留已取数快照供通用重试使用。
        if not confirmed and mode == "chanmama" and pull is None:
            save_pull_snapshot(conn, run_id, mode, pool, None)

        if getattr(inp, "query_scope", "selection") == "trend":
            # 口径 B：只交付商品销量榜，不调用脚本/拍摄模型，不包装拍摄主推。
            import html as _html
            trend_products = [product_public(p) for p in candidates]
            rows_html = "".join(
                f"<tr><td>{i}</td><td>{_html.escape(p.full_name)}</td><td>{_html.escape(str(p.period_sales_volume or p.sales_volume_7d or '接口未返回'))}</td>"
                f"<td>{_html.escape(str(p.period_sales_amount or p.sales_amount_7d or '接口未返回'))}</td><td>{_html.escape(str(p.commission_rate or '待核实'))}</td></tr>"
                for i, p in enumerate(candidates, 1)
            )
            trend_html = (
                "<!DOCTYPE html><html lang='zh-CN'><meta charset='UTF-8'><title>大盘趋势速览</title>"
                "<style>body{font:14px system-ui;margin:32px;color:#18181b}table{border-collapse:collapse;width:100%}"
                "th,td{border:1px solid #ddd;padding:10px;text-align:left}h1{font-size:24px}</style>"
                "<h1>大盘趋势速览 · 商品销量榜</h1><p>仅输出达标商品销量榜，不生成拍摄主推或脚本。数据来源："
                + _html.escape(chanmama_result.note) + "</p><table><thead><tr><th>排名</th><th>商品</th><th>统计期销量</th><th>统计期销售额</th><th>已核实佣金</th></tr></thead><tbody>"
                + rows_html + "</tbody></table></html>"
            )
            trend_result = {
                "status": "success", "run_id": run_id, "query_scope": "trend",
                "selection": {"status": "trend_only", "products": trend_products},
                "outputs": {}, "extras": {"query_scope": "trend", "selection_status": "trend_only"},
                "dashboard_html": trend_html, "guide_tip": "大盘趋势速览已生成，仅商品销量榜。",
                "data_source": {"mode": mode, "source": chanmama_result.source,
                                "note": chanmama_result.note, "credits": _credit_summary(conn, run_id)},
            }
            _update_run(conn, run_id, status="success", result_json=json.dumps(trend_result, ensure_ascii=False),
                        duration_ms=int((time.perf_counter() - started) * 1000))
            return trend_result

        async def _step(name, coro, res_index=1):
            nonlocal total_tokens
            t0 = time.perf_counter()
            first_call = len(actual_models)
            try:
                result = await _without_db(coro)
                res = result[res_index]
                total_tokens += res.total_tokens
                _record_step(conn, run_id, name, "success",
                             int((time.perf_counter() - t0) * 1000), res.total_tokens,
                             model_calls=actual_models[first_call:])
                return result
            except Exception as exc:
                _record_step(conn, run_id, name, "failed",
                             int((time.perf_counter() - t0) * 1000), 0, str(exc), actual_models[first_call:])
                raise

        # 候选只保留达标品；备选也不得由模型从淘汰池硬凑。
        # 1 自动选品（结构化绑定：价格按候选表覆盖）
        if confirmed:
            primary = candidates[primary_index]
            backups = [p for p, gate in ranked if p is not primary and p.full_name != primary.full_name
                       and all(gate[key]["status"] != "❌" for key in ("compliance", "sell", "deliver"))]
            sel = step_select.Selection(primary=primary, backups=backups[:2])
            _record_step(conn, run_id, "manual_selection", "success", 0, 0)
        else:
            sel, _, _ = await _step(
                "auto_select", step_select.auto_select(inp, candidates, cfg, failover_chat)
            )
        # 完整序列化（含蝉妈妈结构化字段），看板与历史回看都只读这一份真值。
        outputs["selection"] = {
            "primary": product_public(sel.primary),
            "backups": [product_public(b) for b in sel.backups],
            "opportunities": sel.opportunities,
            "risks": sel.risks,
            "data_source": sel.data_source,
            "status": "qualified",
            "query_scope": inp.query_scope,
            "audience_stage": qualification.STAGE_LABELS.get(stage, stage),
        }
        # 主推兜底：模型若选了合规/能卖 ❌ 的品，按四关排序强制换回可用品并留痕
        primary_gate = biz_rules.four_gates(sel.primary) if confirmed else (
            gates_map.get(sel.primary.full_name) or biz_rules.four_gates(sel.primary))
        original_name = sel.original_name
        failed_gates = []
        if not confirmed and (primary_gate["compliance"]["status"] == "❌" or primary_gate["sell"]["status"] == "❌"):
            replacement = next(
                (p for p in candidates if biz_rules.four_gates(p)["compliance"]["status"] != "❌"
                 and biz_rules.four_gates(p)["sell"]["status"] != "❌"),
                None,
            )
            if replacement is not None:
                repairs.append(
                    f"主推兜底：模型选中的 {sel.primary.full_name} 未通过四关"
                    f"（{primary_gate['summary']}），已按确定性排序改为 {replacement.full_name}"
                )
                original_name = original_name or sel.primary.full_name
                failed_gates = [primary_gate[k]["reason"] for k in ("compliance", "sell")
                                if primary_gate[k]["status"] == "❌"]
                sel.backups = [x for x in sel.backups if x.full_name != replacement.full_name][:2]
                sel.primary = replace(replacement)
                primary_gate = gates_map.get(replacement.full_name) or biz_rules.four_gates(replacement)
        sel.data_source = step_select.source_label(mode, chanmama_result.source, chanmama_result.from_cache)
        if original_name:
            # 初选特有的机会/风险不能移植到最终主推。
            sel.opportunities = []
            sel.risks = []
        sel.risks = list(dict.fromkeys(step_select.normalize_price_guidance(x) for x in sel.risks))
        if not sel.primary.price and step_select.PRICE_GUIDANCE not in sel.risks:
            sel.risks.append(step_select.PRICE_GUIDANCE)
        if any(b.shop_score in (None, "", 0, "0") or b.good_rate in (None, "") or not b.filing_no for b in sel.backups):
            if step_select.BACKUP_GUIDANCE not in sel.risks:
                sel.risks.append(step_select.BACKUP_GUIDANCE)

        # 1a 商品准入闸（SOP v2.0 环节①·5）：先确认「我能说什么」。
        # 备案号/好评率/优惠券不在商品搜索接口里，需单独拉 product_basic_info；
        # 拉到后写回主推对象，准入闸才有真值可判。接口没拉到时只提示不阻断。
        gate_mode = get_setting(conn, "admission_gate_mode", "strict") or "strict"
        basic_verified = False
        # 基础信息补拉数量由后台“仅主推 1 个（默认）/ 主推+2 备选 3 个”控制：
        # 商品搜索接口不返回主图/抖音商品地址/好评率，拉几个由省积分档决定。
        # 本接口 1 积分/品，靠 client 侧 6 小时缓存（键 basic_<promotion_id>）避免重跑重复扣分。
        backfill_on = (get_setting(conn, "basic_info_backfill", "on") or "on") != "off"
        # 硬封顶：只对「主推 1 + 备选 2」补拉，最多 3 个品；严禁对候选列表全量拉取。
        from app.chanmama import client as cm_basic

        basic_cap = cm_basic.basic_info_limit(conn)
        # 复用缓存 / 断点续跑时只读缓存，绝不偷偷发真实请求
        allow_live = not (reuse_cache or pull is not None or decision_data.get("plan") == "C")
        basic_map: dict = {}
        if mode == "chanmama" and backfill_on:
            detail_products = [sel.primary] if confirmed else [sel.primary, *sel.backups]
            for index, p in enumerate(detail_products):
                if not p.promotion_id:
                    continue
                basic = _basic_for_product(
                    conn, pull, p.promotion_id,
                    allow_live=(confirmed_live if confirmed else allow_live) and index < basic_cap,
                )
                if not product_details.apply_basic(p, basic, fill_only=bool(confirmed)):
                    continue
                basic_map[p.promotion_id] = basic
                for source in candidates:
                    if source.promotion_id == p.promotion_id and not confirmed:
                        product_details.apply_basic(source, basic)
                        merge_product_facts(p, source)
                if p is sel.primary:
                    basic_verified = True
            # 基础信息也写进本轮快照：断点重试时无需再拉（本接口 1 积分/品）
            if basic_map and pull is None:
                save_pull_snapshot(conn, run_id, mode, candidates, None, basic_map)
        comm = effective_conditions.get("min_commission", {})
        commission_min = comm.get("value")
        if comm.get("source") == "meeting_baseline" and commission_min is not None and any("基线佣金放宽" in x for x in sel.primary.selection_reasons):
            commission_min = max(0, commission_min - min(5, settings.selection_plan_b_commission_pp))
        admission = confirmed["admission"] if confirmed and not basic_verified else evaluate_admission(
            sel.primary, mode, gate_mode, basic_info_verified=basic_verified,
            selection_v2=True, min_commission=commission_min,
        )
        if not _original_price_ok(sel.primary, effective_conditions):
            raise AdmissionBlocked("详情回填确认到手价超出本轮价格条件，不能进入推广生成。")
        if admission["blocked"]:
            raise AdmissionBlocked(block_message(admission, sel.primary.full_name))
        admission_facts = format_admission_facts(admission)
        if mode == "chanmama" and sel.primary:
            product_details.enrich_primary(
                conn, sel.primary, allow_live=confirmed_live if confirmed else (allow_live and not resume_from),
                order_enabled=get_setting(conn, "chanmama_order_profile", "on" if settings.chanmama_order_profile else "off") == "on",
                channel_enabled=get_setting(conn, "chanmama_channel_metrics", "on" if settings.chanmama_channel_metrics else "off") == "on",
                authors_enabled=get_setting(conn, "chanmama_commerce_authors", "on" if settings.chanmama_commerce_authors else "off") == "on",
            )
        # 最终主推在补充详情后再判定；同一份结果供四关、分层和看板使用。
        primary_gate = biz_rules.four_gates(sel.primary)
        distribution = (sel.primary.commerce_author_summary or {}).get("带货达人分布")
        if isinstance(distribution, dict):
            available = [k for k in ("达人粉丝量级分布", "达人类型分布") if distribution.get(k)]
            if available:
                primary_gate["sell"]["reason"] += "；已获取" + "、".join(available)
        for i, (p, _) in enumerate(ranked):
            if p is sel.primary or (p.full_name == sel.primary.full_name and p.promotion_id == sel.primary.promotion_id):
                ranked[i] = (sel.primary, primary_gate)
            elif not confirmed and p.promotion_id in basic_map:
                ranked[i] = (p, biz_rules.four_gates(p))
        gates_map = {p.full_name: g for p, g in ranked}
        # v2.1 复现核验：默认关闭，开关开启也仅主推1品合计最多2次。
        from app.workflow.reproducibility import check_primary as check_reproducibility
        reproducibility = check_reproducibility(conn, sel.primary) if mode == "chanmama" and allow_live else {
            "enabled": False, "status": "skipped", "note": "趋势与达人复现性待人工复核"}

        # 1b 爆款视频三级漏斗（链 B）：与已选商品无关，按单条视频带货额取 TOP，
        # 只为拆解拍摄/文案/剪辑手法；失败一律降级为“未获取”，不编造视频指标。
        t_vid = time.perf_counter()
        # 两阶段定品后：阶段 1 在定品卡点就暂停了，视频漏斗从未取过数，缓存必然为空。
        # 当 confirmed_live 为真、开关未关且当前 Key 权限快照允许视频漏斗接口时，放行实时取数；
        # 任何配置缺失或网络异常均优雅降级为空样本，绝不拖垮整轮全案生成。
        if confirmed:
            video_funnel_on = (get_setting(conn, "chanmama_video_funnel", "on") or "on") != "off"
            video_perm_ok = False
            if confirmed_live and video_funnel_on:
                try:
                    from app.chanmama import permissions as cm_perm
                    v_cfg = cm._live_config(conn)
                    v_snap = cm_perm.current_snapshot(conn, v_cfg.get("api_key", ""), allow_live=False)
                    video_perm_ok = any(
                        cm_perm.permits(v_snap, v_api)
                        for v_api in (
                            "product_related_commerce_video_list",
                            "video_commerce_video_library_custom_search_top_selling_video",
                        )
                    )
                except Exception:
                    video_perm_ok = False
            video_reuse = not (confirmed_live and video_funnel_on and video_perm_ok)
        else:
            video_reuse = reuse_cache or not allow_live
        if pull is not None and pull.get("video"):
            video_result = _video_result_from_pull(pull)
        else:
            try:
                if mode == "chanmama" and sel.primary.promotion_id:
                    video_result = cm_videos.resolve_product_video_funnel(
                        mode, sel.primary, conn, reuse_cache=video_reuse,
                        keyword=cm_videos.video_search_keyword(inp),
                        rank=rank_ctx["video_rank"], period=rank_ctx["period"],
                        min_fetched_at=0.0 if confirmed else chanmama_result.fetched_at,
                    )
                else:
                    video_result = cm_videos.resolve_video_benchmarks(
                        mode, conn=conn,
                        keyword=cm_videos.video_search_keyword(inp),
                        rank=rank_ctx["video_rank"], period=rank_ctx["period"],
                        reuse_cache=video_reuse, min_fetched_at=0.0 if confirmed else chanmama_result.fetched_at,
                    )
            except Exception as exc:
                _log_video_err = getattr(cm, "_log_call", None)
                if callable(_log_video_err):
                    _log_video_err(conn, "video:funnel_fallback", "error", 0, str(exc))
                video_result = cm_videos._no_video_cache()
        _record_step(conn, run_id, "video_benchmark",
                     "success",  # 无匹配样本是可正常降级的业务结果
                     int((time.perf_counter() - t_vid) * 1000), 0,
                     "" if video_result.source != "unavailable" else video_result.note)
        # 快照保存原始外链；展示用内嵌图只在看板阶段构造。
        # 取数成功即固化快照：后续大模型/校验失败，一键重试可零积分续跑。
        if not confirmed and mode == "chanmama" and pull is None and not str(chanmama_result.source).startswith("sample"):
            save_pull_snapshot(conn, run_id, mode, candidates, video_result, basic_map)

        extras = {
            "gates": {
                p.full_name: {**g, "conflicts": biz_rules.commission_conflicts(p)}
                for p, g in ranked
            },
            "tiers": biz_rules.talent_tiers(candidates, gates_map),
            "benchmark_creator_tracks": decision_data.get("benchmark_creator_tracks") or biz_rules.benchmark_creator_tracks(),
            "primary_gate": primary_gate,
            "commerce_author_summary": sel.primary.commerce_author_summary,
            "video_benchmarks": video_result.videos,
            "video_evidence": video_result.evidence,
            "video_method": video_result.method,
            "video_source": video_result.source,
            "video_note": video_result.note,
            "video_stat_window": video_result.stat_window,
            "product_rank_label": product_label(rank_ctx["product_rank"]),
            "video_rank_label": video_label(rank_ctx["video_rank"]),
            "rank_period_label": period_label(rank_ctx["period"]),
            "selection_period": inp.filter_sales_period or period_label(rank_ctx["period"]),
            "rank_notice": rank_ctx["notice"],
            "admission": admission,
            "reproducibility": reproducibility,
            "query_scope": inp.query_scope,
            "audience_stage": qualification.STAGE_LABELS.get(stage, stage),
            "selection_status": "qualified",
            "selection_decision": decision_data,
            "effective_conditions": effective_conditions,
            "rejected_count": decision_data["rejected_count"],
        }
        outputs["selection"]["plan"] = decision_data["plan"]
        outputs["selection"]["plan_notice"] = decision_data["notice"]
        if confirmed:
            outputs["selection"].update(effective_conditions=effective_conditions,
                                        confirmed_candidate_id=confirmed["confirmed_candidate_id"])
            extras["rank_notice"] += "｜" + confirmation.board_condition_notice(effective_conditions)
        outputs["selection"]["admission"] = {
            "status": admission["status"],
            "summary": admission["summary"],
            "restrictions": admission["restrictions"],
            "merchant_checklist": admission["merchant_checklist"],
        }
        # 主体可能在「四关兜底」被换成候选里的另一个品，且 1a 刚从
        # product_basic_info 补到备案号/主图/商品地址；此处必须重写一次，
        # 否则结果 JSON 里留下的是替换前、补图前的旧快照。
        if original_name:
            sel.primary.selection_reason = step_select.fallback_reason(sel.primary, original_name, failed_gates)
        outputs["selection"].update(data_source=sel.data_source, opportunities=sel.opportunities, risks=sel.risks)
        outputs["selection"]["primary"] = product_public(sel.primary)
        outputs["selection"]["backups"] = [product_public(b) for b in sel.backups]
        # 方法只往后传"手法"，不把样本视频的商品事实带给下游步骤。
        method_facts = (
            "\n【爆款视频手法迁移（后端真值，硬性）】\n"
            + (video_result.method or "未获取爆款视频：按美妆短视频共性写，禁止编造视频或指标。")
            + "\n目标商品：" + sel.primary.full_name
            + "。只把视频的开场钩子、情绪推进、产品切入时机、镜头节奏与剪辑习惯迁移到目标商品；"
            "样本视频的商品名、到手价、功效宣称与销量数值一律不得写入产出。"
        )
        outputs["selection"]["gates"] = extras["gates"]
        outputs["selection"]["talent_tiers"] = extras["tiers"]
        outputs["selection"]["commission_conflicts"] = biz_rules.commission_conflicts(sel.primary)
        outputs["selection"]["author_gate"] = primary_gate["author"]

        from app.workflow.persona import format_persona_prompt_block, load_user_persona

        user_persona = load_user_persona(conn, user_id)
        persona_facts = format_persona_prompt_block(user_persona)
        outputs["creator_persona"] = {
            "archetype": user_persona["archetype"],
            "label": user_persona["meta"]["label"],
            "skin_type": user_persona["skin_type"],
            "catchphrase": user_persona["catchphrase"],
        }

        facts = step_select.selection_facts(
            sel,
            extra_rules=(
                "【四关与达人号门槛】主推四关：" + primary_gate["summary"]
                + "；" + primary_gate["author"]["text"]
                + "；佣金口径：" + "；".join(biz_rules.commission_conflicts(sel.primary))
                + "；达人分层：" + "；".join(
                    f"{r['tier']}→{r['products']}" for r in extras["tiers"]
                )
                + "。凡 D 类无注册证必删；E 类无报告只留“用着舒服、不紧绷、摸着软、上妆服帖、凉凉的”体感。"
                + admission_facts
                + persona_facts
            ),
        )
        all_products = [sel.primary, *sel.backups]

        # 2 选品分析
        analyze_payload = step_analyze.analysis_payload(outputs["selection"])
        text, _, _ = await _step(
            "analyze", step_analyze.analyze(inp, analyze_payload, cfg, failover_chat)
        )
        outputs["selection_report"] = step_select.selection_report(text, sel, changed=bool(original_name))

        # 3 爆款拆解
        text, _, _ = await _step(
            "breakdown", step_breakdown.breakdown(
                inp, sel.primary, cfg, failover_chat,
                video_evidence=video_result.evidence,
                video_benchmarks=video_result.videos,
                video_source=video_result.source,
            )
        )
        outputs["breakdown_report"] = text

        # 4 重写脚本
        selling_points = sel.primary.selling_points
        target_audience = ""
        draft, _, _ = await _step(
            "rewrite_script",
            step_script.rewrite_script(
                sel.primary, selling_points, target_audience,
                outputs["breakdown_report"], facts, cfg, failover_chat,
            ),
        )
        outputs["draft_script"] = draft

        # 5 违规词初筛（代码，不调模型）
        t0 = time.perf_counter()
        hits, hits_json = step_compliance.regex_screen(draft, patterns)
        _record_step(conn, run_id, "risk_screen", "success",
                     int((time.perf_counter() - t0) * 1000), 0)
        outputs["risk_hits"] = hits

        # 6 去违规词 + 复筛（polish_script 返回 5 元组，LLMResult 在第 3 位）
        script_final, changes, remaining, _, _ = await _step(
            "compliance",
            step_compliance.polish_script(draft, hits_json, facts, cfg, failover_chat, patterns, protect_text=sel.primary.full_name),
            res_index=3,
        )
        outputs["script_final"] = script_final
        outputs["compliance_changes"] = changes
        outputs["_compliance_remaining_hits"] = remaining

        # 7 三套剪辑骨架先行（SOP v2.0：骨架不定会漏拍）
        # 先定三套模板的时间码与素材需求，再据此生成拍摄执行单。
        t0 = time.perf_counter()
        first_call = len(actual_models)
        try:
            tpl = await _without_db(step_templates.build_templates(
                inp, script_final, "",
                facts + method_facts, cfg, failover_chat
            ))
            for _, res, _ in tpl.values():
                total_tokens += res.total_tokens
            _record_step(conn, run_id, "templates", "success",
                         int((time.perf_counter() - t0) * 1000),
                         sum(res.total_tokens for _, res, _ in tpl.values()),
                         model_calls=actual_models[first_call:])
        except Exception as exc:
            _record_step(conn, run_id, "templates", "failed",
                         int((time.perf_counter() - t0) * 1000), 0, str(exc), actual_models[first_call:])
            raise
        from app.board.parse import jianying_only, normalize_template_materials

        for key, (text, _, _) in tpl.items():
            outputs[key] = normalize_template_materials(jianying_only(text))

        # 8 拍摄执行单：按三套骨架的最大公约数一次拍齐
        skeleton = (
            "\n【三套剪辑骨架素材需求（后端真值，先于拍摄单生成）】\n"
            + "\n\n".join(
                f"===== 模板 {k[-1]} =====\n" + (outputs.get(k) or "")[:1200]
                for k in ("edit_list_A", "edit_list_B", "edit_list_C")
            )
            + "\n拍摄清单必须覆盖三套骨架的素材需求，并标注每个素材服务哪套模板。"
        )
        text, _, _ = await _step(
            "shooting",
            step_shooting.shooting_guide(
                inp, sel.primary, selling_points, script_final,
                facts + method_facts + skeleton, cfg, failover_chat
            ),
        )
        outputs["shooting_guide"] = text

        # 8b 一品三版脚本变体（确定性生成，不额外消耗模型积分）
        # 按商品细分品类出表达，并把 02 准入闸限制清单带进去：
        # 眼影棒不会再被套上“一罐/换季脸紧/按压取量”的护肤话术，
        # 商品属性里的“保湿/生育酚/卵磷脂”也不会被当卖点念出来。
        versions = script_variants.build_variants(
            sel.primary, script_final,
            restrictions=admission.get("restrictions") or [],
        )
        extras["variants"] = versions
        # 8b-1 措辞闸前置：06 剪辑方案 + 07 三版台词使用与 09 审查同一份词库。
        # A 类极限词确定性改写；B 类医疗疗效词（如「治愈系」BGM 说明）
        # 直接改写/整句删除，避免“表里记了、正文照旧”。
        _protect_words = [sel.primary.full_name, sel.primary.title]
        wording_fixes = compliance_sanitize.sanitize_outputs(
            outputs, extras,
            protect=_protect_words,
            patterns=patterns,
        )
        versions = extras["variants"]
        extras["wording_fixes"] = wording_fixes
        # 卖点原文与配色事实是结构化真值，三版共用不算雷同；
        # 雷同检测只看表达层（开场/痛点/演示/场景/收口）。
        facts = script_variants.product_facts(sel.primary)
        overlap = script_variants.overlap_issues(
            versions, sel.primary.full_name,
            ignores=list(sel.primary.selling_points or []) + facts,
        )
        extras["variant_summary"] = script_variants.variant_summary(versions)
        extras["variant_overlap"] = overlap
        extras["variant_issues"] = script_variants.variant_issues(versions)
        outputs["script_variants"] = "\n\n".join(
            f"===== {k} 版 =====\n{v}" for k, v in versions.items()
        )

        # 8b-2 静默自检：渲染前把全部观众可见文案再过一遍同一份 B 类红线词库。
        # 不抛错、不阻断；改动写入 extras.final_redline_guard 供看板核对。
        compliance_sanitize.final_guard(
            outputs, extras, patterns=patterns, protect=_protect_words
        )

        # 8c 五类违规词多位置审查（标题/口播/花字/封面/话题词/评论区）
        extras["surfaces"] = compliance_surfaces.scan_surfaces(sel.primary, outputs, patterns)
        outputs["compliance_surfaces"] = (
            "五类违规词多位置审查：" + extras["surfaces"]["summary"]
        )

        # --- 价格自动修正（确定性后处理，逐条记日志）
        for key in ("selection_report", "script_final", "shooting_guide",
                    "edit_list_A", "edit_list_B", "edit_list_C"):
            fixed, rep = repair_prices(outputs.get(key, "") or "", all_products)
            outputs[key] = fixed
            repairs.extend(f"{key}：{r}" for r in rep)

        # 9 最终汇总（纯拼接）
        t0 = time.perf_counter()
        outputs["final_deliverable"] = agg.aggregate(
            outputs["selection_report"],
            outputs["breakdown_report"],
            outputs["script_final"],
            outputs["shooting_guide"],
            outputs["edit_list_A"],
            outputs["edit_list_B"],
            outputs["edit_list_C"],
        )
        _record_step(conn, run_id, "aggregate", "success",
                     int((time.perf_counter() - t0) * 1000), 0)

        _b_rules = compliance_sanitize.b_patterns(patterns)

        def _fix_label(word: str) -> str:
            # 审计日志里不重现 B 类原词，避免交付正文二次带入红线词。
            return "B 类红线词" if compliance_sanitize.screen(word or "", _b_rules) else word

        gate_lines = [
            "",
            "## 八、四关结论、达人分层与三版变体（后端结构化生成）",
            "选品决策：" + decision.plan + "｜" + decision.notice,
            "主推四关：" + primary_gate["summary"],
            "达人号门槛：" + primary_gate["author"]["text"],
            "佣金口径：" + "；".join(biz_rules.commission_conflicts(sel.primary)),
            "达人分层：",
            *[f"- {r['tier']}（{r['scale']}）：{r['products']}｜{r['reason']}" for r in extras["tiers"]],
            "爆款视频方法来源（独立视频榜，仅手法参考）：" + video_result.note,
            "违规词多位置审查：" + extras["surfaces"]["summary"],
            "三版脚本重复自查：" + ("通过" if not overlap else "；".join(overlap)),
            "措辞闸自动改写："
            + ("；".join(f"{x['where']}「{_fix_label(x['from'])}」→「{x['to'] or '删除'}」"
                         for x in wording_fixes) if wording_fixes else "本轮无需改写"),
            "",
            "## 九、商品准入闸与限制清单（SOP ①·5）",
            admission["summary"],
            "限制清单：" + "；".join(admission["restrictions"]),
            "商家核实清单：" + "；".join(admission["merchant_checklist"]),
            "",
            "## 十、口径声明与数据红线（SOP ⓪）",
            "数据更新为 T+1，当日数据不可用；近 7 天为最近一个完整自然周，近 30 天结束日期为昨日。",
            "榜单口径与视频详情口径分别记录，不得混用；所有引用均标注查询时间。",
            "销量、销售额为平台区间值，带 + 为截断上限标识；禁止加减乘除、求和、取平均，只做定性对比并原样展示。",
            "本次商品来源：" + sel.data_source,
            "本次视频来源：" + video_result.note,
            "",
            "## 十一、交付清单与效果回流（SOP ⑦，发布后回填）",
            "交付清单：三套成片 / 时间码表 / .srt 字幕 / 字体包 / BGM 授权说明 / 剪映工程文件 / 拍摄原片 / 替换记录表 / 商家核实清单（如有阻断项）。",
            "效果回流：分别记录 A/B/C 三套模板的播放、互动、转化；2 个核心转化帧的点击与停留；评论区新增疑问；合规审核是否通过。",
            "回流用途：判定该品类更有效模板、优化转化帧位置与角标、更新决策障碍清单、更新五类词规则表。",
            outputs["script_variants"],
        ]
        outputs["final_deliverable"] += "\n".join(gate_lines)
        # 看板渲染前最后一道静默自检：汇总文本也过同一份词库，
        # 09 审查按最终文本重扫，确保交付的是可开拍成品。
        compliance_sanitize.final_guard(
            outputs, extras, patterns=patterns, protect=_protect_words
        )
        _old_summary = extras["surfaces"]["summary"]
        extras["surfaces"] = compliance_surfaces.scan_surfaces(sel.primary, outputs, patterns)
        outputs["compliance_surfaces"] = (
            "五类违规词多位置审查：" + extras["surfaces"]["summary"]
        )
        if extras["surfaces"]["summary"] != _old_summary:
            outputs["final_deliverable"] = outputs["final_deliverable"].replace(
                _old_summary, extras["surfaces"]["summary"]
            )

        outputs["final_deliverable"] = compliance_sanitize.display_wording_names(
            step_select.normalize_price_guidance(outputs["final_deliverable"])
        )
        # 终检只读最终脚本，避免把净化前的命中记录当作残留。
        outputs["_compliance_remaining_hits"], _ = step_compliance.regex_screen(outputs["script_final"], patterns)

        # --- 校验门禁
        allowed_prices = {p.price for p in all_products}
        issues = validate_run(outputs, sel.primary.full_name, allowed_prices,
                              primary_price=sel.primary.price,
                              variants=extras.get("variants"), patterns=patterns,
                              d_exempt=any(
                                  item.get("item") == "特妆证"
                                  and item.get("status") == "通过"
                                  and item.get("value") not in ("", "不涉及特殊化妆品宣称")
                                  and bool(str(getattr(sel.primary, "special_cert_no", "") or "").strip())
                                  and str(getattr(sel.primary, "special_cert_no", "") or "").strip().casefold() not in {
                                      "无", "待核对", "未核实", "未提供", "-", "不涉及特殊化妆品宣称",
                                      "n/a", "na", "none", "null", "未知", "暂无", "待确认",
                                  }
                                  for item in admission.get("checks", [])
                              ))
        issues.extend(f"三版脚本：{x}" for x in overlap)
        issues.extend(f"三版脚本：{x}" for x in (extras.get("variant_issues") or []))
        duration_ms = screening_ms + int((time.perf_counter() - started) * 1000)
        credits = _credit_summary(conn, run_id)
        result = {
            "selection": outputs["selection"],
            "outputs": {k: v for k, v in outputs.items() if not k.startswith("_")},
            "final_deliverable": outputs["final_deliverable"],
            "repairs": repairs,
            "selection_decision": decision_data,
            "extras": extras,
            "issues": issues,
            "data_source": {
                "mode": mode,
                "source": chanmama_result.source,
                "from_cache": chanmama_result.from_cache,
                "note": chanmama_result.note,
                "video_source": video_result.source,
                "video_note": video_result.note,
                "video_method": video_result.method,
                "video_stat_window": video_result.stat_window,
                "video_count": len(video_result.videos),
                "reuse_cache": reuse_cache,
                "resumed_from": resume_from,
                "credits": credits,
            },
            "dashboard_html": "",
            "guide_tip": "",
            "total_tokens": total_tokens,
            "duration_ms": duration_ms,
        }
        # 两阶段只渲染已通过终检的交付；旧模式保留历史行为。
        if not confirmed or not issues:
            try:
                from app.board.render import render_board

                # 只在展示副本里内嵌图片；缓存复用不追拉任何外链。
                display_sel = replace(sel, primary=replace(sel.primary), backups=[replace(p) for p in sel.backups])
                display_videos = [dict(v) for v in video_result.videos]
                actual_meta = sel.primary.field_meta.get("actual_price") or {}
                if confirmed and actual_meta.get("status") == "verified_external" and type(actual_meta.get("value")) in (int, float):
                    display_sel.primary.price = actual_meta["value"]
                    display_sel.primary.price_status = "已人工核实"
                if allow_live:
                    for product in [display_sel.primary, *display_sel.backups]:
                        _maybe_embed_image(conn, product)
                    _apply_video_covers(conn, display_videos)
                board = render_board({**result, "extras": {**extras, "video_benchmarks": display_videos}}, display_sel)
                result["dashboard_html"] = board["dashboard_html"]
                result["guide_tip"] = board["guide_tip"] + "｜选品决策：" + decision_data["notice"]
            except Exception as exc:
                result["board_error"] = f"看板渲染失败：{exc}"
                issues.append(result["board_error"])

        if issues:
            _update_run(conn, run_id, status="validation_failed",
                        result_json=json.dumps(result, ensure_ascii=False),
                        duration_ms=duration_ms, total_tokens=total_tokens,
                        error="；".join(issues))
            return {**result, "status": "validation_failed", "run_id": run_id}
        _update_run(conn, run_id, status="success",
                    result_json=json.dumps(result, ensure_ascii=False),
                    duration_ms=duration_ms, total_tokens=total_tokens)
        return {**result, "status": "success", "run_id": run_id}
    except Exception as exc:
        if isinstance(exc, qualification.NoQualifiedProduct):
            no_result = {"rejection_distribution": {}, "manual_compliance_review": [], "suggestions": [],
                         **exc.detail, "status": "no_qualified_product", "error": str(exc)}
            _update_run(conn, run_id, status="no_qualified_product", error=str(exc),
                        result_json=json.dumps(no_result, ensure_ascii=False))
            return {**no_result, "run_id": run_id, "total_tokens": total_tokens}
        import os as _os
        if _os.environ.get("WB_DEBUG_TRACE"):
            import traceback
            traceback.print_exc()
        duration_ms = screening_ms + int((time.perf_counter() - started) * 1000)
        credits = _credit_summary(conn, run_id)
        _update_run(conn, run_id, status="failed",
                    duration_ms=duration_ms, total_tokens=total_tokens,
                    error=str(exc))
        return {
            "status": "failed", "run_id": run_id, "error": str(exc),
            "total_tokens": total_tokens, "duration_ms": duration_ms,
            "data_source": {"mode": mode, "credits": credits,
                            "resumed_from": resume_from},
        }
    finally:
        if not confirmed:
            try:
                conn.execute("UPDATE run_pulls SET raw_json = ? WHERE run_id = ?",
                             (json.dumps(observability.end_capture(), ensure_ascii=False), run_id))
                conn.commit()
            except Exception:
                observability.end_capture()
        else:
            observability.end_capture()
        if ledger_on:
            try:
                from app.chanmama import client as cm_ledger

                cm_ledger.ledger_end()
            except Exception:
                pass
        try:
            from app.chanmama import client as cm_user_ctx
            cm_user_ctx.set_current_user_id(None)
        except Exception:
            pass
        conn.close()
        if profile_scope is not None:
            profile_scope.__exit__(None, None, None)
        if pending_checkpoint is not None:
            # No outstanding phase-one work may write after the checkpoint is visible.
            with closing(connect()) as pause_conn:
                confirmation.publish_pause(pause_conn, run_id, pending_checkpoint,
                                           int((time.perf_counter() - started) * 1000))


def start_run(user_id: int, inp: RunInput, chat_fn=None,
              resume_from: int | None = None) -> int:
    """建运行记录并以后台线程执行（自带事件循环，不占主服务循环）。
    resume_from：断点续跑源轮次 id；本轮会复用其 run_pulls，不再取数。
    返回 run_id。"""
    inputs = inp.model_dump()
    if inp.selection_mode == confirmation.TWO_STAGE:
        inputs.pop("selection_api_key", None)
    conn = connect()
    try:
        cur = conn.execute(
            "INSERT INTO runs (user_id, status, inputs_json) VALUES (?, 'running', ?)",
            (user_id, json.dumps(inputs, ensure_ascii=False)),
        )
        run_id = cur.lastrowid
        conn.commit()
    finally:
        conn.close()

    _start_worker(run_id, user_id, inp, chat_fn, resume_from=resume_from)
    return run_id


def start_confirmed_run(run_id, user_id, inputs, checkpoint):
    try:
        _start_worker(run_id, user_id, RunInput(**inputs), confirmed=checkpoint)
    except Exception:
        _fail_worker_start(run_id)
        raise


def _fail_worker_start(run_id):
    with closing(connect()) as conn, conn:
        conn.execute("UPDATE runs SET status='failed', error=? WHERE id=? AND status='running'",
                     ("运行任务未能启动或意外退出", run_id))


def _start_worker(run_id, user_id, inp, chat_fn=None, *, resume_from=None, confirmed=None):
    managed = inp.selection_mode == confirmation.TWO_STAGE

    def forget_thread():
        with _TASKS_LOCK:
            if TASKS.get(run_id) is thread:
                TASKS.pop(run_id)

    def _runner():
        try:
            if confirmed is None:
                asyncio.run(execute_run(run_id, user_id, inp, chat_fn, resume_from=resume_from))
            else:
                asyncio.run(execute_run(run_id, user_id, inp, chat_fn, confirmed=confirmed))
        except Exception:
            if not managed:
                raise
            _fail_worker_start(run_id)
        finally:
            if managed:
                forget_thread()

    thread = threading.Thread(target=_runner, daemon=True, name=f"run-{run_id}")
    with _TASKS_LOCK:
        TASKS[run_id] = thread
    try:
        thread.start()
    except Exception:
        forget_thread()
        if managed and confirmed is None:
            _fail_worker_start(run_id)
        raise
