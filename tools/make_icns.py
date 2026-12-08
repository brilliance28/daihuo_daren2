# -*- coding: utf-8 -*-
"""从桌面图标 png 生成 macOS 的 app_icon.icns（多尺寸，PNG 压缩块）。

macOS 图标是 .icns 容器：'icns' + 总长度 + 若干 [类型][长度][PNG 数据]。
Windows 上无法用 iconutil，所以这里按规范直接拼容器。
用法：runtime\\python.exe tools\\make_icns.py
"""
import io
import pathlib
import struct

from PIL import Image

ROOT = pathlib.Path(__file__).resolve().parent.parent
SOURCE = ROOT / "美妆带货智能体工作台桌面图标.png"
OUT = ROOT / "app_icon.icns"
SMALL_CROP = (210, 20, 850, 660)

# (类型代码, 像素边长)
BLOCKS = [
    ("ic11", 32), ("ic12", 64), ("icp4", 16), ("icp5", 32),
    ("ic07", 128), ("ic08", 256), ("ic09", 512),
]


def frame(src: Image.Image, side: int) -> bytes:
    crop = SMALL_CROP if side <= 64 else (0, 0, src.width, src.height)
    im = src.crop(crop).convert("RGBA").resize((side, side), Image.LANCZOS)
    buf = io.BytesIO()
    im.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def main() -> int:
    if not SOURCE.exists():
        print(f"[错误] 找不到源图：{SOURCE.name}")
        return 1
    src = Image.open(SOURCE)
    cache: dict[int, bytes] = {}
    body = b""
    for code, side in BLOCKS:
        if side not in cache:
            cache[side] = frame(src, side)
        data = cache[side]
        body += code.encode("ascii") + struct.pack(">I", len(data) + 8) + data

    OUT.write_bytes(b"icns" + struct.pack(">I", len(body) + 8) + body)
    print(f"已生成 {OUT.name}（{len(BLOCKS)} 块，{OUT.stat().st_size} bytes）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
