# -*- coding: utf-8 -*-
"""蝉妈妈双模式客户端。

模式：
- sample：本地种子候选表（app/seeds/sample_products.json），
  标注“测试样例数据”。不联网、不记调用日志。
- chanmama：真实接口（待接通）。调用前检查配置（接口地址 +
  API Key），未配置时报 NotConfiguredError；已配置时走缓存 →
  节流 → 重试 → 调接口 → 写缓存 → 记调用日志的完整链路。

缓存：SQLite chanmama_cache，TTL 默认 60 分钟（设置 chanmama_cache_ttl_min）。
节流：同 key 单飞锁（并发只发一次请求）；两次真实请求之间最小间隔
默认 5 秒（设置 chanmama_min_interval_s），间隔内有缓存则返回缓存。
重试：仅网络错 / 5xx / 429 重试，最多 3 次（设置 chanmama_max_retries），
指数退避；配置缺失、4xx 不重试。

真实接口待确认清单（YAML 占位节点已知信息）：
- 方法 GET；重试 3 次；超时 120 秒；鉴权 BEARER_AUTH（但 authOpen=false，
  Authorization 头为空格占位——说明导出时未填真实鉴权方式）。
- 待拿到：接口地址、路径与参数、返回字段、配额与限流说明、API Key。
  拿到后只补 _fetch_live() 一个方法，其余链路不动。

线程安全：同一个 sqlite3 连接不允许并发使用。get_candidates() 按缓存
key 加锁，整个“读配置 → 读缓存 → 调接口 → 写缓存”都在同一把锁内；
不同 key 的并发调用必须用不同的连接（client 不传 conn 时每次新建）。
"""
import calendar
import hashlib
import json
import logging
import math
import os
import re
import socket
import sqlite3
import threading
import time
import httpx
from dataclasses import asdict, dataclass, field
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from urllib.parse import parse_qs, urlparse

from app.db.base import connect
from app.chanmama.rankings import product_query_options
from app.industry_profiles import get_profile
from app.chanmama.taxonomy import (
    default_price,
    default_price_label,
    detect_precise,
    match_precise,
    search_terms,
    BEAUTY_ROOT_ID, FULL, clean, selection_for,
)
from app.workflow.inputs import (
    load_seed_candidates,
    load_snapshot_candidates,
    normalize_category,
    normalize_target_categories,
)
from app.workflow.products import PRICE_GUIDANCE, Product, parse_candidates, pick_product_image
from app.workflow.rules import interval_lower
from app import observability
from app.chanmama.schema import (
    BudgetExceeded,
    PointsBudget,
    SchemaViolationError,
    calibrated_costs_from_db,
    validate_query,
)

DEFAULT_TTL_MIN = 60
# 后台「缓存时长」三档：60 分钟 / 24 小时 / 7 天。默认 60 分钟；
# 联调期管理员可临时拉长，重启工作台后缓存依然有效（落盘在 data/workbench.db）。
TTL_PRESETS = (60, 1440, 10080)
DEFAULT_MIN_INTERVAL_S = 5
DEFAULT_TIMEOUT_S = 120
DEFAULT_MAX_RETRIES = 3
DEFAULT_BASE_URL = "https://ai-api.chanmama.com"
DEFAULT_LOW_CREDIT_THRESHOLD = 20.0
EXECUTE_PATH = "/v1/cmm/api/execute"
CATEGORY_PATH = "/v1/cmm/api/execute"  # 同一网关，用 api 字段区分
PERMISSION_PATH = "/v1/cmm/api/permission/list"
CATEGORY_CACHE_DAYS = 7
MAX_CANDIDATES = 12
# Plan B 弹性池要复用首轮 page=1 的全部 50 条原始报文；
# 只有下游交付候选仍按 12 条封顶，避免把可用降级品提前截掉。
MAX_FLEX_CANDIDATES = 50
# 短视频带货优先（默认 auto 与显式 video）：按视频销售额倒序，
# 不再向商品库传 most_volume=1，避免硬剔除同时有直播/商品卡出单的真爆款。
VIDEO_FIRST_SORT = "duration_aweme_amount"
_VIDEO_FIRST_RANKS = frozenset({"", "auto", "video"})


def is_video_first(rank: object) -> bool:
    """当前取数是否属于“短视频带货优先”模式。"""
    return str(rank or "").strip().lower() in _VIDEO_FIRST_RANKS


def _int_setting(conn: sqlite3.Connection, key: str, default: int) -> int:
    try:
        return int(_setting_raw(conn, key, str(default)))
    except (TypeError, ValueError):
        return default


def _setting_raw(conn: sqlite3.Connection, key: str, default: str) -> str:
    try:
        row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    except Exception:
        return default
    return row["value"] if row else default


def cache_ttl_minutes(conn: sqlite3.Connection, default: int = DEFAULT_TTL_MIN) -> int:
    """缓存时长（分钟）。允许自定义正数，后台下拉给 60/1440/10080 三档。"""
    v = _int_setting(conn, "chanmama_cache_ttl_min", default)
    return v if v > 0 else default


def low_credit_threshold(conn: sqlite3.Connection) -> float:
    """低余额二次确认阈值（分），默认 20 分。"""
    try:
        v = float(_setting_raw(conn, "chanmama_low_credit_threshold",
                               str(DEFAULT_LOW_CREDIT_THRESHOLD)))
    except (TypeError, ValueError):
        v = DEFAULT_LOW_CREDIT_THRESHOLD
    return max(0.0, v)


def basic_info_limit(conn: sqlite3.Connection, default: int = 1) -> int:
    """单轮 product_basic_info 上限：1=仅主推（默认省分档）/ 3=主推+2 备选。

    接口按成功查询计费（1 积分/品），所以默认只查主推；要看备选的备案号/
    好评率/主图时再在后台切到 3 个。
    """
    return max(1, min(3, _int_setting(conn, "chanmama_basic_info_limit", default)))


def price_default_mode(conn: sqlite3.Connection) -> str:
    """未提价格时：auto=按类目分档（默认）/ none=不限价格。"""
    return (_setting_raw(conn, "chanmama_price_default_mode", "auto") or "auto").strip()


def run_budget_max(conn: sqlite3.Connection) -> float:
    """单轮蝉妈妈实时调用积分硬上限（分），<=0 表示不启用预算熔断。"""
    try:
        v = float(_setting_raw(conn, "chanmama_run_budget_max", "0"))
    except (TypeError, ValueError):
        v = 0.0
    return max(0.0, v)


_KEY_PREFIX = re.compile(r"^(?:CMM_API_KEY\s*=\s*|BEARER\s+)", re.I)
_INTERVAL = re.compile(
    r"^\s*(\d+(?:\.\d+)?)\s*(?:[-~～到至]\s*(\d+(?:\.\d+)?))?\s*(?:元)?\s*$",
    re.I,
)


def normalize_api_key(value: object) -> str:
    """清洗误粘贴的赋值/Bearer 前缀；保存与读取共用，兼容旧密文 Key。"""
    key = str(value or "").strip()
    while True:
        cleaned = _KEY_PREFIX.sub("", key, count=1).strip()
        if cleaned == key:
            return key
        key = cleaned


def _format_number(value: object) -> str:
    """接口数值格式：整数不带 .0，非零小数去掉无意义的尾随 0。"""
    text = "" if value is None else str(value).strip()
    if not text:
        return ""
    try:
        number = Decimal(text)
    except InvalidOperation:
        return ""
    if not number.is_finite():
        return ""
    if number == number.to_integral_value():
        return str(int(number))
    return format(number.normalize(), "f")


def _normalize_interval(value: object) -> str:
    """价格/佣金等区间统一为 最小值-最大值；可只有下限或上限。"""
    if value is None:
        return ""
    if isinstance(value, (int, float, Decimal)) and not isinstance(value, bool):
        lower = _format_number(value)
        return f"{lower}-" if lower else ""
    match = _INTERVAL.fullmatch(str(value).strip())
    if not match:
        return ""
    lower = _format_number(match.group(1))
    upper = _format_number(match.group(2)) if match.group(2) is not None else ""
    return f"{lower}-{upper}"


def effective_price(conn: sqlite3.Connection, category: str,
                    raw_price: object) -> tuple[str, str]:
    """把“用户没提价格”翻译成明确的默认价，并返回一句可展示的口径说明。

    返回 (price, note)。price 为空表示后台选了“不限价格”，请求里不传 price。
    note 为空表示用户自己填了价格，不额外解释。小数价格保留精度，整数去 .0。
    """
    price = _normalize_interval(raw_price)
    if price:
        return price, ""
    if price_default_mode(conn) == "none":
        return "", "未提价格：后台设为不限价格"
    d = default_price(category)
    return d, (f"未提价格，按{default_price_label(category)}默认档（可改）" if d
               else "未提价格：该类目无默认价格带")

SAMPLE_NOTE = "测试样例数据：蝉妈妈官方 API 真实响应快照（非实时），实时模式每次重新拉取"


class ChanmamaError(Exception):
    """蝉妈妈模块错误基类。"""


class NotConfiguredError(ChanmamaError):
    """实时接口未接通：缺接口地址 / API Key / 接口文档。"""


class RetryableError(ChanmamaError):
    """可重试的调用失败（网络错 / 5xx / 429）。"""


class LocalPoolEmptyError(ChanmamaError):
    """离线商品池没有可用的历史商品记录。"""


class CandidateFilterError(ChanmamaError):
    """原始返回有商品、但本地清洗后 0 件：携带完整淘汰明细供透视。

    这类失败不是接口错误（HTTP 200 且已扣分），必须把 rejected 计数与
    第 1 条原始商品的真实键名/值带出来，才能 0 积分离线定位字段名错配。
    """

    def __init__(self, message: str, detail: dict | None = None):
        super().__init__(message)
        self.detail = detail or {}


def _pct(value: object) -> str:
    s = str(value or "").strip().replace("％", "%").removesuffix("%").strip()
    if not s:
        return ""
    try:
        n = float(s)
    except ValueError:
        return ""
    return f"{n:g}%" if 0 < n <= 100 else ""


def _rate_lower(value: object) -> float | None:
    """取佣金字段的百分率下限，兼容 '20'、'20%'、'20%~50%'、'1-5%'、'3.5'。

    只接受 0<n<=100 的率；>100 视为单件佣金金额（元）而非率，返回 None，
    避免历史已确认的「商品公开佣金=元」被误当佣金率参与门槛判断。
    """
    s = str(value or "").strip().replace("％", "%")
    if not s or s in {"-", "--", "暂无", "无", "0", "0.0"}:
        return None
    m = re.search(r"(\d+(?:\.\d+)?)", s)
    if not m:
        return None
    try:
        n = float(m.group(1))
    except ValueError:
        return None
    return n if 0 < n <= 100 else None


# 佣金取值优先级（2026-12-07）：蝉选 → 相似高佣/最高可用佣金 → 公开佣金率。
# 美妆爆款多数无蝉选佣金，缺该字段不再直接误杀，改按下一级可用率判断。
_COMMISSION_SOURCES = (
    ("蝉选佣金", ("蝉选佣金比例", "蝉选佣金率", "蝉选佣金"),
     "已核实：蝉选佣金率"),
    ("相似高佣", ("相似高佣", "最高可用佣金", "最高可用佣金率"),
     "相似高佣，开拍前需申领团长高佣（以申领后实际比例为准）"),
    ("公开佣金", ("公开佣金率", "公开佣金比例", "公开佣金"),
     "公开佣金率，开拍前需核实实际结算比例"),
)


def _pick_commission(raw: dict) -> tuple[str, str, str]:
    """返回 (采用佣金率文本, 来源类型, 来源标注)；无可用率时三项为空。

    来源标注只用于看板/核实清单提示，不参与数值口径，也不改变门槛判断。
    """
    for source, keys, note in _COMMISSION_SOURCES:
        for k in keys:
            value = raw.get(k)
            # 裸「公开佣金」仅在带 % 时视为率，避免与单件金额（元）混用
            if k == "公开佣金" and "%" not in str(value or ""):
                continue
            n = _rate_lower(value)
            if n is not None:
                return f"{n:g}%", source, note
    return "", "", ""


