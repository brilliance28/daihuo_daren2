"""Adapt gateway payloads without additional data requests."""
import math
import re
import statistics
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

from app.chanmama.product_details import basic_fields
from app.chanmama.videos import _AUTHOR_NAME_KEYS, _VIDEO_ID_KEYS, _cover as gateway_video_cover
from app.workflow.products import pick_product_image


def obj(value):
    return value if isinstance(value, dict) else {}


def pick(*values):
    return next((v for v in values if v is not None and v != ""), None)


def get(row, *keys):
    return pick(*(row.get(k) for k in keys))


def text(value):
    return str(value).strip() if isinstance(value, (str, int, float)) else ""


def payload(response):
    current = response.get("data")
    while isinstance(current, dict) and isinstance(current.get("data"), (dict, list)):
        current = current["data"]
    return current


_LIST_KEYS = ("list", "items", "records", "带货视频列表", "视频列表", "带货商品列表", "商品列表",
              "达人列表", "列表", "数据列表")


def rows_page(response, consumed, remote_size, *, allow_null=False):
    data = payload(response)
    rows = data if isinstance(data, list) else get(obj(data), *_LIST_KEYS)
    if allow_null and response.get("code") in (0, "0") and rows is None:
        known_values = [data[key] for key in _LIST_KEYS if key in obj(data)]
        if known_values and all(value is None for value in known_values):
            rows = []
    if not isinstance(rows, list):
        raise ValueError("上游没有返回有效列表")
    # Metadata may be outside the inner list in the ChatBI envelope.
    if not rows:
        return rows, False, False
    for scope in (obj(data), obj(response.get("data")), response):
        scope = {**scope, **obj(get(scope, "分页信息", "pagination"))}
        has_more = get(scope, "has_more", "has_next", "hasMore", "是否有下一页")
        if has_more in (True, False, 0, 1, "0", "1", "true", "false"):
            return rows, has_more in (True, 1, "1", "true"), True
        total = get(scope, "total", "total_count", "totalCount", "总条数", "总记录数")
        if text(total).isdigit():
            return rows, consumed + len(rows) < int(total), True
    return rows, len(rows) >= remote_size, False


_NUMBER = r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"
_UNIT = {"": 1, "千": 1000, "万": 10000, "w": 10000, "k": 1000, "亿": 100000000}
_METRIC = re.compile(rf"^\s*[¥￥]?\s*({_NUMBER})\s*([千万元亿wk]?)\s*(?:元|件)?\s*"
                     rf"(?:(?:[-–—~～至])\s*[¥￥]?\s*({_NUMBER})\s*([千万元亿wk]?)\s*(?:元|件)?|\+)?\s*$", re.I)


def metric_num(value):
    """Comparison key only: exact values or the stated lower bound, never an estimate."""
    if type(value) in (int, float):
        return value if math.isfinite(value) and value >= 0 else None
    match = _METRIC.fullmatch(text(value))
    if not match:
        return None
    amount, unit, high, high_unit = match.groups()
    multiplier = _UNIT.get(unit.lower() or (high_unit.lower() if high else ""), 1)
    result = float(amount.replace(",", "")) * multiplier
    return result if math.isfinite(result) else None


def percent_num(value):
    if isinstance(value, str):
        value = value.strip().removesuffix("%").removesuffix("％").strip()
        if not re.fullmatch(_NUMBER, value):
            return None
    parsed = metric_num(value)
    return parsed if parsed is not None and parsed <= 100 else None


def publish_ts(value):
    raw = text(value)
    if re.fullmatch(r"\d{10}|\d{13}", raw):
        return int(raw) if len(raw) == 10 else int(raw) // 1000
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone(timedelta(hours=8)))
        return int(parsed.timestamp())
    except (ValueError, OverflowError, OSError):
        return None


