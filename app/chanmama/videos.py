# -*- coding: utf-8 -*-
"""蝉妈妈爆款视频链路：独立带货视频榜 → 视频详情 → 可复用拍摄/文案/剪辑手法。

【正确业务逻辑，勿与旧版"以商品为锚找视频"混淆】
- 链 A（决定"拍什么"）：商品库按商品销售额/销量选出爆款商品。
- 链 B（决定"怎么拍"）：带货视频库按**单条视频带货额**独立选出爆款视频，
  拆解其钩子、情绪推进、产品切入、镜头节奏与剪辑手法。
- 汇合：把链 B 拆出的方法**应用到链 A 选出的商品**，生成脚本/拍摄/剪辑方案。
- 视频不用于证明"这个商品卖得好"，也不要求视频带的商品等于所选商品。
  视频里的品名、价格、功效、销量数值一律不得带入最终产出。
- 视频库无数据或接口失败，明确写"未获取"，按共性拆解，绝不编造。

资源约束：复用商品链路的 60 分钟缓存、单飞锁、5 秒节流、调用日志；视频单独 cache key。
详情接口按积分计费，默认只对前 2 条取脚本文案，失败不拖垮整轮。
"""
import calendar
import hashlib
import json
import re
import sqlite3
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from app.chanmama.rankings import video_query_options
from app.config import settings
from app.industry_profiles import get_profile
from app.workflow.inputs import normalize_category, normalize_target_categories

from app.chanmama.client import (
    DEFAULT_MAX_RETRIES,
    DEFAULT_MIN_INTERVAL_S,
    DEFAULT_TIMEOUT_S,
    DEFAULT_TTL_MIN,
    ChanmamaClient,
    _live_config,
    _lock_for,
    _log_call,
    _read_cache,
    _replay_note,
    _reuse_note,
    _setting,
    cache_ttl_minutes,
)

VIDEO_SEARCH_API = "video_commerce_video_library_custom_search_top_selling_video"
VIDEO_DETAIL_API = "video_detail_info"
_VIDEO_ID_KEYS = ("视频ID", "视频id", "视频Id", "aweme_id", "video_id", "item_id", "itemId")
_AUTHOR_NAME_KEYS = (
    "达人名称", "达人昵称", "博主昵称", "博主名称", "作者昵称",
    "作者名称", "昵称", "author_name", "authorName", "nickname",
)
MAX_VIDEOS = 3          # 默认值（可被 settings.chanmama_video_limit 覆盖）
DETAIL_TOP_N = 2        # 默认值（可被 settings.chanmama_video_detail_limit 覆盖）
HARD_MAX_VIDEOS = 6
HARD_MAX_DETAILS = 3


def video_sample_limit(conn: sqlite3.Connection) -> int:
    """单轮视频榜样本上限（默认 3，可用后台配置；硬封顶 6）。"""
    try:
        n = int(_setting(conn, "chanmama_video_limit", str(MAX_VIDEOS)))
    except (TypeError, ValueError):
        n = MAX_VIDEOS
    return max(1, min(HARD_MAX_VIDEOS, n))


def video_detail_limit(conn: sqlite3.Connection, is_golden: bool = False) -> int:
    """单轮 video_detail_info 上限（默认 2；后台 1/2/3）。

    黄金 3 秒台词榜本身已含首句台词，返回 0：绝不重复调详情接口。
    """
    if is_golden:
        return 0
    try:
        n = int(_setting(conn, "chanmama_video_detail_limit", str(DETAIL_TOP_N)))
    except (TypeError, ValueError):
        n = DETAIL_TOP_N
    return max(0, min(HARD_MAX_DETAILS, n))

# 商品榜与视频榜是两个独立榜单：商品榜按商品销售额/销量排序，视频榜按单条
# 视频的销售额/销量排序。本模块从视频榜独立取样本，用于"方法参考"，不是为
# 已选商品找"同款视频"，也不声称二者存在对应关系。
RANKING_CAVEAT = (
    "口径说明：商品榜与带货视频榜是两个独立榜单（前者按商品销售额，后者按单条视频带货额）。"
    "本轮先选出爆款商品（决定拍什么），再独立从带货视频榜按单条视频带货额取爆款视频"
    "（决定怎么拍）；只拆解视频的拍摄/文案/剪辑手法，应用到已选商品。"
    "视频所带商品与已选商品无对应关系，其品名、价格、功效与销量数值不得带入最终产出；"
    "未获取到视频则明确标注未获取，按共性拆解，不得编造。"
)
SAMPLE_NOTE = "测试样例视频数据（非实时，仅用于离线演练，禁止当作真实结果）"
UNAVAILABLE_NOTE = "本次未获取到蝉妈妈爆款视频数据（详见 note），方法拆解不得编造视频或指标"


@dataclass
class VideoBenchmarkResult:
    videos: list[dict] = field(default_factory=list)
    source: str = "sample"  # sample | chanmama | chanmama_cache | unavailable
    from_cache: bool = False
    note: str = SAMPLE_NOTE
    evidence: str = ""
    stat_window: str = ""
    method: str = ""  # 可复用手法线索（只含手法，不含视频里的商品事实）


def _text(value: object) -> str:
    return str(value or "").strip()


def _flatten_words(value: object) -> list[str]:
    """小蓝词/热词的鲁棒展开。

    官方响应里同一字段的形态不统一：可能是字符串列表、
    dict（如 {'看后搜': '微喇裤男款加绒'}）、dict 套 dict、
    甚至 list 里混 dict。直接 str() 会把 dict 原文透出到证据与看板
    （run12 出现 21 处 "{'看后搜': '...'}"），这里统一拍平成纯字符串。
    """
    out: list[str] = []
    if isinstance(value, dict):
        items = list(value.values())
    elif isinstance(value, list):
        items = value
    else:
        items = [value]
    for x in items:
        if isinstance(x, dict):
            for s in x.values():
                t = _text(s)
                if t:
                    out.append(t)
        else:
            t = _text(x)
            if t:
                out.append(t)
    return out


