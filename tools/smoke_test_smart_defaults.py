# -*- coding: utf-8 -*-
"""达人「极简/模糊需求」默认查数策略自测（全程 Mock，绝不联网、不扣积分）。

覆盖：
1. 细分品类精确检索：只输入“查口红”→ 先 0 积分查品类 ID，只查彩妆，
   返回候选必须命中口红/唇部彩妆；未命中时按标题过滤并写明回退。
2. 短视频带货默认排序：未锁榜 → sort=duration_aweme_amount，不传 most_volume，本地校验视频出单。
3. 模糊需求价格带：彩妆 39-199 / 护肤 59-299；后台可设“不限”。
4. 省分默认：基础信息默认仅主推 1 个；视频详情默认 2 条（可配 1）；
   单品缓存 360 分钟，重启后仍在。
"""
import json
import sqlite3
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import app.config as cfg

TMP = Path(tempfile.mkdtemp(prefix="wb-smart-"))
cfg.settings.data_dir = TMP
cfg.settings.db_path = TMP / "workbench.db"
cfg.settings.jwt_secret_file = TMP / ".jwt.key"
cfg.settings.fernet_key_file = TMP / ".fernet.key"

from app.chanmama import client as cm  # noqa: E402
from app.chanmama import videos as vd  # noqa: E402
from app.chanmama.rankings import product_query_options  # noqa: E402
from app.chanmama.taxonomy import detect_precise, default_price  # noqa: E402
from app.db.base import connect, ensure_schema  # noqa: E402
from app.workflow.inputs import RunInput  # noqa: E402
from app.workflow.parse_request import extract_by_rules  # noqa: E402

passed = failed = 0
notes: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    global passed, failed
    if ok:
        passed += 1
        print(f"PASS {name}")
    else:
        failed += 1
        print(f"FAIL {name} — {detail}")
        notes.append(name)


def set_setting(conn, key: str, value) -> None:
    conn.execute(
        "INSERT INTO settings (key, value) VALUES (?, ?)"
        " ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, str(value)),
    )
    conn.commit()


def del_setting(conn, key: str) -> None:
    conn.execute("DELETE FROM settings WHERE key = ?", (key,))
    conn.commit()


def db() -> sqlite3.Connection:
    conn = connect()
    conn.row_factory = sqlite3.Row
    return conn


CALLS = {"cat": [], "product": [], "basic": 0}


def _raw(title: str, cat3: str, cid: str) -> dict:
    return {
        "商品的标题": title,
        "所属品牌名称": "花西子",
        "商品 ID": "p_" + str(abs(hash(title)) % 100000),
        "分类信息": {"三级分类": cat3, "二级分类": "唇部彩妆" if cid == "lip" else "面部护肤",
                     "一级分类": "彩妆" if cid == "lip" else "护肤"},
        "商品属性标签": ["彩妆" if cid == "lip" else "护肤"],
        "商品公开佣金": "20%",
        "蝉选佣金比例": 25,
        "周期内销售额": "100万+",
        "周期内销量": "1万+",
        "周期内的视频销售额": "50万+",
        "周期内视频销量": "5000+",
        "抖音商品地址": "https://www.chanmama.com/promotionRank/x.html",
    }


LIP = [
    _raw("丝绒哑光口红", "口红", "lip"),
    _raw("水光镜面唇釉", "唇釉", "lip"),
    _raw("雾面唇泥", "唇泥", "lip"),
    _raw("滋润唇膏", "唇膏", "lip"),
    _raw("唇彩礼盒", "唇彩", "lip"),
    _raw("口红小样两支装", "口红", "lip"),
]
SKIN = [
    _raw("修护面霜", "面霜", "skin"),
    _raw("高保湿精华液", "精华", "skin"),
    _raw("清洁泥膜", "面膜", "skin"),
]


def _list(items):
    return {"code": 0, "data": {"data": {"list": items}}}