def video_link(value):
    url = text(value)
    if url.startswith("//"):
        url = "https:" + url
    elif re.match(r"^(?:www\.|v\.)?(?:iesdouyin|douyin)\.com/", url, re.I):
        url = "https://" + url
    try:
        parsed = urlsplit(url)
        if (parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username is not None
                or re.search(r"[\s<>\\]", url)):
            return ""
        _ = parsed.port
    except ValueError:
        return ""
    if parsed.hostname in ("iesdouyin.com", "www.iesdouyin.com"):
        native = re.fullmatch(r"/share/video/(\d{15,25})/?", parsed.path)
        if native:
            return douyin_link(native[1])
    return url


def douyin_link(native_id):
    return f"https://www.douyin.com/video/{native_id}" if re.fullmatch(r"\d{15,25}", native_id or "") else ""


_VIDEO_LINK_KEYS = ("抖音分享地址", "抖音分享链接", "视频分享链接", "分享链接", "share_url",
                    "抖音播放地址", "播放地址", "视频链接", "video_url", "play_url", "url")
_VIDEO_IMAGE_KEYS = ("视频封面", "video_cover", "cover", "aweme_cover", "封面", "封面图", "视频封面图",
                     "作品封面", "封面图片", "视频封面地址", "cover_url", "cover_url_list", "动态封面", "thumbnail")

# video_2 单条视频的嵌套容器在中英文回包间漂移；统一按白名单合并，且不读取任何标量值之外的结构。
_VIDEO_NESTED_KEYS = ("视频信息", "视频基础信息", "视频数据", "作品信息", "video_info", "aweme_info",
                      "video_detail", "aweme_detail")
_PRODUCT_NESTED_KEYS = ("带货商品信息", "关联商品信息", "关联商品", "商品信息", "商品", "product_info",
                        "product", "goods")
_METRIC_NESTED_KEYS = ("销售数据", "关键数据", "视频数据指标", "数据指标", "key_metrics", "metrics", "statistics")


def _scope(row, keys):
    """Merge a row with its nested objects; only dict children are considered."""
    merged = dict(obj(row))
    for key in keys:
        merged.update(obj(obj(row).get(key)))
    return merged


def video_objects(raw):
    """Key-only scope snapshots for admin diagnostics; never expose scalar values."""
    row = obj(raw)
    return [_scope(row, _VIDEO_NESTED_KEYS), _scope(row, _PRODUCT_NESTED_KEYS),
            _scope(row, _METRIC_NESTED_KEYS)]


def video(raw):
    raw = obj(raw)
    v = _scope(raw, _VIDEO_NESTED_KEYS)
    a = _scope(raw, ("达人信息", "author_info", "author"))
    p = _scope(raw, _PRODUCT_NESTED_KEYS)
    metrics = _scope(raw, _METRIC_NESTED_KEYS)
    metrics.update(v)
    identifier = text(get(v, "aweme_id", "视频 ID", *_VIDEO_ID_KEYS))
    cmm_id = text(get(v, "video_id", "视频 ID", "视频ID", "视频id", "视频Id"))
    url = next((link for key in _VIDEO_LINK_KEYS if (link := video_link(v.get(key)))), "")
    item = {
        "aweme_id": identifier,
        "video_id": cmm_id,
        "title": text(get(v, "视频标题", "视频名称", "作品标题", "作品名称", "标题", "title",
                          "video_title", "aweme_title", "aweme_name", "desc", "description")),
        "cover_url": gateway_video_cover(raw, v) or image_url([source.get(key) for source in (v, raw) for key in _VIDEO_IMAGE_KEYS]),
        "video_url": url,
        "author_name": text(pick(get(a, "达人名称", "达人昵称", "author_name", "nickname"),
                                 get(v, *_AUTHOR_NAME_KEYS))),
        "duration": get(v, "视频时长", "时长", "video_duration", "duration"),
        "digg_count": get(v, "点赞数", "点赞", "点赞量", "点赞总数", "digg", "digg_count",
                          "aweme_digg_count", "like_count", "likes"),
        "comment_count": get(v, "评论数", "评论", "comments", "comment_count", "aweme_comment_count"),
        "sales_text": text(get(metrics, "视频销量", "销量", "预估销量", "销售件数", "sales_text",
                               "volume_range", "product_volume", "volume", "sales_volume", "sales_count")),
        "gmv_text": text(get(metrics, "视频销售额", "销售额", "预估销售额", "销售金额", "gmv_text",
                             "sales_range", "product_amount", "amount", "gmv", "sales_amount")),
        "product_title": text(pick(get(p, "商品标题", "商品名称", "关联商品标题", "关联商品名称", "商品名",
                                       "title", "product_title", "product_name", "goods_title"),
                                   get(raw, "商品标题", "关联商品标题", "product_title", "product_name", "goods_title"))),
        "publish_time": get(v, "视频发布时间", "发布时间", "publish_time", "publish_at",
                            "aweme_create_time", "create_time"),
    }
    return dict(item, sales_num=metric_num(item["sales_text"]), gmv_num=metric_num(item["gmv_text"]),
                digg_num=metric_num(item["digg_count"]), publish_ts=publish_ts(item["publish_time"]))


