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

from pydantic import BaseModel, Field

from app.config import settings
from app.industry_profiles import get_profile
from app.seeds import SEEDS_DIR

# 类目白名单：表单/模型提取/free-text 的脏值一律收敛到这两个值，
# 绝不把“美妆榜单”“一周爆款”这类需求措辞直接传给蝉妈妈类目接口。
_CATEGORY_NOISE = [
    "榜单", "爆款", "推荐", "查看", "帮我", "一周", "近7日", "近7天",
    "近30日", "近30天", "近一个月", "商品", "类目", "选品", "的", "看看",
]


def normalize_category(raw: object) -> str:
    """任意类目措辞收敛到当前行业白名单。"""
    profile = get_profile()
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
    category: str = "美妆护肤"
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
    # 达人阶段只在达标候选内部调节排序：newbie/waist/head
    audience_stage: str = "newbie"
    video_rank: str = ""
    rank_period: str = ""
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
