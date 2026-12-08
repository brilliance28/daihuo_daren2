# -*- coding: utf-8 -*-
"""确定性轻量 Markdown → HTML 渲染（零依赖、零外部 CDN）。

模型正文里出现 `##`、`|---|---|`、`**加粗**` 是常态。旧模板直接用
`<p>{{ text }}</p>` 输出，符号会原样泄漏到页面上。本模块只做确定性
语法转换，不引入第三方解析器（打包体积、离线可用性都更重要）。

支持：`#`~`####` 标题、表格、有序/无序列表、`**加粗**`、`` `代码` ``、
`---` 分隔线、段落。所有文本先做 HTML 转义，再选择性替换行内标记，
因此不存在注入风险。
"""
import html
import re

_BLOCK_START = re.compile(
    r"^(#{1,4}\s|\|.*\|\s*$|[-*]\s+|\d+[.)]\s+|(?:---|\*\*\*)\s*$)",
)


def escape(text: object) -> str:
    return html.escape(str(text if text is not None else ""), quote=True)


def inline(text: str) -> str:
    """行内标记：先转义，再处理加粗/代码。"""
    t = escape(text)
    t = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", t)
    t = re.sub(r"(?<!\*)\*([^*\n]+)\*(?!\*)", r"<em>\1</em>", t)
    t = re.sub(r"`([^`\n]+)`", r"<code>\1</code>", t)
    return t


def _split_row(line: str) -> list[str]:
    raw = line.strip()
    if raw.startswith("|"):
        raw = raw[1:]
    if raw.endswith("|"):
        raw = raw[:-1]
    # 允许单元格里出现 \| 转义竖线
    cells = re.split(r"(?<!\\)\|", raw)
    return [c.strip().replace("\\|", "|") for c in cells]


def _is_table_sep(line: str) -> bool:
    s = line.strip()
    if not s.startswith("|"):
        return False
    return bool(re.fullmatch(r"\|[\s:\-|]+\|?", s)) and "-" in s


def _render_table(rows: list[list[str]], aligns: list[str]) -> str:
    if not rows:
        return ""
    head, body = rows[0], rows[1:]
    th = "".join(
        f'<th style="text-align:{aligns[i] if i < len(aligns) else "left"}">{inline(c)}</th>'
        for i, c in enumerate(head)
    )
    trs = []
    for row in body:
        tds = "".join(
            f'<td style="text-align:{aligns[i] if i < len(aligns) else "left"}">{inline(c)}</td>'
            for i, c in enumerate(row)
        )
        trs.append(f"<tr>{tds}</tr>")
    return (
        '<div class="table-wrap"><table class="md-table">'
        f"<thead><tr>{th}</tr></thead><tbody>{''.join(trs)}</tbody></table></div>"
    )


def _aligns_of(sep: str) -> list[str]:
    out = []
    for cell in _split_row(sep):
        c = cell.strip()
        if c.startswith(":") and c.endswith(":"):
            out.append("center")
        elif c.endswith(":"):
            out.append("right")
        else:
            out.append("left")
    return out


