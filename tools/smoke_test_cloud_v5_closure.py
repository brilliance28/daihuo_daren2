# -*- coding: utf-8 -*-
"""V5 云端交付闭环离线冒烟测试（0 联网、0 积分、全临时库）：
1. Fix-1 ①：5 镜逐镜拍摄表 Markdown 管道表格解析（action / pit 不再空列 —）+ 兜底非空；
2. Fix-1 ②：素材最大公约数 S1–S12 时间码精准映射（不再把 S5–S12 全夹死为 50-58s）；
3. Fix-1 ③：无图备选卡渲染紧凑 .no-img 样式且保留 img-ph 兼容；
4. Fix-2：两阶段确认定品后，具备视频模块权限时放行实时视频漏斗（不再死锁空缓存）；
5. 1 主 + 6 子按账号绑定独立蝉妈妈 Key、前缀清洗、掩码展示与回退主 Key；
6. 蝉选 MCP OAuth 2.1（动态注册 + PKCE + Refresh Token 自动续期）与候选品自动补价/双佣金 + 达人零手填一键定品。
"""
import json
import sys
import tempfile
import time
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

TMP = Path(tempfile.mkdtemp(prefix="wb-v5-closure-"))

import app.config as cfg  # noqa: E402

cfg.settings.data_dir = TMP
cfg.settings.db_path = TMP / "workbench.db"
cfg.settings.jwt_secret_file = TMP / ".jwt.key"
cfg.settings.fernet_key_file = TMP / ".fernet.key"

from app.admin import router as admin_router  # noqa: E402
from app.board import parse as board_parse  # noqa: E402
from app.board import render as board_render  # noqa: E402
from app.chanmama import client as cm  # noqa: E402
from app.chanmama import permissions as cm_perm  # noqa: E402
from app.chanmama import videos as cm_videos  # noqa: E402
from app.chanxuan import client as cx  # noqa: E402
from app.db.base import connect, ensure_schema  # noqa: E402
from app.workflow import confirmation, router as wf_router, run as wf_run  # noqa: E402
from app.workflow.inputs import RunInput, load_seed_candidates  # noqa: E402
from app.workflow.products import Product, parse_candidates  # noqa: E402
from app.workflow.steps.select import Selection  # noqa: E402
from tools.fake_llm import fake_chat  # noqa: E402

passed = failed = 0
failures: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    global passed, failed
    if ok:
        passed += 1
        print(f"PASS {name}")
    else:
        failed += 1
        print(f"FAIL {name} — {detail}")
        failures.append(f"{name}: {detail}")


conn = connect()
ensure_schema(conn)

# ============================================================ 1. Fix-1 看板 3 项修复验证
md_shooting = """## ① 拍摄核心四要点
- 光线：窗边柔光 45 度侧顺光
- 机位：胸上中近景固定三脚架

## ② 三套模板素材最大公约数核对
- S1 0-3s 泛红脸颊微距特写：服务模板A、B
- S2 3-15s 换季卡粉起皮痛点展示：服务模板A、B、C
- S3 15-35s 精华水乳上手推开质地流动性：服务模板A、B、C
- S4 35-50s 瓶身成分表与备案信息特写：服务模板B
- S5 50-58s 上脸吸收后水润光泽定格收口：服务模板A、B、C
- S6 15-35s 左右半脸涂抹前后水润度同机位对比：服务模板A
- S7 3-15s 化妆台空瓶与换季干痒困扰动作：服务模板C
- S8 35-50s 按压泵头出料细节特写：服务模板B、C
- S9 0-3s 成品好状态开场钩子回眸：服务模板C
- S10 全程补镜 日常通勤包内取出补涂镜头：服务模板C

## ④ 5 镜逐镜拍摄执行表
| 镜号 | 时间段 | 景别与机位 | 画面动作细节 | 服务模板 | 对应口播要点 | 拍摄避坑 |
| --- | --- | --- | --- | --- | --- | --- |
| 镜头1 | 0-3s | 面部特写 | 手指轻触泛红鼻翼并皱眉看镜头 | A、B、C | 换季脸干泛红别乱叠猛药 | 禁止加美颜磨皮滤镜 |
| 镜头2 | 3-15s | 中近景平视 | 展示卡粉鼻翼后拿起水乳套装 | A、B、C | 外油内干越补越干痛点 | 背景杂物清空对焦锁定面部 |
| 镜头3 | 15-35s | 手部微距转上脸 | 挤两泵水乳在手背推开展示清透水感 | A、B、C | 清爽水感质地一抹化水 | 动作连贯不跳剪保持同光线 |
| 镜头4 | 35-50s | 产品特写 | 瓶身正面平稳旋转展示质地与温和配方 | A、B、C | 日常早晚打底温和保湿 | 字迹清晰不反光不遮挡品名 |
| 镜头5 | 50-58s | 半身定格 | 双手持品贴脸微笑指向下方小黄车 | A、B、C | 点击下方链接看活动机制 | 口播不报未核实具体金额 |
"""

script_txt = """【时间段】0-3s
【画面与景别】面部特写
【花字与音效】换季干敏看过来
【纯口播台词】换季脸干容易泛红的姐妹先别划走。
【时间段】3-15s
【画面与景别】中近景
【花字与音效】越补越干
【纯口播台词】是不是涂什么都浮在表面吸收不进去。
【时间段】15-35s
【画面与景别】上脸特写
【花字与音效】清透好推开
【纯口播台词】这套丸美水乳我自己用下来肤感很清透。
【时间段】35-50s
【画面与景别】产品特写
【花字与音效】早晚打底
【纯口播台词】早八妆前打底服帖不搓泥。
【时间段】50-58s
【画面与景别】成品定格
【花字与音效】点下方看详情
【纯口播台词】平时爱卡粉的去下方链接看看活动机制。"""

