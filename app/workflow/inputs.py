# -*- coding: utf-8 -*-
"""运行输入：Start 25 个变量的 Pydantic 模型。

必填只有 category 与 selection_criteria（与 YAML 一致）。
默认值分两层：
- 工作流层（YAML 里有 default_value）：6 个新规范参数；
- 前端层（YAML 里 value 为 null）：brand / product_info /
  selection_table_data / benchmark_1 等，由前端表单预填，
  API 收到空时不自动补（避免把前端默认值误当成工作流默认值）。
"""
import json
import re
from typing import Literal

# 明确区分可配置的达人会议基线与系统既有默认值。
# selection_logic_v2.md 未给数值的槽位必须保持 None。
MEETING_BASELINE = {
    "price_range": None,
    "category": None,
    "efficacy": None,
    "min_commission": None,
    "min_sales": None,
    "min_volume": None,
    "sales_period": None,
    "scenario": None,
}
CONDITION_SOURCES = {"user_override", "meeting_baseline", "system_default", "unspecified"}

from pydantic import BaseModel, Field

from app.config import settings
from app.industry_profiles import get_profile
from app.seeds import SEEDS_DIR
def _normalize_slot_value(slot: str, value):
    if value is None or value == "":
        return None
    if slot == "price_range":
        if isinstance(value, dict):
            if value.get("kind") == "single":
                value = value.get("target")
            elif "min" in value and "max" in value:
                value = f"{value['min']}-{value['max']}"
        text = str(value).strip().replace("元", "")
        if re.fullmatch(r"\d+(?:\.\d+)?", text):
            target = float(text)
            tolerance = settings.selection_price_tolerance
            return {"min": round(target * (1 - tolerance), 10), "max": round(target * (1 + tolerance), 10),
                    "kind": "single", "target": target}
        match = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*[-~到至]\s*(\d+(?:\.\d+)?)\s*", text)
        if not match:
            return None
        low, high = float(match.group(1)), float(match.group(2))
        return {"min": low, "max": high} if low <= high else None
    if slot in ("min_commission", "min_sales", "min_volume"):
        text = str(value).strip().rstrip("%％元件 ")
        multiplier = 1
        if slot != "min_commission":
            if text.endswith("万"):
                multiplier, text = 10000, text[:-1]
            elif text.endswith("千"):
                multiplier, text = 1000, text[:-1]
        try:
            number = float(text) * multiplier
        except (TypeError, ValueError):
            return None
        return number if 0 <= number < float("inf") and (slot != "min_commission" or number <= 100) else None
    return str(value).strip() or None


def meeting_baseline():
    try:
        values = json.loads(settings.selection_meeting_baseline_json)
    except (ValueError, TypeError):
        values = {}
    return {key: values.get(key) if isinstance(values, dict) else None for key in MEETING_BASELINE}


def resolve_selection_conditions(user_values=None, baseline=None, system_defaults=None, *, previous=None,
                                 reset_slots=(), reset_all=False):
    """合并槽位条件；用户显式值优先，空/无效值不伪造成约束。"""
    user_values = user_values or {}
    baseline = meeting_baseline() if baseline is None else baseline
    system_defaults = system_defaults or {}
    result = {}
    for slot in MEETING_BASELINE:
        reset = reset_all or slot in reset_slots
        prior = (previous or {}).get(slot, {}) if not reset else {}
        prior_source = prior.get("source")
        candidates = (
            ("user_override", user_values.get(slot)),
            (prior_source, prior.get("value") if prior_source in {"user_override", "meeting_baseline"} else None),
            ("meeting_baseline", baseline.get(slot)),
            ("system_default", system_defaults.get(slot) if not reset else None),
        )
        value, source = None, "unspecified"
        for candidate_source, candidate in candidates:
            normalized = _normalize_slot_value(slot, candidate)
            if normalized is not None:
                value, source = normalized, candidate_source
                break
        result[slot] = {"value": value, "source": source}
    return result


SLOT_FIELDS = {"price_range": "filter_price_range", "category": "category", "efficacy": "filter_efficacy",
               "min_commission": "filter_min_commission", "min_sales": "filter_min_sales",
               "min_volume": "filter_min_volume", "sales_period": "filter_sales_period", "scenario": "selection_scenario"}
CATEGORY_FIELDS = ("category", "target_categories", "category_l1", "category_l2", "category_l3_list",
                   "sub_keywords", "sub_category", "ranking_keyword", "category_explicit")


