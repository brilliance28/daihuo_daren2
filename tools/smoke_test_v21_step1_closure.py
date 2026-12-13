# -*- coding: utf-8 -*-
"""v2.1 第一步离线回归：真实结构的夹具、临时 SQLite 和假模型。"""
import asyncio
import json
import re
import sys
import tempfile
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.board.render import render_board
from app.chanmama import client as cm, videos
from app.config import settings
from app.db.base import connect
from app.db.init_db import init_db
from app.history.router import get_run
from app.llm.client import LLMResult
from app.workflow import prompts, run
from app.workflow.inputs import RunInput
from app.workflow.products import BACKUP_GUIDANCE, PRICE_GUIDANCE, Product
from app.workflow.sanitize import display_wording_names
from app.workflow.steps.select import Selection, fallback_reason, source_label
from tools.fake_llm import fake_chat

WINDOW = "近7天（T+1，统计窗口 2026-12-01 至 2026-12-07；区间近似值）"
MAIN = "VOODOO泰国进口蚕丝面膜"
OLD = "WIS初选面膜"
CODES = "edit list A/edit_list_B/Edit List C"


def run_offline(root):
    settings.data_dir = root
    settings.db_path = root / "workbench.db"
    settings.jwt_secret_file = root / ".jwt.key"
    settings.fernet_key_file = root / ".fernet.key"
    init_db()
    with closing(connect()) as conn, conn:
        conn.execute("UPDATE api_keys SET is_active=0")
        conn.execute("INSERT INTO api_keys (label,provider,base_url,model,key_encrypted,is_active) VALUES ('mock','mock','','mock','',1)")
        conn.execute("INSERT OR REPLACE INTO settings (key,value) VALUES ('data_source_mode','chanmama'), ('basic_info_backfill','off'), ('admission_gate_mode','warn')")
        run_id = conn.execute("INSERT INTO runs (user_id,status,inputs_json) VALUES (1,'running','{}')").lastrowid
        assert get_run(run_id, {"id": 1, "role": "admin"}, conn)["progress"]["completed"] == 0
    snapshot = []
    products = [
        Product(OLD, commission_rate="40%", author_count_7d=600, sales_amount_7d="5万~8万"),
        Product(MAIN, commission_rate="34.50%", author_count_7d=12, sales_amount_7d="3万~5万+", sales_volume_7d="800~1500件", stat_window=WINDOW),
        Product("备用面膜", commission_rate="25%", author_count_7d=18, sales_amount_7d="3万~5万"),
    ]
    for p in products:
        p.public_commission_rate = p.commission_rate
        p.chanxuan_commission_rate = p.commission_rate
        p.search_commission_status = "returned"
        p.stat_period = "week"
        p.actual_price = 129  # known for screening; fixture does not authorize an integer spoken price
        p.total_stock = 100
        p.filing_no = "TEST-FILING"

    async def chat(cfg, messages):
        user = messages[-1]["content"]
        if user.startswith("请按系统提示词，把以下自动选品"):
            assert MAIN in user and "蝉妈妈实时口径" in user and PRICE_GUIDANCE in messages[0]["content"]
            with closing(connect()) as conn, conn:
                snapshot.append(get_run(run_id, {"id": 1, "role": "admin"}, conn)["progress"])
            text = f"【主推商品】\n品名：{OLD}\n选择理由：旧理由\n【数据来源】\n测试样例数据"
        elif "candidate_products：" in user or user.startswith("请按系统提示词，从"):
            text = json.dumps({"primary": {"product_name": OLD}, "backups": [MAIN, "备用面膜"], "risks": ["实际到手价需待蝉妈妈接口同步后核对"], "data_source": "测试样例数据"}, ensure_ascii=False)
        else:
            model = await fake_chat(cfg, messages)
            text = model.text.replace("珀莱雅水感舒缓修护精华液", MAIN).replace("，到手价：129元", "")
        return LLMResult(text=text, prompt_tokens=1, completion_tokens=2, total_tokens=3, provider="mock", model="mock")

    video = videos.VideoBenchmarkResult(source="unavailable", note="本地夹具未提供视频")
    with patch.object(cm, "resolve_candidates", return_value=cm.ChanmamaResult(products, source="chanmama", note="实时夹具")), \
         patch.object(videos, "resolve_video_benchmarks", return_value=video), \
         patch("app.workflow.reproducibility.check_primary", return_value={}), \
         patch.object(run, "validate_run", return_value=[]), patch.object(run.script_variants, "overlap_issues", return_value=[]), \
         patch.object(run.script_variants, "variant_issues", return_value=[]), \
         patch.object(run.compliance_sanitize, "sanitize_outputs", return_value=[{"where": CODES, "from": "标记", "to": "规范"}]):
        result = asyncio.run(run.execute_run(run_id, 1, RunInput(), chat_fn=chat))
    assert result["status"] == "success", (result.get("error"), result.get("issues"))
    assert snapshot[0]["completed"] == 2 and snapshot[0]["total"] == 10, snapshot
    assert snapshot[0]["tokens"] == 3 and snapshot[0]["duration_ms"] >= 0
    with closing(connect()) as conn, conn:
        progress = get_run(run_id, {"id": 1, "role": "admin"}, conn)["progress"]
        assert progress["completed"] == progress["total"] == 10 and progress["tokens"] > 3
    reason = result["selection"]["primary"]["selection_reason"]
    assert all(v in reason for v in (OLD, "竞争度饱和", "34.50%", "12 位", "3万~5万+", "800~1500件")), reason
    assert "近7日销量" not in fallback_reason(Product("无销量"), OLD, [])
    final, html = result["final_deliverable"], result["dashboard_html"]
    assert f"【主推商品】\n品名：{MAIN}" in final and f"选择理由：{reason}" in final and reason in html
    assert "旧理由" not in final and "【数据来源】\n蝉妈妈实时口径" in final and "测试样例数据" not in final
    assert source_label("chanmama", "chanmama_cache", True) == source_label("replay", "chanmama_replay")
    assert "本地缓存口径" in source_label("chanmama", "chanmama_resume")
    assert "测试样例数据" == source_label("sample")
    assert PRICE_GUIDANCE in html and BACKUP_GUIDANCE in html and PRICE_GUIDANCE in final and BACKUP_GUIDANCE in final
    assert "接口同步后核对" not in final
    for text in (final, html):
        assert not re.search(r"edit[ _]+list[ _]+[abc]", text, re.I)
        assert all(label in text for label in ("红线词净化", "价格口径规范", "功效体感降级"))
    assert display_wording_names("edit_list_A/B/C") == "红线词净化 / 价格口径规范 / 功效体感降级"
    return html, products[1]