def _positive_interval(value: object) -> bool:
    """区间字符串是否表达“有出单”。

    蝉妈妈把销售额/销量返回成 '0~250'、'1w~2.5w' 这样的区间；
    interval_lower('0~250') == 0，但不能据此判定完全没有视频出单。
    这里只看区间里是否存在任何 >0 的数（'0' / '-' / '暂无' 才是真 0）。
    """
    s = str(value or "").strip().lower().replace(",", "")
    if not s or s in {"暂无", "-", "--", "无", "0", "0.0"}:
        return False
    for num, unit in re.findall(r"(\d+(?:\.\d+)?)\s*([w万k千]?)", s):
        try:
            n = float(num)
        except ValueError:
            continue
        if unit in ("w", "万"):
            n *= 10_000
        elif unit in ("k", "千"):
            n *= 1000
        if n > 0:
            return True
    return False


def _has_video_orders(raw: dict) -> bool:
    """短视频带货优先时的轻量保底：视频销售额或视频销量 > 0 即可。

    有直播/商品卡出单不算违规；纯直播、纯商品卡（视频口径全 0）才剔除。
    主字段缺失时才看“指数”字段，避免误把显式 0 当成有出单。
    """
    main = (raw.get("周期内的视频销售额"), raw.get("周期内视频销量"))
    if any(str(v or "").strip() for v in main):
        return any(_positive_interval(v) for v in main)
    return any(_positive_interval(raw.get(k)) for k in (
        "周期内的视频销售额指数", "周期内视频销量指数"))


def _subcategory_rejected(exc: Exception) -> bool:
    """精准子类目是否被网关以 -1 拒绝（0 积分，可安全回退大类）。"""
    code = getattr(exc, "api_code", None)
    if code in (-1, "-1"):
        return True
    return bool(re.search(r"返回错误[：:]\s*-1\b", str(exc)))


def _amount(value: object) -> str:
    """单件佣金金额（元）。

    2026-12-05 用 50 条真实搜索响应核实：`商品公开佣金`/`公开佣金` 的单位
    是「元」（出现 134.55 这类 >100 的值；传了 mulit_commission_rate=15- 仍
    返回 3.00/4.45 等远低于 15 的值），是单件预估佣金金额，不是佣金率。
    严禁把它当率显示或参与 15% 门槛判断。
    """
    s = str(value if value is not None else "").strip().rstrip("元").strip()
    try:
        n = float(s)
    except ValueError:
        return ""
    return f"{n:g}" if math.isfinite(n) and n >= 0 else ""


# 类目接口已验证的关键词（2026-12-04 官方网关实测）：先用"护肤品"命中稳定。
# 用户侧"美妆护肤/美妆榜单/彩妆香氛"等措辞不能直接当类目名查。
def category_api_keyword(raw: object) -> str:
    """表单类目 → 当前行业的蝉妈妈检索词。"""
    return get_profile().category_keywords[normalize_category(raw)]


@dataclass
class ChanmamaResult:
    products: list[Product] = field(default_factory=list)
    source: str = "sample"  # sample | chanmama | chanmama_cache
    from_cache: bool = False
    fetched_at: float = 0.0
    note: str = SAMPLE_NOTE
    # Plan B 专用：首轮 50 条原始报文中「未达 Plan A 但守住硬底线」的候选。
    # 与 products 同源同次取数，本地降级筛选用，绝不二次调用接口。
    flex_products: list[Product] = field(default_factory=list)


def _setting(conn: sqlite3.Connection, key: str, default: str) -> str:
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    if not row:
        return default
    return row["value"] if isinstance(row, sqlite3.Row) else row[0]


def get_mode(conn: sqlite3.Connection) -> str:
    return _setting(conn, "data_source_mode", "sample") or "sample"


def cache_key(category: str, sales_period: str, price_range: str,
              efficacy: str, brand: str, rank: str = "", period: str = "",
              precise: str = "") -> str:
    # 榜单与周期必须进缓存 key：否则"销量榜"和"热推榜"会互相命中同一份缓存。
    # 细分品类只在非空时追加，保证旧缓存 key 不变（历史回放还能命中）。
    parts = [category, sales_period, price_range, efficacy, brand,
             rank or "auto", period or "auto"]
    if precise:
        parts.append("p:" + str(precise))
    raw = "|".join(parts)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


_LOCKS: dict[str, threading.Lock] = {}
_LOCKS_GUARD = threading.Lock()


def _lock_for(key: str) -> threading.Lock:
    with _LOCKS_GUARD:
        return _LOCKS.setdefault(key, threading.Lock())


def _read_cache(conn: sqlite3.Connection, key: str):
    row = conn.execute(
        "SELECT payload_json, fetched_at, expires_at FROM chanmama_cache WHERE cache_key = ?",
        (key,),
    ).fetchone()
    if not row:
        return None
    return {
        "payload": json.loads(row["payload_json"]),
        "fetched_at": float(row["fetched_at"]),
        "expires_at": float(row["expires_at"]),
        "fresh": time.time() < float(row["expires_at"]),
    }


def _flex_from_cache(conn: sqlite3.Connection, key: str, brand: str = "") -> list:
    """读 Plan B 弹性池缓存；没有就是空池，绝不联网补取。"""
    row = _read_cache(conn, key)
    if not row:
        return []
    try:
        return parse_candidates(json.dumps(row["payload"], ensure_ascii=False), brand)
    except Exception:
        return []


def read_product_pool(conn: sqlite3.Connection, key: str = "", *, separate_periods=False) -> dict:
    """读取真实历史商品快照；最新记录优先，不把不同窗口的数值拼到一起。"""
    rows = conn.execute(
        "SELECT cache_key, payload_json, fetched_at FROM chanmama_cache"
        " WHERE cache_key NOT GLOB 'vmethod_*' AND cache_key NOT GLOB 'basic_*' AND cache_key NOT GLOB 'detail_*'"
        " ORDER BY fetched_at DESC, cache_key"
    )
    payload, batches = [], set()
    ids, titles = set(), set()
    latest = 0.0
    for row in rows:
        try:
            records = json.loads(row["payload_json"])
        except (ValueError, TypeError):
            continue
        if not isinstance(records, list):
            continue
        for item in records:
            if not isinstance(item, dict) or not clean(item.get("title")):
                continue
            provenance = str(item.get("data_source") or "")
            if any(x in provenance.lower() for x in ("sample", "测试样例", "虚构")):
                continue
            batch = row["cache_key"]
            batches.add(batch[5:] if batch.startswith("flex_") else batch)
            latest = max(latest, float(row["fetched_at"]))
            identity = {str(item[k]).strip() for k in ("product_id", "promotion_id") if item.get(k)}
            title = clean(item["title"])
            if separate_periods:
                period = str(item.get("stat_period") or item.get("stat_window") or "")
                identity = {(x, period) for x in identity}
                title = (title, period)
            # Stable product IDs should not collide just because titles are identical.
            duplicate = bool(identity & ids or (not identity and title in titles))
            ids.update(identity)
            titles.add(title)
            if not duplicate:
                # 兼容早期落盘的 v1 历史缓存记录（仅存了 commission_rate 与 sales_amount_7d，未带 v2.1 状态字段）
                if not item.get("stat_period") and (item.get("sales_amount_7d") or item.get("sales_volume_7d")):
                    item = {**item, "stat_period": "week"}
                if not item.get("search_commission_status") and not item.get("chanxuan_commission_rate"):
                    legacy_comm = str(item.get("cmm_commission") or item.get("commission_rate") or "").strip()
                    if legacy_comm and any(ch.isdigit() and ch != "0" for ch in legacy_comm):
                        item = {
                            **item,
                            "chanxuan_commission_rate": legacy_comm,
                            "search_commission_status": "returned",
                        }
                payload.append(item)
    return {"payload": payload, "fetched_at": latest, "batch_count": len(batches),
            "exact": bool(key) and batches == {key}}


def _read_any_cache(conn: sqlite3.Connection, key: str, video: bool = False,
                    category_hint: str = ""):
    if video:
        row = _read_cache(conn, key)
        return {**row, "exact": True} if row is not None else None
    pool = read_product_pool(conn, key)
    return pool if pool["payload"] else None


def _replay_note(row: dict, extra: str = "") -> str:
    ts = time.strftime("%m-%d %H:%M", time.localtime(row["fetched_at"]))
    tail = "条件与本次一致" if row.get("exact") else "条件与本次不完全一致，仅供流程演练"
    return f"本地缓存回放（真实历史数据，抓取于 {ts}，{tail}；非实时、不计积分）｜{extra}"


def _reuse_note(row: dict, extra: str = "") -> str:
    ts = time.strftime("%m-%d %H:%M", time.localtime(row["fetched_at"]))
    tail = "条件与本次一致" if row.get("exact") else "条件与本次不完全一致"
    return f"复用本地缓存（真实历史数据，抓取于 {ts}，{tail}；未联网、0 积分）｜{extra}"


def _pool_note(row: dict, reuse: bool, extra: str = "") -> str:
    label = "复用本地缓存" if reuse else "本地缓存回放"
    ts = time.strftime("%m-%d %H:%M", time.localtime(row["fetched_at"])) if row["batch_count"] else "无"
    tail = "条件与本次一致" if row["exact"] else "历史条件与本次不完全一致，按本次条件重新筛选"
    return (f"{label}：本地商品池 {row['batch_count']} 批 / {len(row['payload'])} 件，"
            f"最近抓取 {ts}；{tail}；非实时、不计积分（0 积分）｜{extra}")


def _write_cache(conn: sqlite3.Connection, key: str, products: list[Product],
                 ttl_min: int) -> None:
    write_json_cache(conn, key, [asdict(p) for p in products], time.time(), ttl_min)


def write_json_cache(conn, key, value, now, ttl_min):
    payload = json.dumps(value, ensure_ascii=False, allow_nan=False)
    conn.execute(
        "INSERT INTO chanmama_cache (cache_key, payload_json, fetched_at, expires_at)"
        " VALUES (?, ?, ?, ?)"
        " ON CONFLICT(cache_key) DO UPDATE SET payload_json=excluded.payload_json,"
        " fetched_at=excluded.fetched_at, expires_at=excluded.expires_at",
        (key, payload, now, now + ttl_min * 60),
    )
    conn.commit()


def _log_call(conn: sqlite3.Connection, endpoint: str, status: str,
              duration_ms: int, error: str = "") -> None:
    conn.execute(
        "INSERT INTO chanmama_calls (endpoint, status, duration_ms, error)"
        " VALUES (?, ?, ?, ?)",
        (endpoint, status, duration_ms, error),
    )
    conn.commit()


def _runtime_data_dir(conn: sqlite3.Connection | None) -> str:
    """解析原始搜索快照缓存目录，默认随数据库目录。"""
    from pathlib import Path
    from app.config import settings

    db_dir = None
    if conn is not None:
        row = conn.execute("PRAGMA database_list").fetchone()
        if row and row[2]:
            db_dir = Path(row[2]).resolve().parent
    return str(settings.resolve_cache_dir(db_dir))


def _dump_last_raw_search(raw_list: list, query: dict, conn=None) -> str:
    """清洗前把原始商品列表原子落盘（脱敏、不含 Key），供 0 积分离线核对真实字段名。

    任何异常都静默跳过——可观测性绝不能拖垮已经扣过积分的取数主流程。
    返回落盘文件路径；未落盘返回空串。
    """
    try:
        data_dir = _runtime_data_dir(conn)
        os.makedirs(data_dir, exist_ok=True)
        target = os.path.join(data_dir, "last_raw_search_products.json")
        payload = {
            "dumped_at": datetime.now(timezone(timedelta(hours=8))).isoformat(),
            "api": "product_library_custom_search_product",
            "query": observability._redact(query or {}),
            "raw_count": len(raw_list),
            "products": observability._redact(raw_list),
        }
        tmp = target + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, target)  # 原子覆盖，避免半截文件
        return target
    except Exception:
        return ""


