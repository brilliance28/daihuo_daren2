# -*- coding: utf-8 -*-
"""双佣金离线冒烟测试：仅标准库与本地夹具。"""
import sys
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
try:
    import httpx  # noqa: F401
except ModuleNotFoundError:
    sys.modules["httpx"] = types.SimpleNamespace()
try:
    import pydantic  # noqa: F401
except ModuleNotFoundError:
    class _BaseModel:
        def __init__(self, **kwargs):
            self.__dict__.update(kwargs)
    sys.modules["pydantic"] = types.SimpleNamespace(BaseModel=_BaseModel, Field=lambda *a, **k: None)

from app.workflow.products import Product, public_dict
from app.chanmama.client import _normalize_high_commission_rate, _raw_to_candidate
from app.workflow import qualification
from app.workflow.selection_plan import commission_rate


def check(name, ok):
    print(("PASS " if ok else "FAIL ") + name)
    if not ok:
        raise SystemExit(1)


check("裸比例 0 保留", _normalize_high_commission_rate(0) == 0.0)
check("裸 1 为 1%", _normalize_high_commission_rate(1) == 1.0)
check("小数 .45 为 45%", _normalize_high_commission_rate(0.45) == 45.0)
check("百分数字符串", _normalize_high_commission_rate("45%") == 45.0)
check("超范围拒绝", _normalize_high_commission_rate(101) is None)

raw = _raw_to_candidate({"商品的标题": "样例", "_adopted_commission": "5%",
                         "商品公开佣金": "20.65", "jx_status": "2",
                         "jx_cos_ratio": 40, "activity_cos_ratio_trans": "45%"},
                        7, "2026-12-10", "近7日", "")
check("jx_status 字符串 2", raw["is_chanxuan_high_commission"] is True)
check("详情比例优先及来源", raw["activity_commission_rate"] == 45.0 and
      raw["activity_commission_source"].endswith("activity_cos_ratio_trans"))
check("公开佣金金额仍为金额", raw["public_commission_amount"] == "20.65" and
      raw["public_commission_rate"] == "")

p = Product(title="样例", public_commission_rate="5%", activity_commission_rate=45.0,
            activity_commission_source="chanmama_api:jx_cos_ratio",
            field_meta={"high_commission_expiry": {"value": None, "status": "not_returned", "source": "none"}})
d = public_dict(p)
check("计算 40 个百分点", d["commission_gap_percentage_points"] == 40.0)
check("高风险与期限未知提示", d["commission_gap_risk_level"] == "high" and "到期回落风险" in d["commission_gap_risk_notice"])

p_missing = Product(title="缺字段", public_commission_rate="5%")
d_missing = public_dict(p_missing)
check("任一佣金缺失不算差额", d_missing.get("commission_gap_percentage_points") is None)
check("活动期限不推断", p_missing.high_commission_expiry is None and p_missing.high_commission_days_remaining is None)

p_old = Product(title="旧夹具", commission_rate="15%", confirmed_commission_rate="15%",
                sales_amount_7d="30000")
check("旧 commission_rate 不作为常规率放行", commission_rate(p_old) is None and
      "commission_missing" in qualification.rejection_details(p_old, min_sales=0, min_commission=10))

p_new = Product(title="常规门槛不被活动抬高", public_commission_rate="5%",
                activity_commission_rate=45.0, commission_rate="45%")
check("常规低佣仍按常规率门槛", commission_rate(p_new) == 5.0)
print("双佣金 smoke tests passed")
