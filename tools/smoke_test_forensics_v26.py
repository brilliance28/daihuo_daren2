# -*- coding: utf-8 -*-
"""第26轮取证修复自测：原始报文落盘 / 清洗归零透视 / LLM 空消息异常类名。

全部使用临时目录与内存库，不调用蝉妈妈接口、不启动工作台、不触碰安装库。
"""
import asyncio
import json
import sqlite3
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.chanmama import client as cm  # noqa: E402
from app.llm import client as llm_client  # noqa: E402
from app.db.base import ensure_schema  # noqa: E402

passed = failed = 0


def check(name, ok, detail=""):
    global passed, failed
    if ok:
        passed += 1
        print("PASS", name)
    else:
        failed += 1
        print("FAIL", name, "—", str(detail)[:400])


TMP = Path(tempfile.mkdtemp(prefix="wb-v26-"))
conn = sqlite3.connect(":memory:")
conn.row_factory = sqlite3.Row
ensure_schema(conn)

# ---------- 1 清洗前落盘：时间戳/参数/原始列表/脱敏/原子覆盖 ----------
RAW = [
    {"商品的标题": "保湿贴片面膜20片", "蝉选佣金比例": "30.00",
     "周期内销售额": "100w+", "抖音商品地址": "https://x/1",
     "api_key": "ak_secret_should_be_redacted"},
    {"商品的标题": "面膜贴", "蝉选佣金比例": "20.00", "周期内销售额": "50w~100w"},
]
QUERY = {"multi_category_id": "8", "page": 1, "api_key": "ak_query_secret"}
path = cm._dump_last_raw_search(RAW, QUERY, conn)
check("落盘返回路径为 data/last_raw_search_products.json",
      path.endswith("last_raw_search_products.json"), path)
check("落盘文件确实存在", Path(path).exists(), path)
dumped = json.loads(Path(path).read_text(encoding="utf-8"))
check("落盘含时间戳", "dumped_at" in dumped and "T" in dumped["dumped_at"])
check("落盘api为真实接口名", dumped["api"] == "product_library_custom_search_product")
check("落盘原始条数正确", dumped["raw_count"] == 2)
check("落盘保留完整原始商品列表", len(dumped["products"]) == 2
      and dumped["products"][0]["商品的标题"] == "保湿贴片面膜20片")
check("落盘query脱敏Key", dumped["query"]["api_key"] == "***", dumped["query"])
check("落盘products脱敏Key", dumped["products"][0]["api_key"] == "***",
      dumped["products"][0])
check("落盘不含明文Key", "ak_secret_should_be_redacted" not in Path(path).read_text(encoding="utf-8"))
check("落盘无残留临时文件", not Path(path + ".tmp").exists())

# 原子覆盖：第二次落盘应整体替换，条数变更
path2 = cm._dump_last_raw_search(RAW[:1], {"page": 2}, conn)
dumped2 = json.loads(Path(path2).read_text(encoding="utf-8"))
check("落盘原子覆盖同路径", path2 == path and dumped2["raw_count"] == 1
      and dumped2["query"]["page"] == 2, dumped2)

# ---------- 2 清洗归零透视：rejected 计数 + 第1条键名 + 疑似字段原值 ----------
rejected = {"commission": 48, "sales": 2}
diag = cm._zero_candidate_diagnostic(RAW, rejected, 15.0, 25000.0, path)
check("透视含原始N与达标0", diag["raw_count"] == 2 and diag["qualified_count"] == 0, diag)
check("透视完整输出rejected字典", diag["rejected"] == {"commission": 48, "sales": 2}, diag)
check("透视含第1条完整键名列表",
      set(diag["first_product_keys"]) >= {"商品的标题", "蝉选佣金比例", "周期内销售额"},
      diag["first_product_keys"])
suspects = diag["first_product_suspect_fields"]
check("透视含疑似佣金字段原值", suspects.get("蝉选佣金比例") == "30.00", suspects)
check("透视含疑似销售额字段原值", suspects.get("周期内销售额") == "100w+", suspects)
check("透视含落盘路径", diag["raw_dump_path"] == path)

err = cm.CandidateFilterError("清洗归零", diag)
check("归零错误可被业务层识别", isinstance(err, cm.ChanmamaError) and err.detail == diag)

# ---------- 3 LLM 空消息异常带类名 ----------
def make_cfg():
    return llm_client.LLMConfig(provider="mockish", base_url="https://api-maas.teleai.com.cn/v1",
                                model="X", api_key="k", timeout_s=0.01, max_retries=0)


class _Ctx:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def post(self, *a, **k):
        raise TimeoutError()  # str 为空，模拟 httpx.ReadTimeout 空消息


orig_client = llm_client.httpx.AsyncClient
llm_client.httpx.AsyncClient = lambda **k: _Ctx()
try:
    try:
        asyncio.run(llm_client.chat(make_cfg(), [{"role": "user", "content": "hi"}]))
        check("空消息超时应抛LLMError", False, "未抛错")
    except llm_client.LLMError as ex:
        msg = str(ex)
        check("空消息超时带异常类名", "TimeoutError" in msg, msg)
        check("空消息超时不再空详情", "TimeoutError" in msg and "host=" in msg, msg)
finally:
    llm_client.httpx.AsyncClient = orig_client

# parse_request 降级提示同样带类名（用空消息异常走 chat_fn）
from app.workflow import parse_request as pr  # noqa: E402

async def boom(*a, **k):
    raise TimeoutError()

probe_db = sqlite3.connect(TMP / "probe.db")
probe_db.execute("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
with patch("app.db.base.connect", return_value=probe_db), patch("app.workflow.run.get_active_llm_config", return_value=make_cfg()):
    res = asyncio.run(pr.parse_request("帮我找面膜", chat_fn=boom))
check("提取降级走规则来源", res["source"] == "rules", res)
check("提取降级提示带异常类名", "TimeoutError" in res["note"], res["note"])

conn.close()
print(f"DONE passed={passed} failed={failed}")
sys.exit(1 if failed else 0)
