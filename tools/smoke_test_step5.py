# -*- coding: utf-8 -*-
"""步骤 ⑤ 自测：Windows 绿色包 + 跨端（不联网跑真机，只验结构与可启动性）。

验证点：
- runtime/：python.exe、DLL、标准库、全部依赖包、原生扩展齐全。
- 启动器：.bat（CRLF、防闪退 pause、优先 runtime、写日志）、
  .command（LF、可执行位、自动建 venv）。
- 打包：密钥扫描通过、zip 完整、无 data//密钥文件、含 runtime/、
  .command 权限保留、MANIFEST 与 sha256 一致。
- 包内应用通过进程内测试客户端验证 /health 与 /；不启动工作台进程。
"""
import hashlib
import os
import pathlib
import subprocess
import sys
import tempfile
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

    # 临时目录内打包，避免清理或覆盖项目中已有交付物。
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="wb-step5-"))
    bp.DIST = tmp / "dist"
    bp.STAGE = bp.DIST / "美妆带货智能体工作台"
    rc = bp.main()
    check("打包脚本成功", rc == 0)
    zip_path = bp.DIST / bp.ZIP_NAME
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
    manifest = (bp.DIST / "MANIFEST.txt").read_text(encoding="utf-8")
    sha = hashlib.sha256(zip_path.read_bytes()).hexdigest()
    check("MANIFEST sha256 一致", sha in manifest)
    # 解压副本中的 ASGI 应用在进程内请求，不监听端口、不启动桌面工作台。
    with zipfile.ZipFile(zip_path) as z:
        z.extractall(tmp)
    pkg = tmp / "美妆带货智能体工作台"
    code = (
        "import sys; sys.dont_write_bytecode = True; sys.path.insert(0, sys.argv[1]); "
        "exec('def offline(event, args):\\n"
        " if event in (\"socket.connect\", \"socket.getaddrinfo\", \"socket.sendto\"):\\n"
        "  host = args[1][0] if event != \"socket.getaddrinfo\" and isinstance(args[1], tuple) else args[0]\\n"
        "  if host not in (\"127.0.0.1\", \"::1\", \"localhost\", None): raise RuntimeError(\"OFFLINE NETWORK BLOCK\")'); "
        "sys.addaudithook(offline); "
        "from fastapi.testclient import TestClient; from app.main import app; "
        "client=TestClient(app); health=client.get('/health'); index=client.get('/'); "
        "assert health.status_code == index.status_code == 200; "
        "assert 'beauty-workbench' in health.text and 'runBtn' in index.text"
    )
    probe = subprocess.run([str(pkg / "runtime" / "python.exe"), "-c", code, str(pkg)], cwd=pkg,
                           env=dict(os.environ, DATA_SOURCE_MODE="sample", PYTHONPATH=str(pkg)),
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
    check("打包产物离线 ASGI 路由可用", probe.returncode == 0, probe.stderr)
    # ---------- 文档 ----------
    check("README 含快速开始", "启动工作台.bat" in (ROOT / "README.md").read_text(encoding="utf-8"))
    check("跨端说明在", (ROOT / "docs" / "跨端适配说明.md").exists())
    check("WorkBuddy 交接单在", (ROOT / "docs" / "WorkBuddy-交接单.md").exists())

    print(f"\n通过 {passed} 项，失败 {failed} 项")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
