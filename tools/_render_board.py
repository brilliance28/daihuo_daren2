# -*- coding: utf-8 -*-
"""用最近一次运行结果重新渲染看板（离线、不消耗任何接口积分）。

历史 run 的结果 JSON 里，主推/备选可能来自早期「9 字段白名单」版本，
缺 sales_amount_7d / sales_volume_7d / author_count_7d / shop_name /
product_link 等结构化字段。本工具会按品名去本地 chanmama_cache 里回填
这些缺失字段（只读缓存、绝不出网），保证离线看板显示真实历史数值。
"""
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.board.render import render_board
from app.db.base import connect
from app.workflow.products import Product, _norm_title
from app.workflow.steps.select import Selection


def _candidate_index(conn) -> dict:
    """把 chanmama_cache 里的商品列表缓存汇总成 {规范化品名: 商品字典}。"""
    idx = {}
    try:
        rows = conn.execute(
            "SELECT payload_json FROM chanmama_cache ORDER BY fetched_at ASC"
        ).fetchall()
    except Exception:
        return idx
    for row in rows:
        try:
            payload = json.loads(row[0])
        except Exception:
            continue
        if not isinstance(payload, list):
            continue
        for item in payload:
            if not isinstance(item, dict):
                continue
            title = str(item.get("title") or "").strip()
            if not title:
                continue
            # 后写入的覆盖先写入的（fetched_at 升序遍历，最新缓存胜出）
            idx[_norm_title(title)] = item
    return idx


def _mk(d: dict, index: dict):
    fields = Product.__dataclass_fields__.keys()
    d = d or {}
    p = Product(**{k: v for k, v in d.items() if k in fields})
    cand = index.get(_norm_title(p.title))
    if cand:
        for k, v in cand.items():
            if k not in fields or v in (None, "", [], {}):
                continue
            if getattr(p, k) in (None, "", [], {}):
                setattr(p, k, v)
    return p


def main(run_id: int | None = None, out: str = "data/board_preview.html") -> int:
    db = Path(os.environ.get("LOCALAPPDATA", "")) / "美妆带货智能体工作台" / "data" / "workbench.db"
    if not db.exists():
        db = ROOT / "data" / "workbench.db"
    conn = connect(db)
    if run_id:
        row = conn.execute("SELECT result_json FROM runs WHERE id=?", (run_id,)).fetchone()
    else:
        row = conn.execute("SELECT result_json FROM runs ORDER BY id DESC LIMIT 1").fetchone()
    if not row:
        print("没有可用的运行记录")
        return 1
    result = json.loads(row[0])
    sel_d = result.get("selection") or {}
    index = _candidate_index(conn)

    primary = _mk(sel_d.get("primary"), index)
    backups = [_mk(b, index) for b in sel_d.get("backups") or []]
    sel = Selection(
        primary=primary,
        backups=backups,
        opportunities=sel_d.get("opportunities") or [],
        risks=sel_d.get("risks") or [],
        data_source=sel_d.get("data_source") or "",
    )
    filled = [
        k for k in ("sales_amount_7d", "sales_volume_7d", "author_count_7d",
                    "shop_name", "product_link", "price_status", "main_image")
        if getattr(primary, k) not in (None, "", [], {})
    ]
    out_obj = render_board(result, sel)
    target = ROOT / out
    target.write_text(out_obj["dashboard_html"], encoding="utf-8")
    print(f"已渲染：{target}（{len(out_obj['dashboard_html'])} 字符）")
    print(f"主推已具备字段：{'、'.join(filled) or '（无）'}")
    print(out_obj["guide_tip"])
    return 0


if __name__ == "__main__":
    rid = int(sys.argv[1]) if len(sys.argv) > 1 else None
    raise SystemExit(main(rid))