def video_search_keyword(inp) -> str:
    """视频榜检索词：取用户输入的**大类目**，不取已选商品的品名/品牌。

    这样链 B 才是独立视频榜；若取主推品名就退回"为商品找视频"的旧逻辑。
    """
    category = _text(getattr(inp, "category", ""))
    targets = _text(getattr(inp, "target_categories", ""))
    first = re.split(r"[,，、]", category)[0].strip() if category else ""
    first_target = re.split(r"[,，、]", targets)[0].strip() if targets else ""
    if not first and not first_target:
        return get_profile().video_default or get_profile().default_category
    preferred = get_profile().preferred_category
    if preferred and normalize_category(first or first_target) == preferred:
        return preferred
    return normalize_target_categories(targets or category)


def _cache_key(keyword: str, rank: str = "", period: str = "") -> str:
    # 不同榜单/周期必须分开缓存；空周期或 auto 统一归一到默认 week，避免写 week 读空串造成伪未命中
    norm_period = "week" if (not period or period == "auto") else period
    raw = "|".join([keyword, rank or "commerce", norm_period])
    return "vmethod_" + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _extract_video_rows(res: dict | None) -> list[dict]:
    """从 execute 响应提取视频列表：同时兼容真实网关中文键 `带货视频列表`/`视频列表` 与 `data.data.list`。"""
    if not isinstance(res, dict):
        return []
    payload = res.get("data")
    if isinstance(payload, list):
        return [x for x in payload if isinstance(x, dict)]
    if not isinstance(payload, dict):
        return []
    inner = payload.get("data") if isinstance(payload.get("data"), dict) else {}
    for container in (inner, payload):
        if not isinstance(container, dict):
            continue
        for key in ("带货视频列表", "视频列表", "热门视频列表", "榜单列表", "list", "items"):
            val = container.get(key)
            if isinstance(val, list):
                return [x for x in val if isinstance(x, dict)]
    return []


def _read_matching_video_cache(conn, keys, min_fetched_at=0.0, stat_window=""):
    if not keys:
        return None
    slots = ",".join("?" for _ in keys)
    rows = conn.execute(
        "SELECT payload_json, fetched_at, expires_at FROM chanmama_cache "
        f"WHERE cache_key IN ({slots}) AND fetched_at >= ? ORDER BY fetched_at DESC, cache_key",
        (*keys, min_fetched_at),
    )
    fallback_hit = None
    for row in rows:
        try:
            all_videos = filter_beauty_videos(json.loads(row["payload_json"]))
        except (ValueError, TypeError):
            continue
        if not all_videos:
            continue
        exact = True
        videos = all_videos
        if stat_window:
            # 优先精确匹配统计窗口；若商品榜自然周与视频滚动近7天差几天导致无交集，保留样本并标记 exact=False 说明口径。
            dates = re.findall(r"\d{4}-\d{2}-\d{2}", stat_window)
            if len(dates) == 2:
                matched = [v for v in all_videos if re.findall(r"\d{4}-\d{2}-\d{2}", str(v.get("stat_window") or "")) == dates]
                if matched:
                    videos = matched
                else:
                    exact = False
        hit = {"payload": videos, "fetched_at": float(row["fetched_at"]),
               "expires_at": float(row["expires_at"]), "exact": exact}
        if exact:
            return hit
        if fallback_hit is None:
            fallback_hit = hit
    return fallback_hit


def _no_video_cache():
    note = "复用本地缓存：无匹配本轮条件的有效视频样本（0 积分）；仅提供美妆短视频共性方法。"
    return VideoBenchmarkResult(source="unavailable", note=note,
                                evidence=format_evidence([], note), method=build_method_clues([]))


def _cached_video_result(cached, *, use_reuse, label):
    videos = cached["payload"]
    window = str(videos[0].get("stat_window") or "")
    detail = label + "；仅作方法参考"
    note = _reuse_note(cached, detail) if use_reuse else _replay_note(cached, detail)
    return VideoBenchmarkResult(videos=videos, source="chanmama_reuse" if use_reuse else "chanmama_replay",
                                from_cache=True, note=note, stat_window=window,
                                evidence=format_evidence(videos, note, window), method=build_method_clues(videos))


def _write_json_cache(conn: sqlite3.Connection, key: str, videos: list[dict],
                      ttl_min: int) -> None:
    now = time.time()
    payload = json.dumps(videos, ensure_ascii=False)
    conn.execute(
        "INSERT INTO chanmama_cache (cache_key, payload_json, fetched_at, expires_at)"
        " VALUES (?, ?, ?, ?)"
        " ON CONFLICT(cache_key) DO UPDATE SET payload_json=excluded.payload_json,"
        " fetched_at=excluded.fetched_at, expires_at=excluded.expires_at",
        (key, payload, now, now + ttl_min * 60),
    )
    conn.commit()


def _throttle(conn: sqlite3.Connection, min_interval: float) -> None:
    last = conn.execute(
        "SELECT created_at FROM chanmama_calls WHERE status IN ('ok', 'error')"
        " ORDER BY id DESC LIMIT 1"
    ).fetchone()
    if not last:
        return
    gap = time.time() - calendar.timegm(
        time.strptime(last["created_at"], "%Y-%m-%d %H:%M:%S")
    )
    if gap < min_interval:
        time.sleep(min_interval - gap)


def _beijing_window(days: int = 30) -> tuple[str, str, str]:
    tz = timezone(timedelta(hours=8))
    end = (datetime.now(tz) - timedelta(days=1)).strftime("%Y-%m-%d")
    start = (datetime.now(tz) - timedelta(days=days)).strftime("%Y-%m-%d")
    return start, end, f"近{days}天（T+1，统计窗口 {start} 至 {end}）"


