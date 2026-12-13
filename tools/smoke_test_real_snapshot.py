#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""真实快照样例的端到端自测（不联网、不耗积分、不用假数据冒充实时）。

用蝉妈妈官方 API 真实响应快照作为候选表，假模型只负责套模板，
所有商品事实由后端结构化对象注入。重点验证：
- 到手价缺失时显示“待核对”，不允许模型补写价格；
- 数据来源明确标注为“真实响应快照（非实时）”；
- 四关、达人号门槛、佣金冲突、达人分层、三版变体、多位置审查齐全。
"""
import asyncio
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import app.config as cfg

TMP = Path(tempfile.mkdtemp(prefix="wb-snapshot-"))
cfg.settings.data_dir = TMP
cfg.settings.db_path = TMP / "workbench.db"
cfg.settings.jwt_secret_file = TMP / ".jwt.key"
cfg.settings.fernet_key_file = TMP / ".fernet.key"

from app.db.base import connect  # noqa: E402
from app.db.init_db import init_db  # noqa: E402
from app.llm.client import LLMResult  # noqa: E402
from app.workflow.inputs import RunInput, load_snapshot_candidates  # noqa: E402
from app.workflow.products import parse_candidates  # noqa: E402
from app.workflow.rules import rank_candidates  # noqa: E402
from app.workflow.run import execute_run  # noqa: E402

passed = failed = 0


def check(name, ok, detail=""):
    global passed, failed
    if ok:
        passed += 1
        print(f"PASS {name}")
    else:
        failed += 1
        print(f"FAIL {name} — {detail}")


def main() -> int:
    init_db()
    conn = connect()
    conn.execute("UPDATE api_keys SET is_active = 0")
    conn.execute(
        "INSERT INTO api_keys (label, provider, base_url, model, key_encrypted, is_active)"
        " VALUES ('Mock', 'mock', '', 'mock', '', 1)"
    )
    conn.commit()

    products = parse_candidates(load_snapshot_candidates())
    ranked = rank_candidates(products)
    # v2.1 夹具同步：Mock 选品只能从硬准入达标池选择，不再挑无佣金/医疗词商品。
    from app.workflow import qualification
    gates = {p.full_name: g for p, g in ranked}
    qualified, _ = qualification.partition(products, gates)
    ranked = [(p, g) for p, g, _ in qualification.sort_for_stage(qualified, "newbie")]
    if not ranked:
        run_id = conn.execute("INSERT INTO runs (user_id,status,inputs_json) VALUES (1,'running','{}')").lastrowid
        conn.commit()
        conn.close()

        async def forbidden_model(*a, **k):
            raise AssertionError("旧快照缺少常规率，不得调模型")

        result = asyncio.run(execute_run(run_id, 1, RunInput(), chat_fn=forbidden_model))
        check("旧真实快照不以通用佣金率顶替常规率", result["status"] == "no_qualified_product")
        check("保留结构化诊断且不生成推广", result["rejection_distribution"].get("commission_missing", 0) > 0
              and not result.get("selection") and bool(result["suggestions"]))
        return int(bool(failed))
    primary, backups = ranked[0][0], [p for p, _ in ranked[1:3]]
    name = primary.full_name

    select = {
        "primary": {
            "product_name": name,
            "brand": primary.brand,
            "commission_rate": primary.commission_rate,
            "selling_points": primary.selling_points,
            "target_audience": "换季想省步骤的人",
            "selection_reason": "按四关确定性排序选出的主推",
        },
        "backups": [
            {"product_name": b.full_name, "selling_points": b.selling_points,
             "target_audience": "日常使用人群", "difference_from_primary": "价格带与竞争度不同"}
            for b in backups
        ],
        "opportunities": ["近7天销售额区间仍在高位", "存在竞争空位"],
        "risks": ["到手价待人工核对", "E 类词需报告兜底"],
        "data_source": "真实响应快照（非实时）",
    }

    script = "\n".join([
        f"【0-3s】开场\n【画面与景别】产品近景\n【花字】换季怎么少走弯路\n【纯口播台词】今天讲一支我自己在用的{name}。",
        "【3-15s】场景\n【画面与景别】日常桌面\n【花字】先看质地\n【纯口播台词】我更在意质地和上妆表现，不急着下结论。",
        "【15-35s】演示\n【画面与景别】涂抹过程\n【花字】过程镜头\n【纯口播台词】取一点在指腹推开，再看上脸的状态。",
        "【35-50s】深化\n【画面与景别】同条件对比\n【花字】个人感受\n【纯口播台词】涂完摸着软，上妆服帖，这就是我自己的体感。",
        "【50-58s】收口\n【画面与景别】收起产品\n【花字】理性选择\n【纯口播台词】到手价待核对，感兴趣可以自己看商品详情。",
    ])
    breakdown = (
        "【黄金前3秒钩子】直接说品名\n【痛点与情绪推进】换季选择困难\n"
        "【信任背书与产品切入】过程镜头证明\n【转化话术与CTA】中性引导\n"
        "【镜头与节奏占比】总时长 58 秒（0-58s）\n【剪辑风格DNA】节奏平稳"
    )
    shooting = (
        f"主推商品：{name}，到手价待核对。\n"
        "【拍摄核心四要点】同机位、同光线、锁白平衡、关美颜。\n"
        "P0 刚性镜头：质地特写、上脸展示、同条件对比、开箱与批号。\n"
        "镜头1 0-3s；镜头2 3-15s；镜头3 15-35s；镜头4 35-50s；镜头5 50-58s。"
    )
    tpl = ("适用定位：日常场景。\n片段1 0-3s；片段2 3-15s；片段3 15-35s；"
           "片段4 35-50s；片段5 50-58s。\n到手价待核对；导出 1080x1920，30fps。")

    async def chat(cfg_, messages):
        user = messages[-1]["content"]
        if user.startswith("请按系统提示词完成选品"):
            text = json.dumps(select, ensure_ascii=False)
        elif user.startswith("请按系统提示词，把以下自动选品输出整理成选品分析报告"):
            text = f"主推：{name}\n佣金率：{primary.commission_rate}\n近7日销售额区间：{primary.sales_amount_7d}\n选择理由：四关排序第一。"
        elif user.startswith("请按系统提示词，针对主推商品"):
            text = breakdown
        elif user.startswith("请按系统提示词，为主推商品"):
            text = script
        elif user.startswith("请审校以下口播脚本草稿"):
            text = json.dumps({"script_final": script, "compliance_changes": "已按无报告降级只留体感"}, ensure_ascii=False)
        elif user.startswith("请为以下脚本与商品输出拍摄提示"):
            text = shooting
        elif "模板A" in user or "模板B" in user or "模板C" in user:
            text = tpl
        else:
            text = "占位"
        return LLMResult(text=text, prompt_tokens=5, completion_tokens=5,
                         total_tokens=10, model="fake", provider="mock")

    conn.execute("INSERT INTO runs (user_id, status, inputs_json) VALUES (1, 'running', '{}')")
    run_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
    conn.commit()
    conn.close()

    result = asyncio.run(execute_run(run_id, 1, RunInput(), chat_fn=chat))
    check("真实快照全链路成功", result["status"] == "success",
          f"{result.get('status')} {result.get('error')} {result.get('issues')}")
    check("标注为快照非实时", "快照" in result.get("data_source", {}).get("note", ""),
          str(result.get("data_source")))
    check("到手价不臆造", result.get("selection", {}).get("primary", {}).get("price") == 0)
    check("主推品名来自结构化数据",
          result.get("selection", {}).get("primary", {}).get("full_name") == name)
    extras = result.get("extras") or {}
    check("四关结论齐全", len(extras.get("gates") or {}) >= 3)
    check("达人分层三档", len(extras.get("tiers") or []) == 3)
    check("三版脚本齐全", len(extras.get("variants") or {}) == 3)
    check("三版无连续8字重复", not extras.get("variant_overlap"), str(extras.get("variant_overlap")))
    check("多位置审查已执行", "红" in (extras.get("surfaces") or {}).get("summary", ""))
    check("看板已生成", bool(result.get("dashboard_html")))
    board = result.get("dashboard_html", "")
    check("看板标注待核对", "待核对" in board)
    check("看板含四关与分层", "分销四关" in board and "达人分层分派建议" in board)
    check("看板含三版与违规词审查", "一品三版脚本" in board and "违规词多位置审查" in board)
    check("终稿无虚构到手价数字", "到手价：129元" not in result.get("final_deliverable", ""))

    # The rendered HTML is asserted in memory; do not write workspace artifacts.

    print(f"\n通过 {passed} 项，失败 {failed} 项（临时库：{TMP}）")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
