# -*- coding: utf-8 -*-
"""步骤 ④ 自测：看板渲染 + 前端工作台（假模型，不联网）。

验证点：
- 解析器：脚本五段切分（含重复标签、段名兜底）、拆解小节、拍摄表兜底。
- 渲染器：价格只取结构化 Product（KPI/SVG/表格），错价 189/159
  在任何位置都不出现；COPY_TXT 与脚本纯口播一致；radio 切换在；
  备选佣金真实显示。
- 全链路：假模型跑完后 result 自带 dashboard_html；经 HTTP 接口
  下载的看板与库里一致。
- 前端页面：/、/admin、/static/app.js、/static/admin.js 均 200。
"""
import asyncio
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import app.config as cfg

TMP = Path(tempfile.mkdtemp(prefix="wb-step4-"))
cfg.settings.data_dir = TMP
cfg.settings.db_path = TMP / "workbench.db"
cfg.settings.jwt_secret_file = TMP / ".jwt.key"
cfg.settings.fernet_key_file = TMP / ".fernet.key"

from app.board import parse as P  # noqa: E402
from app.board.render import render_board  # noqa: E402
from app.db.base import connect  # noqa: E402
from app.db.init_db import init_db  # noqa: E402
from app.workflow.inputs import RunInput  # noqa: E402
from app.workflow.products import Product  # noqa: E402
from app.workflow.run import execute_run  # noqa: E402
from app.workflow.steps.select import Selection  # noqa: E402
from app.workflow.parse_request import extract_by_rules, parse_request  # noqa: E402
from tools.fake_llm import SCRIPT_CLEAN, fake_chat  # noqa: E402

passed = failed = 0


def check(name: str, ok: bool, detail: str = "") -> None:
    global passed, failed
    if ok:
        passed += 1
        print(f"PASS {name}")
    else:
        failed += 1
        print(f"FAIL {name} — {detail}")


def _sel():
    return Selection(
        primary=Product(title="水感舒缓修护精华液", brand="珀莱雅", price=129,
                        commission_rate="25%", sales_growth="+42%",
                        selling_points=["温和修护泛红", "保湿舒缓"],
                        target_audience="25-35岁换季泛红人群",
                        selection_reason="销量高增长"),
        backups=[
            Product(title="双抗紧致精华液", brand="珀莱雅", price=179,
                    commission_rate="22%", selling_points=["抗初老紧致"]),
            Product(title="温和保湿眼霜", brand="珀莱雅", price=129,
                    commission_rate="26%", selling_points=["眼周保湿"]),
        ],
        opportunities=["换季修护需求旺盛"],
        risks=["不得宣称医疗功效"],
        data_source="样例数据",
    )


def _result():
    return {
        "selection": {"opportunities": ["换季修护需求旺盛"],
                      "risks": ["不得宣称医疗功效"], "data_source": "样例数据"},
        "outputs": {
            "breakdown_report": "【黄金前3秒钩子】泛红特写直击痛点\n【痛点与情绪推进】换季泛红焦虑\n【信任背书与产品切入】对比建立信任\n【转化话术与CTA】到手价 129 元\n【镜头与节奏占比】总时长固定为58秒（0-58s）\n【剪辑风格DNA】快切痛点",
            "script_final": SCRIPT_CLEAN,
            "shooting_guide": "主推商品：珀莱雅水感舒缓修护精华液，到手价：129元。\n拍摄核心四要点：光线自然、稳定三脚架、出镜自然、语速适中。\n镜头1 0-3s 景别与机位：特写固定 画面动作：聚焦泛红卡粉 对应口播：为什么涂再贵粉底还是斑驳？ 避坑：避免晃动\n镜头2 3-15s 景别与机位：中景侧面 画面动作：懊恼摸脸 对应口播：是不是换季一上粉底就卡粉？ 避坑：保持平视\n拍前准备清单：准备精华液、化妆台、补光灯。",
            "edit_list_A": "适用定位：痛点对比。\n片段 1（0-3s）泛红特写。\n片段 5（50-58s）到手价：129元。\n导出：1080p，30fps。",
            "edit_list_B": "适用定位：成分测评。\n片段 5（50-58s）到手价：129元。",
            "edit_list_C": "适用定位：情绪陪伴。\n片段 5（50-58s）到手价：129元。",
        },
        "repairs": ["selection_report：备选1 到手价 189 元 → 179 元（按候选表修正）"],
        "data_source": {"mode": "sample", "source": "sample",
                        "note": "当前为测试样例数据"},
    }


