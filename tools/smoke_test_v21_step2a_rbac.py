# -*- coding: utf-8 -*-
"""2A: in-process ASGI, an isolated legacy SQLite fixture, and fake model calls."""
import json
import os
import sqlite3
import sys
import tempfile
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def smoke(folder):
    from fastapi.testclient import TestClient
    from app.config import settings
    from app.db.base import connect
    from app.security import hash_password
    from app.llm import client as llm
    from app.main import app
    from app.workflow import run
    from app.workflow.inputs import load_seed_candidates
    from tools.fake_llm import fake_chat

    settings.data_dir = folder
    settings.db_path = folder / "legacy.sqlite"
    settings.fernet_key_file = folder / ".fernet.key"
    settings.sample_seeds_dir = folder / "sample-seeds"
    with closing(sqlite3.connect(settings.db_path)) as conn, conn:
        conn.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, username TEXT NOT NULL UNIQUE, password_hash TEXT NOT NULL)")
        conn.execute("INSERT INTO users VALUES (7, 'original', ?)", (hash_password("Original123"),))
        conn.execute("CREATE TABLE runs (id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, status TEXT NOT NULL, inputs_json TEXT NOT NULL DEFAULT '{}', result_json TEXT NOT NULL DEFAULT '{}', duration_ms INTEGER NOT NULL DEFAULT 0, total_tokens INTEGER NOT NULL DEFAULT 0, error TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL DEFAULT (datetime('now')))")
        conn.execute("INSERT INTO runs (id, user_id, status) VALUES (18, 7, 'success')")

    def request(method, url, status=200, h=None, body=None, code=None):
        r = c.request(method, '/api' + url, headers=h, json=body)
        assert r.status_code == status, (method, url, r.status_code, r.text[:300])
        if code:
            assert r.json()['detail']['code'] == code, r.text
        return r

    def login(username, password, forced=False):
        data = request('POST', '/auth/login', body=dict(username=username, password=password)).json()
        assert data['must_change_password'] is forced
        return {'Authorization': 'Bearer ' + data['token']}

    def create(h, username, **kwargs):
        return request('POST', '/admin/users', h=h, body=dict(username=username, password='Initial123', **kwargs)).json()['id']

    def change(h, old='Initial123', new='Changed123'):
        assert request('POST', '/auth/change-password', h=h, body=dict(old_password=old, new_password=new)).json()['must_change_password'] is False

    async def chat(cfg, messages, **kwargs):
        seen.append(cfg.model)
        if messages[-1]['content'].startswith('用户需求：'):
            return llm.LLMResult(text=json.dumps({'reference_brand': '珀莱雅'}), prompt_tokens=1,
                                 completion_tokens=1, total_tokens=2, provider='mock', model=cfg.model)
        # The steps support the existing fake by passing it via chat_fn.
        return await fake_chat(cfg, messages)

    seen = []
    with TestClient(app) as c:
        admin = login('original', 'Original123')
        assert request('GET', '/auth/me', h=admin).json() == dict(id=7, username='original', role='admin', must_change_password=False)
        assert request('GET', '/runs/18', h=admin).json()['user_id'] == 7
        request('PATCH', '/admin/users/7', 400, admin, {'is_active': False}, 'CANNOT_DISABLE_SELF')
        uid = create(admin, 'test-staff')
        other_id = create(admin, 'test-other')
        for i in range(4):
            create(admin, f'team-{i}')
        accounts = request('GET', '/admin/users', h=admin).json()
        assert len(accounts) == 7 and all('password_hash' not in account for account in accounts)
        staff = login('test-staff', 'Initial123', True)
        extra = login('test-staff', 'Initial123', True)
        request('POST', '/auth/logout', h=extra)
        request('GET', '/auth/me', 401, extra, code='INVALID_SESSION')
        for method, path, body in [('POST', '/parse-request', {'text': '护肤选品'}), ('POST', '/runs', {}),
                                   ('GET', '/runs/18/result', None), ('GET', '/admin/users', None)]:
            request(method, path, 403, staff, body, 'MUST_CHANGE_PASSWORD')
        request('POST', '/auth/change-password', 400, staff, {'old_password': 'wrong', 'new_password': 'Changed123'}, 'INVALID_OLD_PASSWORD')
        short = request('POST', '/auth/change-password', 422, staff, {'old_password': 'Initial123', 'new_password': 'secret'[:5]})
        assert 'secre' not in short.text and 'Initial123' not in short.text
        change(staff)
        assert request('GET', '/auth/me', h=staff).json()['must_change_password'] is False
        for method, path in [('GET', '/admin/settings'), ('PATCH', '/admin/settings'), ('GET', '/admin/llm-configs'),
                             ('GET', '/admin/users'), ('GET', '/runs'), ('GET', '/runs/18'), ('POST', '/runs/18/snapshot'),
                             ('POST', '/chanmama/test')]:
            request(method, path, 403, staff, {} if method == 'PATCH' else None, 'ADMIN_REQUIRED')
        request('POST', f'/admin/users/{uid}/reset-password', h=admin, body={'new_password': 'Reset123'})
        request('GET', '/auth/me', 401, staff, code='INVALID_SESSION')
        request('POST', '/auth/login', 401, body={'username': 'test-staff', 'password': 'Changed123'}, code='INVALID_CREDENTIALS')
        staff = login('test-staff', 'Reset123', True)
        request('POST', '/runs', 403, staff, {}, 'MUST_CHANGE_PASSWORD')
        change(staff, 'Reset123', 'Changed456')
        request('PATCH', f'/admin/users/{uid}', h=admin, body={'is_active': False})
        request('GET', '/auth/me', 401, staff, code='INVALID_SESSION')
        request('PATCH', f'/admin/users/{uid}', h=admin, body={'is_active': True})
        request('GET', '/auth/me', 401, staff, code='INVALID_SESSION')
        staff = login('test-staff', 'Changed456')
        other = login('test-other', 'Initial123', True)
        change(other)
        request('GET', f'/runs/18/result', 404, staff, code='RUN_NOT_FOUND')
        request('GET', f'/runs/18/board', 404, staff, code='RUN_NOT_FOUND')

        # Two model rows: activate one and lock the other (intentionally inactive).
        with closing(connect()) as conn, conn:
            conn.execute('UPDATE api_keys SET is_active = 0')
            conn.execute("INSERT INTO api_keys (label,provider,model,is_active) VALUES ('default','mock','default-model',1)")
            model_id = conn.execute("INSERT INTO api_keys (label,provider,model) VALUES ('lock','mock','locked-model')").lastrowid
        request('PATCH', '/admin/settings', 400, admin, {'model_lock_enabled': True}, 'INVALID_LOCKED_MODEL')
        request('PATCH', '/admin/settings', h=admin, body={'model_lock_enabled': True, 'locked_model_config_id': model_id})
        settings_json = request('GET', '/admin/settings', h=admin).json()
        assert settings_json['model_lock_enabled'] is True and settings_json['locked_model_config_id'] == model_id
        request('DELETE', f'/admin/llm-configs/{model_id}', 409, admin, code='LOCKED_MODEL_IN_USE')
        from app.workflow import router as workflow_router
        start = run.start_run

        with patch.object(llm, 'chat', chat), \
             patch.object(workflow_router, 'start_run', side_effect=lambda *a, **kw: start(*a, chat_fn=chat, **kw)), \
             patch.object(run, 'validate_run', return_value=[]), \
             patch.object(run.script_variants, 'overlap_issues', return_value=[]), \
             patch.object(run.script_variants, 'variant_issues', return_value=[]):
            for h in (staff, admin):
                assert request('POST', '/parse-request', h=h, body={'text': '帮我做珀莱雅护肤选品', 'model': 'other'}).json()['source'] == 'llm'
            with closing(connect()) as conn, conn:
                pending_id = conn.execute("INSERT INTO runs (user_id, status) VALUES (?, 'running')", (uid,)).lastrowid
            pending = request('GET', f'/runs/{pending_id}/result', h=staff).json()
            assert pending == dict(run_id=pending_id, status='running', duration_ms=0, board_available=False, result=None, error=None)
            request('GET', f'/runs/{pending_id}/board', 404, staff, code='BOARD_NOT_AVAILABLE')
            launched = request('POST', '/runs', h=staff, body={'selection_table_data': load_seed_candidates(), 'model': 'other'}).json()
            run_id = launched['run_id']
            thread = run.TASKS[run_id]
            thread.join(25)
            assert not thread.is_alive()
            delivery = request('GET', f'/runs/{run_id}/result', h=staff).json()
            assert delivery['status'] == 'success' and delivery['board_available'] is True, request('GET', f'/runs/{run_id}', h=admin).json().get('error')
            assert set(delivery) == {'run_id', 'status', 'duration_ms', 'board_available', 'result', 'error'}
            assert set(delivery['result']) <= {'dashboard_html', 'guide_tip', 'final_deliverable', 'query_scope', 'suggestions'}
            assert request('GET', f'/runs/{run_id}/board', h=staff).text == delivery['result']['dashboard_html']
            for suffix in ('result', 'board'):
                request('GET', f'/runs/{run_id}/{suffix}', 404, other, code='RUN_NOT_FOUND')
                request('GET', f'/runs/{run_id}/{suffix}', h=admin)
            request('GET', f'/runs/{run_id}', 403, staff, code='ADMIN_REQUIRED')
            assert request('GET', f'/runs/{run_id}', h=admin).json()['steps']
            assert len(seen) > 2 and set(seen) == {'locked-model'}, seen
            request('PATCH', '/admin/settings', h=admin, body={'model_lock_enabled': False, 'locked_model_config_id': None})
            request('POST', '/parse-request', h=staff, body={'text': '帮我做珀莱雅护肤选品'})
            assert seen[-1] == 'default-model'

        second_id = create(admin, 'second-admin', role='admin')
        second = login('second-admin', 'Initial123', True)
        change(second)
        request('PATCH', '/admin/users/7', h=second, body={'is_active': False})
        request('GET', '/auth/me', 401, admin, code='INVALID_SESSION')
        request('PATCH', f'/admin/users/{second_id}', 400, second, {'is_active': False}, 'CANNOT_DISABLE_SELF')
        # The separate last-admin guard must also reject a request that passed
        # role lookup just before its requester was concurrently deactivated.
        from app.admin.router import patch_user, UserPatchIn
        from fastapi import HTTPException
        with closing(connect()) as conn:
            try:
                patch_user(second_id, UserPatchIn(is_active=False), {'id': 7}, conn)
            except HTTPException as exc:
                assert exc.status_code == 409 and exc.detail['code'] == 'LAST_ACTIVE_ADMIN'
            else:
                raise AssertionError('last admin was not protected')
        assert sum(a['is_active'] and a['role'] == 'admin' for a in request('GET', '/admin/users', h=second).json()) == 1

    with TestClient(app) as c:
        assert request('GET', '/auth/me', h=second).json()['username'] == 'second-admin'
        assert request('GET', '/runs/18', h=second).json()['user_id'] == 7
        assert len(request('GET', '/admin/users', h=second).json()) == 8
    with patch.dict(os.environ, {'WB_CACHE_DIR': 'cache-local', 'WB_SNAPSHOT_DIR': 'snap-local', 'WB_EXPORT_DIR': 'out-local'}):
        assert settings.cache_dir == folder / 'cache-local'
        assert settings.snapshot_dir == folder / 'snap-local'
        assert settings.export_dir == folder / 'out-local'
    print('PASS 2A legacy migration, accounts, sessions, RBAC, cross-user isolation, offline generation, model lock and paths')


if __name__ == '__main__':
    with tempfile.TemporaryDirectory(prefix='wb-step2a-') as directory:
        smoke(Path(directory))
