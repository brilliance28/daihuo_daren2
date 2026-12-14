# -*- coding: utf-8 -*-
"""商品结构化绑定：品名/品牌/到手价/佣金率的唯一真值。

这是零改价的核心：
1. 候选表解析成 Product 后，价格等字段只存在于对象里；
2. LLM 输出经 override_with_candidates() 按品名回查候选表覆盖，
   编造品名直接报错；
3. 下游提示词与看板只读 Product，不从自由文本反推价格；
4. 蝉妈妈接口未返回到手价时 price=0、price_status 标注“待核对”，
   严禁模型推断或补写。
"""
import json
import re
from dataclasses import asdict, dataclass, field


PRICE_GUIDANCE = "蝉妈妈开放接口不返回实时到手价/券后价，请点击商品页链接或向商家实时核对"
BACKUP_GUIDANCE = "为节省蝉妈妈积分，系统默认仅核查主推品详情；如需替换备选品，请先点击商品页或蝉妈妈详情核对"


class CandidateError(Exception):
    """候选数据问题（无候选 / 格式错误 / 模型编造品名）。"""


@dataclass
class Product:
    title: str
    brand: str = ""
    price: int = 0
    commission_rate: str = ""
    sales_growth: str = ""
    selling_points: list = field(default_factory=list)
    category: str = ""
    category_id: str = ""
    category_path: str = ""
    sales_trend: str = ""
    target_audience: str = ""
    selection_reason: str = ""
    # —— 蝉妈妈真实结构化字段（四关判定用，模型无权改写） ——
    price_status: str = ""
    promotion_id: str = ""
    product_id: str = ""
    shop_name: str = ""
    shop_score: object = None
    good_rate: object = None
    service_guarantees: list = field(default_factory=list)
    sales_amount_7d: str = ""
    sales_volume_7d: str = ""
    author_count_7d: object = None
    video_count_7d: object = None
    live_count_7d: object = None
    author_channel_sales_7d: str = ""
    channel: str = ""
    open_commission: str = ""
    open_commission_unit: str = ""
    cmm_commission: str = ""
    # 佣金口径拆分（2026-12-06，对齐蝉妈妈 AI 建议）：
    # chanxuan_commission_rate = 蝉选佣金率(%)，唯一可核实口径；
    # public_commission_rate = 常规公开佣金率（有值时用于准入/排序）；缺失时兼容历史蝉选佣金率。
    # public_commission_amount = 公开佣金单件金额（元），严禁当率用；
    # confirmed_commission_rate = 与 commission_rate 同值（已核实口径）。
    # 双佣金模型：公开常规率与单件公开佣金金额始终分离；活动率只作辅助展示。
    search_commission_status: str = ""
    author_count_evidence: dict = field(default_factory=dict)
    selection_status: str = ""
    selection_reasons: list = field(default_factory=list)
    selection_evidence: dict = field(default_factory=dict)
    chanxuan_commission_rate: str = ""
    public_commission_rate: str = ""
    public_commission_amount: str = ""
    confirmed_commission_rate: str = ""
    jx_status: object = None
    is_chanxuan_high_commission: object = None
    activity_commission_rate: object = None
    activity_commission_source: str = ""
    commission_gap_percentage_points: object = None
    commission_gap_risk_level: str = ""
    commission_gap_risk_notice: str = ""
    commission_rate_status: str = ""
    filing_no: str = ""
    special_cert_no: str = ""
    efficacy_report_status: str = ""
    coupon_activity: str = ""
    main_efficacy: str = ""
    product_link: str = ""
    main_image: str = ""
    data_source: str = ""
    is_live: bool = False
    snapshot_at: str = ""
    stat_window: str = ""
    source_note: str = ""
    # Incremental provenance contract; old flat attributes remain unchanged.
    field_meta: dict = field(default_factory=dict)
    detail_url: str = ""
    manual_checklist: list = field(default_factory=list)
    actual_price: object = None
    daily_price: object = None
    total_stock: object = None
    high_commission_expiry: object = None
    high_commission_days_remaining: object = None
    rank: object = None
    single_product_audience: object = None
    product_score: object = None
    merchant_score: object = None
    logistics_score: object = None
    listed_price: object = None
    stat_period: str = ""
    period_sales_amount: object = None
    period_sales_volume: object = None
    order_profile_status: str = "not_returned"
    channel_metrics: dict = field(default_factory=dict)
    commerce_authors: list = field(default_factory=list)
    commerce_author_summary: dict = field(default_factory=dict)

    @property
    def full_name(self) -> str:
        if self.brand and self.brand.casefold() not in self.title.casefold():
            return self.brand + self.title
        return self.title

    @property
    def price_display(self) -> str:
        return f"{self.price} 元" if self.price else "待核对（接口未返回）"

    def facts_line(self) -> str:
        price_txt = f"到手价 {self.price} 元" if self.price else f"到手价待核对（{PRICE_GUIDANCE}；禁止补写）"
        rate_txt = f"佣金率 {self.commission_rate}（蝉选口径）" if self.commission_rate else "佣金率待核实（未参加蝉选且接口不返回公开佣金率）"
        return (
            f"{self.full_name}，{price_txt}，{rate_txt}"
            + (f"，近7日销量增幅 {self.sales_growth}" if self.sales_growth else "")
        )

    def as_dict(self) -> dict:
        return asdict(self)


