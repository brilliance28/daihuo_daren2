# -*- coding: utf-8 -*-
"""Offline two-stage smoke: real SQLite/orchestration/validation, fixture model replies."""
import html
import importlib.util
import json
import sqlite3
import sys
import threading
import time
import types
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal, get_args, get_origin
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def forbidden(*args, **kwargs):
    raise AssertionError("offline test forbids external I/O")


def audit(event, args):
    if event in ("socket.connect", "socket.getaddrinfo", "socket.sendto"):
        host = args[1][0] if event != "socket.getaddrinfo" and isinstance(args[1], tuple) else args[0]
        if host not in ("127.0.0.1", "::1", "localhost", None):
            forbidden()


sys.addaudithook(audit)


def shim(name, **attrs):
    module = types.ModuleType(name)
    vars(module).update(attrs)
    sys.modules[name] = module
    return module


if importlib.util.find_spec("httpx") is None:
    shim("httpx", Client=forbidden, AsyncClient=forbidden)
if importlib.util.find_spec("cryptography") is None:
    shim("cryptography", __path__=[])
    shim("cryptography.fernet", Fernet=forbidden)
if importlib.util.find_spec("pydantic") is None:
    class BaseModel:
        def __init_subclass__(cls):
            cls.model_fields = cls.__annotations__

        def __init__(self, **values):
            self.model_fields_set = set(values)
            for name, annotation in self.model_fields.items():
                default = getattr(type(self), name, None)
                value = values[name] if name in values else default() if callable(default) else default
                if get_origin(annotation) is Literal and value not in get_args(annotation):
                    raise ValueError(name)
                setattr(self, name, value)

        def model_dump(self):
            return {key: getattr(self, key) for key in self.model_fields}

        def model_copy(self, *, update):
            result = type(self)(**{**self.model_dump(), **update})
            result.model_fields_set = self.model_fields_set | set(update)
            return result

    shim("pydantic", BaseModel=BaseModel,
         Field=lambda default=None, default_factory=None, **_: default_factory or default)
if importlib.util.find_spec("fastapi") is None:
    class HTTPException(Exception):
        def __init__(self, status_code, detail):
            self.status_code, self.detail = status_code, detail

    class Router:
        def route(self, *args, **kwargs):
            return lambda fn: fn
        get = post = route

    shim("fastapi", __path__=[], APIRouter=Router, Depends=lambda dep: dep, Query=lambda default=None, **_: default,
         Request=object, HTTPException=HTTPException)
    shim("fastapi.responses", HTMLResponse=lambda content, headers: types.SimpleNamespace(body=content.encode()))

FALLBACK_TEMPLATE = importlib.util.find_spec("jinja2") is None or importlib.util.find_spec("markupsafe") is None
if FALLBACK_TEMPLATE:
    if importlib.util.find_spec("markupsafe") is None:
        shim("markupsafe", Markup=str, escape=html.escape)
    if importlib.util.find_spec("jinja2") is None:
        class TemplateBoundary:
            def __init__(self, **kwargs):
                pass

            def get_template(self, name):
                return self

            def render(self, ctx):
                # Exercise all real board context construction; substitute only the template engine.
                return "<html>" + html.escape(json.dumps(ctx, ensure_ascii=False)) + "</html>"

        shim("jinja2", Environment=TemplateBoundary, FileSystemLoader=lambda path: path,
             select_autoescape=lambda *args: True)

from fastapi import HTTPException
from app import deps
from app.config import settings
from app.db import base
from app.chanmama import client as cm
from app.history import router as history
from app.llm import client as llm
from app.workflow import confirmation, run, router as workflow
from app.workflow.inputs import RunInput, TEST_CANDIDATES_JSON
from app.workflow.products import Product
from tools.fake_llm import fake_chat

OWNER = {"id": 101, "role": "staff"}
ADMIN = {"id": 102, "role": "admin"}
MAIN = "珀莱雅水感舒缓修护精华液"