_SUSPECT_FIELD_TOKENS = (
    "佣金", "销售", "销量", "价格", "价", "额", "amount",
    "commission", "sales", "price", "volume", "revenue",
)


def _zero_candidate_diagnostic(raw_list: list, rejected: dict,
                               min_comm: float, min_sales: float,
                               dump_path: str) -> dict:
    """构造清洗归零透视明细：淘汰计数 + 第 1 条原始商品键名与疑似字段原值。"""
    first = raw_list[0] if raw_list else {}
    keys = sorted(str(k) for k in first.keys()) if isinstance(first, dict) else []
    suspects = {}
    if isinstance(first, dict):
        for k, v in first.items():
            if any(tok in str(k).lower() for tok in _SUSPECT_FIELD_TOKENS):
                suspects[str(k)] = v
    return {
        "raw_count": len(raw_list),
        "qualified_count": 0,
        "rejected": dict(rejected),
        "min_commission": min_comm,
        "min_sales_amount": min_sales,
        "first_product_keys": keys,
        "first_product_suspect_fields": suspects,
        "raw_dump_path": dump_path,
    }


def _log_api_failure(conn: sqlite3.Connection | None, api: str, query: dict,
                     response, http_status: int | None, duration_ms: int,
                     message: str) -> None:
    """失败详情落调用表：真实 api + 脱敏完整入参 + 完整网关报文，不截断。"""
    if conn is None:
        return
    detail = {
        "api": api,
        "query": observability._redact(query or {}),
        "response": response,
        "http_status": http_status,
        "message": message,
    }
    _log_call(conn, api, "error", duration_ms,
              json.dumps(detail, ensure_ascii=False, default=str))


def _mark_logged(exc: Exception) -> Exception:
    """防止重试外层再用 base URL 覆盖这条带完整报文的主记录。"""
    exc._observability_logged = True
    return exc


# ---------------------------------------------------------------- 积分台账
# 真实调用响应里带 remaining_ai_score / remaining_ai_score_decimal，
# 解析后落 credits_log；delta = 上一次余额 - 本次余额，即该次调用实扣分数。
_LEDGER = threading.local()


def ledger_begin(conn: sqlite3.Connection, run_id: int, snapshot: bool = True) -> None:
    """标记本轮 run_id，初始化单轮积分预算守卫，并（可选）记一条 benchmark 余额。

    snapshot=False 用于断点续跑/复用缓存：此时不发起任何蝉妈妈请求。
    """
    _LEDGER.run_id = run_id
    _LEDGER.budget = PointsBudget(
        limit=run_budget_max(conn),
        cost_override=calibrated_costs_from_db(conn),
    )
    if not snapshot:
        return
    try:
        snap = credit_snapshot(conn, ttl=0, force=True)
        if snap and snap.get("total") is not None:
            conn.execute(
                "INSERT INTO credits_log (run_id, source, remaining_total, delta, note)"
                " VALUES (?, 'baseline', ?, NULL, '本轮开始前余额')",
                (run_id, float(snap["total"])),
            )
            conn.commit()
    except Exception:
        # 余额查询失败不能拖垮主流程：真实扣分仍会在每次 _post 时落账
        pass


def ledger_end() -> None:
    _LEDGER.run_id = None
    _LEDGER.budget = None


def current_run_id() -> int | None:
    return getattr(_LEDGER, "run_id", None)


def current_budget() -> PointsBudget | None:
    return getattr(_LEDGER, "budget", None)


def set_current_user_id(user_id: int | None) -> None:
    _LEDGER.user_id = user_id


def current_user_id() -> int | None:
    return getattr(_LEDGER, "user_id", None)


@contextmanager
def user_key_context(user_id: int | None):
    prev = getattr(_LEDGER, "user_id", None)
    _LEDGER.user_id = user_id
    try:
        yield
    finally:
        _LEDGER.user_id = prev


def credit_total_from_fields(score: object, decimal: object) -> float | None:
    """同一余额的两种表示：小数全量值优先，整数仅为缺失时回退，绝不相加。"""
    value = decimal if decimal is not None else score
    if value is None or value == "":
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number):
        return None
    return round(number, 4)


def credit_total_from_response(result: dict) -> float | None:
    """从 execute 响应逐层取同一余额；缺字段返回 None（不猜、不吞零）。

    各接口返回位置不统一，按 result / result.data / result.data.data 逐层找。
    """
    found: dict[str, object] = {}

    def walk(obj, depth: int = 0) -> None:
        if depth > 3 or not isinstance(obj, dict) or len(found) >= 2:
            return
        for k in ("remaining_ai_score_decimal", "remaining_ai_score"):
            if k in obj and k not in found:
                found[k] = obj[k]
        for v in obj.values():
            if isinstance(v, dict):
                walk(v, depth + 1)

    walk(result)
    return credit_total_from_fields(
        found.get("remaining_ai_score"), found.get("remaining_ai_score_decimal")
    )


def _record_credit(conn: sqlite3.Connection | None, result: dict, api: str,
                   run_id: int | None = None) -> dict | None:
    """解析余额并落台账；返回 {remaining_total, delta}（解析不到返回 None）。"""
    total = credit_total_from_response(result)
    if total is None:
        return None
    # 实时余额同步给状态条，省掉一次权限接口调用
    _CREDIT_CACHE.update(ts=time.time(), data={
        "score": None, "decimal": None, "total": total,
    })
    if conn is None:
        return {"remaining_total": total, "delta": None}
    prev_total = None
    try:
        row = conn.execute(
            "SELECT remaining_total FROM credits_log WHERE remaining_total IS NOT NULL"
            " ORDER BY id DESC LIMIT 1"
        ).fetchone()
        if row:
            prev_total = float(row["remaining_total"])
        delta = None
        if prev_total is not None and total <= prev_total + 1e-6:
            delta = round(prev_total - total, 4)
        conn.execute(
            "INSERT INTO credits_log (run_id, source, remaining_total, delta, note)"
            " VALUES (?, ?, ?, ?, '')",
            (run_id if run_id is not None else current_run_id(), api, total, delta),
        )
        conn.commit()
        return {"remaining_total": total, "delta": delta}
    except Exception:
        # 老库没有 credits_log 也不影响取数
        return {"remaining_total": total, "delta": None}


def ledger_summary(conn: sqlite3.Connection, run_id: int) -> dict:
    """本轮积分汇总：实耗 / 结束后余额 / 调用次数。无数据时值为 None。"""
    try:
        rows = conn.execute(
            "SELECT source, remaining_total, delta FROM credits_log"
            " WHERE run_id = ? ORDER BY id",
            (run_id,),
        ).fetchall()
    except Exception:
        rows = []
    billed = [r for r in rows if r["source"] not in ("baseline",)]
    deltas = [float(r["delta"]) for r in billed if r["delta"] is not None]
    remaining_after = None
    for r in reversed(rows):
        if r["remaining_total"] is not None:
            remaining_after = float(r["remaining_total"])
            break
    spent = round(sum(deltas), 4) if deltas else None
    before = None
    if remaining_after is not None and spent is not None:
        before = round(remaining_after + spent, 4)
    return {
        "spent": spent,
        "remaining_after": remaining_after,
        "remaining_before": before,
        "calls": len(billed),
    }


def last_ledger_row(conn: sqlite3.Connection) -> dict | None:
    try:
        row = conn.execute(
            "SELECT run_id, source, remaining_total, delta, created_at FROM credits_log"
            " ORDER BY id DESC LIMIT 1"
        ).fetchone()
    except Exception:
        return None
    return dict(row) if row else None


def resolve_key(conn: sqlite3.Connection, user_id: int | None = None) -> tuple[str, str]:
    """取蝉妈妈 API Key：优先当前登录账号绑定的专属子账号 Key，其次后台全局主 Key，最后本机环境变量。

    环境变量只用于本机联调，绝不落库、不写文件、不进分发包。
    """
    from app.security import decrypt_secret

    uid = user_id if user_id is not None else current_user_id()
    if uid is not None:
        try:
            u_row = conn.execute(
                "SELECT username, chanmama_key_encrypted FROM users WHERE id = ?",
                (uid,),
            ).fetchone()
            if u_row and u_row["chanmama_key_encrypted"]:
                u_key = normalize_api_key(decrypt_secret(u_row["chanmama_key_encrypted"]))
                if u_key:
                    return u_key, f"账号专属加密存储（{u_row['username']}）"
        except Exception:
            pass

    row = conn.execute(
        "SELECT * FROM api_keys WHERE provider = 'chanmama' ORDER BY id DESC LIMIT 1"
    ).fetchone()
    if row and row["key_encrypted"]:
        stored_key = normalize_api_key(decrypt_secret(row["key_encrypted"]))
        if stored_key:
            return stored_key, "后台加密存储"
    env_key = normalize_api_key(os.environ.get("CMM_API_KEY"))
    if env_key:
        return env_key, "本机环境变量（仅开发联调，不会保存）"
    raise NotConfiguredError(
        "蝉妈妈实时接口未接通：API Key 未配置。请在后台「数据源」或「账号」页由管理员录入（加密存储、掩码显示），"
        "或在开发联调环境设置环境变量 CMM_API_KEY。"
    )


def stored_key_masked(conn: sqlite3.Connection, user_id: int | None = None) -> str:
    """当前生效 chanmama Key 的掩码（优先账号专属子账号 Key，其次全局主 Key）。

    只回掩码，绝不回明文；未落库（走环境变量）时返回空串。
    """
    from app.security import mask_stored

    uid = user_id if user_id is not None else current_user_id()
    if uid is not None:
        try:
            u_row = conn.execute(
                "SELECT chanmama_key_encrypted FROM users WHERE id = ?",
                (uid,),
            ).fetchone()
            if u_row and u_row["chanmama_key_encrypted"]:
                return mask_stored(u_row["chanmama_key_encrypted"])
        except Exception:
            pass
    try:
        row = conn.execute(
            "SELECT key_encrypted FROM api_keys WHERE provider = 'chanmama'"
            " ORDER BY id DESC LIMIT 1"
        ).fetchone()
    except Exception:
        return ""
    if row and row["key_encrypted"]:
        return mask_stored(row["key_encrypted"])
    return ""


def _live_config(conn: sqlite3.Connection, user_id: int | None = None) -> dict:
    """读实时接口配置。密钥缺失即报错，不用样例数据冒充实时。"""
    api_key, key_source = resolve_key(conn, user_id=user_id)
    base_url = (_setting(conn, "chanmama_base_url", "") or DEFAULT_BASE_URL).rstrip("/")
    return {"base_url": base_url, "api_key": api_key, "key_source": key_source}


def _request_with_retry(sender, url: str, *, max_retries: int = DEFAULT_MAX_RETRIES,
                        **kwargs):
    """短连接请求统一重试 TLS EOF/连接失败；每次调用均新建连接。

    sender 为 httpx.get/post，便于离线测试替换；HTTP 4xx/5xx 由调用方处理。
    默认最多重试 3 次，退避 0.5s、1.0s、1.5s。
    """
    for attempt in range(max(0, max_retries) + 1):
        try:
            return sender(url, **kwargs)
        except (httpx.ConnectError, httpx.RemoteProtocolError) as exc:
            if "UNEXPECTED_EOF_WHILE_READING" not in str(exc).upper() and not isinstance(
                    exc, httpx.ConnectError):
                raise
            if attempt >= max_retries:
                raise
            time.sleep(min(0.5 * (2 ** attempt), 1.5))


