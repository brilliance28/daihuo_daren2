"""Built-in beauty industry configuration."""
from dataclasses import dataclass
from pathlib import Path

from app.industry_profiles import IndustryProfile, register_profile


@dataclass(frozen=True)
class BeautyLeaf:
    name: str
    aliases: tuple[str, ...]
    pain_points: tuple[str, ...]
    crowd_scenes: tuple[str, ...]
    typos: tuple[tuple[str, str], ...]
    official_id: str = ""
    compliance_strict: bool = False


def _leaf(name, aliases, pain, crowd, typos, **kwargs):
    return BeautyLeaf(name, tuple(aliases.split()), tuple(pain.split()), tuple(crowd.split()),
                      tuple(tuple(pair.split(":")) for pair in typos.split()), **kwargs)


BEAUTY_ROOT = "美妆护肤"
BEAUTY_ROOT_ID = "8"
BEAUTY_BRANCHES = {
    "护肤品": ("176", (
        _leaf("面部护肤", "贴片面膜 面膜贴 面膜 精华 水乳 爽肤水 化妆水 乳液 面霜 洁面 洗面奶 洁颜 卸妆 身体乳 护手霜 原液 安瓶 素颜霜 bb霜", "干皮起屑 换季泛红", "敏感肌入门 护肤新手", "洗面乃:洗面奶"),
        _leaf("眼部护理", "眼霜 眼膜 眼部精华", "干纹眼袋 淡眼纹", "熬夜党眼霜", "眼箱:眼霜"),
        _leaf("防晒", "防晒霜 防晒乳 防晒喷雾 隔离 隔离霜 spf", "晒黑 晒伤", "军训防晒", "防洒:防晒"),
        _leaf("男士护肤", "男士洗面奶 男士乳液 男士面霜 男士护肤套装", "男生控油", "送男友 男士送礼", "男仕护肤:男士护肤"),
        _leaf("唇部护理", "唇部精华 唇部精华液 唇膜 唇部磨砂 护唇", "嘴唇起皮 唇部干裂", "秋冬护唇", "唇莫:唇膜"),
        _leaf("旅行装/体验装", "旅行装 护肤小样 护肤体验装 小样", "护肤便携", "出差护肤", "旅行妆:旅行装"),
        _leaf("T区护理", "鼻贴 去黑头贴 清洁鼻膜", "去黑头 缩毛孔 草莓鼻", "油皮T区", "鼻帖:鼻贴"),
        _leaf("润唇膏", "润唇棒 护唇膏 护唇", "嘴唇起皮 唇裂", "学生党润唇", "润唇高:润唇膏"),
        _leaf("颈部护理", "颈霜 颈膜 颈纹霜", "淡颈纹 脖子细纹", "低头族护颈", "劲霜:颈霜"),
        _leaf("医用敷料", "冷敷贴 医用敷贴 医用冷敷贴 医用面膜", "术后冷敷", "医用敷贴备货", "冷付贴:冷敷贴", compliance_strict=True),
        _leaf("定制类美妆", "定制护肤 定制美妆 个性配方", "配方定制", "定制护肤礼盒", "定致护肤:定制护肤"),
    )),
    "彩妆/香水": ("20574", (
        _leaf("面部彩妆", "粉底液 粉底 粉底膏 粉霜 气垫 遮瑕 腮红 高光 修容 散粉 蜜粉 定妆 定妆喷雾 隔离 隔离霜 素颜霜 bb霜", "遮泪沟 遮痘印", "通勤底妆", "气电:气垫 散分:散粉"),
        _leaf("唇部彩妆", "口红 唇釉 唇泥 唇膏 唇彩 唇线 唇蜜 润色护唇膏", "唇色暗沉", "通勤口红", "唇幼:唇釉"),
        _leaf("香水/香膏", "香水 香膏 香氛 淡香精 浓香精 edp edt", "伪体香", "约会香水", "香氛膏:香膏"),
        _leaf("眼部彩妆", "眼影 眼影棒 眼影盘 眼线 眼线笔 睫毛膏 眉笔 眉粉 卧蚕笔", "眼妆显肿", "新手眼妆", "眼线比:眼线笔"),
        _leaf("彩妆套装类", "彩妆套装 彩妆礼盒 化妆套装", "一套化全妆", "新手套装 彩妆送礼", "彩妆套妆:彩妆套装"),
        _leaf("男士香水/香膏", "男香 男士香水 男士香膏", "男生体香", "送男友香水", "男士香氺:男士香水"),
        _leaf("体验装", "彩妆小样 香水小样 彩妆体验装 试香管 小样", "试色不踩雷", "试妆入门", "试香馆:试香管"),
        _leaf("男士彩妆", "男士粉底 男士遮瑕 男士素颜霜", "男生遮瑕", "男士通勤妆", "男仕彩妆:男士彩妆"),
        _leaf("其他彩妆", "身体彩妆 彩绘膏 彩妆亮片", "舞台亮片妆", "节庆彩绘", "彩绘高:彩绘膏"),
    )),
    "美妆工具/美容仪器": ("20572", (
        _leaf("面部美容仪器", "大排灯 美容仪 射频美容仪 光子面罩 导入仪", "面部松弛", "居家面部护理", "大牌灯:大排灯"),
        _leaf("美妆工具", "粉扑 美妆蛋 化妆刷 睫毛夹 化妆海绵", "底妆卡粉", "新手化妆工具", "粉铺:粉扑"),
        _leaf("美甲", "指甲油/美甲产品 指甲油 美甲产品 穿戴甲 甲油胶 甲片", "显手白", "新手美甲", "穿带甲:穿戴甲", official_id="27034"),
        _leaf("美容美体护理仪（器械）", "医用美容仪 美容护理器械 医疗美容仪", "器械护理", "机构资质护理", "医用美容义:医用美容仪", compliance_strict=True),
        _leaf("面部美容工具", "刮痧板 洗脸刷 面部滚轮 面部按摩棒", "晨起脸肿", "早八消肿", "刮沙板:刮痧板"),
        _leaf("美容/美体电器", "美容仪 脱毛仪 蒸脸器 洁面仪", "居家脱毛", "夏季脱毛", "脱毛义:脱毛仪"),
        _leaf("美体工具", "身体按摩刷 干刷 身体刮痧板", "身体角质", "沐浴前干刷", "干唰:干刷"),
        _leaf("纹身贴", "刺青贴 暂时纹身贴", "临时遮疤", "音乐节纹身", "纹身帖:纹身贴"),
        _leaf("美体仪器", "美容仪 美体仪 塑形仪 身体按摩仪", "身体塑形", "运动后身体按摩", "美体义:美体仪"),
    )),
}

