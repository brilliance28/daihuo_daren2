# -*- coding: utf-8 -*-
"""看板解析 + 渲染冒烟测试：锁死历史踩过的 8 类 Bug。

覆盖：
1. Markdown 泄漏（`##`/`###`/`|---|`/`**` 原样吐进 HTML）；
2. 字典串泄漏（`{'热词出现次数': 4, '评论热词': 'ai'}` 直出）；
3. `【经典洁面】` 这类商品名被当成小节标题切断；
4. 口播脚本切割错位（残缺 `【纯`、`【时间段】`、「花字与音效」重复）；
5. 热词胶囊与时间轴段数；
6. 主推商品结构化字段在结果 JSON 里丢失（9 字段白名单）；
7. 准入闸必须明示审查对象；
8. CSS 类名冲突（`.good.main` 命中布局 `.main`）与固定宽度条形图回归。

全部离线，不消耗任何蝉妈妈积分。
"""
import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.board import md as MD  # noqa: E402
from app.board import parse as P  # noqa: E402
from app.board.render import render_board, _download_name  # noqa: E402
from app.workflow.products import Product, public_dict  # noqa: E402
from app.workflow.steps.select import Selection  # noqa: E402

passed = 0
failed = 0
notes: list[str] = []


def check(name: str, cond: bool, note: str = ""):
    global passed, failed
    if cond:
        passed += 1
    else:
        failed += 1
        notes.append(f"{name} {note}")


# ---------------------------------------------------------------- 1 Markdown
MD_SAMPLE = """## 一、拍摄分镜

**核心四要点：** 钩子要快、痛点要真。

| 模板 | 标准 | 是否满足 |
|---|---|---|
| A | 3 秒出钩子 | 满足 |
| B | 中段出质地 | 待补 |

### 镜头 1｜开场

- 景别：特写
- 细节：**不用美颜、不用滤镜**
- 时长：0-3s

---

正文里的 <script>alert(1)</script> 必须被转义。
"""
h = MD.to_html(MD_SAMPLE)
check("Markdown 标题不泄漏 ##/###", "##" not in h and "###" not in h, h[:120])
check("Markdown 表格分隔符不泄漏 |---|", "|---|" not in h and "---" not in h.replace("<!--", ""), h[:200])
check("Markdown 表格渲染成 table", "<table" in h and "<th" in h, h[:200])
check("Markdown 加粗渲染成 strong", "<strong>核心四要点：</strong>" in h, h[:200])
check("Markdown 列表渲染成 ul/li", "<ul" in h and "<li" in h, h[:200])
check("Markdown 分隔线渲染 hr", "<hr" in h, h[:200])
check("内联 HTML 被转义（零注入）", "<script>" not in h and "&lt;script&gt;" in h, h[:300])
check("行内 ** 不出现在纯文本单元格", "**" not in re.sub(r"<[^>]+>", "", h), "")


# ---------------------------------------------------------------- 2 口播脚本
SCRIPT = """## 58 秒口播脚本

【时间段】0-3s
【画面与景别】特写唇部干裂起皮，手指轻按
【花字与音效】花字：嘴唇干到起皮？；音效：玻璃碎裂
【纯口播台词】（急促）嘴唇干到一笑就裂？先别涂口红。

【时间段】3-15s
【画面与景别】中景，手持产品对准镜头旋转
【花字与音效】花字：一支唇油搞定
【纯口播台词】（好奇）我换成这支 PLIFT 唇部精华油。

【时间段】15-35s
【画面与景别】近景，涂抹前后对比
【花字与音效】花字：上嘴即化
【纯口播台词】（惊喜）上嘴真的就化了，不黏头发。

【时间段】35-50s
【画面与景别】特写，唇纹对比
【花字与音效】花字：唇纹淡了
【纯口播台词】（认真）坚持一周，唇纹是真的淡。

【时间段】50-58s
【画面与景别】中景，产品与购物车同框
【花字与音效】花字：点左下角
【纯口播台词】（热情）点左下角，活动还在。
"""
segs = P.parse_script(SCRIPT)
check("口播脚本解析出 5 段", len(segs) == 5, str([s["label"] for s in segs]))
check("口播时间段顺序正确",
      [s["label"] for s in segs] == ["0-3s", "3-15s", "15-35s", "35-50s", "50-58s"],
      str([s["label"] for s in segs]))
