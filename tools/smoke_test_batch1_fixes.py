# -*- coding: utf-8 -*-
"""批次 1 修复回归（2026-12-06）：
1. 空违禁词防御：接口拒绝空词 + load_patterns 过滤空 pattern（防 re.compile('') 爆炸）
2. 05 拍摄执行：**一、xxx** 归一为 ## 级，五个子块完整解析
3. 佣金口径拆分：公开佣金=元、蝉选=率、confirmed 口径、状态标注
4. 准入闸：确认率<15% 才阻断，未核实只进商家清单（细则在 smoke_test_sop_v2）
5. prompts 不再写死「测试样例数据」
6. _dump_raw 原始响应落盘开关
"""
import json
import sqlite3
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.board import md as MD
from app.board import parse as P
from app.chanmama.client import _amount, _pct
from app.workflow.banned_words import load_patterns, screen
from app.workflow.products import Product, parse_candidates
from app.workflow import products as PRD
from app.workflow import prompts as PR

ok = 0
bad = 0


def check(name, cond, detail=""):
    global ok, bad
    if cond:
        ok += 1
        print("PASS", name)
    else:
        bad += 1
        print("FAIL", name, "--", str(detail)[:220])


# ---------- 1 空违禁词防御 ----------
tmp = Path(tempfile.mkdtemp(prefix="wb-b1-"))
db = sqlite3.connect(tmp / "t.db")
db.execute("CREATE TABLE banned_words (id INTEGER PRIMARY KEY AUTOINCREMENT, word TEXT, category TEXT, replacement TEXT DEFAULT '', is_active INTEGER DEFAULT 1)")
db.execute("INSERT INTO banned_words (word, category) VALUES ('', '医疗功效')")
db.execute("INSERT INTO banned_words (word, category) VALUES ('第一', '极限词')")
db.commit()
pats = load_patterns(db)
check("load_patterns 过滤空 pattern", len(pats) == 1 and pats[0]["pattern"] == "第一", pats)
hits = screen("这是第一印象的描述，很舒缓", pats)
check("空词不再逐字符命中", all(h["word"] for h in hits) and len(hits) <= 2, hits)
check("空 pattern screen 也不炸", screen("任意文本", [{"pattern": "", "category": "x", "replacement": ""}]) == [])

# ---------- 2 拍摄执行标题归一 ----------
check("bold 中文序号归一为 ##", MD.normalize_headings("**一、拍摄核心四要点**") == "## 一、拍摄核心四要点",
      MD.normalize_headings("**一、拍摄核心四要点**"))
check("bold（一）级保持 ###", MD.normalize_headings("**（一）室内自然光**").startswith("### "),
      MD.normalize_headings("**（一）室内自然光**"))
check("普通加粗仍为 ###", MD.normalize_headings("**核心提示**") == "### 核心提示")

shooting = """## 【CROXX洁面】拍摄执行

**一、拍摄核心四要点**
- 光线：全程使用正面柔光，避免顶光
- 机位：固定平视机位
- 收音：领夹麦
- 节奏：口播 58 秒五段

**二、三套剪辑骨架素材需求核对（按最大公约数一次拍齐）**
| 编号 | 素材内容 | 服务模板 |
| --- | --- | --- |
| 素材1 | 膏体挤出特写 | A、B、C |

**三、3个必拍镜头（硬性要求，缺一不可）**
① 镜头1：起泡特写 0-3s
② 镜头2：上脸按摩 3-8s
③ 镜头3：清水冲洗 8-15s

**四、5镜头分镜执行表**
- 镜头1：0-3s，画面起泡特写，台词开场钩子
"""
r = P.parse_shooting(shooting)
check("拍摄要点块恢复", len(r["points"]) == 4, r["points"])
check("素材表恢复", len(r["material_rows"]) == 1 and r["material_rows"][0]["tpl"] == "A、B、C", r["material_rows"])
check("必拍镜头恢复", len(r["must_shoot"]) == 3, r["must_shoot"])
check("逐镜表恢复", len(r["shots"]) >= 1, r["shots"])

