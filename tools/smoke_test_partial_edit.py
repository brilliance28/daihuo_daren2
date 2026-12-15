"""局部改稿离线验收：实际 API、双连接临时 SQLite、内存剪映包。"""
import asyncio
import io
import json
import sqlite3
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from app import deps
from app.db.base import ensure_schema
from app.history.router import router as history
from app.llm import client as llm
from app.workflow import partial_edit as edit
from app.workflow.redlines import seed_patterns
from app.workflow.router import router
from tools.smoke_test_jianying_export import edit_list, fixture

BASE = "/api/runs/7"
URL = BASE + "/partial-edit"
NAME = "晴天洁面乳"
NEW = "早八出门前的洗漱台"


def sample():
    data = fixture()
    data["selection"] = {"primary": {"title": NAME, "full_name": NAME, "price": 129,
        "commission_rate": "15%", "selling_points": ["细腻泡沫"], "main_image": "data:image/png;base64,QUJD"},
        "backups": [{"title": "备选洁面乳", "price": 88}], "confirmed_candidate_id": "id1"}
    out = data["outputs"]
    out["script_final"] = out["script_final"].replace("【经典洁面】", NAME)
    out.update(shooting_guide=NAME + "实拍", selection_report="选品说明", breakdown_report="场景说明",
               final_deliverable="旧全案\n## 八、四关结论、达人分层与三版变体\n违规词多位置审查：旧结论\n## 十一、交付清单与效果回流\n保留历史证据")
    for k in "ABC":
        out["edit_list_" + k] = edit_list(k).replace(k + "花字5", NAME + "到手价：129元")
    out["selection"] = data["selection"]
    data.update(extras={"video_benchmarks": [{"title": "样本", "cover": "data:image/png;base64,REVG"}]},
                dashboard_html="原始看板", total_tokens=10, issues=[])
    return data


