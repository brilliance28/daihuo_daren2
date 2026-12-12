"""3B-1 offline taxonomy, qualification and historical pool regressions."""
import json
from pathlib import Path
import sqlite3
import sys
import time
import unittest
from unittest.mock import patch

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def offline(event, args):
    if event in {"socket.connect", "socket.getaddrinfo", "socket.sendto"}:
        raise AssertionError("3B-1 tests must not use the network")


if __name__ == "__main__":
    sys.addaudithook(offline)

from app.beauty_profile import BEAUTY_BRANCHES, BEAUTY_DETAIL_IDS, BEAUTY_EXCLUDED_IDS, BEAUTY_ROOT_ID
from app.chanmama import client, taxonomy
from app.workflow.inputs import RunInput
from app.workflow.parse_request import extract_by_rules
from app.workflow.products import Product
from app.workflow.run import _screen_candidates
from app.workflow.selection_plan import select_plan
from app.workflow.qualification import NoQualifiedProduct


def scope(text):
    return taxonomy.selection_for(RunInput(**extract_by_rules(text)))


def record(title, category, pid, **extra):
    return dict(title=title, category=category, product_id=pid, public_commission_rate="20%",
                sales_amount_7d="3w~5w", author_channel_sales_7d="1w~2w", **extra)


class TaxonomyPoolTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        self.db.execute("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT)")
        self.db.execute("CREATE TABLE chanmama_cache (cache_key TEXT PRIMARY KEY, payload_json TEXT, fetched_at REAL, expires_at REAL)")

    def insert(self, key, items, age, ttl=60):
        fetched = time.time() - age
        self.db.execute("INSERT INTO chanmama_cache VALUES (?, ?, ?, ?)",
                        (key, json.dumps(items, ensure_ascii=False), fetched, fetched + ttl))

    def test_tree_and_ancestor(self):
        self.assertEqual(BEAUTY_ROOT_ID, "8")
        self.assertEqual([(cid, len(leaves)) for cid, leaves in BEAUTY_BRANCHES.values()],
                         [("176", 11), ("20574", 9), ("20572", 9)])
        self.assertEqual(BEAUTY_DETAIL_IDS, {"贴片面膜": "27321"})
        self.assertEqual(BEAUTY_EXCLUDED_IDS, {"30655"})
        all_beauty = scope("美妆护肤")
        self.assertFalse(all_beauty.branches)
        for branch, (_, leaves) in BEAUTY_BRANCHES.items():
            for leaf in leaves:
                with self.subTest(leaf=leaf.name):
                    p = Product(title="商品", category=leaf.name, category_path=f"美妆护肤-{branch}")
                    self.assertTrue(taxonomy.matches_selection(p, all_beauty))
                    self.assertTrue(taxonomy.matches_selection(p, scope(branch)))
        nail = Product(title="商品", category_id="27034")
        self.assertIn("美甲", taxonomy.product_taxonomy(nail)[1])

    def test_branch_precedence_and_title_fallback(self):
        makeup = scope("彩妆/香水")
        self.assertTrue(taxonomy.matches_selection(Product(title="示例", category="粉底液"), makeup))
        for category in ("护肤品", "面部护肤", "面霜"):
            skin = Product(title="卸彩妆妆前粉底液营销词", category=category)
            self.assertFalse(taxonomy.matches_selection(skin, makeup))
            self.assertFalse(taxonomy.matches_selection(skin, scope("想找粉底液")))
        for category in ("", "美妆护肤", "未分细类"):
            self.assertTrue(taxonomy.matches_selection(Product(title="示例粉底液", category=category), makeup))
        self.assertTrue(taxonomy.matches_selection(Product(title="粉底液", category="彩妆"), scope("想找粉底液")))

    def test_six_fuzzy_inputs(self):
        for text, branches, leaves, words in (
            ("来个大排灯", ["美妆工具/美容仪器"], ["面部美容仪器"], ["大排灯"]),
            ("干皮起屑", ["护肤品"], ["面部护肤"], []),
            ("送男友", ["护肤品"], ["男士护肤"], []),
            ("看看隔离", ["护肤品", "彩妆/香水"], ["防晒", "面部彩妆"], ["隔离"]),
            ("来个气电", ["彩妆/香水"], ["面部彩妆"], ["气电"]),
            ("最近什么好卖", [], [], []),
        ):
            with self.subTest(text=text):
                parsed = extract_by_rules(text)
                self.assertCountEqual(parsed["category_l2"], branches)
                self.assertCountEqual(parsed["category_l3_list"], leaves)
                self.assertEqual(parsed["sub_keywords"], words)

    def test_expired_pool_rescreen_and_price_status(self):
        self.insert("past_a", [record("旧批粉底液", "粉底液", "a", price_status="not_returned", actual_price=999),
                               record("护肤面霜", "面霜", "b")], 9000)
        self.insert("past_b", [record("新批口红", "口红", "c"), record("新批重复面霜", "面霜", "b"),
                               record("实际超价粉底液", "粉底液", "d", actual_price=399)], 4000)
        self.insert("vmethod_ignored", [record("视频夹具粉底液", "粉底液", "e")], 10)
        self.insert("basic_ignored", [record("详情夹具粉底液", "粉底液", "f")], 10)
        self.assertEqual({p["title"] for p in client.read_product_pool(self.db)["payload"]},
                         {"旧批粉底液", "新批重复面霜", "新批口红", "实际超价粉底液"})
        inp = RunInput(**extract_by_rules("看看彩妆/香水，100-200元"))
        with patch.object(client, "_live_config", side_effect=AssertionError("must not read live config")):
            source, decision, *_ = _screen_candidates(self.db, inp, "replay", {"product_rank": "sales", "period": "week"}, None, None, False, True)
        self.assertIn("2 批", source.note)
        self.assertTrue(all(not p.is_live for p in source.products))
        self.assertEqual({p.title for p in decision.products}, {"旧批粉底液", "新批口红"})
        self.assertEqual(decision.as_dict()["rejection_distribution"], {"category_mismatch": 1, "price_out_of_range": 1})

    def test_compliance_and_diagnostic_counts(self):
        medical = Product(title="冷敷贴", category="医用敷料", public_commission_rate="30%", sales_amount_7d="5w~10w")
        device = Product(title="护理仪", category="美容美体护理仪（器械）", public_commission_rate="30%", sales_amount_7d="5w~10w")
        blocked = Product(title="口红", category_id="30655", public_commission_rate="30%", sales_amount_7d="5w~10w")
        low = Product(title="示例粉底液", category="粉底液", public_commission_rate="5%", sales_amount_7d="1k~5k")
        result = select_plan([medical, device, blocked, low], category_scope=scope("美妆全类"))
        self.assertTrue(result.exhausted)
        self.assertEqual(len(result.rejected), 4)
        self.assertEqual(result.as_dict()["rejection_distribution"], {"compliance_manual_review": 2,
                         "compliance_blocked": 1, "sales_below_minimum": 1, "commission_below_minimum": 1})
        self.assertTrue(all(row["compliance_strict"] for row in result.as_dict()["manual_compliance_review"]))
        self.assertTrue(any("硬底线" in item for item in result.as_dict()["suggestions"]))
        self.assertTrue(any("不放宽合规" in item for item in result.as_dict()["suggestions"]))
        with self.assertRaises(NoQualifiedProduct) as err:
            _screen_candidates(self.db, RunInput(), "replay", {"product_rank": "sales", "period": "week"}, None, None, False, True)
        self.assertTrue(err.exception.detail["suggestions"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
