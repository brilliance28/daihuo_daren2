# -*- coding: utf-8 -*-
"""看板 5 项缺陷回归（2026-12-05）：05 子板块 / 06 空壳 / 03 双栏 / 07 三版 / 打印宽表。

全部离线：不读 Key、不联网、0 蝉妈妈积分。
对应真实缺陷：
1. 05 章只渲染逐镜表，① ② ③ ⑤ 全丢（【小节】没被当标题）；
2. 06 模板 B 只有空壳标题（“一、适用定位”不是 Markdown 标题）、
   模板 C 剪映参数被末尾“八、剪映草稿轨道结构”覆盖成空；
3. 03 双栏切分只认“样本做法：/…的做法：”，括号说明与“样本做法（…）”
   导致左右栏错位或整块“未提供”；
4. 07 三版硬套护肤话术（一罐/换季脸紧/按压取量）并照念成分词；
5. 打印宽表被挤成单字竖排。
"""
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.board import md as MD  # noqa: E402
from app.board import parse as P  # noqa: E402
from app.board.render import render_board  # noqa: E402
from app.workflow import sanitize as SZ  # noqa: E402
from app.workflow import surfaces as SF  # noqa: E402
from app.workflow import variants as V  # noqa: E402
from app.workflow.products import Product  # noqa: E402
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


PRIMARY = Product(
    title="【鱼摆摆联名】完美日记三色精华动物眼影棒渐变大地色高光燕麦格雷",
    brand="Perfect Diary/完美日记",
    commission_rate="35%",
    sales_amount_7d="10w~25w",
    sales_volume_7d="5000~1w",
    author_count_7d=38,
    selling_points=["保湿", "生育酚(维生素E)", "卵磷脂"],
    price=0,
    price_status="缺失：蝉妈妈接口未返回到手价，需人工核对后补录",
)