check("口播台词无残缺括号",
      all("【" not in s["line"] and "【" not in s["shot"] and "【" not in s["overlay"] for s in segs),
      str([s["line"] for s in segs]))
check("口播台词不含字段标签文字",
      all(not re.search(r"时间段|画面与景别|纯口播台词|花字与音效", s["line"]) for s in segs),
      str([s["line"] for s in segs]))
check("花字与音效不重复输出",
      all("音效" not in s["overlay"] for s in segs), str([s["overlay"] for s in segs]))
check("音效独立成 field", segs[0]["sound"].strip() != "", segs[0]["sound"])
check("语气标签被剥离成胶囊", segs[0]["tone"] == "急促", segs[0]["tone"])
check("台词正文保留", "裂" in segs[0]["line"], segs[0]["line"])
check("段标题不吞下一行画面内容",
      "手指轻按" not in segs[0]["title"], segs[0]["title"])

# 「一品三版」写法：`【0-3s】钩子` 形式
VAR = """【A｜强钩子版】
【0-3s】钩子｜不叠加快闪字幕
【画面与景别】特写
【纯口播台词】（急）干到裂？
【3-15s】痛点
【画面与景别】中景
【纯口播台词】我换了它。
【15-35s】产品展示+效果对比
【画面与景别】近景
【纯口播台词】质地很轻。
【35-50s】卖点深化
【画面与景别】特写
【纯口播台词】洗完不紧绷。
【50-58s】引导转化
【画面与景别】中景
【纯口播台词】点左下角。
"""
pv = P.parse_variant(VAR)
check("一品三版解析出 5 段", len(pv["segments"]) == 5, str(len(pv["segments"])))
check("一品三版段序正确",
      [s["label"] for s in pv["segments"]] == ["0-3s", "3-15s", "15-35s", "35-50s", "50-58s"],
      str([s["label"] for s in pv["segments"]]))
check("一品三版花字去重前缀", "钩子" not in (pv["segments"][0]["overlay"] or ""),
      pv["segments"][0]["overlay"])


# ---------------------------------------------------------------- 3 拆解切分
BREAKDOWN = """【开场钩子】
样本做法：前 0.8 秒直接给唇部干裂特写，配「干到一笑就裂」的口播，不做自我介绍。
应用到 freeplus/芙丽芳丝【经典洁面】芙丽芳丝洗面奶氨基酸净润洗面霜温和清洁保湿100g 的做法：把「裂」换成「紧绷拔干」，用洗脸后立刻起皮的特写替代。

【产品切入时机】
样本做法：第 3 秒手持产品入镜，边转边讲质地。
应用到 freeplus/芙丽芳丝【经典洁面】芙丽芳丝洗面奶氨基酸净润洗面霜温和清洁保湿100g 的做法：第 3 秒挤出膏体在手心打圈。
"""
bd = P.parse_breakdown(BREAKDOWN)
titles = [s["title"] for s in bd]
check("拆解只认独立成行的【标题】", len(bd) == 2, str(titles))
check("商品名里的【经典洁面】不被切成小节",
      not any(t in ("经典洁面",) for t in titles), str(titles))
check("拆解双栏 sample 非空", all(s["sample"].strip() for s in bd), str([s["sample"][:20] for s in bd]))
check("拆解双栏 apply 非空", all(s["apply"].strip() for s in bd), str([s["apply"][:20] for s in bd]))
check("拆解 apply 非空且不含双栏标记",
      "应用到" not in bd[0]["apply"] and "做法：" not in bd[0]["apply"], bd[0]["apply"][:60])
