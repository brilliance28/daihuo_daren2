# -*- coding: utf-8 -*-
"""一品三版脚本变体（确定性生成，不额外消耗模型积分）。

规则：同一品给多名达人必须做变体。A/B/C 共用同一卖点顺序，
但开场类型、痛点场景、收口句式必须不同；任意两版之间
连续 8 字相同视为不合格（品名、价格、时段标签这些硬绑定字段不计入）。

2026-12 修复：旧模板把护肤话术硬套到所有品类，眼影棒也会念
“一罐”“换季脸紧”“按压取量”“涂抹后上妆”，还把商品属性里的
“保湿、生育酚、卵磷脂”直接当卖点念出来。现在按细分品类出表达，
成分/功效词一律不入口播，只保留可验证的配色/结构事实与个人体感。
"""
import re

from app.chanmama import taxonomy
from app.workflow.products import Product
from app.workflow.redlines import B_BAN_RULE, strip_b_literals
from app.workflow.validate import SEGMENT_LABELS

LABELS = SEGMENT_LABELS
SCENES = {
    "A": ("否定式连问", "居家、素颜", "先质疑再给答案", "腰部、头部"),
    "B": ("自选式推荐", "通勤、包里翻出来", "先给选择理由再演示", "头部、新人"),
    "C": ("提问答疑", "化妆台前正面回答", "一问一答逐条拆", "新人"),
}

# 全局开场/收口：三版必须不同，且不能与其他段共用 8 字
_OPEN = {
    "A": ("钩子", "正面近景，手里拿着产品", "真有那么神？我先替你们试个真假", "（质疑）不吹不黑"),
    "B": ("钩子", "从包里拿出来的动作", "包里一直放的就是它，最近出门只带这个", "（自选）先说为什么"),
    "C": ("钩子", "化妆台前坐定", "有人问我这个到底怎么挑，我今天一次讲清", "（答疑）正面回答"),
}
_CLOSE = {
    "A": ("引导转化", "成品定格，画面留白", "想看我完整实拍的，评论区说一声", "（收口）不催下单"),
    "B": ("引导转化", "收进包里的收尾", "你更在意哪一点，留言告诉我", "（收口）按自己节奏"),
    "C": ("引导转化", "镜头前收尾", "还有别的问题写在评论区，我按用过的说", "（收口）不替谁下结论"),
}

