# -*- coding: utf-8 -*-
"""Cache-first product enrichment; upstream identifiers are never interchangeable."""
import hashlib
import json
import logging
import math
import re
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlparse

from app.chanmama import permissions as perm

ORDER = "product_order_profile"
CHANNEL = "product_key_metrics_live_video_author_sales_data_period_total"
AUTHORS = "product_related_commerce_author_list"
_LOG = logging.getLogger(__name__)


def response_data(response):
    if not isinstance(response, dict) or response.get("code", 0) != 0:
        return None
    outer = response.get("data")
    if not isinstance(outer, dict):
        return None
    payload = outer.get("data", outer)
    return payload if isinstance(payload, dict) else None


def _mapping(value):
    return value if isinstance(value, dict) else {}


def _present(value):
    return value not in (None, "", [], {})


def basic_fields(data):
    """Map only documented/observed groups; inner aliases are compatibility candidates."""
    info, other, selection = (_mapping(data.get(k)) for k in ("商品", "其他信息", "蝉选信息"))
    aliases = {
        "listed_price": ("商品售价", "商品价格", "售价", "价格"),
        "daily_price": ("日常价",), "actual_price": ("券后价", "到手价", "券后到手价"),
        "category_id": ("类目ID", "分类ID", "category_id"),
        "category": ("商品分类", "商品类目", "类目"),
        "filing_no": ("备案号（仅美妆）", "备案号"),
        "open_commission": ("公开佣金",),
        "shop_score": ("店铺的体验评分", "店铺体验分"), "good_rate": ("好评率",),
        "service_guarantees": ("服务保障",), "cmm_commission": ("蝉选佣金",),
        "product_score": ("商品体验分",), "merchant_score": ("商家体验分",),
        "logistics_score": ("物流体验分",), "coupon_activity": ("商品的优惠券列表", "优惠券"),
        "total_stock": ("总库存", "商品总库存", "库存"), "jx_status": ("jx_status",),
        "activity_cos_ratio_trans": ("activity_cos_ratio_trans",),
        "high_commission_expiry": ("高佣活动到期时间", "高佣到期时间"),
        "high_commission_days_remaining": ("高佣活动剩余天数",),
    }
    out = {}
    for field, keys in aliases.items():
        sources = (selection, info, other, data) if field.startswith(("jx_", "activity_", "high_commission_")) else (info, other, selection, data)
        for row in sources:
            v = next((row[k] for k in keys if k in row and _present(row[k])), None)
            if v is not None:
                out[field] = v
                break
    category = next((row.get("分类信息") for row in (info, other, data)
                     if isinstance(row.get("分类信息"), dict)), {})
    path = [str(category[k]) for k in ("一级分类", "二级分类", "三级分类") if category.get(k)]
    if path:
        out["category_path"] = "-".join(path)
        out.setdefault("category", path[-1])
    if category.get("category_id"):
        out.setdefault("category_id", str(category["category_id"]))
    for field in ("category", "category_id"):
        if field in out:
            if isinstance(out[field], (str, int)):
                out[field] = str(out[field])
            else:
                out.pop(field)
    return out


def basic_summary(data, fields):
    # Never persist raw values, URLs, or arbitrary key strings from a response.
    return {"group_key_counts": {k: len(_mapping(data.get(k))) for k in ("商品", "其他信息", "蝉选信息")},
            "mapped_types": {k: type(v).__name__ for k, v in fields.items() if _present(v)}}


def _clean(value, depth=0):
    """Bound downstream aggregates and exclude credentials/URLs from opaque subkeys."""
    if depth > 5:
        return None
    if isinstance(value, dict):
        return {key: _clean(val, depth + 1) for key, val in list(value.items())[:80]
                if isinstance(key, str) and len(key) <= 80
                and not re.search(r"token|secret|api.?key|auth|cookie|手机号|邮箱", key, re.I)}
    if isinstance(value, list):
        return [_clean(item, depth + 1) for item in value[:80]]
    if isinstance(value, str):
        return value[:160] if not re.search(r"https?://|data:|[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}", value) else None
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value if type(value) in (int, float, bool) else None


