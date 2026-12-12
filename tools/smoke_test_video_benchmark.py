# -*- coding: utf-8 -*-
"""独立爆款视频榜 + 方法拆解自测。

校验的重点是业务逻辑本身：
- 视频榜独立于商品榜，检索词来自大类目，不来自已选商品；
- 按单条视频带货额排序，不再做"同款/相关度"匹配；
- 证据只提供手法线索，不把样本视频的商品事实写进产出；
- 无数据/失败明确"未获取"，缓存与省积分仍生效。
不联网：实时响应用注入的 post_fn 模拟，字段结构照官方接口。
"""
import asyncio
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import app.config as cfg

TMP = Path(tempfile.mkdtemp(prefix="wb-video-"))
cfg.settings.data_dir = TMP
cfg.settings.db_path = TMP / "workbench.db"
cfg.settings.jwt_secret_file = TMP / ".jwt.key"
cfg.settings.fernet_key_file = TMP / ".fernet.key"

from app.chanmama import videos as v  # noqa: E402
from app.db.base import connect  # noqa: E402
from app.db.init_db import init_db  # noqa: E402
from app.workflow.products import Product  # noqa: E402

passed = failed = 0


def check(name: str, ok: bool, detail: str = "") -> None:
    global passed, failed
    if ok:
        passed += 1
        print(f"PASS {name}")
    else:
        failed += 1
        print(f"FAIL {name} — {detail}")


init_db()
conn = connect()
product = Product(
    title="示例精华液", brand="示例品牌", price="", price_status="缺失",
    commission_rate="20%", sales_trend="近7日", selling_points=["保湿"],
    category="护肤品", promotion_id="p1", data_source="测试",
)
other_product = Product(
    title="完全不同品牌的洁面慕斯", brand="别的品牌", price="", category="彩妆",
    promotion_id="p2", data_source="测试",
)

# ---------- 样例模式 ----------
sample = v.resolve_video_benchmarks("sample", conn=conn)
check("样例模式来源标注", sample.source == "sample", sample.source)
check("样例模式 3 条", len(sample.videos) == 3, str(len(sample.videos)))
check("样例模式明确非实时", "测试样例" in sample.note and "禁止当作真实结果" in sample.note, sample.note)
check("样例证据禁止编造", "禁止当作真实结果" in sample.evidence, sample.evidence[:160])
check("样例也产出手法线索卡", "可复用手法线索卡" in sample.method, sample.method[:160])
check("样例写入两榜独立口径", "两个独立榜单" in sample.evidence, sample.evidence[:400])

# ---------- 检索词来自类目，不来自商品 ----------
from app.workflow.inputs import RunInput  # noqa: E402
inp = RunInput(category="美妆护肤, 彩妆香氛")
check("视频检索词取大类目", v.video_search_keyword(inp) == "美妆护肤", v.video_search_keyword(inp))
check("类目为空时退 target_categories", v.video_search_keyword(RunInput(category="")) == "美妆护肤",
      v.video_search_keyword(RunInput(category="")))
check("两者都空时兜底美妆", v.video_search_keyword(RunInput(category="", target_categories="")) == "美妆",
      v.video_search_keyword(RunInput(category="", target_categories="")))
check("需求措辞归一化", v.video_search_keyword(RunInput(category="美妆榜单")) == "美妆护肤",
      v.video_search_keyword(RunInput(category="美妆榜单")))

# ---------- 实时模式（模拟官方响应） ----------
v._live_config = lambda conn: {"base_url": "https://example.invalid", "api_key": "dummy",
                               "key_source": "自测注入"}