def image_url(value, depth=0):
    if depth > 6:
        return ""
    if isinstance(value, dict):
        value = [value.get(key) for key in ("url_list", "urls", "url", "uri", "src", "urlList", "image_url", "图片地址", "链接")]
    if isinstance(value, list):
        return next((url for item in value if (url := image_url(item, depth + 1))), "")
    url = text(value)
    return "https:" + url if url.startswith("//") else url if url.startswith(("http://", "https://")) else ""


def product_fields(raw):
    return {**raw, **obj(get(raw, "商品", "商品信息", "商品基础信息", "product_info", "promotion_info")),
            **obj(raw.get("其他信息")), **obj(raw.get("蝉选信息"))}


def product(raw, days=7):
    raw = obj(raw)
    p = product_fields(raw)
    shop = obj(get(raw, "小店信息", "店铺信息", "shop_info"))
    m = {**raw, **obj(get(raw, "销售数据", "关键数据", "商品关键数据", "key_metrics")), **p}
    window_sales = get(m, "周期内销量", "duration_volume", "周期销量", "商品销量", "销量")
    window_gmv = get(m, "周期内销售额", "duration_amount", "周期销售额", "商品销售额", "销售额")
    basic = basic_fields(raw)
    price_candidates = (get(p, "实际到手价", "actual_price", "到手价", "券后价", "券后到手价"), basic.get("actual_price"),
                        get(p, "商品售价", "售价", "商品价格", "价格", "price_display", "price"),
                        basic.get("listed_price"), get(p, "日常价"), basic.get("daily_price"))
    price = next((text(x) for x in price_candidates if metric_num(x) is not None), "")
    commission_keys = ("商品公开佣金率", "公开佣金率", "公开佣金比例", "佣金比例", "精选联盟佣金比例",
                       "精选联盟佣金率", "commission_rate", "public_commission_rate")
    rate_candidates = [p.get(key) for key in commission_keys]
    rate_candidates.extend(x for x in (p.get("公开佣金"), p.get("商品公开佣金"), basic.get("open_commission"))
                           if text(x).endswith(("%", "％")))
    commission = next((x for x in rate_candidates if percent_num(x) is not None), None)
    return {
        "product_id": text(get(p, "promotion_id", "商品 ID", "商品ID", "product_id")),
        "title": text(get(p, "商品的标题", "商品标题", "商品名称", "title", "product_title", "name")),
        "cover_url": pick_product_image(p) or image_url([p.get(key) for key in (
            "商品头图", "商品的主图", "商品主图", "商品封面", "商品图片", "main_image", "cover_url", "cover", "image_url")]),
        "price_display": price,
        "price_num": metric_num(price),
        "commission_rate": commission,
        "commission_num": percent_num(commission),
        "sales_num": metric_num(pick(window_sales, get(m, "近7天销量", "近7日销量", "sales_7d") if days == 7 else None)),
        "gmv_num": metric_num(pick(window_gmv, get(m, "近7天销售额", "近7日销售额", "gmv_7d") if days == 7 else None)),
        "chanxuan_commission": get(p, "蝉选佣金比例", "蝉选佣金率", "jx_cos_ratio", "activity_cos_ratio_trans", "蝉选佣金", "chanxuan_commission"),
        "sales_7d": pick(get(m, "近7天销量", "近7日销量", "sales_7d"), window_sales if days == 7 else None),
        "gmv_7d": pick(get(m, "近7天销售额", "近7日销售额", "gmv_7d"), window_gmv if days == 7 else None),
        "sales_window": window_sales,
        "gmv_window": window_gmv,
        "shop_name": text(pick(get(shop, "店铺名称", "小店名称", "shop_name", "name"),
                               get(p, "所属店铺名称", "店铺名称", "小店名称", "shop_name"))),
        "product_url": text(get(p, "抖音商品地址", "抖音商品链接", "商品链接", "商品详情页", "product_url", "promotion_url", "url")),
    }