def fake_post(cfg_, api, query, timeout_s, conn=None):
    if api == "product_category_search":
        kw = str(query.get("keyword") or "")
        CALLS["cat"].append(kw)
        table = {"口红": "cat_lip", "彩妆": "cat_makeup",
                 "护肤品": "cat_skin", "精华": "cat_skin2"}
        cid = table.get(kw, "")
        return {"code": 0, "data": {"data": [{"category_id": cid}] if cid else []}}
    if api == "product_library_custom_search_product":
        CALLS["product"].append(dict(query))
        cid = str(query.get("multi_category_id") or "")
        if cid == "cat_lip":
            return _list(LIP)
        if cid == "cat_skin":
            return _list(SKIN)
        # 大类回退：口红与面霜混在一起，验证细分过滤
        return _list(LIP[:3] + SKIN[:3])
    if api == "product_basic_info":
        CALLS["basic"] += 1
        return {"code": 0, "data": {"data": {
            "商品": {"备案号": "粤G妆网备字2026", "商品主图": "https://img.example/1.jpg",
                     "抖音商品地址": "https://www.chanmama.com/promotionRank/p1.html"},
            "其他信息": {"好评率": "98%", "店铺的体验评分": 4.9,
                         "服务保障": ["七天无理由"]},
            "蝉选信息": {"蝉选佣金": "25%"},
        }}}
    raise AssertionError(f"测试中出现未预期的接口：{api}")


# 任何真实网络调用都视为失败
def boom(*a, **k):
    raise AssertionError("测试中出现了真实网络请求（可能扣积分）")


cm.httpx.get = boom
cm.httpx.post = boom
cm._live_config = lambda conn: {"base_url": "http://stub", "api_key": "k", "key_source": "db"}

conn = db()
ensure_schema(conn)
del_setting(conn, "chanmama_price_default_mode")
del_setting(conn, "chanmama_basic_info_limit")


def make_client() -> cm.ChanmamaClient:
    c = cm.ChanmamaClient(conn)
    c._post = fake_post
    return c


def reset() -> None:
    CALLS["cat"].clear()
    CALLS["product"].clear()
    CALLS["basic"] = 0
    conn.execute("DELETE FROM chanmama_cache")
    conn.commit()


# ---------------------------------------------------------------- 0 词典
m = detect_precise("查口红")
check("识别细分品类=口红", m and m.word == "口红" and m.big == "彩妆香氛", str(m))
check("“最近什么好卖”不误判细分品类", detect_precise("最近什么好卖") is None, "")
check("彩妆默认价格带 39-199", default_price("彩妆香氛") == "39-199", "")
check("护肤默认价格带 59-299", default_price("美妆护肤") == "59-299", "")
check("未锁榜默认视频销售额倒序且不硬剔直播",
      product_query_options("")["opts"]["sort"] == "duration_aweme_amount"
      and "most_volume" not in product_query_options("")["opts"], "")

# ---------------------------------------------------------------- 1 解析
p_lip = extract_by_rules("查口红")
check("解析：查口红归彩妆", p_lip["category"] == "彩妆香氛", p_lip["category"])
check("解析：查口红标记类目明确", p_lip["category_explicit"] == "1", "")
check("解析：细分品类=口红", p_lip["sub_category"] == "口红", p_lip["sub_category"])
check("解析：默认价格 39-199 明填", p_lip["filter_price_range"] == "39-199",
      p_lip["filter_price_range"])
check("解析：默认价格带标记", p_lip["price_is_default"] == "1", "")

p_mask = extract_by_rules("查面膜")
check("解析：查面膜归护肤", p_mask["category"] == "美妆护肤", p_mask["category"])
check("解析：面膜默认价格 59-299", p_mask["filter_price_range"] == "59-299",
      p_mask["filter_price_range"])

p_vague = extract_by_rules("最近什么好卖")
check("解析：模糊需求不指定类目", p_vague["category_explicit"] == "", "")
check("解析：模糊需求不写死价格", p_vague["filter_price_range"] == "",
      p_vague["filter_price_range"])

# ---------------------------------------------------------------- 2 查口红
reset()
inp_lip = RunInput(category="美妆护肤", target_categories="美妆护肤, 彩妆香氛",
                   selection_criteria="查口红", category_explicit="",
                   filter_price_range="", price_is_default="")
