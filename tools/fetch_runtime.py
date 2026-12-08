# -*- coding: utf-8 -*-
"""构建 Windows 免装 Python 绿色运行时（runtime/）。

在任意联网机器上运行（本机 Linux 已实测可构建）：
  python3 tools/fetch_runtime.py [--python 3.12.8] [--force]

步骤：
1. 下载 Windows embeddable Python（python.org 官方 zip）。
2. 解压到 runtime/，写 python312._pth（加 Lib\\site-packages + import site）。
3. 用本机 pip 以 --platform win_amd64 下载全部依赖的 Windows 轮子，
   解压到 runtime/Lib/site-packages（纯解压，不执行 Windows 二进制）。
4. 把 get-pip.py 一并存入 runtime/，供 Windows 端后续自行升级依赖。
5. 结构校验：python.exe、sqlite3、ssl、全部依赖包齐全。

注意：本机无法执行 Windows 的 python.exe，运行时最终验证
需在 Windows 真机上双击 启动工作台.bat（Quinn 本地验收）。
"""
import argparse
import pathlib
import shutil
import subprocess
import sys
import urllib.request
import zipfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
RUNTIME = ROOT / "runtime"

PY_VERSION = "3.12.8"
EMBED_URL = (
    f"https://www.python.org/ftp/python/{PY_VERSION}/"
    f"python-{PY_VERSION}-embed-amd64.zip"
)
GET_PIP_URL = "https://bootstrap.pypa.io/get-pip.py"


def download(url: str, dest: pathlib.Path) -> None:
    print(f"下载 {url}")
    req = urllib.request.Request(url, headers={"User-Agent": "beauty-workbench/1.0"})
    with urllib.request.urlopen(req, timeout=120) as r, open(dest, "wb") as f:
        shutil.copyfileobj(r, f)
    print(f"  -> {dest} ({dest.stat().st_size / 1024 / 1024:.1f} MB)")


def unpack_wheel(whl: pathlib.Path, target: pathlib.Path) -> None:
    with zipfile.ZipFile(whl) as z:
        z.extractall(target)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--python", default=PY_VERSION)
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()
    version = args.python
    embed_url = EMBED_URL.replace(PY_VERSION, version)

    if RUNTIME.exists():
        if not args.force:
            print(f"runtime/ 已存在，加 --force 才会重建")
            return 0
        shutil.rmtree(RUNTIME)
    RUNTIME.mkdir(parents=True)
    tmp = ROOT / "data" / ".runtime-tmp"
    tmp.mkdir(parents=True, exist_ok=True)

    # 1. embeddable Python
    zip_path = tmp / f"python-{version}-embed-amd64.zip"
    download(embed_url, zip_path)
    with zipfile.ZipFile(zip_path) as z:
        z.extractall(RUNTIME)
    major_minor = ".".join(version.split(".")[:2])  # 3.12
    major_nodot = major_minor.replace(".", "")  # 312

    # 2. _pth：启用 site-packages + site 模块
    pth = RUNTIME / f"python{major_nodot}._pth"
    pth.write_text(
        f"python{major_nodot}.zip\n.\nLib\\site-packages\nimport site\n",
        encoding="utf-8",
    )
    print(f"已写 {pth.name}")

    # 3. get-pip.py（供 Windows 端后续升级用）
    download(GET_PIP_URL, RUNTIME / "get-pip.py")

    # 4. 下载 Windows 轮子并解压进 site-packages
    site_packages = RUNTIME / "Lib" / "site-packages"
    site_packages.mkdir(parents=True, exist_ok=True)
    wheels_dir = tmp / "wheels"
    wheels_dir.mkdir(exist_ok=True)
    req = ROOT / "requirements.txt"
    print("下载 Windows 轮子（--platform win_amd64）…")
    subprocess.run(
        [
            sys.executable, "-m", "pip", "download",
            "--only-binary=:all:",
            "--platform", "win_amd64",
            "--python-version", major_minor,
            "--implementation", "cp",
            "--abi", f"cp{major_nodot}",
            "-r", str(req),
            "-d", str(wheels_dir),
        ],
        check=True,
    )
    # 再下载 pip 自身的轮子（让 Windows 端可用 runtime\\python.exe -m pip）
    subprocess.run(
        [
            sys.executable, "-m", "pip", "download",
            "--only-binary=:all:",
            "--platform", "win_amd64",
            "--python-version", major_minor,
            "--implementation", "cp",
            "--abi", f"cp{major_nodot}",
            "pip",
            "-d", str(wheels_dir),
        ],
        check=True,
    )
    for whl in sorted(wheels_dir.glob("*.whl")):
        print(f"  解压 {whl.name}")
        unpack_wheel(whl, site_packages)
    shutil.rmtree(tmp)

    # 5. 结构校验
    problems = []
    exe = RUNTIME / "python.exe"
    if not exe.exists():
        problems.append("缺少 python.exe")
    stdlib_zip = RUNTIME / f"python{major_nodot}.zip"
    if stdlib_zip.exists():
        with zipfile.ZipFile(stdlib_zip) as z:
            names = set(z.namelist())
            # embeddable 发行版的标准库是预编译 .pyc，不是 .py 源码
            for mod in ("sqlite3/__init__.pyc", "ssl.pyc", "json/__init__.pyc",
                        "http/client.pyc", "urllib/request.pyc"):
                if mod not in names:
                    problems.append(f"标准库缺 {mod}")
    else:
        problems.append(f"缺少 {stdlib_zip.name}")
    for dll in (f"python{major_nodot}.dll", "_sqlite3.pyd", "_ssl.pyd"):
        if not (RUNTIME / dll).exists():
            problems.append(f"缺少 {dll}")
    for pkg in ("fastapi", "uvicorn", "pydantic", "httpx", "jinja2",
                "dotenv", "cryptography", "starlette", "anyio", "pip"):
        if not (site_packages / pkg).exists():
            problems.append(f"site-packages 缺 {pkg}")
    if problems:
        print("校验失败：")
        for p in problems:
            print("  -", p)
        return 1
    print(f"\n绿色运行时就绪：{RUNTIME}（{sum(f.stat().st_size for f in RUNTIME.rglob('*') if f.is_file()) / 1024 / 1024:.1f} MB）")
    print("Windows 端验证：双击 启动工作台.bat，见浏览器打开工作台即成功。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
