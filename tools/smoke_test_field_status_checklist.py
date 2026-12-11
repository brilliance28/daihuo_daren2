# -*- coding: utf-8 -*-
"""离线检查商品字段状态/来源与人工核对清单契约。"""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.workflow.products import Product, parse_candidates, public_dict  # noqa: E402


class FieldStatusChecklistSmokeTest(unittest.TestCase):
    def test_returned_missing_external_and_unverified(self):
        products = parse_candidates(
            '[{"title":"候选A","sales_volume_7d":0,"field_meta":{'
            '"actual_price":{"value":"¥59","status":"verified_external","source":"detail_page"},'
            '"daily_price":{"value":"¥89","status":"returned","source":"chanmama_api"},'
            '"total_stock":{"value":null,"status":"unverified","source":"none"},'
            '"coupon_activity":{"value":null,"status":"not_returned","source":"none"}},'
            '"detail_url":"https://example.test/item/a"}]'
        )
        data = public_dict(products[0])
        self.assertEqual(data["field_meta"]["sales_volume_7d"],
                         {"value": 0, "status": "returned", "source": "chanmama_api"})
        self.assertEqual(data["field_meta"]["actual_price"],
                         {"value": "¥59", "status": "verified_external", "source": "detail_page"})
        self.assertEqual(data["field_meta"]["total_stock"]["value"], None)
        self.assertEqual(data["field_meta"]["coupon_activity"]["value"], None)
        self.assertEqual(data["detail_url"], "https://example.test/item/a")
        self.assertEqual(len(data["manual_checklist"]), 5)
        self.assertTrue(all(x["detail_url"] == data["detail_url"] for x in data["manual_checklist"]))
        self.assertEqual(data["manual_checklist"][0]["source"], "detail_page")
        self.assertEqual(data["manual_checklist"][0]["value"], "¥59")

    def test_absent_values_are_none_and_legacy_shape_survives(self):
        product = Product(title="旧候选", price=0, commission_rate="10%")
        data = public_dict(product)
        self.assertEqual(data["price"], 0)
        self.assertEqual(data["commission_rate"], "10%")
        self.assertIn("title", data)
        self.assertEqual(data["field_meta"]["price"]["value"], 0)
        self.assertEqual(data["field_meta"]["daily_price"],
                         {"value": None, "status": "not_returned", "source": "none"})
        self.assertEqual(data["detail_url"], "")
        self.assertEqual(len(data["manual_checklist"]), 5)
        self.assertTrue(all(item["value"] is None for item in data["manual_checklist"]))

    def test_all_statuses_preserve_zero_boundary(self):
        products = parse_candidates(
            '[{"title":"零值","sales_amount_7d":0,"field_meta":{'
            '"total_stock":{"value":0,"status":"returned","source":"chanxuan_api"},'
            '"rank":{"value":null,"status":"unverified","source":"none"}}}]'
        )
        meta = public_dict(products[0])["field_meta"]
        self.assertEqual(meta["sales_amount_7d"]["value"], 0)
        self.assertEqual(meta["total_stock"]["value"], 0)
        self.assertEqual(meta["rank"]["value"], None)

    def test_filing_number_is_reported_with_source(self):
        product = Product(title="备案候选", filing_no="国妆特字20260001", data_source="蝉妈妈官方 API")
        check = public_dict(product)["manual_checklist"][3]
        self.assertEqual(check["value"], "国妆特字20260001")
        self.assertEqual(check["status"], "returned")
        self.assertEqual(check["source"], "chanmama_api")

    def test_product_link_is_used_as_real_detail_url_fallback(self):
        product = parse_candidates('[{"title":"直链候选","product_link":"https://example.test/item/7"}]')[0]
        data = public_dict(product)
        self.assertEqual(data["detail_url"], "https://example.test/item/7")
        self.assertTrue(all(row["detail_url"] == data["detail_url"] for row in data["manual_checklist"]))

    def test_shop_score_without_breakdown_is_not_complete(self):
        product = Product(title="评分候选", shop_score=4.8)
        check = public_dict(product)["manual_checklist"][4]
        self.assertEqual(check["status"], "unverified")
        self.assertIsNone(check["value"])

    def test_chanmama_price_source_is_not_chanxuan(self):
        product = parse_candidates('[{"title":"价格来源","price":0,"data_source":"蝉妈妈官方 API 实时响应"}]')[0]
        self.assertEqual(public_dict(product)["field_meta"]["price"]["source"], "chanmama_api")

    def test_incremental_metadata_keys_survive_parsing(self):
        product = parse_candidates('[{"title":"扩展元信息","field_meta":{"custom_metric":{"value":0,"status":"returned","source":"manual_verify"}}}]')[0]
        self.assertEqual(public_dict(product)["field_meta"]["custom_metric"],
                         {"value": 0, "status": "returned", "source": "manual_verify"})

    def test_actual_price_requires_actual_price_not_daily_price(self):
        product = Product(title="日常价候选", daily_price="¥99", coupon_activity="满减")
        check = public_dict(product)["manual_checklist"][0]
        self.assertEqual(check["status"], "not_returned")
        self.assertIsNone(check["value"])

    def test_checklist_is_candidate_specific(self):
        products = parse_candidates(
            '[{"title":"A","detail_url":"https://example.test/a"},'
            '{"title":"B","detail_url":"https://example.test/b"}]'
        )
        for product in products:
            data = public_dict(product)
            self.assertEqual(len(data["manual_checklist"]), 5)
            self.assertTrue(all(row["detail_url"] == data["detail_url"] for row in data["manual_checklist"]))


if __name__ == "__main__":
    unittest.main()