# 细分品类文案池：A/B/C 各取一条，保证同一段三版不重样。
_BANK = {
    "lip": {
        "pains": [
            "以前涂完拔干，颜色还和试色差一截",
            "吃完饭补一下，最怕糊嘴和结块",
            "最怕买到荧光色，上嘴显黄显黑",
        ],
        "demos": [
            "{unit}薄涂一层抿开，边界不用唇刷也齐",
            "{unit}旋出来点两下，手指晕开就匀",
            "{unit}唇中点两下往外晕，边缘留一点雾感",
        ],
        "scenes": [
            "黄皮日常通勤，这个色号不挑妆",
            "素颜薄涂提气色，妆后叠涂更显色",
            "约会涂深一点，通勤薄薄一层就够",
        ],
        "shot": "唇部特写，原相机直出",
    },
    "eye": {
        "pains": [
            "以前最怕两件事，颜色挑不对，边界晕不开",
            "早上赶时间，一层层叠色根本来不及",
            "新手最容易翻车的地方，是不知道该用哪个色",
        ],
        "demos": [
            "{unit}，{f1}，深色压眼尾，浅色铺眼窝",
            "{unit}转出来直接上眼，几个色不用自己配",
            "{unit}一格一格叠，先浅后深不容易脏",
        ],
        "scenes": [
            "大地色打底，通勤约会都能用",
            "眼头点一点提亮，灯下看着也不脏",
            "联名包装是加分项，颜色日常才是关键",
        ],
        "shot": "眼部特写，已完成的半边妆",
    },
    "eye_line": {
        "pains": [
            "以前最怕手一抖，线就画歪",
            "早上赶时间，画眼线最花功夫",
            "新手最容易把眼尾拉得太长",
        ],
        "demos": [
            "{unit}贴着睫毛根画，手稳一点就顺",
            "{unit}先画内眼线，再轻轻带眼尾",
            "{unit}分两段画，眼尾最后补",
        ],
        "scenes": [
            "通勤画自然款，约会再拉一点眼尾",
            "内双也能画，重点是贴根",
            "颜色日常，不挑妆也不挑场合",
        ],
        "shot": "眼部近景，笔尖与睫毛根特写",
    },
    "brow": {
        "pains": [
            "以前最怕画成两条毛毛虫",
            "早上赶时间，眉尾总是画不对称",
            "新手最容易下手太重，眉头一团黑",
        ],
        "demos": [
            "{unit}顺着毛流一根根补，眉尾轻带",
            "{unit}先定三点，再往中间填",
            "{unit}眉头轻扫，眉尾加一点力度",
        ],
        "scenes": [
            "通勤画自然眉，约会加深眉尾",
            "发色浅的选浅一号，看着更协调",
            "日常不用画太浓，有毛流就够",
        ],
        "shot": "眉部特写，笔尖与毛流",
    },
    "base": {
        "pains": [
            "以前最怕两件事，出门两小时就斑驳",
            "早上赶时间，我更在意上妆快不快",
            "新手最怕选错色号，上脸假白",
        ],
        "demos": [
            "{unit}少量多次拍开，鼻翼用余粉带过",
            "{unit}用粉扑按压上脸，别来回蹭",
            "{unit}先薄拍一层，瑕疵处再点一下",
        ],
        "scenes": [
            "通勤大半天，中途只补过一次",
            "薄薄一层就够，叠厚了反而闷",
            "通勤和约会，妆感差在一个厚薄",
        ],
        "shot": "半脸原相机特写，不加滤镜",
    },
    "cheek": {
        "pains": [
            "以前最怕两件事，位置画低、颜色太重",
            "赶时间的时候，一步提气色最省事",
            "新手最容易把腮红画成两块红",
        ],
        "demos": [
            "{unit}笑起来最高点扫两下，往太阳穴带",
            "{unit}少量多次扫，宁浅勿重",
            "{unit}颧骨往太阳穴斜扫，脸看着收一点",
        ],
        "scenes": [
            "通勤用浅色，约会叠深一点",
            "黄皮选偏橘，白皮选偏粉",
            "联名盘配色日常，新手也不容易重手",
        ],
        "shot": "半脸腮红位置特写",
    },
    "skin": {
        "pains": [
            "以前一紧绷就叠好几层，越叠越闷",
            "换季最怕叠太多层，脸反而更闷",
            "早上赶时间，一层层抹根本来不及",
        ],
        "demos": [
            "{unit}抹开是软的，不搓泥",
            "{unit}取量别多，按压上脸更服帖",
            "{unit}一次按压一泵，够全脸",
        ],
        "scenes": [
            "晚上薄涂，早上起来摸着不干",
            "妆前用它打底，粉底不打架",
            "白天薄一点，晚上可以厚一点",
        ],
        "shot": "洗漱台前的产品近景",
    },
    "sheet_mask": {
        "pains": ["敷面膜最怕边角翘起来，精华往下滴", "赶时间也想敷一片，打开却不能马上用", "敷完黏糊糊的，接着上妆总怕搓泥"],
        "demos": ["{unit}展开，先对齐眼鼻再贴平边角", "{unit}取出轻抖，分清正反面再敷", "{unit}从下巴往上贴，苹果肌轻轻压平"],
        "scenes": ["通勤前敷一片，揭下来先按摩吸收", "晚上洗完脸敷一片，直接躺着休息", "妆前只敷薄薄一片，不叠太厚"],
        "shot": "手持面膜袋与敷面近景，展示裁剪贴合",
    },
    "clay_mask": {
        "pains": ["涂抹面膜最怕涂不匀，边缘先干裂", "第一次用总掌握不好厚度，越涂越厚", "敷着敷着干了，揭的时候拉扯皮肤"],
        "demos": ["{unit}用挖勺取一小坨，分区薄涂开", "{unit}先抹半张脸，再补鼻翼和下巴", "{unit}盖住肤色即可，不堆成厚壳"],
        "scenes": ["洗澡后薄涂一层，按说明时间洗掉", "只涂鼻翼两侧，其他地方不跟风叠加", "周末慢慢涂，定时器响就去洗"],
        "shot": "挖勺取膏体与面部薄涂过程特写",
    },
    "cream": {
        "pains": ["面霜一开盖总怕取多，剩下半罐闲置", "叠几层保养品，脸上黏得睡不着", "早上赶时间，厚厚一层根本推不开"],
        "demos": ["{unit}用干净手指取米粒大小，先点两颊", "{unit}指腹轻轻打圈，鼻翼一带而过", "{unit}先在手背推开，再轻按上脸"],
        "scenes": ["晚上薄薄一层，按压到不黏手", "妆前只在局部点涂，不来回搓", "换季先小范围试，合适再全脸用"],
        "shot": "开盖取膏体与指腹推开特写",
    },
    "serum": {
        "pains": ["精华一泵太多，半瓶都浪费在手上", "滴管每次滴不准，瓶口还容易挂液", "后面叠几层，脸上越拍越搓泥"],
        "demos": ["{unit}滴一滴在手背，用指腹点开", "{unit}沿瓶壁滴入掌心，先涂开再上脸", "{unit}按压吸收后再进行下一步，不反复揉"],
        "scenes": ["早晚按说明用量，不为了快加量", "妆前只点干燥部位，其余保持轻薄", "出门前用完等一会儿，再进行后续上妆步骤"],
        "shot": "滴管取液、掌心推开与轻按特写",
    },
    "lotion": {
        "pains": ["化妆水一倒就流得到处都是", "拍半天还是浮在表面，摸着黏黏的", "棉片越擦越用力，脸颊都拍红了"],
        "demos": ["{unit}倒在掌心，轻轻按压上脸", "{unit}用棉片顺着一个方向轻带", "{unit}分两次少量按压，不用力拍打"],
        "scenes": ["洁面后按两下，后续再叠乳液", "包里分装一小瓶，出门补涂方便", "换季先倒在掌心试温，再轻按上脸"],
        "shot": "倒液、掌心按压与棉片轻带特写",
    },
    "cleanser": {
        "pains": ["洁面一泵太多，洗完总觉得紧绷", "鼻翼打圈半天，冲完还是滑腻", "早上赶时间，泡沫还没冲净就出门"],
        "demos": ["{unit}先在掌心揉开，再上脸轻按", "{unit}鼻翼两侧打小圈，脸颊轻轻带过", "{unit}用流动水冲净发际线，再看一遍"],
        "scenes": ["晚上卸妆后认真冲净，不反复搓", "早上只揉容易出油的位置，脸颊轻带", "洗完按干水分，马上接后续保养"],
        "shot": "起泡、分区清洁与清水冲净特写",
    },
    "sunscreen": {
        "pains": ["防晒一涂就搓泥，后面底妆全打架", "鼻翼总漏涂，嘴角还留下一条白线", "补涂怕花妆，不补又怕不均匀"],
        "demos": ["{unit}分几点涂开，发际线轻轻带过", "{unit}沿一个方向推匀，不来回打圈", "{unit}用指腹轻拍边缘，脖子也补一点"],
        "scenes": ["通勤出门前涂匀，按说明及时补涂", "户外活动前足量涂，帽子和遮阳伞也带上", "妆后补涂先轻按，避免把底妆搓乱"],
        "shot": "挤出、分区推匀与边缘补涂特写",
    },
    "other": {
        "pains": [
            "以前买过类似的，用两次就闲置",
            "赶时间的时候，我更在意省不省事",
            "新手最容易只看包装，不看使用频率",
        ],
        "demos": [
            "{unit}拿到手先看细节和做工",
            "{unit}按说明用一次，看看顺不顺手",
            "{unit}我按说明试了一周",
        ],
        "scenes": [
            "日常用下来，顺手才是关键",
            "通勤场景用下来，收纳也方便",
            "日常和出门，需求其实不一样",
        ],
        "shot": "手持产品近景，细节特写",
    },
}