def _cover(raw: dict, vi: dict) -> str:
    """视频封面：字段名各版本不统一，按候选名找；只认 http(s) 或 // 开头。"""
    for src in (vi, raw):
        for k in ("视频封面", "封面", "封面图", "视频封面图", "cover", "cover_url",
                  "aweme_cover", "动态封面"):
            v = src.get(k)
            if isinstance(v, str):
                v = v.strip()
                if v.startswith("//"):
                    return "https:" + v
                if v.startswith(("http://", "https://")):
                    return v
            if isinstance(v, dict):
                for kk in ("url_list", "url", "uri"):
                    vv = v.get(kk)
                    if isinstance(vv, list) and vv and isinstance(vv[0], str):
                        return vv[0].strip()
                    if isinstance(vv, str) and vv.strip():
                        return vv.strip()
    return ""


def filter_beauty_videos(rows, *, require_beauty=False):
    """按当前行业过滤标题和关联商品名，保留原调用签名。"""
    profile = get_profile()
    exclude = re.compile(profile.video_exclude) if profile.video_exclude else None
    include = re.compile(profile.video_include) if profile.video_include else None
    clean = []
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict):
            continue
        fields = (_text(row.get("title")), _text(row.get("related_product")))
        if not row.get("video_id") and not fields[0]:
            continue
        if exclude and any(exclude.search(value) for value in fields):
            continue
        if require_beauty and include and not any(include.search(value) for value in fields):
            continue
        clean.append(row)
    return clean


def _normalize(raw: dict) -> dict:
    vi = raw.get("视频信息") or {}
    ai = raw.get("达人信息") or {}
    gi = raw.get("带货商品信息") or {}
    blue = _flatten_words(vi.get("看后搜（小蓝词）") or vi.get("看后搜小蓝词"))
    return {
        "title": _text(vi.get("视频标题")),
        "video_id": _text(vi.get("视频ID")),
        "url": _text(vi.get("抖音播放地址")),
        "cover": _cover(raw, vi),
        "author": _text(ai.get("达人名称")),
        "fans": _text(ai.get("粉丝数")),
        "digg": _text(vi.get("点赞数")),
        "comments": _text(vi.get("评论数")),
        "shares": _text(vi.get("转发数")),
        "sales_range": _text(vi.get("视频销售额")),
        "sales_index": _text(vi.get("视频销售额指数")),
        "volume_range": _text(vi.get("视频销量")),
        "duration": _text(vi.get("视频时长")),
        "publish_at": _text(vi.get("视频发布时间")),
        "blue_words": [str(x) for x in blue if str(x).strip()][:8],
        # 仅供溯源：该视频自己带什么商品，绝不用于匹配/替换已选商品
        "related_product": _text(gi.get("商品标题") or gi.get("商品名称") or gi.get("product_name") or gi.get("product_title")),
        "script_text": "",
    }


def _normalize_golden_video(raw: dict, hook_line: str, rank_no: object) -> dict:
    """黄金 3 秒台词榜的关联视频 → 与带货视频库一致的样本结构。"""
    return {
        "title": _text(raw.get("视频标题")),
        "video_id": _text(raw.get("视频 ID")),
        "url": _text(raw.get("抖音播放地址")),
        "cover": _cover(raw, raw),
        "author": _text(raw.get("达人昵称")),
        "fans": _text(raw.get("达人粉丝数")),
        "digg": _text(raw.get("点赞数")),
        "comments": _text(raw.get("评论数")),
        "shares": "",
        "sales_range": _text(raw.get("销售额")),
        "sales_index": _text(raw.get("销售额指数")),
        "volume_range": _text(raw.get("销量")),
        "duration": "",
        "publish_at": _text(raw.get("发布时间")),
        "blue_words": [],
        "related_product": _text(raw.get("商品标题")),
        "hook_line": _text(hook_line),
        "golden_rank": _text(rank_no),
        "script_text": "",
    }


_AMOUNT_RE = re.compile(r"(\d+(?:\.\d+)?)\s*([wW万kK千])?")


def _amount_value(text: object) -> float:
    """把 "25w~50w" / "1w~2.5w" / "100w+" / "5000" 解析为可比数值。"""
    m = _AMOUNT_RE.search(_text(text))
    if not m:
        return 0.0
    n = float(m.group(1))
    unit = (m.group(2) or "").lower()
    if unit in ("w", "万"):
        n *= 10000
    elif unit in ("k", "千"):
        n *= 1000
    return n


def _rank_value(video: dict) -> float:
    """单条视频带货额的可比排序值；优先销售额指数，其次销售额/销量区间下界。"""
    idx = _text(video.get("sales_index"))
    if idx:
        try:
            return float(idx)
        except ValueError:
            pass
    return max(
        _amount_value(video.get("sales_range")),
        _amount_value(video.get("volume_range")),
    )


def _extract_script(data: dict) -> str:
    inner = (data.get("data") or {}).get("data") or {}
    if not isinstance(inner, dict):
        return ""
    # 官方响应把脚本文案放在 data.data 顶层（不在"视频信息"里）
    script = _text(inner.get("视频脚本文案"))
    if script:
        return script
    vi = inner.get("视频信息") or {}
    return _text(vi.get("视频脚本文案"))


