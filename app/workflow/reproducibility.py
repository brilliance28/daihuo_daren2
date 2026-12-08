# -*- coding: utf-8 -*-
"""主推单品趋势/达人复现核验：默认关闭，最多 2 次/轮，失败不阻断。"""
from __future__ import annotations

import json
import time
from datetime import datetime, timedelta, timezone


def check_primary(conn, product, client=None) -> dict:
    from app.chanmama import client as cm
    from app.chanmama.permissions import capabilities

    out = {"enabled": False, "status": "skipped", "note": "趋势与达人复现性待人工复核"}
    if str(cm._setting(conn, "enable_trend_and_author_check", "0")) not in ("1", "on"):
        return out
    if not product.promotion_id or not product.product_id:
        out["note"] = "商品 ID 不完整，趋势与达人复现性待人工复核"
        return out
    credit = cm.credit_snapshot(conn)
    if credit and credit.get("total") is not None and float(credit["total"]) < 30:
        out["note"] = "余额低于 30 分，已跳过趋势与达人复现性；待人工复核"
        return out
    required = {
        "product_key_metrics_live_video_author_sales_data_daily_detail",
        "product_related_commerce_author_list",
    }
    if not required.issubset(capabilities(conn)):
        out["note"] = "当前 Key 未开通趋势/达人模块，已跳过；待人工复核"
        return out
    client = client or cm.ChanmamaClient(conn)
    cfg = cm._live_config(conn)
    tz = timezone(timedelta(hours=8))
    end = (datetime.now(tz) - timedelta(days=1)).strftime("%Y-%m-%d")
    start = (datetime.now(tz) - timedelta(days=30)).strftime("%Y-%m-%d")
    specs = [
        ("trend", "product_key_metrics_live_video_author_sales_data_daily_detail",
         {"promotion_id": product.promotion_id, "start_date": start, "end_date": end, "page": 1}),
        ("authors", "product_related_commerce_author_list",
         {"product_id": product.product_id, "start_date": start, "end_date": end,
          "sort": "volume", "page": 1}),
    ]
    results = {}
    try:
        for kind, api, query in specs:
            key = f"repro_{kind}_{product.product_id}"
            row = conn.execute("SELECT payload_json, fetched_at FROM chanmama_cache WHERE cache_key = ?", (key,)).fetchone()
            if row and time.time() - float(row["fetched_at"]) < 360 * 60:
                results[kind] = json.loads(row["payload_json"])
                continue
            response = client._post(cfg, api, query, cm.DEFAULT_TIMEOUT_S, conn)
            results[kind] = response
            conn.execute(
                "INSERT INTO chanmama_cache (cache_key, payload_json, fetched_at, expires_at) VALUES (?, ?, ?, ?)"
                " ON CONFLICT(cache_key) DO UPDATE SET payload_json=excluded.payload_json,"
                " fetched_at=excluded.fetched_at, expires_at=excluded.expires_at",
                (key, json.dumps(response, ensure_ascii=False), time.time(), time.time() + 360 * 60),
            )
            conn.commit()
        out.update(enabled=True, status="ok", results=results,
                   note="已取近30天趋势与关联达人（近30天按商品 ID 缓存360分钟）；请结合单日冲高与头部集中度人工判断假爆款。")
    except Exception as exc:
        out["note"] = f"趋势/达人接口异常，已降级跳过：{exc}；待人工复核"
    return out