segs = board_parse.parse_script(script_txt)
parsed_sh = board_parse.parse_shooting(md_shooting, segs)
check("Fix-1① Markdown表格5镜全部解析出动作与避坑",
      len(parsed_sh["shots"]) == 5
      and all(s.get("action") and s.get("pit") for s in parsed_sh["shots"]),
      str(parsed_sh["shots"]))

primary_p = Product(
    title="丸美四抗4.0水乳护肤套装", brand="丸美", category="美妆护肤",
    promotion_id="P" + "1" * 31, product_id="3632234840075719990",
    commission_rate="25%", cmm_commission="25%", sales_amount_7d="100w+",
    sales_volume_7d="1w~2.5w", author_count_7d=86,
    main_image="data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=",
)
backup_no_img = Product(
    title="WIS玻尿酸补水面膜贴片", brand="WIS", category="美妆护肤",
    promotion_id="P" + "2" * 31, commission_rate="20%", cmm_commission="20%",
    sales_amount_7d="50w~75w", sales_volume_7d="5000~1w", author_count_7d=42,
    main_image="",
)
sel_obj = Selection(primary=primary_p, backups=[backup_no_img])
board_res = board_render.render_board({
    "selection": {},
    "outputs": {
        "script_final": script_txt,
        "shooting_guide": md_shooting,
        "breakdown_report": "【开场钩子】\n样本做法：特写痛点\n迁移到本品：0-3s微距上脸",
        "template_a": "## 模板A\n- 0-3s 开场",
        "template_b": "## 模板B\n- 0-3s 开场",
        "template_c": "## 模板C\n- 0-3s 开场",
    },
    "data_source": {"mode": "chanmama", "source": "chanmama", "from_cache": False},
    "extras": {},
}, sel_obj)
html_out = board_res["dashboard_html"] if isinstance(board_res, dict) else str(board_res)

check("Fix-1① 看板渲染包含真实动作与避坑文本",
      "手指轻触泛红鼻翼并皱眉看镜头" in html_out and "禁止加美颜磨皮滤镜" in html_out)
check("Fix-1② S6/S7/S8/S9 未被错误夹死为 50-58s",
      "模板 A 专用（15-35s）" in html_out
      and "模板 C 专用（3-15s）" in html_out
      and "模板 B/C 共用（35-50s）" in html_out
      and "模板 C 专用（0-3s）" in html_out
      and "（0-58s 全程穿插）" in html_out)
check("Fix-1③ 无图备选渲染紧凑 no-img 样式且保留 img-ph",
      "good  no-img" in html_out or "no-img" in html_out and "img-ph" in html_out)


# ============================================================ 2. 1主+6子按账号绑定独立蝉妈妈Key
admin_row = admin_router.create_user(
    admin_router.UserCreateIn(username="boss_admin", password="Password123", role="admin"),
    {"id": 1, "username": "root", "role": "admin"},
    conn,
)
# 设置全局主 Key
with closing(connect()) as c2:
    cm_enc = admin_router.encrypt_secret("ak_main_global")
    c2.execute(
        "INSERT INTO api_keys (label, provider, base_url, model, key_encrypted, is_active)"
        " VALUES ('主账号Key', 'chanmama', '', '', ?, 0)",
        (cm_enc,),
    )
    c2.commit()

sub1 = admin_router.create_user(
    admin_router.UserCreateIn(
        username="daren_sub1", password="Password123", role="staff",
        chanmama_key="  CMM_API_KEY=ak_sub_one_key  ",
    ),
    {"id": admin_row["id"], "username": "boss_admin", "role": "admin"},
    conn,
)
sub2 = admin_router.create_user(
    admin_router.UserCreateIn(username="daren_sub2", password="Password123", role="staff"),
    {"id": admin_row["id"], "username": "boss_admin", "role": "admin"},
    conn,
)
admin_router.set_user_chanmama_key(
    sub2["id"],
    admin_router.UserChanmamaKeyIn(api_key="Bearer ak_sub_two_key"),
    {"id": admin_row["id"], "username": "boss_admin", "role": "admin"},
    conn,
)
sub3 = admin_router.create_user(
    admin_router.UserCreateIn(username="daren_sub3_fallback", password="Password123", role="staff"),
    {"id": admin_row["id"], "username": "boss_admin", "role": "admin"},
    conn,
)

with cm.user_key_context(sub1["id"]):
    k1, src1 = cm.resolve_key(conn)
with cm.user_key_context(sub2["id"]):
    k2, src2 = cm.resolve_key(conn)
with cm.user_key_context(sub3["id"]):
    k3, src3 = cm.resolve_key(conn)

check("子账号1独立Key自动清洗前缀并生效", k1 == "ak_sub_one_key" and "daren_sub1" in src1, f"{k1} / {src1}")
check("子账号2独立Key绑定生效", k2 == "ak_sub_two_key" and "daren_sub2" in src2, f"{k2} / {src2}")
check("未绑Key子账号3自动回退全局主Key", k3 == "ak_main_global" and src3 == "后台加密存储", f"{k3} / {src3}")

users_list = admin_router.list_users({"id": admin_row["id"], "role": "admin"}, conn)
users_dump = json.dumps(users_list, ensure_ascii=False)
check("账号列表仅返回掩码绝不泄露明文Key",
      "ak_sub_one_key" not in users_dump and "ak_sub_two_key" not in users_dump
      and any(u["username"] == "daren_sub1" and u["has_chanmama_key"] for u in users_list))