def _extract_detail_extras(data: dict) -> tuple[str, list[str], list[str], list[str]]:
    """从视频详情提取脚本文案、评论热词、高频疑问与小蓝词。

    接口没返回就是空列表，不推断；这些字段只用于“决策障碍清单”，
    不是已选商品的事实，不得把样本商品名/价格带入产出。
    """
    inner = (data.get("data") or {}).get("data") or {}
    if not isinstance(inner, dict):
        return "", [], [], []

    script = _extract_script(data)
    vi = inner.get("视频信息") or {}

    def _rows(value, *keys):
        rows = []
        if isinstance(value, dict):
            for k in keys:
                if k in value:
                    value = value[k]
                    break
        if isinstance(value, list):
            for row in value:
                if isinstance(row, dict) and row:
                    rows.append(row)
        return rows

    hot: list[str] = []
    # 真实结构（video_detail_info）：视频信息["评论热词 TOP10"]
    #   = [{"热词出现次数": 4, "评论热词": "ai"}, ...]
    # 旧代码按字符串列表解析，导致评论热词永远为空。
    raw_hot = (vi.get("评论热词 TOP10") or vi.get("评论热词")
               or inner.get("评论热词 TOP10") or inner.get("评论热词"))
    if isinstance(raw_hot, list):
        for row in raw_hot:
            if isinstance(row, dict):
                label = _text(row.get("评论热词") or row.get("热词") or row.get("word"))
            else:
                label = _text(row)
            if label and label not in hot:
                hot.append(label)
    elif isinstance(raw_hot, dict):
        for k in ("评论热词", "热词", "word"):
            if raw_hot.get(k):
                hot.append(_text(raw_hot[k]))
                break

    # 小蓝词两套字段名：搜索列表用「看后搜小蓝词」，详情用「看后搜（小蓝词）」
    raw_blue = (vi.get("看后搜（小蓝词）") or vi.get("看后搜小蓝词")
                or inner.get("看后搜（小蓝词）") or inner.get("看后搜小蓝词"))
    blue = _flatten_words(raw_blue)
    # 去重保序
    blue = list(dict.fromkeys(blue))

    questions: list[str] = []
    for row in _rows(vi.get("视频评论") or inner.get("视频评论"), "content", "评论内容"):
        content = _text(row.get("评论内容") or row.get("content") or row.get("text") or "")
        if content and ("?" in content or "？" in content or "吗" in content or "怎么" in content):
            questions.append(content[:80])
    return script, hot[:10], blue[:8], questions[:8]


def _detail_cover(data: dict) -> str:
    """从 video_detail_info 响应提取视频封面。

    实测（2026-12 蝉妈妈官方响应）封面在 data.data["视频信息"]["视频封面"]，
    值为 cdn-images.chanmama.com 的 jpeg 外链。列表接口不带封面，
    封面只在这一步拿得到。
    """
    inner = (data.get("data") or {}).get("data") or {}
    if not isinstance(inner, dict):
        return ""
    vi = inner.get("视频信息") or {}
    return _cover(inner, vi)


def _hotword_counts(data: dict) -> list[dict]:
    """单独取「热词 + 出现次数」，供看板渲染成「词 · 次数」胶囊。

    与 _extract_detail_extras 解耦：那个函数返回字符串列表，给证据引用用；
    这里返回结构化 pairs，避免把 dict 直接 str() 成 "{'热词出现次数': 4,...}"。
    """
    inner = (data.get("data") or {}).get("data") or {}
    if not isinstance(inner, dict):
        return []
    vi = inner.get("视频信息") or {}
    raw = (vi.get("评论热词 TOP10") or vi.get("评论热词")
           or inner.get("评论热词 TOP10") or inner.get("评论热词") or [])
    out: list[dict] = []
    if not isinstance(raw, list):
        return out
    for row in raw:
        if not isinstance(row, dict):
            continue
        word = _text(row.get("评论热词") or row.get("热词") or row.get("word"))
        if not word:
            continue
        item = {"word": word}
        cnt = row.get("热词出现次数") or row.get("出现次数") or row.get("count")
        try:
            if cnt is not None:
                item["count"] = int(float(str(cnt)))
        except (TypeError, ValueError):
            pass
        out.append(item)
    return out[:10]


def _decision_barriers(v: dict) -> list[str]:
    """把小蓝词/评论热词转成该品类决策障碍线索（只做线索，不编造）。

    兜底：即使上游漏了拍平，也不能让 dict 原文（"{'看后搜': ...}"）进产出。
    """
    out: list[str] = []
    for x in (v.get("comment_hotwords") or [])[:4]:
        out.append(f"评论热词：{_text(x)}")
    for x in (v.get("blue_words") or [])[:4]:
        t = _text(x)
        if t.startswith("{") and "}" in t and ":" in t:
            # dict 原文形态，抽出字符串值
            t = _flatten_words(x)[0] if _flatten_words(x) else ""
        if t:
            out.append(f"看后搜：{t}")
    for x in (v.get("comment_questions") or [])[:3]:
        out.append(f"高频疑问：{_text(x)}")
    return out


def build_method_clues(videos: list[dict]) -> str:
    """从视频样本提炼**只含手法**的线索卡；不输出其商品/价格/功效事实。"""
    lines = ["【可复用手法线索卡（后端真值，仅含拍摄/文案/剪辑手法）】"]
    if not videos:
        lines.append("未获取爆款视频：本次无可提炼手法，按美妆短视频共性拆解，禁止编造视频或指标。")
        return "\n".join(lines)
    for i, v in enumerate(videos[:HARD_MAX_VIDEOS], 1):
        lines.append(
            f"{i}. 样本视频《{v.get('title') or '（无标题）'}》"
            f"｜单条带货额 {v.get('sales_range') or '接口未披露'}"
            f"｜时长 {v.get('duration') or '接口未披露'}秒"
        )
        hook = _text(v.get("hook_line"))
        if hook:
            lines.append("   开头首句台词（只学钩子结构，不照搬原句）：" + hook[:80])
        blue = [str(x) for x in _flatten_words(v.get("blue_words")) if str(x).strip()]
        lines.append("   看后搜小蓝词：" + ("、".join(blue) if blue else "接口未提供"))
        barriers = _decision_barriers(v)
        lines.append(
            "   决策障碍线索（只反映样本品类用户，迁移时必须换成已选商品的障碍）："
            + ("；".join(barriers) if barriers else "接口未提供评论热词/疑问，不得臆造")
        )
        script = _text(v.get("script_text"))
        if script:
            lines.append(
                "   脚本文案原文摘录（只学结构与节奏，禁止改写数值、禁止照搬违规词）："
                + script[:260]
            )
        else:
            lines.append("   脚本文案：接口未提供，不得臆造该视频台词。")
    durations = []
    for v in videos[:HARD_MAX_VIDEOS]:
        try:
            d = float(v.get("duration"))
            if d > 0:
                durations.append(d)
        except (TypeError, ValueError):
            continue
    if durations:
        lines.append(
            f"样本时长区间：{min(durations):g}–{max(durations):g} 秒（仅说明样本，"
            "最终成片仍固定为 0-58 秒五段）。"
        )
    lines.append(
        "应用规则：把上述样本的开场钩子、情绪推进、产品切入时机、镜头节奏与剪辑习惯"
        "迁移到已选爆款商品；样本自带的商品名、到手价、功效宣称与销量数值一律不得写入产出。"
    )
    return "\n".join(lines)