r = cm.resolve_candidates("chanmama", inp_lip, conn, rank="", period="",
                          client=make_client())

check("查口红只发 1 次商品搜索（不查护肤）", len(CALLS["product"]) == 1,
      str(len(CALLS["product"])))
check("查口红先按“口红”查品类 ID（0 积分）", CALLS["cat"] and CALLS["cat"][0] == "口红",
      str(CALLS["cat"]))
check("查口红不再回退“护肤品”", "护肤品" not in CALLS["cat"], str(CALLS["cat"]))
q = CALLS["product"][0]
check("商品搜索用口红品类 ID", q.get("multi_category_id") == "cat_lip", str(q))
check("查口红默认价格 39-199", q.get("price") == "39-199", q.get("price"))
check("查口红默认排序=视频销售额倒序", q.get("sort") == "duration_aweme_amount",
      q.get("sort"))
check("查口红不硬限定视频渠道", "most_volume" not in q, str(q.get("most_volume")))
check("商品搜索固定第 1 页", q.get("page") == 1, str(q.get("page")))
lip_words = ("口红", "唇釉", "唇泥", "唇膏", "唇彩", "唇部")
check("返回候选全部命中唇部彩妆",
      bool(r.products) and all(any(w in p.title for w in lip_words) for p in r.products),
      "、".join(p.title for p in r.products))
check("说明写明细分品类", "细分品类：口红" in r.note, r.note[:120])
check("说明写明品类 ID 精确命中", "品类 ID 精确命中" in r.note, r.note[:120])
check("说明写明短视频带货口径", "短视频" in r.note, r.note[:120])
check("说明写明默认价格带", "39-199" in r.note, r.note[:160])

# 同条件第二次：命中缓存，0 新请求
n_before = len(CALLS["product"])
r2 = cm.resolve_candidates("chanmama", inp_lip, conn, rank="", period="",
                           client=make_client())
check("同条件重跑不再请求接口", len(CALLS["product"]) == n_before,
      str(len(CALLS["product"])))
check("同条件重跑标记缓存", r2.source == "chanmama_cache" and r2.from_cache, r2.source)

# ---------------------------------------------------------------- 3 模糊需求
reset()
inp_vague = RunInput(category="美妆护肤", target_categories="美妆护肤, 彩妆香氛",
                     selection_criteria="最近什么好卖", category_explicit="",
                     filter_price_range="", price_is_default="")
rv = cm.resolve_candidates("chanmama", inp_vague, conn, rank="", period="",
                           client=make_client())
check("模糊需求护肤+彩妆各查一次", len(CALLS["product"]) == 2,
      str(len(CALLS["product"])))
check("模糊需求两类别默认都是视频销售额倒序",
      all(x.get("sort") == "duration_aweme_amount" for x in CALLS["product"]),
      str([x.get("sort") for x in CALLS["product"]]))
prices = sorted(str(x.get("price")) for x in CALLS["product"])
check("模糊需求价格按类目分档", prices == ["39-199", "59-299"], str(prices))
check("模糊需求说明写明两类合并", "未指定类目" in rv.note, rv.note[:100])
check("模糊需求候选含护肤与彩妆",
      any("口红" in p.title for p in rv.products)
      and any("面霜" in p.title for p in rv.products),
      "、".join(p.title for p in rv.products))

# ---------------------------------------------------------------- 4 未命中回退过滤
reset()
inp_line = RunInput(category="彩妆香氛", target_categories="彩妆香氛",
                    selection_criteria="查唇线", category_explicit="1",
                    filter_price_range="", price_is_default="")
rl = cm.resolve_candidates("chanmama", inp_line, conn, rank="", period="",
                           client=make_client())
check("细分未命中时回退大类检索", any(x.get("multi_category_id") == "cat_makeup"
                                     for x in CALLS["product"]), str(CALLS["product"]))