_AUTHOR_PROFILE_KEYS = ("达人信息", "达人基础信息", "author_info", "author")
_AUTHOR_METRIC_KEYS = ("销售数据", "关键数据", "达人数据指标", "key_metrics")


def author(raw):
    raw = obj(raw)
    profiles = [obj(raw.get(key)) for key in _AUTHOR_PROFILE_KEYS] + [raw]
    metrics = [obj(scope.get(key)) for scope in profiles for key in _AUTHOR_METRIC_KEYS] + profiles

    def read(scopes, keys, convert=text):
        return next((value for scope in scopes for key in keys if (value := convert(scope.get(key))) != ""), "")

    followers = read(metrics, ("粉丝数", "粉丝量", "follower_count"))
    gmv = read(metrics, ("近30天销售额", "近30日销售额", "近30天带货销售额", "total_amount_30"))
    sales = read(metrics, ("近30天销量", "近30日销量", "近30天带货销量", "total_volume_30"))
    return dict(
        author_id=read(profiles, ("达人 ID", "达人ID", "达人id", "author_id")),
        nickname=read(profiles, ("达人昵称", "达人名称", "昵称", "nickname", "author_name", "name"),
                      lambda value: value.strip() if isinstance(value, str) else ""),
        douyin_id=read(profiles, ("抖音号", "达人抖音号", "douyin_id", "unique_id")),
        avatar_url=read(profiles, ("达人头像", "头像", "avatar_url", "avatar"), image_url),
        category=read(profiles, ("主带类目", "带货商品分类", "商品分类", "category_name")),
        direction=read(profiles, ("达人视频分类", "视频分类", "star_category", "direction")),
        method=read(profiles, ("带货方式", "take_product_method")),
        followers_text=text(followers), followers_num=metric_num(followers),
        gmv_text=gmv, gmv_num=metric_num(gmv), sales_text=sales, sales_num=metric_num(sales),
    )


_PRODUCT_GROUPS = ("商品", "商品信息", "商品基础信息", "product_info", "promotion_info")


def author_product_objects(raw):
    return [value for key in _PRODUCT_GROUPS if isinstance(value := raw.get(key), dict)]


def author_product(raw, days):
    raw = obj(raw)
    item = product(raw, days)
    # 商品库已有样本明确使用「商品 ID」作为推广 ID；普通 product_id 不作替代。
    scopes = [*author_product_objects(raw), raw]
    item["promotion_id"] = text(pick(*(get(scope, "promotion_id", "推广商品ID", "商品 ID", "商品ID") for scope in scopes)))
    item["product_id"] = text(pick(*(scope.get("product_id") for scope in scopes)))
    return item


def product_detail(raw, product_id):
    p = product_fields(obj(raw))
    shop = {**p, **obj(get(obj(raw), "小店信息", "店铺信息", "shop_info"))}
    item = product(raw, days=None)
    item["product_id"] = item["product_id"] or product_id
    return dict(item,
                experience_score=get(shop, "店铺的体验评分", "店铺体验分", "小店体验分", "体验分", "experience_score"),
                positive_rate=get(p, "商品好评率", "好评率", "positive_rate", "good_rate"),
                registration_no=text(get(p, "备案号（仅美妆）", "化妆品备案号", "备案号", "registration_no", "record_number")),
                shop_id=text(get(shop, "店铺ID", "小店ID", "shop_id")),
                shop_url=text(get(shop, "店铺链接", "小店链接", "shop_url")),
                direct_url=text(pick(get(p, "直链", "商品直链", "direct_url"), item["product_url"])))