def format_evidence(videos: list[dict], note: str, stat_window: str = "") -> str:
    """把视频证据转成注入提示词的结构化文本。"""
    head = f"【蝉妈妈带货视频榜证据｜{note}】"
    if stat_window:
        head += f"\n统计口径：{stat_window}；区间为平台近似值，带+为截断上限。"
    head += "\n" + RANKING_CAVEAT
    if not videos:
        return head + "\n本次没有可用视频证据：方法拆解只能按共性写，禁止编造视频标题、点赞或销售额。"
    lines = [head]
    if "测试样例" in note:
        lines.append("【重要】以下为测试样例（非真实视频），禁止当作真实结果或据此编造真实爆款数据。")
    for i, v in enumerate(videos[:HARD_MAX_VIDEOS], 1):
        lines.append(
            f"{i}. 样本视频标题：{v.get('title') or '（无标题）'}"
            f"（独立视频榜第 {i} 位，按单条视频带货额排序）"
        )
        lines.append(
            f"   达人：{v.get('author') or '未知'}（粉丝 {v.get('fans') or '未知'}）"
            f"｜点赞 {v.get('digg') or '未知'}｜评论 {v.get('comments') or '未知'}"
            f"｜转发 {v.get('shares') or '未知'}｜销量区间 {v.get('volume_range') or '未知'}"
            f"｜单条带货额区间 {v.get('sales_range') or '未知'}"
            f"｜时长 {v.get('duration') or '未知'}秒｜发布 {v.get('publish_at') or '未知'}"
        )
        hook = _text(v.get("hook_line"))
        if hook:
            lines.append("   开头首句台词（原文摘录，只学钩子结构）：" + hook[:120])
        script = _text(v.get("script_text"))
        if script:
            lines.append("   视频脚本文案（原文摘录，禁止改写数值）：" + script[:900])
        else:
            lines.append("   视频脚本文案：该视频未提供脚本文案，不得臆造台词。")
        barriers = _decision_barriers(v)
        if barriers:
            lines.append("   决策障碍线索（评论热词/看后搜/高频疑问）：" + "；".join(barriers))
    lines.append(build_method_clues(videos))
    lines.append(
        "使用规则：以上为结构化真值，拆解必须引用具体视频标题与指标；"
        "只提炼钩子、情绪推进、产品切入与节奏手法，再应用到已选商品；"
        "不得照搬违规词、不得把视频的商品名/价格/功效/数值写到已选商品上；"
        "未提供成品样片时，剪辑风格 DNA 仍须标注“未提供成品视频，暂按样本共性风格”。"
    )
    return "\n".join(lines)


def sample_videos() -> VideoBenchmarkResult:
    """样例模式：只用明确标注的非实时样例文件。"""
    try:
        videos = json.loads(settings.sample_file("sample_videos.json").read_text(encoding="utf-8"))
    except Exception:
        videos = []
    return VideoBenchmarkResult(
        videos=videos, source="sample", note=SAMPLE_NOTE,
        evidence=format_evidence(videos, SAMPLE_NOTE),
        method=build_method_clues(videos),
    )