SEARCH = {
    "code": 0,
    "data": {"data": {"list": [
        {"带货商品信息": {"商品标题": "某视频自带的商品"},
         "视频信息": {"视频标题": "对标视频甲：秋冬精华演示", "视频ID": "vid-1",
                  "点赞数": 18462, "评论数": 722, "转发数": 7032,
                  "视频销售额": "25w~50w", "视频销量": "5000~1w", "视频时长": 47.8,
                  "视频发布时间": "2026-11-14 01:13:16",
                  "看后搜小蓝词": ["精华液推荐"], "抖音播放地址": "https://example.invalid/v1"},
         "达人信息": {"达人名称": "达人甲", "粉丝数": 14348}},
        {"带货商品信息": {"商品标题": "另一视频自带的商品"},
         "视频信息": {"视频标题": "对标视频乙：质地对比", "视频ID": "vid-2",
                  "点赞数": 900, "评论数": 30, "转发数": 12,
                  "视频销售额": "1w~2.5w", "视频销量": "1000~5000", "视频时长": 35,
                  "视频发布时间": "2026-11-20 10:00:00"},
         "达人信息": {"达人名称": "达人乙", "粉丝数": 5000}},
    ]}, "remaining_ai_score": 190},
}
DETAIL = {
    "code": 0,
    "data": {"data": {
        "视频信息": {"视频标题": "对标视频"},
        "视频脚本文案": "这是接口返回的真实脚本文案示例，用于验证链路。",
    }},
}
calls = []


def fake_post(cfg, api, query, timeout):
    calls.append((api, query))
    return SEARCH if api == v.VIDEO_SEARCH_API else DETAIL


live = v.resolve_video_benchmarks(
    "chanmama", conn=conn, keyword="美妆护肤", force_refresh=True, post_fn=fake_post
)
check("实时模式来源", live.source == "chanmama", live.source)
check("实时模式 2 条视频", len(live.videos) == 2, str(len(live.videos)))
check("按单条带货额排序第一", live.videos[0]["title"] == "对标视频甲：秋冬精华演示", live.videos[0]["title"])
check("真实标题保留", "对标视频甲" in live.videos[0]["title"], live.videos[0]["title"])
check("真实点赞数保留", str(live.videos[0]["digg"]) == "18462", str(live.videos[0]["digg"]))
check("脚本文案来自详情接口", "真实脚本文案" in live.videos[0]["script_text"], live.videos[0]["script_text"])
check("统计窗口标注 T+1", "T+1" in live.stat_window, live.stat_window)
check("证据含真实标题", "对标视频甲" in live.evidence, live.evidence[:200])
check("证据含真实点赞", "18462" in live.evidence, "")
check("详情只取前2条", len([c for c in calls if c[0] == v.VIDEO_DETAIL_API]) == 2, str(calls))
check("检索词是类目不是商品", calls[0][1]["keyword"] == "美妆护肤", str(calls[0][1].get("keyword")))
check("检索 query 不含已选商品", "示例精华液" not in str(calls[0][1]), str(calls[0][1]))
check("不再计算相关度", all("relevance" not in x for x in live.videos), str(live.videos[0].keys()))
check("不再做同款判定", all("same_product" not in x for x in live.videos), str(live.videos[0].keys()))
check("证据不混入已选商品名", "示例精华液" not in live.evidence, live.evidence[:400])
check("证据含两榜独立口径", "两个独立榜单" in live.evidence, live.evidence[:400])
check("证据声明仅手法参考", "不得" in live.evidence and "手法" in live.evidence, live.evidence[:600])
check("方法卡不含样本带货商品名", "某视频自带的商品" not in live.method, live.method)
check("方法卡含脚本文案线索", "真实脚本文案" in live.method, live.method[:300])
check("产出排序序号", live.videos[0]["rank"] == 1 and live.videos[1]["rank"] == 2, str([x["rank"] for x in live.videos]))

# 证明商品对象不影响结果：换一个完全不同的商品，检索词/缓存 key 都不变
other = v.resolve_video_benchmarks(
    "chanmama", other_product, conn=conn, keyword="美妆护肤", force_refresh=True, post_fn=fake_post
)
check("商品不同不影响视频榜", [x["video_id"] for x in other.videos] == [x["video_id"] for x in live.videos],
      str([x["video_id"] for x in other.videos]))

