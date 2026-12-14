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
                     "debug_dump_raw": "0", "failover_enabled": "0"}
        conn.executemany("INSERT OR REPLACE INTO settings(key,value) VALUES (?,?)", overrides.items())
        conn.execute("DELETE FROM chanmama_cache")  # isolated clone only: no inherited search or detail hits
        conn.execute("UPDATE api_keys SET max_retries=0 WHERE provider <> 'chanmama'")
        owner = conn.execute("INSERT INTO users(username,password_hash,role) VALUES (?,?,'staff')",
                             ("e2e-" + uuid4().hex, "disabled")).lastrowid
        token = deps.issue_session(conn, owner)
        conn.commit()
        model = run.get_model_chain(conn)[0]
        require(model.provider != "mock" and model.model and model.base_url, "没有可用的真实模型配置")
    return owner, token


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
    def stage(self, name):
        entry = {"stage": name, "ok": False}
        self.report["stages"].append(entry)
        start = self.conn.execute("SELECT COALESCE(MAX(id),0) FROM credits_log").fetchone()[0]
        try:
            yield entry
        finally:
            rows = self.conn.execute("SELECT source,delta FROM credits_log WHERE id>? AND run_id=? AND source<>'baseline' ORDER BY id",
                                     (start, self.run_id)).fetchall()
            entry["calls"] = [dict(row) for row in rows]
            if self.run_id:
                self.report["ledger"] = self.cm.ledger_summary(self.conn, self.run_id)
            after = self.read()
            delta = self.balance - after
            entry.update(balance=str(after), delta=str(delta))
            self.balance = after
            complete = all(row["delta"] is not None for row in rows)
            entry["reconciled"] = complete and sum(Decimal(str(row["delta"])) for row in rows) == delta
            print(name, "余额:", after, "阶段扣分:", delta, "接口明细:", entry["calls"], "对账:", entry["reconciled"])
        require(entry["reconciled"], "账户余额与本轮接口账本不一致，停止并人工核查")
        entry["ok"] = True


def finished(conn, rid, expected):
    from app.workflow import run
    with run._TASKS_LOCK:
        worker = run.TASKS.get(rid)
    if worker:
        worker.join()  # never remove a database while a worker can still write to it
    row = conn.execute("SELECT status,result_json,selection_checkpoint_json FROM runs WHERE id=?", (rid,)).fetchone()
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


def verify_board(result, entry, cid):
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
        "primary_image": bool(p.main_image and card["img"] and card["img"] in images),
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
        require(response.status_code == 200, f"局部改稿失败 HTTP {response.status_code}")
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
    with closing(connect()) as conn:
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
        with ledger.stage("3 主推详情与全案") as entry:
            run.start_confirmed_run(rid, owner, inputs, confirmed)
            result = json.loads(finished(conn, rid, "success")["result_json"])
            require(result["selection"]["primary"]["promotion_id"] == chosen["promotion_id"], "主推商品漂移")
            images = verify_board(result, entry, cid)
            (out / "before-edit.html").write_text(result["dashboard_html"], encoding="utf-8")
        calls = [row["source"] for row in entry["calls"]]
        require(all(calls.count(api) == 1 for api in needed), "主推四项接口未各完成一次记账")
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
        report["error"] = str(exc) if isinstance(exc, CheckFailed) else type(exc).__name__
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
