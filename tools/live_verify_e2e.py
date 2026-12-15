"""Gate 2. Offline unless both explicit spending flags are present. Run as a separate process."""
import argparse
from contextlib import closing, contextmanager
from decimal import Decimal
from html.parser import HTMLParser
from io import BytesIO
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
import tempfile
import time
from unittest.mock import patch
from uuid import uuid4
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DB = ROOT / "data" / "tmp_3b2_live_verify.db"
PRICE = 69.9  # simulated manual verification, not a factual offer
sys.path.insert(0, str(ROOT))


class CheckFailed(Exception):
    pass


def require(condition, message):
    if not condition:
        raise CheckFailed(message)


def options(argv):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--live", action="store_true")
    parser.add_argument("--confirm-spend", action="store_true")
    parser.add_argument("--source-db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--output-dir", type=Path, help="Parent of a new output directory, outside the repository")
    parser.add_argument("--category", default="护肤品")
    args = parser.parse_args(argv)
    if args.live != args.confirm_spend:
        parser.error("真实运行必须同时指定 --live 和 --confirm-spend；未调用任何接口")
    return args


def isolate(work):
    db = work / "isolated.db"
    require(not work.is_relative_to(ROOT), "临时目录不能位于仓库内")
    os.environ.update(WB_DB_PATH=str(db), WB_DATA_DIR=str(work), WB_CACHE_DIR=str(work),
                      WB_SNAPSHOT_DIR=str(work / "samples"), WB_EXPORT_DIR=str(work / "raw"))
    return db


def copy_db(source, target):
    source = source.resolve(strict=True)
    require(source.is_file() and not target.exists() and not target.resolve().is_relative_to(ROOT), "拒绝不安全的数据库路径")
    # An immutable source never creates SQLite sidecars. Require a quiescent, checkpointed copy.
    def fingerprint():
        for ext in ("-wal", "-journal"):
            sidecar = Path(str(source) + ext)
            require(not sidecar.exists() or not sidecar.stat().st_size, "源库有未合并日志，请先提供完整静态副本")
        stat = source.stat()
        return stat.st_size, stat.st_mtime_ns
    before = fingerprint()
    with closing(sqlite3.connect(source.as_uri() + "?mode=ro&immutable=1", uri=True)) as src, \
            closing(sqlite3.connect(target)) as dest:
        src.backup(dest)
        require(dest.execute("PRAGMA quick_check").fetchone()[0] == "ok", "数据库副本完整性检查失败")
    require(before == fingerprint(), "源库复制期间发生变化")


def restrict_database(db):
    def audit(event, args):
        if event == "sqlite3.connect" and str(args[0]) != ":memory:":
            require(Path(args[0]).resolve() == db, "阻止访问非隔离数据库")
    sys.addaudithook(audit)


def dry_run(work, db):
    def offline(event, args):
        if event in ("socket.connect", "socket.getaddrinfo", "socket.sendto"):
            raise CheckFailed("离线模式禁止网络")
    sys.addaudithook(offline)
    fixture = work / "fixture.db"
    with closing(sqlite3.connect(fixture)) as conn:
        conn.execute("CREATE TABLE probe(x)")
    copy_db(fixture, db)
    restrict_database(db)
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute("INSERT INTO probe VALUES (1)")
    try:
        sqlite3.connect(fixture)
    except CheckFailed:
        pass
    else:
        raise CheckFailed("隔离保护未生效")
    from app.config import settings
    require(settings.db_path.resolve() == db and settings.data_dir.resolve() == work, "应用路径没有隔离")
    require(not options([]).live, "默认参数不安全")
    print("DRY-RUN PASS | 合成库复制、写入隔离、网络禁用、默认禁止消费；未读取源库或凭据。")
    print("仅真机成功后保留 HTML、ZIP 和脱敏报告；本次无真机产物。")