# 混合场景：接口乱序返回，本地按带货额指数重排；不再按"同款"或相关度过滤详情
MIXED = {
    "code": 0,
    "data": {"data": {"list": [
        {"带货商品信息": {"商品标题": "无关品牌洁面慕斯"},
         "视频信息": {"视频标题": "样本视频：洁面教程", "视频ID": "vid-x",
                  "点赞数": 9, "视频销售额指数": 100, "视频发布时间": "2026-11-01 00:00:00",
                  "看后搜小蓝词": []}, "达人信息": {}},
        {"带货商品信息": {"商品标题": "另一品牌精华液"},
         "视频信息": {"视频标题": "样本视频：精华液", "视频ID": "vid-y",
                  "点赞数": 9000, "视频销售额指数": 5000, "视频发布时间": "2026-11-02 00:00:00",
                  "看后搜小蓝词": []}, "达人信息": {}},
    ]}, "remaining_ai_score": 190},
}
mixed_calls = []


def mixed_post(cfg, api, query, timeout):
    mixed_calls.append((api, query))
    return MIXED if api == v.VIDEO_SEARCH_API else DETAIL


mixed = v.resolve_video_benchmarks(
    "chanmama", [product], conn=conn, keyword="美妆护肤", force_refresh=True, post_fn=mixed_post
)
check("按带货额重排乱序返回", mixed.videos[0]["title"] == "样本视频：精华液", mixed.videos[0]["title"])
check("不再标记同款", "same_product" not in mixed.videos[0], str(mixed.videos[0]))
check("两条样本都取脚本文案", len([c for c in mixed_calls if c[0] == v.VIDEO_DETAIL_API]) == 2, str(mixed_calls))
check("方法卡不判断同款", "同款" not in mixed.method, mixed.method[:300])

calls.clear()
cached = v.resolve_video_benchmarks(
    "chanmama", conn=conn, keyword="美妆护肤", post_fn=fake_post
)
check("缓存命中来源", cached.source == "chanmama_cache", cached.source)
check("缓存命中不再调用接口", len(calls) == 0, str(calls))
check("缓存同样带方法卡", "可复用手法线索卡" in cached.method, cached.method[:120])


def boom(cfg, api, query, timeout):
    raise RuntimeError("模拟接口失败")


failed_result = v.resolve_video_benchmarks(
    "chanmama", conn=conn, keyword="美妆护肤", force_refresh=True, post_fn=boom
)
check("失败降级不伪造", failed_result.source == "unavailable", failed_result.source)
check("失败证据明确未获取", "未获取" in failed_result.evidence, failed_result.evidence[:160])
check("失败原因可见", "模拟接口失败" in failed_result.note, failed_result.note)
check("失败时方法卡不编造", "未获取爆款视频" in failed_result.method, failed_result.method[:160])

from app.workflow.prompts import NODE_PROMPTS  # noqa: E402
check("提示词注入视频证据", "{{video_evidence}}" in NODE_PROMPTS["breakdown"]["system"],
      NODE_PROMPTS["breakdown"]["system"][-300:])
check("提示词要求方法迁移到商品", "应用到" in NODE_PROMPTS["breakdown"]["system"],
      NODE_PROMPTS["breakdown"]["system"][-400:])
check("提示词声明视频榜独立", "独立带货视频榜" in NODE_PROMPTS["breakdown"]["system"], "")

# ---------- 需求提取：模型乱填类目也不得进接口 ----------
from app.chanmama.client import category_api_keyword  # noqa: E402
from app.workflow.inputs import normalize_category, normalize_target_categories  # noqa: E402
from app.workflow.parse_request import parse_request  # noqa: E402

check("类目别名收敛", normalize_category("美妆榜单") == "美妆护肤", normalize_category("美妆榜单"))
check("多类目取首个并收敛", normalize_target_categories("美妆榜单, 彩妆香氛") == "美妆护肤",
      normalize_target_categories("美妆榜单, 彩妆香氛"))
check("接口类目词用护肤品", category_api_keyword("美妆护肤") == "护肤品", category_api_keyword("美妆护肤"))
check("彩妆接口词用彩妆", category_api_keyword("彩妆香氛") == "彩妆", category_api_keyword("彩妆香氛"))


class _FakeLLMResult:
    text = '{"category":"美妆护肤","target_categories":"美妆榜单","selection_criteria":"近7日销量高"}'


async def _fake_chat(cfg, messages, **kwargs):
    return _FakeLLMResult()