# ============================================================ 3. 蝉选 MCP OAuth 2.1 + 自动续期 + 自动补价补双佣
class _FakeResp:
    def __init__(self, status_code: int, body, headers: dict | None = None):
        self.status_code = status_code
        self._body = body
        self.headers = headers or {"content-type": "application/json"}
        self.text = body if isinstance(body, str) else json.dumps(body, ensure_ascii=False)

    def json(self):
        return json.loads(self.text) if isinstance(self._body, str) else self._body


oauth_calls = []


def fake_cx_http_post(url: str, **kwargs):
    oauth_calls.append(url)
    if url.endswith("/oauth/register"):
        return _FakeResp(201, {"client_id": "cx_dyn_client_01", "client_secret": ""})
    if url.endswith("/oauth/token"):
        data = kwargs.get("data") or {}
        if data.get("grant_type") == "authorization_code":
            return _FakeResp(200, {
                "access_token": "cx_tok_initial_1234",
                "refresh_token": "cx_ref_token_5678",
                "expires_in": 60,  # 触发 120s 临期自动续期
                "scope": "products_orders.read",
            })
        if data.get("grant_type") == "refresh_token":
            return _FakeResp(200, {
                "access_token": "cx_tok_refreshed_9999",
                "refresh_token": "cx_ref_token_rotated",
                "expires_in": 7200,
            })
    if url.endswith("/mcp"):
        rpc = kwargs.get("json") or {}
        method = rpc.get("method")
        auth_h = (kwargs.get("headers") or {}).get("Authorization", "")
        if method == "initialize":
            return _FakeResp(
                200,
                {"jsonrpc": "2.0", "id": 1, "result": {"protocolVersion": "2025-03-26"}},
                headers={"content-type": "application/json", "Mcp-Session-Id": "sess-cx-1"},
            )
        if method == "notifications/initialized":
            return _FakeResp(202, {})
        if method == "tools/call":
            # 验证已用自动续期后的新 token
            assert auth_h == "Bearer cx_tok_refreshed_9999", f"unexpected auth: {auth_h}"
            sse = 'event: message\ndata: ' + json.dumps({
                "jsonrpc": "2.0",
                "id": 2,
                "result": {
                    "structuredContent": {
                        "products": [
                            {
                                "name": "丸美四抗4.0水乳护肤套装紧致抗皱保湿",
                                "detail_url": "https://cx.chanxuan.com/item/3632234840075719990",
                                "price_yuan": 199.0,
                                "sales_7d": 18500,
                                "cos_ratio": 0.05,
                                "activity_cos_ratio": 0.30,
                                "jx_status": 2,
                                "total_stock": 860,
                                "activity_expire": "2027-06-30",
                            }
                        ]
                    }
                },
            }, ensure_ascii=False) + "\n\n"
            return _FakeResp(200, sse, headers={"content-type": "text/event-stream"})
    raise AssertionError(f"Unexpected URL: {url}")


started = cx.start_oauth(conn, "https://workbench.example.com/api/chanxuan/oauth/callback", http_post=fake_cx_http_post)
check("蝉选 OAuth 动态注册并生成 PKCE S256 授权链接",
      "code_challenge_method=S256" in started["authorize_url"]
      and "client_id=cx_dyn_client_01" in started["authorize_url"])

st_after = cx.complete_oauth_callback(conn, "auth_code_ok", started["state"], http_post=fake_cx_http_post)
check("蝉选 OAuth 回调加密落库且状态只回掩码",
      st_after["connected"] is True and "1234" in st_after["token_masked"]
      and "cx_tok_initial_1234" not in json.dumps(st_after))

cand_to_enrich = Product(
    title="丸美四抗4.0水乳护肤套装", brand="丸美", category="美妆护肤",
    promotion_id="M" + "9" * 31,
    product_link="https://haohuo.jinritemai.com/ecommerce/trade/detail/index.html?id=3632234840075719990",
    commission_rate="30%", cmm_commission="30%",
    sales_amount_7d="100w+", sales_volume_7d="1w~2.5w", author_count_7d=95,
)
enriched_n = cx.enrich_candidates(conn, [cand_to_enrich], http_post=fake_cx_http_post)
check("蝉选自动续期并补齐真实售价、公开佣金率、高佣落差与库存",
      enriched_n == 1
      and cand_to_enrich.actual_price == 199.0
      and cand_to_enrich.price == 199
      and cand_to_enrich.public_commission_rate == "5%"
      and cand_to_enrich.commission_gap_percentage_points == 25.0
      and cand_to_enrich.commission_gap_risk_level == "high"
      and cand_to_enrich.total_stock == 860,
      str(cand_to_enrich.as_dict()))

card_view = board_render._product_card(cand_to_enrich, "主推", True)
check("看板核对清单来源友好汉化为蝉选货盘",
      any(it.get("source_label") == "蝉选货盘" for it in card_view["manual_checklist"]),
      str(card_view["manual_checklist"]))


# ============================================================ 4. Fix-2 两阶段定品后放行实时视频漏斗 + 达人免手填一键确认
conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('data_source_mode', 'chanmama')")
conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('admission_gate_mode', 'warn')")
conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('basic_info_backfill', 'off')")
conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('chanmama_order_profile', 'off')")
conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('chanmama_channel_metrics', 'off')")
conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('chanmama_commerce_authors', 'off')")
conn.execute("INSERT OR REPLACE INTO api_keys (label, provider, model, is_active) VALUES ('mock-llm', 'mock', 'mock', 1)")
conn.commit()

# 为 sub1 的专属 Key 注入包含视频漏斗接口的权限快照
cm_perm.store_snapshot(conn, "ak_sub_one_key", {
    "rights": {"product_related_commerce_video_list": {}},
})

video_funnel_calls = []