check("拆解 sample 不夹杂 apply 文本", "应用到" not in bd[0]["sample"], bd[0]["sample"][:60])


# ---------------------------------------------------------------- 4 热词
v_dict = {"comment_hotwords": ["{'热词出现次数': 4, '评论热词': 'ai'}"]}
hw = P.parse_hotwords(v_dict)
check("字典串热词被解析", hw and hw[0]["word"] == "ai" and hw[0]["count"] == 4, str(hw))
check("热词不再原样吐出字典串",
      all("热词出现次数" not in h["word"] for h in hw), str(hw))
v_list = {"comment_hotword_counts": [{"word": "干裂", "count": 9}, {"word": "唇纹", "count": 3}]}
hw2 = P.parse_hotwords(v_list)
check("结构化成对热词优先", [x["word"] for x in hw2] == ["干裂", "唇纹"], str(hw2))


# ---------------------------------------------------------------- 5 剪辑方案
EDIT = """# 强钩子痛点对比剪辑清单（模板A）

## 一、适用定位

- **适配品类**：洁面
- **目标人群**：敏感肌

## 二、5 片段剪辑时间轴明细

**片段1（0-3s）**
- 时间段：0-3s
- 画面处理：固定机位近景，肌肤纹理特写
- 花字标注：花字"洗完不紧绷？"
- 音效 BGM：轻快 BGM 起拍

**片段2（3-15s）**
- 时间段：3-15s
- 画面处理：中景，洗脸场景
- 花字标注：花字"洗完拔干"
- 音效 BGM：擦脸摩擦声

## 三、剪映工程轨道与参数

- **主视频轨**：五段依次铺设

## 四、导出规格

- 分辨率：1080×1920
"""

EDIT2 = """## 二、5 片段剪辑时间轴明细

### 片段1｜0-3s 开场钩子
- 画面：特写唇部

### 片段2｜3-15s 产品切入
- 画面：手持产品
"""
ep1 = P.parse_edit_plan(EDIT)
ep2 = P.parse_edit_plan(EDIT2)
check("剪辑方案兼容 **片段N（x-y）** 写法", len(ep1["segments"]) == 2, str(len(ep1["segments"])))
check("剪辑方案兼容 ### 片段N｜x-y 写法", len(ep2["segments"]) == 2, str(len(ep2["segments"])))
check("剪辑片段带时间段", [s["time"] for s in ep1["segments"]] == ["0-3s", "3-15s"],
      str([s["time"] for s in ep1["segments"]]))
check("剪辑片段拆出画面/花字/音效",
      all(s["scene"] and s["overlay"] and s["sound"] for s in ep1["segments"]),
      str(ep1["segments"][0]))
check("剪辑方案解析出剪映参数", len(ep1["jianying"]) >= 1, str(len(ep1["jianying"])))
check("剪辑方案解析出导出规格", len(ep1["export"]) >= 1, str(ep1["export"]))
check("剪辑方案片段标题干净", all("**" not in s["title"] and "###" not in s["title"]
                                for s in ep1["segments"] + ep2["segments"]),
      str([s["title"] for s in ep2["segments"]]))


# ---------------------------------------------------------------- 6 字段序列化
p = Product(
    title="PLIFT-唇部精华油", brand="PLIFT", price=0, commission_rate="26.4%",
    sales_amount_7d="50w~100w", sales_volume_7d="5000~1w", author_count_7d=425,
    shop_name="PLIFT官方旗舰店", product_link="https://haohuo.jinritemai.com/x?id=1",
    main_image="https://p3.douyinpic.com/a.jpeg", price_status="缺失：接口未返回到手价",
    video_count_7d=38, live_count_7d=12, promotion_id="P1",
)
pd = public_dict(p)
for k in ("sales_amount_7d", "sales_volume_7d", "author_count_7d", "shop_name",
          "product_link", "main_image", "price_status", "full_name"):
    check(f"序列化保留 {k}", pd.get(k) not in (None, "", [], {}), str(pd.get(k)))