# 只允许出现在口播里的“体感词”：主观、可复现、不构成功效宣称
_FEEL_OK = ("顺滑", "服帖", "清爽", "不黏", "好推开", "不拔干", "柔软", "细腻", "轻薄", "不搓泥")
# 成分/功效词：商品属性里有也不能念（E/D 类，无报告即违规）
_INGREDIENT = re.compile(
    r"保湿|补水|美白|祛斑|祛痘|抗皱|淡纹|紧致|修护|舒缓|镇静|控油|滋养|屏障|"
    r"生育酚|卵磷脂|烟酰胺|玻尿酸|透明质酸|维生素|提取物|精华|原液|多肽|胜肽|"
    r"酸$|醇$|苷$|酮$|专利|配方"
)
# 可从商品标题里直接引用的客观事实词（原文出现才用，不臆造）
_TITLE_FACTS = ("三色", "双色", "渐变", "大地色", "高光", "燕麦格雷", "珠光", "哑光",
                "丝绒", "水光", "雾面", "持妆", "联名", "防水", "不晕染", "细闪")


def _clean(text: str) -> str:
    return re.sub(r"[\s，。！？；：、,.!?;:（）()\[\]【】]", "", text or "")


def longest_common(a: str, b: str) -> str:
    """最长连续公共子串（用于 8 字重复自查）。"""
    a, b = _clean(a), _clean(b)
    if not a or not b:
        return ""
    prev = [0] * (len(b) + 1)
    best = 0
    end = 0
    for i, ca in enumerate(a, 1):
        cur = [0] * (len(b) + 1)
        for j, cb in enumerate(b, 1):
            if ca == cb:
                cur[j] = prev[j - 1] + 1
                if cur[j] > best:
                    best, end = cur[j], j
        prev = cur
    return a[end - best:end] if best else ""


