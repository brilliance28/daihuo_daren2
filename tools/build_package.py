# -*- coding: utf-8 -*-
"""打包 Windows 绿色便携包（dist/）。

  python3 tools/build_package.py [--no-runtime]

产出：
  dist/美妆带货智能体工作台-Windows-v1.zip
  dist/MANIFEST.txt（文件清单 + 大小 + sha256）

打包规则：
- 包含：app/、run.py、requirements.txt、.env.example、README.md、docs/、
  启动工作台.bat/.command、tools/、blueprint/（只读参考）、runtime/（如有）。
- 绝不包含：data/（内有密钥与数据库）、.venv、__pycache__、*.pyc、
  .git、dist/、*.log、.DS_Store。
- 打包前做密钥扫描：命中真实形态的 Key 即失败（已登记的占位符除外）。
"""
import argparse
import hashlib
import pathlib
import re
import shutil
import time
import zipfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
DIST = ROOT / "dist"
STAGE = DIST / "美妆带货智能体工作台"
ZIP_NAME = "美妆带货智能体工作台-Windows-v1.zip"

INCLUDE = [
    "app", "run.py", "requirements.txt", ".env.example", "README.md",
    "docs", "启动工作台.bat", "start.bat", "启动工作台.command", "launcher.vbs",
    "安装到桌面.bat", "安装到桌面.command", "app_icon.ico", "app_icon.icns",
    "app_icon.png", "美妆带货智能体工作台桌面图标.png",
    "install.py", "tools", "blueprint", "runtime",
]
EXCLUDE_DIRS = {".venv", "__pycache__", ".git", "dist", "data"}
EXCLUDE_SUFFIXES = {".pyc", ".pyo", ".log", ".DS_Store"}

# 真实密钥形态（占位符 ep-xxxxxxxxxxxxxxxx 已在 allowlist 里排除）
SECRET_PATTERNS = [
    (r"sk-[A-Za-z0-9_-]{16,}", "OpenAI 风格 Key"),
    (r"sk-ant-[A-Za-z0-9_-]{16,}", "Anthropic Key"),
    (r"AKIA[0-9A-Z]{16}", "AWS Access Key"),
    (r"xox[baprs]-[A-Za-z0-9-]{10,}", "Slack Token"),
    (r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----", "私钥"),
    (r"ak_[A-Za-z0-9]{20,}", "蝉妈妈 API Key"),
]
ALLOWLIST = {"ep-xxxxxxxxxxxxxxxx", "ep-xxxxxxxx"}  # 文档与表单里的 Endpoint ID 占位符


def secret_scan(paths: list[pathlib.Path]) -> list[str]:
    """只扫第一方文件：runtime/ 是下载的官方发行版与第三方轮子，
    里面有大量形似密钥的随机串（如 pip 内置的 SPDX 文本、get-pip.py），
    扫它只会出误报；dist-info 同理。"""
    hits = []
    seen = set()
    for p in paths:
        rel = p.relative_to(ROOT)
        if "runtime" in rel.parts or ".dist-info" in str(rel):
            continue
        try:
            text = p.read_text(encoding="utf-8", errors="ignore")
        except Exception:
            continue
        for pattern, label in SECRET_PATTERNS:
            for m in re.finditer(pattern, text):
                if m.group(0) in ALLOWLIST:
                    continue
                key = (str(rel), label, m.group(0)[:12])
                if key in seen:
                    continue
                seen.add(key)
                hits.append(f"{rel}: 疑似{label} {m.group(0)[:12]}…")
        # ep- 开头的真实 Endpoint ID（占位符除外）
        for m in re.finditer(r"ep-[A-Za-z0-9]{8,}", text):
            if m.group(0) not in ALLOWLIST:
                key = (str(rel), "ep", m.group(0)[:12])
                if key in seen:
                    continue
                seen.add(key)
                hits.append(f"{rel}: 疑似火山 Endpoint ID {m.group(0)[:12]}…")
    return hits


def collect_files() -> list[pathlib.Path]:
    files = []
    for name in INCLUDE:
        src = ROOT / name
        if not src.exists():
            print(f"  跳过不存在的 {name}")
            continue
        if src.is_file():
            files.append(src)
        else:
            for p in sorted(src.rglob("*")):
                if not p.is_file():
                    continue
                if any(part in EXCLUDE_DIRS for part in p.parts[len(ROOT.parts):]):
                    continue
                if p.suffix in EXCLUDE_SUFFIXES or p.name == ".DS_Store":
                    continue
                files.append(p)
    return files


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-runtime", action="store_true",
                    help="不含 runtime/（用户需自行运行 tools/fetch_runtime.bat）")
    args = ap.parse_args()
    files = collect_files()
    if args.no_runtime:
        files = [f for f in files if "runtime" not in f.parts[len(ROOT.parts):]]
    hits = secret_scan(files)
    if hits:
        print("密钥扫描失败，禁止打包：")
        for h in hits:
            print("  -", h)
        return 1
    print(f"密钥扫描通过（{len(files)} 个文件）")
    if DIST.exists():
        shutil.rmtree(DIST)
    STAGE.mkdir(parents=True)
    for f in files:
        rel = f.relative_to(ROOT)
        dest = STAGE / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(f, dest)
    zip_path = DIST / ZIP_NAME
    manifest_lines = []
    total = 0
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for f in sorted(STAGE.rglob("*")):
            if not f.is_file():
                continue
            arc = f.relative_to(DIST)
            # 部分轮子/嵌入包文件的时间戳早于 1980，zip 格式不支持；
            # 注意 localtime 会把 UTC 1980-01-01 换算成 1979 年（美西时区），
            # 所以直接按本地年月判断，低于 1980 就定到 1980-01-01。
            mtime = f.stat().st_mtime
            lt = time.localtime(mtime)
            date_time = (1980, 1, 1, 0, 0, 0) if lt.tm_year < 1980 else lt[:6]
            info = zipfile.ZipInfo(str(arc), date_time=date_time)
            mode = 0o755 if f.name.endswith(".command") else 0o644
            info.external_attr = (mode & 0xFFFF) << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(info, f.read_bytes())
            h = hashlib.sha256(f.read_bytes()).hexdigest()
            total += f.stat().st_size
            manifest_lines.append(f"{h}  {f.stat().st_size:>10}  {arc}")
    (DIST / "MANIFEST.txt").write_text(
        f"美妆带货智能体工作台 Windows 绿色包 v1\n"
        f"文件数：{len(manifest_lines)}，合计 {total / 1024 / 1024:.1f} MB\n"
        f"zip sha256：{hashlib.sha256(zip_path.read_bytes()).hexdigest()}\n\n"
        + "\n".join(manifest_lines),
        encoding="utf-8",
    )
    print(f"\n打包完成：{zip_path}（{zip_path.stat().st_size / 1024 / 1024:.1f} MB）")
    print(f"清单：{DIST / 'MANIFEST.txt'}")
    print("Windows 端：解压后双击「安装到桌面.bat」→ 桌面生成图标，以后双击图标启动（不弹黑窗口）。")
    print("           快捷方式直接指向 runtime\\pythonw.exe run.py，不依赖 .vbs / .bat（Win11 24H2 起 VBScript 会失效）。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
