"""剪映工程包：真实 FastAPI 路由、内存 SQLite 与离线运行结果。"""
import io
import json
import sqlite3
import sys
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch
from urllib.parse import unquote

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import deps
from app.export.jianying_zip import build_jianying_zip
from app.history.router import router
from app.workflow.confirmation import AWAITING, TWO_STAGE

URL = "/api/runs/7/jianying-pack"
FILES = ("draft_content.json", "draft_meta_info.json", "timeline_manifest.json", "subtitles.srt", "README.md")
TIMES = ((0, 3), (3, 15), (15, 35), (35, 50), (50, 58))
LINES = ["先看这个！", "这支【经典洁面】怎么样？", "仔细看，别眨眼。", "我会这样使用它。", "活动以页面为准。"]
CREATED = "2026-12-13 12:00:00"


def edit_list(key):
    parts = [f"# 剪辑清单｜方案{key}", "## 时间轴"]
    for i, (a, b) in reversed(list(enumerate(TIMES, 1))):
        parts.extend([f"### 片段{i}｜{a}-{b}s", f"- 画面处理：{key}画面{i}",
                      f"- 花字标注：{key}花字{i}", f"- 音效：{key}轻响{i}"])
    parts.extend(["## 剪映工程参数", f"- 主视频轨：{key}专属参数", "## 核心转化帧",
                  "### 转化帧1", "- 时间码：3-15s", "- 画面内容：同光源对比",
                  "### 转化帧2", "- 时间码：50-58s", "- 画面内容：包装定格",
                  "## 素材需求", "| 编号 | 使用 | 备注 |", "| --- | --- | --- |",
                  "| 素材1 | 手部特写 | 共用 |", "## 视频导出", "- 帧率：30fps"])
    return "\n".join(parts)


def fixture():
    script = "\n".join(f"【时间段】{a}-{b}s\n【画面与景别】实拍{i}\n【花字与音效】要点{i}；音效：鼓点\n"
                       f"【纯口播台词】（轻声）{LINES[i]}" for i, (a, b) in enumerate(TIMES))
    return {"selection": {"primary": {"title": "测试/洁面:*?", "brand": "示例", "product_id": "001",
                                      "promotion_id": "002", "price": 0, "commission_rate": "15%",
                                      "internal": "PRIVATE_MARKER"}},
            "outputs": {"script_final": script, "script_variants": "变体不得入包，到手价999元",
                        "shooting_guide": "## 分镜执行表\n### 镜头1 0-3s\n- 景别与机位：俯拍包装",
                        **{f"edit_list_{k}": edit_list(k) for k in "ABC"}}}


