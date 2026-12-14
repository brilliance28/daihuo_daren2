# -*- coding: utf-8 -*-
"""3B-2a offline contract tests; inner output aliases are synthetic, not live evidence."""
import json
import sqlite3
import unittest
from datetime import date
from types import SimpleNamespace
from unittest.mock import patch

from app.chanmama import client as cm, permissions as perm, product_details as details, rankings
from app.workflow.products import Product, parse_candidates, public_dict
from app.workflow.steps.analyze import analysis_payload

KEY = "local-fixture-no-secret"
CFG = {"api_key": KEY, "base_url": "https://example.invalid", "key_source": "fixture"}
RANK = perm.OFFICIAL_PRODUCT_RANK


def envelope(data):
    return {"code": 0, "data": {"data": data}}


class Contracts(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            CREATE TABLE settings(key TEXT PRIMARY KEY, value TEXT);
            CREATE TABLE chanmama_cache(cache_key TEXT PRIMARY KEY, payload_json TEXT, fetched_at REAL, expires_at REAL);
        """)
        p = patch.object(cm, "_live_config", return_value=CFG)
        p.start()
        self.addCleanup(p.stop)

    def test_permissions_upgrade_and_absence(self):
        d = perm.key_hash(KEY)
        self.db.execute("INSERT INTO settings VALUES (?, ?)", (perm._cache_key(d), json.dumps({"key_hash": d, "rights": {RANK: False}})))
        rights = {RANK: {"period": 366, "category_level": 3}, details.ORDER: {}, "denied": False}
        calls = []

        def get(url, **kwargs):
            calls.append((url, kwargs))
            return SimpleNamespace(json=lambda: {"code": 0, "data": {"rights": rights}})

        with patch.object(cm.httpx, "get", get):
            self.assertEqual(perm.current_snapshot(self.db, KEY), {})
            self.assertEqual(calls, [])
            snapshot = perm.current_snapshot(self.db, KEY, allow_live=True)
            self.assertEqual(snapshot["schema_version"], 2)
            self.assertEqual(snapshot["rights"], rights)
            self.assertEqual(perm.capabilities(self.db, KEY), {RANK, details.ORDER})
            self.assertFalse(perm.permits(snapshot, RANK, days=367))
            self.assertFalse(perm.permits(snapshot, RANK, category_level=4))
            self.assertFalse(perm.allowed(snapshot, perm.OFFICIAL_VIDEO_PRODUCT_RANK))
            perm.current_snapshot(self.db, KEY, allow_live=True)
            self.assertEqual(len(calls), 1)
            self.assertEqual(perm.capabilities(self.db, "changed-key"), set())

    def test_official_calendar_and_whole_page(self):
        today = date(2026, 12, 13)
        expected = {"day": "2026-12-12", "week": "20261130-20261206", "month": "202611",
                    "season": "202607-202609", "half_year": "202601-202606", "year": "202501-202512",
                    "big_promotion": "20260515-20260618"}
        for period, day in expected.items():
            q, _, _ = rankings.official_product_query(period, today, promotion_window=expected["big_promotion"])
            self.assertEqual(q["day"], day)
            self.assertEqual(q["page"], 1)
            self.assertEqual(q.get("big_promotion"), 1 if period == "big_promotion" else None)
            self.assertEqual(q["day_type"], "week" if period == "big_promotion" else period)
        with self.assertRaises(ValueError):
            rankings.official_product_query("big_promotion", today)
        perm.store_snapshot(self.db, KEY, {"rights": {RANK: {}}})
        c = cm.ChanmamaClient(self.db)
        rows = [{"商品的标题": f"fixture-{i}", "promotion_id": f"promo-{i}", "product_id": f"product-{i}",
                 "周期内销量": "1000~5000", "周期内销售额": "1w~2.5w"} for i in range(50)]
        args = dict(category="美妆护肤", sales_period="", rank="sales", period="month", efficacy="", brand="")
        with patch.object(c, "_post", return_value=envelope({"list": rows, "分页信息": {}})) as post:
            a = c.get_candidates(**args, price_range="100-200")
            b = c.get_candidates(**args, price_range="200-300")
            self.assertEqual(post.call_count, 1)
            self.assertEqual(post.call_args.args[1], RANK)
            self.assertEqual(post.call_args.args[2]["day_type"], "month")
        self.assertTrue(b.from_cache)
        self.assertEqual(len(a.products), 50)
        p = a.products[-1]
        self.assertEqual((p.rank, p.product_id, p.promotion_id, p.period_sales_volume), (50, "product-49", "promo-49", "1000~5000"))
        self.assertFalse(p.sales_amount_7d)
        self.assertEqual(len(cm.read_product_pool(self.db)["payload"]), 50)

    def test_id_separation_basic_profile_channels_and_optional_call_budget(self):
        perm.store_snapshot(self.db, KEY, {"rights": {api: {} for api in (details.ORDER, details.CHANNEL, details.AUTHORS)}})
        product, missing = parse_candidates('[{"title":"both","product_id":"3632234840075719990","promotion_id":"FfxtFKtx2dGKZwPbMtC5X9Zbf2mG4dnt"},'
                                            '{"title":"only promo","promotion_id":"solo"}]')
        self.assertFalse(missing.product_id)
        raw = cm._raw_to_candidate({"商品的标题": "id only", "product_id": "one"}, 7, "", "", "")
        self.assertFalse(raw["promotion_id"])
        self.assertEqual(raw["field_meta"]["promotion_id"]["status"], "not_returned")
        requests = []
        profile = {"买家性别": [{"女": "80%"}], "年龄分布": {}, "城市分布": ["杭州"], "额外维度": 1}
        basic_data = {"商品": {"售价": 23.5, "分类信息": {"三级分类": "面膜"}, "备案号": "fixture"},
                      "其他信息": {"商品体验分": 4.8, "库存": 0, "优惠券": ["测试券"]},
                      "蝉选信息": {"jx_status": "2", "activity_cos_ratio_trans": "30%", "高佣活动到期时间": "2027-01-01"}}

        def post(client, cfg, api, query, *args):
            requests.append((api, query))
            if api == details.ORDER:
                return envelope({"成交画像": profile})
            if api == details.CHANNEL:
                return envelope({"销售数据": {"直播销售额": "1w~2.5w", "视频销售占比": "31%"}})
            if api == details.AUTHORS:
                return envelope({"带货达人列表": [{"达人昵称": "fixture", "周期内销量": "1000~5000"}]})
            self.assertEqual(api, "product_basic_info")
            return envelope(basic_data)

        def enrich(p, live=True, optional=True):
            details.enrich_primary(self.db, p, allow_live=live, order_enabled=True,
                                   channel_enabled=optional, authors_enabled=optional)

        with patch.object(cm.ChanmamaClient, "_post", post):
            enrich(missing, optional=False)
            enrich(product, live=False)
            self.assertEqual(requests, [])
            basic = cm.fetch_basic_info(product.promotion_id, self.db)
            self.assertEqual(basic["_schema_summary"]["group_key_counts"], {k: len(v) for k, v in basic_data.items()})
            self.assertNotIn("测试券", str(basic["_schema_summary"]))
            self.assertTrue(details.apply_basic(product, basic))
            self.assertEqual(product.listed_price, 23.5)
            self.assertIsNone(product.actual_price)
            self.assertEqual(product.total_stock, 0)
            self.assertEqual(product.high_commission_expiry, "2027-01-01")
            enrich(product, optional=False)
            self.assertEqual([api for api, _ in requests], ["product_basic_info", details.ORDER])
            enrich(product)
            enrich(product)
            self.assertTrue(cm.fetch_basic_info(product.promotion_id, self.db, allow_live=False)["_from_cache"])
        self.assertEqual(len(requests), 4)
        self.assertEqual(requests[0][1], {"promotion_id": product.promotion_id})
        self.assertEqual(requests[1][1], {"product_id": "3632234840075719990"})
        self.assertEqual(requests[2][1]["promotion_id"], product.promotion_id)
        self.assertNotIn("product_id", requests[2][1])
        self.assertEqual(requests[3][1]["product_id"], "FfxtFKtx2dGKZwPbMtC5X9Zbf2mG4dnt")
        self.assertNotIn("promotion_id", requests[3][1])
        self.assertEqual(len(product.channel_metrics["metrics"]), 2)
        self.assertEqual(product.single_product_audience, profile)
        self.assertEqual(json.loads(analysis_payload({"primary": public_dict(product)}))["primary"]["single_product_audience"], profile)

    def test_order_null_is_not_fabricated_and_cached(self):
        perm.store_snapshot(self.db, KEY, {"rights": {details.ORDER: {}}})
        p = Product("only order", product_id="3632234840075719991")
        with patch.object(cm.ChanmamaClient, "_post", return_value=envelope({"成交画像": None})) as post:
            for _ in range(2):
                details.enrich_primary(self.db, p, allow_live=True, order_enabled=True,
                                       channel_enabled=False, authors_enabled=False)
            self.assertEqual(post.call_count, 1)
        self.assertIsNone(p.single_product_audience)
        self.assertEqual(p.order_profile_status, "not_returned")


if __name__ == "__main__":
    unittest.main()