def fake_video_funnel(mode, primary, db_conn, *, reuse_cache=False, **kw):
    video_funnel_calls.append({"mode": mode, "reuse_cache": reuse_cache, "key": cm.resolve_key(db_conn)[0]})
    return cm_videos.VideoBenchmarkResult(
        videos=[{"rank": 1, "title": "实测同款爆款视频", "video_id": "v1", "author": "美妆达人A",
                 "sales_range": "10w~25w", "duration": "42", "sample_level": "同款成交"}],
        source="chanmama_funnel",
        note="Tier 1 同款成交实测命中",
        stat_window="近7天",
        evidence="实测证据",
        method={},
    )


def fake_resolve_candidates(mode, inp, db_conn, **kw):
    shared = dict(
        category="美妆护肤", commission_rate="30%", search_commission_status="returned",
        chanxuan_commission_rate="30%", stat_period="week", activity_commission_rate=30,
        public_commission_amount="9.90", jx_status=2, activity_commission_source="jx_cos_ratio",
        sales_amount_7d="50000", video_count_7d=8, author_channel_sales_7d="50000",
        author_count_7d=6, shop_score=4.8, good_rate=99,
        detail_url="https://haohuo.jinritemai.com/ecommerce/trade/detail/index.html?id=3632234840075719990",
        service_guarantees=["运费险"],
    )
    p_main = Product("珀莱雅水感舒缓修护精华液", brand="珀莱雅", promotion_id="M" + "9" * 31, **shared)
    return cm.ChanmamaResult(products=[p_main], source="chanmama", from_cache=False, fetched_at=time.time(), note="实时")


async def _clean_fake_chat(cfg_obj, messages, **kwargs):
    res = await fake_chat(cfg_obj, messages, **kwargs)
    res.text = res.text.replace("到手价：189元", "活动以页面为准").replace("到手价：159元", "活动以页面为准")
    return res


with patch.object(cm, "credit_snapshot", return_value={"total": 200.0}), \
     patch.object(cm, "resolve_candidates", side_effect=fake_resolve_candidates), \
     patch.object(cx, "enrich_candidates", side_effect=lambda c, prods, **k: sum(1 for p in prods if cx.apply_chanxuan_item(p, {"price_yuan": 129.0, "cos_ratio": 0.20, "activity_cos_ratio": 0.35, "jx_status": 2}))), \
     patch.object(cm_videos, "resolve_product_video_funnel", side_effect=fake_video_funnel), \
     patch("app.llm.client.chat", side_effect=_clean_fake_chat):
    staff_user = {"id": sub1["id"], "username": "daren_sub1", "role": "staff"}
    created_run = wf_router.create_run(
        RunInput(selection_mode="two_stage", filter_price_range="50-200元", selection_scenario="短视频"),
        staff_user,
    )
    rid = created_run["run_id"]
    with wf_run._TASKS_LOCK:
        t1 = wf_run.TASKS.get(rid)
    if t1:
        t1.join(timeout=10)

    r_stage2 = conn.execute("SELECT status, error, selection_checkpoint_json FROM runs WHERE id = ?", (rid,)).fetchone()
    check("阶段1初筛到达 awaiting_confirmation",
          r_stage2["status"] == confirmation.AWAITING, f"{r_stage2['status']}: {r_stage2['error']}")
    cp = json.loads(r_stage2["selection_checkpoint_json"])
    cid = cp["candidates"][0]["candidate_id"]
    check("阶段2检查点已自动填好蝉选售价129元与20%公开佣金",
          cp["candidates"][0]["product"]["actual_price"] == 129.0
          and cp["candidates"][0]["product"]["public_commission_rate"] == "20%")

    # 达人零手填（verified_fields={}）直接一键确认定品！
    wf_router.confirm_selection(rid, wf_router.ConfirmSelectionIn(candidate_id=cid, verified_fields={}), staff_user)
    with wf_run._TASKS_LOCK:
        t2 = wf_run.TASKS.get(rid)
    if t2:
        t2.join(timeout=15)

    r_final = conn.execute("SELECT status, error, result_json FROM runs WHERE id = ?", (rid,)).fetchone()
    check("达人零手填一键确认定品并成功生成全案",
          r_final["status"] == "success", r_final["error"])
    check("Fix-2 两阶段定品后使用该达人专属Key且 reuse_cache=False 实时拉取爆款视频",
          len(video_funnel_calls) == 1
          and video_funnel_calls[0]["reuse_cache"] is False
          and video_funnel_calls[0]["key"] == "ak_sub_one_key",
          str(video_funnel_calls))


# ============================================================ 5. V6 同步四项增量闭环验证
from app.chanmama import router as cm_router  # noqa: E402
from app.workflow import admission  # noqa: E402

# 5.1 视频漏斗四处细节：中文网关键、空周期归一、跨日期窗口缓存命中、Tier 3 回写缓存
check("V6① 视频网关中文键 data.带货视频列表 兼容解析",
      len(cm_videos._extract_video_rows({"data": {"带货视频列表": [{"视频ID": "cn1", "视频标题": "修护精华实测"}]}})) == 1
      and len(cm_videos._extract_video_rows({"data": {"data": {"视频列表": [{"aweme_id": "cn2"}]}}})) == 1)

check("V6① 视频缓存键空周期与 auto 归一化为 week",
      cm_videos._cache_key("美妆", "commerce", "") == cm_videos._cache_key("美妆", "commerce", "week")
      and cm_videos._cache_key("美妆", "commerce", "auto") == cm_videos._cache_key("美妆", "commerce", "week"))

conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('chanmama_video_detail_limit', '0')")
conn.commit()

funnel_api_calls = []