def analysis_text(result):
    if isinstance(result, dict):
        return text(result.get("content"))
    if isinstance(result, list):
        return "\n\n".join(part for item in result if (part := analysis_text(item)))
    return text(result)


_TRANSCRIPT = re.compile(r"^(?P<header>.*?(?:口播转录|口播稿|语音转录|完整口播|口播文案|旁白转录)(?:信息|文本)?)[*：:\s]*(?P<inline>.*)$")
_SPEECH_LEAD = r"^[\s\u200b-\u200f\u2060\ufeff]*(?:(?:[>＞]|#{1,6}|[-–—－*+•]|[(（]?[0-9０-９]+[.)）、．])\s*)*"
_SPEECH_PREFIX = re.compile(
    _SPEECH_LEAD + r"(?:[*_`【\[(（「『]+\s*)*(?:视频\s*[0-9０-９]+\s*[-–—－−]\s*)?"
    r"(?:台词|口播(?:文案)?|文案)\s*[0-9０-９]*(?:\s*[/／]+\s*旁白\s*[*_`】\])）」』]*\s*[：:]?|"
    r"\s*[*_`】\])）」』]*\s*[：:])[*_`】\])）」』]*[ \t\u3000]*"
)
_MACHINE_HEADING = re.compile(r"^(?:(?:各视频|音视频|视频)首帧信息|(?:各视频|音视频|视频)口播文案信息|(?:音视频|视频)基础信息)$")


def _heading_label(line):
    return re.sub(_SPEECH_LEAD, "", line).strip(" *_`【】「」『』：:#\t")


def clean_media_text(value, *, report=False):
    lines = []
    for line in text(value).splitlines():
        line = re.sub(r"(?<=[，、。！？；：,.!?;:])(?:[^\S\r\n]*[,，])+", "", line)
        line = re.sub(r"^[^\S\r\n]*[,，、]+(?:[^\S\r\n]*[,，、])*[^\S\r\n]*", "", line)
        parts = re.split(r"(?<=[。！？])(?=.)", line)
        for i, part in enumerate(parts):
            match = _SPEECH_PREFIX.match(part)
            if match:
                body = part[match.end():].lstrip(" ,，、\t\u3000")
                parts[i] = ("口播文案：" if report else "") + body if body else ""
        lines.append("".join(parts))
    cleaned = []
    next_content = ""
    for line in reversed(lines):
        label = _heading_label(line)
        if _MACHINE_HEADING.fullmatch(label):
            current_heading = re.match(r"^\s*(#{1,6})\s", line)
            next_heading = re.match(r"^\s*(#{1,6})\s", next_content)
            empty = (not next_content or bool(_MACHINE_HEADING.fullmatch(_heading_label(next_content)))
                     or bool(next_heading and len(next_heading[1]) <= (len(current_heading[1]) if current_heading else 6)))
            if not report or empty:
                next_content = line
                continue
        if line.strip():
            next_content = line
        cleaned.append(line)
    return "\n".join(reversed(cleaned)).strip()


def storyboard_result(result):
    segments = [dict(segment, voice=clean_media_text(segment.get("voice")))
                for segment in result.get("segments", []) if isinstance(segment, dict)]
    full = clean_media_text(result.get("full_transcript"))
    return dict(result, segments=segments, full_transcript=full or "\n".join(s["voice"] for s in segments if s["voice"]))


def transcript_from_markdown(markdown):
    collected, active, level = [], False, None
    for line in markdown.splitlines():
        line = line.strip()
        heading = re.match(r"^(#{1,6})\s+", line)
        clean = re.sub(r"^#{1,6}\s+", "", line).strip("* ")
        match = _TRANSCRIPT.match(clean)
        if not active:
            if match and len(match["header"]) <= 35 and (heading or line.startswith("**") or not match["inline"] or ":" in line or "：" in line):
                active, level = True, len(heading[1]) if heading else None
                if match["inline"].strip():
                    collected.append(match["inline"].strip())
            continue
        if (heading and (level is None or len(heading[1]) <= level)) or (line.startswith("**") and line.endswith("**")):
            break
        if line:
            collected.append(line)
    return clean_media_text("\n".join(collected))