FIELD_STATUS_ENUM = {"returned", "not_returned", "verified_external", "unverified"}
_FIELD_SOURCE_KEYS = {
    "commission_rate": "none",
    "sales_growth": "chanmama_api", "sales_amount_7d": "chanmama_api",
    "sales_volume_7d": "chanmama_api", "author_count_7d": "chanmama_api",
    "shop_score": "chanmama_api", "good_rate": "chanmama_api",
    "coupon_activity": "chanmama_api", "daily_price": "none",
    "total_stock": "none", "high_commission_expiry": "none",
    "high_commission_days_remaining": "none", "rank": "none",
    "single_product_audience": "none", "product_score": "none",
    "merchant_score": "none", "logistics_score": "none",
    "filing_no": "none", "actual_price": "none",
}
_MANUAL_CHECK_ITEMS = (
    "实际到手价及优惠条件", "当前库存", "活动佣金有效期及适用性",
    "商品备案/资质信息", "商品/商家/物流体验分及拆分项",
)


def _is_missing(value) -> bool:
    return value is None or (isinstance(value, str) and value == "")


def _detail_url(product: "Product") -> str:
    for value in (product.detail_url, product.product_link):
        if isinstance(value, str):
            url = value.strip()
            if url.startswith(("http://", "https://")):
                return url
    return ""


def _field_metadata(product: "Product") -> dict:
    supplied = product.field_meta if isinstance(product.field_meta, dict) else {}
    names = dict(_FIELD_SOURCE_KEYS)
    names.update({key: _FIELD_SOURCE_KEYS.get(key, "none") for key in (
        "price", "commission_rate", "sales_growth", "sales_amount_7d", "sales_volume_7d",
        "author_count_7d", "shop_score", "good_rate", "coupon_activity", "daily_price",
        "total_stock", "high_commission_expiry", "high_commission_days_remaining", "rank",
        "single_product_audience", "product_score", "merchant_score", "logistics_score",
        "filing_no", "actual_price",
    )})
    result = {}
    for name, default_source in names.items():
        old = supplied.get(name) if isinstance(supplied.get(name), dict) else {}
        value = old.get("value", getattr(product, name, None))
        if name in ("price", "commission_rate") and old.get("source"):
            default_source = old["source"]
        elif name in ("price", "commission_rate") and product.data_source:
            default_source = "chanmama_api" if "蝉妈妈" in product.data_source or "chanmama" in product.data_source.lower() else "none"
        elif name in ("filing_no",) and not _is_missing(value):
            default_source = "chanmama_api"
        status = old.get("status")
        source = old.get("source") or default_source
        if status not in FIELD_STATUS_ENUM:
            status = "returned" if not _is_missing(value) else "not_returned"
        if status in ("not_returned", "unverified"):
            value = None
            if status == "not_returned":
                source = "none"
        result[name] = {"value": value, "status": status, "source": source}
    # Preserve explicitly supplied metadata fields without interpreting them.
    for name, meta in supplied.items():
        if name not in result and isinstance(meta, dict):
            status = meta.get("status") if meta.get("status") in FIELD_STATUS_ENUM else "unverified"
            value = meta.get("value")
            if status in ("not_returned", "unverified"):
                value = None
            result[name] = {"value": value, "status": status, "source": meta.get("source") or "none"}
    return result


