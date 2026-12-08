#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""用蝉妈妈官方 API 刷新“真实快照样例”（不会把 Key 写入任何文件）。

用法：
  CMM_API_KEY=... python tools/refresh_real_sample.py                 # 真实拉取（会消耗积分）
  python tools/refresh_real_sample.py --from-cache                    # 仅用 data/samples/_tmp_*.json 整理，不联网

产出：
  app/seeds/sample_products.json          测试样例模式用的候选表（真实快照，明确标注非实时）
  data/samples/chanmama_real_sample.json  完整快照（元信息 + 原始数据 + 归一化数据）

安全：Key 只从环境变量读取；所有输出文件均不含 Key。
"""
from __future__ import annotations

import argparse
import json
import os
import pathlib
import sys
import urllib.request
from datetime import datetime, timedelta, timezone

ROOT = pathlib.Path(__file__).resolve().parent.parent
SAMPLE_DIR = ROOT / "data" / "samples"
SEEDS_DIR = ROOT / "app" / "seeds"
BASE_URL = os.environ.get("CMM_API_BASE_URL", "https://ai-api.chanmama.com").rstrip("/")
EXECUTE = BASE_URL + "/v1/cmm/api/execute"

CATEGORY_KEYWORD = "护肤品"
PRICE_BAND = "90-110"
DAY_TYPE = "7"
MIN_COMMISSION = "15-"
SORT = "duration_amount"
PAGE = 1
LIMIT = 12


def bj_now() -> datetime:
    return datetime.now(timezone(timedelta(hours=8)))


def cmm_call(api: str, query: dict) -> dict:
    key = os.environ.get("CMM_API_KEY", "").strip()
    if not key:
        raise RuntimeError("未设置环境变量 CMM_API_KEY；本脚本不会把 Key 写入文件或命令行参数。")
    req = urllib.request.Request(
        EXECUTE,
        data=json.dumps({"api": api, "query": query}, ensure_ascii=False).encode("utf-8"),
        headers={
            "Content-Type": "application/json; charset=utf-8",
            "Authorization": "Bearer " + key,
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=90) as resp:
        result = json.loads(resp.read().decode("utf-8"))
    if result.get("code") != 0:
        raise RuntimeError(f"蝉妈妈接口返回错误：{result.get('code')} {result.get('msg')}")
    return result


def _pct(value: object) -> str:
    """佣金字段归一化为 '25%'；空值不臆造。"""
    s = str(value or "").strip()
    if not s or s in {"-", "0.00", "0"}:
        return ""
    try:
        f = float(s)
        if f > 100:  # 接口异常值（如 134.55）不做解释性换算
            return ""
        return f"{f:g}%"
    except ValueError:
        return s


def normalize(raw: dict, fetched_at: str, window: str) -> dict:
    cat = raw.get("分类信息") or {}
    tags = [str(x).strip() for x in (raw.get("商品属性标签") or []) if str(x).strip()]
    public = str(raw.get("商品公开佣金") or "").strip()
    cmm = str(raw.get("蝉选佣金比例") or "").strip()
    points = tags[:4]
    return {
        # —— 以下字段与工作台结构化商品对象硬绑定 ——
        "title": str(raw.get("商品的标题") or "").strip(),
        "brand": str(raw.get("所属品牌名称") or "").strip(),
        "price": "",  # 蝉妈妈该接口未返回到手价；严禁猜测，展示为“待核对”
        "price_status": "缺失：蝉妈妈接口未返回到手价，需人工核对后补录",
        "commission_rate": _pct(cmm) or _pct(public),
        "open_commission": _pct(public),
        "cmm_commission": _pct(cmm),
        "sales_trend": (
            f"近7天销售额区间 {raw.get('周期内销售额', '暂无')}；"
            f"销量区间 {raw.get('周期内销量', '暂无')}（平台区间近似值，带+为截断上限，非真实值）"
        ),
        "selling_points": points,
        "selling_points_raw": "、".join(points),
        "category": str(cat.get("三级分类") or cat.get("二级分类") or ""),
        "category_full": "-".join(
            str(cat.get(k)) for k in ("一级分类", "二级分类", "三级分类") if cat.get(k)
        ),
        # —— 四关与达人分层所需结构化字段 ——
        "promotion_id": str(raw.get("商品 ID") or ""),
        "shop_name": str(raw.get("所属店铺名称") or ""),
        "shop_score_list": raw.get("店铺的体验评分"),
        "sales_amount_7d": str(raw.get("周期内销售额") or "暂无"),
        "sales_volume_7d": str(raw.get("周期内销量") or "暂无"),
        "author_count_7d": raw.get("关联带货达人数"),
        "video_count_7d": raw.get("关联带货视频数"),
        "live_count_7d": raw.get("关联带货直播数"),
        "author_channel_sales_7d": str(raw.get("周期内的视频销售额") or "暂无"),
        "channel": "未标注（达人号口径需人工核对）",
        "service_guarantees": [],
        "filing_no": "",
        "main_efficacy": "、".join(tags),
        "product_link": str(raw.get("抖音商品地址") or ""),
        # —— 来源标注（不是实时运行结果） ——
        "data_source": "蝉妈妈官方 API 真实响应快照",
        "is_live": False,
        "snapshot_at": fetched_at,
        "stat_window": window,
        "source_note": "测试样例模式使用本快照；实时模式每次重新调用接口，二者严格区分。",
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--from-cache", action="store_true", help="不联网，用 data/samples/_tmp_*.json 整理")
    ap.add_argument("--limit", type=int, default=LIMIT)
    args = ap.parse_args()

    if args.from_cache:
        cat_res = json.loads((SAMPLE_DIR / "_tmp_category.json").read_text(encoding="utf-8"))
        prod_res = json.loads((SAMPLE_DIR / "_tmp_products.json").read_text(encoding="utf-8"))
        detail_res = json.loads((SAMPLE_DIR / "_tmp_detail.json").read_text(encoding="utf-8")) if (SAMPLE_DIR / "_tmp_detail.json").exists() else None
    else:
        cat_res = cmm_call("product_category_search", {"keyword": CATEGORY_KEYWORD})
        cats = (((cat_res.get("data") or {}).get("data")) or [])
        if not cats:
            raise RuntimeError("未查询到品类 ID")
        category_id = str(cats[0]["category_id"])
        prod_res = cmm_call("product_library_custom_search_product", {
            "multi_category_id": category_id,
            "day_type": DAY_TYPE,
            "price": PRICE_BAND,
            "mulit_commission_rate": MIN_COMMISSION,
            "sort": SORT,
            "page": PAGE,
        })
        detail_res = None
        SAMPLE_DIR.mkdir(parents=True, exist_ok=True)
        (SAMPLE_DIR / "_tmp_category.json").write_text(json.dumps(cat_res, ensure_ascii=False, indent=2), encoding="utf-8")
        (SAMPLE_DIR / "_tmp_products.json").write_text(json.dumps(prod_res, ensure_ascii=False, indent=2), encoding="utf-8")

    fetched_at = bj_now().strftime("%Y-%m-%d %H:%M:%S 北京时间")
    end = (bj_now() - timedelta(days=1)).strftime("%Y-%m-%d")
    start = (bj_now() - timedelta(days=7)).strftime("%Y-%m-%d")
    window = f"近7天（T+1，统计窗口 {start} 至 {end}；区间近似值，带+为截断上限）"

    raw_list = (((prod_res.get("data") or {}).get("data") or {}).get("list")) or []
    products = [normalize(r, fetched_at, window) for r in raw_list[: args.limit]]

    meta = {
        "sample_name": "美妆护肤真实接口快照样例",
        "data_source": "蝉妈妈 AI API（官方网关 ai-api.chanmama.com）",
        "apis_used": ["product_category_search", "product_library_custom_search_product", "product_basic_info"],
        "query": {
            "category_keyword": CATEGORY_KEYWORD,
            "category_result": ((cat_res.get("data") or {}).get("data") or [])[:5],
            "price_band_filter": PRICE_BAND,
            "day_type": DAY_TYPE,
            "min_commission": MIN_COMMISSION,
            "sort": SORT,
            "page": PAGE,
        },
        "fetched_at": fetched_at,
        "stat_window": window,
        "is_live_result": False,
        "warning": "本文件是某一时刻的真实接口快照，不是实时运行结果；禁止冒充实时数据。实时模式必须重新调用接口。",
        "price_note": "蝉妈妈该接口未返回到手价，样例中 price 为空；工作台显示“待核对”，禁止模型推断或补写。",
        "interval_note": "销售额/销量一律原样引用平台区间字符串，带+为截断上限，禁止求和、平均或换算为精确值。",
        "api_key_written_to_file": False,
    }

    SEEDS_DIR.mkdir(parents=True, exist_ok=True)
    (SEEDS_DIR / "sample_products.json").write_text(
        json.dumps(products, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (SAMPLE_DIR / "chanmama_real_sample.json").write_text(
        json.dumps({"meta": meta, "products": products, "raw": {
            "category_search": cat_res,
            "product_search": prod_res,
            "product_basic_info": detail_res,
        }}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"真实快照样例已保存：{len(products)} 条商品，采集时间 {fetched_at}")
    print("文件：app/seeds/sample_products.json、data/samples/chanmama_real_sample.json")
    print("注意：样例中到手价为空（接口未返回），实时模式必须重新拉数。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