def _metrics(data):
    # Only vendor-returned explicit channel fields; never compute ratios from ranges.
    sections = [data] + [v for v in data.values() if isinstance(v, dict)]
    return {key: _clean(value) for section in sections for key, value in section.items()
            if isinstance(key, str) and any(s in key for s in ("短视频", "视频", "直播", "商品卡"))
            and any(s in key for s in ("销", "占比", "渠道")) and _present(value)}


def _authors(data):
    rows = data.get("带货达人列表", data.get("list"))
    return _clean(rows[:10]) if isinstance(rows, list) else []


def _profile(data):
    # Child names are absent from the offline contract: preserve the actual keyed aggregate.
    return _clean(_mapping(data.get("成交画像")))


def _fetch(conn, api, query, parse, ttl, *, allow_live, days=None, client=None):
    from app.chanmama import client as cm

    key = "detail_" + hashlib.sha256(json.dumps([api, query], sort_keys=True).encode()).hexdigest()
    with cm._lock_for(key):
        cached = cm._read_cache(conn, key)
        if cached and cached["fresh"]:
            return cached["payload"]
        if not allow_live:
            return None
        try:
            cfg = cm._live_config(conn)
            snapshot = perm.current_snapshot(conn, cfg["api_key"])
            if not perm.permits(snapshot, api, days=days):
                return None
            data = response_data((client or cm.ChanmamaClient(conn))._post(cfg, api, query, cm.DEFAULT_TIMEOUT_S, conn))
            if data is None:
                return None
            value = parse(data)
            # A successful empty result is memoized briefly; failures aren't cached.
            now = time.time()
            cm.write_json_cache(conn, key, value, now, ttl if _present(value) else 60)
            return value
        except (cm.ChanmamaError, ValueError, TypeError) as exc:
            _LOG.warning("CMM enrichment %s unavailable: %s", api, type(exc).__name__)
            return None


def _product_id_from_url(*values):
    for value in values:
        if not isinstance(value, str) or not value.strip():
            continue
        try:
            candidate = parse_qs(urlparse(value.strip()).query).get("id", [""])[0]
        except (TypeError, ValueError):
            continue
        if candidate.isdigit():
            return candidate
    return ""


def enrich_primary(conn, product, *, allow_live, order_enabled, channel_enabled, authors_enabled):
    if not product.product_id:
        product_id = _product_id_from_url(product.detail_url, product.product_link)
        if product_id:
            product.product_id = product_id
            product.field_meta["product_id"] = {"value": product_id, "status": "returned", "source": "url_query:id"}
    end = datetime.now(timezone(timedelta(hours=8))).date() - timedelta(days=1)
    dates = {"start_date": str(end - timedelta(days=29)), "end_date": str(end)}
    if order_enabled and product.product_id:
        profile = _fetch(conn, ORDER, {"product_id": product.product_id}, _profile, 30 * 1440,
                         allow_live=allow_live)
        if profile:
            product.single_product_audience = profile
            product.order_profile_status = "returned"
            product.field_meta["single_product_audience"] = {
                "value": profile, "status": "returned", "source": "chanmama_api:product_order_profile"}
    if channel_enabled and product.promotion_id:
        metrics = _fetch(conn, CHANNEL, {"promotion_id": product.promotion_id, **dates}, _metrics, 1440,
                         allow_live=allow_live, days=30)
        if metrics:
            product.channel_metrics = {"window": dates, "metrics": metrics}
    if authors_enabled and product.product_id:
        authors = _fetch(conn, AUTHORS, {"product_id": product.product_id, **dates, "page": 1}, _authors, 1440,
                         allow_live=allow_live, days=30)
        if authors:
            product.commerce_authors = authors


def apply_basic(product, basic, *, fill_only=False):
    if not basic or not any(_present(value) for key, value in basic.items()
                            if not key.startswith("_") and key not in {"success", "message", "data", "activity_commission_source"}):
        return False
    for key, value in basic.items():
        if not hasattr(product, key) or not _present(value):
            continue
        previous = product.field_meta.get(key, {}).get("status")
        if previous == "verified_external" or (fill_only and _present(getattr(product, key))):
            continue
        setattr(product, key, value)
        product.field_meta[key] = {"value": value, "status": "returned", "source": "chanmama_api:product_basic_info"}
    return True
