# -*- coding: utf-8 -*-
"""回归测试：主图 data URI 被 _url 丢弃 + 品名校验对长品名误杀（run 13 场景）。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.board.render import _url
from app.workflow.validate import check_main_name, core_product_name

PASS = 0
FAIL = 0


def check(name, ok):
    global PASS, FAIL
    print(("PASS" if ok else "FAIL"), name)
    if ok:
        PASS += 1
    else:
        FAIL += 1


# —— 1. render._url 放行 data URI（主图内嵌成功不再被当“无图”） ——
check("data URI 放行", _url("data:image/jpeg;base64,abc123").startswith("data:image/jpeg"))
check("http URL 仍放行", _url("https://cdn-images.chanmama.com/a.jpeg") == "https://cdn-images.chanmama.com/a.jpeg")
check("协议相对链接补 https", _url("//cdn.example.com/a.jpeg") == "https://cdn.example.com/a.jpeg")
check("垃圾值仍拒", _url("未返回") == "")
check("空值拒", _url("") == "")

# —— 2. run 13 真实品名场景 ——
FULL = "CROXX【CROXX洁面】LA SANTA CROXX轻盈净透洁颜乳150ml//复配洗面奶董子初"

core = core_product_name(FULL)
print("  核心品名 =", core)
check("核心品名不再切碎", bool(core) and "ml/" not in core and "洗面奶" not in core.replace("洁颜乳", ""))

# 口播只说“洁面”（提到护肤流程里的精华/面霜，不再误判换品）
script_routine = """【0-3s】开场
【纯口播台词】姐妹们，洗完脸紧绷的看过来。
【15-35s】这款洁面是复配配方，洗完不假滑。
【35-50s】后续上精华、面霜都不搓泥。
【50-58s】到手价：129元，链接在下方。"""
issues = check_main_name(script_routine, FULL, "script_final")
check("口播说「洁面」+ 流程提到精华/面霜 → 通过", issues == [])

# 口播说“洗面奶”也通过
issues = check_main_name("这款洗面奶氨基酸配方。到手价：129元", FULL, "script_final")
check("口播说「洗面奶」→ 通过", issues == [])

# 口播说“洁颜乳”（补充锚点）也通过
issues = check_main_name("这支洁颜乳很温和。到手价：129元", FULL, "script_final")
check("口播说「洁颜乳」→ 通过", issues == [])

# 真换品：正文完全不出现洁面/洗面奶/洁颜乳 → 仍被抓
issues = check_main_name("这支口红显白到犯规，薄涂厚涂都好看。", FULL, "script_final")
check("真换品（只有口红）→ 仍拦截", any("品名不一致" in x for x in issues))

# 完整品名出现 → 直接通过
issues = check_main_name(f"今天讲 {FULL}。", FULL, "script_final")
check("完整品名出现 → 通过", issues == [])

print(f"\n通过 {PASS} 项 / 共 {PASS + FAIL} 项，失败 {FAIL} 项")
sys.exit(1 if FAIL else 0)