def _fake_t3_post(cfg_obj, api_name, query_obj, timeout_s):
    funnel_api_calls.append(api_name)
    return {
        "code": 0,
        "data": {
            "带货视频列表": [
                {"视频ID": "v_t3_1", "视频标题": "换季敏感肌修护精华水乳实测", "达人昵称": "杭州美妆小鹿",
                 "销售额": "10w~25w", "销量": "1000~2500", "视频时长": 45},
            ]
        },
    }


class _FakeVideoClient:
    def _precise_category_id(self, *a, **kw):
        return "8"

    def _category_id(self, *a, **kw):
        return "8"


t3_primary = Product("修护精华水乳", brand="珀莱雅", category="美妆护肤")
t3_cache_key = "vmethod_t3_" + cm_videos._cache_key(cm_videos.video_search_keyword_from_product(t3_primary), "commerce", "week")

with cm.user_key_context(sub1["id"]), \
     patch.object(cm_videos, "_live_config", return_value={"base_url": "http://127.0.0.1:9", "api_key": "ak_sub_one_key"}):
    res_t3 = cm_videos.resolve_product_video_funnel(
        "chanmama",
        t3_primary,
        conn,
        client=_FakeVideoClient(),
        post_fn=_fake_t3_post,
        rank="commerce",
        period="",
        reuse_cache=False,
    )

t3_cache_row = cm._read_cache(conn, t3_cache_key)
check("V6① Tier 3 拉回美妆视频后回写 chanmama_cache 且 video_detail_limit=0 零详情调用",
      len(res_t3.videos) == 1 and res_t3.videos[0]["video_id"] == "v_t3_1"
      and t3_cache_row is not None and len(t3_cache_row["payload"]) == 1
      and cm_videos.VIDEO_DETAIL_API not in funnel_api_calls,
      f"videos={res_t3.videos} calls={funnel_api_calls}")

# 修改缓存内 stat_window 为历史日期，验证 _read_matching_video_cache 放宽跨日复用（exact=False 而非丢弃）
stale_win_payload = [dict(t3_cache_row["payload"][0], stat_window="2026-11-01 ~ 2026-11-07")]
cm.write_json_cache(conn, t3_cache_key, stale_win_payload, time.time(), 60)
matched_cache = cm_videos._read_matching_video_cache(conn, [t3_cache_key], 0.0, "2026-12-08 ~ 2026-12-14")
check("V6① 视频缓存跨统计日期窗口仍可复用（exact=False 不误丢）",
      matched_cache is not None and matched_cache.get("exact") is False and len(matched_cache["payload"]) == 1,
      str(matched_cache))

# 5.2 后台 videoDetailLimit = 0 零详情积分档位与防 || 2 吞零校验
admin_html_txt = (ROOT / "app" / "templates" / "admin.html").read_text(encoding="utf-8")
admin_js_txt = (ROOT / "app" / "static" / "admin.js").read_text(encoding="utf-8")
check('V6② 后台管理包含 videoDetailLimit=0 档位且 JS 不把 0 吞成 2',
      '<option value="0">' in admin_html_txt
      and 'Number($("videoDetailLimit").value || 2)' not in admin_js_txt
      and '$("videoDetailLimit").value === "" ? 2 : Number($("videoDetailLimit").value)' in admin_js_txt)

# 5.3 蝉选高佣生效态（jx_status==2）在 strict 准入闸下防误杀，同时无高佣低公开佣金仍严格拦截
p_cx_high = Product(
    "高佣定向爆款修护面霜", brand="珀莱雅", category="美妆护肤",
    actual_price=159.0, total_stock=500, search_commission_status="returned",
    public_commission_rate="5%", commission_rate="35%",
    activity_commission_rate=35.0, chanxuan_commission_rate="35%",
    jx_status=2, is_chanxuan_high_commission=True,
    commission_gap_percentage_points=30.0, commission_gap_risk_level="high",
    sales_amount_7d="50w~75w", author_channel_sales_7d="25w~50w",
)
adm_cx_ok = admission.evaluate_admission(
    p_cx_high, mode="chanmama", gate_mode="strict", min_commission=20.0, selection_v2=True,
)
check("V6③ 公开佣金5%+蝉选高佣35%(jx_status=2)在 strict 闸门放行且保留掉佣提醒",
      adm_cx_ok["blocked"] is False
      and any("蝉选高佣生效口径" in str(c.get("value", "")) for c in adm_cx_ok["checks"])
      and any("当前靠蝉选高佣" in r for r in adm_cx_ok["restrictions"]),
      str(adm_cx_ok))

p_low_only = Product(
    "纯低佣普通面霜", brand="某品牌", category="美妆护肤",
    actual_price=159.0, total_stock=500, search_commission_status="returned",
    public_commission_rate="5%", commission_rate="5%",
    jx_status=0, is_chanxuan_high_commission=False,
    sales_amount_7d="50w~75w", author_channel_sales_7d="25w~50w",
)
adm_low_block = admission.evaluate_admission(
    p_low_only, mode="chanmama", gate_mode="strict", min_commission=20.0, selection_v2=True,
)
check("V6③ 无蝉选高佣的5%低公开佣金商品在 strict 闸门仍严格阻断",
      adm_low_block["blocked"] is True,
      str(adm_low_block))

# 5.4 前端 29 三级美妆类目树接口 + 本地商品池 0 积分接口 + DOM 钩子校验
staff_actor = {"id": sub1["id"], "username": "daren_sub1", "role": "staff"}
tax_res = cm_router.chanmama_taxonomy(staff_actor)
check("V6④ /api/chanmama/taxonomy 返回 1->3->29 完整三级类目树",
      tax_res["total_leaves"] == 29
      and len(tax_res["branches"]) == 3
      and [b["leaf_count"] for b in tax_res["branches"]] == [11, 9, 9],
      str(tax_res.get("total_leaves")))

