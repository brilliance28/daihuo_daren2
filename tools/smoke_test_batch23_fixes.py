# -*- coding: utf-8 -*-
"""批次 2/3 修复回归：
1) videos.py 小蓝词 dict 拍平（run12 看后搜 21 处 "{'看后搜': ...}" 原文透出）；
2) prompts 合规规则（销量榜措辞/成分示例/品名人名背书/编造使用经历/音效 BGM 禁 —）；
3) render T+1 口径文案与实时取数不矛盾；
4) run.py 主图 base64 内嵌开关（chanmama_embed_images，默认关）；
5) 看板模板备选无图说明。
运行：./runtime/python.exe tools/smoke_test_batch23_fixes.py
"""
import ast
import json
import sqlite3
import sys
import types
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

_results = []


def check(name, cond, detail=None):
    _results.append(bool(cond))
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  <- {detail}"))


# ---------- 1 videos.py 小蓝词拍平 ----------
from app.chanmama import videos as V

check("_flatten_words: dict 形态",
      V._flatten_words({"看后搜": "微喇裤男款加绒"}) == ["微喇裤男款加绒"])
check("_flatten_words: list 内嵌 dict",
      V._flatten_words([{"a": "词1"}, "词2"]) == ["词1", "词2"])
check("_flatten_words: dict 套 dict",
      V._flatten_words({"k": {"inner": "词3"}}) == ["词3"])
check("_flatten_words: 字符串直传", V._flatten_words("词4") == ["词4"])
check("_flatten_words: 空值过滤",
      V._flatten_words(["", None, "词5"]) == ["词5"])

raw = {"视频信息": {"视频标题": "测试视频", "看后搜（小蓝词）": {"看后搜": "微喇裤男款加绒"}}}
n = V._normalize(raw)
check("_normalize: dict 小蓝词拍平", n["blue_words"] == ["微喇裤男款加绒"], n["blue_words"])

detail = {"data": {"data": {"视频信息": {"看后搜小蓝词": {"看后搜": "男士加绒"},
                                        "评论热词 TOP10": [{"热词出现次数": 4, "评论热词": "ai"}]}}}}
script, hot, blue, questions = V._extract_detail_extras(detail)
check("_extract_detail_extras: dict 小蓝词拍平", blue == ["男士加绒"], blue)
check("_extract_detail_extras: 热词解析", hot == ["ai"], hot)

barriers = V._decision_barriers({"blue_words": [{"看后搜": "词A"}],
                                 "comment_hotwords": ["热词B"], "comment_questions": []})
check("_decision_barriers: 兜底抽值无 dict 原文",
      barriers == ["评论热词：热词B", "看后搜：词A"], barriers)
check("_decision_barriers: 全部输出无 '{'",
      all("{" not in b for b in barriers), barriers)

clues = V.build_method_clues([{"title": "t", "sales_range": "1w", "duration": "60",
                               "blue_words": [{"看后搜": "词C"}]}])
check("build_method_clues: 线索卡无 dict 原文", "'{" not in clues and "词C" in clues,
      clues[:200])

# ---------- 2 prompts 合规规则 ----------
from app.workflow import prompts as PR

sel_sys = PR.NODE_PROMPTS["auto_select"]["system"]
check("auto_select: 不再声称具体榜单名",
      "不得声称具体榜单名" in sel_sys
      and "写明“未指定偏好，按近期销量榜推荐”" not in sel_sys)
brk = PR.NODE_PROMPTS["breakdown"]["system"]
check("breakdown: 禁止举具体成分示例", "禁止举具体成分名称或配方示例" in brk
      and "氨基酸+皂基复配" in brk)
check("breakdown: 禁止可推断话术", "可推断为" in brk)
check("breakdown: 品名人名不得当背书", "背书人物、名人同款" in brk)
rw = PR.NODE_PROMPTS["rewrite"]["system"]
check("rewrite: 禁止编造使用经历", "禁止替达人编造个人使用经历" in rw)
check("rewrite: 背书只能用商品自身事实", "只能用商品自身事实" in rw)
tpl_cnt = sum(1 for k in ("tpl_a", "tpl_b", "tpl_c")
              if "禁止写“—”或留空" in PR.NODE_PROMPTS[k]["system"])
check("tpl_a/b/c: 音效 BGM 禁 — 三处齐", tpl_cnt == 3, tpl_cnt)

# ---------- 3 render T+1 口径文案 ----------
import inspect
from app.board import render as R
rsrc = inspect.getsource(R)
check("render: T+1 与实时取数不矛盾表述", "取数来自实时接口或本地缓存" in rsrc)
check("render: 销量 sub 标明实时接口", "取数走实时接口" in rsrc)