def overlap_issues(versions: dict[str, str], product_name: str = "",
                   ignores: list[str] | None = None) -> list[str]:
    """检查任意两版口播台词是否有连续 8 字相同（排除硬绑定字段）。

    排除项：品名、到手价、数字，以及 `ignores`（卖点原文/客观事实词）。
    卖点和配色一样是结构化事实，三版共用同一句事实不算抄袭；
    整段照抄模板才是问题，所以只比“表达层”的连续重合。
    """
    skip = [x for x in (ignores or []) if x and len(x) >= 2]
    skip.sort(key=len, reverse=True)

    def lines(text: str) -> list[str]:
        out = []
        for ln in (text or "").splitlines():
            if "口播" not in ln and "台词" not in ln:
                continue
            # 兼容「【纯口播台词】…」与「口播台词：…」两种写法；
            # 句末（语气）是表演提示，不参与 8 字雷同比对。
            s = re.sub(r"^.*?(?:【\s*(?:纯)?口播台词\s*】|(?:纯)?口播台词\s*[：:])\s*", "", ln)
            s = re.sub(r"[（(][^（()）]{1,10}[）)]\s*$", "", s.strip())
            s = s.replace(product_name, "").replace("到手价", "")
            for it in skip:
                s = s.replace(it, "")
            s = re.sub(r"\d+", "", s)
            if len(_clean(s)) >= 8:
                out.append(s)
        return out

    issues = []
    keys = list(versions)
    for i in range(len(keys)):
        for j in range(i + 1, len(keys)):
            for la in lines(versions[keys[i]]):
                for lb in lines(versions[keys[j]]):
                    common = longest_common(la, lb)
                    if len(common) >= 8:
                        issues.append(
                            f"{keys[i]}版与{keys[j]}版口播连续 {len(common)} 字相同：“{common}”（须改写）"
                        )
    return issues[:20]


def _category_key(word: str) -> str:
    if word in ("口红", "唇釉", "唇泥", "唇膏", "唇彩", "唇线"):
        return "lip"
    if word == "眼影":
        return "eye"
    if word in ("眼线", "睫毛膏"):
        return "eye_line"
    if word == "眉笔":
        return "brow"
    if word in ("粉底液", "粉底", "气垫", "遮瑕", "散粉", "定妆"):
        return "base"
    if word in ("腮红", "高光", "修容"):
        return "cheek"
    if word in ("贴片面膜", "面膜"):
        return "sheet_mask"
    if word in ("涂抹面膜", "泥膜", "清洁面膜"):
        return "clay_mask"
    if word in ("面霜", "眼霜", "乳液", "身体乳", "护手霜", "颈霜"):
        return "cream"
    if word in ("精华", "原液", "安瓶", "精华水"):
        return "serum"
    if word in ("爽肤水", "水", "喷雾"):
        return "lotion"
    if word in ("洁面", "洗面奶", "洁面乳", "洁面膏"):
        return "cleanser"
    if word in ("防晒霜", "防晒"):
        return "sunscreen"
    return "other"
    return "other"


def _profile(primary: Product) -> tuple[str, list[str], str, str]:
    """返回（品类键, 可引用事实, 可用体感词, 口播称呼）。"""
    title = f"{primary.title or ''} {primary.full_name or ''}"
    pm = taxonomy.detect_precise(title)
    key = _category_key(pm.word if pm else "")
    words = {
        "lip": "这支唇釉", "eye": "这支眼影棒", "eye_line": "这支眼线笔",
        "brow": "这支眉笔", "base": "这盒底妆", "cheek": "这盘腮红",
        "sheet_mask": "这片面膜", "clay_mask": "这罐涂抹面膜",
        "cream": "这罐面霜", "serum": "这瓶精华", "lotion": "这瓶化妆水",
        "cleanser": "这支洁面", "sunscreen": "这支防晒", "other": "这个",
    }
    facts = [w for w in _TITLE_FACTS if w in title]
    feels = [str(x).strip() for x in (primary.selling_points or [])
             if str(x).strip() in _FEEL_OK and not _INGREDIENT.search(str(x))]
    return key, facts[:4], (feels[0] if feels else ""), words.get(key, "这个")