# 写入一条真实美妆商品缓存，验证 /api/chanmama/pool 0 积分读取并附带三级类目归属
cm._write_cache(conn, "pool_test_batch_1", [
    Product("韩束环肽修护贴片面膜", brand="韩束", category="美妆护肤-护肤品-面部护肤",
            product_id="P_POOL_01", promotion_id="M" + "8" * 31,
            actual_price=89.0, public_commission_rate="20%", activity_commission_rate=30.0,
            commission_rate="30%", sales_amount_7d="25w~50w", data_source="chanmama"),
], 60)
pool_res = cm_router.chanmama_local_pool(staff_actor)
check("V6④ /api/chanmama/pool 零积分读取真实缓存池并标注三级类目归属",
      pool_res["count"] >= 1
      and any(item["product_id"] == "P_POOL_01" and "面部护肤" in item.get("taxonomy_leaves", [])
              for item in pool_res["products"]),
      str(pool_res))

idx_html_txt = (ROOT / "app" / "templates" / "index.html").read_text(encoding="utf-8")
app_js_txt = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
check("V6④ 工作台模板与脚本已挂载 29 类目搜索、本地商品池抽屉与 0 分一键放宽重筛",
      all(hook in idx_html_txt for hook in ("subCategorySearch", "taxonomyLeafGrid", "poolDrawer", "relaxRerunBtn"))
      and all(fn in app_js_txt for fn in ("/api/chanmama/taxonomy", "/api/chanmama/pool", "relaxAndRerunZeroCredit")))

# 5.5 《美妆护肤完整品类总表.xlsx》四级词库、跨界电器黑名单、彩妆盘重名路径防撞与异地热更新脚本校验
from app.chanmama import taxonomy as cm_tax  # noqa: E402
from app.workflow import selection_plan as sel_plan  # noqa: E402

med_products = [
    Product("重组胶原蛋白敷料贴", category="面部护肤", public_commission_rate="25%", search_commission_status="returned", stat_period="week", sales_amount_7d="5w~10w"),
    Product("医用透明质酸敷料修复贴", category="面部护肤", public_commission_rate="25%", search_commission_status="returned", stat_period="week", sales_amount_7d="5w~10w"),
    Product("无菌液体敷料喷雾", category="面部护肤", public_commission_rate="25%", search_commission_status="returned", stat_period="week", sales_amount_7d="5w~10w"),
]
check("Excel① 胶原蛋白/透明质酸/液体敷料均命中「医用敷料」高危严审并在常规初筛默认隔离",
      all("医用敷料" in cm_tax.strict_categories(mp) for mp in med_products)
      and sel_plan.select_plan(med_products).exhausted)

junk_appliances = ["家用懒人甩脂机", "运动电子计步器", "家用远红外汗蒸袋", "浴室立式干身器", "发膜智能加热帽", "电动瘦身仪揉腹仪"]
check("Excel② 美容/美体电器下 6 类跨界杂项全部硬拦截（blocked=True）",
      all(cm_tax.product_taxonomy(Product(name, category="美妆工具/美容仪器 > 美容/美体电器"))[2] is True for name in junk_appliances))

_, leaves_face_palette, blk1 = cm_tax.product_taxonomy(
    Product("四色修容高光综合盘", category_path="美妆护肤 > 彩妆/香水 > 面部彩妆 > 彩妆盘")
)
_, leaves_set_palette, blk2 = cm_tax.product_taxonomy(
    Product("全套新手多用大彩盘", category_path="美妆护肤 > 彩妆/香水 > 彩妆套装类 > 彩妆盘")
)
parsed_palette = cm_tax.parse_beauty("想带一款新手好用的彩妆盘")
check("Excel③ 重名项「彩妆盘」按全路径精准绑定父级且单搜词同时覆盖双分支",
      not blk1 and leaves_face_palette == {"面部彩妆"}
      and not blk2 and leaves_set_palette == {"彩妆套装类"}
      and set(parsed_palette["category_l3_list"]) >= {"面部彩妆", "彩妆套装类"},
      f"face={leaves_face_palette}, set={leaves_set_palette}, parsed={parsed_palette}")

check("Excel④ 四级高频新词（次抛精华/眉毛雨衣/假睫毛/黑头仪/修眉刀）精准归位三级类目",
      "面部护肤" in cm_tax.parse_beauty("次抛精华")["category_l3_list"]
      and "眼部彩妆" in cm_tax.parse_beauty("眉毛雨衣")["category_l3_list"]
      and "美妆工具" in cm_tax.parse_beauty("假睫毛")["category_l3_list"]
      and "面部美容仪器" in cm_tax.parse_beauty("黑头仪")["category_l3_list"]
      and "美容/美体电器" in cm_tax.parse_beauty("电动修眉刀")["category_l3_list"])

check("异地公网测试与无感热更新不换网址脚本齐备",
      (ROOT / "启动异地公网测试.bat").is_file()
      and (ROOT / "热更新重启服务_网址不变.bat").is_file()
      and (ROOT / "tools" / "remote_test_ctl.py").is_file()
      and (ROOT / "docs" / "三人异地零服务器公网测试操作指南.md").is_file())

# 5.6 V6.1 Step 2.5（2.5A POST /api/chat 三档意图 + 10轮截断 + 增量改参 & 2.5B 左右分屏 DOM/脚本钩子）
import asyncio  # noqa: E402
from app.workflow import chat as wf_chat  # noqa: E402

r_chat = asyncio.run(wf_chat.run_advisor_chat(wf_chat.ChatRequestIn(
    messages=[wf_chat.ChatMessageIn(role="user", content="你好")],
)))
check("Step2.5A① 闲聊问候识别为 chat 意图且 extracted_params 为空不报错",
      r_chat["intent"] == "chat" and r_chat["extracted_params"] == {} and bool(r_chat["reply"]),
      str(r_chat))

