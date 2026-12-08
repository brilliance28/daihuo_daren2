# -*- coding: utf-8 -*-
"""把「美妆带货智能体工作台桌面图标.png」转成 Windows 多尺寸 app_icon.ico。

要点：
- 源图是带黑色外角的圆角方图（无 alpha），必须先按圆角抠成透明，
  否则桌面图标会出现难看的黑方块角。
- 48px 以上用整图（含标题文字）；32px 以下文字会糊成一团，
  改为裁切主体（机器人 + 化妆品的上半部分），保证小图标可辨认。
用法：runtime\\python.exe tools\\make_icon.py
"""
import pathlib

from PIL import Image, ImageDraw

ROOT = pathlib.Path(__file__).resolve().parent.parent
SOURCE = ROOT / "美妆带货智能体工作台桌面图标.png"
SIZES = [16, 24, 32, 48, 64, 128, 256]
RADIUS_RATIO = 0.235              # 源图实测圆角约 294/1254
# 32px 以下改取「机器人头部 + 化妆刷」正方形特写：整图细节太多，
# 缩到 16px 只剩色块；头部特写在小尺寸仍能看出主体。
SMALL_CROP = (210, 20, 850, 660)
SUPERSAMPLE = 4


def rounded_alpha(size: int) -> Image.Image:
    """4× 超采样画圆角遮罩后缩小，边缘平滑无锯齿。"""
    big = size * SUPERSAMPLE
    m = Image.new("L", (big, big), 0)
    ImageDraw.Draw(m).rounded_rectangle(
        [0, 0, big - 1, big - 1], radius=int(big * RADIUS_RATIO), fill=255
    )
    return m.resize((size, size), Image.LANCZOS)


def build(size: int, src: Image.Image) -> Image.Image:
    crop = SMALL_CROP if size <= 32 else (0, 0, src.width, src.height)
    part = src.crop(crop).convert("RGBA").resize((size, size), Image.LANCZOS)
    part.putalpha(rounded_alpha(size))
    return part


def write_ico(path: pathlib.Path, frames: list[Image.Image]) -> None:
    """按 ICO 规范手写多帧文件（每帧 PNG 压缩，Windows Vista+ 原生支持）。

    Pillow 的 ICO 写入器只会从单张图按 sizes 缩放，append_images 不生效，
    会导致 32px 以下的头部特写帧被整图缩放帧覆盖，所以自己拼容器。
    """
    import io
    import struct

    blobs = []
    for fr in frames:
        buf = io.BytesIO()
        fr.save(buf, format="PNG", optimize=True)
        blobs.append(buf.getvalue())

    n = len(frames)
    offset = 6 + 16 * n
    entries = b""
    for fr, blob in zip(frames, blobs):
        side = fr.width
        dim = 0 if side >= 256 else side     # 0 表示 256
        entries += struct.pack(
            "<BBBBHHII", dim, dim, 0, 0, 1, 32, len(blob), offset
        )
        offset += len(blob)

    path.write_bytes(struct.pack("<HHH", 0, 1, n) + entries + b"".join(blobs))


def main() -> int:
    if not SOURCE.exists():
        print(f"[错误] 找不到源图：{SOURCE.name}")
        return 1
    src = Image.open(SOURCE)
    print(f"源图：{src.size[0]}×{src.size[1]} {src.mode}")

    frames = [build(s, src) for s in SIZES]
    write_ico(ROOT / "app_icon.ico", frames)
    # 预览图：整图带透明圆角，便于肉眼检查有没有残留黑角
    preview = src.convert("RGBA").resize((1024, 1024), Image.LANCZOS)
    preview.putalpha(rounded_alpha(1024))
    preview.save(ROOT / "app_icon.png")

    print("已生成 app_icon.ico（%s）与 app_icon.png"
          % "/".join(str(s) for s in SIZES))
    print("ico 大小：", (ROOT / "app_icon.ico").stat().st_size, "bytes")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
