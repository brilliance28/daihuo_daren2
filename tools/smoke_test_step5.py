# -*- coding: utf-8 -*-
"""步骤 ⑤ 自测：Windows 绿色包 + 跨端（不联网跑真机，只验结构与可启动性）。

验证点：
- runtime/：python.exe、DLL、标准库、全部依赖包、原生扩展齐全。
- 启动器：.bat（CRLF、防闪退 pause、优先 runtime、写日志）、
  .command（LF、可执行位、自动建 venv）。
- 打包：密钥扫描通过、zip 完整、无 data//密钥文件、含 runtime/、
  .command 权限保留、MANIFEST 与 sha256 一致。
- 打包产物可启动：解压到临时目录，用本机 Python 跑 run.py，
  /health 与 / 均 200（验证包内代码完整；Windows python.exe 本机无法执行，
  最终验证在 Windows 真机双击 .bat）。
"""
import hashlib
import os
import pathlib
import subprocess
import sys
import tempfile
import time
import zipfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

passed = failed = 0


def check(name: str, ok: bool, detail: str = "") -> None:
    global passed, failed
    if ok:
        passed += 1
        print(f"PASS {name}")
    else:
        failed += 1
        print(f"FAIL {name} — {detail}")


def main() -> int:
    rt = ROOT / "runtime"
    sp = rt / "Lib" / "site-packages"
    # ---------- runtime/ ----------
    check("runtime/python.exe 在", (rt / "python.exe").exists())
    check("runtime 关键 DLL 在",
          all((rt / d).exists() for d in
              ("python312.dll", "vcruntime140.dll", "_sqlite3.pyd", "_ssl.pyd",
               "sqlite3.dll", "libssl-3.dll")))
    with zipfile.ZipFile(rt / "python312.zip") as z:
        names = set(z.namelist())
    check("runtime 标准库含 sqlite3/ssl",
          "sqlite3/__init__.pyc" in names and "ssl.pyc" in names)
    check("runtime _pth 配好",
          (rt / "python312._pth").read_text(encoding="utf-8").count("site-packages") == 1
          and "import site" in (rt / "python312._pth").read_text(encoding="utf-8"))
    check("runtime 依赖包齐全",
          all((sp / p).exists() for p in
              ("fastapi", "uvicorn", "pydantic", "httpx", "jinja2", "dotenv",
               "cryptography", "starlette", "anyio", "pip")))
    check("runtime 原生扩展在",
          (sp / "pydantic_core" / "_pydantic_core.cp312-win_amd64.pyd").exists()
          and (sp / "cryptography" / "hazmat" / "bindings" / "_rust.pyd").exists())
    # ---------- 启动器 ----------
    bat = ROOT / "启动工作台.bat"
    bat_bytes = bat.read_bytes()
    check(".bat 是 CRLF", b"\r\n" in bat_bytes)
    check(".bat 优先 runtime", b"runtime\\python.exe" in bat_bytes)
    check(".bat 防闪退 pause", bat_bytes.count(b"pause") >= 1)
    check(".bat 写启动日志", b"startup.log" in bat_bytes)
    cmd = ROOT / "启动工作台.command"
    check(".command 可执行", os.access(cmd, os.X_OK))
    check(".command 自动建 venv", b".venv" in cmd.read_bytes()
          and b"pip install" in cmd.read_bytes())
    check("fetch_runtime 三件套在",
          all((ROOT / p).exists() for p in
              ("tools/fetch_runtime.py", "tools/fetch_runtime.ps1",
               "tools/fetch_runtime.bat")))
    # ---------- 桌面安装器 ----------
    check("install.py 在", (ROOT / "install.py").exists())
    check("安装到桌面.bat 在", (ROOT / "安装到桌面.bat").exists())
    check("launcher.vbs 在", (ROOT / "launcher.vbs").exists())
    check("app_icon.ico 在", (ROOT / "app_icon.ico").exists())
    install_src = (ROOT / "install.py").read_text(encoding="utf-8")
    check("安装器含 copytree", "copytree" in install_src, "")
    check("安装器创建桌面快捷方式", "CreateShortcut" in install_src, "")
    check("安装器含开始菜单", "Start Menu" in install_src, "")
    # 快捷方式目标必须是 pythonw.exe（Win11 24H2 起 VBScript 引擎会失效）
    check("安装器优先 pythonw.exe", "pythonw.exe" in install_src, "")
    check("安装器传 run.py 参数", '"run.py"' in install_src or "'run.py'" in install_src, "")
    check("安装器有 VBS 兜底", "launcher.vbs" in install_src, "")
    check("安装器支持 Arguments", "sc.Arguments" in install_src, "")
    vbs_src = (ROOT / "launcher.vbs").read_text(encoding="utf-8")
    check("VBS 纯 ASCII", all(ord(c) < 128 for c in vbs_src), "")
    check("VBS 优先 pythonw 兜底 start.bat",
          "pythonw.exe" in vbs_src and "start.bat" in vbs_src, "")
    check("start.bat 存在", (ROOT / "start.bat").exists(), "")
    check("start.bat 纯 ASCII", all(ord(c) < 128 for c in
                                    (ROOT / "start.bat").read_text(encoding="utf-8")), "")
    bat_src = (ROOT / "安装到桌面.bat").read_text(encoding="utf-8")
    check("安装 bat 调 install.py", "install.py" in bat_src, "")
    # ---------- 启动器健壮性 ----------
    run_src = (ROOT / "run.py").read_text(encoding="utf-8")
    check("run.py 用 ShellExecuteW 开浏览器", "ShellExecuteW" in run_src, "")
    check("run.py 探测禁代理", "ProxyHandler({})" in run_src, "")
    check("run.py 单实例复用", "find_running" in run_src, "")
    check("run.py 独立日志文件", "startup.log" in run_src and "_log" in run_src, "")
    # ---------- 打包 ----------
    import tools.build_package as bp

    rc = bp.main()
    check("打包脚本成功", rc == 0)
    zip_path = ROOT / "dist" / bp.ZIP_NAME
    check("zip 已生成", zip_path.exists() and zip_path.stat().st_size > 10_000_000,
          f"{zip_path.stat().st_size if zip_path.exists() else 0} bytes")
    with zipfile.ZipFile(zip_path) as z:
        bad = z.testzip()
        names = z.namelist()
    check("zip 完整无损", bad is None, str(bad))
    check("zip 无 data//密钥文件",
          not any("/data/" in n or n.endswith((".key", ".db")) for n in names))
    check("zip 含 runtime 与启动器",
          any("runtime/python.exe" in n for n in names)
          and any(n.endswith("启动工作台.bat") for n in names)
          and any(n.endswith("启动工作台.command") for n in names))
    with zipfile.ZipFile(zip_path) as z:
        info = z.getinfo([n for n in names if n.endswith("启动工作台.command")][0])
    check("zip 保留 .command 执行位", (info.external_attr >> 16) & 0o777 == 0o755,
          oct((info.external_attr >> 16) & 0o777))
    manifest = (ROOT / "dist" / "MANIFEST.txt").read_text(encoding="utf-8")
    sha = hashlib.sha256(zip_path.read_bytes()).hexdigest()
    check("MANIFEST sha256 一致", sha in manifest)
    # ---------- 打包产物可启动 ----------
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="wb-step5-"))
    with zipfile.ZipFile(zip_path) as z:
        z.extractall(tmp)
    pkg = tmp / "美妆带货智能体工作台"
    env = dict(os.environ, PORT="18098", PYTHONPATH=str(pkg))
    proc = subprocess.Popen(
        [sys.executable, "run.py"], cwd=str(pkg), env=env,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        import urllib.request
        ok_health = ok_index = False
        for _ in range(30):
            time.sleep(1)
            try:
                with urllib.request.urlopen("http://127.0.0.1:18098/health", timeout=2) as r:
                    ok_health = r.status == 200 and b"beauty-workbench" in r.read()
                with urllib.request.urlopen("http://127.0.0.1:18098/", timeout=2) as r:
                    ok_index = r.status == 200 and "美妆带货智能体工作台".encode() in r.read()
                break
            except Exception:
                continue
        check("打包产物服务可启动", ok_health and ok_index,
              f"health={ok_health} index={ok_index}")
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except Exception:
            proc.kill()
    # ---------- 文档 ----------
    check("README 含快速开始", "启动工作台.bat" in (ROOT / "README.md").read_text(encoding="utf-8"))
    check("跨端说明在", (ROOT / "docs" / "跨端适配说明.md").exists())
    check("WorkBuddy 交接单在", (ROOT / "docs" / "WorkBuddy-交接单.md").exists())

    print(f"\n通过 {passed} 项，失败 {failed} 项")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