class PartialEdit(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="wb-partial-")))
        self.path = root / "isolated.db"
        self.db = sqlite3.connect(self.path, check_same_thread=False)
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        ensure_schema(self.db)
        self.data = sample()
        with self.db:
            self.db.execute("INSERT INTO runs(id,user_id,status,inputs_json,result_json,total_tokens) "
                            "VALUES(7,1,'success',?,?,10)", (json.dumps({"selection_mode": "two_stage"}), json.dumps(self.data)))
            self.db.execute("INSERT INTO api_keys(label,provider,base_url,model,key_encrypted,is_active) "
                            "VALUES('local','mock','','offline-model','',1)")
            self.db.executemany("INSERT OR IGNORE INTO banned_words(word,category) VALUES(?,?)",
                                [(p["pattern"], p["category"]) for p in seed_patterns()])
        self.user = {"id": 1, "role": "staff", "must_change_password": False}
        app = FastAPI()
        app.include_router(router, prefix="/api")
        app.include_router(history, prefix="/api")
        app.dependency_overrides[deps.get_current_user] = lambda: self.user
        app.dependency_overrides[deps.get_db] = lambda: self.db
        self.enterContext(patch("app.deps.connect", side_effect=AssertionError("unexpected DB")))
        # Windows asyncio 的唤醒管道依赖本地 socketpair，拦截外部 HTTP 传输而非该管道。
        for method in ("socket.create_connection", "httpx.HTTPTransport.handle_request",
                       "httpx.AsyncHTTPTransport.handle_async_request"):
            self.enterContext(patch(method, side_effect=AssertionError("network disabled")))
        self.chat = self.enterContext(patch.object(llm, "chat", side_effect=self.reply))
        self.client = self.enterContext(TestClient(app))
        self.answer = self.data["outputs"]["edit_list_A"].replace("A花字1", NEW)

    async def reply(self, cfg, messages, **kwargs):
        self.assertFalse(self.db.in_transaction)
        self.assertEqual(cfg.provider, "mock")
        return llm.LLMResult(text=self.answer, total_tokens=17, model=cfg.model)

    def post(self, target="template_a", instruction="  改写开头  ", section="开头钩子"):
        return self.client.post(URL, json=dict(target=target, instruction=instruction, section=section))

    def state(self):
        return tuple(self.db.execute("SELECT result_json,total_tokens,status FROM runs WHERE id=7").fetchone())

    def save(self):
        with self.db:
            self.db.execute("UPDATE runs SET result_json=?", (json.dumps(self.data),))

    def package(self):
        res = self.client.get(BASE + "/jianying-pack?plan=A")
        self.assertEqual(res.status_code, 200)
        with zipfile.ZipFile(io.BytesIO(res.content)) as z:
            return (z.read("A/subtitles.srt"), json.loads(z.read("A/draft_content.json")),
                    json.loads(z.read("A/timeline_manifest.json")))

    def track(self, draft, index):
        texts = {m["id"]: json.loads(m["content"])["text"] for m in draft["materials"]["texts"]}
        return [texts[s["material_id"]] for s in draft["tracks"][index]["segments"]]

    def rejected(self, code, status=422, **kwargs):
        old = self.state()
        res = self.post(**kwargs)
        self.assertEqual(res.status_code, status, res.text[:450])
        self.assertEqual(self.state(), old)
        detail = res.json()["detail"]
        self.assertEqual(detail["code"], code)
        self.assertTrue(detail["message"])
        return detail

    def test_template_board_and_pack(self):
        srt, _, _ = self.package()
        res = self.post()
        self.assertEqual(res.status_code, 200, res.text[:450])
        body = res.json()
        self.assertTrue(body["board_available"])
        self.assertEqual(body["issues"], [])
        self.assertEqual(body["edit_history_count"], 1)
        raw, tokens, status = self.state()
        saved = json.loads(raw)
        self.assertEqual((tokens, status, saved["total_tokens"]), (27, "success", 27))
        self.assertEqual(body["updated_text"], saved["outputs"]["edit_list_A"])
        self.assertIn(NEW, body["updated_text"])
        self.assertIn(NEW, saved["final_deliverable"])
        self.assertIn("保留历史证据", saved["final_deliverable"])
        self.assertNotIn("旧结论", saved["final_deliverable"])
        self.assertEqual(saved["final_deliverable"], saved["outputs"]["final_deliverable"])
        self.assertIn(NEW, saved["dashboard_html"])
        self.assertIn(saved["selection"]["primary"]["main_image"], saved["dashboard_html"])
        self.assertIn(saved["extras"]["video_benchmarks"][0]["cover"], saved["dashboard_html"])
        self.assertEqual(self.client.get(BASE + "/board").text, saved["dashboard_html"])
        self.assertEqual(saved["extras"]["partial_edits"], [body["edit_record"]])
        self.assertEqual(body["edit_record"]["instruction"], "改写开头")
        self.assertEqual(body["edit_record"]["model_used"], "offline-model")
        self.assertEqual(len(body["edit_record"]), 11)
        for k in ("edit_list_B", "edit_list_C", "script_final", "selection", "script_variants", "shooting_guide"):
            self.assertEqual(saved["outputs"][k], self.data["outputs"][k])
        self.assertEqual(saved["selection"], self.data["selection"])
        self.assertEqual(saved["extras"]["video_benchmarks"], self.data["extras"]["video_benchmarks"])
        new_srt, draft, manifest = self.package()
        self.assertEqual(new_srt, srt)
        self.assertEqual(self.track(draft, 2)[0], NEW)
        self.assertEqual(manifest["segments"][0]["overlay"], NEW)
        context = json.loads(self.chat.call_args.args[1][1]["content"])
        self.assertEqual(context["原文"], self.data["outputs"]["edit_list_A"])
        self.assertEqual(context["商品"], NAME)
        self.assertNotIn("video_benchmarks", context)

    def test_script_srt_and_history(self):
        self.assertEqual(self.post().status_code, 200)
        self.answer = self.data["outputs"]["script_final"].replace("先看这个！", "出门前看看泡沫！")
        res = self.post("script", section=None)
        self.assertEqual(res.status_code, 200, res.text[:450])
        self.assertEqual(res.json()["edit_history_count"], 2)
        self.assertEqual(self.state()[1], 44)
        srt, draft, manifest = self.package()
        self.assertIn("出门前看看泡沫！", srt.decode())
        self.assertNotIn("先看这个！", srt.decode())
        self.assertEqual(self.track(draft, 1)[0], "出门前看看泡沫！")
        self.assertEqual(manifest["segments"][0]["overlay"], NEW)

    def test_repair_and_sanitize(self):
        self.answer = self.answer.replace("129元", "888元").replace(NEW, "最好看的一幕")
        res = self.post(section=None)
        self.assertEqual(res.status_code, 200, res.text[:450])
        body = res.json()
        self.assertIn("到手价：129元", body["updated_text"])
        self.assertNotIn("888元", body["updated_text"])
        self.assertNotIn("最好", body["updated_text"])
        self.assertTrue(body["repairs"] and body["wording_fixes"])
        self.assertEqual(body["repairs"], body["edit_record"]["repairs"])

    def test_redline_preserves_snapshot(self):
        with self.db:
            self.db.execute("INSERT INTO banned_words(word,category) VALUES('特效保证','A 极限词')")
        self.answer = self.answer.replace(NEW, "特效保证，七天见效")
        detail = self.rejected("PARTIAL_EDIT_REDLINE_BLOCKED")
        self.assertCountEqual(detail["hits"], ["七天见效", "特效保证"])
        self.assertEqual(self.client.get(BASE + "/board").text, "原始看板")

    def test_medical_residual(self):
        # 清除器保护商品原名，但硬终检不豁免 B 类。
        with self.db:
            self.db.execute("INSERT INTO banned_words(word,category) VALUES(?, 'B 医疗疗效')", (NAME,))
        self.assertIn(NAME, self.rejected("PARTIAL_EDIT_REDLINE_BLOCKED")["hits"])

    def test_validation_no_write(self):
        original = self.answer
        for answer in (original.replace("0-3s", "0-8s"), original.replace(NEW, "到手价：88元"),
                       original.replace(NEW, "券后价99.9元"), original.replace("- 花字标注：" + NEW, "")):
            self.answer = answer
            self.assertTrue(self.rejected("PARTIAL_EDIT_VALIDATION_FAILED")["issues"])
        self.answer = self.data["outputs"]["script_final"].replace("【纯口播台词】", "", 1)
        self.rejected("PARTIAL_EDIT_VALIDATION_FAILED", target="script")

    def test_permissions(self):
        self.user.update(id=2)
        self.assertEqual(self.post().status_code, 403)
        self.assertEqual(self.client.post(URL.replace("/7/", "/8/"), json={"target": "script", "instruction": "改稿"}).status_code, 404)
        self.user.update(must_change_password=True)
        self.assertEqual(self.post().status_code, 403)
        self.chat.assert_not_called()
        self.user.update(role="admin", must_change_password=False)
        self.assertEqual(self.post().json()["edit_record"]["user_id"], 2)

    def test_not_ready(self):
        for status in ("running", "awaiting_confirmation", "validation_failed"):
            with self.db:
                self.db.execute("UPDATE runs SET status=?", (status,))
            self.rejected("PARTIAL_EDIT_NOT_READY", 409)
        with self.db:
            self.db.execute("UPDATE runs SET status='success',result_json='broken'")
        self.rejected("PARTIAL_EDIT_NOT_READY", 409)
        del self.data["outputs"]["edit_list_A"]
        self.save()
        self.rejected("PARTIAL_EDIT_TARGET_NOT_FOUND", 400)
        self.data["outputs"] = {}
        self.save()
        self.rejected("PARTIAL_EDIT_NOT_READY", 409)
        self.chat.assert_not_called()

    def test_input(self):
        for bad in ("", "  ", " 改 ", "改" * 501):
            self.assertEqual(self.post(instruction=bad).status_code, 422)
        self.assertEqual(self.post("draft_script").status_code, 422)
        self.chat.assert_not_called()

    def test_other_templates_and_verified_decimal(self):
        primary = self.data["selection"]["primary"]
        primary.update(price=0, field_meta={"actual_price": {"value": 129.99, "status": "verified_external",
                                                             "source": "manual_verify"}})
        for letter in "ABC":
            key = "edit_list_" + letter
            self.data["outputs"][key] = self.data["outputs"][key].replace("到手价：129元", "到手价待核对")
        self.save()
        for letter in "BC":
            self.answer = self.data["outputs"]["edit_list_" + letter].replace(letter + "花字1", NEW)
            response = self.post("template_" + letter.lower())
            self.assertEqual(response.status_code, 200, response.text[:400])
        saved = json.loads(self.state()[0])
        self.assertIn("129.99", saved["dashboard_html"])
        self.assertEqual(saved["selection"], self.data["selection"])
        self.assertEqual(saved["outputs"]["edit_list_A"], self.data["outputs"]["edit_list_A"])
        self.answer = self.answer.replace(NEW, "到手价：130元")
        self.rejected("PARTIAL_EDIT_VALIDATION_FAILED", target="template_c")

    def test_failures(self):
        with patch.object(edit, "render_board", side_effect=ValueError("render")):
            self.rejected("PARTIAL_EDIT_RENDER_FAILED", 500)
        self.answer = ""
        self.rejected("MODEL_FAILOVER_FAILED", 503)

    def test_injected_chat_concurrent_commit(self):
        async def other_writer(cfg, messages, **kwargs):
            self.assertFalse(self.db.in_transaction)
            other = sqlite3.connect(self.path, timeout=0)
            try:
                with other:
                    other.execute("UPDATE runs SET result_json='{}' WHERE id=7")
            finally:
                other.close()
            return await self.reply(cfg, messages)

        payload = edit.PartialEditIn(target="template_a", instruction="切换镜头")
        with self.assertRaises(HTTPException) as caught:
            asyncio.run(edit.run_partial_edit(self.db, 7, self.user, payload, chat_fn=other_writer))
        self.assertEqual(caught.exception.status_code, 409)
        self.assertEqual(caught.exception.detail["code"], "PARTIAL_EDIT_CONFLICT")
        self.assertEqual(self.state(), ("{}", 10, "success"))
        self.assertFalse(self.db.in_transaction)
        self.chat.assert_not_called()


    def test_fence_strip_and_targeted_repair_pass(self):
        self.answer = "```markdown\n" + self.answer + "\n```"
        res = self.post()
        self.assertEqual(res.status_code, 200, res.text[:450])
        self.assertIn(NEW, res.json()["updated_text"])

        bad_heading = self.data["outputs"]["edit_list_A"].replace("A花字1", NEW).replace("0-3s", "0-8s", 1)
        good_reply = self.data["outputs"]["edit_list_A"].replace("A花字1", "改稿后的口语短句")
        seen = []

        async def two_step(cfg, messages, **kwargs):
            seen.append(messages[-1]["content"])
            txt = bad_heading if len(seen) == 1 else good_reply
            return llm.LLMResult(text=txt, total_tokens=11, model=cfg.model)

        self.chat.side_effect = two_step
        res2 = self.post()
        self.assertEqual(res2.status_code, 200, res2.text[:450])
        self.assertEqual(len(seen), 2)
        self.assertIn("PARTIAL_EDIT_VALIDATION_FAILED", seen[1])
        self.assertIn("改稿后的口语短句", res2.json()["updated_text"])

if __name__ == "__main__":
    unittest.main(verbosity=2)
