# -*- coding: utf-8 -*-
"""步骤 ② 自测：工作流链路（mock 模型，不联网）。

核心验证：用 Coze 里真实出现过的失败数据喂给链路——
自动选品 JSON 里备选写成 189/159 元、选品分析正文里也写错——
断言结构化绑定 + 价格修正 + 校验门禁把它们全部拦下/改回，
最终交付里只剩候选表真值 129/179/129。
"""
import asyncio
import json
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import app.config as cfg

TMP = Path(tempfile.mkdtemp(prefix="wb-step2-"))
cfg.settings.data_dir = TMP
cfg.settings.db_path = TMP / "workbench.db"
cfg.settings.jwt_secret_file = TMP / ".jwt.key"
cfg.settings.fernet_key_file = TMP / ".fernet.key"

from app.db.base import connect
from app.db.init_db import init_db
from app.llm.client import LLMResult
from app.workflow import validate as V
from app.workflow.validate import SEGMENT_LABELS, TOTAL_SECONDS, validate_run
from app.workflow.banned_words import load_patterns, screen
from app.workflow.inputs import RunInput, load_seed_candidates
from app.workflow.products import (
    CandidateError,
    override_with_candidates,
    parse_candidates,
)
from app.workflow.repair import repair_prices
from app.workflow.run import execute_run

passed = failed = 0


def check(name: str, ok: bool, detail: str = "") -> None:
    global passed, failed
    if ok:
        passed += 1
        print(f"PASS {name}")
    else:
        failed += 1
        print(f"FAIL {name} — {detail}")


# ---------------------------------------------------------------- 假模型
from tools.fake_llm import (  # noqa: E402
    DRAFT_WITH_BANNED,
    REPORT_WRONG_PRICES,
    SCRIPT_CLEAN,
    SELECT_JSON_WRONG_PRICES,
    fake_chat,
)