run_src = (ROOT / "app" / "workflow" / "run.py").read_text(encoding="utf-8")
check("run.py 不再用 9 字段白名单拼 selection",
      '"commission_rate": sel.primary.commission_rate,' not in run_src, "")
check("run.py 使用 product_public 序列化", "product_public(sel.primary)" in run_src, "")
check("基础信息补拉：两阶段只补主推，旧流程仍可按设置补备选",
      "detail_products = [sel.primary] if confirmed else [sel.primary, *sel.backups]" in run_src
      and "(confirmed_live if confirmed else allow_live) and index < basic_cap" in run_src
      and "basic_info_limit(conn)" in run_src, "")


# ---------------------------------------------------------------- 7 渲染整页
def _mk_result():
    selection = {
        "primary": pd,
        "backups": [public_dict(Product(
            title="自然堂超光白面霜", brand="CHANDO", commission_rate="20%",
            sales_amount_7d="100w+", sales_volume_7d="1w~2.5w", author_count_7d=9,
            shop_name="自然堂护肤旗舰店", promotion_id="P2",
        ))],
        "opportunities": ["唇部护理离彩妆转化最近"],
        "risks": ["祛斑美白属特殊化妆品功效宣称"],
        "data_source": "本地缓存回放（真实历史数据，抓取于 12-05 02:00；非实时、不计积分）",
    }
    outputs = {
        "script_final": SCRIPT,
        "breakdown_report": BREAKDOWN,
        "shooting_guide": MD_SAMPLE,
        "edit_list_A": EDIT2,
        "edit_list_B": EDIT2,
        "edit_list_C": EDIT2,
        "final_deliverable": "交付说明",
    }
    result = {
        "selection": selection,
        "outputs": outputs,
        "data_source": {"mode": "replay", "source": "chanmama_cache",
                        "note": "本地缓存回放（真实历史数据）"},
        "extras": {
            "admission": {
                "blocked": False,
                "checks": [
                    {"item": "备案号", "value": "未返回", "status": "待核实", "action": "补备案截图"},
                    {"item": "特妆证", "value": "非特妆", "status": "通过", "action": ""},
                    {"item": "佣金冲突", "value": "公开 26.4% / 蝉选 18%", "status": "待核实", "action": "要后台截图"},
                ],
            },
            "video_benchmarks": [
                {"rank": 1, "title": "干裂唇救星", "cover": "https://p3.douyinpic.com/c.jpeg",
                 "url": "https://www.douyin.com/video/1", "author": "小美", "fans": "12w",
                 "digg": "3.2w", "comments": "812", "sales_range": "25w~50w",
                 "volume_range": "2500~5000", "duration": "58s", "publish_at": "11-28",
                 "hook_line": "干到一笑就裂",
                 "comment_hotwords": [v_dict["comment_hotwords"][0]],
                 "video_id": "vid0Abc123",
                 "related_product": "样本商品 A（测试）",
                 "blue_words": ["唇部精华"], "comment_questions": ["真的不黏吗"],
                 "script_text": "原始口播全文"},
            ],
            "video_note": "本地缓存回放（不计积分）",
            "video_stat_window": "近30天",
            "video_method": "前 0.8 秒给痛点特写",
            "gates": {"PLIFT-唇部精华油": {
                "earn": {"status": "✅", "reason": "佣金 26.4%"},
                "sell": {"status": "⚠️", "reason": "达人号门槛"},
                "deliver": {"status": "✅", "reason": "现货"},
                "compliance": {"status": "⚠️", "reason": "需备案号"},
            }},
            "tiers": [],
            "primary_gate": {"conflicts": ["公开佣金 26.4% 与蝉选佣金 18% 不一致"]},
            "variants": {"A": VAR,
                         "B": VAR.replace("【A｜强钩子版】", "【B｜成分测评版】")
                                  .replace("干到裂？", "先看成分。"),
                         "C": VAR.replace("【A｜强钩子版】", "【C｜情绪故事版】")
                                  .replace("干到裂？", "那次我真的烦了。")},
            "variant_overlap": [],
            "surfaces": {"hits": [], "summary": "未执行多位置审查"},
            "product_rank_label": "自动（销售额优先）",
            "video_rank_label": "带货视频榜",
            "rank_period_label": "近7天",
            "rank_notice": "",
        },
    }
    return result, selection