def main() -> int:
    # ---------- 解析器 ----------
    segs = P.parse_script(SCRIPT_CLEAN)
    check("脚本解析出 5 段", len(segs) == 5, str(len(segs)))
    check("脚本段标签顺序", [s["label"] for s in segs] ==
          ["0-3s", "3-15s", "15-35s", "35-50s", "50-58s"])
    check("脚本段名兜底", [s["title"] for s in segs] ==
          ["钩子", "痛点共鸣", "产品展示+效果对比", "卖点深化", "引导转化"])
    check("脚本首段口播", segs[0]["line"] == "为什么涂再贵粉底还是斑驳？", segs[0]["line"])
    check("脚本末段含到手价", "到手价：129元" in segs[4]["line"], segs[4]["line"])
    check("脚本段无残留括号", all("【" not in (s["line"] or "") for s in segs))
    titled = SCRIPT_CLEAN.replace("【0-3s】", "【0-3s 钩子】")
    check("带段名格式仍解析", P.parse_script(titled)[0]["title"] == "钩子",
          P.parse_script(titled)[0]["title"])
    bd = P.parse_breakdown("【黄金前3秒钩子】泛红特写\n【痛点推进】焦虑共鸣\n无标记文本")
    check("拆解按【】切小节", len(bd) == 2 and bd[0]["title"] == "黄金前3秒钩子", str(bd))
    check("拆解无标记兜底", P.parse_breakdown("纯文本拆解")[0]["title"] == "对标拆解")
    sh = P.parse_shooting(_result()["outputs"]["shooting_guide"], segs)
    check("拍摄解析出要点", any("光线自然" in (p.get("v") or "") for p in sh["points"]),
          str(sh["points"])[:80])
    check("拍摄解析出准备清单",
          any("补光灯" in (i.get("v") or "") for g in sh["prep"] for i in g["items"]),
          str(sh["prep"])[:80])
    check("拍摄表 5 行（解析 2 行 + 脚本补齐 3 行）", len(sh["shots"]) == 5,
          str(len(sh["shots"])))
    check("拍摄表时间段齐全", [s["time"] for s in sh["shots"]] ==
          ["0-3s", "3-15s", "15-35s", "35-50s", "50-58s"])
    check("段落切分", len(P.paragraphs("第一段。\n\n第二段。\n第三段。")) == 3)
    # ---------- 对话提需求：规则提取 ----------
    rq = extract_by_rules(
        "帮我做珀莱雅精华的抖音带货内容，25-35岁换季泛红修护保湿，"
        "100-200元，近30天销量高的，对标 https://www.douyin.com/video/12345")
    check("规则提取品牌", rq["reference_brand"] == "珀莱雅", rq["reference_brand"])
    check("规则提取价格区间", rq["filter_price_range"] == "100-200元", rq["filter_price_range"])
    check("规则提取年龄功效", "25-35岁" in rq["filter_efficacy"] and "泛红" in rq["filter_efficacy"],
          rq["filter_efficacy"])
    check("规则提取销量周期", rq["filter_sales_period"] == "近30日销量高增长",
          rq["filter_sales_period"])
    check("规则提取对标链接", rq["benchmark_1"] == "https://www.douyin.com/video/12345",
          rq["benchmark_1"])
    check("规则提取选品条件", "100-200元" in rq["selection_criteria"] and "25-35岁" in rq["selection_criteria"],
          rq["selection_criteria"])
    check("规则提取类目", rq["category"] == "美妆护肤", rq["category"])
    check("规则提取彩妆类目", extract_by_rules("做一期彩妆香氛内容")["category"] == "彩妆香氛")
    check("规则提取空输入不崩", extract_by_rules("")["category"] == "美妆护肤")

    # ---------- 渲染器 ----------
    board = render_board(_result(), _sel())
    html = board["dashboard_html"]
    check("看板非空", len(html) > 5000, str(len(html)))
    check("看板主推价 129", "129 元" in html)
    check("看板备选价 179", "179 元" in html)
    check("看板无错价 189/159", "189" not in html and "159" not in html)
    check("CSS 条形图渲染（替代固定 x=150 SVG）",
          'class="bars"' in html and 'class="track"' in html and 'class="fill"' in html, html[:200])
    check("条形图不含写死像素宽 SVG", 'width="258"' not in html)
    check("备选佣金真实显示", "22%" in html and "26%" in html)
    check("COPY_TXT 与脚本一致", "为什么涂再贵粉底还是斑驳？" in html
          and "珀莱雅水感舒缓修护精华液，到手价：129元" in html)
    check("三套方案标签切换在（data-g 契约）",
          'data-g="plan"' in html and 'class="tabs"' in html and 'class="pane' in html)
    check("拆解 6 小节在板", "黄金前3秒钩子" in html and "剪辑风格DNA" in html)
    check("58 秒在板", "0-58s" in html and "58秒" in html)
    check("guide_tip 完整", "129 元" in board["guide_tip"]
          and "58 秒" in board["guide_tip"], board["guide_tip"])
    check("看板 JS 双保险切换", "data-g" in html and "addEventListener" in html)
    check("看板零外部依赖", "http://" not in html and "https://" not in html
          and "<script src" not in html and "<link" not in html)
    # ---------- 对话提需求：模型路径与降级 ----------
    async def _fake_extract(cfg_, messages, **kwargs):
        from app.llm.client import LLMResult
        return LLMResult(
            text='{"category": "美妆护肤", "selection_criteria": "近30天销量高", '
                 '"reference_brand": "珀莱雅", "filter_price_range": "100-200元"}',
            prompt_tokens=5, completion_tokens=10, total_tokens=15,
            model="fake", provider="mock")

    import app.config as _cfg
    _cfg.settings.data_dir = TMP
    _cfg.settings.db_path = TMP / "workbench.db"
    from app.db.init_db import init_db as _init_db
    _init_db()
    _conn = connect()
    _conn.execute("UPDATE api_keys SET is_active = 0")
    _conn.execute(
        "INSERT INTO api_keys (label, provider, base_url, model, key_encrypted, is_active)"
        " VALUES ('Mock 测试', 'mock', '', 'mock', '', 1)")
    _conn.commit()
    _conn.close()
    res_llm = asyncio.run(parse_request("珀莱雅精华 100-200元", chat_fn=_fake_extract))
    check("模型提取走 llm", res_llm["source"] == "llm", res_llm["source"])
    check("模型提取字段为准", res_llm["params"]["reference_brand"] == "珀莱雅"
          and res_llm["params"]["filter_price_range"] == "100-200元",
          str(res_llm["params"]))
    res_bad = asyncio.run(parse_request("珀莱雅精华 100-200元", chat_fn=fake_chat))
    check("模型失败降级规则", res_bad["source"] == "rules", res_bad["source"])
    check("降级后仍提取品牌", res_bad["params"]["reference_brand"] == "珀莱雅",
          str(res_bad["params"]))

    # ---------- 全链路 + HTTP 下载 ----------
    # init_db 与 Mock 配置已在上面“模型路径”段建好，这里只复用。
    conn = connect()
    conn.execute("INSERT INTO runs (user_id, status, inputs_json) VALUES (1, 'running', '{}')")
    run_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
    conn.commit()
    conn.close()
    # 固定夹具：与 fake_chat 输出一致，避免用真实快照跑假模型
    from app.workflow.inputs import TEST_CANDIDATES_JSON
    inp = RunInput(candidate_products=TEST_CANDIDATES_JSON, reference_brand="珀莱雅")
    result = asyncio.run(execute_run(run_id, 1, inp, chat_fn=fake_chat))
    check("全链路 success", result["status"] == "success",
          f"{result.get('status')} {result.get('error', '')}")
    check("全链路自带看板", bool(result.get("dashboard_html")),
          f"len={len(result.get('dashboard_html') or '')}")
    check("全链路看板无错价", "189" not in (result.get("dashboard_html") or "")
          and "159" not in (result.get("dashboard_html") or ""))

    from fastapi.testclient import TestClient

    from app.main import app

    c = TestClient(app)
    for path, needle in [("/", "美妆带货智能体工作台"),
                         ("/admin", "后台管理"),
                         ("/static/app.js", "生成内容"),
                         ("/static/admin.js", "llm-configs"),
                         ("/static/styles.css", ".kpi")]:
        r = c.get(path)
        check(f"页面 {path} 200", r.status_code == 200, str(r.status_code))
        check(f"页面 {path} 内容", needle in r.text, r.text[:80])
    r = c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
    tok = r.json()["token"]
    h = {"Authorization": f"Bearer {tok}"}
    c.post("/api/auth/change-password",
           json={"old_password": "admin123", "new_password": "Admin2026!"}, headers=h)
    r = c.post("/api/auth/login", json={"username": "admin", "password": "Admin2026!"})
    h = {"Authorization": f"Bearer {r.json()['token']}"}
    b = c.get(f"/api/runs/{run_id}/board", headers=h)
    check("下载看板 200", b.status_code == 200, str(b.status_code))
    check("下载看板内容一致", b.text == result["dashboard_html"])
    check("下载看板含真值", "179 元" in b.text and "189" not in b.text)
    _cd = b.headers.get("content-disposition", "")
    check("下载文件名是中文报告名（RFC 5987）",
          "filename*=UTF-8''" in _cd and "%E5%B8%A6%E8%B4%A7%E5%85%A8%E6%A1%88" in _cd, _cd[:80])
    check("下载文件名保留 ASCII 回退", 'filename="board-run-' in _cd, _cd[:80])
    st = c.get("/api/chanmama/status", headers=h).json()
    check("蝉妈妈状态接口", st["mode"] == "sample", str(st))
    pr = c.post("/api/parse-request",
                json={"text": "帮我做珀莱雅精华的抖音带货，25-35岁换季泛红，100-200元"},
                headers=h).json()
    check("对话提取接口 200", pr["source"] in ("llm", "rules"), str(pr))
    check("对话提取接口填品牌", pr["params"]["reference_brand"] == "珀莱雅",
          str(pr["params"]))
    check("对话提取接口填价格", pr["params"]["filter_price_range"] == "100-200元",
          str(pr["params"]))
    check("前端含对话入口", "chatRequest" in c.get("/").text
          and "parseBtn" in c.get("/").text)
    check("前端含重试按钮", "retryBtn" in c.get("/").text)
    cfg_rows = c.get("/api/admin/llm-configs", headers=h).json()
    check("模型配置掩码字段", any("api_key_masked" in row for row in cfg_rows), str(cfg_rows)[:200])

    print(f"\n通过 {passed} 项，失败 {failed} 项（临时库：{TMP}）")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
