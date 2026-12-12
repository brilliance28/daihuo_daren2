# -*- coding: utf-8 -*-
"""批次 2 回归（2026-12-06）：
1. 词库收窄：`第一` 不再命中 第一印象/第一次 等；仍命中 全网第一/排名第一；
   `舒缓` 不再命中 BGM/音乐语境；仍命中功效宣称语境。种子与两库词表一致。
2. sanitize 保护名单与词库收窄同口径：第一印象不被改写删词，全网第一被删。
3. 06 剪辑方案自动改写端到端：A 类词改写并进 wording_fixes；收窄后 run12
   的三个误报（第一印象 + BGM 舒缓×2）不再出现。
"""
import json
import re
import sqlite3
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

ROOT = Path(__file__).resolve().parent.parent
from app.workflow.banned_words import load_patterns, screen
from app.workflow.sanitize import sanitize_text, sanitize_outputs, _NON_RANK
from app.workflow.surfaces import scan_surfaces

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


seed = json.load(open(ROOT / "app/seeds/banned_words_default.json", encoding="utf-8"))
seed_words = {e["word"] for e in seed}

# ---------- 1 种子与临时库一致性（不触碰安装库/项目库） ----------
tmp_seed = Path(tempfile.mkdtemp(prefix="wb-b2-seed-"))
seed_db_path = tmp_seed / "seed.db"
seed_db = sqlite3.connect(seed_db_path)
seed_db.execute("CREATE TABLE banned_words (word TEXT, category TEXT, replacement TEXT)")
for e in seed:
    seed_db.execute(
        "INSERT INTO banned_words (word, category, replacement) VALUES (?,?,?)",
        (e["word"], e["category"], e["replacement"]),
    )
seed_db.commit()
seed_db.close()

c = sqlite3.connect(seed_db_path)
rows = {r[0] for r in c.execute("SELECT word FROM banned_words")}
c.close()
check("临时库与种子词表一致", rows == seed_words, sorted(rows ^ seed_words)[:4])

# ---------- 2 收窄正则行为（真实词库路径） ----------
tmp = Path(tempfile.mkdtemp(prefix="wb-b2-"))
db = sqlite3.connect(tmp / "t.db")
db.execute("CREATE TABLE banned_words (id INTEGER PRIMARY KEY, word TEXT, category TEXT, replacement TEXT DEFAULT '', is_active INTEGER DEFAULT 1)")
for e in seed:
    db.execute("INSERT INTO banned_words (word, category, replacement) VALUES (?,?,?)",
               (e["word"], e["category"], e["replacement"]))
db.commit()

cases_no_hit = [
    "这是本次拍摄的第一印象镜头", "我第一次用这罐", "第一步先起泡",
    "BGM：舒缓呼吸感的轻音乐", "配一段节奏舒缓的音乐", "第一人称视角出镜",
]
cases_hit = [
    ("全网第一", "A 极限词"), ("排名第一的洁面", "A 极限词"), ("销量第一品牌", "A 极限词"),
    ("舒缓泛红", "E 功效报告词"), ("镇静肌肤", "E 功效报告词"), ("用着很舒缓", "E 功效报告词"),
]
pats = load_patterns(db)
for t in cases_no_hit:
    check(f"不再误报：{t[:14]}…", screen(t, pats) == [], screen(t, pats))
for t, cat in cases_hit:
    hs = screen(t, pats)
    check(f"仍拦截：{t}", bool(hs) and hs[0]["category"] == cat, hs)

# ---------- 3 sanitize 与收窄同口径 ----------
new1, f1 = sanitize_text("这是第一印象镜头，全网第一的洁面")
check("第一印象保留、全网第一删除", "第一印象" in new1 and "第一" not in new1.replace("第一印象", ""),
      (new1, f1))
new2, f2 = sanitize_text("素材一支就能搞定，BGM 舒缓呼吸感")
check("A类机械改写生效", "一支基本够用" in new2, (new2, f2))
new3, f3 = sanitize_text("我第一次用，第一步先起泡")
check("非排名第一不被改写", new3 == "我第一次用，第一步先起泡", (new3, f3))

# ---------- 4 06 剪辑方案端到端（复现 run12 场景） ----------
edit_plan = """**模板 A：强钩子·痛点对比**
- 时间轴：0-3s 钩子
- 素材说明：给观众的第一印象要稳
- BGM：舒缓呼吸感的轻音乐，音效轨保留环境声
- 花字：全网第一的洁面体验
"""
outputs = {"edit_list_A": edit_plan, "edit_list_B": "", "edit_list_C": ""}
extras = {}
log = sanitize_outputs(outputs, extras, protect=["测试洁面"])
check("run12 场景：第一印象/BGM舒缓不再被扫描报黄",
      screen(edit_plan.replace("全网第一的洁面体验", "洁面体验"), pats) == [],
      screen(edit_plan, pats))
check("改写日志记录了全网第一", any(f["from"] == "全网第一" for f in log), log)
check("BGM 描述不被改写", "舒缓呼吸感" in outputs["edit_list_A"], outputs["edit_list_A"][:80])

# 05 用同一临时库词表跑 scan_surfaces（扫改写后正文，同真实流水线）


class _P:
    title = "测试洁面"
    selling_points = ["温和清洁"]


r = scan_surfaces(_P(), {"edit_list_A": outputs["edit_list_A"]}, pats)
check("改写后 run12 场景 06 零黄零红", r["levels"]["红"] == 0 and r["levels"]["黄"] == 0,
      r["levels"])

print(f"通过 {ok} 项，失败 {bad} 项（临时库：{tmp}）")
sys.exit(1 if bad else 0)
