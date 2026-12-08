# -*- coding: utf-8 -*-
"""用本机历史缓存回放一轮完整流程，产出看板 HTML（不发任何蝉妈妈请求）。

用法（在安装目录跑，用的是那台机器上的库与 Key）：
    runtime\\python.exe tools\\_run_replay_once.py <输出 html 路径>

安全边界：
- 数据源强制 replay：resolve_candidates / resolve_video_benchmarks 只读
  chanmama_cache，不读 Key、不联网、不扣积分；基础信息补拉只在 chanmama
  模式执行，回放不会触发。
- 仍会调用大模型（天翼/其它已激活配置），这只花 LLM token，不花蝉妈妈积分。
"""
from __future__ import annotations

import asyncio
import json
import sqlite3
import sys
import time
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

import app.config as cfg  # noqa: E402

from app.db.base import connect, ensure_schema  # noqa: E402
from app.workflow.inputs import RunInput  # noqa: E402
from app.workflow.run import execute_run  # noqa: E402


def main() -> int:
    out_path = Path(sys.argv[1]) if len(sys.argv) > 1 else BASE / "data" / "replay_board.html"

    conn = connect()
    ensure_schema(conn)
    # 硬性把模式钉在 replay，避免误走实时请求
    conn.execute(
        "INSERT INTO settings (key, value) VALUES ('data_source_mode', 'replay') "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value"
    )
    conn.commit()

    cached = conn.execute(
        "SELECT count(*) FROM chanmama_cache WHERE cache_key LIKE 'vmethod_%'"
    ).fetchone()[0]
    if not cached:
        print("ERR 没有视频缓存，回放会退到样例，先取消")
        return 2

    payload = {
        "category": "彩妆香氛",
        "target_categories": "彩妆香氛",
        "category_explicit": "1",
        "selection_criteria": "最近什么彩妆好卖",
        "filter_sales_period": "",
        "filter_price_range": "100-200元",
        "filter_efficacy": "",
        "data_source_mode": "replay",
        "delivery_edit_mode": "清单",
    }
    fields = set(RunInput.model_fields)
    inp = RunInput(**{k: v for k, v in payload.items() if k in fields})

    cur = conn.execute(
        "INSERT INTO runs (user_id, status, inputs_json) VALUES (1, 'running', ?)",
        (json.dumps(inp.model_dump(), ensure_ascii=False),),
    )
    run_id = cur.lastrowid
    conn.commit()
    conn.close()

    print(f"[replay] run_id={run_id} 开始，模式=replay（0 积分）", flush=True)
    t0 = time.time()
    result = asyncio.run(execute_run(run_id, 1, inp))
    print(f"[replay] 结束 status={result.get('status')} 用时={time.time()-t0:.0f}s", flush=True)

    html = result.get("dashboard_html") or ""
    if not html:
        print("ERR 没有 dashboard_html:", json.dumps(result, ensure_ascii=False)[:500])
        return 3
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(html, encoding="utf-8")
    ds = result.get("data_source") or {}
    print("来源:", ds.get("source"), "| 视频:", ds.get("video_source"), "| 条数:", ds.get("video_count"))
    print("说明:", (ds.get("note") or "")[:200])
    print("issues:", result.get("issues"))
    print("HTML:", out_path, len(html), "字节")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
