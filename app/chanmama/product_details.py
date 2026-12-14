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
        if field.startswith(("jx_", "activity_", "high_commission_", "cmm_")):
            sources = (selection, info, other, data)
        elif field in ("shop_score", "good_rate", "service_guarantees"):
            sources = (other, info, data, selection)
        elif field == "coupon_activity":
            sources = (data, info, other, selection)
        else:
            sources = (info, other, selection, data)
        for row in sources:
            v = next((row[k] for k in keys if k in row and _present(row[k])), None)
            if v is not None:
                out[field] = v
                break
    category = next((row.get("分类信息") for row in (info, other, data)
                     if isinstance(row.get("分类信息"), dict)), {})
    path = [str(category[k]) for k in ("一级分类", "二级分类", "三级分类") if category.get(k)]
    for field in ("category", "category_id"):
        if field in out:
            if isinstance(out[field], (str, int)):
                out[field] = str(out[field]).strip()
            else:
                out.pop(field)
    if path:
        out["category_path"] = "-".join(path)
        if not out.get("category") or out["category"] == out["category_path"]:
            out["category"] = path[-1]
    if category.get("category_id"):
        out.setdefault("category_id", str(category["category_id"]))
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


_CHANNEL_FIELDS = frozenset({
    "达人号销售额", "达人号销售额占比", "达人号销量", "达人号销量占比",
    "商家自营号销售额", "商家自营号销售额占比", "品牌自营号销售额", "品牌自营号销售额占比",
    "关联视频带货达人数", "关联直播带货达人数", "关联带货达人数",
})


def _metrics(data):
    # Keep explicit ratios and ranges verbatim. A canonical key beats a punctuated alias.
    result = {}
    for section in [data, *(v for v in data.values() if isinstance(v, dict))]:
        for raw, value in section.items():
            if not isinstance(raw, str) or not _present(value):
                continue
            key = raw.rstrip(" 。.，,；;：:\t\r\n")
            if key not in _CHANNEL_FIELDS and not (
                any(s in key for s in ("视频", "直播", "商品卡"))
                and any(s in key for s in ("销", "占比", "渠道"))
            ):
                continue
            clean = _clean(value)
            if _present(clean) and (key == raw or key not in result):
                result[key] = clean
    return result


def _authors(data):
    rows = next((data[k] for k in ("达人列表", "带货达人列表", "list")
                 if isinstance(data.get(k), list) and data[k]), [])
    summary = {key: _clean(data[key]) for key in ("带货达人分布", "列表汇总", "分页信息")
               if isinstance(data.get(key), (dict, list))}
    return {"rows": _clean(rows[:10]), "summary": summary} if rows or summary else {}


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
        if re.fullmatch(r"[0-9]+", candidate) and len(candidate) != 32:
            return candidate
    return ""


def enrich_primary(conn, product, *, allow_live, order_enabled, channel_enabled, authors_enabled):
    # The order endpoint uses a Douyin numeric ID, not the native ID in some snapshots.
    order_id = str(product.product_id or "").strip()
    if not re.fullmatch(r"[0-9]+", order_id) or len(order_id) == 32:
        order_id = _product_id_from_url(product.detail_url, product.product_link)
        if order_id and not product.product_id:
            product.product_id = order_id
            product.field_meta["product_id"] = {"value": order_id, "status": "returned", "source": "url_query:id"}
    end = datetime.now(timezone(timedelta(hours=8))).date() - timedelta(days=1)
    dates = {"start_date": str(end - timedelta(days=29)), "end_date": str(end)}
    if order_enabled and order_id and (
        product.field_meta.get("single_product_audience") or {}
    ).get("status") != "verified_external":
        profile = _fetch(conn, ORDER, {"product_id": order_id}, _profile, 30 * 1440,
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
    promotion_id = str(product.promotion_id or "").strip()
    if authors_enabled and len(promotion_id) == 32:
        # Unlike ORDER, this endpoint calls the 32-character promotion ID product_id.
        authors = _fetch(conn, AUTHORS, {"product_id": promotion_id, **dates, "page": 1}, _authors, 1440,
                         allow_live=allow_live, days=30)
        if isinstance(authors, list):  # old cache: list only, never invent aggregates
            authors = {"rows": authors}
        if authors:
            product.commerce_authors = authors.get("rows", [])
            product.commerce_author_summary = authors.get("summary", {})


def apply_basic(product, basic, *, fill_only=False):
    from app.chanmama.client import normalize_basic_info

    basic = normalize_basic_info(basic or {})
    supplied = _mapping(basic.get("field_meta"))
    # Do not mutate the snapshot or metadata shared by dataclasses.replace().
    meta = dict(_mapping(product.field_meta))
    meta.pop("field_meta", None)
    has_facts = False
    for key, value in basic.items():
        if key == "field_meta" or key not in product.__dataclass_fields__ or not _present(value):
            continue
        if key == "activity_commission_source" and value == "none":
            continue
        has_facts = True
        old = _mapping(meta.get(key))
        if old.get("status") == "verified_external":
            continue
        source = "chanmama_api:product_basic_info"
        current = getattr(product, key)
        if key == "product_id":
            from_url = _mapping(supplied.get(key)).get("source") == "url_query:id"
            if from_url:
                source = "url_query:id"
            if current and (from_url or old.get("source") != "url_query:id"):
                continue
            if current and not str(value).isdigit() and not _product_id_from_url(
                    product.detail_url, product.product_link, basic.get("product_link")):
                # Never lose the sole numeric ID needed for ORDER.
                continue
        elif fill_only and _present(current):
            if key not in ("shop_score", "good_rate") or str(current).strip() not in {"0", "0.0", "0%"}:
                continue
        setattr(product, key, value)
        meta[key] = {"value": value, "status": "returned", "source": source}
    if has_facts:
        # Sync only missing display aliases, not search evidence or the public baseline.
        if basic.get("cmm_commission") and product.cmm_commission == basic["cmm_commission"] and (
            _mapping(meta.get("cmm_commission")).get("status") == "returned"
        ):
            for alias in ("chanxuan_commission_rate", "commission_rate", "confirmed_commission_rate"):
                if not getattr(product, alias) and _mapping(meta.get(alias)).get("status") != "verified_external":
                    setattr(product, alias, product.cmm_commission)
                    meta[alias] = dict(meta["cmm_commission"])
                    if alias == "commission_rate":
                        product.commission_rate_status = "已核实：蝉选佣金率（基础信息回填）"
        product.field_meta = meta
    return has_facts