def _manual_checklist(product: "Product") -> list:
    current = {x.get("item"): x for x in (product.manual_checklist or []) if isinstance(x, dict)}
    values = (
        ("实际到手价及优惠条件", "actual_price", "product_link"),
        ("当前库存", "total_stock", "product_link"),
        ("活动佣金有效期及适用性", "high_commission_expiry", "product_link"),
        ("商品备案/资质信息", "filing_no", "product_link"),
        ("商品/商家/物流体验分及拆分项", "shop_score", "product_link"),
    )
    metadata = _field_metadata(product)
    if "commission_missing" in product.selection_reasons or any("常规公开佣金率未返回" in str(reason) for reason in product.selection_reasons):
        values = (*values, ("常规公开佣金率", "public_commission_rate", "product_link"))
    actual_price_meta = metadata.get("actual_price", {"value": None, "status": "not_returned", "source": "none"})
    price_value = actual_price_meta.get("value")
    price_status = actual_price_meta.get("status", "unverified")
    price_source = actual_price_meta.get("source", "none")
    if price_status in ("not_returned", "unverified"):
        price_value = None
    checks = []
    for item, field_name, _ in values:
        existing = current.get(item, {})
        meta = metadata.get(field_name, {})
        value = existing.get("value", meta.get("value"))
        status = existing.get("status", meta.get("status"))
        source = existing.get("source", meta.get("source"))
        if item == "实际到手价及优惠条件":
            value, status, source = price_value, price_status, price_source
        elif item == "商品备案/资质信息":
            value, status, source = meta.get("value"), meta.get("status"), meta.get("source")
            if _is_missing(value) or str(value).strip().lower() in ("无", "未知", "未返回", "待核实", "—", "-"):
                value, status, source = None, "unverified", "none"
        elif item == "商品/商家/物流体验分及拆分项":
            score_keys = ("product_score", "merchant_score", "logistics_score")
            complete = all(metadata.get(k, {}).get("status") in ("returned", "verified_external")
                           and not _is_missing(metadata.get(k, {}).get("value")) for k in score_keys)
            if not complete:
                value, status, source = None, "unverified", "none"
        elif item == "常规公开佣金率":
            meta = metadata.get("public_commission_rate", {})
            value, status, source = meta.get("value"), meta.get("status"), meta.get("source")
            if status in ("not_returned", "unverified") or _is_missing(value):
                value, status = None, "unverified"
                source = "none" if source in (None, "none") else source
        if status not in FIELD_STATUS_ENUM:
            status = "unverified"
            value = None
            source = "none"
        if status in ("not_returned", "unverified"):
            value = None
        checks.append({"item": item, "value": value, "status": status,
                       "source": source or "none", "detail_url": _detail_url(product)})
    return checks


def public_dict(p: "Product") -> dict:
    """完整旧版商品字典 + 增量字段来源状态和人工核对清单。"""
    d = p.as_dict()
    d["full_name"] = p.full_name
    d["field_meta"] = _field_metadata(p)
    d["detail_url"] = _detail_url(p)
    d["manual_checklist"] = _manual_checklist(p)
    public_rate = _percent_value(p.public_commission_rate)
    active = next((rate for value in (p.activity_commission_rate, p.chanxuan_commission_rate, p.cmm_commission)
                   if (rate := _percent_value(value)) is not None), None)
    d.update(commission_gap_percentage_points=None, commission_gap_risk_level="", commission_gap_risk_notice="")
    if public_rate is not None and active is not None:
        gap = active - public_rate
        d["commission_gap_percentage_points"] = round(gap, 2)
        if gap >= 20:
            d["commission_gap_risk_level"] = "high"
            expiry_meta = d["field_meta"].get("high_commission_expiry", {})
            expiry_known = expiry_meta.get("status") in ("returned", "verified_external") and expiry_meta.get("value") is not None
            d["commission_gap_risk_notice"] = (
                f"常规 {public_rate:g}% vs 活动高佣 {active:g}%，落差 {gap:g} 个百分点；"
                + ("请核实活动适用性与到期日。" if expiry_known else "有效期未返回，存在活动到期回落风险。")
            )
        elif gap >= 10:
            d["commission_gap_risk_level"] = "medium"
            d["commission_gap_risk_notice"] = f"常规与活动佣金落差 {gap:g} 个百分点，请核实活动条件与有效期。"
        else:
            d["commission_gap_risk_level"] = "low"
            d["commission_gap_risk_notice"] = "常规与活动佣金落差低于 10 个百分点。"
    return d