res, sel_d = _mk_result()
prod_fields = Product.__dataclass_fields__.keys()


def _mk(d):
    return Product(**{k: v for k, v in (d or {}).items() if k in prod_fields})


sel = Selection(
    primary=_mk(sel_d["primary"]),
    backups=[_mk(b) for b in sel_d["backups"]],
    opportunities=sel_d["opportunities"],
    risks=sel_d["risks"],
    data_source=sel_d["data_source"],
)
board = render_board(res, sel)["dashboard_html"]
# The rendered HTML is asserted in memory; do not write workspace artifacts.

plain = re.sub(r"<style.*?</style>|<script.*?</script>", "", board, flags=re.S)
plain = re.sub(r"<[^>]+>", "", plain)
check("整页无 ** 残留", "**" not in plain, str(plain.count("**")))
check("整页无 ## 残留", "##" not in plain, "")
check("整页无表格分隔符残留", "|---" not in plain and "---|" not in plain, "")
check("整页无字典串残留", "热词出现次数" not in plain and "{'" not in plain, "")
check("整页无残缺字段标记", not re.search(r"【(纯|画面|花字|时间段)", plain), "")
check("整页无字段标签原样输出",
      "【画面与景别】" not in plain and "【纯口播台词】" not in plain, "")

check("KPI 显示真实销售额区间", "50w~100w" in board, "")
check("KPI 显示真实销量区间", "5000~1w" in board, "")
check("KPI 显示关联达人数", "425 位" in board, "")
_kpi_html = board[board.find('<div class="kpis">'):board.find('<!-- 01 选品 -->')]
check("KPI 区块无空横杠占位", ">—<" not in _kpi_html, _kpi_html[:200])
check("KPI 到手价用徽章而非空值",
      '<span class="badge warn">待核对</span>' in _kpi_html, _kpi_html[-300:])
check("到手价只做状态标签", "待核对" in board, "")
check("商品卡渲染商品链接", "haohuo.jinritemai.com/x?id=1" in board, "")
check("商品卡渲染主图 URL", "p3.douyinpic.com/a.jpeg" in board, "")
check("无图备选走 SVG 占位兜底", "img-ph" in board, "")
check("商品卡展示店铺名", "PLIFT官方旗舰店" in board, "")
check("准入闸标出审查对象",
      "当前审查对象" in board and sel.primary.full_name in board, sel.primary.full_name)
check("准入闸说明字段来源", "product_basic_info" in board, "")
check("热词渲染成胶囊（词 · 次数）", re.search(r"ai<span[^>]*>·\s*4|ai\s*·\s*4", board) is not None, "")
check("视频卡输出 9:16 封面", "p3.douyinpic.com/c.jpeg" in board, "")
check("视频卡输出可点击原视频链接", "www.douyin.com/video/1" in board, "")
check("口播脚本渲染 5 段时间轴", board.count('class="tl"') >= 5 or board.count("0-3s") >= 2, "")
check("剪辑方案标签页三套", board.count('data-g=') >= 3 or board.count('class="tabs"') >= 3, "")
check("一品三版渲染段卡片", board.count('data-i=') >= 2, "")

