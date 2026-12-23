"""Build portable five-track Jianying drafts from the approved run, without network calls."""
import io
import json
import math
import re
import struct
import unicodedata
import uuid
import wave
import zipfile
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal

from app.board import parse as board

Plan = Literal["A", "B", "C", "all"]
PLANS = ("A", "B", "C")
BOUNDS = (0, 3, 15, 35, 50, 58)
US = 1_000_000
W, H = 1080, 1920
MACRO = "##_draftpath_placeholder_0E685133-18CE-45ED-8CB8-2904A212EC80_##"
AUDIO_ROOT = Path(__file__).resolve().parents[1] / 'assets' / 'audio'
PREVIEW_BOUNDS = (0, 3, 6, 10, 14, 18)
BGM_STYLES = {'A': 'upbeat', 'B': 'premium', 'C': 'conversion'}
SFX_VOLUMES = {'whoosh': .28, 'pop': .34, 'ding': .25, 'highlight': .30}
# Batch M-02a：BGM 默认基础音量压低到不压人声的铺底区间（0.14~0.20）。
BGM_NORMAL, BGM_DUCKED = .18, .07
VO_REFERENCE = 'assets/voice_reference.wav'
AUDIO_LICENSES = 'assets/audio_licenses.json'
COVER = "assets/draft_cover.jpg"
IMPORTER = "一键导入本机剪映.bat"
CJK_FONTS = (
    "C:/Windows/Fonts/msyh.ttc", "C:/Windows/Fonts/simhei.ttf", "C:/Windows/Fonts/simsun.ttc",
    "/System/Library/Fonts/PingFang.ttc", "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
)


def _dict(value):
    return value if isinstance(value, dict) else {}


def _text(value):
    return value if isinstance(value, str) else ""


def _json(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True)


_OVERLAY_DIRECTION = re.compile(r"依次展示|同步跟读|口播字幕|画面配合|字幕同步")
_OVERLAY_PREFIX = re.compile(r"^\s*(?:(?:花字|贴纸|字幕)\s*[：:]\s*)?(?:依次出现|逐个出现|随后出现|先出现|后出现)?[：:\s]*")
_OVERLAY_QUOTES = re.compile(r"「([^」]{1,20})」|“([^”]{1,20})”|\"([^\"]{1,20})\"|‘([^’]{1,20})’")
_OVERLAY_SPLIT = re.compile(r"[；;。！？!?，,\n]+")
spoken_text = board.strip_audio_notes


def _overlay_texts(raw):
    text = re.sub(r"[（(][^（）()]*[）)]", "", spoken_text(raw))
    # 引号里的词优先，但不能绕过制作指令过滤；同段原文仍可保留未加引号的干净分句。
    quoted = [next(part for part in match.groups() if part is not None) for match in _OVERLAY_QUOTES.finditer(text)]
    prose = _OVERLAY_QUOTES.sub("", text)
    candidates = [clause for part in [*quoted, prose] for clause in _OVERLAY_SPLIT.split(part)]
    cleaned = [_OVERLAY_PREFIX.sub("", part).strip(" \t，,；;。．·:：、") for part in candidates
               if not _OVERLAY_DIRECTION.search(part)]
    # 有引号时，不把包裹引号的编排短语（如「依次弹出」）当成花字。
    if quoted:
        cleaned = [part for part in cleaned if not re.match(r"^(?:依次|逐个|先|再|随后)\s*(?:弹出|出现|展示|显示|呈现)", part)]
    return list(dict.fromkeys(part for part in cleaned if re.search(r"[^\W_]", part)))


def _clean_overlay(raw):
    texts = _overlay_texts(raw)
    return texts[0] if texts else ""


@lru_cache(maxsize=4)
def _cjk_font(size):
    from PIL import ImageFont
    for path in CJK_FONTS:
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            continue
    # 固定路径未命中时，查询 fontconfig 并扫描 Linux/macOS 常见字体目录。
    candidates = []
    try:
        import subprocess
        cp = subprocess.run(
            ["fc-list", "--format=%{file}\n", ":lang=zh"],
            capture_output=True, text=True, timeout=10, check=False,
        )
        candidates.extend(line.strip() for line in cp.stdout.splitlines() if line.strip())
    except (OSError, subprocess.SubprocessError):
        pass
    keywords = ("cjk", "noto", "wqy", "wenquanyi", "sourcehan", "source-han", "sarasa",
                "yahei", "msyh", "simhei", "simsun", "pingfang", "han", "hei", "song",
                "kai", "ming", "uming", "ukai", "arphic", "droid")
    for root in ("/usr/share/fonts", "/usr/local/share/fonts",
                 str(Path.home() / ".fonts"), str(Path.home() / ".local/share/fonts")):
        base = Path(root)
        if not base.is_dir():
            continue
        try:
            candidates.extend(
                str(p) for p in sorted(base.rglob("*"))
                if p.suffix.lower() in (".ttf", ".otf", ".ttc")
                and any(k in p.name.lower() for k in keywords)
            )
        except OSError:
            continue
    seen = set()
    for path in candidates:
        if path in seen:
            continue
        seen.add(path)
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            continue
    raise RuntimeError("系统未找到可用中文字体：请安装 fonts-noto-cjk（或 Microsoft YaHei / Noto Sans CJK / 文泉驿）后重试。")


