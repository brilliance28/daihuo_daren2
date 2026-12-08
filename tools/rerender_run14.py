# -*- coding: utf-8 -*-
"""用修复后的校验/渲染代码，对第 14 轮已保存的产出做本地复检+重渲染看板。
不调用任何大模型与蝉妈妈接口：0 WorkBuddy token、0 蝉妈妈积分。"""
import json
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

DB = r"C:/Users/E~Shine/AppData/Local/美妆带货智能体工作台/data/workbench.db"
DESKTOP = Path(r"C:/Users/E~Shine/Desktop")
RUN_ID = 14

conn = sqlite3.connect(DB)
conn.row_factory = sqlite3.Row

# 1) 读第 14 轮结果与快照
row = conn.execute("select result_json from runs where id=?", (RUN_ID,)).fetchone()
result = json.loads(row["result_json"])
pull = conn.execute(
    "select products_json, basic_json from run_pulls where run_id<=? order by run_id desc limit 1", (RUN_ID,)
).fetchone()
candidates_raw = json.loads(pull["products_json"])
basic_map = json.loads(pull["basic_json"])

from app.workflow.products import Product
from app.workflow.steps.select import Selection
from app.workflow.run import _maybe_embed_image
from app.workflow.validate import check_main_name
from app.board.render import render_board, _download_name

# 2) 重建商品对象（含结构化字段）
def to_product(d: dict) -> Product:
    keep = {k: v for k, v in d.items() if k in Product.__dataclass_fields__}
    return Product(**keep)

candidates = [to_product(d) for d in candidates_raw]
sel_dict = result.get("selection") or {}
prim_info = sel_dict.get("primary") or {}
def _match(info: dict) -> Product | None:
    t = str(info.get("title") or "")
    br = str(info.get("brand") or "")
    for c in candidates:
        if t and (t in c.full_name or c.title in t):
            return c
    for c in candidates:
        if br and c.brand == br:
            return c
    return None

primary = _match(prim_info) or candidates[0]
sel_backups = [b for b in (sel_dict.get("backups") or []) if isinstance(b, dict)]
matched = [m for m in (_match(b) for b in sel_backups) if m and m is not primary]
backups = (matched + [c for c in candidates if c is not primary])[:2]

# 3) 基础信息回填（同 run.py 1a 逻辑）
for p in [primary, *backups]:
    b = basic_map.get(p.promotion_id) or {}
    for k in ("filing_no", "good_rate", "coupon_activity", "open_commission",
              "cmm_commission", "service_guarantees", "shop_score", "main_image",
              "product_link"):
        if b.get(k) not in (None, ""):
            setattr(p, k, b[k])
    if b.get("cmm_commission") and not p.commission_rate:
        p.chanxuan_commission_rate = b["cmm_commission"]
        p.commission_rate = b["cmm_commission"]
        p.confirmed_commission_rate = b["cmm_commission"]
        p.commission_rate_status = "已核实：蝉选佣金率（基础信息回填）"
    _maybe_embed_image(conn, p)

print("主推:", primary.full_name[:40], "| 图:", primary.main_image[:40])
for i, b_ in enumerate(backups, 1):
    print(f"备选{i}:", b_.full_name[:40], "| 图:", b_.main_image[:40])

# 4) 用修复后的校验器复检
outs = result.get("outputs") or {}
issues = []
for key in ("script_final", "shooting_guide"):
    t = outs.get(key) or ""
    if t:
        issues += check_main_name(t, primary.full_name, key)
print("复检 issues:", issues or "无 ✓")

# 5) 重渲染看板
board = render_board(result, Selection(primary=primary, backups=backups))
html = board["dashboard_html"]
name = _download_name(primary)
out = DESKTOP / name
out.write_text(html, encoding="utf-8")
print("看板已写出:", out, len(html), "字符, data:image:", html.count("data:image"))

# 6) 更新第 14 轮记录：状态改 success、错误清空、看板替换
result["dashboard_html"] = html
result["issues"] = issues
conn.execute(
    "update runs set status='success', error='', result_json=? where id=?",
    (json.dumps(result, ensure_ascii=False), RUN_ID),
)
conn.commit()
print("run 14 记录已更新为 success")