def to_html(text: str, heading_offset: int = 0) -> str:
    """整段 Markdown → HTML 片段（不含 <html> 外壳）。"""
    if not text:
        return ""
    lines = str(text).replace("\r\n", "\n").split("\n")
    out: list[str] = []
    i = 0
    n = len(lines)
    while i < n:
        line = lines[i]
        s = line.strip()
        if not s:
            i += 1
            continue

        # 表格：当前行是 |...| 且下一行是分隔行
        if s.startswith("|") and i + 1 < n and _is_table_sep(lines[i + 1]):
            aligns = _aligns_of(lines[i + 1])
            rows = [_split_row(s)]
            i += 2
            while i < n and lines[i].strip().startswith("|"):
                if _is_table_sep(lines[i]):
                    i += 1
                    continue
                rows.append(_split_row(lines[i]))
                i += 1
            out.append(_render_table(rows, aligns))
            continue

        # 分隔线
        if re.fullmatch(r"(?:---|\*\*\*|___)\s*", s):
            out.append('<hr class="md-hr">')
            i += 1
            continue

        # 标题
        m = re.match(r"^(#{1,6})\s+(.*)$", s)
        if m:
            lvl = min(6, max(2, len(m.group(1)) + heading_offset))
            out.append(f'<h{lvl} class="md-h{lvl}">{inline(m.group(2).strip())}</h{lvl}>')
            i += 1
            continue

        # 无序列表
        if re.match(r"^[-*]\s+", s):
            items = []
            while i < n and re.match(r"^[-*]\s+", lines[i].strip()):
                items.append(re.sub(r"^[-*]\s+", "", lines[i].strip()))
                i += 1
            out.append(
                '<ul class="md-ul">'
                + "".join(f"<li>{inline(x)}</li>" for x in items)
                + "</ul>"
            )
            continue

        # 有序列表
        if re.match(r"^\d+[.)]\s+", s):
            items = []
            while i < n and re.match(r"^\d+[.)]\s+", lines[i].strip()):
                items.append(re.sub(r"^\d+[.)]\s+", "", lines[i].strip()))
                i += 1
            out.append(
                '<ol class="md-ol">'
                + "".join(f"<li>{inline(x)}</li>" for x in items)
                + "</ol>"
            )
            continue

        # 段落：吃到下一个块级元素为止
        buf = [s]
        i += 1
        while i < n:
            nxt = lines[i].strip()
            if not nxt or _BLOCK_START.match(nxt):
                break
            if nxt.startswith("|") and i + 1 < n and _is_table_sep(lines[i + 1]):
                break
            buf.append(nxt)
            i += 1
        out.append(f'<p class="md-p">{"<br>".join(inline(x) for x in buf)}</p>')
    return "\n".join(out)


# ---------------------------------------------------------------- 标题归一
# 模型输出并不总是规范 Markdown：拍摄单爱用【小节】独占一行，剪辑清单
# 爱用「一、二、三」中文序号或「片段1/转化帧1」独立行。旧实现只认 `##`，
# 于是 05 章除逐镜表外的 4 个子板块、模板 B 整块、模板 C 的剪映参数全部
# 解析为空。这里先把这些写法统一折算成 `##`/`###`，再交给 sections 切段。
_CN_UNIT = "一二三四五六七八九十百零〇"
_BRACKET_HEAD = re.compile(r"^\s*【([^】\n]{2,40})】\s*$")
_CN_MAIN_HEAD = re.compile(rf"^\s*([{_CN_UNIT}]{{1,4}})、\s*(\S.*)$")
_CN_SUB_HEAD = re.compile(rf"^\s*[（(]([{_CN_UNIT}]{{1,4}})[）)]\s*(\S.*)$")
_BOLD_HEAD = re.compile(r"^\s*\*\*([^*\n]{2,60})\*\*\s*$")
_FRAG_HEAD = re.compile(
    r"^\s*(?:片段|转化帧|镜头|模板\s*[A-C]|[A-C]\s*版)\s*"
    r"[0-9０-９一二三四五①②③④⑤A-CＡ-Ｃ]*\s*"
    r"(?:[（(][^）)\n]{0,24}[）)])?\s*$"
)
# 口播脚本字段标记不能被当成小节标题（normalize 会被拍摄/剪辑复用）
_FIELD_MARKERS = {
    "时间段", "时间", "画面与景别", "画面", "景别", "花字与音效", "花字",
    "纯口播台词", "口播台词", "口播", "台词", "音效",
}


def normalize_headings(text: str) -> str:
    """把「【小节】」「一、」「（一）」「**小节**」「片段1」折算成 Markdown 标题。

    只处理**独占一行**的短标题，行内文本（商品名里的【联名】、正文里的
    “与镜头1同机位”）一律不动，避免把内容切断。
    """
    if not text:
        return ""
    out = []
    for line in str(text).replace("\r\n", "\n").split("\n"):
        s = line.strip()
        if not s:
            out.append(line)
            continue
        m = _BRACKET_HEAD.match(s)
        if m and m.group(1).strip() not in _FIELD_MARKERS:
            out.append(f"## {m.group(1).strip()}")
            continue
        m = _CN_MAIN_HEAD.match(s)
        if m:
            out.append(f"## {m.group(1)}、{m.group(2).strip()}")
            continue
        m = _CN_SUB_HEAD.match(s)
        if m:
            out.append(f"### （{m.group(1)}）{m.group(2).strip()}")
            continue
        m = _BOLD_HEAD.match(s)
        if m:
            inner = m.group(1).strip()
            # 加粗行内如果本身是「一、主标题」，归一为 ## 级：
            # parse_shooting 等用 sections(level=2) 切块，归成 ### 会导致
            # 05 拍摄执行的核心四要点/素材核对/必拍镜头/准备清单整块丢失。
            cm = _CN_MAIN_HEAD.match(inner)
            if cm:
                out.append(f"## {cm.group(1)}、{cm.group(2).strip()}")
                continue
            cm = _CN_SUB_HEAD.match(inner)
            if cm:
                out.append(f"### （{cm.group(1)}）{cm.group(2).strip()}")
                continue
            out.append(f"### {inner}")
            continue
        if _FRAG_HEAD.match(s):
            out.append(f"### {s}")
            continue
        out.append(line)
    return "\n".join(out)