# ---------------------------------------------------------------- 8 模板回归
tpl = (ROOT / "app" / "board" / "templates" / "board.html.j2").read_text(encoding="utf-8")
check("模板不再使用 .good.main 冲突类名", 'class="good main"' not in tpl, "")
check("模板使用 .good.primary", ".good.primary" in tpl, "")
check("模板无固定 x=150 条形图", "x=150" not in tpl and "x=\"150\"" not in tpl, "")
check("条形图名称列固定宽度且分离", "grid-template-columns:96px minmax(0,1fr) minmax(76px,auto)" in tpl, "")
check("模板零外部 CDN", not re.search(r'(src|href)="https?://', tpl), "")
check("模板支持打印", "@media print" in tpl, "")

# ================================================================
# 精修 5 项：手法卡 / 术语 / 防裁切 / 三版完整 / 编号一致
# ================================================================
# —— 1 可复用手法线索卡：一条样本一张卡，分块 + 双链接 ——
check("手法卡按样本拆成独立卡", board.count('class="mcard"') == 1, str(board.count('class="mcard"')))
for blk in ("基础信息", "评论热词", "看后搜小蓝词", "高频疑问", "可迁移到本品", "不可迁移"):
    check(f"手法卡含「{blk}」分块", blk in board, "")
check("手法卡基础信息 8 项", 'class="mfacts"' in board and board.count('class="f"') >= 8,
      str(board.count('class="f"')))
check("手法卡原文台词默认折叠", "<details" in board and "<summary>" in board, "")
check("手法卡有抖音链接", "去抖音看原视频" in board, "")
check("手法卡有蝉妈妈详情链接且格式正确",
      "chanmama.com/awemeRank/vid0Abc123.html?from=ai-skill" in board, "")
check("手法卡不再整段输出后端长文",
      "可复用手法线索卡（后端真值" not in board and "看后搜小蓝词：" not in board, "")
check("迁移要点标明不可迁移硬禁止", "一律不得写入本品产出" in board, "")

# —— 2 术语与时间码 ——
for bad in ("口插", "必拍刚性", "刚性镜头", "婵妈妈", "0-58秒"):
    check(f"术语已修正：无「{bad}」", bad not in plain, bad)
check("模板硬编码已改为「必拍硬性镜头」", "必拍硬性镜头" in tpl and "必拍刚性镜头" not in tpl, "")
for code in ("0-3s", "3-15s", "15-35s", "35-50s", "50-58s"):
    check(f"时间码规范出现：{code}", code in plain, "")

# —— 3 防裁切 ——
check("选品卡品名不再 2 行截断", "-webkit-line-clamp" not in tpl, "")
check("表头允许换行（不再 nowrap）",
      re.search(r"table\.md-table thead th\{[^}]*white-space:normal", tpl) is not None, "")
check("表单元格允许断词换行",
      re.search(r"table\.md-table th,table\.md-table td\{[^}]*word-break:break-word", tpl) is not None, "")
check("条形图数值列可自适应宽度",
      "minmax(76px,auto)" in tpl and "white-space:normal" in tpl, "")
check("模板及时间码长标签在窄列可换行", ".tpltags{white-space:normal;overflow-wrap:anywhere}" in tpl, "")
check("选品卡主图 1:1 不被裁切", "aspect-ratio:1/1" in tpl, "")

# —— 4 一品三版：三版齐全、切换互斥 ——
check("三版结构自检行在板", "三版结构自检" in board, "")
check("标签按钮带段数", "A 版 · 5 段" in board and "C 版 · 5 段" in board, "")
check("每版默认 pane 只有一个 on",
      tpl.count('class="pane {% if loop.first %}on{% endif %}"') == 2, "")
check("三版标签用 data-g 配对", 'data-g="var"' in tpl and 'data-g="plan"' in tpl, "")
check("打印时展开所有 pane", ".pane{display:block !important}" in tpl, "")

# —— 5 章节编号与导航一致 ——
secs = [(m.group(1), m.group(2)) for m in re.finditer(
    r'<section class="sec(?: ops-only)?" id="(s\d+)">\s*<div class="sec-head"><span class="n">(\d{2})</span>', tpl)]