SHOOTING = """主推商品：Perfect Diary/完美日记【鱼摆摆联名】完美日记三色精华动物眼影棒渐变大地色高光燕麦格雷，到手价：待核对（接口未返回）

【拍摄核心四要点】
1. 光线：全程用正面45°窗光或环形灯柔光，避免顶光与阴阳脸，翻车段与产品段必须同机位同光线。
2. 稳定性：产品演示与对比段用三脚架固定机位，手持段开启防抖或上云台，推镜动作缓慢匀速。
3. 出镜状态：妆面统一大地色渐变、眼妆完整，表情按五段切换，眼神全程看镜头。
4. 语速停顿：按0-3s/3-15s/15-35s/35-50s/50-58s五段控制节奏，关键卖点处放慢半拍。

【三套剪辑骨架素材需求核对（一次拍齐，不重复拍）】
- 素材1 成品眼妆特写（0-3s）：服务模板A/B/C（三套骨架片段1均用「成品眼妆特写」入轨）。
- 素材2 翻车画法特写+无奈表情（3-15s，同机位同光线）：服务模板A/B/C（片段2均要求同机位同光线）。
- 素材3 膏体三色渐变质地特写+一笔上眼（15-35s）：服务模板A/B/C（片段3均需质地实拍+上眼演示）。
- 素材4 多场景眼妆+联名IP包装特写（35-50s）：服务模板A/B/C（片段4均需场景切换+包装细节）。
- 素材5 成品眼妆定格+互动引导（50-58s）：服务模板A/B/C（片段5均需成品定格收尾）。
- 结论：五段素材三套模板完全共用，按本单5镜头一次拍齐即可。

【3个必拍镜头（硬性要求，缺一不可）】
① 质地特写：微距拍膏体三色渐变，拉起/化开膏体的瞬间与推开后的延展痕迹；重点拍笔头按压上色、化开、顺滑推开的痕迹，不追求液体拉丝。
② 上脸展示：手指或眼影棒取量→半边眼窝一笔带开→均匀推开，拍到过程与肤面；全程不用美颜、不用滤镜。
③ 使用前后对比：左右脸同框，仅保留"是否使用产品"为唯一差异；拍摄前逐项填写8变量锁定表并全程锁定：
- 机位：三脚架固定，平视略俯，同框一次拍完
- 焦距：等效50mm，同框不变焦
- 光线：正面45°窗光/环形灯，左右脸同光比
- 白平衡：自动白平衡锁定值（5600K档），不中途调整
- 镜头高度：与眼部齐平或略低，锁定不升降
- 人物位置：面部居中，左右脸各占画面一半，锁定不移动
- 妆前状态：同一次洁面后素颜起始，右侧先上产品，左侧留白作对照
- 拍摄时间：全程≤10分钟内完成，妆面状态一致
对比段不得加滤镜、不得加美颜、不得单独调色、不得分屏后单独美颜其中一侧。

【5镜头分镜执行表】
- 镜号：镜头1
- 时间段：0-3s
- 景别与机位：近景特写单眼，平视，三脚架固定+缓慢推镜
- 画面动作细节：单眼已晕染好的大地色渐变眼妆做成品锚点，手执眼影棒一笔带过
- 服务模板：A、B、C
- 对应口播要点：「手残党也能三色一笔成型？」
- 拍摄避坑提示：首帧即成品妆，0.5s内起笔触动作

- 镜号：镜头2
- 时间段：3-15s
- 景别与机位：近景+特写，与镜头1同机位同光线
- 画面动作细节：先拍翻车画法，随后切博主无奈表情；翻车段与表情段硬切
- 服务模板：A、B、C
- 对应口播要点：「画眼影画到崩溃谁懂啊？」
- 拍摄避坑提示：必须与镜头1同机位同光线形成反差

- 镜号：镜头3
- 时间段：15-35s
- 景别与机位：特写（膏体）→近景（上眼）→特写（晕染）
- 画面动作细节：膏体三色渐变实拍→一笔上眼→晕染过程→高光提亮
- 服务模板：A、B、C
- 对应口播要点：「三色渐变大地色，一笔带过」
- 拍摄避坑提示：产品名口播处画面给膏体特写停留

- 镜号：镜头4
- 时间段：35-50s
- 景别与机位：中近景（多场景）+特写（包装）+同框对比
- 画面动作细节：切换通勤、约会、节日妆；联名包装特写；同脸前后对比
- 服务模板：A、B、C
- 对应口播要点：「日常通勤、约会、节日妆都能搭」
- 拍摄避坑提示：对比段严格执行8变量锁定表

- 镜号：镜头5
- 时间段：50-58s
- 景别与机位：近景成品眼妆定格，平视，缓慢推镜
- 画面动作细节：成品眼妆定格1秒后叠加互动引导字幕
- 服务模板：A、B、C
- 对应口播要点：「评论区交出你的眼妆」
- 拍摄避坑提示：结尾定格1秒再淡出

【拍前准备清单】
1. 穿搭/妆面：与大地色眼影调性匹配的暖色系服装，妆面统一大地色渐变。
2. 产品与道具：主推商品至少2支，普通大地色眼影盘1盘，三脚架、环形灯。
3. 手机/相机参数：分辨率1080p或4K，帧率30fps，竖屏9:16构图，白平衡锁定。
"""

BREAKDOWN = """【黄金前3秒钩子】
样本做法：
- 样本1用闺蜜对话式反问开场。
- 样本2用口语化情绪句开场。

应用到Perfect Diary/完美日记【鱼摆摆联名】完美日记三色精华动物眼影棒渐变大地色高光燕麦格雷的做法：
- 开场钩子选"反差+人群对号入座"路线。

【转化话术与CTA】
样本做法：
- 样本1结尾用闺蜜式反问收口。
- 样本3无脚本文案，CTA未获取。

应用到Perfect Diary/完美日记【鱼摆摆联名】完美日记三色精华动物眼影棒渐变大地色高光燕麦格雷的做法：
- CTA学样本1的社交指令式收口。

【镜头与节奏占比】
样本做法：
- 样本1（22.6秒）：近景为主，节奏快。
- 样本2（55.3秒）：中近景+特写交替，节奏中等偏慢。

应用到Perfect Diary/完美日记【鱼摆摆联名】完美日记三色精华动物眼影棒渐变大地色高光燕麦格雷的做法（总时长0-58秒）：
- 前3秒钩子段约5%（约3秒）：眼妆效果反差画面+钩子口播。
- 痛点段约20%（约12秒）：翻车画面与共鸣。

【结构基线与分镜占比】
样本做法：
- 样本1脚本文案原文摘录：反问开场→操作演示→结果承诺→社交CTA。

应用到Perfect Diary/完美日记【鱼摆摆联名】完美日记三色精华动物眼影棒渐变大地色高光燕麦格雷的做法（0-58秒五段基线）：
- 15-35秒（约35%，核心说服段）：产品演示。

【决策障碍与可迁移判定】
样本做法（品类真实纠结点，迁移时必须替换）：
- 样本1评论热词：ai（4次）、化妆（3次）；高频疑问：怎么全是ai。
- 样本2评论热词：水光（3次）；高频疑问：能上飞机吗。

应用到Perfect Diary/完美日记【鱼摆摆联名】完美日记三色精华动物眼影棒渐变大地色高光燕麦格雷的做法（已替换为本品类决策障碍）：
- 障碍1：手残党画不好眼影、晕染脏——可迁移"新手零失误"结构。
"""