conn.execute("UPDATE api_keys SET is_active = 0")
conn.execute(
    "INSERT INTO api_keys (label, provider, base_url, model, key_encrypted, is_active)"
    " VALUES ('自测Mock', 'mock', '', '', '', 1)"
)
conn.commit()
parsed = asyncio.run(parse_request("查看一周美妆榜单", chat_fn=_fake_chat))
check("美妆榜单提取为一级全类", parsed["params"]["target_categories"] == "美妆全类",
      str(parsed["params"]))
check("提取仍走模型路径", parsed["source"] == "llm", parsed["note"])

# ---------- 看板渲染：真实视频与方法必须可见 ----------
from app.board.render import render_board  # noqa: E402
from app.workflow.steps.select import Selection  # noqa: E402
from tools.fake_llm import SCRIPT_CLEAN  # noqa: E402

sel = Selection(
    primary=Product(title="示例精华液", brand="示例品牌", price=0,
                    selling_points=["保湿"], commission_rate="20%"),
    backups=[], opportunities=[], risks=[], data_source="自测",
)
result = {
    "selection": {"opportunities": [], "risks": [], "data_source": "自测"},
    "outputs": {
        "breakdown_report": "【黄金前3秒钩子】示例钩子",
        "script_final": SCRIPT_CLEAN,
        "shooting_guide": "",
        "edit_list_A": "", "edit_list_B": "", "edit_list_C": "",
    },
    "extras": {
        "video_note": live.note,
        "video_stat_window": live.stat_window,
        "video_benchmarks": live.videos,
        "video_method": live.method,
    },
    "data_source": {"mode": "chanmama", "source": "chanmama", "note": "自测"},
}
html = render_board(result, sel)["dashboard_html"]
check("看板标注爆款视频方法来源",
      "来源：" in html and "可复用手法线索卡" in html and "样本 1" in html, html[:200])
check("方法长文不再整段直出", "看后搜小蓝词：" not in html, "")
check("看板声明三级视频漏斗", "三级漏斗" in html and "形式样本" in html, "")
check("看板不再展示同款判定", "同款判定" not in html, "")
check("看板展示真实视频标题", "对标视频甲：秋冬精华演示" in html, "")
check("看板展示真实脚本文案", "真实脚本文案" in html, "")
check("看板展示手法线索卡", "可复用手法线索卡" in html, html[:400])
check("看板展示方法应用小节", "爆款视频方法拆解" in html, "")

# ---------- 详情真实结构解析（2026-12-05 实测字段） ----------
# 评论热词 TOP10 是 dict 列表；小蓝词在详情里叫「看后搜（小蓝词）」
DETAIL_REAL = {
    "code": 0,
    "data": {"data": {
        "视频信息": {
            "视频标题": "实测样本",
            "评论热词 TOP10": [
                {"热词出现次数": 4, "评论热词": "ai"},
                {"热词出现次数": 3, "评论热词": "化妆"},
                {"热词出现次数": 3, "评论热词": "ai"},
            ],
            "看后搜（小蓝词）": ["圣诞妆容贴纸", "圣诞脸贴"],
        },
        "视频脚本文案": "真实脚本内容",
        "视频评论": [
            {"评论内容": "这个会搓泥吗？"},
            {"评论内容": "多少钱"},
            {"评论内容": "油皮能用吗？"},
        ],
    }},
}
_script, _hot, _blue, _qs = v._extract_detail_extras(DETAIL_REAL)
check("详情评论热词解析（dict 列表 + 去重）", _hot == ["ai", "化妆"], str(_hot))
check("详情小蓝词兼容「看后搜（小蓝词）」", _blue == ["圣诞妆容贴纸", "圣诞脸贴"], str(_blue))
check("详情高频疑问提取", len(_qs) == 2, str(_qs))
check("详情脚本文案提取", _script == "真实脚本内容", _script)
check("详情评论热词进入决策障碍线索",
      any("评论热词" in x for x in v._decision_barriers(
          {"comment_hotwords": _hot, "blue_words": _blue, "comment_questions": _qs})), "")

conn.close()
print(f"\n通过 {passed} 项，失败 {failed} 项（临时库：{TMP}）")
sys.exit(1 if failed else 0)