BEAUTY_BRANCH_LEGACY = {"护肤品": "美妆护肤", "彩妆/香水": "彩妆香氛",
                        "美妆工具/美容仪器": "美妆工具/美容仪器"}
BEAUTY_DETAIL_IDS = {"贴片面膜": "27321"}
BEAUTY_EXCLUDED_IDS = frozenset({"30655"})

register_profile(IndustryProfile(
    name="beauty", default_category="美妆护肤", preferred_category="彩妆香氛",
    subcategories={legacy: list(dict.fromkeys((branch, *(word for leaf in BEAUTY_BRANCHES[branch][1]
                     for word in (leaf.name, *leaf.aliases)))))
                   for branch, legacy in reversed(tuple(BEAUTY_BRANCH_LEGACY.items()))},
    generic_terms=frozenset({"彩妆", "护肤", "护肤品", "香氛"}),
    synonyms={word: terms.split() for word, terms in {
        "口红":"口红 唇釉 唇泥 唇膏 唇彩 唇线 唇部", "唇釉":"唇釉 唇泥 唇彩 口红 唇膏",
        "唇泥":"唇泥 唇釉 唇彩 口红 唇膏", "唇膏":"唇膏 口红 唇釉 唇泥 唇彩",
        "唇彩":"唇彩 唇釉 唇泥 口红 唇膏", "唇线":"唇线 口红 唇膏",
        "粉底液":"粉底液 粉底 粉霜 粉底膏", "粉底":"粉底 粉底液 粉霜 粉底膏",
        "气垫":"气垫 气垫bb 气垫粉底", "遮瑕":"遮瑕 遮瑕液 遮瑕膏", "眼影":"眼影 眼影盘",
        "眼线":"眼线 眼线笔 眼线液", "睫毛膏":"睫毛膏 睫毛打底", "眉笔":"眉笔 眉粉 眉膏",
        "腮红":"腮红 腮红膏 腮红液", "高光":"高光 高光粉 高光液", "修容":"修容 修容盘 阴影",
        "散粉":"散粉 蜜粉 定妆粉", "定妆":"定妆 定妆喷雾 散粉 蜜粉", "卸妆":"卸妆 卸妆油 卸妆水 卸妆膏",
        "香水":"香水 香氛 淡香精 浓香精", "香氛":"香氛 香水 淡香精",
        "贴片面膜":"贴片面膜 面膜贴 面膜", "面膜":"面膜 面膜贴 涂抹面膜",
        "精华":"精华 精华液 精华露 原液 安瓶", "水乳":"水乳 爽肤水 乳液 化妆水",
        "爽肤水":"爽肤水 化妆水 精华水", "乳液":"乳液 润肤乳", "面霜":"面霜 乳霜 滋润霜 修护霜 霜",
        "眼霜":"眼霜 眼部精华", "洁面":"洁面 洗面奶 洁颜", "洗面奶":"洗面奶 洁面 洁颜",
        "防晒霜":"防晒霜 防晒乳 防晒喷雾 防晒", "防晒":"防晒 防晒霜 防晒乳 防晒喷雾 隔离",
        "身体乳":"身体乳 身体霜 润肤乳", "护手霜":"护手霜 手霜", "颈霜":"颈霜 颈纹霜",
        "原液":"原液 精华液", "安瓶":"安瓶 精华液",
    }.items()},
    match_excludes={"贴片面膜": ("孕妇", "孕产妇", "涂抹", "泥膜", "撕拉", "睡眠", "眼膜", "唇膜")},
    ambiguous_terms=frozenset({"面膜", "贴片面膜"}),
    category_ids={"美妆全类": BEAUTY_ROOT_ID, **{legacy: BEAUTY_BRANCHES[b][0]
                  for b, legacy in BEAUTY_BRANCH_LEGACY.items()}},
    subcategory_ids={**BEAUTY_DETAIL_IDS, **{leaf.name: leaf.official_id for _, leaves in BEAUTY_BRANCHES.values()
                                           for leaf in leaves if leaf.official_id}},
    excluded_category_ids=BEAUTY_EXCLUDED_IDS,
    category_keywords={"美妆护肤": "护肤品", "彩妆香氛": "彩妆", "美妆工具/美容仪器": "美妆工具", "美妆全类": "美妆"},
    keyword_ids={"护肤品": BEAUTY_BRANCHES["护肤品"][0], "护肤": BEAUTY_BRANCHES["护肤品"][0],
                 "美妆": BEAUTY_ROOT_ID, "彩妆": BEAUTY_BRANCHES["彩妆/香水"][0],
                 "美妆工具": BEAUTY_BRANCHES["美妆工具/美容仪器"][0]},
    keyword_fallbacks=("护肤品", "美妆", "彩妆", "彩妆香氛"),
    search_aliases={"防晒霜": "防晒", "洗面奶": "洁面", "粉底液": "粉底", "爽肤水": "爽肤水", "身体乳": "身体乳"},
    prices={"彩妆香氛": "39-199", "美妆护肤": "59-299"}, price_labels={"彩妆香氛": "彩妆", "美妆护肤": "护肤"},
    category_aliases={"彩妆香氛": ("彩妆", "香氛", "香水")},
    explicit_terms=("彩妆", "护肤", "美妆护肤"),
    video_default="美妆",
    video_exclude="裤子|裤装|短裤|长裤|牛仔裤|打底裤|上衣|服装|童装|外套|连衣裙|家居服|睡衣|内裤|内衣|文胸|袜子|童鞋|鞋靴|运动鞋|球鞋|拖鞋|凉鞋|皮鞋|百货|纸品|洗衣|食品|饮料",
    video_include="护肤|面膜|精华|面霜|乳液|口红|唇|眼|防晒|洁面|化妆|粉底|气垫|洗面|水乳|彩妆|香氛|香水|涂抹|美妆",
    redline_seed=Path(__file__).with_name("seeds") / "banned_words_default.json",
))