def check_layout(html):
    tpl = (ROOT / "app/board/templates/board.html.j2").read_text(encoding="utf-8")
    css = tpl.split("@media print{", 1)[1].split("</style>", 1)[0]
    assert ".pane{display:block !important}" in css and ".tabs{display:none !important}" in css
    assert "overflow:visible !important" in css and "max-height:none !important" in css
    assert re.search(r"\.print-pane-title\{[^}]*border-top", css) and "break-inside:auto" in css
    for label in ("模板 A", "模板 B", "模板 C", "脚本 A 版", "脚本 B 版", "脚本 C 版"):
        assert f'<h4 class="print-pane-title">{label}</h4>' in html, label
    for table, n in (("admission-table", 4), ("shots-table", 7), ("gate-table", 6), ("violation-table", 6)):
        match = re.search(rf'<table class="[^"]*{table}">\s*<colgroup>(.*?)</colgroup>', tpl, re.S)
        sizes = list(map(int, re.findall(r"width:(\d+)%", match[1])))
        assert len(sizes) == n and sum(sizes) == 100 and min(sizes) >= 7
    assert "运营复盘表" in html and f'<p id="selectionPeriod"><b>选品周期（只读）</b>：{WINDOW}</p>' in html
    assert all(x in html for x in ("发布后24小时", "发布后30天", 'id="reviewNode"', "localStorage.setItem", "\\uFEFF"))
    assert ".mh{display:flex;flex-wrap:wrap" in tpl and "flex:1 1 180px" in tpl
    home = (ROOT / "app/templates/index.html").read_text(encoding="utf-8")
    js = (ROOT / "app/static/app.js").read_text(encoding="utf-8")
    assert all(s not in home for s in ("候选商品 JSON", "加载当前候选表", "恢复样例默认"))
    assert all(s not in js for s in ("clearCandidatesBtn", "loadCandidatesBtn"))
    assert "您可以在下方「生成内容」表单中继续核对或补充细节条件，确认无误后再点击「生成内容」。" in js
    assert "已完成 ${statusProgress.completed} / ${statusProgress.total} 步" in js