EDIT_B = """一、适用定位

- 适配品类：眼影棒/多合一眼妆产品（眼影+高光）
- 目标人群：手残党、新手画眼影用户
- 投放目标：成分与质地种草测评向投放
- 合规口径：备案号未核实，脚本全程禁用功效表述

二、5 片段剪辑时间轴明细

片段1
- 时间段：0-3s
- 画面处理：近景特写单眼已晕染好的大地色渐变眼妆，画面轻微推镜
- 花字标注：花字「手残党也能三色一笔成型？」
- 音效 BGM：轻快 BGM 起笔

片段2
- 时间段：3-15s
- 画面处理：同机位同光线拍摄翻车画法素材
- 花字标注：花字「画眼影画到崩溃谁懂啊」
- 音效 BGM：BGM 情绪转低沉

片段3
- 时间段：15-35s
- 画面处理：特写切入产品膏体三色渐变实拍
- 花字标注：花字「三色一笔带过」
- 音效 BGM：BGM 转明亮种草情绪

片段4
- 时间段：35-50s
- 画面处理：中近景切换不同场景眼妆
- 花字标注：花字「通勤/约会/节日都能搭」
- 音效 BGM：轻快转场音效

片段5
- 时间段：50-58s
- 画面处理：近景成品眼妆定格，轻微推镜
- 花字标注：花字「评论区交出你的眼妆」
- 音效 BGM：收尾轻快音效

三、剪映工程轨道与参数

- 主视频轨：5 段素材按时间码顺序铺设，全片统一 1080×1920 竖屏
- 口播字幕轨：逐句上屏，字号 42px，白色描边黑体
- 花字贴纸轨：花字用品牌大地色系，字号 56px
- 背景音乐与音效轨：BGM 全片铺底，音量 -18dB
- 磨皮：博主面部磨皮强度 30%
- 音量：口播人声 0dB，BGM -18dB
- 配色：全片暖调，大地色系滤镜

四、PR 工程适配说明

- 序列：1080×1920 / 30fps
- 素材按编号入 Bin：Bin01 成品眼妆、Bin02 翻车画法
- 对比段用「裁剪」效果做分屏
- 字幕用 .srt 导入
- 导出 H.264 VBR 2-pass

五、2 个核心转化帧

转化帧1
- 时间码：15-18s
- 画面内容：左侧翻车画法，右侧产品一笔上眼
- 角标文案：同机位·同光线·同参数
- 转化意图：用同条件对比消除决策障碍

转化帧2
- 时间码：25-28s
- 画面内容：质地帧，膏体三色渐变特写
- 角标文案：质地实拍·顺滑服帖
- 转化意图：以质地细节建立体感信任

六、素材需求清单

- 素材01：成品眼妆特写——片段1 复用
- 素材02：翻车画法特写——片段2 本模板专属
- 素材03：产品膏体三色渐变特写——片段3 本模板专属

七、视频导出参数

- 竖屏 9:16，1080×1920
- 分辨率：1080p
- 帧率：30fps
- 码率：H.264 VBR 2-pass，目标码率 12–16Mbps
"""

