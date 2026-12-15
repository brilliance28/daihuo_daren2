# -*- coding: utf-8 -*-
"""第 33 轮补丁：临时库、假模型与静态 HTML/CSS；不启动浏览器。"""
import asyncio
import json
import re
import sqlite3
import unittest
from unittest.mock import patch

import httpx

from app.board import md, parse
from app.board.render import render_board
from app.chanmama import videos
from app.llm.client import LLMResult
from app.workflow.admission import evaluate_admission
from app.workflow.inputs import RunInput
from app.workflow.products import Product, pick_product_image
from app.workflow.run import _download_image_uri, _video_result_from_pull
from app.workflow.sanitize import final_guard
from app.workflow.steps.analyze import analysis_payload, analyze
from app.workflow.steps.breakdown import breakdown
from app.workflow.steps.common import call_llm
from app.workflow.steps.compliance import polish_script
from app.workflow.steps.select import Selection, backup_evidence, selection_report
from app.workflow.validate import check_banned
from tools.fake_llm import SCRIPT_CLEAN

WINDOW = "近7天（2026-12-01 至 2026-12-07）"
PLAN = """## 剪映工程轨道与参数
| 轨道 | 核心参数 | 执行要点 |
| --- | --- | --- |
| 音频轨 | -18dB | 卡点落在动作 |
## PR 工程适配说明
- 不应出现在交付的旧版段落
## 素材需求清单
| 素材编号 | 素材内容与使用片段 | 复用标记 |
| --- | --- | --- |
| M1 | 手持产品 | 0-3s | 复用 |
| M2 | 包装 | 专属 | 35-50s |
## 视频导出参数
- 画幅：9:16
- 分辨率：1080p
- 帧率：30fps
- 编码：H.264
- 码率：12 Mbps
- 音频：AAC
"""