def understanding_result(result):
    if result.get("status") != "succeeded":
        return result
    raw = analysis_text(result.get("result"))
    markdown = clean_media_text(raw, report=True)
    transcript = transcript_from_markdown(markdown) or clean_media_text(result.get("transcript"))
    return dict(result, result=markdown if raw else result.get("result"), transcript=transcript)


# --- Author analysis: strict numeric helpers ---------------------------------
# Hard metrics must never divide a range string such as "50w~100w"; only exact
# numeric / index fields are allowed. `metric_num` above is a comparison key
# (it returns a range's lower bound) and is deliberately NOT used here.

_STRICT_NUM = re.compile(rf"^\s*[¥￥]?\s*({_NUMBER})\s*([千万元亿wk]?)\s*(?:元|件)?\s*$", re.I)
_RANGE_MARKS = ("-", "–", "—", "~", "～", "至", "到")


def strict_num(value):
    """Exact numeric value only; range strings return None instead of a lower bound."""
    if type(value) in (int, float):
        return float(value) if math.isfinite(value) and value >= 0 else None
    raw = text(value)
    if not raw or any(mark in raw for mark in _RANGE_MARKS):
        return None
    match = _STRICT_NUM.fullmatch(raw)
    if not match:
        return None
    amount, unit = match.groups()
    result = float(amount.replace(",", "")) * _UNIT.get(unit.lower() or "", 1)
    return result if math.isfinite(result) else None


def flat_scopes(value, depth=2):
    """Flatten nested payload objects to one lookup dict; shallow scalar keys win."""
    merged = {}

    def walk(obj, level):
        if not isinstance(obj, dict):
            return
        for key, child in obj.items():
            if key not in merged and not isinstance(child, (dict, list)):
                merged[key] = child
            if isinstance(child, dict) and level < depth:
                walk(child, level + 1)

    walk(value, 0)
    return merged


def first_strict(scope, keys):
    for key in keys:
        result = strict_num(scope.get(key))
        if result is not None:
            return result
    return None


# 线上实锤中文键名优先，英文旧字段兼容在后；区间字符串一律由 strict_num 拒绝参与除法。
_FANS_KEYS = ("粉丝数", "粉丝量级", "粉丝总量", "粉丝量", "follower_count", "followers", "fans_count")
_ACTIVE_KEYS = ("活跃粉丝数", "活跃粉丝", "active_fans", "active_fans_count")
_ACTIVE_RATIO_KEYS = ("活跃粉丝占比", "active_fans_ratio")
_INCREASE_KEYS = ("周期内新增粉丝数", "涨粉数", "新增粉丝数", "粉丝增量", "fans_increase", "follower_increase")
_GROWTH_RATE_KEYS = ("涨粉率", "fans_growth_rate")
_VIDEO_GMV_KEYS = ("视频销售额", "带货视频销售额", "视频销售额指数", "video_amount", "aweme_amount")
_LIVE_GMV_KEYS = ("直播销售额", "直播带货销售额", "直播销售额指数", "live_amount", "room_amount")
_VIDEO_VOLUME_KEYS = ("视频销量", "video_volume", "aweme_volume")
_LIVE_VOLUME_KEYS = ("直播销量", "live_volume", "room_volume")
_CATEGORY_AMOUNT_KEYS = ("销售额", "商品销售额", "销售额指数", "amount", "gmv", "total_amount")


def first_percent(scope, keys):
    """Read a percentage field (e.g. 33% / 0.33) as a ratio in [0, 1]."""
    for key in keys:
        value = scope.get(key)
        parsed = percent_num(value)
        if parsed is not None:
            return parsed / 100 if parsed > 1 else parsed
    return None