def sections(text: str, level: int = 2) -> list[dict]:
    """按指定级别的标题切段：返回 [{title, body, raw, level}]。

    `body` 为该标题下、下一个同级或更高级标题之前的原始 Markdown。
    `level` 为标题级别（无标题的前置片段为 0），供调用方区分
    「# 总标题」与「## 分节」。
    """
    if not text:
        return []
    lines = str(text).replace("\r\n", "\n").split("\n")
    heads = []
    for idx, line in enumerate(lines):
        m = re.match(r"^(#{1,6})\s+(.*)$", line.strip())
        if m and len(m.group(1)) <= level:
            heads.append((idx, len(m.group(1)), m.group(2).strip()))
    if not heads:
        return [{"title": "", "body": str(text).strip(),
                 "raw": str(text).strip(), "level": 0}]
    out = []
    # 首个标题之前的内容也保留（通常是主推商品/说明行）
    if heads[0][0] > 0:
        pre = "\n".join(lines[: heads[0][0]]).strip()
        if pre:
            out.append({"title": "", "body": pre, "raw": pre, "level": 0})
    for k, (idx, lvl, title) in enumerate(heads):
        end = len(lines)
        for j in range(k + 1, len(heads)):
            if heads[j][1] <= lvl:
                end = heads[j][0]
                break
        body = "\n".join(lines[idx + 1: end]).strip()
        out.append({"title": title, "body": body,
                    "raw": "\n".join(lines[idx:end]).strip(), "level": lvl})
    return out


def subsections(text: str, level: int = 3) -> list[dict]:
    """三级标题切段（镜头、必拍镜头、准备清单分组等）。"""
    return [s for s in sections(text, level=level) if s["title"]]


def first_table(text: str) -> dict | None:
    """取文本里第一张表：{headers, rows(list[list[str]]), raw}。"""
    tables = all_tables(text)
    return tables[0] if tables else None


def all_tables(text: str) -> list[dict]:
    if not text:
        return []
    lines = str(text).replace("\r\n", "\n").split("\n")
    out = []
    i = 0
    while i < len(lines) - 1:
        s = lines[i].strip()
        if s.startswith("|") and _is_table_sep(lines[i + 1]):
            headers = _split_row(s)
            i += 2
            rows = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                if _is_table_sep(lines[i]):
                    i += 1
                    continue
                rows.append(_split_row(lines[i]))
                i += 1
            out.append({"headers": headers, "rows": rows, "raw": ""})
            continue
        i += 1
    return out


def bullets(text: str) -> list[str]:
    """抽出所有列表项（含 `- **x**：y` 形式），保留原始行。"""
    out = []
    for line in str(text or "").split("\n"):
        s = line.strip()
        m = re.match(r"^(?:[-*]|\d+[.)])\s+(.*)$", s)
        if m:
            out.append(m.group(1).strip())
    return out


def kv_bullets(text: str) -> list[dict]:
    """把 `- **键**：值` 或 `- 键：值` 转成 [{k, v}]；无冒号则 k=''。"""
    out = []
    for item in bullets(text):
        clean = re.sub(r"\*\*(.+?)\*\*", r"\1", item)
        m = re.match(r"^([^：:]{1,20})[：:]\s*(.*)$", clean)
        if m:
            out.append({"k": m.group(1).strip(), "v": m.group(2).strip()})
        else:
            out.append({"k": "", "v": clean})
    return out


def plain(text: str) -> str:
    """去掉 Markdown 记号，用于给 title 属性/提示语。"""
    t = re.sub(r"[#*`|>\-]{1,}", " ", str(text or ""))
    return re.sub(r"\s+", " ", t).strip()