def _placeholder_png(no, timecode):
    from PIL import Image, ImageDraw
    image = Image.new("RGB", (W, H), (30, 23, 42))
    draw = ImageDraw.Draw(image)
    draw.text((96, 120), f"镜 {no} · {timecode} · 替换实拍", fill="#F5E9FF", font=_cjk_font(44))
    buf = io.BytesIO()
    image.save(buf, "PNG")
    return buf.getvalue()


@lru_cache(maxsize=4)
def _fallback_sfx(kind):
    rate = 48000
    start, end, length = {'whoosh': (340, 1350, .19), 'pop': (520, 250, .13),
                          'ding': (1046, 1046, .27), 'highlight': (784, 494, .32)}[kind]
    pcm = bytearray(round(rate * length) * 2)
    for i in range(len(pcm) // 2):
        t = i / rate
        env = min(1, t / .008) * (1 - t / length) ** 2
        phase = math.tau * (start * t + (end - start) * t * t / (2 * length))
        struct.pack_into('<h', pcm, i * 2, round(9800 * env * (.8 * math.sin(phase) + .2 * math.sin(2 * phase))))
    output = io.BytesIO()
    with wave.open(output, 'wb') as wav:
        wav.setparams((1, 2, rate, 0, 'NONE', 'not compressed'))
        wav.writeframes(pcm)
    return output.getvalue()


@lru_cache(maxsize=1)
def _bgm_wav():
    """免版权 BGM：纯标准库生成的低音量柔和平铺音（简单和弦琶音 + 慢淡入淡出）。

    与节奏卡点音效轨分离，铺底约 -18dB，可单独静音；不含任何受版权保护的采样。
    """
    rate = 48000
    total = BOUNDS[-1]
    n = rate * total
    pcm = bytearray(n * 2)
    # 柔和和弦根音序列（C 大调色彩：C-G-Am-F 循环），低频铺底避免抢口播
    chords = ((130.81, 196.00, 261.63), (98.00, 146.83, 196.00),
              (110.00, 164.81, 220.00), (87.31, 130.81, 174.61))
    beat = 0.5
    for i in range(n):
        t = i / rate
        idx = int(t // (beat * 4)) % len(chords)
        c = chords[idx]
        # 每个音符音量很低，只做铺底氛围
        sample = 0.0
        for freq in c:
            sample += math.sin(math.tau * freq * t) * 0.18
            sample += math.sin(math.tau * freq * 0.5 * t) * 0.10
        # 全局淡入淡出 + 节拍轻微呼吸
        fade_in = min(1.0, t / 2.0)
        fade_out = min(1.0, (total - t) / 2.0)
        breath = 0.82 + 0.18 * math.sin(math.tau * t / (beat * 4))
        sample = round(2400 * sample * fade_in * fade_out * breath)
        struct.pack_into('<h', pcm, i * 2, sample)
    output = io.BytesIO()
    with wave.open(output, 'wb') as wav:
        wav.setparams((1, 2, rate, 0, 'NONE', 'not compressed'))
        wav.writeframes(pcm)
    return output.getvalue()


def _safe_draft_name(value):
    value = ''.join('-' if unicodedata.category(c) == 'Cf' else c for c in unicodedata.normalize('NFKC', value))
    clean = re.sub(r'[\\/:*?"<>|\x00-\x1f]', '-', value).strip(' .')[:76].rstrip(' .')
    if not clean or re.fullmatch(r'(?:CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³])(?:\..*)?', clean, re.I):
        return '剪映草稿'
    return clean


def _basic_wav(frames, *, seconds=None):
    out = io.BytesIO()
    with wave.open(out, 'wb') as wav:
        wav.setparams((2, 2, 48_000, 0, 'NONE', 'not compressed'))
        wav.writeframes(frames if seconds is None else bytes(round(seconds * 48_000) * 4))
    return out.getvalue()


def _speech_span(seg):
    # 给镜头尾部留呼吸缝；字幕和背景音乐避让共用同一时间范围。
    lead = min(160_000, seg['duration'] // 10)
    tail = min(420_000, seg['duration'] // 5)
    return seg['start'] + lead, seg['start'] + seg['duration'] - tail


def _duck_points(segments, total):
    points = {0: BGM_NORMAL, total - 1: BGM_NORMAL}
    for seg in segments:
        if not seg['line'].strip():
            continue
        a, b = _speech_span(seg)
        points.update({max(0, a - 110_000): BGM_NORMAL, a: BGM_DUCKED,
                       b: BGM_DUCKED, min(total - 1, b + 180_000): BGM_NORMAL})
    return sorted(points.items())


def _sfx_events(bounds):
    cuts = [(t * US - 105_000, 'whoosh') for t in bounds[1:-1]]
    accents = [(bounds[1] * US + 140_000, 'pop'),
               (bounds[3] * US + 160_000, 'ding'),
               (bounds[4] * US + 180_000, 'highlight')]
    return sorted(cuts + accents)


def _licensed_asset(folder, relative, ledger, fallback, *, seconds=None):
    source = AUDIO_ROOT / relative
    for candidate in sorted(source.glob('*.mp3')):
        key = candidate.relative_to(AUDIO_ROOT).as_posix()
        license_info = _dict(ledger.get('external', {}).get(key))
        if not all(license_info.get(k) for k in ('source', 'author', 'license')) or not all(
            license_info.get(k) is True for k in ('commercial_use', 'redistribution')
        ):
            continue
        from pyJianYingDraft import AudioMaterial
        try:
            duration = AudioMaterial(str(candidate)).duration
            if duration <= 0 or seconds is not None and duration < seconds * US:
                continue
            path = folder / f'assets/{relative.split("/")[-1]}.mp3'
            path.write_bytes(candidate.read_bytes())
            return path, license_info
        except (OSError, ValueError, RuntimeError, IndexError, StopIteration):
            continue
    key = relative + '/original.wav'
    original = AUDIO_ROOT / key
    path = folder / f'assets/{relative.split("/")[-1]}.wav'
    try:
        with wave.open(str(original), 'rb') as wav:
            if wav.getparams()[:3] != (2, 2, 48_000) or not wav.getnframes():
                raise ValueError('invalid PCM format')
            frames = wav.readframes(wav.getnframes())
        if seconds is not None:
            size = seconds * 48_000 * 4
            frames = (frames * ((size + len(frames) - 1) // len(frames)))[:size]
        path.write_bytes(_basic_wav(frames))
        return path, {**_dict(ledger.get('defaults')), **_dict(ledger.get('assets', {}).get(key))}
    except (OSError, EOFError, wave.Error, ValueError):
        path.write_bytes(fallback())
        return path, {'source': '仓库内公式合成降级', 'author': '本项目', 'license': 'CC0-1.0',
                      'commercial_use': True, 'redistribution': True}


def _attach_audio(jy, draft, folder, key, segments, bounds, track_names):
    total = bounds[-1] * US
    ledger = json.loads((AUDIO_ROOT / 'licenses/audio_licenses.json').read_text(encoding='utf-8'))
    used = {}
    ref = folder / VO_REFERENCE
    ref.write_bytes(_basic_wav(b'', seconds=bounds[-1]))
    draft.add_segment(jy.AudioSegment(str(ref), jy.Timerange(0, total), volume=0), track_names[0])
    used[VO_REFERENCE] = {'source': '空白口播占位', 'author': '本项目', 'license': 'CC0-1.0',
                          'commercial_use': True, 'redistribution': True}
    path, info = _licensed_asset(folder, 'bgm/' + BGM_STYLES[key], ledger, _bgm_wav, seconds=bounds[-1])
    used[path.relative_to(folder).as_posix()] = info
    bgm = jy.AudioSegment(str(path), jy.Timerange(0, total), volume=BGM_NORMAL)
    bgm.add_fade(280_000, 650_000)
    for t, gain in _duck_points(segments, total):
        bgm.add_keyframe(t, gain)
    draft.add_segment(bgm, track_names[1])
    sound = {}
    events = _sfx_events(bounds)
    for i, (t, kind) in enumerate(events):
        if kind not in sound:
            path, info = _licensed_asset(folder, 'sfx/' + kind, ledger, lambda: _fallback_sfx(kind))
            used[path.relative_to(folder).as_posix()] = info
            sound[kind] = jy.AudioMaterial(str(path))
        material = sound[kind]
        end = events[i + 1][0] if i + 1 < len(events) else total
        duration = min(material.duration, end - t, 360_000)
        draft.add_segment(jy.AudioSegment(material, jy.Timerange(t, duration), volume=SFX_VOLUMES[kind]), track_names[2])
    (folder / AUDIO_LICENSES).write_text(_json(used), encoding='utf-8')


def _cover_jpg(primary_name, key):
    """生成草稿封面：纯标准库 Pillow 绘制，作为 draft_cover 引用。

    竖版 1080×1920，深色渐变底 + 主推品名 + 方案角标，避免依赖线上图片。
    """
    from PIL import Image, ImageDraw
    image = Image.new("RGB", (W, H), (24, 18, 36))
    draw = ImageDraw.Draw(image)
    # 顶部渐变（近似：分条填充）
    for y in range(H):
        ratio = y / H
        r = int(24 + 46 * ratio)
        g = int(18 + 24 * ratio)
        b = int(36 + 48 * ratio)
        draw.line([(0, y), (W, y)], fill=(r, g, b))
    # 主推品名（居中，大字）
    title = re.sub(r"[*:?#\\/|]", "", (primary_name or "美妆带货").strip())[:24] or "美妆带货"
    title_font = _cjk_font(88)
    line = ""
    lines = []
    for ch in title:
        if draw.textlength(line + ch, font=title_font) > W - 240:
            lines.append(line)
            line = ch
        else:
            line += ch
    if line:
        lines.append(line)
    y = int(H * 0.42)
    for ln in lines[:2]:
        w = draw.textlength(ln, font=title_font)
        draw.text(((W - w) / 2, y), ln, fill="#F6EDFF", font=title_font)
        y += 118
    # 方案角标
    badge_font = _cjk_font(56)
    badge = f"剪映方案 {key}｜58 秒口播"
    bw = draw.textlength(badge, font=badge_font)
    draw.rounded_rectangle([(W - bw) / 2 - 36, int(H * 0.72), (W + bw) / 2 + 36, int(H * 0.72) + 110],
                           radius=24, fill=(128, 82, 180))
    draw.text(((W - bw) / 2, int(H * 0.72) + 20), badge, fill="#1A1028", font=badge_font)
    # 底部提示
    tip_font = _cjk_font(38)
    tip = "口播字幕 · 花字 · 免版权双音轨"
    tw = draw.textlength(tip, font=tip_font)
    draw.text(((W - tw) / 2, int(H * 0.90)), tip, fill="#C9B8DC", font=tip_font)
    buf = io.BytesIO()
    image.save(buf, "JPEG", quality=88)
    return buf.getvalue()


def _script(text):
    segments = board.parse_script(text)
    starts = list(re.finditer(r"【(?:时间段|时间)】\s*(\d+-\d+s)|【\s*(\d+-\d+s)[^】]{0,12}】", text))
    if not starts:
        starts = list(re.finditer(r"^\s*(\d+-\d+s)\b", text, re.M))
    lines = {}
    for i, match in enumerate(starts):
        label = match.group(1) or match.group(2)
        chunk = text[match.start():starts[i+1].start() if i+1 < len(starts) else len(text)]
        fields = board._marker_blocks(chunk)
        if "line_raw" not in fields and not fields.get("shot"):
            fields = board._inline_fields(chunk)
        lines.setdefault(label, board._split_tone(fields.get("line_raw", ""))[1])
    for seg in segments:
        seg["line"] = lines.get(seg["label"], "")
    return segments


def _srt(segments):
    def stamp(ms):
        sec, ms = divmod(ms, 1000)
        minute, sec = divmod(sec, 60)
        hour, minute = divmod(minute, 60)
        return f"{hour:02d}:{minute:02d}:{sec:02d},{ms:03d}"
    cues = []
    punct = "，。！？；、,.!?;：:"
    # 常见二字词：切点不得落在词中间（如「检查素/材是否完整」「不是实际商/品」）。
    words = ("素材", "商品", "实际", "检查", "完整", "是否", "不是", "产品", "画面", "字幕",
             "镜头", "拍摄", "实拍", "完整", "口播", "花字", "音乐", "音效", "转场", "导出",
             "这个", "那个", "我们", "你们", "他们", "自己", "大家", "姐妹", "真的", "可以",
             "需要", "一定", "非常", "特别", "现在", "以后", "开始", "结束", "效果", "质地",
             "怎么", "什么", "值得", "试试", "一下", "试一下", "也不", "还要", "就是", "没有",
             "这样", "那样", "因为", "所以", "然后", "如果", "其实", "已经", "还是", "只有",
             "一喷", "一抹", "上脸", "成膜", "持妆", "脱妆", "出油", "防水", "防汗", "清爽")
    for item in segments:
        text = re.sub(r"[（(][^（）()]*[）)]|\s+", "", item["line"])
        chunks = []
        while len(text) > 12:
            # 候选切点 8–12 字：优先中文标点后切，且切点后一个字不能是标点。
            options = [i for i in range(min(12, len(text) - 4), 7, -1)
                       if text[i] not in punct and text[i - 1:i + 1] not in words
                       and text[i - 2:i + 1] not in words and text[i - 1:i + 2] not in words]
            cuts = [i for i in options if text[i - 1] in punct]
            cut = (cuts or options or [min(12, len(text) - 4)])[0]
            chunks.append(text[:cut])
            text = text[cut:]
        if text:
            # 末尾不足 3 字并入前一块，避免「下。」这类落单尾字。
            if chunks and len(text) < 3 and text[0] in punct:
                chunks[-1] += text
            else:
                chunks.append(text)
        a_us, b_us = _speech_span(item)
        start, duration = a_us // 1000, (b_us - a_us) // 1000
        elapsed, total = 0, sum(map(len, chunks))
        for chunk in chunks:
            a = start + duration * elapsed // total
            elapsed += len(chunk)
            b = start + duration * elapsed // total
            cues.append(f"{len(cues)+1}\n{stamp(a)} --> {stamp(b)}\n{chunk}\n")
    return "\n".join(cues)


def _created_us(value):
    try:
        dt = datetime.fromisoformat(_text(value))
        delta = (dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)) - datetime(1970, 1, 1, tzinfo=timezone.utc)
        return (delta.days * 86400 + delta.seconds) * US + delta.microseconds
    except (ValueError, OverflowError):
        return 0


def _portable(value, folder, namespace, ids):
    """Retain all library fields, replacing only absolute path prefixes and volatile IDs."""
    if isinstance(value, list):
        return [_portable(x, folder, namespace, ids) for x in value]
    if isinstance(value, dict):
        return {k: _portable(v, folder, namespace, ids) for k, v in value.items()}
    if isinstance(value, str):
        path = value.replace('\\', '/')
        if path == folder or path.startswith(folder + '/'):
            return MACRO + path[len(folder):]
        if re.fullmatch(r"[0-9a-fA-F]{32}|[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}", value):
            return ids.setdefault(value, str(uuid.uuid5(namespace, str(len(ids)))).upper())
    return value


# Batch M-02a：黑框首行醒目提示"无需手动复制到剪映草稿文件夹"。
# cmd.exe 先切到 UTF-8 代码页再回显中文，避免乱码；PowerShell 侧脚本带 BOM 读取。
_BATCH = ('@echo off\r\nchcp 65001>nul\r\n'
          'echo 请直接解压到桌面或下载目录后双击本脚本，无需手动复制到剪映草稿文件夹。\r\n'
          'echo.\r\npowershell.exe -NoProfile -File "%~dp0import_jianying.ps1"\r\npause\r\n').encode('utf-8')
_IMPORT_PS = r'''param([string] $DraftRoot)
$ErrorActionPreference = 'Stop'
function Get-SafeDraftName([string] $value) {
  $clean = ($value.Normalize([Text.NormalizationForm]::FormKC) -replace '[\\/:*?"<>|\x00-\x1f\p{Cf}]', '-').Trim(' ', '.')
  if ($clean.Length -gt 76) { $clean = $clean.Substring(0, 76).TrimEnd(' ', '.') }
  if (-not $clean -or $clean -match '^(CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³])(\..*)?$') { return '剪映草稿' }
  return $clean
}
function Test-DraftRoot([string] $path) {
  if (-not $path) { return $false }
  $leaf = Split-Path -Leaf $path
  return ($leaf -like '*JianyingPro Drafts*' -or $leaf -like '*com.lveditor.draft*' -or $leaf -like '*剪映草稿*')
}
try {
  $source = (Resolve-Path -LiteralPath $PSScriptRoot).Path

  # 1) 检测脚本是否已位于剪映草稿目录内（向上遍历父链，最多 6 级）。
  $inDraftRoot = $false
  $implicitRoot = $null
  $cursor = $source
  for ($i = 0; $i -lt 6; $i++) {
    $parent = Split-Path -Parent $cursor
    if (-not $parent -or $parent -eq $cursor) { break }
    if (Test-DraftRoot $parent) { $inDraftRoot = $true; $implicitRoot = $parent; break }
    $cursor = $parent
  }

  # 2) 自动探测草稿目录：优先"实际已有草稿"的活动目录，再兜底默认路径。
  $roots = @(
    (Join-Path $env:LOCALAPPDATA 'JianyingPro\User Data\Projects\com.lveditor.draft'),
    (Join-Path $env:LOCALAPPDATA 'JianyingPro\User Data\Projects\JianyingPro Drafts'),
    (Join-Path ([Environment]::GetFolderPath('MyDocuments')) 'JianyingPro Drafts')
  )
  $active = $roots | Where-Object {
    (Test-Path -LiteralPath $_ -PathType Container) -and
    (Get-ChildItem -LiteralPath $_ -Directory -ErrorAction SilentlyContinue |
      Where-Object { Test-Path -LiteralPath (Join-Path $_.FullName 'draft_meta_info.json') })
  } | Select-Object -First 1
  $detected = $active
  if (-not $detected) { $detected = $roots | Where-Object { Test-Path -LiteralPath $_ -PathType Container } | Select-Object -First 1 }

  if ($inDraftRoot) {
    $root = $implicitRoot
    Write-Host "检测到本脚本已位于剪映草稿目录内：$root" -ForegroundColor Yellow
    Write-Host '将就地整理为唯一正式草稿，绝不再复制出第二份重复草稿。' -ForegroundColor Yellow
  } else {
    $root = $detected
    if ($DraftRoot) {
      # 显式传参（含自动化导入场景）：跳过交互式 Read-Host，直接校验目标目录。
      $root = $DraftRoot.Trim().Trim('"')
      if (-not (Test-Path -LiteralPath $root -PathType Container)) { throw '指定剪映草稿目录不存在。' }
    } else {
      if ($root) { Write-Host "检测到剪映草稿目录：$root" } else { Write-Host '未自动检测到草稿目录，请粘贴剪映设置中的草稿目录。' }
      do {
        $inputPath = Read-Host '按回车使用上面目录，或粘贴其他草稿目录后回车'
        if ($inputPath) { $root = $inputPath.Trim().Trim('"') }
      } until ($root -and (Test-Path -LiteralPath $root -PathType Container))
    }
    $root = (Resolve-Path -LiteralPath $root).Path
  }

  # 3) 读取正式草稿名。
  $meta = Get-Content -LiteralPath (Join-Path $source 'draft_meta_info.json') -Encoding UTF8 -Raw | ConvertFrom-Json
  $base = Get-SafeDraftName ([string] $meta.draft_name)
  if ([string]::IsNullOrWhiteSpace([string]$meta.draft_name) -or $base -eq '剪映草稿') {
    $id = [guid]::Empty
    if (-not [guid]::TryParse([string]$meta.draft_id, [ref]$id) -or $id -eq [guid]::Empty) {
      throw '草稿名称为空或无法清洗，且草稿 ID 无效。请完整解压后重试。'
    }
    $base = '剪映草稿-' + $id.ToString('N').ToUpperInvariant()
  }
  $dest = Join-Path $root $base
  $sourceResolved = $source
  $destExists = Test-Path -LiteralPath $dest -PathType Container

  # 4) 落位：同一份草稿只保留一个目录。
  if ($destExists -and (Resolve-Path -LiteralPath $dest).Path -ieq $sourceResolved) {
    # 用户已手动改名为正式草稿名并放入草稿目录：原地重写路径，不复制、不移动。
    Write-Host "已处于正式草稿位置，就地更新路径：$dest"
  } elseif ($inDraftRoot -or $sourceResolved.StartsWith($root, [StringComparison]::OrdinalIgnoreCase)) {
    # 误放在草稿目录内（如 ...\JianyingPro Drafts\A）：移动而非复制，避免双份。
    if ($destExists) { Remove-Item -LiteralPath $dest -Recurse -Force }
    Move-Item -LiteralPath $source -Destination $dest -Force
    Write-Host "已就地迁移并重命名为唯一正式草稿：$dest"
  } else {
    # 普通目录（桌面/下载）：复制到草稿目录；同名草稿覆盖更新而非叠加 -2/-3。
    if ($destExists) { Remove-Item -LiteralPath $dest -Recurse -Force }
    Copy-Item -LiteralPath $source -Destination $dest -Recurse
    Write-Host "已导入到草稿目录：$dest"
  }

  # 5) 重写路径宏（此时文件均在 $dest）。
  $encoding = New-Object System.Text.UTF8Encoding($false)
  foreach ($name in @('draft_meta_info.json', 'draft_content.json')) {
    $raw = Get-Content -LiteralPath (Join-Path $dest $name) -Encoding UTF8 -Raw
    $raw = $raw.Replace('##_draftpath_placeholder_0E685133-18CE-45ED-8CB8-2904A212EC80_##', $dest.Replace('\', '/'))
    $data = $raw | ConvertFrom-Json
    if ($name -eq 'draft_meta_info.json') {
      $data.draft_name = $base
      $data.draft_root_path = $root.Replace('\', '/')
      $data.draft_fold_path = $dest.Replace('\', '/')
    } else {
      $data.name = $base
    }
    [IO.File]::WriteAllText((Join-Path $dest $name), ($data | ConvertTo-Json -Depth 100 -Compress), $encoding)
  }
  Write-Host "导入完成：$dest。请打开剪映首页；已打开剪映时可重启后查看。"
} catch {
  Write-Host "导入失败：$($_.Exception.Message)" -ForegroundColor Red
  exit 1
}
'''


def _draft(tmp, key, outputs, script, created_us, primary_name='', *, preview=False):
    import pyJianYingDraft as jy

    plan = board.complete_plan(board.parse_edit_plan(_text(outputs.get('edit_list_' + key))), script)
    edits = {s['time']: s for s in reversed(plan['segments'])}
    spoken = {s['label']: s for s in script}
    guide = board.parse_shooting(_text(outputs.get('shooting_guide')), script)
    shots = {s['time']: s for s in guide['shots']}
    segments = []
    bounds = PREVIEW_BOUNDS if preview else BOUNDS
    for i, (a, b) in enumerate(zip(bounds, bounds[1:]), 1):
        label = f'{BOUNDS[i - 1]}-{BOUNDS[i]}s'
        edit, speech, shot = edits.get(label, {}), spoken.get(label, {}), shots.get(label, {})
        hint = '｜'.join(dict.fromkeys(filter(None, (shot.get('action'), edit.get('scene'), speech.get('shot'))))) or '补拍对应镜头'
        note = re.sub(r'\s+', '', re.split(r'[，、。；｜：,;\n]', hint, maxsplit=1)[0])[:12] or '补拍对应镜头'
        segments.append(dict(time=f'{a}-{b}s', start=a * US, duration=(b-a) * US,
                             hint=hint, note=f'镜{i}｜{note}',
                             overlay=_clean_overlay(edit.get('overlay') or speech.get('overlay') or ''), line=spoken_text(speech.get('line', ''))))
    namespace = uuid.uuid5(uuid.NAMESPACE_URL, 'jianying:' + key + ':' + primary_name + ':' + _json(segments))
    product_token = _safe_draft_name(primary_name)[:36].rstrip(' .')
    name = _safe_draft_name(f'剪映方案{key}-{product_token}-{namespace.hex[:8].upper()}' if primary_name else
                            f'剪映方案{key}-{namespace.hex[:8].upper()}')
    draft = jy.DraftFolder(str(tmp)).create_draft(key, W, H)
    folder = tmp / key
    (folder / 'assets').mkdir()
    track_names = ('主画面占位轨', '导演备注参考轨（默认透明）', '营销花字轨', '口播字幕轨',
                   'AUDIO 1（口播预留）', 'AUDIO 2（背景音乐）', 'AUDIO 3（独立短音效）')
    track_types = (jy.TrackType.video, *(jy.TrackType.text,) * 3, *(jy.TrackType.audio,) * 3)
    for track_type, track_name in zip(track_types, track_names):
        draft.append_track(jy.TrackSpec(track_type, track_name))
    for i, seg in enumerate(segments, 1):
        path = folder / f'assets/shot_{i:02d}.png'
        path.write_bytes(_placeholder_png(i, seg['time']))
        span = jy.Timerange(seg['start'], seg['duration'])
        visual = jy.VideoSegment(jy.VideoMaterial(str(path)), span)
        visual.add_keyframe(jy.KeyframeProperty.uniform_scale, 0, 1.0)
        visual.add_keyframe(jy.KeyframeProperty.uniform_scale, seg['duration'] - 1, 1.018 if i % 2 else 1.024)
        if i in (2, 4):
            visual.add_transition(jy.TransitionType.叠化, duration=180_000)
        draft.add_segment(visual, track_names[0])
        draft.add_segment(
            jy.TextSegment(seg['note'], span, style=jy.TextStyle(size=4, align=1),
                           clip_settings=jy.ClipSettings(alpha=0, transform_y=.76)), track_names[1])
        if seg['overlay']:
            flower = jy.TextSegment(seg['overlay'], span, style=jy.TextStyle(size=9, bold=True, align=1, auto_wrapping=True,
                                    color=(1.0, 0.95, 0.36)), clip_settings=jy.ClipSettings(transform_y=.26),
                                    border=jy.TextBorder(color=(0.08, 0.02, 0.10), width=22.0),
                                    background=jy.TextBackground(color='#1A1028', alpha=.55, round_radius=.18, height=.12, width=.5))
            flower.add_animation(jy.TextIntro.向上滑动, duration=180_000)
            draft.add_segment(flower, track_names[2])
    srt = folder / 'subtitles.srt'
    srt.write_text(_srt(segments), encoding='utf-8', newline='\n')
    # 口播字幕轨：大字号 + 黑色细描边，位于画面下部。
    # import_srt 不接收 border，改用 style_reference 传入带描边的样式片段。
    subtitle_ref = jy.TextSegment("", jy.Timerange(0, US),
                                  style=jy.TextStyle(size=7, bold=True, align=1, auto_wrapping=True, color=(1.0, 1.0, 1.0)),
                                  border=jy.TextBorder(color=(0.0, 0.0, 0.0), width=12.0))
    draft.import_srt(str(srt), track_names[3], clip_settings=jy.ClipSettings(transform_y=-0.58),
                     style_reference=subtitle_ref)
    _attach_audio(jy, draft, folder, key, segments, bounds, track_names[4:])
    draft.save()
    content_path, meta_path = folder / 'draft_content.json', folder / 'draft_meta_info.json'
    content = json.loads(content_path.read_text(encoding='utf-8'))
    meta = json.loads(meta_path.read_text(encoding='utf-8'))
    template_id = content.get('id')
    # 封面：写 draft_cover.jpg，并在 meta 中关联
    (folder / COVER).write_bytes(_cover_jpg(primary_name, key))
    content.update(name=name, create_time=created_us, update_time=created_us)
    meta.update(draft_id=template_id, draft_name=name, draft_fold_path=folder.as_posix(), draft_root_path=folder.as_posix(),
                tm_draft_create=created_us, tm_draft_modified=created_us, tm_duration=bounds[-1] * US,
                draft_cover=MACRO + '/' + COVER)
    ids = {template_id: str(namespace).upper()}
    for path, obj in ((content_path, content), (meta_path, meta)):
        path.write_text(_json(_portable(obj, folder.as_posix(), namespace, ids)), encoding='utf-8')
    missing = '、'.join(s['time'] for s in segments if not s['line'])
    (folder / 'README.md').write_text(
        '> 请直接解压到桌面或下载目录后双击「一键导入本机剪映.bat」，**无需**手动复制到剪映草稿文件夹。\n\n'
        f'# 方案 {key}｜剪映交接\n\n'
        '1. 解压后双击「一键导入本机剪映.bat」即可；脚本会自动定位草稿目录并只生成一份正式草稿，同名草稿覆盖更新。请勿手动复制到剪映草稿目录（会造成 A 与剪映方案两份重复草稿）。\n'
        f'2. 打开剪映首页点击该草稿。时间轴 {bounds[-1]} 秒，含七轨；依次替换五段主画面。导演备注轨默认透明，选中片段并提高不透明度即可查看。\n'
        '3. AUDIO 1 是静音口播占位（替换实录后恢复音量）；AUDIO 2 背景音乐淡入淡出、低音量铺底；AUDIO 3 是可独立移动、调音量的短音效。素材来源及许可见 assets/audio_licenses.json。\n'
        '字幕已写入草稿，无须重复导入。最终发布前请试听并核查发布口径、价格及素材授权。\n\n'
        f'商品原名：{primary_name or "未指定"}\n\n## 完整剪辑清单\n\n'
        + '\n'.join(f'- 镜 {i}｜{s["time"]}：{s["hint"]}' for i, s in enumerate(segments, 1)) + '\n'
        + (f'\n以下时间段没有明确终稿台词，已留空：{missing}。\n' if missing else ''), encoding='utf-8')
    (folder / IMPORTER).write_bytes(_BATCH)
    (folder / 'import_jianying.ps1').write_text(_IMPORT_PS, encoding='utf-8-sig')
    return folder


def build_jianying_zip(result: dict, plan: Plan = 'A', *, created_at: str = '', preview: bool = False) -> bytes:
    if plan not in (*PLANS, 'all'):
        raise ValueError('plan must be A, B, C or all')
    if preview and plan != 'A':
        raise ValueError('short preview is available only for plan A')
    result = _dict(result)
    outputs = _dict(result.get('outputs'))
    selection = _dict(result.get('selection'))
    primary = _dict(selection.get('primary'))
    primary_name = _text(primary.get('title') or primary.get('full_name') or primary.get('name')) or ''
    script = _script(_text(outputs.get('script_final')))
    created_us = _created_us(created_at or result.get('created_at'))
    buffer = io.BytesIO()
    with TemporaryDirectory(prefix='jianying-') as directory, zipfile.ZipFile(buffer, 'w') as archive:
        tmp = Path(directory)
        for key in PLANS if plan == 'all' else (plan,):
            folder = _draft(tmp, key, outputs, script, created_us, primary_name, preview=preview)
            for path in sorted(folder.rglob('*')):
                if path.is_file():
                    entry_name = path.relative_to(tmp).as_posix()
                    if preview:
                        name = json.loads((folder / 'draft_meta_info.json').read_text(encoding='utf-8'))['draft_name']
                        entry_name = name + '/' + path.relative_to(folder).as_posix()
                    entry = zipfile.ZipInfo(entry_name)
                    entry.create_system = 0
                    archive.writestr(entry, path.read_bytes(), compress_type=zipfile.ZIP_DEFLATED)
    return buffer.getvalue()