order_nums = [n for _, n in secs]
check("共 10 个章节", len(secs) == 10, str(len(secs)))
check("章节编号按页面顺序连续递增", order_nums == [f"{i:02d}" for i in range(1, 11)], str(order_nums))
nav_ids = re.findall(r'<a href="#(s\d+)"><span class="num">(\d{2})</span>', tpl)
check("导航编号与章节编号一一对应",
      [(i, n) for i, n in nav_ids] == [(sid, num) for sid, num in secs], str(nav_ids))
check("导航顺序＝页面顺序", [i for i, _ in nav_ids] == [sid for sid, _ in secs], "")
check("准入闸紧跟选品（编号 02）", order_nums[1] == "02" and secs[1][0] == "s9", str(secs[:2]))
check("一品三版在四关之前（编号 07 / 08）",
      order_nums[6] == "07" and secs[6][0] == "s7" and secs[7][0] == "s6", str(secs[6:8]))
check("模板窄屏折叠侧栏", "@media" in tpl and "max-width:1180px" in tpl, "")

# 主推卡必须是 primary 类（避免被布局 .main 的 margin-left 挤窄）
check("主推卡使用 primary 类", 'good {% if c.is_primary %}primary{% endif %}' in tpl, "")

# ================================================================
# 下载报告 / 打印存 PDF 按钮
# ================================================================
check("看板有下载 HTML 报告按钮", 'id="dlBtn"' in board and "下载 HTML 报告" in board, "")
check("边栏有常驻下载按钮", 'id="dlBtnSide"' in board, "")
check("看板有打印 / 存 PDF 按钮", 'id="printBtn"' in board and "打印 / 存为 PDF" in board, "")
check("下载走 Blob 本地生成（不联网）",
      "new Blob(" in tpl and "URL.createObjectURL" in tpl and "a.download" in tpl, "")
check("下载件补 DOCTYPE", '"<!DOCTYPE html>\\n"' in tpl, "")
check("下载前把标签页还原到默认版本",
      't.getAttribute("data-i") === "0"' in tpl and 'p.getAttribute("data-i") === "0"' in tpl, "")
check("打印前自动展开所有折叠", '"beforeprint"' in tpl and '"afterprint"' in tpl, "")
check("打印时隐藏操作按钮", "@media print{" in tpl
      and re.search(r"\.side,\.toast,\.hero-act,\.view-switch,\.review-actions,\.tabs\{display:none !important\}", tpl) is not None, "")
_dl_m = re.search(r'REPORT_NAME = "([^"]*)"', board)
_dl_name = _dl_m.group(1) if _dl_m else ""
# Jinja tojson 会把中文转成 \uXXXX，解码后再断言，避免「看起来对但断言失败」
try:
    _dl_name = json.loads('"' + _dl_name + '"')
except Exception:
    pass
check("下载文件名由后端注入（带品名与日期）",
      _dl_name.endswith(".html") and "-2026" in _dl_name and "看板" in _dl_name, _dl_name)

# _download_name：非法字符清除、长品名截断、空值兜底
_dn1 = _download_name(Product(title='A/B:C*D?E"F<G>H|I', brand="B"))
check("下载文件名清除非法字符",
      not set('\\/:*?"<>|') & set(_dn1), _dn1)
_dn2 = _download_name(Product(title="唇" * 60, brand="B"))
check("下载文件名截断长品名（≤24 字品名部分）",
      len(_dn2) <= len("带货全案看板-") + 24 + 1 + 8 + len(".html"), _dn2)
_dn3 = _download_name(Product(title="", brand=""))
check("空品名兜底文件名", _dn3.startswith("带货全案看板-") and _dn3.endswith(".html"), _dn3)

print(f"通过 {passed} 项，失败 {failed} 项")
for n in notes:
    print("  失败：", n)
sys.exit(1 if failed else 0)
