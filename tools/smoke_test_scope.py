# -*- coding: utf-8 -*-
"""类目范围与价格默认值自测（不联网、不消耗积分）。

守两条产品口径：
1. 用户只说“最近什么好卖”→ 不指定类目，护肤+彩妆都查；
   明确说“彩妆”“口红”“护肤”→ 只查那一类。
2. 没提价格 → 按 100-200 元档（显式默认，不是暗改），并在 note 里告知。
"""
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import app.config as cfg

TMP = Path(tempfile.mkdtemp(prefix="wb-scope-"))
cfg.settings.data_dir = TMP
cfg.settings.db_path = TMP / "workbench.db"
cfg.settings.jwt_secret_file = TMP / ".jwt.key"

from app.chanmama import client as cm  # noqa: E402
from app.chanmama.client import ChanmamaResult, resolve_candidates  # noqa: E402
from app.workflow.parse_request import extract_by_rules  # noqa: E402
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


class FakeClient:
    def __init__(self, fail: set[str] | None = None):
        self.calls: list[str] = []
        self.fail = fail or set()

    def get_candidates(self, *, category, **kw) -> ChanmamaResult:
        self.calls.append(category)
        if category in self.fail:
            raise cm.NotConfiguredError("蝉妈妈实时接口未接通：API Key 未配置")
        prods = [Product(title=f"{category}-{i}", brand="X",
                         promotion_id=f"{category}{i}") for i in range(12)]
        return ChanmamaResult(products=prods, source="chanmama",
                              fetched_at=time.time(), note="fake")


def inp(explicit: str, cat: str = "美妆护肤"):
    return SimpleNamespace(
        category=cat, target_categories=cat, category_explicit=explicit,
        filter_sales_period="", filter_price_range="100-200元",
        filter_efficacy="",
    )


def main() -> int:
    # ---------- 类目明确性：规则提取 ----------
    p = extract_by_rules("最近什么好卖")
    check("模糊需求不指定类目", p["category_explicit"] == "", p["category_explicit"])
    check("模糊需求仍默认美妆类", p["category"] == "美妆护肤", p["category"])

    p = extract_by_rules("最近彩妆什么好卖")
    check("说彩妆=指定类目", p["category_explicit"] == "1", p["category_explicit"])
    check("说彩妆→彩妆香氛", p["category"] == "彩妆香氛", p["category"])

    p = extract_by_rules("最近什么口红好卖")
    check("说口红=指定类目", p["category_explicit"] == "1", p["category_explicit"])
    check("口红归彩妆香氛", p["category"] == "彩妆香氛", p["category"])

    p = extract_by_rules("最近什么护肤品好卖")
    check("说护肤=指定类目且归护肤", p["category_explicit"] == "1" and p["category"] == "美妆护肤",
          f'{p["category_explicit"]}/{p["category"]}')

    p = extract_by_rules("最近美妆好卖吗")
    check("只说美妆=不指定（看全类）", p["category_explicit"] == "", p["category_explicit"])

    p = extract_by_rules("帮我找面膜")
    check("面膜归护肤且指定", p["category"] == "美妆护肤" and p["category_explicit"] == "1",
          f'{p["category"]}/{p["category_explicit"]}')

    # ---------- 双类目合并 ----------
    f = FakeClient()
    r = resolve_candidates("chanmama", inp(""), client=f)
    check("未指定→两类都调", f.calls == ["美妆护肤", "彩妆香氛"], str(f.calls))
    check("合并有上限（16 条）", len(r.products) == 16, str(len(r.products)))
    check("交替合并保证两类露出",
          [x.title.split("-")[0] for x in r.products[:4]] ==
          ["美妆护肤", "彩妆香氛", "美妆护肤", "彩妆香氛"],
          str([x.title for x in r.products[:4]]))
    check("合并 note 说明类目范围", "未指定类目" in r.note and "彩妆" in r.note, r.note[:60])
    check("合并去重无重复 promotion_id",
          len({x.promotion_id for x in r.products}) == len(r.products))

    f = FakeClient()
    r = resolve_candidates("chanmama", inp("1", "彩妆香氛"), client=f)
    check("指定彩妆→只调一次", f.calls == ["彩妆香氛"], str(f.calls))
    check("指定类目不合并", len(r.products) == 12, str(len(r.products)))

    # 单类目失败：另一类照常返回
    f = FakeClient(fail={"彩妆香氛"})
    r = resolve_candidates("chanmama", inp(""), client=f)
    check("单类目失败仍返回另一类", len(r.products) == 12 and r.products[0].title.startswith("美妆护肤"),
          str(len(r.products)))

    # 全部失败：抛原始异常类型（上层据此区分“没配 Key”）
    f = FakeClient(fail={"美妆护肤", "彩妆香氛"})
    try:
        resolve_candidates("chanmama", inp(""), client=f)
        check("全失败抛原始异常", False, "未抛错")
    except cm.NotConfiguredError:
        check("全失败抛原始异常", True)
    except Exception as exc:  # noqa: BLE001
        check("全失败抛原始异常", False, type(exc).__name__)

    # ---------- 价格默认值 ----------
    captured = {}

    class _Cur:
        def fetchone(self):
            return None

    class _Conn:
        """只满足 _setting() 的读取：无记录时回落到默认值。"""

        def execute(self, *a, **k):
            return _Cur()

        def commit(self):
            pass

    class StubClient(cm.ChanmamaClient):
        def __init__(self):
            pass

        def _get_conn(self):
            return _Conn()

        def _category_id(self, conn, cfg, keyword, timeout_s):
            return "1"

        def _post(self, cfg, endpoint, query, timeout_s, conn=None):
            captured["query"] = query
            return {"data": {"data": {"list": []}}}

    stub = StubClient()
    try:
        stub._fetch_live({}, {"category": "美妆护肤", "price_range": "",
                              "sales_period": "", "rank": "", "period": ""}, 5)
    except Exception:  # noqa: BLE001 - 空列表会抛错，只取 query
        pass
    check("空价格→护肤默认 59-299 元档", captured.get("query", {}).get("price") == "59-299",
          captured.get("query", {}).get("price"))

    captured.clear()
    try:
        stub._fetch_live({}, {"category": "美妆护肤", "price_range": "0-100元",
                              "sales_period": "", "rank": "", "period": ""}, 5)
    except Exception:  # noqa: BLE001
        pass
    check("填了价格就按用户填的走", captured.get("query", {}).get("price") == "0-100",
          captured.get("query", {}).get("price"))

    print()
    print(f"通过 {passed} 项，失败 {failed} 项（临时库：{TMP}）")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