class Round33(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.primary = Product("原始补水面膜", category="贴片面膜", stat_window=WINDOW,
                              promotion_id="42", author_count_7d=28, commission_rate="38%")
        cls.b1 = Product("晚间贴片面膜", category="贴片面膜", author_count_7d=10,
                         commission_rate="31.5%", sales_volume_7d="800~1500件", sales_amount_7d="3万~5万+")
        cls.b2 = Product("便携贴片面膜", category="贴片面膜", selling_points=["独立包装"],
                         main_image="data:image/png;base64,V0lORE9X")
        cls.admission = evaluate_admission(cls.primary, "sample", "warn")
        cls.sel = Selection(cls.primary, [cls.b1, cls.b2])
        cls.html = render_board({"selection": {"risks": ["风险夹具"]}, "outputs": {
            "script_final": SCRIPT_CLEAN,
            "shooting_guide": "## 三套模板素材最大公约数核对\n- 素材1 手持展示：服务模板A/B/C",
            **{f"edit_list_{key}": PLAN for key in "ABC"},
        }, "extras": {"admission": cls.admission, "video_benchmarks": [],
                      "video_source": "unavailable", "video_note": "无匹配本轮条件的有效视频样本"}}, cls.sel)["dashboard_html"]

    def test_01_hydration_before_and_after(self):
        rules = [{"pattern": "补水", "category": "E"}]
        bad = "0-3s 口播：补水面膜；花字：清凉补水感\n3-15s 音效：轻快补水感 BGM"

        async def mock(cfg, messages):
            return LLMResult(text=json.dumps({"script_final": bad}, ensure_ascii=False))

        clean, _, hits, *_ = asyncio.run(polish_script(bad, "[]", "", None, mock, rules))
        self.assertFalse(check_banned(clean, hits, "script_final"))
        self.assertIn("水润面膜", clean)
        self.assertIn("轻快水润感 BGM", clean)
        outputs = dict.fromkeys(("script_final", "shooting_guide", "edit_list_A", "script_variants"), bad)
        final_guard(outputs, patterns=rules)
        self.assertTrue(all("补水" not in text for text in outputs.values()))

    def test_02_matching_cache_filter_and_degrade(self):
        conn = sqlite3.connect(":memory:")
        self.addCleanup(conn.close)
        conn.row_factory = sqlite3.Row
        conn.execute("CREATE TABLE chanmama_cache(cache_key TEXT PRIMARY KEY, payload_json TEXT, fetched_at REAL, expires_at REAL)")
        clean = {"video_id": "ok", "title": "面膜质地", "stat_window": WINDOW}
        dirty = [{"title": "显瘦裤子试穿", "related_product": "面膜"},
                 {"title": "好用分享", "related_product": "儿童运动鞋"},
                 {"title": "种草内容", "related_product": "棉内裤"}]
        key = videos._cache_key("贴片面膜", "commerce", "week")
        other = videos._cache_key("彩妆香氛", "commerce", "week")
        conn.executemany("INSERT INTO chanmama_cache VALUES (?, ?, ?, 0)", [
            (key, json.dumps([clean]), 10), (other, json.dumps([clean]), 40),
            ("v21_same_42", json.dumps([*dirty, {**clean, "video_id": "latest"}]), 30),
        ])
        result = videos.resolve_product_video_funnel("chanmama", self.primary, conn, reuse_cache=True,
                    keyword="贴片面膜", rank="commerce", period="week", min_fetched_at=20)
        self.assertEqual([v["video_id"] for v in result.videos], ["latest"])
        missing = videos.resolve_product_video_funnel("chanmama", self.primary, conn, reuse_cache=True,
                    keyword="贴片面膜", rank="commerce", period="week", min_fetched_at=35)
        self.assertEqual((missing.source, missing.videos), ("unavailable", []))
        self.assertNotIn("显瘦裤子", missing.evidence)
        self.assertEqual(_video_result_from_pull({"video": {"videos": dirty}}).videos, [])

        async def mock(cfg, messages):
            self.assertIn("无匹配本轮条件", messages[-1]["content"])
            return LLMResult(text="无真实样本，使用共性拍摄方法。")

        text, *_ = asyncio.run(breakdown(RunInput(), self.primary, None, mock,
                                missing.evidence, missing.videos, missing.source))
        self.assertIn("共性拍摄方法", text)
        self.assertIn("无匹配本轮条件", self.html)

    def test_03_backup_facts_and_image(self):
        report = selection_report("【备选商品1】\n佣金率：99%", self.sel)
        for content in (report, self.html):
            self.assertEqual(content.count("备选理由："), 2)
            for item in ("31.5%", "800~1500件", "3万~5万+", "独立包装"):
                self.assertIn(item, content)
        self.assertNotIn("99%", report)
        self.assertNotEqual(backup_evidence(self.b1, self.primary, 1)[1], backup_evidence(self.b2, self.primary, 2)[1])
        self.assertIn("接口未返回主图", self.html)
        self.assertIn("已返回主图，加载失败", self.html)
        image = "https://fixture.invalid/product.png"
        self.assertEqual(pick_product_image({"商品主图": {"url_list": ["", "//fixture.invalid/product.png"]}}), image)
        req = httpx.Request("GET", image)
        with patch("httpx.get", side_effect=[httpx.Response(403, request=req),
                   httpx.Response(200, request=req, content=b"image", headers={"content-type": "image/png"})]) as get:
            self.assertEqual(_download_image_uri(image, product_image=True), "data:image/png;base64,aW1hZ2U=")
            self.assertEqual(get.call_args.kwargs["headers"]["Referer"], "https://www.chanmama.com/")

    def test_04_risk_full_width(self):
        self.assertIn('<div class="card tight ops-only"><div class="card-h"><h4>风险点</h4>', self.html)

    def test_05_admission_owners(self):
        checks = {c["item"]: c for c in self.admission["checks"]}
        self.assertEqual(checks["商品标题自带表述"]["status"], "待商家核实")
        self.assertEqual(checks["功效报告"]["owner"], "商家")
        self.assertIn("待达人/运营开拍前核对商品页", self.html)
        self.assertIn("核实状态 / 责任方", self.html)

    def test_06_template_legend(self):
        for text in ("模板说明：A = 强钩子痛点对比版", "B = 成分/质地种草测评版", "C = 情绪故事/日常陪伴版", "模板 A/B/C 通用（0-3s）"):
            self.assertIn(text, self.html)

    def test_07_jianying_only_track_and_export_grid(self):
        self.assertNotRegex(self.html, r"\bPR\b|不应出现在交付")
        self.assertEqual(self.html.count('<table class="md-table tbl-fixed track-table">'), 3)
        self.assertEqual(self.html.count('<dl class="export-grid">'), 3)
        self.assertIn("<td>卡点落在动作</td>", self.html)
        self.assertIn("<dt>画幅</dt><dd>9:16</dd>", self.html)
        self.assertIn("repeat(3,minmax(0,1fr))", self.html.split("@media print{", 1)[1])

    def test_08_material_three_columns(self):
        normalized = parse.normalize_template_materials(PLAN)
        tbl = md.all_tables(normalized)[1]
        self.assertEqual(tbl["headers"], ["素材编号", "素材内容与使用片段", "复用标记"])
        self.assertEqual(tbl["rows"], [["M1", "手持产品；0-3s", "复用"], ["M2", "包装；35-50s", "专属"]])
        tables = re.findall(r'<table class="md-table tbl-fixed material-table">(.*?)</table>', self.html, re.S)
        self.assertEqual(len(tables), 3)
        for table in tables:
            self.assertEqual(re.findall(r'width:(\d+)%', table), ["14", "70", "16"])
            for tr in re.findall(r"<tr>(.*?)</tr>", table, re.S):
                self.assertEqual(len(re.findall(r"<t[dh](?:\s|>)", tr)), 3)

    def test_09_review_metadata_storage_print_csv(self):
        control = re.search(r'<select[^>]+id="reviewNode">(.*?)</select>', self.html, re.S)[1]
        self.assertEqual(re.findall(r"<option[^>]*>(.*?)</option>", control),
                         [f"发布后{suffix}" for suffix in ("24小时", "3天", "7天", "14天", "30天")])
        self.assertIn("<option selected>发布后24小时", control)
        self.assertIn(f'<p id="selectionPeriod"><b>选品周期（只读）</b>：{WINDOW}</p>', self.html)
        for text in ('localStorage.setItem(REVIEW_KEY, JSON.stringify(collectReview()))', 'validReviewNode(reviewNode, restoredNode)',
                     'data-print-review-node>发布后24小时', 'state.selectionPeriod, state.reviewNode', r'"\uFEFF" + rows.map'):
            self.assertIn(text, self.html)

    def test_10_analyze_and_prompt_media_barrier(self):
        picture = "data:image/webp;base64," + "Ab01" * 100_000
        full = {"primary": {"full_name": "测试商品", "sales_amount_7d": "3万~5万+", "main_image": picture,
                            "selection_reason": "x" * 400_000}, "video_benchmarks": [{"cover": picture}],
                "raw_report": picture}
        payload = analysis_payload(full)
        self.assertLess(len(payload), 500)
        self.assertEqual(json.loads(payload)["primary"]["sales_amount_7d"], "3万~5万+")
        self.assertNotIn("Ab01", payload)
        self.assertNotIn("main_image", payload)
        count = []

        async def mock(cfg, messages):
            count.append(1)
            for message in messages:
                self.assertNotIn("Ab01", message["content"])
                self.assertNotIn("base64,", message["content"])
            return LLMResult(text="报告")

        asyncio.run(analyze(RunInput(), json.dumps(full, ensure_ascii=False), None, mock))
        asyncio.run(call_llm("breakdown", {"primary_product_name": "产品", "benchmark_1": "", "benchmark_2": "",
                    "benchmark_3": "", "finished_video": "", "video_evidence": picture}, None, mock, facts=picture))
        self.assertEqual(count, [1, 1])
        self.assertIn("data:image/png;base64,V0lORE9X", self.html)


    def test_11_compliance_targeted_repair_and_gate(self):
        rules = [
            {"pattern": "点击下方小黄车", "category": "诱导性用语", "replacement": "感兴趣可以看商品详情"},
            {"pattern": "舒缓", "category": "E 功效报告词", "replacement": "涂上去凉凉的、不闷"},
        ]
        # 1) 首次漏改 -> 自动触发定向复修并清零，且合并记账 Token
        calls = []

        async def mock_fix(cfg, messages):
            calls.append(messages[-1]["content"])
            if len(calls) == 1:
                return LLMResult(text=json.dumps({"script_final": "花字：点击下方小黄车；口播：上脸很舒缓"}, ensure_ascii=False), total_tokens=100)
            self.assertIn("点击下方小黄车", messages[-1]["content"])
            self.assertIn("涂上去凉凉的、不闷", messages[-1]["content"])
            return LLMResult(text=json.dumps({"script_final": "花字：感兴趣可以看商品详情；口播：涂上去凉凉的、不闷"}, ensure_ascii=False), total_tokens=80)

        clean, _, hits, res, _ = asyncio.run(polish_script("草稿", "[]", "", None, mock_fix, rules))
        self.assertEqual(len(calls), 2)
        self.assertEqual(hits, [])
        self.assertFalse(check_banned(clean, hits, "script_final"))
        self.assertEqual(res.total_tokens, 180)

        # 2) 若复修仍未清除违规词，照常返回 remaining 交给终检阻断
        calls2 = []

        async def mock_stubborn(cfg, messages):
            calls2.append(1)
            return LLMResult(text=json.dumps({"script_final": "花字：点击下方小黄车"}, ensure_ascii=False))

        _, _, hits2, *_ = asyncio.run(polish_script("草稿", "[]", "", None, mock_stubborn, rules))
        self.assertEqual(len(calls2), 2)
        self.assertTrue(check_banned("花字：点击下方小黄车", hits2, "script_final"))

        # 3) 仅命中主推品名自带词时，不触发无效复修
        calls3 = []

        async def mock_named(cfg, messages):
            calls3.append(1)
            return LLMResult(text=json.dumps({"script_final": "主推：某品牌舒缓精华液"}, ensure_ascii=False))

        _, _, hits3, *_ = asyncio.run(polish_script("草稿", "[]", "", None, mock_named, rules, protect_text="某品牌舒缓精华液"))
        self.assertEqual(len(calls3), 1)
        self.assertFalse(check_banned("主推：某品牌舒缓精华液", hits3, "script_final", {"舒缓"}))

    def test_12_compliance_flattens_dict_script_final(self):
        nested = {
            "script_final": {
                "0-3s": {"画面与景别": "近景特写", "花字与音效": "轻快提示音", "纯口播台词": "早八上脸很服帖"},
                "3-15s": {"画面与景别": "中景口播", "花字与音效": "无", "纯口播台词": "质地清爽不闷"},
            },
            "compliance_changes": "无",
        }

        async def mock_dict(cfg, messages):
            return LLMResult(text=json.dumps(nested, ensure_ascii=False))

        clean, _, hits, *_ = asyncio.run(polish_script("草稿", "[]", "", None, mock_dict, []))
        self.assertEqual(hits, [])
        self.assertNotIn("'", clean)
        self.assertIn("【时间段】0-3s", clean)
        self.assertIn("【纯口播台词】早八上脸很服帖", clean)

if __name__ == "__main__":
    unittest.main(verbosity=2)