def permission_check(conn: sqlite3.Connection | None = None, *, single_attempt=False) -> dict:
    """连通性测试：GET /v1/cmm/api/permission/list?intent=...（不消耗数据查询积分）。"""
    own = conn is None
    conn = conn or connect()
    try:
        cfg = _live_config(conn)
        resp = _request_with_retry(
            httpx.get, cfg["base_url"] + PERMISSION_PATH,
            max_retries=0 if single_attempt else DEFAULT_MAX_RETRIES,
            params={"intent": "验证美妆商品/品类数据查询权限，用于工作台连通性测试"},
            headers={"Authorization": "Bearer " + normalize_api_key(cfg["api_key"])},
            timeout=30,
            trust_env=False,
        )
        data = resp.json()
        if data.get("code") != 0:
            return {
                "ok": False,
                "error": f"{data.get('code')} {data.get('msg')}",
                "key_masked": stored_key_masked(conn),
            }
        payload = data.get("data") or {}
        rights = payload.get("rights") or {}
        from app.chanmama import permissions as perm
        snapshot = perm.refresh(conn, cfg, payload)
        # 该接口同时返回剩余积分：只看权限不看余额，会让管理员误以为“一切正常”，
        # 实际一取数就因积分不足失败（2026-12-05 实测踩到）。
        score = payload.get("remaining_ai_score")
        decimal = payload.get("remaining_ai_score_decimal")
        total = credit_total_from_fields(score, decimal)
        return {
            "ok": True,
            "group_id": payload.get("group_id"),
            "version": payload.get("version"),
            "module_count": snapshot.get("module_count", len(rights)),
            "modules": sorted(k for k in snapshot["rights"] if perm.allowed(snapshot, k))[:30],
            "capabilities": sorted(k for k in snapshot["rights"] if perm.allowed(snapshot, k)),
            "permission_cached": True,
            "key_source": cfg["key_source"],
            "key_masked": stored_key_masked(conn),
            "remaining_score": score,
            "remaining_decimal": decimal,
            "remaining_total": total,
            "credit_ok": (total is None) or total >= 1,
            "note": (
                "权限检查接口不消耗数据查询积分；真实查询按接口计费。"
                + (f"当前剩余积分约 {total} 分。" if total is not None else "")
            ),
        }
    except Exception as exc:
        return {"ok": False, "error": str(exc), "key_masked": stored_key_masked(conn)}
    finally:
        if own:
            conn.close()


_CREDIT_CACHE: dict = {"ts": 0.0, "data": None, "key_hash": ""}


def credit_snapshot(conn: sqlite3.Connection | None = None, ttl: float = 90.0,
                    force: bool = False) -> dict | None:
    """查蝉妈妈账户剩余积分（权限接口不计费，可安全调用）。

    90 秒内复用同一结果，避免每次点「生成内容」都额外打一次接口；
    force=True（本轮开始记账 / 低余额拦截）时强制刷新。
    返回 {"score", "decimal", "total"} 或 None（查不到就不阻断主流程）。
    """
    now = time.time()
    try:
        from app.chanmama.permissions import key_hash
        digest = key_hash(resolve_key(conn)[0]) if conn is not None else ""
    except Exception:
        digest = ""
    if (not force and _CREDIT_CACHE["data"] is not None
            and _CREDIT_CACHE.get("key_hash") == digest
            and now - _CREDIT_CACHE["ts"] < ttl):
        return _CREDIT_CACHE["data"]
    try:
        info = permission_check(conn)
    except Exception:
        return None
    if not info.get("ok"):
        return None
    data = {
        "score": info.get("remaining_score"),
        "decimal": info.get("remaining_decimal"),
        "total": info.get("remaining_total"),
    }
    _CREDIT_CACHE.update(ts=now, data=data, key_hash=digest)
    return data


def _normalize_high_commission_rate(value):
    """仅解析明确的比例字段；无单位 1 解释为 1%，0 保留为 0%。"""
    if value is None or isinstance(value, bool):
        return None
    text = str(value).strip().replace("％", "%")
    if not text:
        return None
    marked = "%" in text
    text = text.replace("%", "").strip()
    try:
        number = float(text)
    except (TypeError, ValueError):
        return None
    if marked:
        return number if 0 <= number <= 100 else None
    if number == 0:
        return 0.0
    if 0 < number < 1:
        return number * 100
    return number if 1 <= number <= 100 else None


def _search_evidence(raw):
    from app.workflow.products import _percent_value

    keys = ("关联带货达人数", "关联的带货达人数")
    values = {key: raw[key] for key in keys if key in raw}
    counts = {key: int(str(value).strip()) for key, value in values.items()
              if str(value).strip().isdigit() and int(str(value).strip()) > 0}
    conflict = len(set(counts.values())) > 1
    count = None if conflict else next(iter(counts.values()), None)
    official = raw.get("_official_rank", False)
    cx = _percent_value(raw.get("蝉选佣金比例"))
    public_key = next((k for k in ("商品公开佣金率", "公开佣金率", "公开佣金比例", "佣金比例")
                       if _percent_value(raw.get(k)) is not None), "")
    public = _percent_value(raw.get(public_key)) if public_key else None
    return (cx, public, public_key, "independent" if official else ("returned" if cx else "not_returned"),
            count, {"raw": values, "sources": {k: "chanmama_api:" + k for k in values},
                    "status": "unverified" if conflict else ("returned" if count else "not_returned")})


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


def _raw_to_candidate(raw: dict, day_type: int, fetched_at: str,
                      window: str, brand: str) -> dict:
    """把一条已通过硬清洗的原始报文映射为统一候选字典。

    Plan A 池与 Plan B 弹性池走同一段映射，避免两边字段口径漂移。
    """
    cat = raw.get("分类信息") or {}
    tags = [str(x).strip() for x in (raw.get("商品属性标签") or []) if str(x).strip()]
    public = str(raw.get("商品公开佣金") or "").strip()
    cx, public_ratio, public_key, search_status, count, count_evidence = _search_evidence(raw)
    cmm_rate = f"{cx:g}%" if cx else ""
    source_note = (str(raw.get("_commission_source_note") or "") if raw.get("_commission_source") == "相似高佣" and not cx
                   else "蝉选佣金比例" if cx else "")
    public_amt = _amount(public)
    jx_status = raw.get("jx_status")
    is_jx_high = str(jx_status).strip() == "2" if jx_status is not None else None
    # 详情/关联响应优先于搜索字段；元数据记录实际采用来源。
    activity_raw = raw.get("activity_cos_ratio_trans")
    jx_raw = raw.get("jx_cos_ratio")
    activity_source = "chanmama_api:activity_cos_ratio_trans" if activity_raw is not None else (
        "chanmama_api:jx_cos_ratio" if jx_raw is not None else "none"
    )
    activity_rate = _normalize_high_commission_rate(
        activity_raw if activity_raw is not None else jx_raw
    )
    if activity_rate is None:
        activity_source = "none"
    public_rate = f"{public_ratio:g}%" if public_ratio is not None else ""
    promotion_id = str(raw.get("promotion_id") or raw.get("商品 ID") or "").strip()
    product_id = str(raw.get("product_id") or "").strip()
    product_id_source = "chanmama_api" if product_id else "none"
    if not product_id:
        product_id = _product_id_from_url(raw.get("抖音商品地址"), raw.get("product_link"), raw.get("detail_url"))
        product_id_source = "url_query:id" if product_id else "none"
    detail_url = next((str(raw.get(k)).strip() for k in ("detail_url", "商品详情链接", "商品详情页", "抖音商品地址", "product_link")
                       if isinstance(raw.get(k), str) and raw.get(k).strip().startswith(("http://", "https://"))), "")
    return {
        "title": str(raw.get("商品的标题") or "").strip(),
        "brand": str(raw.get("所属品牌名称") or "").strip() or brand,
        "price": "",  # 接口未返回到手价，严禁推断
        "price_status": PRICE_GUIDANCE,
        "commission_rate": cmm_rate,
        "commission_rate_status": source_note or "待核实：无可用佣金率",
        "chanxuan_commission_rate": cmm_rate,
        "search_commission_status": search_status,
        "jx_cos_ratio": raw.get("jx_cos_ratio"),
        "activity_cos_ratio_trans": raw.get("activity_cos_ratio_trans"),
        "public_commission_rate": public_rate,
        "public_commission_amount": public_amt,
        "jx_status": jx_status,
        "is_chanxuan_high_commission": is_jx_high,
        "activity_commission_rate": activity_rate,
        "activity_commission_source": activity_source,
        "open_commission": public_amt,
        "open_commission_unit": "元" if public_amt else "",
        "cmm_commission": cmm_rate,
        "sales_trend": (
            f"近{day_type}天销售额区间 {raw.get('周期内销售额', '暂无')}；"
            f"销量区间 {raw.get('周期内销量', '暂无')}（区间近似值，带+为截断上限）"
        ),
        "selling_points": tags[:4],
        "category": str(cat.get("三级分类") or cat.get("二级分类") or raw.get("商品分类") or ""),
        "category_path": "-".join(str(cat[k]) for k in ("一级分类", "二级分类", "三级分类") if cat.get(k)),
        "category_id": str(raw.get("category_id") or raw.get("类目ID") or cat.get("category_id") or ""),
        "promotion_id": promotion_id,
        "product_id": product_id,
        "shop_name": str(raw.get("所属店铺名称") or ""),
        "shop_score": raw.get("店铺的体验评分"),
        "good_rate": raw.get("好评率"),
        "filing_no": str(raw.get("备案号（仅美妆）") or raw.get("备案号") or "").strip(),
        "coupon_activity": str(raw.get("优惠券") or raw.get("活动机制") or "").strip(),
        "period_sales_amount": raw.get("周期内销售额"),
        "period_sales_volume": raw.get("周期内销量"),
        "stat_period": {1: "day", 7: "week", 30: "month"}.get(day_type, ""),
        "sales_amount_7d": str(raw.get("周期内销售额") or "暂无") if day_type == 7 else "",
        "sales_volume_7d": str(raw.get("周期内销量") or "暂无") if day_type == 7 else "",
        "author_count_7d": count if day_type == 7 else None,
        "author_count_evidence": count_evidence,
        "video_count_7d": raw.get("关联带货视频数"),
        "live_count_7d": raw.get("关联带货直播数"),
        "author_channel_sales_7d": str(raw.get("周期内的视频销售额") or "暂无"),
        "channel": "未标注（达人号口径需人工核对）",
        "main_efficacy": "、".join(tags),
        "main_image": pick_product_image(raw),
        "product_link": str(raw.get("抖音商品地址") or ""),
        "data_source": "蝉妈妈官方 API 实时响应",
        "is_live": True,
        "snapshot_at": fetched_at,
        "stat_window": window,
        "source_note": "实时模式本次真实拉取；到手价未由接口返回，显示待核对。",
        "field_meta": {
            "promotion_id": {"value": promotion_id or None, "status": "returned" if promotion_id else "not_returned",
                             "source": "chanmama_api" if promotion_id else "none"},
            "product_id": {"value": product_id or None, "status": "returned" if product_id else "not_returned",
                           "source": product_id_source},
            "price": {"value": None, "status": "not_returned", "source": "none"},
            "commission_rate": {"value": cmm_rate or None,
                                 "status": "returned" if cmm_rate else "not_returned",
                                 "source": "chanmama_api" if cmm_rate else "none"},
            "filing_no": {"value": (raw.get("备案号（仅美妆）") or raw.get("备案号")) or None,
                          "status": "returned" if (raw.get("备案号（仅美妆）") or raw.get("备案号")) else "not_returned",
                          "source": "chanmama_api" if (raw.get("备案号（仅美妆）") or raw.get("备案号")) else "none"},
            "public_commission_rate": {"value": public_rate or None, "status": "returned" if public_rate else "not_returned",
                                       "source": "chanmama_api:" + public_key if public_key else "none"},
            "author_count_7d": {"value": count if day_type == 7 else None,
                               "status": count_evidence["status"] if day_type == 7 else "not_returned",
                               "source": "chanmama_api" if count_evidence["raw"] else "none"},
            "actual_price": {"value": None, "status": "not_returned", "source": "none"},
            "jx_status": {"value": jx_status, "status": "returned" if jx_status is not None else "not_returned", "source": "chanmama_api" if jx_status is not None else "none"},
            "activity_commission_rate": {"value": activity_rate, "status": "returned" if activity_rate is not None else ("unverified" if (activity_raw is not None or jx_raw is not None) else "not_returned"), "source": activity_source},
            **{
                key: {"value": None if raw.get(raw_key) in (None, "") else raw.get(raw_key),
                      "status": "not_returned" if raw.get(raw_key) in (None, "") else "returned",
                      "source": "none" if raw.get(raw_key) in (None, "") else "chanmama_api"}
                for key, raw_key in {
                    "daily_price": "日常价", "coupon_activity": "优惠券", "total_stock": "总库存",
                    "high_commission_expiry": "高佣活动到期时间", "high_commission_days_remaining": "高佣活动剩余天数",
                    "rank": "榜单排名",
                    "single_product_audience": "单品成交画像", "shop_score": "店铺的体验评分",
                    "product_score": "商品体验分", "merchant_score": "商家体验分", "logistics_score": "物流体验分",
                }.items()
            },
        },
        "detail_url": detail_url,
    }