r_explore = asyncio.run(wf_chat.run_advisor_chat(wf_chat.ChatRequestIn(
    messages=[wf_chat.ChatMessageIn(role="user", content="秋冬换季新手美妆号带什么好出单？")],
), chat_fn=lambda *a, **k: (_ for _ in ()).throw(RuntimeError("offline-rules"))))
check("Step2.5A② 选题咨询识别为 explore 意图并返回顾问建议",
      r_explore["intent"] == "explore" and bool(r_explore["reply"]),
      str(r_explore))

r_select = asyncio.run(wf_chat.run_advisor_chat(wf_chat.ChatRequestIn(
    messages=[wf_chat.ChatMessageIn(role="user", content="想带一款 100 元以内的敏感肌修护面霜，佣金 25% 以上")],
), chat_fn=lambda *a, **k: (_ for _ in ()).throw(RuntimeError("offline-rules"))))
check("Step2.5A③ 明确选品识别为 select 意图并精准提取护肤/价格/佣金",
      r_select["intent"] == "select"
      and r_select["extracted_params"].get("category") == "美妆护肤"
      and r_select["extracted_params"].get("filter_price_range") == "0-100元"
      and r_select["extracted_params"].get("filter_min_commission") == "25",
      str(r_select))

long_msgs = [wf_chat.ChatMessageIn(role="user" if i % 2 == 0 else "assistant", content=f"消息{i}") for i in range(24)]
long_msgs.append(wf_chat.ChatMessageIn(role="user", content="预算压到 80 元以内，不要面霜要防晒"))
r_inc = asyncio.run(wf_chat.run_advisor_chat(wf_chat.ChatRequestIn(
    messages=long_msgs,
    current_params={"category": "美妆护肤", "sub_category": "面霜", "filter_min_commission": "25"},
    in_split_mode=True,
), chat_fn=lambda *a, **k: (_ for _ in ()).throw(RuntimeError("offline-rules"))))
check("Step2.5A④ 分屏多轮补话『不要面霜要防晒』精准替换细分词、保留增量且截断最近 10 轮(20条)",
      r_inc["intent"] == "select"
      and r_inc["truncated_messages"] == 20
      and r_inc["extracted_params"].get("sub_category") == "防晒"
      and r_inc["extracted_params"].get("filter_price_range") == "0-80元"
      and "filter_min_commission" not in r_inc["extracted_params"],
      str(r_inc))

idx_v25 = (ROOT / "app" / "templates" / "index.html").read_text(encoding="utf-8")
js_v25 = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
css_v25 = (ROOT / "app" / "static" / "styles.css").read_text(encoding="utf-8")
check("Step2.5B⑤ 前端居中聊天 (.stage1-center) ↔ 左右分屏 (.stage1-split) 与增量高亮钩子完备",
      all(h in idx_v25 for h in ("stage1Shell", "stage1-center", "chatStream", "chatSendBtn", "newChatBtn", "toggleSplitBtn"))
      and all(h in js_v25 for h in ("/api/chat", "explore-to-select-btn", "applyIncrementalChatParams", "manualEditedSlots"))
      and ".stage1-shell.stage1-split" in css_v25 and ".slot-card.is-updated" in css_v25)

# ============================================================ 6. V7 双擎融合与四大独创能力闭环验证
import io  # noqa: E402
import zipfile  # noqa: E402
from app.feedback import router as fb_router  # noqa: E402
from app.history import router as hist_router  # noqa: E402
from app.toolbox import schemas as tb_schemas  # noqa: E402
from app.toolbox.service import Toolbox  # noqa: E402
from app.workflow import persona as wf_persona  # noqa: E402

# 6.1 统一玫瑰紫柔雾毛玻璃看板 + 历史旧看板自动升级 + 离线实拍滚屏提词器
board_tpl_src = (ROOT / "app" / "board" / "templates" / "board.html.j2").read_text(encoding="utf-8")
check("V7① 看板模板统一玫瑰紫柔雾主题且内置离线实拍滚屏提词器",
      "#C23B6D" in board_tpl_src
      and "#7C44B8" in board_tpl_src
      and "id=\"tpModal\"" in board_tpl_src
      and "id=\"teleprompterBtn\"" in board_tpl_src
      and "is-mirror" in board_tpl_src)

legacy_upgraded = hist_router._upgrade_legacy_board_theme(
    "<html><head><style>:root{--bg:#F8F7F4;}</style></head><body>ok</body></html>"
)
check("V7① 历史旧版看板打开时自动注入玫瑰紫柔雾玻璃主题补丁",
      "wb-v3-rose-theme" in legacy_upgraded and "#C23B6D" in legacy_upgraded)

# 6.2 独创③：达人专属人设声纹记忆舱（按登录账号独立持久化 + Prompt 注入护栏）
p_saved = wf_persona.save_user_persona(
    conn,
    sub1["id"],
    wf_persona.PersonaIn(
        archetype="ingredient",
        skin_type="混油敏肌",
        catchphrase="姐妹们先看质地",
        taboo_scene="不拍素颜淋水",
    ),
)
p_other = wf_persona.load_user_persona(conn, sub2["id"])
p_prompt = wf_persona.format_persona_prompt_block(p_saved)
check("V7② 达人专属人设声纹按账号隔离持久化并生成带合规红线护栏的 Prompt 块",
      p_saved["archetype"] == "ingredient"
      and p_saved["skin_type"] == "混油敏肌"
      and p_other["archetype"] == "default"
      and "成分配方实测派" in p_prompt
      and "姐妹们先看质地" in p_prompt
      and "严禁因人设夸大功效或改写价格" in p_prompt,
      str(p_saved))