class TwoStageSmoke(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="wb-confirm-")
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        conf = patch.multiple(settings, data_dir=root, db_path=root / "test.db",
                              fernet_key_file=root / "fernet", jwt_secret_file=root / "jwt")
        conf.start()
        self.addCleanup(conf.stop)
        with closing(base.connect()) as db, db:
            db.executescript(base.SCHEMA)
            db.execute("INSERT INTO runs (id,user_id,status,result_json) VALUES (1,101,'success','{}')")
            base.ensure_schema(db)
            base.ensure_schema(db)
            db.execute("INSERT INTO api_keys(label,provider,model,is_active) VALUES ('fixture','mock','fixture',1)")
            db.execute("INSERT INTO banned_words(word,category,replacement,is_active) VALUES ('offline-red','C', '',1)")
        self.calls = []
        self.red = False
        self.decimal = False
        self.takeoffs = []
        self.patch(llm, "chat", self.chat)
        self.patch(cm.ChanmamaClient, "_post", forbidden)
        self.patch(run, "_download_image_uri", forbidden)

    def patch(self, obj, attr, value):
        p = patch.object(obj, attr, value)
        p.start()
        self.addCleanup(p.stop)

    async def chat(self, cfg, messages, **kwargs):
        user = messages[-1]["content"]
        self.calls.append(user.splitlines()[0])
        result = await fake_chat(cfg, messages)
        if self.decimal:
            result.text = result.text.replace("到手价：129元", "活动价格以页面为准").replace("到手价 129 元", "活动以页面为准")
            result.text = result.text.replace("到手价：189元", "活动以页面为准").replace("到手价：159元", "活动以页面为准")
        if self.red and user.startswith("请审校以下口播脚本草稿"):
            payload = json.loads(result.text)
            payload["script_final"] += " offline-red"
            result.text = json.dumps(payload, ensure_ascii=False)
        return result

    def candidate_source(self, mode, inp, conn, **kwargs):
        self.takeoffs.append(mode)
        shared = dict(category="美妆护肤", commission_rate="25%", public_commission_rate="25%",
                      search_commission_status="returned", chanxuan_commission_rate="50%", stat_period="week",
                      activity_commission_rate=50, public_commission_amount="12.50", jx_status=2,
                      activity_commission_source="jx_cos_ratio", sales_amount_7d="50000", video_count_7d=8,
                      author_channel_sales_7d="50000", author_count_7d=6, shop_score=4.8, good_rate=99,
                      price=129, detail_url="https://example.invalid/item", service_guarantees=["运费险"])
        return cm.ChanmamaResult(products=[Product("试用乳液", promotion_id="fixture-one",
                                                   **{**shared, "sales_amount_7d": "200000"}),
                                           Product(MAIN, promotion_id="fixture-two", **shared)])

    def idle(self, rid):
        with run._TASKS_LOCK:
            worker = run.TASKS.get(rid)
        if worker:
            worker.join(10)
            self.assertFalse(worker.is_alive())

    def row(self, rid):
        with closing(base.connect()) as db:
            return db.execute("SELECT * FROM runs WHERE id=?", (rid,)).fetchone()

    def pause(self):
        self.patch(cm, "resolve_candidates", self.candidate_source)
        inp = RunInput(selection_mode="two_stage", reuse_cache="1", filter_price_range="50-150元",
                       selection_scenario="短视频")
        rid = workflow.create_run(inp, OWNER)["run_id"]
        self.idle(rid)
        row = self.row(rid)
        self.assertEqual(row["status"], confirmation.AWAITING, row["error"])
        return rid, row["selection_checkpoint_json"]

    def read(self, rid):
        with closing(base.connect()) as db:
            return history.get_result(rid, OWNER, db)

    def assert_error(self, status, code, fn, *args):
        with self.assertRaises(HTTPException) as error:
            fn(*args)
        self.assertEqual((error.exception.status_code, error.exception.detail["code"]), (status, code))

    def confirm(self, rid, cid, user=OWNER, **kwargs):
        return workflow.confirm_selection(rid, workflow.ConfirmSelectionIn(candidate_id=cid, **kwargs), user)

    def assert_unavailable(self, rid):
        with closing(base.connect()) as db:
            self.assert_error(404, "BOARD_NOT_AVAILABLE", history.download_board, rid, OWNER, db)
        self.assertFalse(self.read(rid)["board_available"])

    def test_pause_rollback_then_complete(self):
        self.decimal = True
        rid, checkpoint = self.pause()
        self.assertEqual(self.calls, [])
        self.assertNotIn(rid, run.TASKS)
        self.assert_unavailable(rid)
        pending = self.read(rid)["result"]["selection"]
        first, second = pending["candidates"]
        self.assertEqual(second["full_name"], MAIN)
        self.assertEqual(pending["effective_conditions"]["price_range"]["source"], "user_override")
        for candidate in (first, second):
            self.assertEqual(candidate["commission_gap_percentage_points"], 25)
            self.assertIn("有效期未返回", candidate["commission_gap_risk_notice"])
            self.assertEqual(len(candidate["manual_checklist"]), 5)
            self.assertEqual(candidate["actual_price"], None)
            self.assertTrue(candidate["detail_url"].startswith("https://"))
        with closing(base.connect()) as db:
            self.assertEqual(history.list_runs(confirmation.AWAITING, None, 50, ADMIN, db)[0]["id"], rid)
            detail = history.get_run(rid, ADMIN, db)
            self.assertEqual(detail["status"], confirmation.AWAITING)
            self.assertNotIn("selection_checkpoint_json", detail)
        self.assert_error(403, "RUN_NOT_OWNED", self.confirm, rid, first["candidate_id"], ADMIN)
        self.assert_error(409, "INVALID_SELECTION_CANDIDATE", self.confirm, rid, "wrong")
        self.assert_error(409, "TWO_STAGE_RETRY_DISABLED", workflow.retry_run, rid, None, OWNER)
        for fields in ({"promotion_id": "overwrite"}, {"total_stock": False}, {"high_commission_expiry": "2027-99-01"}):
            with self.assertRaises(HTTPException) as e:
                self.confirm(rid, first["candidate_id"], verified_fields=fields)
            self.assertEqual(e.exception.status_code, 422)
        with self.assertRaises(HTTPException) as err:
            self.confirm(rid, first["candidate_id"], verified_fields={"actual_price": 151})
        self.assertEqual(err.exception.detail["code"], "SELECTION_OUTSIDE_PRICE_RANGE")
        self.assertEqual(self.row(rid)["selection_checkpoint_json"], checkpoint)
        self.assertEqual(self.row(rid)["status"], confirmation.AWAITING)
        fields = {"actual_price": 129.50, "total_stock": 0, "high_commission_expiry": "2027-09-02",
                  "filing_no": "TEST-FILING-01", "shop_score": 4.8, "product_score": 4.7,
                  "merchant_score": 4.6, "logistics_score": 4.9}
        barrier = threading.Barrier(2)

        def submit():
            barrier.wait(5)
            try:
                return self.confirm(rid, second["candidate_id"], verified_fields=fields)["run_id"]
            except HTTPException as exc:
                return exc.detail["code"]

        with ThreadPoolExecutor(2) as pool:
            self.assertCountEqual(list(pool.map(lambda _: submit(), range(2))), [rid, "RUN_NOT_AWAITING_CONFIRMATION"])
        self.idle(rid)
        row = self.row(rid)
        self.assertEqual(row["status"], "success", row["error"])
        self.assertNotIn(rid, run.TASKS)
        response = self.read(rid)
        self.assertTrue(response["board_available"])
        selection = response["result"]["selection"]
        self.assertEqual(selection["effective_conditions"], pending["effective_conditions"])
        primary = selection["primary"]
        self.assertEqual(primary["full_name"], MAIN)
        for key, value in fields.items():
            self.assertEqual(primary["field_meta"][key], {"value": value, "status": "verified_external", "source": "manual_verify"})
        self.assertEqual(primary["manual_checklist"][1]["value"], 0)
        self.assertNotIn("有效期未返回", primary["commission_gap_risk_notice"])
        self.assertEqual(selection["backups"][0]["detail_url"], first["detail_url"])
        # effective_conditions 在结构化结果中延续（包 4 筛选条件及来源）
        self.assertIsInstance(selection["effective_conditions"], dict)
        self.assertIn("price_range", selection["effective_conditions"])
        with closing(base.connect()) as db:
            board = history.download_board(rid, OWNER, db).body.decode()
        # 看板 HTML 断言基于真实 board.html.j2 实际渲染的文本/占位
        self.assertIn("珀莱雅水感舒缓修护精华液", board)
        self.assertIn("129.5", board)
        self.assertIn("已人工核实", board)
        self.assertIn("TEST-FILING-01", board)
        self.assertIn("请核实活动适用性与到期日", board)
        result = json.loads(row["result_json"])
        self.assertTrue(all(result["outputs"].get(key) for key in ("script_final", "shooting_guide", "edit_list_A", "edit_list_B", "edit_list_C")))
        self.assertEqual(len(self.calls), 8)
        self.assertEqual(self.takeoffs, ["sample"])
        self.assert_error(409, "RUN_NOT_AWAITING_CONFIRMATION", self.confirm, rid, second["candidate_id"])

    def test_real_red_gate_blocks_board_even_with_stale_html(self):
        self.red = True
        rid, _ = self.pause()
        cid = self.read(rid)["result"]["selection"]["candidates"][1]["candidate_id"]
        self.confirm(rid, cid)  # omitted verified_fields
        self.idle(rid)
        row = self.row(rid)
        self.assertEqual(row["status"], "validation_failed", row["error"])
        self.assertIn("终检仍命中", row["error"])
        self.assertNotIn(rid, run.TASKS)
        data = json.loads(row["result_json"])
        self.assertEqual(data["dashboard_html"], "")
        data["dashboard_html"] = "<html>stale board</html>"
        with closing(base.connect()) as db, db:
            db.execute("UPDATE runs SET result_json=? WHERE id=?", (json.dumps(data), rid))
        self.assert_unavailable(rid)
        self.assertIsNone(self.read(rid)["result"])

    def test_legacy_default_and_migration(self):
        self.assertIsNone(self.row(1)["selection_checkpoint_json"])
        self.assertEqual(self.row(1)["status"], "success")
        inp = RunInput(candidate_products=TEST_CANDIDATES_JSON, reference_brand="珀莱雅")
        self.assertNotIn("selection_mode", inp.start_context())
        with self.assertRaises(ValueError):
            RunInput(selection_mode="bad")
        self.assert_error(422, "INVALID_SELECTION_SCOPE", workflow.create_run,
                          RunInput(selection_mode="two_stage", query_scope="trend"), OWNER)
        rid = workflow.create_run(inp, OWNER)["run_id"]
        self.idle(rid)
        row = self.row(rid)
        self.assertEqual(row["status"], "success", row["error"])
        self.assertEqual(len(self.calls), 9)
        self.assertIsNone(row["selection_checkpoint_json"])
        self.assertNotIn("selection", self.read(rid)["result"])

    def test_cached_admission_rejects_before_claim_and_start_failure_cleans_up(self):
        with closing(base.connect()) as db, db:
            db.execute("INSERT INTO settings VALUES ('data_source_mode','chanmama')")
            now = time.time()
            for pid, number in (("fixture-one", ""), ("fixture-two", "TEST-FILING")):
                db.execute("INSERT INTO chanmama_cache VALUES (?,?,?,?)",
                           (cm.basic_info_cache_key(pid), json.dumps({"filing_no": number, "shop_score": 4.8,
                                                                         "category_id": "30655" if pid == "fixture-one" else ""}),
                            now, now + 600))
        self.patch(cm, "credit_snapshot", forbidden)
        rid, original = self.pause()
        first, second = self.read(rid)["result"]["selection"]["candidates"]
        self.assert_error(409, "SELECTION_ADMISSION_BLOCKED", self.confirm, rid, first["candidate_id"])
        self.assertEqual(self.row(rid)["selection_checkpoint_json"], original)
        self.assertEqual(self.row(rid)["status"], confirmation.AWAITING)
        with patch.object(threading.Thread, "start", side_effect=RuntimeError("fixture")):
            self.assert_error(503, "RUN_DISPATCH_FAILED", self.confirm, rid, second["candidate_id"])
        self.assertEqual(self.row(rid)["status"], "failed")
        self.assertNotIn(rid, run.TASKS)
        self.assertEqual(self.calls, [])

    def test_realtime_confirmation_only_enriches_locked_primary(self):
        self.decimal = True  # fixture model must not quote the unrelated seed prices
        from app.chanmama import permissions as perm, product_details as details
        with closing(base.connect()) as db, db:
            db.execute("INSERT INTO settings VALUES ('data_source_mode','chanmama')")
            perm.store_snapshot(db, "fixture-key", {"rights": {details.ORDER: {}}})
        self.patch(cm, "credit_snapshot", lambda *args, **kwargs: None)
        self.patch(cm, "_live_config", lambda conn: {"api_key": "fixture-key"})

        def live_candidates(*args, **kwargs):
            result = self.candidate_source(*args, **kwargs)
            result.source = "chanmama"
            for p in result.products:
                p.product_id = "3632234840075719990" if p.promotion_id == "fixture-two" else "3632234840075719991"
            return result

        queries = []

        def fake_post(client, cfg, api, query, *args):
            queries.append((api, query))
            data = ({"商品": {"备案号": "API-FILING"}} if api == "product_basic_info" else
                    {"成交画像": {"买家性别": {"女": "80%"}}})
            return {"code": 0, "data": {"data": data}}

        self.patch(cm, "resolve_candidates", live_candidates)
        self.patch(cm.ChanmamaClient, "_post", fake_post)
        for attempt in range(2):
            inp = RunInput(selection_mode="two_stage", filter_price_range="50-150元", selection_scenario="短视频")
            rid = workflow.create_run(inp, OWNER)["run_id"]
            self.idle(rid)
            self.assertEqual(self.row(rid)["status"], confirmation.AWAITING, self.row(rid)["error"])
            self.assertEqual(len(queries), attempt * 2)
            chosen = self.read(rid)["result"]["selection"]["candidates"][1]
            self.confirm(rid, chosen["candidate_id"], verified_fields={"filing_no": "MANUAL-FILING", "actual_price": 129.5})
            self.idle(rid)
            row = self.row(rid)
            self.assertEqual(row["status"], "success", row["error"])
            primary = json.loads(row["result_json"])["outputs"]["selection"]["primary"]
            self.assertEqual(primary["filing_no"], "MANUAL-FILING")
            self.assertEqual(primary["order_profile_status"], "returned")
        self.assertEqual(queries, [("product_basic_info", {"promotion_id": "fixture-two"}),
                                   (details.ORDER, {"product_id": "3632234840075719990"})])

    def test_empty_phase_one_snapshot_fetches_primary_details(self):
        self.decimal = True
        with closing(base.connect()) as db, db:
            db.executemany("INSERT OR REPLACE INTO settings VALUES (?,?)", [
                ("data_source_mode", "chanmama"), ("basic_info_backfill", "on"),
                ("chanmama_order_profile", "off"), ("chanmama_channel_metrics", "off"),
                ("chanmama_commerce_authors", "off")])
        self.patch(cm, "credit_snapshot", lambda *a, **kw: None)
        self.patch(cm, "_live_config", lambda conn: {"api_key": "fixture"})
        def candidates(*args, **kw):
            result = self.candidate_source(*args, **kw)
            result.source = "chanmama"
            for p in result.products:
                p.main_image, p.good_rate, p.shop_score = "", None, None
            return result
        self.patch(cm, "resolve_candidates", candidates)
        image = "https://example.invalid/offline.jpg"
        body = {"商品": {"商品主图": image, "备案号": "TEST-FILING"},
                "其他信息": {"好评率": "97.85%", "店铺的体验评分": 4.9, "商品体验分": 4.8}}
        with patch.object(cm.ChanmamaClient, "_post", return_value={"code": 0, "data": {"data": body}}) as post, \
                patch.object(cm, "fetch_basic_info", wraps=cm.fetch_basic_info) as fetch:
            rid = workflow.create_run(RunInput(selection_mode="two_stage", selection_scenario="短视频"), OWNER)["run_id"]
            self.idle(rid)
            self.assertEqual(self.row(rid)["status"], confirmation.AWAITING)
            with closing(base.connect()) as db, db:
                self.assertEqual(run.load_pull_snapshot(db, rid)["basic"], {})
                db.execute("UPDATE run_pulls SET basic_json='null' WHERE run_id=?", (rid,))
                self.assertEqual(run.load_pull_snapshot(db, rid)["basic"], {})
            post.assert_not_called()
            chosen = self.read(rid)["result"]["selection"]["candidates"][1]
            self.confirm(rid, chosen["candidate_id"], verified_fields={"actual_price": 69.9})
            self.idle(rid)
            row = self.row(rid)
            self.assertEqual(row["status"], "success", row["error"])
            self.assertEqual([c.args[0] for c in fetch.call_args_list if c.kwargs.get("allow_live")], ["fixture-two"])
            post.assert_called_once()
            self.assertEqual(post.call_args.args[1:3], ("product_basic_info", {"promotion_id": "fixture-two"}))
            p = json.loads(row["result_json"])["selection"]["primary"]
            self.assertEqual((p["main_image"], p["good_rate"], p["shop_score"], p["product_score"]),
                             (image, "97.85%", 4.9, 4.8))
            self.assertEqual(p["actual_price"], 69.9)

    def test_no_candidate_does_not_pause(self):
        self.patch(cm, "resolve_candidates", lambda *args, **kwargs: cm.ChanmamaResult())
        rid = workflow.create_run(RunInput(selection_mode="two_stage"), OWNER)["run_id"]
        self.idle(rid)
        self.assertEqual(self.row(rid)["status"], "no_qualified_product")
        self.assertEqual(self.calls, [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
