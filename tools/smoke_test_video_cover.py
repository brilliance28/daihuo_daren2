# -*- coding: utf-8 -*-
"""冒烟测试：视频封面链路三件套。

① video_detail_info 的「视频封面」提取（蝉妈妈真实响应结构，2026-12 实测：
   data.data["视频信息"]["视频封面"] = cdn-images.chanmama.com jpeg 外链）；
② 统一默认视频封面（本地文件/URL → base64 data URI）；
③ _apply_video_covers 兜底（真封面优先、空封面套默认、http 封面可内嵌、幂等）。

全部离线：不调用蝉妈妈接口、不扣积分。
"""
import base64
import sqlite3
import sys
import zlib
import struct
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.chanmama.videos import _detail_cover, _normalize  # noqa: E402
from app.workflow import run as W  # noqa: E402

PASS = FAIL = 0


def check(name: str, ok: bool, detail: str = ""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  ✓ {name}")
    else:
        FAIL += 1
        print(f"  ✗ {name} {detail}")


def make_png() -> bytes:
    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    ihdr = struct.pack(">IIBBBBB", 2, 2, 8, 2, 0, 0, 0)
    raw = b"\x00\xff\x00\x00\xff\x00\x00\xff\x00\xff\xff\xff"
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


# ---------- ① 详情接口封面提取 ----------
print("① 视频详情接口「视频封面」提取")
# 2026-12-04 蝉妈妈真实响应结构（用户留档文件证实）：
# data.data["视频信息"]["视频封面"] = https://cdn-images.chanmama.com/cmmimage/aweme/….jpeg
detail = {"data": {"data": {"视频信息": {
    "视频标题": "这才是我们真正需要的面膜",
    "视频封面": "https://cdn-images.chanmama.com/cmmimage/aweme/91b95538.jpeg",
}}}}
check("标准结构提取", _detail_cover(detail) == "https://cdn-images.chanmama.com/cmmimage/aweme/91b95538.jpeg",
      repr(_detail_cover(detail)))
check("空响应返回空串", _detail_cover({}) == "")
check("无封面字段返回空串", _detail_cover({"data": {"data": {"视频信息": {"视频标题": "x"}}}}) == "")
check("协议相对链接补 https", _detail_cover(
    {"data": {"data": {"视频信息": {"视频封面": "//cdn-images.chanmama.com/a.jpeg"}}}}) == "https://cdn-images.chanmama.com/a.jpeg")

# ---------- ② 默认封面 → data URI ----------
print("② 统一默认视频封面")
conn = sqlite3.connect(":memory:")
conn.execute("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT)")
png = make_png()
tmp = Path(__file__).parent / "_tmp_cover.png"
tmp.write_bytes(png)
try:
    conn.execute("INSERT INTO settings VALUES ('chanmama_default_video_cover', ?)", (str(tmp),))
    uri = W._default_video_cover_uri(conn)
    ok_uri = uri.startswith("data:image/png;base64,") and base64.b64decode(uri.split(",", 1)[1]) == png
    check("本地 PNG → data URI", ok_uri, uri[:40])
    check("未设置返回空串", (conn.execute("DELETE FROM settings").connection.commit(), W._default_video_cover_uri(conn))[-1] == "")
    conn.execute("INSERT INTO settings VALUES ('chanmama_default_video_cover', 'C:/not/exists/x.jpg')")
    check("文件不存在返回空串", W._default_video_cover_uri(conn) == "")
finally:
    tmp.unlink(missing_ok=True)

# ---------- ③ _apply_video_covers 兜底 ----------
print("③ 看板视频封面兜底")
conn.execute("DELETE FROM settings")
conn.commit()
tmp2 = Path(__file__).parent / "_tmp_cover2.png"
tmp2.write_bytes(png)
try:
    # 场景 1：无默认设置、无封面 → 保持空（占位框提示可在后台设置）
    vids = [{"title": "A", "cover": ""}, {"title": "B"}]
    W._apply_video_covers(conn, vids)
    check("未设默认时封面保持空", all(not v.get("cover") for v in vids))

    # 场景 2：设默认封面 → 空封面全部套默认，已有封面不动
    conn.execute("INSERT INTO settings VALUES ('chanmama_default_video_cover', ?)", (str(tmp2),))
    conn.commit()
    vids = [{"title": "A", "cover": ""},
            {"title": "B"},
            {"title": "C", "cover": "https://cdn-images.chanmama.com/real.jpeg"}]
    W._apply_video_covers(conn, vids)
    check("空封面套默认", vids[0]["cover"].startswith("data:image/png;base64,") and vids[1]["cover"] == vids[0]["cover"])
    check("默认封面标记来源", vids[0].get("cover_source") == "统一默认封面")
    check("真封面不被覆盖", vids[2]["cover"] == "https://cdn-images.chanmama.com/real.jpeg")

    # 场景 3：幂等——重复调用不重复处理
    W._apply_video_covers(conn, vids)
    check("幂等：重复调用无副作用", vids[0]["cover"].startswith("data:image/png;base64,"))

    # 场景 4：embed 开启时 http 封面内嵌（下载失败则保持外链）
    conn.execute("INSERT INTO settings VALUES ('chanmama_embed_images', '1')")
    conn.commit()
    vids = [{"title": "D", "cover": "https://example.invalid/x.jpg"},
            {"title": "E", "cover": ""}]
    W._apply_video_covers(conn, vids)
    check("下载失败保持外链", vids[0]["cover"] == "https://example.invalid/x.jpg")
    check("兜底仍生效", vids[1]["cover"].startswith("data:image/png;base64,"))

    # 场景 5：data URI 封面原样保留
    vids = [{"title": "F", "cover": "data:image/png;base64,AAAA"}]
    W._apply_video_covers(conn, vids)
    check("data URI 封面原样保留", vids[0]["cover"] == "data:image/png;base64,AAAA")
finally:
    tmp2.unlink(missing_ok=True)

print(f"\n结果：{PASS} 通过 / {FAIL} 失败")
sys.exit(1 if FAIL else 0)
