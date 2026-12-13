# -*- coding: utf-8 -*-
"""全局配置：全部用 pathlib 相对路径派生，禁止写死盘符或用户目录。

优先级：环境变量 > .env > 默认值。真实 API Key 不在这里，
只由管理员在后台录入（见 app/admin）。
"""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _path(name: str, default: Path, base: Path = ROOT) -> Path:
    value = os.environ.get(name, "").strip()
    path = Path(value).expanduser() if value else default
    return (base / path).resolve()


DATA_DIR = _path("WB_DATA_DIR", ROOT / "data")


class Settings:
    root: Path = ROOT
    data_dir: Path = DATA_DIR
    db_path: Path = _path("WB_DB_PATH", DATA_DIR / "workbench.db", DATA_DIR)
    bundled_seeds_dir: Path = ROOT / "app" / "seeds"
    sample_seeds_dir: Path = _path("WB_SAMPLE_SEEDS_DIR", bundled_seeds_dir)

    @property
    def cache_dir(self) -> Path:
        return self.resolve_cache_dir()

    def resolve_cache_dir(self, legacy_db_dir: Path | None = None) -> Path:
        # The raw-search replay file has historically lived alongside its SQLite DB.
        return _path("WB_CACHE_DIR", legacy_db_dir or self.db_path.parent, self.data_dir)

    @property
    def snapshot_dir(self) -> Path:
        return _path("WB_SNAPSHOT_DIR", self.data_dir / "samples", self.data_dir)

    @property
    def export_dir(self) -> Path:
        return _path("WB_EXPORT_DIR", self.data_dir / "logs" / "raw", self.data_dir)

    def sample_file(self, name: str) -> Path:
        candidate = self.sample_seeds_dir / name
        return candidate if candidate.is_file() else self.bundled_seeds_dir / name
    host: str = os.environ.get("HOST", "127.0.0.1")
    port: int = int(os.environ.get("PORT") or 0)
    jwt_secret_file: Path = DATA_DIR / ".jwt.key"
    fernet_key_file: Path = DATA_DIR / ".fernet.key"
    # 数据源默认：sample（测试样例模式）
    data_source_mode: str = os.environ.get("DATA_SOURCE_MODE", "sample")
    chanmama_cache_ttl_min: int = int(os.environ.get("CHANMAMA_CACHE_TTL_MIN", "60"))
    chanmama_order_profile: bool = os.environ.get("CHANMAMA_ORDER_PROFILE", "on").lower() == "on"
    chanmama_channel_metrics: bool = os.environ.get("CHANMAMA_CHANNEL_METRICS", "off").lower() == "on"
    chanmama_commerce_authors: bool = os.environ.get("CHANMAMA_COMMERCE_AUTHORS", "off").lower() == "on"
    selection_meeting_baseline_json: str = os.environ.get("WB_SELECTION_MEETING_BASELINE_JSON", "{}")
    selection_price_tolerance: float = 0.05
    selection_plan_b_price_tolerance: float = 0.15
    selection_plan_b_commission_pp: float = 5.0
    # No approved numeric meaning of ‘slightly below’: disabled unless configured.
    selection_plan_b_sales_shortfall: float = float(os.environ.get("WB_SELECTION_B_SALES_SHORTFALL", "0"))
    benchmark_creator_samples_json: str = os.environ.get("WB_BENCHMARK_CREATOR_SAMPLES_JSON", "[]")
    benchmark_fan_cutoffs: tuple[int, ...] = tuple(int(x) for x in os.environ.get(
        "WB_BENCHMARK_FAN_CUTOFFS", "10000,100000,500000").split(","))
    # LLM 调用默认超时与重试（步骤 ② 的工作流共用）
    llm_timeout_s: float = 180.0
    llm_max_retries: int = 2


settings = Settings()