DETAIL_SINGLE_ATTEMPT_APIS = frozenset({
    "product_basic_info", "product_order_profile", "product_key_metrics_live_video_author_sales_data_period_total",
    "product_related_commerce_author_list", "product_top_selling_product_rank_period",
})


class ChanmamaClient:
    """实时接口客户端：配置检查 + 缓存 + 节流 + 重试。

    fetch_fn：测试注入点，签名 (base_url, api_key, params) -> list[dict]
    （返回候选商品原始字典列表）。正式实现用 _fetch_live。
    """

    def __init__(self, conn: sqlite3.Connection | None = None, fetch_fn=None):
        self._conn = conn
        self._fetch_fn = fetch_fn

    def _get_conn(self) -> sqlite3.Connection:
        return self._conn or connect()

    def get_candidates(self, *, category: str, sales_period: str,
                       price_range: str, efficacy: str, brand: str,
                       force_refresh: bool = False, rank: str = "",
                       period: str = "", allow_stale: bool = False,
                       reuse_cache: bool = False,
                       precise: str = "", price_defaulted: bool = False,
                       relaxed_gate: bool = False,
                       category_id_override: str = "",
                       cache_suffix: str = "", promotion_window: str = "", selection_v2: bool = False) -> ChanmamaResult:
        # 未提价格 → 按类目默认档（彩妆 39-199 / 护肤 59-299）或后台“不限”。
        # 缓存 key 用“用户原文价格”（或该类目默认档），保证历史缓存仍能精确命中；
        # 请求参数用归一化后的价格。
        _c0 = self._conn
        _own0 = _c0 is None
        if _own0:
            _c0 = connect()
        try:
            eff_price, price_basis = effective_price(_c0, category, price_range)
            if not str(price_range or "").strip() and price_default_mode(_c0) != "none":
                key_price = default_price(category)
            else:
                key_price = str(price_range or "").strip()
        finally:
            if _own0:
                _c0.close()
        if price_defaulted and eff_price:
            price_basis = f"未提价格，按{default_price_label(category)}默认档（可改）"
        if selection_v2:
            eff_price, key_price, price_basis = "", "", ""
            cache_suffix = "selection_v2"
        key = cache_key(category, sales_period, key_price, efficacy, brand,
                        rank, period, precise)
        if cache_suffix:
            # Plan C 扩类目重拉与 Plan A 同一价格带，但口径不同，必须隔离缓存。
            key = cache_key(key, "", "", "", "", cache_suffix)
        flex_key = "flex_" + key
        rank_note = product_query_options(rank, period)["note"]
        if rank == "video":
            rank_note += "；若当前权限不含官方视频商品榜，则使用上述自定义搜索口径"
        static_extra = []
        if price_basis:
            static_extra.append(price_basis)
        if precise:
            static_extra.append(f"细分品类：{precise}")
        rank_note += ("｜" + "｜".join(static_extra)) if static_extra else ""
        # 单飞锁包住整个读配置→读缓存→调接口→写缓存过程：
        # 同 key 并发只发一次真实请求，且共享连接不会被并发使用。
        with _lock_for(key):
            conn = self._get_conn()
            own = self._conn is None
            try:
                if allow_stale or reuse_cache:
                    # 回放 / 复用缓存：不读 Key、不联网、不扣积分，只用历史缓存。
                    # 复用缓存（后台勾选）语义更严：哪怕过期也只读上次落盘的数据，
                    # 没有缓存就明确报错，绝不悄悄转成实时请求去花钱。
                    if selection_v2:
                        exact = _read_cache(conn, key)
                        return ChanmamaResult(
                            products=parse_candidates(json.dumps(exact["payload"], ensure_ascii=False), brand) if exact else [],
                            flex_products=_flex_from_cache(conn, flex_key, brand),
                            source="chanmama_reuse" if reuse_cache else "chanmama_replay", from_cache=True,
                            fetched_at=exact["fetched_at"] if exact else 0.0,
                            note="本地同条件缓存（0 积分）；更宽缓存由 Plan C 分级读取。",
                        )
                    cached = read_product_pool(conn, key)
                    if not cached["payload"]:
                        raise LocalPoolEmptyError(
                            "本地没有可回放的缓存，也没有可复用的落盘数据。"
                            "可改用「测试样例模式」，或由人工确认后使用实时模式取数（会消耗积分）。"
                        )
                    products = parse_candidates(json.dumps(cached["payload"], ensure_ascii=False), brand)
                    for product in products:
                        product.is_live = False
                        product.source_note = "本地商品池的历史快照，非实时；价格未返回时请在详情页核对。"
                    return ChanmamaResult(
                        products=products,
                        source="chanmama_reuse" if reuse_cache else "chanmama_replay",
                        from_cache=True,
                        fetched_at=cached["fetched_at"],
                        note=_pool_note(cached, reuse_cache, rank_note),
                    )
                cfg = _live_config(conn)
                ttl_min = cache_ttl_minutes(conn)
                from app.chanmama import permissions as perm
                from app.chanmama.rankings import PRODUCT_LONG_PERIODS

                api_key = cfg["api_key"]
                snapshot = perm.current_snapshot(
                    conn, api_key, allow_live=(self._fetch_fn is None and (
                        rank == "sales" or perm.has_cached_snapshot(conn, api_key))))
                if self._fetch_fn is None and rank == "sales" and perm.allowed(snapshot, perm.OFFICIAL_PRODUCT_RANK):
                    return self._official_product_page(
                        conn, cfg, snapshot, category, category_id_override, precise, period,
                        promotion_window, ttl_min, force_refresh)
                if rank == "sales" and period in PRODUCT_LONG_PERIODS:
                    raise ChanmamaError("该周期需要官方商品热销榜权限，不能用短周期商品库数据替代")
                min_interval = float(
                    _setting(conn, "chanmama_min_interval_s", str(DEFAULT_MIN_INTERVAL_S))
                )
                max_retries = int(
                    _setting(conn, "chanmama_max_retries", str(DEFAULT_MAX_RETRIES))
                )
                timeout_s = float(
                    _setting(conn, "chanmama_timeout_s", str(DEFAULT_TIMEOUT_S))
                )
                cached = _read_cache(conn, key)
                if cached and cached["fresh"] and not force_refresh:
                    return ChanmamaResult(
                        products=parse_candidates(
                            json.dumps(cached["payload"], ensure_ascii=False), brand
                        ),
                        flex_products=_flex_from_cache(conn, flex_key, brand),
                        source="chanmama_cache",
                        from_cache=True,
                        fetched_at=cached["fetched_at"],
                        note=f"蝉妈妈实时数据（缓存，{int((cached['expires_at'] - time.time()) // 60)} 分钟后过期）｜{rank_note}",
                    )
                # 节流：距上次真实请求不足最小间隔且有缓存（哪怕过期）→ 先返回缓存
                last = conn.execute(
                    "SELECT created_at FROM chanmama_calls WHERE status IN ('ok', 'error')"
                    " ORDER BY id DESC LIMIT 1"
                ).fetchone()
                if last and not force_refresh:
                    # created_at 由 SQLite 以 UTC 存（datetime('now')），
                    # 必须按 UTC 解析，不能用 mktime（本地时区会算错间隔）
                    last_ts = calendar.timegm(
                        time.strptime(last["created_at"], "%Y-%m-%d %H:%M:%S")
                    )
                    gap = time.time() - last_ts
                    if gap < min_interval and cached:
                        return ChanmamaResult(
                            products=parse_candidates(
                                json.dumps(cached["payload"], ensure_ascii=False), brand
                            ),
                            flex_products=_flex_from_cache(conn, flex_key, brand),
                            source="chanmama_cache",
                            from_cache=True,
                            fetched_at=cached["fetched_at"],
                            note=f"蝉妈妈实时数据（节流中，距上次请求 {gap:.1f} 秒，返回缓存）｜{rank_note}",
                        )
                    if gap < min_interval:
                        time.sleep(min_interval - gap)
                fetch_params = {
                    "selection_v2": selection_v2,
                    "category": category,
                    "sales_period": sales_period,
                    "price_range": eff_price,
                    "efficacy": efficacy,
                    "brand": brand,
                    "rank": rank,
                    "period": period,
                    "precise": precise,
                    "relaxed_gate": relaxed_gate,
                    "category_id_override": category_id_override,
                }
                products = self._fetch_with_retry(
                    conn, cfg, max_retries, timeout_s, fetch_params,
                )
                # 空结果严禁写缓存：一次筛选过窄/限流导致的 0 条会被缓存 60 分钟，
                # 后续重试全部命中空缓存，形成「怎么重试都失败」的死循环。
                flex_products = parse_candidates(
                    json.dumps(fetch_params.get("_flex_candidates") or [], ensure_ascii=False),
                    brand,
                )
                if products:
                    _write_cache(conn, key, products, ttl_min)
                else:
                    conn.execute("DELETE FROM chanmama_cache WHERE cache_key = ?", (key,))
                    conn.commit()
                # Plan B 弹性池独立落盘；实时精确键取数仍分别读取。
                if flex_products:
                    _write_cache(conn, flex_key, flex_products, ttl_min)
                else:
                    conn.execute("DELETE FROM chanmama_cache WHERE cache_key = ?", (flex_key,))
                    conn.commit()
                live_extra = [x for x in (fetch_params.get("precise_note"),
                                          fetch_params.get("category_fallback_reason")) if x]
                stats = fetch_params.get("candidate_filter_stats") or {}
                if stats:
                    live_extra.append(
                        f"客户端硬清洗：原始 {stats.get('raw_count', 0)} 条 → 达标 {stats.get('qualified_count', 0)} 条"
                        f"（佣金剔除 {stats.get('rejected', {}).get('commission', 0)}，"
                        f"销量剔除 {stats.get('rejected', {}).get('sales', 0)}，"
                        f"无视频出单剔除 {stats.get('rejected', {}).get('video', 0)}）"
                    )
                if flex_products:
                    live_extra.append(f"Plan B 弹性池 {len(flex_products)} 条（同次取数，0 积分复用）")
                live_note = "｜".join(live_extra)
                return ChanmamaResult(
                    products=products,
                    flex_products=flex_products,
                    source="chanmama",
                    from_cache=False,
                    fetched_at=time.time(),
                    note=("蝉妈妈实时数据（刚同步）｜" + rank_note
                          + (("｜" + live_note) if live_note else "")),
                )
            finally:
                if own:
                    conn.close()

    def _official_product_page(self, conn, cfg, snapshot, category, category_id_override,
                               precise, period, promotion_window, ttl_min, force_refresh):
        from app.chanmama.permissions import OFFICIAL_PRODUCT_RANK, permits
        from app.chanmama.rankings import official_product_query
        from app.chanmama.product_details import response_data

        now = datetime.now(timezone(timedelta(hours=8)))
        profile = get_profile()
        leaf = profile.subcategory_ids.get(precise, "")
        cid = category_id_override or leaf or profile.category_ids.get(category) or category
        level = 3 if leaf or (category_id_override and category_id_override != BEAUTY_ROOT_ID) else (
            1 if str(cid) == BEAUTY_ROOT_ID else 2)
        try:
            query, start, end = official_product_query(period, now.date(), category_id=cid,
                                                       promotion_window=promotion_window)
        except ValueError as exc:
            raise ChanmamaError(str(exc)) from exc
        if not permits(snapshot, OFFICIAL_PRODUCT_RANK, days=(end - start).days + 1, category_level=level):
            raise ChanmamaError("官方商品热销榜周期或类目超过当前 Key 的权限范围")
        key = "rank_pool_" + hashlib.sha256(json.dumps(query, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        label = f"官方商品热销榜｜{start} 至 {end}（按销量排序）"
        with _lock_for(key):
            cached = _read_cache(conn, key)
            hit = bool(cached and cached['fresh'] and not force_refresh)
            if hit:
                products = parse_candidates(json.dumps(cached['payload'], ensure_ascii=False))
            else:
                data = response_data(self._post(cfg, OFFICIAL_PRODUCT_RANK, query, DEFAULT_TIMEOUT_S, conn))
                rows = data.get("list") if data else None
                if not isinstance(rows, list):
                    raise ChanmamaError("官方商品热销榜未返回榜单列表")
                window = f"官方榜单 {start} 至 {end}"
                days = (end - start).days + 1
                normalized = []
                for index, raw in enumerate(rows[:50], 1):
                    if not isinstance(raw, dict):
                        continue
                    raw = dict(raw)
                    raw.setdefault("商品的标题", raw.get("商品标题") or raw.get("title") or raw.get("商品名称"))
                    if not clean(raw.get("商品的标题")):
                        continue
                    row = _raw_to_candidate(dict(raw, _official_rank=True), days, now.isoformat(), window, "")
                    row.update(rank=raw.get("榜单排名") or index, source_note=label, stat_period=period or "week")
                    if days != 7:
                        for name in ("sales_amount_7d", "sales_volume_7d", "author_count_7d", "video_count_7d",
                                     "live_count_7d", "author_channel_sales_7d"):
                            row[name] = None
                            row["field_meta"].pop(name, None)
                    normalized.append(row)
                products = parse_candidates(json.dumps(normalized, ensure_ascii=False)) if normalized else []
                if products:
                    _write_cache(conn, key, products, ttl_min)
            return ChanmamaResult(products=products, source="chanmama_cache" if hit else "chanmama",
                                  from_cache=hit, fetched_at=cached["fetched_at"] if hit else time.time(),
                                  note=label + ("｜复用整页本地商品池" if hit else "｜整页归一化入池"))

    def _fetch_with_retry(self, conn, cfg, max_retries, timeout_s, params):
        last_err: Exception | None = None
        for attempt in range(max_retries + 1):
            t0 = time.perf_counter()
            try:
                if self._fetch_fn is not None:
                    raw = self._fetch_fn(cfg["base_url"], cfg["api_key"], params)
                else:
                    raw = self._fetch_live(cfg, params, timeout_s, conn)
                products = parse_candidates(json.dumps(raw, ensure_ascii=False),
                                            params["brand"])
                _log_call(conn, cfg["base_url"], "ok",
                          int((time.perf_counter() - t0) * 1000))
                return products
            except RetryableError as exc:
                last_err = exc
                if not getattr(exc, "_observability_logged", False):
                    _log_call(conn, cfg["base_url"], "error",
                              int((time.perf_counter() - t0) * 1000), str(exc))
                if attempt < max_retries:
                    time.sleep(2 ** attempt)
                    continue
                raise
            except NotConfiguredError:
                raise
            except Exception as exc:
                if not getattr(exc, "_observability_logged", False):
                    _log_call(conn, cfg["base_url"], "error",
                              int((time.perf_counter() - t0) * 1000), str(exc))
                raise ChanmamaError(f"蝉妈妈接口调用失败：{exc}") from exc
        raise ChanmamaError(f"蝉妈妈接口调用失败（已重试 {max_retries} 次）：{last_err}")

    # ---------------- 蝉妈妈官方 API 真实实现 ----------------
    def _post(self, cfg: dict, api: str, query: dict, timeout_s: float,
              conn: sqlite3.Connection | None = None) -> dict:
        """POST /v1/cmm/api/execute；仅网络错/5xx/429 可重试。

        成功响应若带 remaining_ai_score_decimal，解析后写入积分台账，
        「本轮实耗」= 相邻两次余额之差，不靠估算。
        """
        started = time.perf_counter()
        duration_ms = lambda: int((time.perf_counter() - started) * 1000)
        try:
            query = validate_query(api, query)
        except SchemaViolationError as exc:
            message = str(exc)
            _log_api_failure(conn, api, query, {"schema_error": message},
                             None, duration_ms(), message)
            raise _mark_logged(ChanmamaError(message)) from exc
        budget = current_budget()
        if budget is not None:
            try:
                budget.check_before_call(api, pages=1)
            except BudgetExceeded as exc:
                message = str(exc)
                _log_api_failure(conn, api, query, {"budget_exceeded": message},
                                 None, duration_ms(), message)
                raise _mark_logged(ChanmamaError(message)) from exc
        try:
            resp = _request_with_retry(
                httpx.post, cfg["base_url"] + EXECUTE_PATH,
                max_retries=0 if (api in DETAIL_SINGLE_ATTEMPT_APIS or cfg.get("single_attempt")) else DEFAULT_MAX_RETRIES,
                json={"api": api, "query": query},
                headers={
                    "Content-Type": "application/json; charset=utf-8",
                    "Authorization": "Bearer " + normalize_api_key(cfg["api_key"]),
                },
                timeout=timeout_s,
                trust_env=False,  # 国内网关直连，避免 Clash/VPN 系统代理造成 SSL 断连
            )
        except (httpx.TimeoutException, httpx.NetworkError, httpx.RemoteProtocolError) as exc:
            message = f"网络错误：{exc}"
            _log_api_failure(conn, api, query,
                             {"exception": str(exc), "type": type(exc).__name__},
                             None, duration_ms(), message)
            raise _mark_logged(RetryableError(message)) from exc
        if resp.status_code == 429 or resp.status_code >= 500:
            message = f"网关 HTTP {resp.status_code}"
            _log_api_failure(conn, api, query, {"body": resp.text},
                             resp.status_code, duration_ms(), message)
            raise _mark_logged(RetryableError(message))
        try:
            result = resp.json()
        except ValueError as exc:
            message = f"网关 HTTP {resp.status_code}（非 JSON 响应）"
            _log_api_failure(conn, api, query, {"body": resp.text},
                             resp.status_code, duration_ms(), message)
            raise _mark_logged(ChanmamaError(message)) from exc
        if result.get("code") != 0:
            msg = str(result.get("msg") or "未知错误")
            if "积分" in msg or "余额" in msg:
                bal = credit_snapshot()
                bal_txt = (
                    f"（当前余额约 {bal['total']} 分）"
                    if bal and bal.get("total") is not None else ""
                )
                message = (
                    f"蝉妈妈账户积分不足{bal_txt}：{msg}。"
                    "本轮无法继续实时取数。可选：①后台充值/升级会员后重试；"
                    "②临时把「数据源」切回「测试样例模式」先跑通全流程；"
                    "③降低单轮取数量（视频样本默认 3 条、只对前 2 条拉详情）再试。"
                )
                error_type = ChanmamaError
            elif "权限" in msg:
                message = (
                    f"蝉妈妈接口权限不足：{msg}。请确认该 API 模块已开通（后台「数据源」可做权限检查），"
                    "或把「数据源」切回「测试样例模式」。"
                )
                error_type = ChanmamaError
            else:
                message = f"蝉妈妈接口返回错误：{result.get('code')} {msg}"
                error_type = ChanmamaError
            _log_api_failure(conn, api, query, result, resp.status_code,
                             duration_ms(), message)
            err = error_type(message)
            # 保留原始网关 code，供精准子类目 -1 的 0 积分安全回退识别
            setattr(err, "api_code", result.get("code"))
            raise _mark_logged(err)
        credit_rec = _record_credit(conn, result, api)
        if budget is not None:
            delta = credit_rec.get("delta") if isinstance(credit_rec, dict) else None
            budget.charge(api, actual_delta=delta, pages=1)
        if api in DETAIL_SINGLE_ATTEMPT_APIS:
            observability.capture(api, {}, {"code": 0, "schema_summary_only": True})
        else:
            observability.capture(api, query, result)
            self._dump_raw(conn, api, query, result)
        return result

    def _dump_raw(self, conn: sqlite3.Connection | None, api: str,
                  query: dict, result: dict) -> None:
        """调试开关：settings.debug_dump_raw=1 时把原始响应落盘到 data/logs/raw/。

        用于核实接口真实字段名/单位（如佣金、价格），响应体不含任何密钥，
        请求 query 里的分页/筛选参数也一并保存供比对。失败不影响主流程。
        """
        try:
            if not conn or str(_setting(conn, "debug_dump_raw", "0")) != "1":
                return
            from app.config import settings as _cfg
            d = _cfg.export_dir
            d.mkdir(parents=True, exist_ok=True)
            ts = datetime.now(timezone(timedelta(hours=8))).strftime("%Y%m%d-%H%M%S")
            safe_api = re.sub(r"[^\w-]", "_", api)[:60]
            payload = {"api": api, "query": query, "response": result}
            (d / f"{ts}_{safe_api}.json").write_text(
                json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8"
            )
        except Exception:
            pass

    def _category_id(self, conn, cfg: dict, keyword: str, timeout_s: float) -> str:
        """名称→美妆安全品类 ID；缓存 7 天，黑名单/重名绝不盲用首项。"""
        profile = get_profile()
        primary = category_api_keyword(keyword)
        keywords = [primary] + [k for k in profile.keyword_fallbacks if k != primary]
        tried: list[str] = []
        for kw in keywords:
            cache_k = "chanmama_cat_" + hashlib.sha256(kw.encode()).hexdigest()[:12]
            row = conn.execute("SELECT value FROM settings WHERE key = ?", (cache_k,)).fetchone()
            if row:
                try:
                    obj = json.loads(row["value"])
                    cached_id = str(obj["id"])
                    if (cached_id not in get_profile().excluded_category_ids
                            and datetime.now(timezone.utc) - datetime.fromisoformat(obj["at"])
                            < timedelta(days=CATEGORY_CACHE_DAYS)):
                        return cached_id
                except Exception:
                    pass
            cid = self._resolve_category_candidate(conn, cfg, kw, timeout_s)
            if cid:
                conn.execute(
                    "INSERT INTO settings (key, value) VALUES (?, ?)"
                    " ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (cache_k, json.dumps({"id": cid, "at": datetime.now(timezone.utc).isoformat()})),
                )
                conn.commit()
                return cid
            tried.append(kw)
        raise ChanmamaError(
            f"未查到可用品类 ID（已尝试：{'、'.join(tried)}）；"
            "请检查蝉妈妈账号类目权限或联系管理员核对类目名称"
        )

    def _resolve_category_candidate(self, conn, cfg: dict, keyword: str,
                                    timeout_s: float) -> str:
        """查询一次类目并返回安全 ID；重名/黑名单统一退回已知美妆大类。"""
        res = self._post(cfg, "product_category_search", {"keyword": keyword},
                         timeout_s, conn)
        data = res.get("data") or {}
        arr = data.get("data") or []
        candidate = str((arr[0].get("category_id") or "")) if arr else ""
        if candidate in get_profile().excluded_category_ids:
            return get_profile().keyword_ids.get(keyword, get_profile().category_ids[get_profile().default_category])
        return candidate or get_profile().keyword_ids.get(keyword, "")

    def _precise_category_id(self, conn, cfg: dict, word: str,
                             timeout_s: float) -> str:
        """细分品类 → 精确品类 ID（0 积分，接口本身不计费）。

        命中就返回 ID；没命中返回空串，由调用方回退大类白名单。
        网络/权限异常继续往上抛：那是全局问题，换关键词也没用。
        跨类重名不请求无层级信息的类目接口，直接使用美妆安全 ID。
        """
        word = str(word or "").strip()
        if word in get_profile().ambiguous_terms:
            match = detect_precise(word)
            return get_profile().category_ids[match.big if match else get_profile().default_category]
        for kw in search_terms(word):
            cache_k = "chanmama_catp_" + hashlib.sha256(kw.encode()).hexdigest()[:12]
            row = conn.execute("SELECT value FROM settings WHERE key = ?", (cache_k,)).fetchone()
            if row:
                try:
                    obj = json.loads(row["value"])
                    cached_id = str(obj["id"])
                    if (cached_id not in get_profile().excluded_category_ids
                            and datetime.now(timezone.utc)
                            - datetime.fromisoformat(obj["at"]) < timedelta(days=CATEGORY_CACHE_DAYS)):
                        return cached_id
                except Exception:
                    pass
            try:
                res = self._post(cfg, "product_category_search", {"keyword": kw},
                                 timeout_s, conn)
            except (RetryableError, NotConfiguredError):
                raise
            except ChanmamaError:
                # 某个口语词不被品类接口接受时继续试下一个词，最后回退大类；
                # 不因为一个细分词把整轮取数打断。
                continue
            data = res.get("data") or {}
            arr = data.get("data") or []
            candidate = str((arr[0].get("category_id") or "")) if arr else ""
            match = detect_precise(word)
            safe_id = get_profile().category_ids[match.big if match else get_profile().default_category]
            cid = safe_id if candidate in get_profile().excluded_category_ids else candidate
            if cid:
                conn.execute(
                    "INSERT INTO settings (key, value) VALUES (?, ?)"
                    " ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (cache_k, json.dumps(
                        {"id": cid, "at": datetime.now(timezone.utc).isoformat()})),
                )
                conn.commit()
                return cid
        return ""

    def _fetch_live(self, cfg: dict, params: dict, timeout_s: float,
                    conn: sqlite3.Connection | None = None) -> list[dict]:
        """蝉妈妈实时选品：细分品类（0 积分）→ 商品库筛选 → 结构化归一化。"""
        conn = conn or self._get_conn()
        precise = str(params.get("precise") or "").strip()
        rank = str(params.get("rank") or "")
        video_first = is_video_first(rank)
        official_video = False
        if rank == "video":
            try:
                from app.chanmama.permissions import OFFICIAL_VIDEO_PRODUCT_RANK, capabilities
                official_video = OFFICIAL_VIDEO_PRODUCT_RANK in capabilities(conn, cfg.get("api_key", ""))
            except Exception:
                official_video = False

        # 细分品类优先用已实测的精准子类目 ID（不走无层级的类目搜索接口）；
        # 其他细分词仍走 0 积分的 product_category_search，查不到再回退一级白名单。
        sub_id = "" if official_video else get_profile().subcategory_ids.get(precise, "")
        precise_id = sub_id or (self._precise_category_id(conn, cfg, precise, timeout_s) if precise else "")
        category_override = str(params.get("category_id_override") or "").strip()
        if category_override:
            category_id = category_override
        elif precise_id:
            category_id = precise_id
        else:
            category_id = (get_profile().category_ids.get(str(params.get("category") or ""), "")
                           if get_profile().name == "beauty" and not official_video else "")
            if not category_id:
                category_id = self._category_id(conn, cfg, params.get("category"), timeout_s)

        price, price_note = effective_price(
            conn, str(params.get("category") or ""), params.get("price_range")
        )
        params["price_note"] = price_note
        period = str(params.get("sales_period") or "")
        # 榜单锁定的周期优先；没锁定时沿用旧的"近7日/近30日/昨日"规则
        rank_options = product_query_options(rank, str(params.get("period") or ""))
        day_type = int(rank_options["day_type"] if params.get("period")
                       else (1 if "昨" in period else (30 if "30" in period else 7)))
        from app.workflow.selection_plan import (
            HARD_MIN_COMMISSION as PLAN_C_MIN_COMMISSION,
            HARD_MIN_SALES as PLAN_C_MIN_SALES,
        )

        min_comm = _setting(conn, "chanmama_min_commission", "15").strip() or "15"
        try:
            min_sales = float(_setting(conn, "chanmama_min_sales_amount", "25000"))
        except (TypeError, ValueError):
            min_sales = 25000.0
        # Plan C 扩类目重拉：只在硬底线内清洗，佣金查参也降到 10-，
        # 否则 13.5% 这类「低于需求但可接受」的商品会被接口直接挡掉。
        relaxed = bool(params.get("relaxed_gate"))
        comm_query = str(PLAN_C_MIN_COMMISSION) if relaxed else min_comm
        comm_floor = PLAN_C_MIN_COMMISSION if relaxed else float(min_comm)
        sales_floor = PLAN_C_MIN_SALES if relaxed else min_sales

        api_name = ("product_top_selling_video_product_rank_period" if official_video
                    else "product_library_custom_search_product")
        fallback_id = BEAUTY_ROOT_ID if get_profile().name == "beauty" else get_profile().category_ids[get_profile().default_category]

        def _build_query(cid: str) -> dict:
            if official_video:
                tz8 = timezone(timedelta(hours=8))
                end_day = datetime.now(tz8) - timedelta(days=1)
                period_key = str(params.get("period") or "")
                if period_key == "day":
                    day_value = end_day.strftime("%Y-%m-%d")
                elif period_key == "month":
                    day_value = end_day.strftime("%Y%m")
                else:
                    start_day = end_day - timedelta(days=6)
                    day_value = start_day.strftime("%Y%m%d") + "-" + end_day.strftime("%Y%m%d")
                return {
                    "day_type": period_key or "week",
                    "day": day_value,
                    "category_id": cid,
                    "page": 1,
                }
            q = {
                "multi_category_id": cid,
                "day_type": day_type,
                "mulit_commission_rate": _normalize_interval(comm_query),
                "sort": rank_options["opts"]["sort"],
                "page": 1,
            }
            if params.get("selection_v2"):
                q.pop("mulit_commission_rate", None)
            elif price:
                q["price"] = price
            extra = {k: v for k, v in rank_options["opts"].items() if k != "sort"}
            if video_first:
                # 真凶 1：不传 most_volume=1，按近7天视频销售额倒序；
                # 「有直播+视频双驱动」的爆款不再被接口按单一销售方式硬剔除。
                q["sort"] = VIDEO_FIRST_SORT
                extra.pop("most_volume", None)
            q.update(extra)
            return q

        def _request(cid: str) -> dict:
            return self._post(cfg, api_name, _build_query(cid), timeout_s, conn)

        def _extract(res: dict) -> list:
            payload = res.get("data") or {}
            return ((((payload.get("data") or {}).get("list"))
                     if isinstance(payload.get("data"), dict) else None) or [])

        # 精准子类目遇 -1（网关未开通，0 积分）立即回退大类，绝不卡死。
        try:
            res = _request(category_id)
            raw_list = _extract(res)
        except ChanmamaError as exc:
            if params.get("selection_v2") and sub_id and _subcategory_rejected(exc):
                return []
            if not (sub_id and _subcategory_rejected(exc)):
                raise
            category_id = fallback_id
            precise_id = ""
            params["category_fallback_reason"] = (
                f"细分品类「{precise}」子类目 {sub_id} 被网关拒绝（-1，0 积分），"
                f"已自动回退美妆大类 {fallback_id}"
            )
            res = _request(category_id)
            raw_list = _extract(res)

        # 精准子类目返回空列表同样回退一次大类（同样不传 most_volume，按视频销售额排序）。
        if not raw_list and sub_id and not params.get("selection_v2"):
            category_id = fallback_id
            precise_id = ""
            params["category_fallback_reason"] = (
                f"细分品类「{precise}」子类目 {sub_id} 本次返回空列表，"
                f"已自动回退美妆大类 {fallback_id}"
            )
            res = _request(category_id)
            raw_list = _extract(res)

        if params.get("selection_v2"):
            params["category_id_used"] = category_id
            if raw_list:
                _dump_last_raw_search(raw_list, _build_query(category_id), conn)
            now = datetime.now(timezone(timedelta(hours=8)))
            window = f"近{day_type}天（T+1，统计窗口 {(now - timedelta(days=day_type)).date()} 至 {(now - timedelta(days=1)).date()}）"
            rows = [_raw_to_candidate(dict(raw, _official_rank=official_video), day_type, now.isoformat(),
                                      window, params.get("brand", "")) for raw in raw_list[:MAX_FLEX_CANDIDATES]
                    if isinstance(raw, dict) and clean(raw.get("商品的标题"))]
            params["_flex_candidates"] = rows[MAX_CANDIDATES:]
            return rows[:MAX_CANDIDATES]

        if not raw_list:
            raise ChanmamaError("蝉妈妈实时接口本次未返回商品（可能是权限或筛选过窄），不编造数据")

        params["category_id_used"] = category_id
        query = _build_query(category_id)

        # 花积分拿回的原始报文，清洗前先原子落盘（脱敏、不含 Key）。
        # 后续无论清洗是否归零，都能 0 积分离线核对真实字段名，杜绝盲猜。
        dump_path = _dump_last_raw_search(raw_list, query, conn)
        params["last_raw_dump_path"] = dump_path

        # 官方搜索存在佣金穿透：必须先把 page=1 全量结果清洗完，再截断。
        raw_count = len(raw_list)
        cleaned = []
        flex_raws: list[dict] = []
        rejected = {"commission": 0, "sales": 0, "video": 0}
        for raw in raw_list:
            # 佣金按 蝉选 → 相似高佣/最高可用佣金 → 公开佣金率 依次取值；
            # 缺「蝉选佣金比例」不再直接误杀（美妆爆款普遍无蝉选佣金）。
            cmm_rate, commission_source, source_note = _pick_commission(raw)
            if not cmm_rate:
                rejected["commission"] += 1
                continue
            try:
                rate_num = float(cmm_rate.rstrip("%"))
            except ValueError:
                rejected["commission"] += 1
                continue
            # 销售额区间下限：interval_lower 已兼容 w/万/k/千 与 ~/-/+ 区间。
            lower = interval_lower(raw.get("周期内销售额"))
            # 短视频带货优先的轻量保底：视频侧必须有真实出单。
            # 不要求“视频为主”，因此同时有直播/商品卡的高销爆款照样保留；
            # 只挡视频销售额/销量都是 0 的纯直播品。
            video_ok = not video_first or _has_video_orders(raw)
            # 硬底线（佣金 ≥10% / 周销售额 ≥1w / 视频有出单）以下直接淘汰；
            # 守住底线的低佣/低销品留在弹性池，供 Plan B 0 积分复用。
            if rate_num < PLAN_C_MIN_COMMISSION:
                rejected["commission"] += 1
                continue
            if lower is None or lower < PLAN_C_MIN_SALES:
                rejected["sales"] += 1
                continue
            if not video_ok:
                rejected["video"] += 1
                continue
            # 内部键：把实际采用的佣金来源带到字段映射，供看板/核实清单标注。
            raw["_adopted_commission"] = cmm_rate
            raw["_commission_source"] = commission_source
            raw["_commission_source_note"] = source_note
            flex_raws.append(raw)
            # 淘汰计数仍按 Plan A 需求门槛统计（保持诊断口径不变），
            # 但商品本身留在弹性池供 Plan B 0 积分复用。
            if rate_num < comm_floor:
                rejected["commission"] += 1
            elif lower < sales_floor:
                rejected["sales"] += 1
            else:
                cleaned.append(raw)
        params["candidate_filter_stats"] = {
            "raw_count": raw_count,
            "qualified_count": len(cleaned),
            "flex_count": len(flex_raws),
            "rejected": rejected,
            "min_commission": float(min_comm),
            "min_sales_amount": min_sales,
            "relaxed_gate": relaxed,
        }
        if not cleaned and not (flex_raws and not relaxed):
            # 接口已返回 N 件且已扣分，却全军覆没：这属于可诊断的业务错误，
            # 必须带出淘汰计数与第 1 条真实键名/值，避免再次盲目扣分重试。
            # 若有弹性池，Plan A 归零走 Plan B，不判失败。
            diagnostic = _zero_candidate_diagnostic(
                raw_list, rejected, float(min_comm), min_sales, dump_path)
            params["candidate_zero_diagnostic"] = diagnostic
            _log_call(
                conn, "product:clean_zero", "error", 0,
                json.dumps(diagnostic, ensure_ascii=False),
            )
            raise CandidateFilterError(
                "蝉妈妈清洗后 0 件：原始 {raw_count} 件全被淘汰，"
                "淘汰明细={rejected}；第1条原始键名={keys}；"
                "疑似佣金/销售额/销量/价格字段原值={suspects}；"
                "原始报文已落盘 {dump}".format(
                    raw_count=diagnostic["raw_count"],
                    rejected=json.dumps(rejected, ensure_ascii=False),
                    keys=json.dumps(diagnostic["first_product_keys"], ensure_ascii=False),
                    suspects=json.dumps(diagnostic["first_product_suspect_fields"],
                                        ensure_ascii=False, default=str),
                    dump=dump_path or "(未落盘)",
                ),
                diagnostic,
            )
        raw_list = cleaned

        if precise:
            kept = [r for r in raw_list if match_precise(r, precise)]
            # 弹性池同样受细分品类约束，Plan B 不能拿相邻品类凑数。
            flex_raws = [r for r in flex_raws if match_precise(r, precise)]
            if kept:
                raw_list = kept
                params["precise_note"] = (
                    f"细分品类：{precise}（"
                    + ("品类 ID 精确命中" if precise_id else "标题/类目过滤命中")
                    + "）"
                )
            else:
                params["precise_note"] = (
                    f"细分品类：{precise}（本次未命中，已回退"
                    f"{params.get('category')}大类；候选可能含相邻品类，请人工复核）"
                )

        fetched_at = datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M:%S 北京时间")
        end = (datetime.now(timezone(timedelta(hours=8))) - timedelta(days=1)).strftime("%Y-%m-%d")
        start = (datetime.now(timezone(timedelta(hours=8))) - timedelta(days=7)).strftime("%Y-%m-%d")
        window = f"近{day_type}天（T+1，统计窗口 {start} 至 {end}；区间近似值，带+为截断上限）"

        out = [_raw_to_candidate(raw, day_type, fetched_at, window, params.get("brand", ""))
               for raw in raw_list[:MAX_CANDIDATES]]
        # Plan B 弹性池：与首轮 50 条同源同次取数，0 积分复用。
        params["_flex_candidates"] = (
            [] if relaxed else [
                _raw_to_candidate(raw, day_type, fetched_at, window, params.get("brand", ""))
                for raw in flex_raws[:MAX_FLEX_CANDIDATES]
            ]
        )
        return out


