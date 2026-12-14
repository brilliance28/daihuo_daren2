# -*- coding: utf-8 -*-
"""Offline product detail regression: in-memory SQLite and mocked gateway envelopes."""
import json
import sqlite3
import sys
import time
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.chanmama import client as cm, permissions, product_details as details
from app.workflow import qualification, rules
from app.workflow.products import Product, merge_product_facts, public_dict

NATIVE = "FfxtFKtx2dGKZwPbMtC5X9Zbf2mG4dnt"
LINK = "https://shop.example.invalid/item?id=3632234840075719990"
IMAGE = "https://img.example.invalid/p.jpg"
BASIC = {
    "product_id": NATIVE,
    "商品": {"抖音商品地址": LINK, "商品主图": {"url_list": [IMAGE]}, "公开佣金": "6.50元",
           "分类信息": {"一级分类": "美妆", "二级分类": "护理", "三级分类": "眼霜"},
           "备案号（仅美妆）": "TEST-123", "商品分类": {"三级分类": "眼霜"}},
    "商品的优惠券列表": ["满60减10"],
    "其他信息": {"好评率": "97.85%", "店铺的体验评分": 4.9, "服务保障": ["运费险"],
             "商品体验分": 4.7, "商家体验分": 4.8, "物流体验分": 4.6, "库存": 0},
    "蝉选信息": {"蝉选佣金": 51, "jx_status": "2", "activity_cos_ratio_trans": "45%"},
}
SALES = {"达人号销售额": "5万~10万", "达人号销售额占比": "61.2%", "达人号销量": "1000~2500",
         "达人号销量占比": "53%", "商家自营号销售额": "1万~2.5万", "商家自营号销售额占比": "15%",
         "品牌自营号销售额": "2.5万~5万", "品牌自营号销售额占比。": "23.8%",
         "短视频销售额": "1万~5万", "直播销售额占比": "24%", "商品卡销量": 0}
COUNTS = {"关联视频带货达人数": 13, "关联直播带货达人数": 7, "关联带货达人数": 18}
PROFILE = {"买家性别": [{"女": "80%"}], "年龄分布": {"31-40岁": "50%"}, "城市分布": ["杭州"]}
AUTHORS = [{"达人昵称": "离线样本", "周期内销量": "100~250"}]


def envelope(data):
    return {"code": 0, "data": {"data": data}}


