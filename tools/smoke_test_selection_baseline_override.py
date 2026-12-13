# -*- coding: utf-8 -*-
"""包 4 槽位覆盖离线冒烟测试；不访问网络、不需要第三方依赖。"""
import sys
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
# The local environment may not have application-only dependencies.
for _module in ("httpx", "pydantic"):
    try:
        __import__(_module)
    except ModuleNotFoundError:
        if _module == "httpx":
            sys.modules["httpx"] = types.SimpleNamespace()
        else:
            class _BaseModel:
                def __init__(self, **kwargs):
                    self.model_fields_set = set(kwargs)
                    self.__dict__.update(kwargs)
            sys.modules["pydantic"] = types.SimpleNamespace(
                BaseModel=_BaseModel,
                Field=lambda default=None, default_factory=None, **kw: default_factory() if default_factory else default,
            )


from app.workflow.inputs import MEETING_BASELINE, RunInput, resolve_selection_conditions


def check(label, cond):
    print(("PASS " if cond else "FAIL ") + label)
    if not cond:
        raise SystemExit(1)


# 纯默认提问：未确认的会议槽位不可冒充有值。
defaults = resolve_selection_conditions()
check("纯默认未推定会议基线", all(v["value"] is None and v["source"] == "unspecified" for v in defaults.values()))

custom = dict(MEETING_BASELINE, price_range="20-80元", category="美妆护肤", efficacy="保湿",
              min_commission=18, min_sales=30000, scenario="短视频")
partial = resolve_selection_conditions({"price_range": "10-60元"}, custom,
                                       {"min_sales": 25000, "min_commission": 15})
check("注入会议基线可生效", partial["category"] == {"value": "美妆护肤", "source": "meeting_baseline"})
check("单项覆盖不污染其他槽位", partial["price_range"] == {"value": {"min": 10.0, "max": 60.0}, "source": "user_override"}
      and partial["efficacy"]["value"] == "保湿")
check("系统默认来源与值", partial["min_sales"] == {"value": 30000.0, "source": "meeting_baseline"})
combo = resolve_selection_conditions({"min_sales": "4万", "min_commission": "20%", "scenario": "直播"}, custom,
                                     {"min_sales": 25000, "min_commission": 15})
check("多槽位分别覆盖", combo["min_sales"] == {"value": 40000.0, "source": "user_override"}
      and combo["min_commission"] == {"value": 20.0, "source": "user_override"}
      and combo["scenario"]["value"] == "直播")
check("无用户值时系统默认回落", resolve_selection_conditions({}, {}, {"min_sales": 25000})["min_sales"]
      == {"value": 25000.0, "source": "system_default"})
check("空值冲突安全回落", resolve_selection_conditions({"price_range": "bad"}, custom)["price_range"]["source"] == "meeting_baseline")
check("价格带逆序不接受", resolve_selection_conditions({"price_range": "80-20"}, {})["price_range"]["source"] == "unspecified")
try:
    from app.workflow.products import Product
    from app.workflow import qualification
    from app.workflow import selection_plan
    from app.workflow.parse_request import extract_by_rules
except ModuleNotFoundError as exc:
    raise SystemExit("application dependencies required for qualification compatibility checks: " + exc.name)

# Verify the same field-name-to-slot mapping used by run.py against Pydantic's field set.
def _explicit_conditions(inp):
    pairs = (
        ("price_range", "filter_price_range"), ("category", "category"),
        ("efficacy", "filter_efficacy"), ("min_commission", "filter_min_commission"),
        ("min_sales", "filter_min_sales"), ("scenario", "selection_scenario"),
    )
    fields = getattr(inp, "model_fields_set", set())
    default_price = str(getattr(inp, "price_is_default", "") or "").strip() == "1"
    return {slot: getattr(inp, name, "") for slot, name in pairs
            if name in fields and not (slot == "price_range" and default_price)
            and getattr(inp, name, "") not in (None, "")}

inp = RunInput(filter_price_range="20-80元", filter_min_commission="18",
               filter_min_sales="30000", selection_scenario="短视频")
explicit_values = _explicit_conditions(inp)
conditions = resolve_selection_conditions(explicit_values, {}, {})
check("RunInput 显式槽位映射到 user_override",
      all(conditions[key]["source"] == "user_override" for key in ("price_range", "min_commission", "min_sales", "scenario")))
default_price_input = RunInput(filter_price_range="59-299元", price_is_default="1")
check("price_is_default 不标 user_override", "price_range" not in _explicit_conditions(default_price_input))

parsed = extract_by_rules("客单价 100 元以上，销售额 5 万以上，佣金 25% 以上")
check("销售额/佣金锚定关键词", parsed["filter_min_sales"] == "50000.0"
      and parsed["filter_min_commission"] == "25" and parsed["filter_min_sales"] != "100.0")
commission_prefix = extract_by_rules("20%佣金以上")
commission_suffix = extract_by_rules("20%以上佣金")
check("佣金前后置表达均提取", commission_prefix["filter_min_commission"] == "20"
      and commission_suffix["filter_min_commission"] == "20")
review_score = extract_by_rules("好评率95%以上，想找佣金高一点的护肤品")
check("好评率百分数不误认佣金", review_score["filter_min_commission"] == "")
sales_suffix = extract_by_rules("5万销售额以上")
check("后置销售额表达安全提取", sales_suffix["filter_min_sales"] == "50000.0")

# Missing actual_price is unknown, not an automatic price-band rejection;
# historical commission fixtures retain old commission_rate fallback.
legacy = Product(title="legacy fixture", commission_rate="18%", confirmed_commission_rate="18%",
                 sales_amount_7d="50000", category="美妆护肤", main_efficacy="保湿修护")
reasons = qualification.rejection_reasons(legacy, 25000, 15,
    price_range={"min": 10, "max": 50}, category="美妆护肤", efficacy="保湿")
check("缺失到手价须核验，类目与功效仍匹配", any("到手价" in reason for reason in reasons)
      and not any("类目" in reason or "功效" in reason for reason in reasons))
rejected = qualification.rejection_reasons(legacy, 25000, 15,
    price_range={"min": 10, "max": 50}, category="彩妆香氛", efficacy="美白")
check("类目功效冲突按返回事实筛出", any("类目" in reason for reason in rejected) and any("功效" in reason for reason in rejected))
plan = selection_plan.select_plan([legacy], {}, 25000, 15, "newbie",
                                  price_range={"min": 10, "max": 50}, category="美妆护肤", efficacy="保湿")
check("无可核实常规率不放行", plan.exhausted and plan.extra["rejection_distribution"]["commission_missing"] == 1)
check("历史佣金字段不回退", selection_plan.commission_rate(legacy) is None)
print("selection baseline override smoke tests passed (18 checks)")