def prepare(db, source):
    from app import deps
    from app.config import settings
    from app.db import base
    from app.workflow import run
    require(settings.db_path.resolve() == db, "应用未绑定临时数据库")
    key = source.parent / ".fernet.key"
    require(key.is_file(), "源库同目录缺少既有解密文件，拒绝生成新密钥")
    settings.fernet_key_file = key
    with closing(base.connect()) as conn, conn:
        base.ensure_schema(conn)
        overrides = {"data_source_mode": "chanmama", "chanmama_basic_info_limit": "1", "basic_info_backfill": "on",
                     "chanmama_order_profile": "on", "chanmama_channel_metrics": "on", "chanmama_commerce_authors": "on",
                     "debug_dump_raw": "0", "failover_enabled": "0", "chanmama_max_retries": "2"}
        conn.executemany("INSERT OR REPLACE INTO settings(key,value) VALUES (?,?)", overrides.items())
        conn.execute("DELETE FROM chanmama_cache")  # isolated clone only: no inherited search or detail hits
        conn.execute("UPDATE api_keys SET max_retries=2 WHERE provider <> 'chanmama'")
        owner = conn.execute("INSERT INTO users(username,password_hash,role) VALUES (?,?,'staff')",
                             ("e2e-" + uuid4().hex, "disabled")).lastrowid
        token = deps.issue_session(conn, owner)
        conn.commit()
        model = run.get_model_chain(conn)[0]
        require(model.provider != "mock" and model.model and model.base_url, "没有可用的真实模型配置")
    return owner, token


def _safe_error(value):
    """Never export raw request/response JSON, credentials, paths or model output."""
    text = str(value or "").strip()
    if not text:
        return ""
    if text.startswith(('{', '[')):
        try:
            detail = json.loads(text)
            response = detail.get("response") or {}
            codes = [detail.get("http_status"), response.get("code") if isinstance(response, dict) else None]
            text = " ".join([str(detail.get("message") or "")] + [f"code={n}" for n in codes if type(n) is int])
        except (ValueError, AttributeError):
            return "[结构化错误已隐藏]"
    text = re.sub(r"(?i)(?:authorization|bearer|api[ _-]?key|token|cookie|password|secret|密钥|令牌|密码|鉴权|请求体|响应体|报文|原文).*", "[已隐藏]", text, flags=re.S)
    text = re.sub(r"(?i)(?:https?://|data:|[a-z]:[\\/]|/\w+/)\S+|\S+@\S+|\d{7,}", "[已隐藏]", text)
    text = re.sub(r"\b(?:CONNECTION_ERROR|MODEL_REQUEST_FAILED|TIMEOUT|HTTP_\d{3}|ConnectError|ReadTimeout)\b|[a-zA-Z0-9_+=./-]{12,}",
                  lambda m: m[0] if m[0] in {"CONNECTION_ERROR", "MODEL_REQUEST_FAILED", "TIMEOUT", "ConnectError", "ReadTimeout"} or re.fullmatch(r"HTTP_\d{3}", m[0]) else "[已隐藏]", text)
    return " ".join(text.split())[:360]


def _diagnostics(conn, report, first_call):
    rid = report.get("run_id")
    row = conn.execute("SELECT status,error,duration_ms,result_json FROM runs WHERE id=?", (rid,)).fetchone()
    if row:
        report["run"] = dict(status=row["status"], error=_safe_error(row["error"]), duration_ms=row["duration_ms"])
        try:
            issues = json.loads(row["result_json"] or "{}").get("issues") or []
            report["issues"] = [_safe_error(item) for item in issues]
        except (ValueError, AttributeError):
            report["issues_error"] = "result_json 无法解析"
    report["run_steps"] = [{**dict(r), "error": _safe_error(r["error"])} for r in conn.execute(
        "SELECT step,status,duration_ms,tokens,error FROM run_steps WHERE run_id=? ORDER BY id", (rid,))]
    # No run_id on this table. The clone is private and its historical rows predate first_call.
    report["chanmama_calls"] = [dict(endpoint=r["endpoint"] if re.fullmatch(r"[a-z_:]+", r["endpoint"]) else "gateway",
                                     status=r["status"], duration_ms=r["duration_ms"], error=_safe_error(r["error"]))
        for r in conn.execute("SELECT endpoint,status,duration_ms,error FROM chanmama_calls WHERE id>? ORDER BY id", (first_call,))]