def normalize_basic_info(fields: dict) -> dict:
    """One idempotent format for mapped details, older caches and pull snapshots."""
    out = dict(fields)
    if "filing_no" in out:
        out["filing_no"] = str(out["filing_no"] or "").strip()
    if "cmm_commission" in out:
        out["cmm_commission"] = _pct(out["cmm_commission"])
    if "open_commission" in out or "public_commission_amount" in out:
        amount = _amount(out.get("open_commission")) or _amount(out.get("public_commission_amount"))
        out.update(open_commission=amount, public_commission_amount=amount,
                   open_commission_unit="元" if amount else "")
    if "coupon_activity" in out:
        coupon = out["coupon_activity"]
        out["coupon_activity"] = (json.dumps(coupon, ensure_ascii=False) if coupon and isinstance(coupon, (dict, list))
                                  else str(coupon or "").strip())
    if isinstance(out.get("service_guarantees"), str):
        out["service_guarantees"] = [x.strip() for x in re.split(r"[、,，]", out["service_guarantees"]) if x.strip()]
    return out


def basic_info_cache_key(promotion_id: str) -> str:
    return "basic_" + str(promotion_id or "").strip()


def fetch_basic_info(promotion_id: str, conn: sqlite3.Connection,
                     client: ChanmamaClient | None = None,
                     post_fn=None, use_cache: bool = True,
                     allow_live: bool = True) -> dict:
    if not allow_live:
        return _fetch_basic_info(promotion_id, conn, client, post_fn, use_cache, False)
    with _lock_for(basic_info_cache_key(promotion_id)):
        return _fetch_basic_info(promotion_id, conn, client, post_fn, use_cache, True)