def _percent_value(value):
    if value is None or isinstance(value, bool):
        return None
    text = str(value).strip().replace("%", "")
    try:
        number = float(text)
    except (TypeError, ValueError):
        return None
    return number if 0 <= number <= 100 else None


def _norm_title(name: str) -> str:
    s = (name or "").strip()
    s = re.sub(r"[（(][^）)]*[）)]", "", s)
    s = re.sub(r"[\s·\-_]", "", s)
    return s


_EXTRA_FIELDS = (
    "price_status", "category_id", "category_path", "promotion_id", "product_id", "shop_name", "shop_score", "good_rate",
    "service_guarantees", "sales_amount_7d", "sales_volume_7d", "author_count_7d",
    "video_count_7d", "live_count_7d", "author_channel_sales_7d", "channel",
    "open_commission", "open_commission_unit", "cmm_commission",
    "chanxuan_commission_rate", "public_commission_rate",
    "public_commission_amount", "confirmed_commission_rate", "jx_status",
    "is_chanxuan_high_commission", "activity_commission_rate", "activity_commission_source",
    "commission_gap_percentage_points", "commission_gap_risk_level", "commission_gap_risk_notice",
    "commission_rate_status",
    "filing_no", "special_cert_no",
    "efficacy_report_status", "coupon_activity", "main_efficacy",
    "product_link", "main_image", "data_source", "is_live", "snapshot_at", "stat_window",
    "source_note", "field_meta", "detail_url", "manual_checklist", "daily_price", "total_stock",
    "high_commission_expiry", "high_commission_days_remaining", "rank", "single_product_audience",
    "product_score", "merchant_score", "logistics_score", "actual_price", "listed_price",
    "search_commission_status", "author_count_evidence", "selection_status", "selection_reasons", "selection_evidence",
    "stat_period", "period_sales_amount", "period_sales_volume", "order_profile_status", "channel_metrics", "commerce_authors",
    "commerce_author_summary",
)


_IMAGE_KEYS = (
    "main_image", "商品主图", "商品图片", "主图", "封面", "商品封面", "图片",
    "cover", "image", "img", "pic", "image_url", "image_urls", "cover_url", "main_image_url", "主图链接",
)
_LINK_KEYS = (
    "product_link", "抖音商品地址", "商品链接", "商品地址", "detail_url", "url",
)


def pick_product_image(item: dict) -> str:
    """从各种可能的字段名里取一张图 URL；只接受 http(s)，其余留空走占位图。"""
    def image_url(value, depth=0):
        if depth > 4:
            return ""
        if isinstance(value, str):
            value = value.strip()
            if value.startswith("//"):
                return "https:" + value
            if value.startswith(("http://", "https://")):
                return value
        elif isinstance(value, (list, tuple)):
            for item in value:
                if url := image_url(item, depth + 1):
                    return url
        elif isinstance(value, dict):
            for key in ("url", "url_list", "urls", "image_url", "图片地址", "链接"):
                if url := image_url(value.get(key), depth + 1):
                    return url
        return ""

    for key in _IMAGE_KEYS:
        if url := image_url(item.get(key)):
            return url
    return ""


def _pick_link(item: dict) -> str:
    for k in _LINK_KEYS:
        v = item.get(k)
        if isinstance(v, str) and v.strip().startswith(("http://", "https://")):
            return v.strip()
    return ""