class Export(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:", check_same_thread=False)
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        self.db.execute("CREATE TABLE runs(id INTEGER PRIMARY KEY, user_id, status, inputs_json, "
                        "selection_checkpoint_json, result_json, created_at)")
        self.data = fixture()
        self.db.execute("INSERT INTO runs VALUES(7, 1, 'success', ?, NULL, ?, ?)",
                        (json.dumps({"selection_mode": TWO_STAGE}), json.dumps(self.data), CREATED))
        self.user = {"id": 1, "role": "staff", "must_change_password": False}
        self.app = FastAPI()
        self.app.include_router(router, prefix="/api")
        self.app.dependency_overrides[deps.get_db] = lambda: self.db
        self.app.dependency_overrides[deps.get_current_user] = lambda: self.user
        self.enterContext(patch("app.deps.connect", side_effect=AssertionError("no real DB")))
        self.enterContext(patch("socket.create_connection", side_effect=AssertionError("offline only")))
        self.client = self.enterContext(TestClient(self.app))

    def save(self):
        self.db.execute("UPDATE runs SET result_json=? WHERE id=7", (json.dumps(self.data),))

    def package(self, plan=None):
        response = self.client.get(URL, params={} if plan is None else {"plan": plan})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["content-type"], "application/zip")
        self.assertEqual(response.headers["x-content-type-options"], "nosniff")
        with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
            self.assertIsNone(archive.testzip())
            keys = "ABC" if plan == "all" else (plan or "A")
            self.assertCountEqual(archive.namelist(), [f"{k}/{n}" for k in keys for n in FILES])
            return {n: archive.read(n).decode("utf-8") for n in archive.namelist()}

    def test_download(self):
        for plan in ("A", "B", "C", "all"):
            with self.subTest(plan=plan):
                files = self.package(plan)
                self.assertNotIn("PRIVATE_MARKER", str(files))
                self.assertNotIn("999元", str(files))
        header = self.client.get(URL).headers["content-disposition"]
        self.assertIn('filename="jianying-run-7-A.zip"', header)
        self.assertRegex(unquote(header), r"filename\*=UTF-8''剪映工程包-测试洁面-\d{8}\.zip$")
        spec = self.app.openapi()["paths"][URL.replace("/7/", "/{run_id}/")]["get"]
        self.assertEqual(list(spec["responses"]["200"]["content"]), ["application/zip"])

    def test_draft(self):
        files = self.package("all")
        ids = set()
        for key in "ABC":
            draft = json.loads(files[f"{key}/draft_content.json"])
            meta = json.loads(files[f"{key}/draft_meta_info.json"])
            self.assertEqual(draft["id"], meta["draft_id"])
            ids.add(meta["draft_id"])
            self.assertGreater(meta["tm_draft_create"], 0)
            self.assertEqual(meta["tm_duration"], 58_000_000)
            self.assertEqual(draft["duration"], 58_000_000)
            for item in (meta, draft):
                self.assertEqual(item["canvas_config"], {"width": 1080, "height": 1920, "ratio": "9:16"})
                self.assertEqual(item["fps"], 30)
            self.assertEqual([t["type"] for t in draft["tracks"]], ["video", "text", "text", "audio"])
            materials = {m["id"]: m for group in draft["materials"].values() for m in group}
            self.assertEqual(len(materials), 20)
            for idx, track in enumerate(draft["tracks"]):
                self.assertEqual(len(track["segments"]), 5)
                for i, (clip, (a, b)) in enumerate(zip(track["segments"], TIMES)):
                    self.assertEqual(clip["target_timerange"], {"start": a*10**6, "duration": (b-a)*10**6})
                    asset = materials[clip["material_id"]]
                    if idx in (1, 2):
                        self.assertEqual(json.loads(asset["content"])["text"], LINES[i] if idx == 1 else f"{key}花字{i+1}")
                    else:
                        self.assertEqual(asset["path"], "")
        self.assertEqual(len(ids), 3)

    def test_manifest(self):
        files = self.package("all")
        for key in "ABC":
            data = json.loads(files[f"{key}/timeline_manifest.json"])
            self.assertEqual(data["plan"], key)
            self.assertEqual(data["primary"]["product_id"], "001")
            self.assertEqual(data["primary"]["price"], "待核对（接口未返回）")
            self.assertEqual([s["line"] for s in data["segments"]], LINES)
            self.assertEqual([s["scene"] for s in data["segments"]], [f"{key}画面{i}" for i in range(1, 6)])
            self.assertEqual(data["segments"][4]["sound"], key + "轻响5")
            self.assertEqual([f["content"] for f in data["frames"]], ["同光源对比", "包装定格"])
            self.assertEqual(data["material_rows"][0]["use"], "手部特写")
            self.assertIn(key + "专属参数", str(data["jianying"]))
            self.assertIn("30fps", str(data["export"]))
            self.assertIn("俯拍包装", files[f"{key}/README.md"])
            self.assertIn("手部特写", files[f"{key}/README.md"])

    def test_srt(self):
        files = self.package("all")
        expected = [f"{i}\n00:00:{a:02d},000 --> 00:00:{b:02d},000\n{LINES[i-1]}"
                    for i, (a, b) in enumerate(TIMES, 1)]
        for key in "ABC":
            self.assertEqual(files[f"{key}/subtitles.srt"].strip().split("\n\n"), expected)

    def test_price(self):
        for price in (None, -1, 0, "0.00", "未知", 25.78):
            product = self.data["selection"]["primary"]
            if price is None:
                product.pop("price", None)
            else:
                product["price"] = price
            self.save()
            files = self.package()
            value = json.loads(files["A/timeline_manifest.json"])["primary"]["price"]
            self.assertEqual(value, 25.78 if price == 25.78 else "待核对（接口未返回）")
            self.assertNotIn("元", files["A/subtitles.srt"])

    def test_repeatable(self):
        payload = self.client.get(URL).content
        self.assertEqual(payload, self.client.get(URL + "?plan=A").content)
        self.assertEqual(payload, build_jianying_zip(self.data, created_at=CREATED))
        self.assertEqual(build_jianying_zip({}), build_jianying_zip({}))
        with self.assertRaises(ValueError):
            build_jianying_zip({}, "../A")

    def test_access(self):
        self.user["id"] = 2
        response = self.client.get(URL)
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json()["detail"]["code"], "RUN_NOT_FOUND")
        self.user["role"] = "admin"
        self.package()
        self.user["must_change_password"] = True
        self.assertEqual(self.client.get(URL).status_code, 403)
        del self.app.dependency_overrides[deps.get_current_user]
        self.assertEqual(self.client.get(URL).status_code, 401)

    def test_guard(self):
        for status in (AWAITING, "running", "failed", "validation_failed"):
            self.db.execute("UPDATE runs SET status=?", (status,))
            response = self.client.get(URL)
            self.assertEqual(response.status_code, 404)
            self.assertEqual(response.json()["detail"]["code"], "JIANYING_PACK_NOT_AVAILABLE")
        self.db.execute("UPDATE runs SET inputs_json='{}', selection_checkpoint_json='{}'")
        self.assertEqual(self.client.get(URL).status_code, 404)

    def test_invalid(self):
        for bad in ("", "a", "D", "ALL", "../A"):
            self.assertEqual(self.client.get(URL, params={"plan": bad}).status_code, 422)

    def test_missing(self):
        self.db.execute("UPDATE runs SET inputs_json='{}'")
        outputs = self.data["outputs"]
        del outputs["edit_list_B"]
        outputs["edit_list_C"] = {"invalid": True}
        outputs["script_final"] = outputs["script_final"].replace("（轻声）" + LINES[1], "")
        self.save()
        files = self.package("all")
        for key in "BC":
            data = json.loads(files[f"{key}/timeline_manifest.json"])
            self.assertTrue(data["fallbacks"])
            self.assertEqual(len(data["frames"]), 2)
            self.assertEqual(data["missing_lines"], ["3-15s"])
            srt = files[f"{key}/subtitles.srt"]
            self.assertNotIn("实拍", srt)
            self.assertEqual(srt.count(" --> "), 4)
            self.assertIn("00:00:15,000 --> 00:00:35,000\n" + LINES[2], srt)
        for broken in ({}, {"outputs": None}, {"outputs": [1], "selection": "bad"},
                       {"outputs": {"script_final": {}, "shooting_guide": []}}):
            self.data = broken
            self.save()
            files = self.package("C")
            self.assertEqual(files["C/subtitles.srt"], "")
            self.assertEqual(len(json.loads(files["C/timeline_manifest.json"])["segments"]), 5)


if __name__ == "__main__":
    unittest.main()