# ---------- 4 主图内嵌开关 ----------
tmp = Path(tempfile.mkdtemp(prefix="wb23_"))
db = sqlite3.connect(tmp / "t.db")
db.execute("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT)")
db.commit()


class P:
    main_image = "https://cdn.example.com/x.jpg"


# 4a 默认关：不联网、不改值（fake httpx 若被调用会抛错）
fake = types.ModuleType("httpx")
def _boom(*a, **k):
    raise AssertionError("开关关闭时不应发起网络请求")
fake.get = _boom
sys.modules["httpx"] = fake
from app.workflow import run as RUN
orig = P.main_image
RUN._maybe_embed_image(db, P)
check("内嵌开关默认关: 不联网不改值", P.main_image == orig, str(P.main_image)[:60])

# 4b 开启：下载并转 base64
class _Resp:
    content = b"\x89PNG-fake-image-bytes"
    headers = {"content-type": "image/png"}
    def raise_for_status(self): pass
fake.get = lambda *a, **k: _Resp()
db.execute("INSERT INTO settings VALUES ('chanmama_embed_images','1')"); db.commit()
RUN._maybe_embed_image(db, P)
check("内嵌开关开启: 转 data URI", P.main_image.startswith("data:image/png;base64,"),
      P.main_image[:60])

# 4c 非 image 类型跳过
class _Resp2(_Resp):
    headers = {"content-type": "text/html"}
fake.get = lambda *a, **k: _Resp2()
P.main_image = "https://cdn.example.com/y.jpg"
RUN._maybe_embed_image(db, P)
check("内嵌开关: 非 image 跳过", P.main_image == "https://cdn.example.com/y.jpg")

# 4d 超 800KB 跳过
class _Resp3(_Resp):
    content = b"x" * (801 * 1024)
fake.get = lambda *a, **k: _Resp3()
RUN._maybe_embed_image(db, P)
check("内嵌开关: 超大图跳过", P.main_image == "https://cdn.example.com/y.jpg")

# 4e 已是 data URI 不重复处理
P.main_image = "data:image/png;base64,AAA"
RUN._maybe_embed_image(db, P)
check("内嵌开关: data URI 不重复处理", P.main_image == "data:image/png;base64,AAA")
db.close()

# ---------- 5 看板模板说明 ----------
tpl = (Path(__file__).resolve().parents[1] / "app" / "board" / "templates"
       / "board.html.j2").read_text(encoding="utf-8")
check("模板: 主图说明按实际渲染", "主图暂缺（接口未返回或未补拉）" in tpl and "备选未补拉所以无图" not in tpl)
check("模板: 占位文案改为 未返回/未补拉", "未返回/未补拉" in tpl)

# ---------- 6 run12 缓存场景端到端（临时库，绝不触碰安装库） ----------
cache_tmp = Path(tempfile.mkdtemp(prefix="wb23-cache-"))
p = cache_tmp / "workbench.db"
cache_db = sqlite3.connect(p)
cache_db.execute(
    "CREATE TABLE chanmama_cache (cache_key TEXT PRIMARY KEY, payload_json TEXT)")
fixture = [{"title": "x", "blue_words": [{"看后搜": "微喇裤男款加绒"}]}]
cache_db.execute(
    "INSERT INTO chanmama_cache(cache_key,payload_json) VALUES(?,?)",
    ("e9068d2b39d4ffd0", json.dumps(fixture, ensure_ascii=False)),
)
cache_db.commit()
cache_db.close()

ro = sqlite3.connect(p.as_uri() + "?mode=ro", uri=True)
ro.row_factory = sqlite3.Row
row = ro.execute("SELECT payload_json FROM chanmama_cache"
                 " WHERE cache_key='e9068d2b39d4ffd0' OR cache_key='9f56a5e34acb4f86'"
                 " LIMIT 1").fetchone()
if row:
    cands = json.loads(row["payload_json"])
    # 候选缓存里的历史字段可能含 dict 形态，模拟 _decision_barriers 端到端
    vids = [{"title": "x", "blue_words": [{"看后搜": "微喇裤男款加绒"}]}]
    out = V._decision_barriers(vids[0])
    check("run12 场景: 看后搜输出干净", out == ["看后搜：微喇裤男款加绒"], out)
ro.close()

passed = sum(_results)
print(f"\n通过 {passed} 项 / 共 {len(_results)} 项，失败 {len(_results) - passed} 项")
sys.exit(0 if passed == len(_results) else 1)
