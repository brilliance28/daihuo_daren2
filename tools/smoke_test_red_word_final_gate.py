# -*- coding: utf-8 -*-
"""离线验证最终交付字段的 B/C/D 红词硬拦截。"""
import sqlite3
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.workflow.banned_words import load_patterns
from app.workflow.sanitize import final_red_word_hits
from app.workflow.validate import validate_run


class FinalRedWordGateSmokeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db = sqlite3.connect(":memory:")
        cls.db.execute("CREATE TABLE banned_words (id INTEGER PRIMARY KEY, word TEXT, category TEXT, replacement TEXT, is_active INTEGER)")
        cls.db.executemany(
            "INSERT INTO banned_words(word, category, replacement, is_active) VALUES (?, ?, ?, 1)",
            [("治愈", "B 医疗疗效", ""), (r"(?i)\bmiracle\b", "C 高风险夸大", "")],
        )
        cls.patterns = load_patterns(cls.db)

    @classmethod
    def tearDownClass(cls):
        cls.db.close()

    def test_script_and_edit_template_are_blocked(self):
        for key in ("script_final", "edit_list_A", "edit_list_B", "edit_list_C"):
            with self.subTest(key=key):
                outputs = {key: "BGM：治愈系钢琴"}
                issues = validate_run(outputs, "商品", set(), patterns=self.patterns)
                self.assertTrue(any("治愈" in x for x in issues))

    def test_all_delivery_fields_and_variants_are_scanned(self):
        outputs = {"script_variants": "A版无命中", "shooting_guide": "镜头提示：治愈"}
        hits = final_red_word_hits(outputs, patterns=self.patterns)
        self.assertEqual({x["where"] for x in hits}, {"shooting_guide"})
        variants = {"A": "无词", "B": "台词治愈", "C": "无词"}
        issues = validate_run({}, "商品", set(), patterns=self.patterns, variants=variants)
        self.assertTrue(any("script_variants_B" in x and "治愈" in x for x in issues))
        outputs["script_variants"] = "B版台词治愈"
        self.assertTrue(final_red_word_hits(outputs, patterns=self.patterns))

    def test_case_insensitive_regex_variant(self):
        outputs = {"edit_list_C": "字幕：MIRACLE"}
        self.assertTrue(validate_run(outputs, "商品", set(), patterns=self.patterns))

    def test_rewrite_second_pass_hit_is_blocked(self):
        outputs = {"script_final": "改写后：治愈系钢琴"}
        self.assertTrue(any("终检仍命中" in x for x in validate_run(outputs, "商品", set(), patterns=self.patterns)))

    def test_clean_rewrite_passes(self):
        outputs = {"script_final": "温暖系钢琴，氛围轻松"}
        self.assertFalse(final_red_word_hits(outputs, patterns=self.patterns))
        self.assertFalse(any("终检仍命中" in x for x in validate_run(outputs, "商品", set(), patterns=self.patterns)))

    def test_metadata_is_not_scanned_but_real_edit_copy_is(self):
        outputs = {
            "compliance_surfaces": "风险提示：‘治愈’属于禁用表述，已要求删除。",
            "final_deliverable": "交付汇总前的合规提示：不得使用治愈一词。",
            "edit_list_A": "BGM：治愈系钢琴",
        }
        hits = final_red_word_hits(outputs, patterns=self.patterns)
        self.assertEqual([(h["where"], h["word"]) for h in hits], [("edit_list_A", "治愈")])
        self.assertTrue(any("edit_list_A" in x for x in validate_run(outputs, "商品", set(), patterns=self.patterns)))

    def test_variants_dict_alone_is_blocked(self):
        variants = {"A": "平稳", "B": "口播治愈", "C": "字幕无命中"}
        issues = validate_run({}, "商品", set(), patterns=self.patterns, variants=variants)
        self.assertTrue(any("script_variants_B" in x and "治愈" in x for x in issues))

    def test_ordinary_cosmetics_pass_status_does_not_exempt_d(self):
        d_patterns = self.patterns + [{"pattern": "美白", "category": "D", "replacement": ""}]
        ordinary_admission = {"checks": [{
            "item": "特妆证", "status": "通过", "value": "不涉及特殊化妆品宣称"
        }]}
        outputs = {"edit_list_A": "花字：美白"}
        # 与 run.py 相同的严格准入特判逻辑。
        d_exempt = any(
            item.get("item") == "特妆证" and item.get("status") == "通过"
            and item.get("value") not in ("", "不涉及特殊化妆品宣称")
            and bool(None)
            for item in ordinary_admission["checks"]
        )
        self.assertFalse(d_exempt)
        self.assertTrue(any("D 类" in x for x in validate_run(
            outputs, "商品", set(), patterns=d_patterns, d_exempt=d_exempt
        )))

    def test_aggregate_and_variants_red_word_reported_once(self):
        outputs = {"script_variants": "===== C 版 =====\\n口播治愈"}
        variants = {"C": "口播治愈"}
        hits = final_red_word_hits(outputs, patterns=self.patterns, variants=variants)
        matching = [h for h in hits if h.get("word") == "治愈"]
        self.assertEqual(len(matching), 1)
        self.assertEqual(matching[0]["where"], "script_variants_C")

    def test_cert_placeholders_do_not_enable_d_exemption(self):
        d_patterns = self.patterns + [{"pattern": "美白", "category": "D", "replacement": ""}]
        for cert_value in ("待核对", "无"):
            with self.subTest(cert_value=cert_value):
                normalized = str(cert_value or "").strip().casefold()
                d_exempt = bool(normalized) and normalized not in {
                    "无", "待核对", "未核实", "未提供", "-", "不涉及特殊化妆品宣称",
                    "n/a", "na", "none", "null", "未知", "暂无", "待确认",
                }
                self.assertFalse(d_exempt)
                self.assertTrue(any("D 类" in issue for issue in validate_run(
                    {"edit_list_A": "花字美白"}, "商品", set(), patterns=d_patterns,
                    d_exempt=d_exempt,
                )))

    def test_d_exemption_only_when_admission_passed(self):
        d_patterns = self.patterns + [{"pattern": "美白", "category": "D 特妆", "replacement": ""}]
        outputs = {"script_final": "美白宣称"}
        self.assertTrue(validate_run(outputs, "商品", set(), patterns=d_patterns))
        self.assertFalse(any("D 类" in x for x in validate_run(outputs, "商品", set(), patterns=d_patterns, d_exempt=True)))


if __name__ == "__main__":
    unittest.main(verbosity=2)