# 6.3 三榜雷达后端服务自动绑定当前达人专属子账号 Key + 本地缓存 0 积分复用
tb_keys_seen = []


def _fake_tb_post(self_client, cfg_dict, api_name, query_dict, timeout_s=120, db_c=None):
    tb_keys_seen.append((api_name, cfg_dict.get("api_key"), cfg_dict.get("single_attempt")))
    return {
        "code": 0,
        "data": {
            "list": [
                {
                    "视频信息": {
                        "视频ID": "7388123456789012345",
                        "视频标题": "混油敏肌早八修护精华实测",
                        "抖音播放地址": "https://www.douyin.com/video/7388123456789012345",
                        "视频销量": "1000~2500",
                        "视频销售额": "10w~25w",
                        "点赞数": "2.3w",
                    },
                    "达人信息": {"达人名称": "杭州美妆实测姐"},
                    "带货商品信息": {"商品标题": "修护次抛精华液"},
                }
            ],
            "has_more": False,
        },
    }


tb_svc = Toolbox(conn, sub1["id"])
with patch.object(cm.ChanmamaClient, "_post", new=_fake_tb_post):
    tb_r1 = tb_svc.search(tb_schemas.VideoSearch(keyword="精华", days=7, source="commerce"))
    tb_r2 = tb_svc.search(tb_schemas.VideoSearch(keyword="精华", days=7, source="commerce"))
check("V7③ 三榜雷达使用当前达人专属子账号Key、单次不重试、二次请求 0 积分命中本地缓存",
      len(tb_keys_seen) == 1
      and tb_keys_seen[0][1] == "ak_sub_one_key"
      and tb_keys_seen[0][2] is True
      and tb_r1["cache_hit"] is False
      and tb_r2["cache_hit"] is True
      and tb_r2["estimated_cost"] == 0
      and len(tb_r2["items"]) == 1,
      f"calls={tb_keys_seen}, r1={tb_r1}, r2={tb_r2}")

# 6.4 剪映 Pro 导演版 7 轨分镜提词占位卡 + 免版权配乐音效 ZIP 导出（兼容 legacy 骨架版）
pro_resp = hist_router.download_jianying_pack(
    rid,
    plan="A",
    edition="professional",
    user={"id": sub1["id"], "username": "daren_sub1", "role": "staff", "must_change_password": False},
    conn=conn,
)
with zipfile.ZipFile(io.BytesIO(pro_resp.body)) as zpro:
    pro_names = zpro.namelist()
    pro_draft = json.loads(zpro.read("A/draft_content.json").decode("utf-8"))
check("V7④ 剪映 Pro 导演版导出含 7 轨时间轴、分镜提词占位卡 PNG、免版权配乐音效与一键导入脚本",
      pro_resp.status_code == 200
      and len(pro_draft.get("tracks") or []) == 7
      and any(n.endswith(".png") for n in pro_names)
      and any(n.endswith((".mp3", ".wav")) for n in pro_names)
      and any(n.endswith("一键导入本机剪映.bat") for n in pro_names)
      and any(n.endswith("镜头替换清单.csv") for n in pro_names),
      str(pro_names))

# 6.5 全局测试反馈接口（员工提交含截图、管理员查看与解决状态流转）
fb_created = fb_router.submit_feedback(
    fb_router.FeedbackIn(
        page_url="http://127.0.0.1:8765/",
        page_module="智选全案舱·阶段2",
        description="扫码核价二维码很清晰，建议支持键盘 Esc 关闭",
        screenshot_data="data:image/jpeg;base64,/9j/4AAQSkZJRg==",
        context_json={"stage": 2},
    ),
    user={"id": sub1["id"], "username": "daren_sub1", "role": "staff"},
    conn=conn,
)
fb_list = fb_router.list_feedback(page=1, page_size=20, status="open", admin={"id": 1, "role": "admin"}, conn=conn)
fb_patched = fb_router.patch_feedback_status(
    fb_created["id"],
    fb_router.StatusIn(status="resolved"),
    admin={"id": 1, "role": "admin"},
    conn=conn,
)
check("V7⑤ 全局测试反馈接口支持提交截图、管理员检索与标记已解决",
      fb_created["ok"] is True
      and fb_list["total"] >= 1
      and fb_patched["status"] == "resolved",
      f"created={fb_created}, list_total={fb_list['total']}, patched={fb_patched}")

# 6.6 前端双擎顶栏、三榜雷达舱、达人声纹舱、省分指南抽屉、扫码核价与全视口提词器钩子完备
studio_js = (ROOT / "app" / "static" / "studio-pro.js").read_text(encoding="utf-8")
qr_js = (ROOT / "app" / "static" / "product-qr.js").read_text(encoding="utf-8")
check("V7⑥ 前端双擎切换、三榜雷达、达人声纹、提词器、省分指南与扫码核价脚本钩子完备",
      all(h in idx_v25 for h in (
          "studioEngineSwitch", "radarWorkspace", "personaStudioPanel",
          "stage4TeleprompterBtn", "guideDrawer", "qrModal", "feedbackFab", "studio-pro.js", "product-qr.js",
      ))
      and all(h in studio_js for h in (
          "/api/toolbox/search/videos", "/api/toolbox/search/products", "/api/toolbox/authors/search",
          "/api/toolbox/authors/analyze", "/api/toolbox/video/storyboard", "/api/toolbox/video/rewrite",
          "/api/persona", "/api/feedback", "importFromRadar", "openStudioTeleprompter",
      ))
      and "WorkbenchProductQR" in qr_js)

conn.close()
print(f"\n通过 {passed} 项，失败 {failed} 项（全离线临时库，0 积分）")
if failures:
    print("失败明细：" + "；".join(failures))
sys.exit(1 if failed else 0)