def resolve_video_benchmarks(mode: str, products: list | None = None,
                             conn: sqlite3.Connection | None = None,
                             force_refresh: bool = False,
                             client: ChanmamaClient | None = None,
                             post_fn=None,
                             *, keyword: str = "", rank: str = "",
                             period: str = "",
                             reuse_cache: bool = False, min_fetched_at: float = 0.0) -> VideoBenchmarkResult:
    """按数据源模式获取独立爆款视频榜样本。

    `products` 仅为兼容旧调用保留，**不参与检索、匹配或排序**；链 B 完全独立。
    `rank`（榜单 key）与 `period`（日/周/月）来自用户输入关键词锁定。
    `reuse_cache=True`（工作台勾选「复用本地缓存」）：过期缓存也照用，
    绝不发起视频榜/详情请求；没有缓存就明确返回 unavailable，不悄悄花钱。
    """
    if mode == "replay" or (mode == "chanmama" and reuse_cache):
        # 回放 / 复用缓存：只读历史缓存，不联网、不扣积分。
        kw = _text(keyword) or get_profile().video_default or get_profile().default_category
        rank_opts = video_query_options(rank, period)
        use_reuse = mode == "chanmama" and reuse_cache
        own = conn is None
        conn = conn or _connect()
        try:
            cached = _read_matching_video_cache(conn, [_cache_key(kw, rank, period)], min_fetched_at)
            if not cached:
                rows = conn.execute(
                    "SELECT payload_json, fetched_at, expires_at FROM chanmama_cache "
                    "WHERE cache_key LIKE 'vmethod_%' ORDER BY fetched_at DESC, cache_key"
                ).fetchall()
                for row in rows:
                    try:
                        videos = filter_beauty_videos(json.loads(row["payload_json"]))
                    except (ValueError, TypeError):
                        continue
                    if not videos:
                        continue
                    cached = {"payload": videos, "fetched_at": float(row["fetched_at"]),
                              "expires_at": float(row["expires_at"]), "exact": False}
                    break
        finally:
            if own:
                conn.close()
        if not cached:
            if use_reuse:
                return _no_video_cache()
            res = sample_videos()
            res.note = "回放模式：本地没有真实视频缓存，已退回离线测试样例。｜" + (res.note or "")
            return res
        if not cached.get("exact") and not use_reuse:
            cached_note = "回放模式：未命中精确视频缓存，已复用本地历史真实视频缓存（仅供参考手法与链接，0 积分）"
            result = _cached_video_result(cached, use_reuse=False, label=rank_opts["label"])
            result.note = cached_note
            result.evidence = format_evidence(result.videos, cached_note, result.stat_window)
            return result
        return _cached_video_result(cached, use_reuse=use_reuse, label=rank_opts["label"])
    if mode != "chanmama":
        return sample_videos()
    kw = _text(keyword) or get_profile().video_default or get_profile().default_category
    rank_opts = video_query_options(rank, period)
    is_golden = rank == "golden"
    own = conn is None
    conn = conn or _connect()
    c = client or ChanmamaClient(conn)
    key = _cache_key(kw, rank, period)
    sample_cap = video_sample_limit(conn)
    detail_cap = video_detail_limit(conn, is_golden)
    try:
        with _lock_for(key):
            cfg = _live_config(conn)
            ttl_min = cache_ttl_minutes(conn)
            min_interval = float(
                _setting(conn, "chanmama_min_interval_s", str(DEFAULT_MIN_INTERVAL_S))
            )
            cached = _read_cache(conn, key)
            videos = filter_beauty_videos(cached["payload"]) if cached else []
            if videos and cached["fresh"] and not force_refresh:
                window = str(videos[0].get("stat_window", "")) if videos else ""
                return VideoBenchmarkResult(
                    videos=videos, source="chanmama_cache", from_cache=True,
                    note=f"蝉妈妈{rank_opts['label']}（缓存，{int((cached['expires_at'] - time.time()) // 60)} 分钟后过期；仅作方法参考）｜{rank_opts['note']}",
                    stat_window=window,
                    evidence=format_evidence(videos, "蝉妈妈实时数据（缓存）", window),
                    method=build_method_clues(videos),
                )
            _throttle(conn, min_interval)
            start, end, window = _beijing_window(rank_opts["days"])

            def _post_call(api_name: str, query: dict):
                # 测试注入的 post_fn 保持 4 参数旧签名；真实链路把 conn 传进去，
                # 才能在响应里解析 remaining_ai_score_decimal 落积分台账。
                if post_fn is not None:
                    return post_fn(cfg, api_name, query, DEFAULT_TIMEOUT_S)
                return c._post(cfg, api_name, query, DEFAULT_TIMEOUT_S, conn)

            if is_golden:
                # 黄金 3 秒台词榜是官方榜单 API，必填 category_id 与 date_type；
                # 不传商品锚点，仍只取创作手法样本。
                from app.chanmama.client import category_api_keyword

                cid = c._category_id(conn, cfg, category_api_keyword(kw), DEFAULT_TIMEOUT_S)
                query = {"category_id": cid, "page": 1, **rank_opts["opts"]}
                api_name = "video_golden_three_second_rank"
            else:
                # 其余榜单按官方自定义搜索的同口径字段锁定排序/筛选
                query = {
                    "keyword": kw,
                    "create_start_time": start,
                    "create_end_time": end,
                    "page": 1,
                    **rank_opts["opts"],
                }
                api_name = rank_opts["api"]
            t0 = time.perf_counter()
            try:
                res = _post_call(api_name, query)
            except Exception as exc:
                _log_call(conn, "video:search", "error",
                          int((time.perf_counter() - t0) * 1000), str(exc))
                raise
            _log_call(conn, "video:search", "ok",
                      int((time.perf_counter() - t0) * 1000))
            raw_list = _extract_video_rows(res)
            if not raw_list:
                return VideoBenchmarkResult(
                    source="unavailable",
                    note=f"蝉妈妈{rank_opts['label']}未返回视频（关键词：{kw}；窗口 {window}），不编造数据",
                    evidence=format_evidence([], "未获取：视频榜本次无返回"),
                    method=build_method_clues([]),
                    stat_window=window,
                )
            if is_golden:
                videos: list[dict] = []
                for item in raw_list:
                    hook = _text(item.get("黄金 3 秒台词"))
                    for rv in (item.get("关联视频TOP3") or [])[:3]:
                        if isinstance(rv, dict):
                            videos.append(
                                _normalize_golden_video(rv, hook, item.get("排名"))
                            )
            else:
                videos = [_normalize(x) for x in raw_list if isinstance(x, dict)]
            videos = filter_beauty_videos(videos)
            if not videos:
                return VideoBenchmarkResult(source="unavailable", note="视频榜无通过品类筛选的样本。",
                                            evidence=format_evidence([], "未获取：品类筛选后无样本"),
                                            method=build_method_clues([]), stat_window=window)
            for v in videos:
                v["stat_window"] = window
                v["source"] = "蝉妈妈官方 API " + rank_opts["label"] + "（实时，仅作手法样本）"
                v["rank_name"] = rank_opts["label"]
                # 热度榜按点赞排序，其余按带货额/销量排序
                v["rank_value"] = (
                    _amount_value(v.get("digg"))
                    if rank in ("hot_video", "official_hot", "topic")
                    else _rank_value(v)
                )
            videos.sort(key=lambda x: float(x.get("rank_value") or 0), reverse=True)
            videos = videos[:sample_cap]
            for i, v in enumerate(videos, 1):
                v["rank"] = i

            # 详情接口按积分计费：默认只取前 2 条脚本文案，失败不影响搜索结果。
            # 黄金 3 秒榜已含首句台词，detail_cap=0，不重复调详情接口。
            if detail_cap:
                for v in videos[:detail_cap]:
                    if not v.get("video_id"):
                        continue
                    t1 = time.perf_counter()
                    try:
                        detail = _post_call(VIDEO_DETAIL_API,
                                            {"aweme_id": v["video_id"]})
                        script, hot, blue, questions = _extract_detail_extras(detail)
                        v["script_text"] = script
                        # 封面：列表接口不返回，详情接口的「视频封面」是唯一来源。
                        # 详情调用已计费，封面白拿不加分；失败不影响其他字段。
                        if not v.get("cover"):
                            cover = _detail_cover(detail)
                            if cover:
                                v["cover"] = cover
                                v["cover_source"] = "蝉妈妈视频详情接口"
                        if hot:
                            v["comment_hotwords"] = hot
                        counts = _hotword_counts(detail)
                        if counts:
                            # 带次数的结构化版本，看板直接渲染成「词 · 次数」胶囊
                            v["comment_hotword_counts"] = counts
                        if blue:
                            v["blue_words"] = blue
                        if questions:
                            v["comment_questions"] = questions
                        _log_call(conn, "video:detail", "ok",
                                  int((time.perf_counter() - t1) * 1000))
                    except Exception as exc:
                        _log_call(conn, "video:detail", "error",
                                  int((time.perf_counter() - t1) * 1000), str(exc))
                        v["script_text"] = ""
            _write_json_cache(conn, key, videos, ttl_min)
            note = (
                f"蝉妈妈{rank_opts['label']}（关键词「{kw}」实时，{rank_opts['note']}，"
                f"取前 {len(videos)} 条；仅作拍摄/文案/剪辑手法样本，"
                "与已选商品无对应关系）"
            )
            return VideoBenchmarkResult(
                videos=videos, source="chanmama", note=note, stat_window=window,
                evidence=format_evidence(videos, note, window),
                method=build_method_clues(videos),
            )
    except Exception as exc:
        return VideoBenchmarkResult(
            source="unavailable", note=f"蝉妈妈{rank_opts['label']}检索失败：{exc}",
            evidence=format_evidence([], f"未获取：{exc}"),
            method=build_method_clues([]),
        )
    finally:
        if own:
            conn.close()