def product_facts(primary: Product) -> list[str]:
    """三版共用的客观事实词（配色/结构），供雷同检测排除。"""
    return _profile(primary)[1]


def _restriction_note(restrictions: list[str] | None) -> str:
    if not restrictions:
        return "合规：按准入闸限制清单执行，不新增功效表述"
    hit = []
    for r in restrictions:
        if "功效" in r:
            hit.append("全片禁用功效表述")
        if "到手价" in r or "价格" in r:
            hit.append("不出现具体价格数字")
        if "佣金" in r:
            hit.append("不承诺具体优惠金额")
    hit = list(dict.fromkeys(hit)) or ["按准入闸限制清单执行"]
    return "合规：" + "；".join(hit)


def _seg_lines(primary: Product) -> tuple[list, list]:
    """按品类返回（三版共用的事实词, 每版的 3 段中层文案）。"""
    key, facts, feel, unit = _profile(primary)
    bank = _BANK.get(key, _BANK["other"])
    f1 = "、".join(facts[:3]) if facts else ""
    tail = ("，我自己摸着" + feel) if feel else ""
    rows = []
    for i, _ver in enumerate(("A", "B", "C")):
        rows.append([
            bank["pains"][i].format(unit=unit, f1=f1),
            bank["demos"][i].format(unit=unit, f1=f1),
            bank["scenes"][i].format(unit=unit, f1=f1) + tail,
        ])
    return facts, rows


def build_variants(primary: Product, base_script: str = "",
                   restrictions: list[str] | None = None) -> dict[str, str]:
    """按产品类目与准入限制生成 A/B/C 三版 0-58s 脚本（共 15 个镜头）。

    07 是确定性生成、没有 LLM 提示词；生成时直接执行同一份 B 类红线
    约束（见 redlines.B_BAN_RULE / strip_b_literals），生成后还会进
    措辞闸与成品静默自检，三道防线共用一份词库。
    """
    note = _restriction_note(restrictions)
    _, rows = _seg_lines(primary)
    shot = _BANK.get(_profile(primary)[0], _BANK["other"])["shot"]

    out: dict[str, str] = {}
    for idx, ver in enumerate(("A", "B", "C")):
        open_type, scene, diff, tier = SCENES[ver]
        pain, demo, use = rows[idx]
        lines = [
            f"{ver} 版｜开场：{open_type}｜人称/场景：{scene}｜结构差异：{diff}｜适用层级：{tier}",
            f"（共用卖点顺序不变；开场、痛点场景、收口句式不同；{note}；到手价与品名由结构化数据硬绑定）",
        ]
        segs = [
            _OPEN[ver],
            ("痛点共鸣", shot, pain, "（共情）我自己也踩过"),
            ("产品展示+效果对比", f"{shot}，操作过程跟拍", demo, "（演示）慢一点看清楚"),
            ("卖点深化", "多场景与细节特写", use, "（真诚）看场合调整"),
            _CLOSE[ver],
        ]
        for label, (title, shot_txt, speech, tone) in zip(LABELS, segs):
            lines += [
                f"【{label}】{title}",
                f"【画面与景别】{shot_txt}",
                f"【花字与音效】{title}｜不叠加快闪字幕",
                f"【纯口播台词】{speech}",
                f"【语气】{tone}",
            ]
        out[ver] = strip_b_literals("\n".join(lines))
    return out


def variant_summary(versions: dict[str, str]) -> list[dict]:
    rows = []
    for ver, text in versions.items():
        first = text.splitlines()[0]
        rows.append({"version": ver, "header": first, "chars": len(_clean(text))})
    return rows


def variant_issues(versions: dict[str, str]) -> list[str]:
    """结构复核：三版都必须 5 段齐全、时间码齐全、口播不为空。"""
    issues = []
    for ver, text in versions.items():
        labels = [lb for lb in LABELS if f"【{lb}】" in text]
        if len(labels) != 5:
            issues.append(f"{ver}版结构不完整：只解析到 {len(labels)} 段（应为 5 段）")
        speeches = re.findall(r"【纯口播台词】\s*(.+)", text)
        if len(speeches) != 5 or any(len(_clean(x)) < 6 for x in speeches):
            issues.append(f"{ver}版口播台词缺失或过短（{len(speeches)} 条）")
    return issues