@contextmanager
def _capture_run(conn, report, out):
    first = conn.execute("SELECT COALESCE(MAX(id),0) FROM chanmama_calls").fetchone()[0]
    try:
        yield
    finally:
        failed = sys.exc_info()[0] is not None
        try:
            _diagnostics(conn, report, first)
            report["artifacts"] = sorted(p.name for p in out.iterdir() if p.is_file())
            (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception as exc:
            report["diagnostics_error"] = type(exc).__name__
            if not failed:
                raise CheckFailed("诊断快照保存失败") from exc


@contextmanager
def _single_attempt(cm, report):
    # The application does not log every successful detail request. Observe the real
    # transport in this standalone process, not a ledger row or a cache lookup.
    from app.chanmama import product_details as details
    from app.board import render
    render_board = render.render_board
    send = cm._request_with_retry
    fetch = cm.fetch_basic_info
    apply = details.apply_basic
    evidence = {}
    trace = report["basic_info_trace"] = {"fetch_count": 0, "status": "not_called", "applied": False}
    requests = report["request_trace"] = []

    def once(sender, url, **kwargs):
        kwargs["max_retries"] = 2
        api = (kwargs.get("json") or {}).get("api")
        if not api:
            return send(sender, url, **kwargs)
        item = {"endpoint": api, "stage": len(report["stages"]), "ok": False}
        requests.append(item)
        start = time.perf_counter()
        try:
            response = send(sender, url, **kwargs)
            item["http_status"] = response.status_code
            try:
                body = response.json()
            except ValueError:
                return response
            if isinstance(body, dict):
                code = body.get("code")
                item["code"] = code if type(code) is int else None
                item["ok"] = response.status_code == 200 and code == 0
                if item["ok"] and item["stage"] == 3 and api in cm.DETAIL_SINGLE_ATTEMPT_APIS:
                    evidence[api] = body  # memory only; never serialize the gateway payload
            return response
        except Exception as exc:
            item["error"] = type(exc).__name__
            raise
        finally:
            item["duration_ms"] = round((time.perf_counter() - start) * 1000)

    def basic(*args, **kwargs):
        if len(report["stages"]) != 3:
            return fetch(*args, **kwargs)
        trace.update(fetch_count=trace["fetch_count"] + 1, allow_live=kwargs.get("allow_live", True))
        try:
            result = fetch(*args, **kwargs)
        except Exception as exc:
            trace.update(status="exception", error=type(exc).__name__)
            raise
        fields = [key for key in ("main_image", "good_rate", "shop_score", "filing_no", "product_link") if result.get(key)]
        trace.update(status="cache" if result.get("_from_cache") else "returned" if fields else "empty", fields=fields)
        evidence["basic_fields"] = result
        return result

    def applied(product, basic, **kwargs):
        ok = apply(product, basic, **kwargs)
        if len(report["stages"]) == 3 and basic is evidence.get("basic_fields"):
            trace["applied"] = bool(ok)
            trace["written_fields"] = [k for k in trace.get("fields", []) if
                (product.field_meta.get(k) or {}).get("source") == "chanmama_api:product_basic_info"]
        return ok

    def rendered(result, selection):
        if len(report["stages"]) == 3:
            evidence["display_image"] = render._url(selection.primary.main_image)
        return render_board(result, selection)

    with patch.object(cm, "_request_with_retry", once), patch.object(cm, "fetch_basic_info", basic), \
            patch.object(details, "apply_basic", applied), patch.object(render, "render_board", rendered):
        yield evidence


def _verify_details(report, evidence, primary):
    from app.chanmama import product_details as details
    trace = report["basic_info_trace"]
    def payload(api):
        return details.response_data(evidence.get(api)) or {}
    basic = evidence.get("basic_fields", {})
    profile = details._profile(payload(details.ORDER))
    metrics = details._metrics(payload(details.CHANNEL))
    authors = details._authors(payload(details.AUTHORS))
    checks = {
        "product_basic_info": trace["fetch_count"] == 1 and trace.get("allow_live") and trace["status"] == "returned"
            and trace["applied"] and bool(payload("product_basic_info"))
            and any(basic.get(k) and basic[k] == primary.get(k) for k in ("main_image", "good_rate", "shop_score")),
        details.ORDER: bool(profile) and primary.get("single_product_audience") == profile,
        details.CHANNEL: bool(metrics) and (primary.get("channel_metrics") or {}).get("metrics") == metrics,
        details.AUTHORS: bool(authors.get("rows")) and primary.get("commerce_authors") == authors["rows"]
            and primary.get("commerce_author_summary") == authors.get("summary"),
    }
    failed = []
    for api, matches in checks.items():
        item = report["details"][api]
        item["matched"] = bool(matches)
        if not (item["attempts"] == item["successes"] == 1 and not item["errors"] and matches):
            failed.append(api)
    require(not failed, "缺少本轮详情请求或有效回填：" + ", ".join(failed))


class Ledger:
    def __init__(self, conn, report):
        from app.chanmama import client as cm
        self.cm, self.conn, self.report = cm, conn, report
        self.run_id = None
        self.balance = self.read()
        report["initial_balance"] = str(self.balance)
        print("初始积分:", self.balance)
        require(self.balance >= Decimal(str(cm.low_credit_threshold(conn))), "低于账户保护阈值")

    def read(self):
        snap = self.cm.credit_snapshot(self.conn, ttl=0, force=True) or {}
        require(snap.get("total") is not None, "余额不可用，不继续消费")
        return Decimal(str(snap["total"]))

    @contextmanager
    def stage(self, name, *, details=()):
        entry = {"stage": name, "ok": False, "reconciled": False}
        self.report["stages"].append(entry)
        start = self.conn.execute("SELECT COALESCE(MAX(id),0) FROM credits_log").fetchone()[0]
        call_start = self.conn.execute("SELECT COALESCE(MAX(id),0) FROM chanmama_calls").fetchone()[0]
        try:
            yield entry
        finally:
            failed = sys.exc_info()[0] is not None
            try:
                self._settle(entry, start, details, call_start)
            except Exception as exc:
                entry["settlement_error"] = type(exc).__name__
                if not failed:
                    raise
        require(entry["reconciled"] is True, "账户余额与本轮接口账本不一致，停止并人工核查")
        entry["ok"] = True

    def _settle(self, entry, start, details, call_start):
        rows = self.conn.execute("SELECT source,delta FROM credits_log WHERE id>? AND run_id=? AND source<>'baseline' ORDER BY id",
                                 (start, self.run_id)).fetchall()
        entry["calls"] = [dict(row) for row in rows]
        if details:
            self.report["details"] = {}
            for api in details:
                sent = [r for r in self.report["request_trace"] if r["stage"] == 3 and r["endpoint"] == api]
                deltas = [row["delta"] for row in rows if row["source"] == api]
                errors = self.conn.execute("SELECT COUNT(*) FROM chanmama_calls WHERE id>? AND endpoint=? AND status='error'",
                                           (call_start, api)).fetchone()[0]
                self.report["details"][api] = dict(attempts=len(sent), successes=sum(r["ok"] for r in sent),
                                                  errors=errors, credit_rows=len(deltas), deltas=deltas)
        if self.run_id:
            self.report["ledger"] = self.cm.ledger_summary(self.conn, self.run_id)
        after = self.read()
        delta = self.balance - after
        entry.update(balance=str(after), delta=str(delta))
        self.balance = after
        self.report["spent"] = str(Decimal(self.report["initial_balance"]) - after)
        complete = all(row["delta"] is not None for row in rows)
        entry["reconciled"] = complete and sum(Decimal(str(row["delta"])) for row in rows) == delta
        print(entry["stage"], "余额:", after, "阶段扣分:", delta, "接口明细:", entry["calls"], "对账:", entry["reconciled"])


def finished(conn, rid, expected, *, save_board=None):
    from app.workflow import run
    with run._TASKS_LOCK:
        worker = run.TASKS.get(rid)
    if worker:
        worker.join()  # never remove a database while a worker can still write to it
    row = conn.execute("SELECT status,result_json,selection_checkpoint_json FROM runs WHERE id=?", (rid,)).fetchone()
    if row and save_board is not None:
        html = json.loads(row["result_json"] or "{}").get("dashboard_html")
        if isinstance(html, str) and html.strip():
            save_board.write_text(html, encoding="utf-8")
    require(row and row["status"] == expected, "工作流未达到目标状态：" + (row["status"] if row else "missing"))
    return row


def lock_candidate(rid, owner, checkpoint):
    from app.workflow import confirmation
    for row in checkpoint["candidates"]:
        product = row["product"]
        if product.get("selection_status") == "reference" or len(product.get("promotion_id") or "") != 32:
            continue
        try:
            return confirmation.claim_confirmation(rid, owner, row["candidate_id"], {"actual_price": PRICE})
        except confirmation.ConfirmationError as exc:
            if exc.code not in {"SELECTION_ADMISSION_BLOCKED", "SELECTION_OUTSIDE_PRICE_RANGE"}:
                raise
    raise CheckFailed("没有通过复核且可按模拟价格锁定的候选")


class Images(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.sources = []
        self.feed(html)
        self.close()

    def handle_starttag(self, tag, attrs):
        if tag == "img" and dict(attrs).get("src"):
            self.sources.append(dict(attrs)["src"])


def verify_board(result, entry, cid, *, display_image=None):
    from app.board.render import _product_card, _MISSING
    from app.workflow.products import Product
    selection = result["selection"]
    raw = selection["primary"]
    p = Product(**{k: v for k, v in raw.items() if k in Product.__dataclass_fields__})
    card = _product_card(p, "主推", True)
    values = {m["k"]: m["v"] for m in card["metrics"]}
    actual = p.field_meta.get("actual_price", {})
    html = result["dashboard_html"]
    images = Images(html).sources
    metrics = (p.channel_metrics or {}).get("metrics", {})
    fans = (p.commerce_author_summary.get("带货达人分布") or {}).get("达人粉丝量级分布")
    earn = result["extras"]["primary_gate"]["earn"]["reason"]
    checks = {
        "locked_candidate": selection["confirmed_candidate_id"] == cid,
        "price": actual.get("value") == PRICE == p.actual_price and actual.get("status") == "verified_external"
                 and values["到手价"] == f"{PRICE} 元" and str(PRICE) in html,
        "primary_image": bool(card["img"] and (display_image or card["img"]) in images),
        "shop_score": bool(p.shop_score and float(p.shop_score) > 0),
        "good_rate": bool(p.good_rate and float(str(p.good_rate).rstrip("%％")) > 0),
        "earn": bool(earn and "佣金率缺失或异常" not in earn),
        "public_rate": (values["常规佣金率"] == _MISSING if not p.public_commission_rate else
                        values["常规佣金率"].rstrip("%") == str(p.public_commission_rate).rstrip("%％")),
        "activity_rate": values["活动/蝉选高佣率"].endswith("%"),
        "audience": p.order_profile_status == "returned" and bool(p.single_product_audience),
        "author_share": metrics.get("达人号销售额占比") not in (None, "", [], {}),
        "commerce_authors": bool(p.commerce_authors), "fans": bool(fans),
        "summary": bool(fans and result["extras"].get("commerce_author_summary") == p.commerce_author_summary),
        "validation": not result.get("issues"),
    }
    entry.update(checks=checks, image_count=len(images), author_rows=len(p.commerce_authors),
                 channel_fields=len(metrics), tokens=result.get("total_tokens"))
    failed = [key for key, passed in checks.items() if not passed]
    require(not failed, "看板验收未通过：" + ", ".join(failed))
    return sorted(images)


def verify_pack(payload):
    with ZipFile(BytesIO(payload)) as archive:
        require(archive.testzip() is None, "ZIP CRC 错误")
        for plan in "ABC":
            def read(file):
                return archive.read(f"{plan}/{file}").decode("utf-8-sig")
            content = json.loads(read("draft_content.json"))
            meta = json.loads(read("draft_meta_info.json"))
            manifest = json.loads(read("timeline_manifest.json"))
            require(content["id"] == meta["draft_id"] and content["tracks"] and manifest["plan"] == plan,
                    f"方案 {plan} 草稿结构异常")
            cues = re.split(r"\n\s*\n", read("subtitles.srt").strip())
            require(len(cues) == len(manifest["segments"]) == 5, f"方案 {plan} 字幕段数异常")
            for i, (cue, seg) in enumerate(zip(cues, manifest["segments"]), 1):
                start, end = seg["start"] // 1000000, (seg["start"] + seg["duration"]) // 1000000
                expected = f"00:00:{start:02},000 --> 00:00:{end:02},000"
                lines = cue.splitlines()
                require(lines[:2] == [str(i), expected] and end > start and len(lines) > 2 and
                        "".join(lines[2:]).strip() == "".join(seg["line"].splitlines()).strip(), f"方案 {plan} 字幕异常")


def edit_and_export(conn, token, rid, before, cid, images, out, entry):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.workflow import router as workflow
    from app.history import router as history
    app = FastAPI()
    for router in (workflow.router, history.router):
        app.include_router(router, prefix="/api")
    url = f"/api/runs/{rid}"
    with TestClient(app, headers={"Authorization": "Bearer " + token}) as client:
        response = client.post(url + "/partial-edit", json={"target": "template_a",
            "instruction": "仅改第一段花字为一句更口语的短句，保持所有标题、表格、时间与字段不变，不新增报价或功效。"})
        detail_msg = ""
        if response.status_code != 200:
            try:
                d = response.json().get("detail")
                if isinstance(d, dict):
                    detail_msg = f" ({d.get('code', '')}: {d.get('issues') or d.get('hits') or d.get('message') or ''})"
            except Exception:
                pass
        require(response.status_code == 200, f"局部改稿失败 HTTP {response.status_code}{detail_msg}")
        record = response.json()["edit_record"]
        require(record["model_used"] and record["model_used"] != "mock", "局部改稿未使用真实模型")
        entry["edit_tokens"] = record["tokens"]
        after = json.loads(finished(conn, rid, "success")["result_json"])
        require(after["outputs"]["edit_list_A"] != before["outputs"]["edit_list_A"] and
                after["dashboard_html"] != before["dashboard_html"], "改稿未生效或未重渲染")
        require(after["selection"] == before["selection"] and all(after["outputs"][key] == before["outputs"][key]
                for key in ("script_final", "edit_list_B", "edit_list_C", "shooting_guide")) and
                after["extras"].get("video_benchmarks") == before["extras"].get("video_benchmarks"), "非目标资产发生变化")
        require(verify_board(after, entry, cid) == images, "重渲染后图片发生变化")
        (out / "board.html").write_text(after["dashboard_html"], encoding="utf-8")
        pack = client.get(url + "/jianying-pack", params={"plan": "all"})
        require(pack.status_code == 200 and "application/zip" in pack.headers.get("content-type", ""), "ZIP 导出失败")
        verify_pack(pack.content)
        (out / "jianying-all.zip").write_bytes(pack.content)
        entry["validated_plans"] = list("ABC")


def verify(args, work, db, out, report):
    require(args.live and args.confirm_spend and not args.dry_run, "缺少消费授权")
    source = args.source_db.resolve(strict=True)
    copy_db(source, db)
    restrict_database(db)
    owner, token = prepare(db, source)
    from app.db.base import connect
    from app.chanmama import client as cm, permissions, product_details as details
    from app.workflow import confirmation, run, router as workflow
    from app.workflow.inputs import RunInput
    with closing(connect()) as conn, _capture_run(conn, report, out), _single_attempt(cm, report) as evidence:
        ledger = Ledger(conn, report)
        rights = permissions.current_snapshot(conn, cm.resolve_key(conn)[0])
        needed = ("product_basic_info", details.ORDER, details.CHANNEL, details.AUTHORS)
        for api in needed:
            require(permissions.permits(rights, api, days=30 if api in needed[2:] else None), "缺少接口权限：" + api)
        with ledger.stage("1 实时选品") as entry:
            inp = RunInput(selection_mode="two_stage", category=args.category, category_explicit="1",
                           data_source_mode="chanmama", reuse_cache="0", rank_period="week", selection_scenario="短视频")
            rid = workflow.create_run(inp, {"id": owner, "role": "staff"})["run_id"]
            ledger.run_id = report["run_id"] = rid
            checkpoint = json.loads(finished(conn, rid, confirmation.AWAITING)["selection_checkpoint_json"])
            source_info = checkpoint["data_source"]
            entry.update(plan=checkpoint["decision"]["plan"], candidates=len(checkpoint["candidates"]))
            require(entry["candidates"] and entry["plan"] in {"A", "B", "PENDING"} and checkpoint["allow_primary_live"]
                    and source_info["source"] == "chanmama" and not source_info["from_cache"], "未获得有效实时候选")
        require(entry["calls"], "实时选品缺少调用账本")
        with ledger.stage("2 模拟人工锁价") as entry:
            inputs, confirmed = lock_candidate(rid, owner, checkpoint)
            cid = confirmed["confirmed_candidate_id"]
            chosen = next(x["product"] for x in confirmed["candidates"] if x["candidate_id"] == cid)
            require(chosen["field_meta"]["actual_price"]["value"] == PRICE, "锁价失败")
            entry["simulated_price"] = PRICE
        with ledger.stage("3 主推详情与全案", details=needed) as entry:
            run.start_confirmed_run(rid, owner, inputs, confirmed)
            row = finished(conn, rid, "success", save_board=out / "before-edit.html")
            result = json.loads(row["result_json"])
            primary = result["selection"]["primary"]
            require(primary["promotion_id"] == chosen["promotion_id"], "主推商品漂移")
            images = verify_board(result, entry, cid, display_image=evidence.get("display_image"))
        try:
            _verify_details(report, evidence, primary)
        except CheckFailed:
            entry["ok"] = False
            raise
        evidence.clear()
        with ledger.stage("4 局部改稿及剪映导出") as entry:
            edit_and_export(conn, token, rid, result, cid, images, out, entry)
        report["spent"] = str(Decimal(report["initial_balance"]) - ledger.balance)
        report["ok"] = True


def main(argv=None):
    args = options(argv)
    out = None
    report = {"ok": False, "stages": [], "price_source": "simulated manual verification"}
    try:
        temp = Path(tempfile.gettempdir()).resolve()
        require(not temp.is_relative_to(ROOT), "系统临时目录位于仓库内")
        with tempfile.TemporaryDirectory(prefix="wb-verify-db-", dir=temp) as folder:
            work = Path(folder).resolve()
            db = isolate(work)
            if not args.live:
                dry_run(work, db)
                return 0
            parent = (args.output_dir or temp).resolve()
            require(not parent.is_relative_to(ROOT), "禁止输出到仓库内")
            parent.mkdir(parents=True, exist_ok=True)
            out = Path(tempfile.mkdtemp(prefix="wb-verify-results-", dir=parent))
            verify(args, work, db, out, report)
        return 0
    except Exception as exc:
        report["ok"] = False
        report["error"] = _safe_error(exc) if isinstance(exc, CheckFailed) else type(exc).__name__
        print("FAIL:", report["error"], file=sys.stderr)
        return 1
    finally:
        if out:
            print("保留输出目录（模拟核实价，仅供验收）:", out)
            (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
            for file in sorted(out.iterdir()):
                print(file.resolve())
            print("PASS" if report["ok"] else "未完成，仅保留已生成的产物")


if __name__ == "__main__":
    raise SystemExit(main())
