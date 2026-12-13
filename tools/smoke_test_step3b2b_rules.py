# -*- coding: utf-8 -*-
"""3B-2b offline rule, cache and ownership contracts."""
import sqlite3
import unittest
from dataclasses import replace
from unittest.mock import patch

from app.chanmama import client as cm
from app.config import settings
from app.industry_profiles import use_profile
from app.workflow import qualification as q, rules, run
from app.workflow.inputs import RunInput, merge_run_input, resolve_selection_conditions
from app.workflow.parse_request import extract_by_rules
from app.workflow.products import Product
from app.workflow.selection_plan import select_plan


def item(title="保湿面霜", **changes):
    p = Product(title, category="面部护肤", public_commission_rate="20%", chanxuan_commission_rate="42%",
                search_commission_status="returned", stat_period="week", sales_amount_7d="3w~5w",
                actual_price=100, total_stock=100, filing_no="TEST-FILING", product_id=title,
                detail_url="https://example.invalid/product")
    return replace(p, **changes)


class SelectionV2Smoke(unittest.TestCase):
    def setUp(self):
        scope = use_profile("beauty")
        scope.__enter__()
        self.addCleanup(scope.__exit__, None, None, None)

    def test_commission_and_counts(self):
        raw = {"商品的标题": "普通乳液", "商品公开佣金率": "20%", "商品公开佣金": "12.5",
               "蝉选佣金比例": "", "jx_cos_ratio": 45, "关联带货达人数": 17, "关联的带货达人数": 22}
        row = cm._raw_to_candidate(raw, 7, "", "", "")
        self.assertEqual(row["search_commission_status"], "not_returned")
        self.assertEqual(row["activity_commission_rate"], 45)
        self.assertEqual(row["public_commission_rate"], "20%")
        self.assertIsNone(row["author_count_7d"])
        self.assertEqual(row["author_count_evidence"]["status"], "unverified")
        self.assertEqual(set(row["author_count_evidence"]["raw"].values()), {17, 22})
        self.assertIsNone(row["field_meta"]["actual_price"]["value"])
        row = cm._raw_to_candidate(dict(raw, _official_rank=True, 关联带货达人数="0", 关联的带货达人数=0), 7, "", "", "")
        self.assertEqual(row["search_commission_status"], "independent")
        self.assertIsNone(row["author_count_7d"])
        low = item(public_commission_rate="5%", activity_commission_rate=60)
        self.assertTrue(select_plan([low], min_commission=15).exhausted)
        self.assertTrue(select_plan([item(search_commission_status="not_returned")]).exhausted)
        self.assertTrue(select_plan([item(public_commission_rate="", commission_rate="45%")]).exhausted)

    def test_price_and_sales_relaxation_order(self):
        initial = RunInput(filter_price_range="100元", filter_min_commission="20")
        band = resolve_selection_conditions({"price_range": initial.filter_price_range})["price_range"]["value"]
        self.assertEqual((band["min"], band["max"]), (95, 105))
        at_115 = item("价格松绑", actual_price=115)
        sales = item("跨销售线", sales_amount_7d="2万~3万")
        self.assertEqual(select_plan([at_115, sales], price_range=band).products[0].full_name, sales.full_name)
        decision = select_plan([at_115], price_range=band)
        self.assertEqual(decision.plan, "B")
        self.assertIn("±15%", decision.products[0].selection_reasons[0])
        self.assertTrue(select_plan([at_115], price_range={"min": 95, "max": 105}).exhausted)
        self.assertTrue(select_plan([item(stat_period="month")]).exhausted)
        self.assertEqual(q.metric_range(item(sales_amount_7d="1w~2.5w")), (10000, 25000))
        self.assertIsNone(rules.interval_bounds("约500元"))
        p = item(public_commission_rate="15%")
        self.assertTrue(select_plan([p], min_commission=20).exhausted)
        self.assertTrue(select_plan([p], min_commission=20, prefix="C", cross_level=True).exhausted)
        self.assertTrue(select_plan([item(sales_volume_7d="600件")], min_sales=500, metric="volume",
                                    min_other_sales=80000).exhausted)
        self.assertEqual(select_plan([p], min_commission=20, commission_source="meeting_baseline").plan, "B")
        with patch.object(settings, "selection_plan_b_sales_shortfall", 1000):
            self.assertEqual(select_plan([item(sales_amount_7d="24500~24900")]).plan, "B")

    def test_pending_blacklist_and_diagnostics(self):
        normal = item("资料待核对", actual_price=None, total_stock=None, filing_no="")
        strict = item("医用敷料", actual_price=None)
        device = item("美容美体护理仪（器械）", actual_price=None)
        blocked = item("黑名单", category_id="30655")
        result = select_plan([normal, strict, device, blocked])
        self.assertEqual(result.plan, "PENDING")
        self.assertEqual([p.title for p in result.products], [normal.title])
        self.assertEqual(result.products[0].selection_status, "pending_verification")
        self.assertEqual(len(result.extra["manual_compliance_review"]), 2)
        self.assertEqual(result.extra["rejection_distribution"]["compliance_blocked"], 1)
        self.assertTrue(select_plan([strict, device, blocked], prefix="C", cross_level=True).exhausted)
        self.assertIn("人工核验清单", " ".join(result.extra["suggestions"]))

    def test_slots_and_tracks(self):
        previous = RunInput(filter_price_range="100", filter_min_commission="20", category="护肤品").model_dump(exclude_unset=True)
        inp = merge_run_input(RunInput(selection_criteria="佣金至少 25%", parent_run_id=1), previous)
        self.assertEqual((inp.filter_price_range, inp.filter_min_commission, inp.category), ("100", "25", "护肤品"))
        reset = merge_run_input(RunInput(selection_criteria="重置价格"), previous)
        self.assertEqual((reset.filter_price_range, reset.filter_min_commission), ("", "20"))
        reset_all = merge_run_input(RunInput(selection_criteria="全部重置"), previous)
        self.assertEqual((reset_all.filter_price_range, reset_all.filter_min_commission), ("", ""))
        self.assertEqual(extract_by_rules("销量 5 万以上")["filter_min_volume"], "50000.0")
        parsed = extract_by_rules("销量至少 500件，销售额 5万以上，价格约100元但不超过108元")
        self.assertEqual((parsed["filter_min_volume"], parsed["filter_min_sales"], parsed["filter_price_range"]),
                         ("500.0", "50000.0", "0-108元"))
        samples = [{"author_id": str(n), "fan_count": n, "source": "offline_fixture"} for n in (9999, 10000, 100000, 500000)]
        rows = rules.benchmark_creator_tracks(samples + [samples[0], {"author_id": "x", "fan_count": "2万", "source": "fake"}])
        self.assertEqual([len(row["samples"]) for row in rows], [1, 1, 1, 1])
        self.assertFalse(any(row["samples"] for row in rules.benchmark_creator_tracks([])))

    def test_parent_ownership_guard(self):
        from fastapi import HTTPException
        from app.workflow import router

        def fake_connect():
            db = sqlite3.connect(":memory:")
            db.executescript("CREATE TABLE runs(id INTEGER,user_id INTEGER); INSERT INTO runs VALUES (1,7);")
            return db
        with patch.object(router, "connect", side_effect=fake_connect), \
             patch.object(router, "_guard_low_credit") as guard, \
             patch.object(router, "start_run", return_value=2):
            with self.assertRaises(HTTPException) as wrong_owner:
                router.create_run(RunInput(parent_run_id=1), {"id": 8})
            self.assertEqual(wrong_owner.exception.status_code, 404)
            guard.assert_not_called()
            self.assertEqual(router.create_run(RunInput(parent_run_id=1), {"id": 7})["run_id"], 2)

    def test_plan_c_cache_and_period_guards(self):
        conn = sqlite3.connect(":memory:")
        self.addCleanup(conn.close)
        conn.row_factory = sqlite3.Row
        conn.executescript("CREATE TABLE settings(key TEXT,value TEXT); CREATE TABLE chanmama_cache(cache_key TEXT PRIMARY KEY,payload_json TEXT,fetched_at REAL,expires_at REAL);")
        inp = RunInput(category="护肤品", category_l2=["护肤品"], filter_min_commission="15", selection_mode="two_stage")
        rank_ctx = {"product_rank": "video", "period": "week"}
        same = item("同类月榜", stat_period="month", period_sales_amount="50w~80w")
        cross = item("唇釉", category="唇部彩妆")
        def screen():
            with patch.object(cm, "resolve_candidates", return_value=cm.ChanmamaResult(products=[])), \
                 patch.object(cm.ChanmamaClient, "_post", side_effect=AssertionError("no online calls")):
                return run._screen_candidates(conn, inp, "replay", rank_ctx, None, None, False, True)[1]
        cm._write_cache(conn, "a", [same, cross], 60)
        decision = screen()
        self.assertEqual([p.title for p in decision.products], [same.title])
        self.assertIsNone(decision.products[0].selection_evidence["sales_lower"])
        self.assertEqual(decision.products[0].selection_status, "reference")
        cm._write_cache(conn, "a", [cross], 60)
        decision = screen()
        self.assertIn("跨级缓存参考备选", decision.notice)
        conn.execute("DELETE FROM chanmama_cache")
        with self.assertRaises(q.NoQualifiedProduct) as error:
            screen()
        self.assertTrue({"rejection_distribution", "manual_review", "relaxable_suggestions", "suggestions"} <= error.exception.detail.keys())


if __name__ == "__main__":
    unittest.main(verbosity=2)