check("回退后仍按标题过滤掉面霜",
      bool(rl.products) and all("面霜" not in p.title and "精华" not in p.title
                                for p in rl.products),
      "、".join(p.title for p in rl.products))
check("回退时说明写明未命中/过滤", "标题/类目过滤命中" in rl.note, rl.note[:140])

# ---------------------------------------------------------------- 5 价格不限
reset()
set_setting(conn, "chanmama_price_default_mode", "none")
inp_mask = RunInput(
    category="美妆护肤", target_categories="美妆护肤", selection_criteria="查面膜",
    category_explicit="1", filter_price_range="", price_is_default="")
rn = cm.resolve_candidates("chanmama", inp_mask, conn, rank="", period="",
                           client=make_client())
check("后台设为不限时不传价格", all("price" not in x for x in CALLS["product"]),
      str(CALLS["product"]))
check("不限价格在说明里写明", "不限价格" in rn.note, rn.note[:120])
del_setting(conn, "chanmama_price_default_mode")

# ---------------------------------------------------------------- 6 省分默认与持久化
check("基础信息默认仅主推 1 个", cm.basic_info_limit(conn) == 1,
      str(cm.basic_info_limit(conn)))
set_setting(conn, "chanmama_basic_info_limit", 3)
check("后台可切主推+2 备选", cm.basic_info_limit(conn) == 3, "")
set_setting(conn, "chanmama_basic_info_limit", 1)

check("视频样本默认 3 条", vd.video_sample_limit(conn) == 3,
      str(vd.video_sample_limit(conn)))
check("视频详情默认 2 条", vd.video_detail_limit(conn) == 2,
      str(vd.video_detail_limit(conn)))
set_setting(conn, "chanmama_video_detail_limit", 1)
check("视频详情可配 1 条", vd.video_detail_limit(conn) == 1, "")
check("黄金 3 秒榜不拉详情", vd.video_detail_limit(conn, is_golden=True) == 0, "")

# 基础信息缓存：拉一次 → 关连接 → 重开仍命中，且 TTL 360 分钟
CALLS["basic"] = 0
conn.execute("DELETE FROM chanmama_cache")
conn.commit()
basic1 = cm.fetch_basic_info("p1", conn, client=make_client())
check("基础信息拉取成功", basic1.get("filing_no") == "粤G妆网备字2026", str(basic1))
check("基础信息请求 1 次", CALLS["basic"] == 1, str(CALLS["basic"]))
row = conn.execute("SELECT fetched_at, expires_at FROM chanmama_cache"
                   " WHERE cache_key = 'basic_p1'").fetchone()
ttl_min = (row["expires_at"] - row["fetched_at"]) / 60 if row else 0
check("基础信息缓存 360 分钟", 359 <= ttl_min <= 361, str(ttl_min))
conn.close()

conn = db()
cm._live_config = lambda c: {"base_url": "http://stub", "api_key": "k", "key_source": "db"}
basic2 = cm.fetch_basic_info("p1", conn, client=make_client())
check("重启后基础信息仍走缓存", CALLS["basic"] == 1 and basic2.get("_from_cache") is True,
      f"calls={CALLS['basic']} from_cache={basic2.get('_from_cache')}")
check("重启后视频详情上限仍是 1", vd.video_detail_limit(conn) == 1,
      str(vd.video_detail_limit(conn)))

# 缓存 key：细分品类隔离，旧 7 参调用保持兼容
check("口红/面霜缓存 key 隔离",
      cm.cache_key("彩妆香氛", "", "39-199", "", "", "", "", "口红")
      != cm.cache_key("彩妆香氛", "", "39-199", "", "", "", "", "面霜"), "")
check("未带细分时旧 key 不变",
      cm.cache_key("美妆护肤", "近7日", "100-200", "", "", "sales", "week")
      == cm.cache_key("美妆护肤", "近7日", "100-200", "", "", "sales", "week", ""), "")

print()
print(f"总计：通过 {passed} 项，失败 {failed} 项（临时库：{TMP}）")
if notes:
    print("失败项：" + "；".join(notes))
sys.exit(0 if failed == 0 else 1)
