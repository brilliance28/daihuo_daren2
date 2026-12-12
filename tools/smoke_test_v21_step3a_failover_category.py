"""V2.1-3A offline API, connection lifetime, profile and migration smoke."""
import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import httpx
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import deps
from app.admin import router as admin
from app.chanmama.client import category_api_keyword
from app.chanmama.taxonomy import detect_precise
from app.chanmama.videos import filter_beauty_videos
from app.config import settings
from app.db import base
from app.db.init_db import init_db
from app.history import router as history
from app.industry_profiles import IndustryProfile, register_profile, use_profile
from app.llm import client as llm
from app.security import encrypt_secret
from app.workflow import router as workflow
from app.workflow import run
from app.workflow.inputs import TEST_CANDIDATES_JSON
from app.workflow.redlines import seed_patterns
from app.workflow.parse_request import extract_by_rules
from tools.fake_llm import fake_chat


def main(directory):
    p = Path(directory)
    with patch.multiple(settings, data_dir=p, db_path=p / "smoke.db", jwt_secret_file=p / "jwt",
                        fernet_key_file=p / "fernet"):
        with closing(sqlite3.connect(settings.db_path)) as old, old:
            old.execute("CREATE TABLE run_steps (id INTEGER PRIMARY KEY, run_id INTEGER, step TEXT, "
                        "status TEXT, duration_ms INTEGER, tokens INTEGER, error TEXT)")
            old.execute("INSERT INTO run_steps VALUES (1, 999, 'legacy', 'success', 0, 0, '')")
        init_db()
        init_db()
        with closing(base.connect()) as conn, conn:
            for name, value in (("failover_enabled", "0"), ("failover_model_config_ids", "[]")):
                conn.execute("INSERT OR REPLACE INTO settings(key,value) VALUES (?,?)", (name, value))
        with closing(base.connect()) as conn, conn:
            assert conn.execute("SELECT model_calls_json FROM run_steps WHERE id=1").fetchone()[0] == "[]"
            conn.execute("UPDATE api_keys SET is_active=0")
            conn.execute("UPDATE users SET must_change_password=0")
            users = {row["role"]: row["id"] for row in conn.execute("SELECT id,role FROM users")}
            headers = {role: {"Authorization": "Bearer " + deps.issue_session(conn, uid)} for role, uid in users.items()}
            ids = [conn.execute("INSERT INTO api_keys(label,provider,base_url,model,key_encrypted,is_active) "
                                "VALUES (?, 'openai', 'https://fixture.invalid/v1', ?, ?, ?)",
                                (model, model, encrypt_secret("fixture-key"), int(i == 0))).lastrowid
                   for i, model in enumerate(("primary", "backup", "last"))]
            ids.append(conn.execute("INSERT INTO api_keys(label,provider,base_url,model,key_encrypted,is_active) "
                                    "VALUES ('empty-key','openai','https://fixture.invalid/v1','empty-key','',1)").lastrowid)
            conn.execute("UPDATE api_keys SET is_active=1 WHERE id IN (?, ?)", (ids[1], ids[2]))
        app = FastAPI()
        for router in (admin.router, workflow.router, history.router):
            app.include_router(router, prefix="/api")
        live = set()

        class TrackingConnection:
            def __init__(self):
                self.conn = original_connect()
                live.add(self)
            def __getattr__(self, name):
                return getattr(self.conn, name)
            def close(self):
                self.conn.close()
                live.discard(self)
            def __enter__(self):
                return self.conn.__enter__()
            def __exit__(self, *args):
                return self.conn.__exit__(*args)

        original_connect = base.connect
        calls = []
        timeouts = []
        mode = "timeout"

        async def simulated(cfg, messages, **kwargs):
            assert not live, "SQLite connection open during LLM call"
            calls.append(cfg.model)
            timeouts.append(cfg.timeout_s)
            if cfg.model == "primary" or mode == "all":
                if mode == "connect":
                    raise httpx.ConnectError("offline")
                if mode == "timeout":
                    raise httpx.ReadTimeout("offline")
                raise llm.LLMError("offline", status_code={"429": 429, "501": 501, "all": 503, "401": 401}[mode])
            assert cfg.max_retries == 0
            if messages[-1]["content"].startswith("用户需求："):
                return llm.LLMResult(text='{"selection_criteria":"来自备用模型"}', model=cfg.model)
            return await fake_chat(cfg, messages)

        with patch.object(base, "connect", TrackingConnection), patch.object(run, "connect", TrackingConnection), \
             patch.object(deps, "connect", TrackingConnection), patch.object(llm, "chat", simulated), TestClient(app) as api:
            ah, sh = headers["admin"], headers["staff"]
            url = "/api/admin/settings"
            assert api.get(url, headers=ah).json()["failover_enabled"] is False
            assert api.patch(url, headers=sh, json={"failover_enabled": True}).status_code == 403
            for bad in ([ids[1], ids[1]], [9999]):
                result = api.patch(url, headers=ah, json={"failover_model_config_ids": bad})
                assert result.status_code == 400 and result.json()["detail"]["code"] == "INVALID_FAILOVER_MODELS"
            assert api.patch(url, headers=ah, json={"failover_enabled": True,
                "failover_model_config_ids": [ids[1], ids[2]]}).status_code == 200
            with closing(base.connect()) as conn:
                conn.execute("UPDATE settings SET value=? WHERE key='failover_model_config_ids'",
                             (json.dumps([ids[1], ids[3], ids[2]]),))
                conn.commit()
            for method, kwargs in ((api.delete, {}), (api.patch, {"json": {"model": " "}})):
                result = method(f"/api/admin/llm-configs/{ids[1]}", headers=ah, **kwargs)
                assert result.status_code == 409 and result.json()["detail"]["code"] == "FAILOVER_MODEL_IN_USE"
            for mode in ("connect", "timeout", "429", "501"):
                calls.clear()
                timeouts.clear()
                result = api.post("/api/parse-request", headers=sh, json={"text": "查面膜"})
                assert result.status_code == 200 and result.json()["source"] == "llm", result.text
                assert result.json()["params"]["selection_criteria"] == "查面膜"
                assert result.json()["params"]["sub_keywords"] == ["面膜"]
                assert calls == ["primary", "backup"], calls
                # 空 Key 占位配置被明确跳过，随后落到有效备用
                audit_detail = json.loads(api.get("/api/admin/audit-log", headers=ah).json()[0]["detail"])
                assert any(x.get("reason") == "API_KEY_MISSING" for x in audit_detail["failover_reasons"])
                assert timeouts == [9.0, 9.0], timeouts
                audit = api.get("/api/admin/audit-log", headers=ah).json()[0]
                assert audit["action"] == "parse_request_model"
                assert json.loads(audit["detail"])["actual_model_config_id"] == ids[1]

            def new_run():
                timeouts.clear()
                response = api.post("/api/runs", headers=sh, json={"candidate_products": TEST_CANDIDATES_JSON,
                                    "reference_brand": "珀莱雅", "selection_criteria": "近30天销量高、适合25-35岁抗初老"})
                assert response.status_code == 200, response.text
                rid = response.json()["run_id"]
                run.TASKS[rid].join(timeout=10)
                assert not run.TASKS[rid].is_alive()
                detail = api.get(f"/api/runs/{rid}", headers=ah).json()
                staff = api.get(f"/api/runs/{rid}/result", headers=sh).json()
                # runs 顺延遵循各模型配置自身 timeout_s(夹具 180s)，不被 30 秒硬截断
                assert timeouts and all(t == 180.0 for t in timeouts), timeouts
                return detail, staff

            for mode, reason in (("timeout", "TIMEOUT"), ("429", "HTTP_429"), ("501", "HTTP_501")):
                detail, staff = new_run()
                assert detail["status"] == "success", detail.get("error")
                model_calls = [c for s in detail["steps"] for c in s["model_calls"]]
                assert len(model_calls) == 9, model_calls
                assert all(c["actual_model"] == "backup" and c["failover_used"] and c["failover_count"] == 1
                           and c["failover_reasons"][0]["reason"] == reason for c in model_calls)
                assert set(staff) == {"run_id", "status", "duration_ms", "board_available", "result", "error"}
                assert "model_calls" not in staff["result"]
            mode = "all"
            calls.clear()
            timeouts.clear()
            result = api.post("/api/parse-request", headers=sh, json={"text": "查面膜"})
            assert result.status_code == 200 and result.json()["source"] == "rules"
            assert result.json().get("degraded_to") == "local_rules"
            assert calls == ["primary", "backup", "last"]
            assert timeouts == [9.0, 9.0, 9.0], timeouts
            audit_detail = json.loads(api.get("/api/admin/audit-log", headers=ah).json()[0]["detail"])
            assert audit_detail.get("degraded_to") == "local_rules"
            detail, staff = new_run()
            assert detail["status"] == "failed" and staff["result"] is None and not staff["board_available"]
            failure = detail["steps"][-1]["model_calls"][0]
            assert failure["actual_model"] is None and failure["failover_count"] >= 2
            assert [x["reason"] for x in failure["failover_reasons"] if x.get("reason") != "API_KEY_MISSING"] == ["HTTP_503"] * 3
            assert any(x.get("reason") == "API_KEY_MISSING" for x in failure["failover_reasons"])
            mode = "401"
            calls.clear()
            timeouts.clear()
            assert api.post("/api/parse-request", headers=sh, json={"text": "查面膜"}).json()["source"] == "rules"
            assert calls == ["primary"]
            assert timeouts == [9.0], timeouts
            assert api.patch(url, headers=ah, json={"model_lock_enabled": True, "locked_model_config_id": ids[0]}).status_code == 200
            for method, kwargs in ((api.delete, {}), (api.patch, {"json": {"model": " "}})):
                result = method(f"/api/admin/llm-configs/{ids[0]}", headers=ah, **kwargs)
                assert result.status_code == 409 and result.json()["detail"]["code"] == "LOCKED_MODEL_IN_USE"
            calls.clear()
            timeouts.clear()
            assert api.post("/api/parse-request", headers=sh, json={"text": "查面膜"}).json()["source"] == "rules"
            assert calls == ["primary"] and timeouts == [9.0], (calls, timeouts)
            audit_detail = json.loads(api.get("/api/admin/audit-log", headers=ah).json()[0]["detail"])
            assert any(x.get("reason") == "GLOBAL_MODEL_LOCKED" for x in audit_detail["failover_reasons"])
            calls.clear()
            timeouts.clear()
            detail, _ = new_run()
            assert detail["status"] == "failed" and calls == ["primary"]

            seed = p / "home_redlines.json"
            seed.write_text('[{"word":"虚构功效","category":"B"}]', encoding="utf-8")
            register_profile(IndustryProfile(name="smoke_home", default_category="家居", subcategories={"家居": ["收纳盒"]},
                category_ids={"家居": "12345"}, category_keywords={"家居": "家居"}, keyword_ids={"家居": "12345"},
                video_include="收纳", video_exclude="口红", redline_seed=seed))
            assert extract_by_rules("找口红")["category"] == "彩妆香氛"
            assert detect_precise("找贴片面膜").word == "贴片面膜"
            videos = [{"title": "口红教程"}, {"title": "收纳盒教程"}]
            assert filter_beauty_videos(videos, require_beauty=True) == videos[:1]
            with use_profile("smoke_home"):
                assert filter_beauty_videos(videos, require_beauty=True) == videos[1:]
                assert category_api_keyword("收纳盒") == "家居"
                assert seed_patterns()[0]["pattern"] == "虚构功效"
            assert api.patch(url, headers=ah, json={"industry_profile": "smoke_home"}).status_code == 200
            result = api.post("/api/parse-request", headers=sh, json={"text": "找收纳盒"}).json()
            assert result["params"]["category"] == "家居" and result["params"]["sub_category"] == "收纳盒"
            assert not live
    print("PASS V2.1-3A: failover, lock, RBAC, DB lifetime, legacy migration, industry profiles")


if __name__ == "__main__":
    with TemporaryDirectory(prefix="wb-step3a-") as directory:
        main(directory)
