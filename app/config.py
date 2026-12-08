# -*- coding: utf-8 -*-
"""全局配置：全部用 pathlib 相对路径派生，禁止写死盘符或用户目录。

优先级：环境变量 > .env > 默认值。真实 API Key 不在这里，
只由管理员在后台录入（见 app/admin）。
"""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)


class Settings:
    root: Path = ROOT
    data_dir: Path = DATA_DIR
    db_path: Path = DATA_DIR / "workbench.db"
    host: str = os.environ.get("HOST", "127.0.0.1")
    port: int = int(os.environ.get("PORT") or 0)
    jwt_secret_file: Path = DATA_DIR / ".jwt.key"
    fernet_key_file: Path = DATA_DIR / ".fernet.key"
    # 数据源默认：sample（测试样例模式）
    data_source_mode: str = os.environ.get("DATA_SOURCE_MODE", "sample")
    chanmama_cache_ttl_min: int = int(os.environ.get("CHANMAMA_CACHE_TTL_MIN", "60"))
    # LLM 调用默认超时与重试（步骤 ② 的工作流共用）
    llm_timeout_s: float = 180.0
    llm_max_retries: int = 2


settings = Settings()