def parse_candidates(text: str, reference_brand: str = "") -> list[Product]:
    if not text or not text.strip():
        return []
    try:
        data = json.loads(text)
    except Exception as exc:
        raise CandidateError(f"候选数据不是合法 JSON：{exc}")
    if isinstance(data, dict):
        data = data.get("products") or data.get("candidates") or []
    if not isinstance(data, list):
        raise CandidateError("候选数据应为 JSON 数组")
    products: list[Product] = []
    for item in data:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or item.get("product_name") or item.get("商品的标题") or "").strip()
        if not title:
            continue
        try:
            price = int(float(str(item.get("price", 0)).replace("元", "").strip() or 0))
        except Exception:
            price = 0
        points_raw = str(item.get("selling_points_raw") or item.get("selling_points") or "")
        if isinstance(item.get("selling_points"), list):
            points = [str(x) for x in item["selling_points"]]
        else:
            points = [p.strip() for p in re.split(r"[、，,；;]", points_raw) if p.strip()]
        trend = str(item.get("sales_trend") or "")
        growth = ""
        m = re.search(r"([+-]?\d+)%", trend)
        if m:
            growth = m.group(1) + "%"
            if not growth.startswith(("+", "-")):
                growth = "+" + growth
        brand = str(item.get("brand") or item.get("所属品牌名称") or "").strip() or reference_brand
        extra = {k: item.get(k) for k in _EXTRA_FIELDS if item.get(k) is not None}
        # Promotion and product identifiers have different upstream contracts.
        # 已核实口径与采用口径同源（蝉选佣金率），保持一致
        extra.setdefault("confirmed_commission_rate", str(item.get("commission_rate") or "").strip())
        # 图片/链接的字段名各接口不一致，统一在这里挑一遍；取不到就留空，
        # 由看板用 SVG 占位图兜底（绝不伪造商品图）。
        _img = pick_product_image(item)
        if _img:
            extra["main_image"] = _img
        _link = _pick_link(item)
        if _link and not extra.get("product_link"):
            extra["product_link"] = _link
        detail = item.get("detail_url")
        extra["detail_url"] = (str(detail).strip() if isinstance(detail, str) and detail.strip().startswith(("http://", "https://")) else "") or (extra.get("product_link", "").strip() if isinstance(extra.get("product_link"), str) and extra.get("product_link", "").strip().startswith(("http://", "https://")) else "")
        raw_count = item.get("author_count_7d")
        if str(raw_count or "").strip() in {"", "0", "0.0"} or extra.get("author_count_evidence", {}).get("status") == "unverified":
            extra["author_count_7d"] = None
        supplied_meta = item.get("field_meta") if isinstance(item.get("field_meta"), dict) else {}
        raw_fields = {
            "price": item.get("price"), "commission_rate": item.get("commission_rate"),
            "sales_growth": item.get("sales_growth"), "sales_amount_7d": item.get("sales_amount_7d"),
            "sales_volume_7d": item.get("sales_volume_7d"), "author_count_7d": extra.get("author_count_7d"),
            "shop_score": item.get("shop_score"), "good_rate": item.get("good_rate"),
            "coupon_activity": item.get("coupon_activity"), "daily_price": item.get("daily_price"),
            "total_stock": item.get("total_stock"), "high_commission_expiry": item.get("high_commission_expiry"),
            "high_commission_days_remaining": item.get("high_commission_days_remaining"), "rank": item.get("rank"),
            "single_product_audience": item.get("single_product_audience"), "product_score": item.get("product_score"),
            "merchant_score": item.get("merchant_score"), "logistics_score": item.get("logistics_score"),
            "filing_no": item.get("filing_no"), "actual_price": item.get("actual_price"),
        }
        extra["field_meta"] = {}
        for field_name, raw_value in raw_fields.items():
            meta = supplied_meta.get(field_name) if isinstance(supplied_meta.get(field_name), dict) else {}
            val = meta.get("value", raw_value)
            status = meta.get("status")
            source = meta.get("source")
            if status not in FIELD_STATUS_ENUM:
                status = "returned" if not _is_missing(raw_value) else "not_returned"
                source = source or (_FIELD_SOURCE_KEYS.get(field_name, "chanmama_api") if status == "returned" else "none")
            if field_name == "author_count_7d" and raw_value is None:
                evidence = extra.get("author_count_evidence") or {}
                status = "unverified" if evidence.get("status") == "unverified" else "not_returned"
                val = None
            if status in ("not_returned", "unverified"):
                val = None
            extra["field_meta"][field_name] = {"value": val, "status": status, "source": source or "none"}
        for name, meta in supplied_meta.items():
            if name not in extra["field_meta"] and isinstance(meta, dict) and meta.get("status") in FIELD_STATUS_ENUM:
                val = None if meta["status"] in ("not_returned", "unverified") else meta.get("value")
                extra["field_meta"][name] = {"value": val, "status": meta["status"], "source": meta.get("source") or "none"}
        if "filing_no" not in extra:
            extra["filing_no"] = ""
        if "service_guarantees" in extra and isinstance(extra["service_guarantees"], str):
            extra["service_guarantees"] = [x.strip() for x in re.split(r"[、,，]", extra["service_guarantees"]) if x.strip()]
        products.append(
            Product(
                title=title, brand=brand, price=price,
                commission_rate=str(item.get("commission_rate") or "").strip(),
                sales_growth=growth, selling_points=points,
                category=str(item.get("category") or ""), sales_trend=trend,
                target_audience=str(item.get("target_audience") or ""),
                selection_reason=str(item.get("selection_reason") or ""),
                **extra,
            )
        )
    return products