EDIT_C = """# 剪辑清单｜模板C·情绪故事/日常陪伴版

## 一、适用定位

- 适配品类：彩妆——眼影棒/多合一眼妆产品
- 目标人群：手残党、新手画眼影易翻车人群

## 二、5 片段剪辑时间轴明细

### 片段1（0-3s）
- 时间段：0-3s
- 画面处理：近景特写，单眼已晕染好的大地色渐变眼妆
- 花字标注：「手残党也能三色一笔成型？」
- 音效 BGM：轻快 BGM 起笔

## 三、剪映工程轨道与参数

- 主视频轨：按片段1-5顺序排布
- 口播字幕轨：全程口播逐句上字幕
- 花字贴纸轨：5 条花字按时间轴打点出现

## 四、PR 工程适配说明

- 序列：1080×1920 / 30fps
- 字幕：导出 .srt 导入

## 五、2 个核心转化帧

### 转化帧①：出门前对比帧
- 时间码：3-15s
- 画面内容：同机位同光线下，手指蘸取翻车画法
- 角标文案：「出门前的手残画法」
- 转化意图：把「没时间慢慢画」的痛点钉死

## 六、素材需求清单

| 素材编号 | 用途 | 标注 |
|---|---|---|
| 01 成品眼妆特写 | 片段1 开场成品 | 本模板专属 |

## 七、视频导出参数

- 画幅：竖屏 9:16（1080×1920）
- 分辨率：1080p

## 八、剪映草稿轨道结构

delivery_edit_mode 为「清单」，无需输出剪映草稿轨道结构。
"""

SCRIPT = """【时间段】0-3s
【画面与景别】成品眼妆特写
【花字与音效】钩子｜不叠加快字幕
【纯口播台词】手残党也能三色一笔成型？

【时间段】3-15s
【画面与景别】翻车画法
【花字与音效】痛点｜不叠加快字幕
【纯口播台词】画眼影画到崩溃谁懂啊？

【时间段】15-35s
【画面与景别】膏体与上眼
【花字与音效】演示｜不叠加快字幕
【纯口播台词】三色渐变，一笔带过，晕染自然不脏。

【时间段】35-50s
【画面与景别】多场景
【花字与音效】场景｜不叠加快字幕
【纯口播台词】通勤、约会、节日妆都能搭。

【时间段】50-58s
【画面与景别】成品定格
【花字与音效】收口｜不叠加快字幕
【纯口播台词】评论区交出你的眼妆。
"""

# ---------------------------------------------------------------- 1 05 章
sh = P.parse_shooting(SHOOTING, P.parse_script(SCRIPT))
check("05 核心四要点 4 条", len(sh["points"]) == 4, str(sh["points"]))
check("05 四要点键名正确", [p["k"] for p in sh["points"]][:2] == ["光线", "稳定性"])
check("05 素材核对 5 行", len(sh["material_rows"]) == 5, str(len(sh["material_rows"])))
check("05 素材模板列 A/B/C", all(m["tpl"] == "A、B、C" for m in sh["material_rows"]))
check("05 素材内容不带尾冒号",
      all(not m["content"].endswith(("：", ":")) for m in sh["material_rows"]),
      str(sh["material_rows"][0]))
check("05 素材注释无孤立分割线", "---" not in sh["material_note"])
check("05 必拍镜头 3 个", len(sh["must_shoot"]) == 3, str([m["name"] for m in sh["must_shoot"]]))
check("05 必拍名称", [m["name"] for m in sh["must_shoot"]] == ["质地特写", "上脸展示", "使用前后对比"])
check("05 8 变量锁定 8 条", len(sh["lock_vars"]) == 8, str(len(sh["lock_vars"])))
check("05 锁定含白平衡/妆前状态",
      {"白平衡", "妆前状态"} <= {v["name"] for v in sh["lock_vars"]})
check("05 红线句已提取", "不得加滤镜" in sh["red_line"], sh["red_line"])
check("05 锁定表标题不被误提为红线", "8 变量锁定表" not in sh["red_line"])
check("05 红线不重复进镜头描述",
      all("不得加滤镜" not in d for m in sh["must_shoot"] for d in m["desc"]))
check("05 逐镜表正好 5 行", len(sh["shots"]) == 5, str([s["no"] for s in sh["shots"]]))
check("05 fallback 不重复画面列", all(not s.get("action") or s.get("action") != s.get("scene") for s in sh["shots"] if s.get("fallback")))
alt_shots = P.parse_shooting("【5 镜逐镜拍摄执行表】\n镜头1\n- 镜号：1\n- 时间段：0-3s\n- 景别：近景\n- 画面动作：拿起产品\n- 拍摄避坑：避免反光")["shots"]
check("05 表格字段别名分列及避坑解析",
      len(alt_shots) == 1 and alt_shots[0]["scene"] == "近景" and alt_shots[0]["action"] == "拿起产品" and alt_shots[0]["pit"] == "避免反光",
      str(alt_shots))
check("05 时间码齐全",
      [s["time"] for s in sh["shots"]] == ["0-3s", "3-15s", "15-35s", "35-50s", "50-58s"],
      str([s["time"] for s in sh["shots"]]))