def input_values(inp):
    values = {slot: getattr(inp, name) for slot, name in SLOT_FIELDS.items()
              if name in inp.model_fields_set and getattr(inp, name) not in (None, "")}
    if inp.price_is_default == "1":
        values.pop("price_range", None)
    if inp.category == "美妆全类" and inp.category_explicit != "1" and not inp.category_l2 and not inp.category_l3_list:
        values.pop("category", None)
    return values


def merge_run_input(inp, previous=None):
    from app.workflow.parse_request import extract_by_rules

    parsed = extract_by_rules(inp.selection_criteria)
    reset_slots = set(inp.reset_selection_slots) | set(parsed["reset_selection_slots"])
    reset_all = inp.reset_selection_all or parsed["reset_selection_all"]
    updates, values = {}, input_values(inp)
    past = previous or {}
    for slot, key in SLOT_FIELDS.items():
        reset = reset_all or slot in reset_slots
        value = values.get(slot)
        if slot == "category":
            explicit_category = value or inp.category_l2 or inp.category_l3_list or inp.sub_category
            if reset and not explicit_category:
                updates.update({k: RunInput.model_fields[k].get_default(call_default_factory=True) for k in CATEGORY_FIELDS})
                # Do not let the old free-text category be inferred a second time.
                updates["category_l1"] = "美妆护肤"
            elif not explicit_category and parsed.get("category_explicit") == "1":
                updates.update({k: parsed[k] for k in CATEGORY_FIELDS if k in parsed})
            elif not explicit_category and not reset:
                updates.update({k: past[k] for k in CATEGORY_FIELDS if k in past})
            continue
        parsed_value = parsed.get(key) if not (slot == "price_range" and parsed.get("price_is_default") == "1") else None
        if slot == "price_range" and value and parsed_value:
            current_band = _normalize_slot_value(slot, value)
            text_band = _normalize_slot_value(slot, parsed_value)
            if current_band and current_band.get("kind") == "single" and text_band and text_band.get("kind") != "single":
                updates[key] = parsed_value
                continue
        if not value and not reset and parsed_value:
            updates[key] = parsed_value
        elif not value and not reset and past.get(key) and not (slot == "price_range" and past.get("price_is_default") == "1"):
            updates[key] = past[key]
        elif reset and not value:
            updates[key] = ""
        if slot == "sales_period" and not reset and not inp.rank_period and past.get("rank_period") and not parsed.get("rank_period"):
            updates["rank_period"] = past["rank_period"]
        if slot == "sales_period" and reset and "rank_period" not in inp.model_fields_set:
            updates["rank_period"] = ""
    if updates.get("filter_price_range"):
        updates["price_is_default"] = ""
    return inp.model_copy(update={**updates, "reset_selection_slots": sorted(reset_slots), "reset_selection_all": reset_all})


# 类目白名单：表单/模型提取/free-text 的脏值一律收敛到这两个值，
# 绝不把“美妆榜单”“一周爆款”这类需求措辞直接传给蝉妈妈类目接口。
_CATEGORY_NOISE = [
    "榜单", "爆款", "推荐", "查看", "帮我", "一周", "近7日", "近7天",
    "近30日", "近30天", "近一个月", "商品", "类目", "选品", "的", "看看",
]


def normalize_category(raw: object) -> str:
    """任意类目措辞收敛到当前行业白名单。"""
    profile = get_profile()
    if profile.name == "beauty":
        from app.chanmama.taxonomy import FULL, legacy_category, legacy_scope
        scope = legacy_scope(raw)
        if str(raw or "").strip() == FULL or legacy_category(scope) in profile.subcategories:
            return legacy_category(scope)
    s = re.sub(r"\s+", "", str(raw or ""))
    for word in _CATEGORY_NOISE:
        s = s.replace(word, "")
    if s in profile.subcategories:
        return s
    for category, aliases in profile.category_aliases.items():
        if any(alias in s for alias in aliases):
            return category
    return profile.default_category


def normalize_target_categories(raw: object) -> str:
    """逗号分隔的多类目取第一个有效项并归一化；全空返回默认。"""
    text = str(raw or "")
    for part in re.split(r"[,，、;；]", text):
        part = part.strip()
        if part:
            return normalize_category(part)
    return get_profile().default_category