# ---------- 3 佣金口径拆分 ----------
check("_amount 解析元", _amount("134.55") == "134.55" and _amount("5.00元") == "5")
check("_amount 拒绝非法", _amount("") == "" and _amount("abc") == "")
check("_pct 只认率", _pct("24") == "24%" and _pct("134.55") == "" and _pct("0") == "")

p = Product(title="测试洁面", brand="X", price=0, commission_rate="24%",
            cmm_commission="24%", chanxuan_commission_rate="24%",
            confirmed_commission_rate="24%", public_commission_amount="5",
            open_commission="5", open_commission_unit="元",
            commission_rate_status="已核实：蝉选佣金率")
check("facts_line 标注蝉选口径", "蝉选口径" in p.facts_line(), p.facts_line())

# Product 构造（parse_candidates 通路）：extra 字段透传
import json as _json
item = {"title": "测试洁面", "commission_rate": "24%", "chanxuan_commission_rate": "24%",
        "public_commission_amount": "5", "open_commission": "5",
        "open_commission_unit": "元", "cmm_commission": "24%",
        "commission_rate_status": "已核实：蝉选佣金率",
        "confirmed_commission_rate": "24%"}
built = parse_candidates(_json.dumps([item], ensure_ascii=False))
check("构造透传佣金字段", built and built[0].chanxuan_commission_rate == "24%"
      and built[0].public_commission_amount == "5"
      and built[0].confirmed_commission_rate == "24%",
      built[0] if built else None)

# ---------- 5 prompts 数据来源不再写死 ----------
sel_sys = PR.NODE_PROMPTS["auto_select"]["system"]
check("auto_select prompt 不再写死测试样例", "固定为" not in sel_sys
      and "蝉妈妈实时接口数据" in sel_sys and "测试样例数据" in sel_sys,
      "auto_select prompt 校验失败")
ana_sys = PR.NODE_PROMPTS["analyze"]["system"]
check("analyze prompt 数据来源不再写死", "当前为测试样例数据（接入蝉妈妈接口后自动实时同步官方榜单数据）" not in ana_sys
      and "原样沿用" in ana_sys, "analyze prompt 校验失败")

# ---------- 6 _dump_raw 落盘开关 ----------
from app.chanmama import client as CMC
import app.config as CFG
orig_dir = CFG.settings.data_dir
try:
    CFG.settings.data_dir = tmp
    conn2 = sqlite3.connect(tmp / "s.db")
    conn2.execute("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT)")
    conn2.execute("INSERT INTO settings VALUES ('debug_dump_raw','1')")
    conn2.commit()
    inst = CMC.ChanmamaClient()
    inst._dump_raw(conn2, "product_library_custom_search_product", {"keyword": "x"}, {"code": 0, "data": {}})
    dumps = list((tmp / "logs" / "raw").glob("*.json")) if (tmp / "logs" / "raw").exists() else []
    check("debug_dump_raw=1 落盘原始响应", len(dumps) == 1, dumps)
    if dumps:
        body = json.loads(dumps[0].read_text(encoding="utf-8"))
        check("落盘含 api 与 response 且无密钥字段", body.get("api") and "response" in body
              and "Authorization" not in json.dumps(body), list(body.keys()))
    conn2.execute("UPDATE settings SET value='0' WHERE key='debug_dump_raw'")
    conn2.commit()
    inst._dump_raw(conn2, "another_api", {}, {"code": 0})
    check("debug_dump_raw=0 不落盘", len(list((tmp / "logs" / "raw").glob("*.json"))) == 1)
    conn2.close()
finally:
    CFG.settings.data_dir = orig_dir

print(f"通过 {ok} 项，失败 {bad} 项（临时库：{tmp}）")
sys.exit(1 if bad else 0)