check("05 镜号不重复", len({s["no"] for s in sh["shots"]}) == 5)
check("05 “与镜头1同机位”不被误拆",
      sh["shots"][1]["scene"].startswith("近景+特写，与镜头1同机位"),
      sh["shots"][1]["scene"])
check("05 准备清单 3 组", len(sh["prep"]) == 3, str([g["name"] for g in sh["prep"]]))
check("05 准备清单组名", [g["name"] for g in sh["prep"]][0] == "穿搭/妆面")
check("05 intro 保留主推行", any("主推商品" in x for x in sh["intro"]))

# ---------------------------------------------------------------- 2 06 章
b = P.parse_edit_plan(EDIT_B)
check("06-B 定位非空", bool(b["position"]))
check("06-B 时间轴 5 段", len(b["segments"]) == 5, str(len(b["segments"])))
check("06-B 片段时间段", [s["time"] for s in b["segments"]] == ["0-3s", "3-15s", "15-35s", "35-50s", "50-58s"])
check("06-B 剪映参数非空", len(b["jianying"]) == 7, str(len(b["jianying"])))
check("06-B 旧版专用工程段被去掉", "pr" not in b and "PR 工程" not in b["raw"])
check("06-B 转化帧 2 个", len(b["frames"]) == 2)
check("06-B 素材 3 条", len(b["material_rows"]) == 3, str(len(b["material_rows"])))
check("06-B 导出含 9:16 原始写法",
      any("9:16" in e for e in b["export"]), str(b["export"]))
check("06-B 导出不被拆成 9：16", all("9：16" not in e for e in b["export"]))

c = P.parse_edit_plan(EDIT_C)
check("06-C 剪映参数未被草稿节覆盖", len(c["jianying"]) == 3, str(c["jianying"]))
check("06-C 剪映含主视频轨", any("主视频轨" in x["k"] for x in c["jianying"]))
check("06-C 无兜底标记（原文齐全时）", not c["fallbacks"], str(c["fallbacks"]))

empty = P.complete_plan(P.parse_edit_plan(""), P.parse_script(SCRIPT), PRIMARY.full_name)
check("06 空文本兜底出 5 项",
      len(empty["segments"]) == 5 and len(empty["jianying"]) >= 4
      and len(empty["frames"]) == 2 and len(empty["material_rows"]) >= 3 and len(empty["export"]) >= 5,
      json.dumps({k: len(empty[k]) for k in ("segments", "jianying", "frames", "material_rows", "export")}, ensure_ascii=False))
check("06 兜底逐项留痕", set(empty["fallbacks"]) >= {"5 段时间轴", "剪映工程参数", "2 个核心转化帧", "素材需求清单", "导出规格"})

# ---------------------------------------------------------------- 3 03 章
bd = {x["title"]: x for x in P.parse_breakdown(BREAKDOWN)}
check("03 小节数 5", len(bd) == 5, str(list(bd)))
check("03 所有小节左右栏均非空",
      all(x["sample"] and x["apply"] for x in bd.values()),
      str([(k, len(v["sample"]), len(v["apply"])) for k, v in bd.items()]))
check("03 镜头与节奏：样本在左",
      "样本1（22.6秒）" in bd["镜头与节奏占比"]["sample"]
      and "前3秒钩子段" not in bd["镜头与节奏占比"]["sample"],
      bd["镜头与节奏占比"]["sample"][:30])
check("03 镜头与节奏：迁移在右",
      "前3秒钩子段" in bd["镜头与节奏占比"]["apply"])
check("03 结构基线：括号说明后仍能切",
      "15-35秒" in bd["结构基线与分镜占比"]["apply"])
check("03 决策障碍：样本做法（…）也能切",
      "样本1评论热词" in bd["决策障碍与可迁移判定"]["sample"])
check("03 决策障碍：迁移在右",
      "障碍1" in bd["决策障碍与可迁移判定"]["apply"])
check("03 转化话术左栏完整", bd["转化话术与CTA"]["sample"].endswith("CTA未获取。"),
      bd["转化话术与CTA"]["sample"][-20:])
check("03 转换标题不被品名里的【】切开", "【鱼摆摆联名】" not in "".join(bd))