def check_browser(folder, product):
    """可选真实浏览器回归：仅 file:// 页面，拦截外部请求。"""
    from playwright.sync_api import sync_playwright
    from app.workflow.rules import four_gates
    from tools.fake_llm import SCRIPT_CLEAN

    product.selection_reason = "离线布局夹具"
    result = {"data_source": {"mode": "replay"}, "outputs": {"script_final": SCRIPT_CLEAN, "shooting_guide": "镜头1 0-3s：手持产品，保持标签清楚。"}, "extras": {
        "variants": dict.fromkeys("ABC", SCRIPT_CLEAN), "gates": {product.full_name: four_gates(product)},
        "video_benchmarks": [{"title": "窄容器测试：较长的本地美妆带货爆款视频标题，不能被封面和状态压成竖排", "sample_level": "类目形式兜底"}],
        "surfaces": {"hits": [{"surface": "字幕", "word": "示例词", "category": "A", "judgement": "移除", "action": "不作无证功效承诺", "level": "高"}]},
        "admission": {"checks": [{"item": "商品备案", "value": "待核实", "status": "待核实", "action": "核对商品信息"}]},
    }}
    board = folder / "board.html"
    board.write_text(render_board(result, Selection(product))["dashboard_html"], encoding="utf-8")
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="msedge", args=["--disable-background-networking", "--no-first-run"])
        page = browser.new_page(viewport={"width": 340, "height": 950}, accept_downloads=True)
        page.route("**/*", lambda r: r.continue_() if r.request.url.startswith("file:") else r.abort())
        page.goto(board.as_uri())
        size = page.locator(".mcard .mt").first.evaluate("(e)=>[e.clientWidth,document.documentElement.clientWidth,document.documentElement.scrollWidth]")
        assert size[0] >= 170 and size[2] <= size[1] + 1, size
        page.locator("[data-view-btn=ops]").click()
        field = page.locator("#reviewNode")
        assert field.input_value() == "发布后24小时" and WINDOW in page.locator("#selectionPeriod").inner_text()
        field.select_option("发布后30天")
        page.reload()
        assert field.input_value() == "发布后30天"
        with page.expect_download() as download:
            page.locator("#exportReviewBtn").click()
        csv = download.value.path().read_bytes()
        assert csv.startswith(bytes.fromhex("efbbbf")) and all(x in csv.decode("utf-8-sig") for x in ("发布后30天", WINDOW))
        page.set_viewport_size({"width": 718, "height": 1000})
        page.emulate_media(media="print")
        assert page.locator(".print-pane-title:visible").count() == 6 and page.locator(".tabs:visible").count() == 0
        for table in ("admission-table", "shots-table", "gate-table", "violation-table"):
            widths = page.locator(f".{table} th").evaluate_all("es=>es.map(e=>Math.round(e.getBoundingClientRect().width))")
            assert widths and min(widths) >= 36, (table, widths)
        pdf = page.pdf(prefer_css_page_size=True)
        assert pdf.startswith(b"%PDF") and len(pdf) > 10000
        browser.close()
    print(f"PASS Edge 离线渲染：340px 无横向溢出，四表打印列宽、6 个标题、A4 PDF（{len(pdf)} 字节）与 BOM CSV")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="wb-v21-step1-") as directory:
        html, product = run_offline(Path(directory))
        check_layout(html)
        if "--browser" in sys.argv:
            check_browser(Path(directory), product)
    print("PASS v2.1 主推与交付、来源、离线进度、打印、复盘、接口口径、中文映射及首页收口")