def _funnel_normalize(raw: dict) -> dict:
    """三级漏斗响应归一化（兼容中文 Schema 与常见英文字段）。"""
    vi = raw.get("视频信息") or raw
    ai = raw.get("达人信息") or raw
    gi = raw.get("带货商品信息") or raw
    if "视频信息" in raw:
        base = _normalize(raw)
    else:
        base = {
            "title": _text(vi.get("视频标题") or vi.get("title")),
            "video_id": _text(vi.get("视频ID") or vi.get("aweme_id") or vi.get("video_id")),
            "url": _text(vi.get("抖音播放地址") or vi.get("url")),
            "cover": _cover(raw, vi),
            "author": _text(ai.get("达人名称") or ai.get("达人昵称") or ai.get("author_name")),
            "fans": _text(ai.get("粉丝数") or ai.get("fans")),
            "digg": _text(vi.get("点赞数") or vi.get("digg")),
            "comments": _text(vi.get("评论数") or vi.get("comments")),
            "shares": _text(vi.get("转发数") or vi.get("shares")),
            "sales_range": _text(vi.get("视频销售额") or vi.get("sales_range")),
            "volume_range": _text(vi.get("视频销量") or vi.get("volume_range")),
            "duration": _text(vi.get("视频时长") or vi.get("duration")),
            "publish_at": _text(vi.get("视频发布时间") or vi.get("publish_at")),
            "blue_words": [],
            "related_product": _text(gi.get("商品标题") or gi.get("商品名称") or gi.get("related_product") or gi.get("product_name") or gi.get("product_title") or gi.get("title")),
        }
    base["author_id"] = _text(ai.get("达人ID") or ai.get("author_id") or ai.get("达人用户ID"))
    if not base["author_id"]:
        base["author_id"] = "name:" + base["author"]
    base["promotion_id"] = _text(gi.get("商品ID") or gi.get("promotion_id"))
    base["product_id"] = _text(gi.get("商品ID") or gi.get("product_id"))
    return base


def _dedupe_authors(videos: list[dict]) -> list[dict]:
    out, seen = [], set()
    for v in videos:
        key = v.get("author_id") or ("video:" + str(v.get("video_id") or v.get("title")))
        if key in seen:
            continue
        seen.add(key)
        out.append(v)
    return out


def _qualitative(v: dict) -> dict:
    """样本先定性：仅根据接口事实，不把高赞等同成交。"""
    digg, volume = _amount_value(v.get("digg")), _amount_value(v.get("volume_range"))
    if digg >= 10000 and volume and volume < 100:
        judgement = "高赞低销：仅借前 3 秒开头，不当成交模板"
    elif volume:
        judgement = "有成交区间：可参考结构，仍须复核价格与人群"
    else:
        judgement = "成交数据缺失：只参考内容形式"
    v["sample_level"] = v.get("sample_level") or "同款成交"
    v["conversion_dependency"] = "接口未披露专属低价/达人背书，待人工核实"
    v["paid_promotion"] = "未知"
    v["conversion_judgement"] = judgement
    return v