# ---------------------------------------------------------------- 4 07 章
eye_versions = V.build_variants(PRIMARY, restrictions=[
    "备案号未核实：本次脚本禁用一切功效表述，只写个人体感与使用场景。",
    "接口未返回到手价：字幕/口播只写活动机制，不得虚构具体到手价。",
])
eye_text = "\n".join(eye_versions.values())
for bad in ("保湿", "生育酚", "卵磷脂", "一罐", "换季脸紧", "按压取量", "涂抹后上妆"):
    check(f"07 眼影版不出现“{bad}”", bad not in eye_text)
check("07 三版齐全", set(eye_versions) == {"A", "B", "C"})
check("07 每版 5 段", all(v.count("【纯口播台词】") == 5 for v in eye_versions.values()))
check("07 三版开场不同",
      len({v.splitlines()[0].split("｜")[1] for v in eye_versions.values()}) == 3)
check("07 合规限制进入版本头", "禁用功效表述" in eye_text)
check("07 三版无 8 字雷同",
      not V.overlap_issues(eye_versions, PRIMARY.full_name,
                           ignores=list(PRIMARY.selling_points) + V.product_facts(PRIMARY)),
      str(V.overlap_issues(eye_versions, PRIMARY.full_name,
                           ignores=list(PRIMARY.selling_points) + V.product_facts(PRIMARY))))
check("07 三版结构自检通过", not V.variant_issues(eye_versions), str(V.variant_issues(eye_versions)))
check("07 语气独立成字段", "【语气】" in eye_text)
seg = P.parse_script(eye_versions["A"])
check("07 解析出 5 段", len(seg) == 5)
check("07 语气不混进口播", all("（" not in s["line"] for s in seg), str([s["line"] for s in seg]))
check("07 语气标签保留", all(s["tone"] for s in seg), str([s["tone"] for s in seg]))

lip = Product(title="丝绒哑光唇釉 不易沾杯", brand="某品牌",
              selling_points=["玻尿酸", "保湿"])
lip_text = "\n".join(V.build_variants(lip).values())
check("07 唇部版用唇釉话术", "这支唇釉" in lip_text)
check("07 唇部版不出现眼影话术", "眼影" not in lip_text)
check("07 唇部版不念成分", "玻尿酸" not in lip_text and "保湿" not in lip_text)
check("07 唇部版无 8 字雷同",
      not V.overlap_issues(V.build_variants(lip), lip.full_name, ignores=lip.selling_points))

# 措辞闸
fixed, log = SZ.sanitize_text("收尾停在最美成品帧，引导评论")
check("09 措辞闸改写最美成品帧", "最美" not in fixed and "成品定格帧" in fixed, fixed)
check("09 措辞闸记录原词", any(x["from"] == "最美成品帧" for x in log))
safe_name = SZ.sanitize_text("Perfect Diary【鱼摆摆联名】最美眼影棒", [PRIMARY.full_name])[0]
check("09 措辞闸保护商品名", "【鱼摆摆联名】" in safe_name)
check("09 措辞闸不误伤最近/最后", SZ.sanitize_text("最近最后最终")[0] == "最近最后最终")
track_fixed, _ = SZ.sanitize_text("## 剪映工程轨道与参数\n主视频轨：口播 100%，BGM 20%-30%\n\n## 口播文案\n效果 100%")
check("09 剪映轨道百分比保留且普通文案红线仍净化",
      "口播 100%，BGM 20%-30%" in track_fixed and "效果 " in track_fixed and "效果 100%" not in track_fixed,
      track_fixed)

from app.workflow.admission import evaluate_admission
missing_scores = Product(title="缺评分", good_rate="0.0", shop_score=0.0)
score_check = next(c for c in evaluate_admission(missing_scores, mode="sample")["checks"] if c["item"] == "好评率 / 体验分")
check("02 缺失 0 分不误判偏低且无百分号", score_check["value"] == "好评率 暂无 / 体验分 暂无" and score_check["status"] != "偏低", score_check)

outputs = {
    "script_final": SCRIPT,
    "shooting_guide": SHOOTING,
    "edit_list_A": "画面处理：收尾停在最美成品帧，引导评论",
    "edit_list_B": EDIT_B,
    "edit_list_C": EDIT_C,
    "script_variants": "\n".join(eye_versions.values()),
    "breakdown_report": BREAKDOWN,
}
extras = {"variants": dict(eye_versions)}
fixes = SZ.sanitize_outputs(outputs, extras, protect=[PRIMARY.full_name, PRIMARY.title])
check("09 06 正文同步替换", "最美" not in outputs["edit_list_A"] and "成品定格帧" in outputs["edit_list_A"])
check("09 改动清单非空", bool(fixes) and fixes[0]["where"] == "edit_list_A", str(fixes)[:120])
check("09 script_variants 同步重建", bool(outputs["script_variants"]))