def _fetch_basic_info(promotion_id, conn, client, post_fn, use_cache, allow_live):
    """拉单个商品的基础信息（备案号/好评率/优惠券/主图/商品地址等）。

    这些字段不在 product_library_custom_search_product 的返回里，
    准入闸必须单独调本接口才能拿到真值。接口失败返回空 dict，
    调用方据此把“未核实”降级为提示而不是阻断。

    计费提示：本接口每次成功查询计 1 积分，因此结果写入
    chanmama_cache（键 basic_<promotion_id>，默认 6 小时），
    同一商品在缓存有效期内重复分析不再重复扣分。

    allow_live=False：勾选“复用本地缓存”或断点续跑时使用——只读缓存，
    缓存没有就返回空，绝不偷偷发真实请求去扣分。
    """
    pid = str(promotion_id or "").strip()
    if not pid:
        return {}
    key = basic_info_cache_key(pid)
    if use_cache:
        cached = _read_cache(conn, key)
        if cached and cached.get("fresh") and isinstance(cached.get("payload"), dict):
            out = normalize_basic_info(cached["payload"])
            out["_from_cache"] = True
            return out
    if not allow_live:
        return {}
    c = client or ChanmamaClient(conn)
    post = post_fn or c._post
    cfg = _live_config(conn)
    try:
        if post_fn is None:
            res = post(cfg, "product_basic_info", {"promotion_id": pid},
                       DEFAULT_TIMEOUT_S, conn)
        else:
            res = post(cfg, "product_basic_info", {"promotion_id": pid}, DEFAULT_TIMEOUT_S)
    except Exception as exc:
        logging.getLogger(__name__).warning("product_basic_info: %s", type(exc).__name__)
        return {}
    if isinstance(res, dict) and res.get("code") == 40400:
        return {"success": True, "message": "成功但没有匹配商品", "data": {}}
    from app.chanmama.product_details import basic_fields, basic_summary, response_data

    data = response_data(res)
    if not data:
        return {}
    info, other = (data.get(name) if isinstance(data.get(name), dict) else {}
                   for name in ("商品", "其他信息"))

    def _first_url(mapping: dict, keys) -> str:
        """字段名各版本不统一，按候选名逐个找，只认 http(s)。"""
        for k in keys:
            v = mapping.get(k)
            if isinstance(v, str) and v.strip().startswith(("http://", "https://")):
                return v.strip()
            if isinstance(v, (list, tuple)):
                for x in v:
                    if isinstance(x, str) and x.strip().startswith(("http://", "https://")):
                        return x.strip()
        return ""

    image = pick_product_image(info) or pick_product_image(data)
    link = _first_url(info, ("抖音商品地址", "商品链接", "商品地址", "详情页地址", "链接"))
    if not link:
        link = _first_url(data, ("抖音商品地址", "商品链接", "商品地址"))
    mapped = basic_fields(data)
    out = normalize_basic_info(mapped)
    out.update(main_image=image, product_link=link)
    native_id = next((str(row["product_id"]).strip() for row in (data, info, other)
                      if type(row.get("product_id")) in (str, int) and str(row["product_id"]).strip()), "")
    product_id = native_id or _product_id_from_url(link)
    if product_id:
        out["product_id"] = product_id
        out["field_meta"] = {"product_id": {"value": product_id, "status": "returned",
                                             "source": "chanmama_api:product_basic_info" if native_id else "url_query:id"}}
    if out.get("activity_cos_ratio_trans") is not None:
        out["activity_commission_rate"] = _normalize_high_commission_rate(out["activity_cos_ratio_trans"])
        out["activity_commission_source"] = "chanmama_api:activity_cos_ratio_trans"
    if out.get("jx_status") is not None:
        out["is_chanxuan_high_commission"] = str(out["jx_status"]).strip() == "2"
    out["_schema_summary"] = basic_summary(data, mapped)
    if use_cache:
        try:
            ttl_min = int(_setting(conn, "basic_info_cache_ttl_min", "360"))
        except (TypeError, ValueError):
            ttl_min = 360
        write_json_cache(conn, key, out, time.time(), ttl_min)
    return out