# 自测夹具：3 款虚构商品，仅供离线冒烟测试，绝不冒充真实运行结果
TEST_CANDIDATES_JSON = (SEEDS_DIR / "test_products.json").read_text(encoding="utf-8")
# 测试样例在使用时读取，让管理员激活的快照无需重启即可生效。


class RunInput(BaseModel):
    category: str = "美妆全类"
    category_l1: str = ""
    category_l2: list[str] | str = Field(default_factory=list)
    category_l3_list: list[str] = Field(default_factory=list)
    sub_keywords: list[str] = Field(default_factory=list)
    category_confidence: float | None = None
    selection_criteria: str = "近期榜单热销，按销量与佣金优先"
    brand: str = ""
    product_name: str = ""
    product_link: str = ""
    price: str = ""
    product_info: str = ""
    benchmark_1: str = ""
    benchmark_2: str = ""
    benchmark_3: str = ""
    finished_video: str = ""
    target_audience: str = ""
    chanmama_data: str = ""
    buyin_candidates: str = ""
    candidate_products: str = Field(default="")
    selection_table_data: str = ""
    data_source_mode: str = "sample"
    selection_api_key: str = ""
    delivery_edit_mode: str = "清单"
    target_categories: str = "美妆护肤, 彩妆香氛"
    filter_sales_period: str = ""
    filter_price_range: str = ""
    filter_efficacy: str = ""
    filter_min_commission: str = ""
    filter_min_sales: str = ""
    filter_min_volume: str = ""
    parent_run_id: int | None = Field(default=None, gt=0)
    reset_selection_slots: list[str] = Field(default_factory=list)
    reset_selection_all: bool = False
    selection_scenario: str = ""
    # resolved conditions/source metadata may be passed by the parser; excluded from legacy flat API fields.
    effective_selection_conditions: dict = Field(default_factory=dict)
    # "1" = 价格框里的值是系统按类目默认档填的，不是用户提的。
    # 后端看到它就按类目重新分档（用户改了类目也不会用错价格带）。
    price_is_default: str = ""
    # 细分品类词（口红/面膜/防晒…）：解析结果与数据来源说明共用
    sub_category: str = ""
    # "1" = 用户明确指定了类目（只查这一类）；空 = 没指定，查全美妆（护肤+彩妆）
    category_explicit: str = ""
    reference_brand: str = ""
    # 榜单锁定：canonical key（sales/hot/golden...）或中文榜单名；
    # 留空时从 selection_criteria / filter_sales_period 自动识别。
    product_rank: str = ""
    # v2.1 双口径：selection=达人选品排产（默认），trend=大盘趋势速览
    query_scope: str = "selection"
    selection_mode: Literal["single_stage", "two_stage"] = "single_stage"
    # 达人阶段只在达标候选内部调节排序：newbie/waist/head
    audience_stage: str = "newbie"
    video_rank: str = ""
    rank_period: str = ""
    promotion_window: str = ""  # 蝉妈妈已公布的大促窗口 YYYYMMDD-YYYYMMDD
    ranking_keyword: str = ""
    # 省积分护栏②：勾选后即使缓存过期也只读上次落盘的真实数据，
    # 只重跑大模型与看板渲染，0 蝉妈妈积分。
    reuse_cache: str = ""
    # 省积分护栏④：低余额二次确认通过后由前端回传 "1"，
    # 否则后端 409 拦下，避免员工误点把最后一点积分烧掉。
    allow_low_credit: str = ""

    def start_context(self) -> dict:
        """Coze Start 变量全集（含 YAML 里的别名映射）。"""
        d = self.model_dump()
        d.pop("effective_selection_conditions", None)
        d.pop("selection_mode", None)
        d["brand_name"] = self.brand
        d["product_catalog"] = self.buyin_candidates
        return d

    def candidate_json(self) -> str:
        """候选表来源优先级：candidate_products → selection_table_data。"""
        if self.candidate_products and self.candidate_products.strip():
            return self.candidate_products
        return self.selection_table_data or ""


def load_seed_candidates() -> str:
    """离线自测夹具（虚构数据，不用于生产运行）。"""
    return TEST_CANDIDATES_JSON


def load_snapshot_candidates() -> str:
    """测试样例模式使用的真实接口快照（非实时，来源已标注）。"""
    return settings.sample_file("sample_products.json").read_text(encoding="utf-8")


def parse_seed_file() -> list:
    return json.loads(load_snapshot_candidates())