# 扫描面覆盖 06/07
scan = SF.scan_surfaces(PRIMARY, {
    "script_final": SCRIPT,
    "shooting_guide": SHOOTING,
    "edit_list_A": "画面处理：停在最美成品帧",
    "edit_list_B": "",
    "edit_list_C": "",
    "script_variants": "\n".join(eye_versions.values()) + "\n【纯口播台词】收尾停在最美成品帧",
})
surfaces_hit = {h["surface"] for h in scan["hits"]}
check("09 扫描面含剪辑方案文案", "剪辑方案文案" in surfaces_hit, str(surfaces_hit))
check("09 扫描面含一品三版台词", "一品三版台词" in surfaces_hit, str(surfaces_hit))
check("09 能抓到画面处理里的极限词",
      any(h["word"] == "最美" and h["surface"] == "剪辑方案文案" for h in scan["hits"]),
      str([(h["surface"], h["word"]) for h in scan["hits"]]))

# ---------------------------------------------------------------- 5 打印宽表
tpl = (ROOT / "app" / "board" / "templates" / "board.html.j2").read_text(encoding="utf-8")
check("打印态宽表 fixed", re.search(r"@media print\{[\s\S]*table\.md-table\{table-layout:fixed", tpl) is not None)
check("打印态声明 A4", re.search(r"@page\{size:A4(?: portrait)?;margin:10mm\}", tpl) is not None)
check("05 七列表固定布局", "md-table tbl-fixed tbl-shoot" in tpl)
check("09 六列表固定布局", tpl.count("md-table tbl-fixed") >= 2)
check("05 表列宽 7 列", re.search(r"tbl-shoot[\s\S]{0,600}?<col", tpl) is not None)
check("打印态禁止单字竖排", "overflow-wrap:anywhere" in tpl)

# ---------------------------------------------------------------- 整板渲染
result = {
    "selection": {
        "primary": {"title": PRIMARY.title, "brand": PRIMARY.brand},
        "backups": [],
        "opportunities": [], "risks": [],
        "data_source": "本地缓存回放",
    },
    "outputs": {
        "script_final": SCRIPT,
        "shooting_guide": SHOOTING,
        "breakdown_report": BREAKDOWN,
        "edit_list_A": EDIT_B,
        "edit_list_B": EDIT_B,
        "edit_list_C": EDIT_C,
        "script_variants": "\n\n".join(f"===== {k} 版 =====\n{v}" for k, v in eye_versions.items()),
        "final_deliverable": "",
    },
    "extras": {"variants": eye_versions, "admission": {"restrictions": ["备案号未核实：本次脚本禁用一切功效表述。"]}},
    "data_source": {"mode": "replay", "note": "本地缓存回放（0 积分）"},
}
sel = Selection(primary=PRIMARY, backups=[], data_source="本地缓存回放")
html = render_board(result, sel)["dashboard_html"]

check("整板 05 五个子板块齐全",
      all(x in html for x in ("① 拍摄核心四要点", "② 三套模板素材最大公约数核对",
                              "③ 3 个 P0 必拍硬性镜头", "④ 5 镜逐镜拍摄执行表", "⑤ 拍前准备清单")))
check("整板 05 锁定表 8 条", html.count('class="check"') >= 8)
check("整板 06-B 有剪映正文", "主视频轨" in html and "字号 42px" in html)
check("整板 06-C 有剪映正文", "按片段1-5顺序排布" in html)
check("整板 06 无空壳小卡", not re.search(r"剪映工程参数</div>\s*</div>", html))
check("整板 03 无“未提供”占位", html.count(">未提供<") == 0, str(html.count(">未提供<")))
check("整板 07 用眼影话术", "这支眼影棒" in html)
_i7 = html.find('id="s7"')
_v7 = html[_i7:html.find("<section", _i7 + 10)] if _i7 > 0 else ""
check("整板 07 段定位成功", bool(_v7))
check("整板 07 不念成分", "生育酚" not in _v7 and "卵磷脂" not in _v7)

print(f"\n总计：通过 {passed} 项，失败 {failed} 项")
if notes:
    print("失败明细：\n- " + "\n- ".join(notes))
sys.exit(1 if failed else 0)