def resolve_product_video_funnel(mode: str, primary, conn, *, reuse_cache=False,
                                 client=None, post_fn=None, keyword="", rank="", period="",
                                 min_fetched_at=0.0) -> VideoBenchmarkResult:
    """v2.1 三级漏斗：同款成交 → 同价竞品补位 → 类目形式兜底。
    只访问 page=1，不自动翻页；所有请求均受 reuse_cache 保护。
    """
    if mode != "chanmama":
        return sample_videos()
    if reuse_cache:
        kw = keyword or video_search_keyword_from_product(primary)
        base_k = _cache_key(kw, rank, period)
        keys = [base_k, "vmethod_t3_" + base_k]
        if rank in ("", "commerce") and period in ("", "week") and primary.promotion_id:
            keys.append("v21_same_" + str(primary.promotion_id))
        result = _read_matching_video_cache(conn, keys, min_fetched_at, getattr(primary, "stat_window", ""))
        if result:
            label = video_query_options(rank, period)["label"]
            return _cached_video_result(result, use_reuse=True, label=label)
        return _no_video_cache()
    c = client or ChanmamaClient(conn)
    cfg = _live_config(conn)
    start, end, window = _beijing_window(7)
    videos: list[dict] = []
    notes: list[str] = []

    def call(api: str, query: dict):
        if post_fn:
            return post_fn(cfg, api, query, DEFAULT_TIMEOUT_S)
        return c._post(cfg, api, query, DEFAULT_TIMEOUT_S, conn)

    # Tier 1：promotion_id + 近7天（按周期产生销量，不是视频发布日期）。
    cache_key = "v21_same_" + str(primary.promotion_id or "")
    row = conn.execute("SELECT payload_json, fetched_at FROM chanmama_cache WHERE cache_key = ?", (cache_key,)).fetchone()
    try:
        if row and time.time() - float(row["fetched_at"]) < 3600:
            videos = filter_beauty_videos(json.loads(row["payload_json"]))
            notes.append("同款成交样本命中60分钟缓存")
        elif primary.promotion_id:
            res = call("product_related_commerce_video_list", {
                "promotion_id": primary.promotion_id, "start_date": start, "end_date": end,
                "sort": "volume", "page": 1,
            })
            raw_list = _extract_video_rows(res)
            videos = _dedupe_authors(filter_beauty_videos([_funnel_normalize(x) for x in raw_list if isinstance(x, dict)]))
            for v in videos:
                v.update(sample_level="同款成交", stat_window=window,
                         source="同款成交（近7天按产生销量，非视频发布日）")
            _write_json_cache(conn, cache_key, videos, 60)
            notes.append(f"Tier 1 同款成交：page=1 返回后按 author_id 去重，有效 {len(videos)} 位达人")
    except Exception as exc:
        notes.append(f"Tier 1 异常降级：{exc}")

    # Tier 2：只读已有本地视频缓存补位，0 积分；价格未披露时明确待核，不伪装同款。
    if len(videos) < 2:
        competitors = []
        for cached in conn.execute(
            "SELECT payload_json FROM chanmama_cache"
            " WHERE (cache_key LIKE 'vmethod_%' AND cache_key NOT LIKE 'vmethod_t3_%')"
            " OR cache_key LIKE 'v21_same_%' ORDER BY fetched_at DESC"
        ).fetchall():
            try:
                items = json.loads(cached["payload_json"])
            except Exception:
                continue
            for item in filter_beauty_videos(items, require_beauty=True):
                if str(item.get("promotion_id") or "") == str(primary.promotion_id or ""):
                    continue
                if any(x.get("video_id") and x.get("video_id") == item.get("video_id") for x in videos):
                    continue
                item = dict(item)
                item["sample_level"] = "同价竞品（缓存，价格待核）"
                item["conversion_judgement"] = "竞品样本：只参考结构，成交不可直接迁移"
                competitors.append(item)
        videos.extend(_dedupe_authors(competitors)[:max(0, 2 - len(videos))])
        if competitors:
            notes.append("Tier 2 同价竞品：复用本地缓存补位，未新增接口调用；价格与同款归因待人工复核")
        else:
            notes.append("Tier 2 同价竞品：本地无可用竞品视频缓存，保留空位，不拿跨类视频硬凑")

    # Tier 3：严格 category_id + create_* + sort + page=1，禁止裸 keyword/category_level。
    if len(videos) < 2:
        try:
            from app.chanmama.client import category_api_keyword
            cid = c._precise_category_id(conn, cfg, getattr(primary, "category", "") or "美妆", DEFAULT_TIMEOUT_S)
            if not cid:
                cid = c._category_id(conn, cfg, category_api_keyword(getattr(primary, "category", "") or "美妆"), DEFAULT_TIMEOUT_S)
            res = call(VIDEO_SEARCH_API, {
                "create_start_time": start, "create_end_time": end,
                "category_id": cid, "sort": "product_volume", "page": 1,
            })
            raw_list = _extract_video_rows(res)
            allowed = filter_beauty_videos([
                _funnel_normalize(raw) for raw in raw_list if isinstance(raw, dict)
            ], require_beauty=True)
            tier3_added: list[dict] = []
            for v in _dedupe_authors(allowed):
                if any(x.get("video_id") and x.get("video_id") == v.get("video_id") for x in videos):
                    continue
                v.update(sample_level="类目形式兜底", stat_window=window,
                         source="仅作内容形式参考，非同款成交证据")
                videos.append(v)
                tier3_added.append(v)
            if tier3_added:
                t3_kw = keyword or video_search_keyword_from_product(primary)
                _write_json_cache(conn, "vmethod_t3_" + _cache_key(t3_kw, rank, period), tier3_added, 60)
            notes.append("Tier 3 类目形式兜底：已按标题/商品名拦截服装鞋袜内衣日百跨类脏样本")
        except Exception as exc:
            notes.append(f"Tier 3 异常降级：{exc}")

    # 详情封顶保持不变：默认前 2 条，后台可下调为 1；失败不拖垮整轮。
    detail_cap = video_detail_limit(conn)
    for v in videos[:detail_cap]:
        if not v.get("video_id"):
            continue
        try:
            detail = call(VIDEO_DETAIL_API, {"aweme_id": v["video_id"]})
            script, hot, blue, questions = _extract_detail_extras(detail)
            v["script_text"] = script
            if not v.get("cover"):
                v["cover"] = _detail_cover(detail)
            if hot:
                v["comment_hotwords"] = hot
            if questions:
                v["comment_questions"] = questions
        except Exception as exc:
            _log_call(conn, "video:detail", "error", 0, str(exc))
    cap = video_sample_limit(conn)
    videos = [_qualitative(v) for v in videos[:cap]]
    for i, v in enumerate(videos, 1):
        v["rank"] = i
    note = "三级视频漏斗｜" + "；".join(notes)
    if videos:
        note += "。同款/竞品/兜底层级不同，不得把形式样本当成本品成交证据。"
    return VideoBenchmarkResult(videos=videos, source="chanmama_funnel" if videos else "unavailable", note=note,
                                stat_window=window, evidence=format_evidence(videos, note, window),
                                method=build_method_clues(videos))


def video_search_keyword_from_product(product) -> str:
    return str(getattr(product, "category", "") or "美妆")


def _connect():
    from app.db.base import connect
    return connect()