def sample_candidates(reference_brand: str = "") -> ChanmamaResult:
    """样例模式：真实接口快照候选表，明确标注非实时。"""
    products = parse_candidates(load_snapshot_candidates(), reference_brand)
    return ChanmamaResult(
        products=products,
        source="sample",
        from_cache=False,
        fetched_at=time.time(),
        note=SAMPLE_NOTE,
    )


def resolve_plan_c(inp, conn: sqlite3.Connection | None = None, *,
                   rank: str = "", period: str = "",
                   reuse_cache: bool = False, allow_live: bool = True,
                   client: ChanmamaClient | None = None) -> ChanmamaResult:
    """Read a wider historical pool; Plan C never sends a request."""
    c = client or ChanmamaClient(conn)
    db = conn or c._get_conn()
    try:
        cached = read_product_pool(db, separate_periods=True)
        products = parse_candidates(json.dumps(cached["payload"], ensure_ascii=False))
        return ChanmamaResult(products=products, source="plan_c_cache", from_cache=True,
                              fetched_at=cached["fetched_at"], note="Plan C 本地商品池（0 积分）")
    finally:
        if conn is None and c._conn is None:
            db.close()


def resolve_candidates(mode: str, inp, conn: sqlite3.Connection | None = None,
                       force_refresh: bool = False,
                       client: ChanmamaClient | None = None,
                       rank: str = "", period: str = "",
                       reuse_cache: bool = False) -> ChanmamaResult:
    """按数据源模式解析候选表（run.py 的统一入口）。

    sample：优先用表单传入的候选 JSON，空时用种子文件。
    chanmama：走实时客户端（缓存/节流/重试），未接通时抛错。
    replay：只读本地历史缓存回放（真实数据、非实时、不扣积分）。
    reuse_cache：仅 chanmama 模式生效；即使缓存过期也只读落盘数据，
                 没有缓存就报错，绝不发起真实请求（0 积分）。
    """
    if mode in ("chanmama", "replay"):
        replay = mode == "replay"
        reuse = bool(reuse_cache) and not replay
        c = client or ChanmamaClient(conn)
        profile = get_profile()
        if profile.name == "beauty":
            scope = selection_for(inp)
            category = scope.query_category
            # 多三级/跨分支请求一次取上级池，再本地取并集，不能选首词锁死范围。
            precise = ""
            if len(scope.leaves) == len(scope.keywords) == 1:
                match = detect_precise(scope.keywords[0])
                precise = "美甲" if scope.leaves == ("美甲",) else (match.word if match else scope.keywords[0])
        else:
            category = normalize_target_categories(inp.target_categories or inp.category)
            match = detect_precise(" ".join(str(getattr(inp, k, "") or "")
                                            for k in ("selection_criteria", "sub_category", "ranking_keyword")))
            precise = match.word if match else ""
            category = match.big if match else category
        # 未提价格：按类目分档（彩妆 39-199 / 护肤 59-299），两类别各用各的；
        # 后台设为“不限”时为空，请求里不传 price。默认值由 get_candidates
        # 按传入类目计算，这里只负责把“默认标记”还原成空价格。
        raw_price = "" if str(getattr(inp, "price_is_default", "") or "").strip() == "1" \
            else getattr(inp, "filter_price_range", "")

        return c.get_candidates(
            category=category, sales_period=inp.filter_sales_period, price_range=raw_price,
            efficacy=inp.filter_efficacy, brand="", force_refresh=force_refresh,
            rank=rank, period=period, allow_stale=replay, reuse_cache=reuse, precise=precise,
            price_defaulted=not str(raw_price or "").strip(),
            promotion_window=getattr(inp, "promotion_window", ""),
            selection_v2=getattr(inp, "query_scope", "") == "selection",
        )
    # sample 模式
    from app.workflow.products import parse_candidates as _parse

    cands = _parse(inp.candidate_json(), inp.reference_brand)
    if cands:
        return ChanmamaResult(
            products=cands, source="sample", from_cache=False,
            fetched_at=time.time(), note=SAMPLE_NOTE,
        )
    return sample_candidates(inp.reference_brand)