def main() -> int:
    init_db()
    conn = connect()
    # 激活 mock 模型配置（无 Key 即可跑）
    conn.execute("UPDATE api_keys SET is_active = 0")
    conn.execute(
        "INSERT INTO api_keys (label, provider, base_url, model, key_encrypted, is_active)"
        " VALUES ('Mock 测试', 'mock', '', 'mock', '', 1)"
    )
    conn.commit()

    # ---------- 单元：候选解析 ----------
    cands = parse_candidates(load_seed_candidates(), "珀莱雅")
    check("候选表解析出 3 款", len(cands) == 3, str(len(cands)))
    check("候选真值价格 129/179/129",
          [c.price for c in cands] == [129, 179, 129], str([c.price for c in cands]))
    check("主推全名含品牌", cands[0].full_name == "珀莱雅水感舒缓修护精华液", cands[0].full_name)

    # ---------- 单元：结构化覆盖 ----------
    llm_out = [
        {"product_name": "珀莱雅水感舒缓修护精华液", "price": "129"},
        {"product_name": "珀莱雅双抗紧致精华液", "price": "189"},
        {"product_name": "珀莱雅温和保湿眼霜", "price": "159"},
    ]
    fixed = override_with_candidates(llm_out, cands, "珀莱雅")
    check("结构化覆盖改回备选价",
          [p.price for p in fixed] == [129, 179, 129], str([p.price for p in fixed]))
    try:
        override_with_candidates(
            [{"product_name": "珀莱雅不存在的幻觉精华液", "price": "999"}], cands, "珀莱雅"
        )
        check("编造品名应抛错", False, "未抛错")
    except CandidateError:
        check("编造品名应抛错", True)

    # ---------- 单元：价格修正 ----------
    text, reps = repair_prices(REPORT_WRONG_PRICES, cands)
    check("修正把 189 改成 179", "到手价：179元" in text and "189元" not in text, text[:120])
    check("修正把 159 改成 129", text.count("到手价：129元") == 2, text[:200])
    check("修正记录可审计", len(reps) == 2, str(reps))
    check("价格区间 100-200元 不被误改", "100-200元" in text)
    no_prod, reps2 = repair_prices("到手价：999元（无品名归属）", cands)
    check("无品名归属的价格不动", no_prod == "到手价：999元（无品名归属）" and not reps2)

    # ---------- 单元：校验器 ----------
    outs_clean = {
        "selection_report": REPORT_WRONG_PRICES.replace("189元", "179元").replace("159元", "129元"),
        "script_final": SCRIPT_CLEAN,
        "shooting_guide": "主推商品：珀莱雅水感舒缓修护精华液，到手价：129元。",
        "edit_list_A": "片段5 50-58s 到手价：129元",
        "edit_list_B": "片段5 50-58s 到手价：129元",
        "edit_list_C": "片段5 50-58s 到手价：129元",
        "final_deliverable": "汇总",
    }
    check("干净输出校验通过", validate_run(outs_clean, "珀莱雅水感舒缓修护精华液", {129, 179}, primary_price=129) == [])
    bad = dict(outs_clean)
    bad["selection_report"] = "备选1：珀莱雅双抗紧致精华液，到手价：189元。"
    check("校验器抓改价 189", any("189" in i for i in validate_run(bad, "珀莱雅水感舒缓修护精华液", {129, 179})))
    bad2 = dict(outs_clean)
    bad2["breakdown_report"] = "总时长约 45 秒"
    check("校验器抓约 45 秒", any("45" in i for i in validate_run(bad2, "珀莱雅水感舒缓修护精华液", {129, 179})))
    bad3 = dict(outs_clean)
    bad3["script_final"] = "【0-3s】开头\n【3-15s】中段"
    check("校验器抓缺段", any("时间段" in i for i in validate_run(bad3, "珀莱雅水感舒缓修护精华液", {129, 179})))
    bad4 = dict(outs_clean)
    bad4["edit_list_A"] = "片段5 到手价：XXX元"
    check("校验器抓 XXX 元占位符", any("占位符" in i for i in validate_run(bad4, "珀莱雅水感舒缓修护精华液", {129, 179})))
    check("58s 五段常量", SEGMENT_LABELS == ["0-3s", "3-15s", "15-35s", "35-50s", "50-58s"]
          and TOTAL_SECONDS == 58)

    # ---------- 单元：违禁词初筛 ----------
    patterns = load_patterns(conn)
    check("词库播种 >=20 条", len(patterns) >= 20, str(len(patterns)))
    hits = screen("这是最有效的产品，还能祛痘", patterns)
    check("初筛命中 最有效/祛痘", len(hits) >= 2, str(hits))
    check("干净文本无命中", screen("这款精华液质地轻盈，适合日常使用", patterns) == [])

    # ---------- 全链路（假模型） ----------
    # 全链路自测用虚构夹具（与 fake_chat 输出一致），不碰真实快照
    from app.workflow.inputs import TEST_CANDIDATES_JSON
    inp = RunInput(category="美妆护肤", selection_criteria="近30天销量高、适合25-35岁抗初老",
                   candidate_products=TEST_CANDIDATES_JSON, reference_brand="珀莱雅")
    conn.execute("INSERT INTO runs (user_id, status, inputs_json) VALUES (1, 'running', '{}')")
    run_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
    conn.commit()
    conn.close()
    result = asyncio.run(execute_run(run_id, 1, inp, chat_fn=fake_chat))
    check("全链路状态 success", result["status"] == "success",
          f"{result.get('status')} {result.get('error', '')} {result.get('issues', '')}")
    sel = result.get("selection", {})
    check("结构化主推价 129", sel.get("primary", {}).get("price") == 129, str(sel.get("primary")))
    check("结构化备选价 179/129",
          [b["price"] for b in sel.get("backups", [])] == [179, 129],
          str(sel.get("backups")))
    fd = result.get("final_deliverable", "")
    check("终稿无 189/159", "189元" not in fd and "159元" not in fd)
    check("终稿含 179 与 129", "179元" in fd and "129元" in fd)
    check("修正记录非空", len(result.get("repairs", [])) >= 2, str(result.get("repairs")))
    check("校验问题为空", result.get("issues") == [], str(result.get("issues")))
    check("Token 有记账", result.get("total_tokens", 0) > 0, str(result.get("total_tokens")))
    check("三模板齐全",
          all(result["outputs"].get(k) for k in ("edit_list_A", "edit_list_B", "edit_list_C")))
    check("初筛命中被记录", len(result["outputs"].get("risk_hits", [])) >= 1,
          str(result["outputs"].get("risk_hits")))
    check("去违规词后无残留", result["outputs"].get("_compliance_remaining_hits") in (None, []))

    conn = connect()
    steps = conn.execute(
        "SELECT step, status FROM run_steps WHERE run_id = ?", (run_id,)
    ).fetchall()
    done = {r["step"]: r["status"] for r in steps}
    check("步骤全入库且成功",
          all(done.get(s) == "success" for s in
              ("auto_select", "analyze", "breakdown", "rewrite_script", "risk_screen",
               "compliance", "shooting", "templates", "aggregate")),
          str(done))
    row = conn.execute("SELECT status FROM runs WHERE id = ?", (run_id,)).fetchone()
    check("runs 表状态 success", row["status"] == "success", row["status"])
    conn.close()

    print(f"\n通过 {passed} 项，失败 {failed} 项（临时库：{TMP}）")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