def match_candidate(name: str, candidates: list[Product], reference_brand: str = "") -> Product | None:
    norm = _norm_title(name)
    if reference_brand:
        norm = norm.replace(_norm_title(reference_brand), "")
    for c in candidates:
        if _norm_title(c.title) == norm:
            return c
        if _norm_title(c.full_name) == _norm_title(name):
            return c
    return None


def override_with_candidates(
    llm_products: list[dict], candidates: list[Product], reference_brand: str = ""
) -> list[Product]:
    """用候选表覆盖 LLM 产出的产品字段；匹配不上视为编造品名。"""
    out: list[Product] = []
    for item in llm_products:
        name = str(item.get("product_name") or item.get("title") or item.get("name") or "")
        cand = match_candidate(name, candidates, reference_brand)
        if cand is None:
            raise CandidateError(
                f"模型输出的品名不在候选表中（疑似改写/拼接新品名）：{name}；"
                "候选表为：" + "、".join(c.title for c in candidates)
            )
        points = item.get("selling_points") or cand.selling_points
        if isinstance(points, str):
            points = [p.strip() for p in re.split(r"[、，,；;]", points) if p.strip()]
        data = cand.as_dict()
        data["selling_points"] = list(points)
        data["target_audience"] = str(item.get("target_audience") or cand.target_audience)
        data["selection_reason"] = str(item.get("selection_reason") or cand.selection_reason)
        out.append(Product(**data))
    return out


def merge_product_facts(target: Product, source: Product) -> Product:
    """按 promotion_id 对齐后回填非空事实，保证 01/02/08 读取同一份真值。"""
    if target is source:
        return target
    if target.promotion_id and source.promotion_id and target.promotion_id != source.promotion_id:
        return target
    for key in (
        "main_image", "filing_no", "special_cert_no", "good_rate", "shop_score",
        "commission_rate", "chanxuan_commission_rate", "confirmed_commission_rate",
        "commission_rate_status", "cmm_commission", "open_commission",
        "open_commission_unit", "coupon_activity", "service_guarantees",
        "product_link", "product_id",
    ):
        value = getattr(source, key, None)
        if (target.field_meta.get(key) or {}).get("status") == "verified_external":
            continue
        if key == "product_id" and target.product_id:
            continue
        if value not in (None, "", []):
            setattr(target, key, value)
    return target


def facts_block(primary: Product, backups: list[Product], extra_rules: str = "") -> str:
    lines = [
        "",
        "【商品事实（后端绑定，以此为准，禁止改写）】",
        f"主推：{primary.facts_line()}。",
    ]
    for i, b in enumerate(backups, 1):
        lines.append(f"备选{i}：{b.facts_line()}。")
    lines.append("以上品名、品牌、到手价、佣金率必须逐字使用；到手价缺失时只能写“待核对”，禁止编造或推断。")
    lines.append("总时长固定 58 秒（0-3s / 3-15s / 15-35s / 35-50s / 50-58s），禁止写成约 45 秒或其他数字。")
    if extra_rules:
        lines.append(extra_rules.strip())
    return "\n".join(lines)
