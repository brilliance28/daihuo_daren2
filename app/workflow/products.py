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
    # public_commission_rate = 公开佣金率，接口不返回，恒为空；
    # public_commission_amount = 公开佣金单件金额（元），严禁当率用；
    # confirmed_commission_rate = 与 commission_rate 同值（已核实口径）。
    chanxuan_commission_rate: str = ""
    public_commission_rate: str = ""
    public_commission_amount: str = ""
    confirmed_commission_rate: str = ""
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

    @property
    def full_name(self) -> str:
        if self.brand and not self.title.startswith(self.brand):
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


def public_dict(p: "Product") -> dict:
    """序列化给前端/看板/历史记录的完整商品字典。

    必须整份输出：看板的 KPI 与商品卡四宫格依赖 sales_amount_7d /
    sales_volume_7d / author_count_7d / shop_name / main_image / product_link
    等结构化字段，早期版本用 9 字段白名单手工拼字典，导致这些字段在
    结果 JSON 里全部丢失、看板只能显示「接口未返回」。
    """
    d = p.as_dict()
    d["full_name"] = p.full_name
    return d


def _norm_title(name: str) -> str:
    s = (name or "").strip()
    s = re.sub(r"[（(][^）)]*[）)]", "", s)
    s = re.sub(r"[\s·\-_]", "", s)
    return s


_EXTRA_FIELDS = (
    "price_status", "promotion_id", "product_id", "shop_name", "shop_score", "good_rate",
    "service_guarantees", "sales_amount_7d", "sales_volume_7d", "author_count_7d",
    "video_count_7d", "live_count_7d", "author_channel_sales_7d", "channel",
    "open_commission", "open_commission_unit", "cmm_commission",
    "chanxuan_commission_rate", "public_commission_rate",
    "public_commission_amount", "confirmed_commission_rate",
    "commission_rate_status",
    "filing_no", "special_cert_no",
    "efficacy_report_status", "coupon_activity", "main_efficacy",
    "product_link", "main_image", "data_source", "is_live", "snapshot_at", "stat_window",
    "source_note",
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
        if not extra.get("promotion_id") and extra.get("product_id"):
            extra["promotion_id"] = extra["product_id"]
        if not extra.get("product_id") and extra.get("promotion_id"):
            extra["product_id"] = extra["promotion_id"]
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