class DetailFixes(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            CREATE TABLE settings(key TEXT PRIMARY KEY, value TEXT);
            CREATE TABLE chanmama_cache(cache_key TEXT PRIMARY KEY, payload_json TEXT, fetched_at REAL, expires_at REAL);
        """)
        key = "offline-only"
        self.enterContext(patch.object(cm, "_live_config", return_value={"api_key": key}))
        self.enterContext(patch("socket.create_connection", side_effect=AssertionError("no network")))
        permissions.store_snapshot(self.db, key, {"rights": {api: {} for api in (details.CHANNEL, details.ORDER, details.AUTHORS)}})
        self.post = self.enterContext(patch.object(cm.ChanmamaClient, "_post", return_value=envelope(BASIC)))

    def test_basic_facts_and_provenance(self):
        basic = cm.fetch_basic_info("promo", self.db)
        self.assertEqual(self.post.call_args.args[2], {"promotion_id": "promo"})
        self.assertEqual(details.basic_fields(BASIC)["cmm_commission"], 51)
        self.assertEqual(basic["cmm_commission"], "51%")
        self.assertEqual((basic["open_commission"], basic["public_commission_amount"], basic["open_commission_unit"]), ("6.5", "6.5", "元"))
        self.assertEqual((basic["category"], basic["category_path"]), ("眼霜", "美妆-护理-眼霜"))
        self.assertIsInstance(basic["coupon_activity"], str)
        self.assertIn("满60减10", basic["coupon_activity"])
        self.assertEqual(basic["main_image"], IMAGE)
        self.assertEqual(basic["product_id"], NATIVE)
        manual = {"status": "verified_external", "source": "manual_verify", "value": 4.5}
        p = Product("眼霜", merchant_score=4.5, field_meta={"merchant_score": manual, "actual_price": {"status": "not_returned"}})
        before = json.dumps(basic)
        self.assertTrue(details.apply_basic(p, basic))
        self.assertEqual(json.dumps(basic), before)
        self.assertNotIn("field_meta", p.field_meta)
        self.assertIn("actual_price", p.field_meta)
        self.assertEqual(p.field_meta["merchant_score"], manual)
        self.assertEqual((p.product_score, p.merchant_score, p.logistics_score, p.total_stock), (4.7, 4.5, 4.6, 0))
        self.assertEqual((p.main_image, p.good_rate, p.shop_score), (IMAGE, "97.85%", 4.9))
        self.assertEqual((p.chanxuan_commission_rate, p.commission_rate, p.confirmed_commission_rate), ("51%",) * 3)
        self.assertEqual(p.field_meta["commission_rate"]["value"], "51%")
        self.assertEqual(p.public_commission_rate, "")
        self.assertIn("97.85%", rules.four_gates(p)["deliver"]["reason"])
        json.dumps(public_dict(p), allow_nan=False)
        self.assertFalse(details.apply_basic(p, {"field_meta": basic["field_meta"]}))

    def test_legacy_cache_snapshot_and_fill_only(self):
        old = {"cmm_commission": 51, "open_commission": 0, "good_rate": "98%", "shop_score": 4.9}
        cm.write_json_cache(self.db, cm.basic_info_cache_key("old"), old, time.time(), 60)
        hit = cm.fetch_basic_info("old", self.db, allow_live=False)
        self.assertTrue(hit["_from_cache"])
        self.assertEqual((hit["cmm_commission"], hit["open_commission"]), ("51%", "0"))
        p = Product("旧快照", shop_score=0, good_rate="99%")
        details.apply_basic(p, old, fill_only=True)
        self.assertEqual((p.shop_score, p.good_rate, p.commission_rate), (4.9, "99%", "51%"))
        for rate in (51, "51.00", "51%", "51％"):
            self.assertEqual(cm.normalize_basic_info({"cmm_commission": rate})["cmm_commission"], "51%")
        self.assertEqual(cm.fetch_basic_info("absent", self.db, allow_live=False), {})
        self.post.assert_not_called()

    def test_native_id_beats_url_but_not_verified_id(self):
        self.post.return_value = envelope({"商品": {"抖音商品地址": LINK}})
        fallback = cm.fetch_basic_info("url", self.db)
        native = {"product_id": NATIVE}
        p = Product("眼霜")
        details.apply_basic(p, fallback)
        self.assertEqual(p.field_meta["product_id"]["source"], "url_query:id")
        details.apply_basic(p, native, fill_only=True)
        details.apply_basic(p, fallback)
        merge_product_facts(p, Product("眼霜", product_id="123"))
        self.assertEqual(p.product_id, NATIVE)
        p.field_meta["product_id"] = {"status": "verified_external", "value": NATIVE}
        details.apply_basic(p, {"product_id": "other"})
        self.assertEqual(p.product_id, NATIVE)

    def test_two_commission_bases_and_hard_gate(self):
        p = Product("保湿乳液", is_live=True, search_commission_status="returned", chanxuan_commission_rate="51%",
                    public_commission_amount="5", sales_amount_7d="3万~5万", author_count_7d=6)
        earn = rules.four_gates(p)["earn"]
        self.assertIn("蝉选佣金率 51%", earn["reason"])
        self.assertIn("常规公开佣金率待核实", earn["reason"])
        self.assertNotIn("缺失或异常", earn["reason"])
        self.assertIsNone(qualification._commission_baseline(p))
        self.assertIn("commission_missing", qualification.rejection_details(p))
        p.public_commission_rate = "5%"
        self.assertIn("低于", rules.four_gates(p)["earn"]["reason"])
        p.public_commission_rate = "20%"
        self.assertIn("20%", rules.four_gates(p)["earn"]["reason"])
        p.public_commission_rate = ""
        p.chanxuan_commission_rate = "10%"
        self.assertIn("低于", rules.four_gates(p)["earn"]["reason"])
        p.activity_commission_rate = 60
        for missing in ("", "0%", "101%", "-3%", "无"):
            p.chanxuan_commission_rate = missing
            self.assertIn("缺失或异常", rules.four_gates(p)["earn"]["reason"])
        p.cmm_commission = "51%"
        self.assertIn("51%", rules.four_gates(p)["earn"]["reason"])

    def test_channels_exact_values_no_inference(self):
        metrics = details._metrics({"销售数据": SALES, "关联达人数据": COUNTS})
        self.assertEqual(metrics, {k.rstrip("。"): v for k, v in {**SALES, **COUNTS}.items()})
        self.assertEqual(details._metrics({"达人号销售额": "3万~5万"}), {"达人号销售额": "3万~5万"})
        self.assertEqual(details._metrics({"品牌自营号销售额占比": "20%", "品牌自营号销售额占比。": "10%"}),
                         {"品牌自营号销售额占比": "20%"})

    def test_enrichment_payload_dates_cache_and_gates(self):
        summary = {"带货达人分布": {"达人粉丝量级分布": [{"量级": "1万~10万", "占比": "58%"}],
                              "达人类型分布": {"达人号": "85%"}},
                   "列表汇总": {"销售额": "1万~5万"}, "分页信息": {"总数": 30, "当前页": 1}}
        self.post.side_effect = [envelope({"成交画像": PROFILE}), envelope({"销售数据": SALES, "关联达人数据": COUNTS}),
                                 envelope({"达人列表": AUTHORS, **summary})]
        for live in (True, False):
            p = Product("眼霜", promotion_id=NATIVE, product_id="native-not-numeric", detail_url="https://example.invalid/?id=abc", product_link=LINK)
            details.enrich_primary(self.db, p, allow_live=live, order_enabled=True, channel_enabled=True, authors_enabled=True)
            row = public_dict(p)
            self.assertEqual(row["single_product_audience"], PROFILE)
            self.assertEqual(row["commerce_authors"], AUTHORS)
            self.assertEqual(row["commerce_author_summary"], summary)
            from app.workflow.products import parse_candidates
            from app.board.render import _product_card
            restored = parse_candidates(json.dumps([row]))[0]
            card = _product_card(restored, "主推", True)
            for key in ("commerce_author_summary", "commerce_authors", "channel_metrics", "single_product_audience"):
                self.assertEqual(card[key], row[key])
            self.assertEqual(row["channel_metrics"]["metrics"]["达人号销售额占比"], "61.2%")
            gate = rules.four_gates(p)
            self.assertIn("61.2%", gate["sell"]["reason"])
            self.assertIn("成交画像", gate["sell"]["reason"])
            self.assertIsNone(gate["author"]["pass"])
            self.assertIsNone(p.author_count_7d)
        self.assertEqual(self.post.call_count, 3)
        queries = {call.args[1]: call.args[2] for call in self.post.call_args_list}
        self.assertEqual(queries[details.ORDER], {"product_id": "3632234840075719990"})
        window = row["channel_metrics"]["window"]
        end = date.fromisoformat(window["end_date"])
        self.assertEqual(end, datetime.now(timezone(timedelta(hours=8))).date() - timedelta(days=1))
        self.assertEqual(end - date.fromisoformat(window["start_date"]), timedelta(days=29))
        self.assertEqual(queries[details.CHANNEL], {"promotion_id": NATIVE, **window})
        self.assertEqual(queries[details.AUTHORS], {"product_id": NATIVE, **window, "page": 1})

    def test_order_id_guard_and_author_summary_without_rows(self):
        for bad in (NATIVE, "abc", "1" * 32, ""):
            p = Product("眼霜", product_id=bad, detail_url="https://example.invalid/?id=abc")
            details.enrich_primary(self.db, p, allow_live=True, order_enabled=True, channel_enabled=False, authors_enabled=True)
        self.post.assert_not_called()
        for key in ("达人列表", "带货达人列表", "list"):
            self.assertEqual(details._authors({key: AUTHORS})["rows"], AUTHORS)
        summary = {"带货达人分布": {"达人粉丝量级分布": [{"量级": "1万以下", "占比": "0%"}]}}
        self.post.return_value = envelope({"达人列表": [], **summary})
        p = Product("眼霜", promotion_id=NATIVE)
        details.enrich_primary(self.db, p, allow_live=True, order_enabled=True, channel_enabled=False, authors_enabled=True)
        self.post.assert_called_once()
        self.assertEqual(p.commerce_author_summary, summary)
        self.assertEqual(p.commerce_authors, [])

    def test_card_price_and_rates(self):
        from app.board.render import _product_card, _MISSING
        from app.workflow.confirmation import merge_verified
        p = merge_verified(Product("眼霜", commission_rate="51%", cmm_commission="51"), {"actual_price": 69.9})
        def metrics():
            return {v["k"]: v["v"] for v in _product_card(p, "主推", True)["metrics"]}
        self.assertEqual(p.price, 0)
        self.assertEqual(metrics()["到手价"], "69.9 元")
        self.assertEqual(metrics()["常规佣金率"], _MISSING)
        self.assertEqual(metrics()["活动/蝉选高佣率"], "51%")
        p.chanxuan_commission_rate = "49％"
        self.assertEqual(metrics()["活动/蝉选高佣率"], "49%")
        p.public_commission_rate, p.activity_commission_rate = "15%", 52.5
        self.assertEqual(metrics()["常规佣金率"], "15%")
        self.assertEqual(metrics()["活动/蝉选高佣率"], "52.5%")
        p.field_meta["actual_price"]["status"] = "unverified"
        p.price = 75
        self.assertEqual(metrics()["到手价"], "75 元")

    def test_40400_no_retry_no_false_success(self):
        error = cm.ChanmamaError("40400 资源不存在")
        error.api_code = 40400
        self.post.side_effect = [{"code": 40400, "msg": "资源不存在"}, error]
        for i in (1, 2):
            p = Product("眼霜", promotion_id=NATIVE, product_link=LINK)
            details.enrich_primary(self.db, p, allow_live=True, order_enabled=False, channel_enabled=False, authors_enabled=True)
            self.assertEqual(self.post.call_count, i)
            self.assertEqual(p.commerce_authors, [])
            self.assertEqual(self.post.call_args.args[2]["product_id"], NATIVE)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM chanmama_cache").fetchone()[0], 0)

    def test_offline_e2e_validators(self):
        from tools.live_verify_e2e import verify_pack, verify_board, CheckFailed
        from tools.smoke_test_jianying_export import fixture
        from app.export.jianying_zip import build_jianying_zip
        from app.workflow.confirmation import merge_verified
        from app.board.render import render_board
        from app.workflow.steps.select import Selection
        data = fixture()
        verify_pack(build_jianying_zip(data, "all"))
        p = Product("测试眼霜", main_image=IMAGE, cmm_commission="51%", shop_score=4.9, good_rate="98%",
                    channel_metrics={"metrics": SALES}, single_product_audience=PROFILE, order_profile_status="returned",
                    commerce_authors=AUTHORS, commerce_author_summary={"带货达人分布": {"达人粉丝量级分布": ["1万以下"]}})
        p = merge_verified(p, {"actual_price": 69.9})
        data["selection"] = {"primary": public_dict(p), "confirmed_candidate_id": "offline"}
        data["extras"] = {"primary_gate": rules.four_gates(p), "commerce_author_summary": p.commerce_author_summary}
        data.update(render_board(data, Selection(p, [])))
        self.assertIn(IMAGE, verify_board(data, {}, "offline"))
        data["selection"]["primary"]["actual_price"] = 70
        with self.assertRaises(CheckFailed):
            verify_board(data, {}, "offline")

    def test_full_name(self):
        title = "双十二返场福利【14天抗皱紧致】美雀琳眼部抗皱植萃精华油"
        for name, brand, expected in [(title, "美雀琳", title), ("限量ABC精华", "abc", "限量ABC精华"),
                                      ("珀莱雅水感精华", "珀莱雅", "珀莱雅水感精华"), ("水感精华", "珀莱雅", "珀莱雅水感精华")]:
            self.assertEqual(Product(name, brand=brand).full_name, expected)


if __name__ == "__main__":
    unittest.main(verbosity=2)