def hard_metrics(basic, period, categories, fans, videos, days):
    """Deterministic metrics from exact numeric fields only; missing values stay None."""
    base, per = flat_scopes(basic), flat_scopes(period)
    fans_count = first_strict(base, _FANS_KEYS) if isinstance(basic, dict) else None
    if fans_count is None:
        fans_count = first_strict(per, _FANS_KEYS)

    growth_rate = None
    direct_rate = next((percent_num(per.get(key)) for key in _GROWTH_RATE_KEYS
                        if percent_num(per.get(key)) is not None), None)
    increase = first_strict(per, _INCREASE_KEYS)
    if direct_rate is not None:
        growth_rate = round(direct_rate / 100, 6)
    elif increase is not None and fans_count and fans_count > increase:
        growth_rate = round(increase / (fans_count - increase), 6)

    active = first_strict(base, _ACTIVE_KEYS) if isinstance(basic, dict) else None
    if active is None:
        active = first_strict(flat_scopes(fans), _ACTIVE_KEYS)
    # Prefer the published 活跃粉丝占比 (e.g. "33%"); fall back to count / fans.
    active_ratio = first_percent(per, _ACTIVE_RATIO_KEYS)
    if active_ratio is None and isinstance(basic, dict):
        active_ratio = first_percent(base, _ACTIVE_RATIO_KEYS)
    if active_ratio is None:
        active_ratio = active / fans_count if active is not None and fans_count else None

    video_gmv = first_strict(per, _VIDEO_GMV_KEYS)
    live_gmv = first_strict(per, _LIVE_GMV_KEYS)
    if video_gmv is None or live_gmv is None:
        video_gmv, live_gmv = first_strict(per, _VIDEO_VOLUME_KEYS), first_strict(per, _LIVE_VOLUME_KEYS)
    video_share = live_share = None
    if video_gmv is not None and live_gmv is not None and video_gmv + live_gmv > 0:
        video_share = round(video_gmv / (video_gmv + live_gmv), 6)
        live_share = round(live_gmv / (video_gmv + live_gmv), 6)

    likes = []
    for item in videos:
        # Only the raw text field: the *_num fallback is a range lower bound and must not be used here.
        val = strict_num(item.get("digg_count"))
        if val is not None:
            likes.append(val)
    like_median = statistics.median(likes) if likes else None
    # 视频列表没给出点赞数时，用 period 接口发布的「点赞中位数」兜底，避免指标卡显示 —。
    if like_median is None:
        like_median = first_strict(per, ("点赞中位数", "点赞数中位数", "like_median", "aweme_digg_count_median"))
    like_mean = sum(likes) / len(likes) if likes else None
    like_fan_median = like_median / fans_count if like_median is not None and fans_count else None
    like_fan_mean = like_mean / fans_count if like_mean is not None and fans_count else None

    gmv_values = []
    for item in videos:
        val = strict_num(item.get("gmv_text"))
        if val is not None:
            gmv_values.append(val)
    video_total = sum(gmv_values)
    top1_video = max(gmv_values) / video_total if gmv_values and video_total > 0 else None

    category_values = []
    for row in categories if isinstance(categories, list) else []:
        val = first_strict(flat_scopes(row), _CATEGORY_AMOUNT_KEYS)
        if val is not None:
            category_values.append(val)
    category_total = sum(category_values)
    top1_category = max(category_values) / category_total if category_values and category_total > 0 else None

    tier = None
    if fans_count is not None:
        tier = "头部" if fans_count >= 1_000_000 else "中腰部" if fans_count >= 100_000 else "新人"

    return dict(
        fans_count=fans_count, fans_increase=increase, fans_growth_rate=growth_rate,
        active_fans_ratio=round(active_ratio, 6) if active_ratio is not None else None,
        video_share=video_share, live_share=live_share,
        live_dominant=live_share is not None and live_share > 0.7,
        like_count=len(likes), like_median=like_median, like_mean=like_mean,
        like_fan_ratio_median=round(like_fan_median, 8) if like_fan_median is not None else None,
        like_fan_ratio_mean=round(like_fan_mean, 8) if like_fan_mean is not None else None,
        video_count=len(videos), video_density=round(len(videos) / days, 4) if days else None,
        top1_video_dependency=round(top1_video, 6) if top1_video is not None else None,
        top1_category_concentration=round(top1_category, 6) if top1_category is not None else None,
        tier=tier,
    )
