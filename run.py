#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""美妆带货智能体工作台 — 唯一启动入口。

用法：
  python  run.py     # 带控制台（调试）
  pythonw run.py     # 无控制台（桌面快捷方式走这条，不弹黑窗口）

行为：
  1. 若已有实例在跑，直接打开浏览器后退出，不重复起第二个进程；
  2. 否则自动检测空闲端口（默认从 8000 起）、初始化数据库、启动 FastAPI 服务；
  3. 服务就绪后自动打开浏览器；所有关键步骤写入 data\\logs\\startup.log。
只绑 127.0.0.1（本机），全程相对路径，可随文件夹整体复制分发。
"""
import ctypes
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

LOG_DIR = ROOT / "data" / "logs"
LOG_FILE = LOG_DIR / "startup.log"
URL_FILE = LOG_DIR / "server_url.txt"
SERVICE_MARK = "beauty-workbench"

# 本机探测一律直连，绝不走系统代理（企业机器常配 http_proxy，会把 127.0.0.1 也劫走）
_DIRECT = urllib.request.build_opener(urllib.request.ProxyHandler({}))

# stdout 是否已被接到日志文件（pythonw 场景）。接了就不再重复写文件。
_STREAM_TO_FILE = False


def _log(msg: str) -> None:
    """关键步骤双写：控制台（若有）+ 日志文件。

    不依赖 sys.stdout 是否可用 —— pythonw.exe 下 stdout 为 None，
    此时已由 _ensure_streams 接到日志文件，这里只 print 一次即可，
    避免同一条日志重复落盘。
    """
    global _STREAM_TO_FILE
    line = f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {msg}"
    try:
        if sys.stdout is not None:
            print(line, flush=True)
    except Exception:
        pass
    if _STREAM_TO_FILE:
        return
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        with open(LOG_FILE, "a", encoding="utf-8", errors="replace") as f:
            f.write(line + "\n")
    except Exception:
        pass


def _ensure_streams() -> None:
    """pythonw.exe 下 sys.stdout / sys.stderr 为 None，print 会直接抛异常。

    把两个流接到日志文件，让 uvicorn 的日志也能落盘可查。
    """
    global _STREAM_TO_FILE
    if sys.stdout is not None and sys.stderr is not None:
        return
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        stream = open(LOG_FILE, "a", encoding="utf-8", errors="replace", buffering=1)
    except Exception:
        return
    if sys.stdout is None:
        sys.stdout = stream
        _STREAM_TO_FILE = True
    if sys.stderr is None:
        sys.stderr = stream


def find_free_port(start: int = 8000, tries: int = 50) -> int:
    """从 start 起找第一个可绑定的端口。"""
    for port in range(start, start + tries):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    raise RuntimeError(f"在 {start}~{start + tries - 1} 之间没有空闲端口")


def _tcp_open(port: int, timeout: float = 0.2) -> bool:
    """快速判断端口上是否有人监听（不走代理、不解析 DNS）。"""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(timeout)
        return s.connect_ex(("127.0.0.1", port)) == 0


def _http_ready(url: str, timeout: float = 0.8) -> bool:
    """HTTP 层确认是本工作台（而不是别的程序占了同一端口）。"""
    try:
        req = urllib.request.Request(url.rstrip("/") + "/health",
                                     headers={"User-Agent": "workbench-launcher"})
        with _DIRECT.open(req, timeout=timeout) as resp:
            body = resp.read(512).decode("utf-8", "ignore")
        return SERVICE_MARK in body
    except Exception:
        return False


def find_running(start: int = 8000, tries: int = 10) -> str:
    """在很小的端口区间内找已在运行的实例，找到返回访问地址，否则空串。

    先用 TCP 快筛（毫秒级），只有端口真的有人监听才发 HTTP 校验，
    避免启动时挨个端口等超时。
    """
    for port in range(start, start + tries):
        if not _tcp_open(port):
            continue
        url = f"http://127.0.0.1:{port}"
        if _http_ready(url):
            return url
    return ""


def _shell_execute(url: str) -> bool:
    """走 Windows ShellExecute 打开默认浏览器（等价于用户双击链接）。"""
    if not sys.platform.startswith("win"):
        return False
    try:
        rc = ctypes.windll.shell32.ShellExecuteW(None, "open", url, None, None, 1)
        return rc > 32  # >32 表示成功
    except Exception:
        return False


def _platform_open(url: str) -> bool:
    """macOS / Linux 用系统 open 命令，在 .app 里双击也能起浏览器。"""
    cmd = None
    if sys.platform == "darwin":
        cmd = ["open", url]
    elif sys.platform.startswith("linux"):
        cmd = ["xdg-open", url]
    if not cmd:
        return False
    try:
        subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        _log(f"浏览器已打开（{cmd[0]}）：{url}")
        return True
    except Exception as exc:
        _log(f"{cmd[0]} 打开失败：{exc}")
        return False


def open_browser(url: str) -> bool:
    """四级兜底打开浏览器，逐级记录结果便于排障。"""
    if _platform_open(url):
        return True
    if _shell_execute(url):
        _log(f"浏览器已打开（ShellExecute）：{url}")
        return True
    _log("ShellExecute 打开失败，尝试 os.startfile …")

    startfile = getattr(os, "startfile", None)
    if startfile is not None:
        try:
            startfile(url)
            _log(f"浏览器已打开（os.startfile）：{url}")
            return True
        except Exception as exc:
            _log(f"os.startfile 失败：{exc}")

    try:
        if webbrowser.open(url, new=2):
            _log(f"浏览器已打开（webbrowser）：{url}")
            return True
    except Exception as exc:
        _log(f"webbrowser 失败：{exc}")

    try:
        subprocess.Popen(["cmd", "/c", "start", "", url],
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        _log(f"浏览器已打开（cmd start）：{url}")
        return True
    except Exception as exc:
        _log(f"cmd start 失败：{exc}")

    _log("四级兜底全部失败，请手动复制地址到浏览器打开。")
    return False


def _open_when_ready(url: str) -> None:
    """等端口真正监听后再开浏览器，避免打开空白页/报错页。

    用 TCP 探测（毫秒级、不受代理影响），最多等 20 秒；
    超时也照样尝试打开一次，页面会随服务就绪自动刷新成功。
    """
    port = int(url.rsplit(":", 1)[-1])
    deadline = time.time() + 20
    while time.time() < deadline:
        if _tcp_open(port):
            _log(f"服务端口已就绪（{port}），准备打开浏览器。")
            break
        time.sleep(0.3)
    else:
        _log(f"等待端口 {port} 超时，仍尝试打开浏览器。")

    time.sleep(0.4)  # 给 uvicorn 一点时间完成路由挂载
    if not open_browser(url):
        _log(f"请手动访问：{url}")


def main() -> int:
    _ensure_streams()
    _log("=" * 50)
    _log("启动工作台 …")

    from app.config import settings
    from app.db.init_db import init_db

    base_port = int(os.environ.get("PORT") or settings.port or 0) or 0
    host = os.environ.get("HOST") or settings.host

    # 显式指定了 PORT（如测试/多实例部署）：尊重该端口，不做单实例复用
    if base_port:
        port = base_port
        url = f"http://{host}:{port}"
    else:
        # 未指定端口（正常双击启动）：若已有实例在跑，直接开浏览器，
        # 避免重复起第二个进程、占两个端口
        running = find_running(8000, 10)
        if running:
            _log(f"检测到已在运行：{running}，直接打开浏览器。")
            open_browser(running)
            return 0
        port = find_free_port(8000)
        url = f"http://{host}:{port}"

    _log(f"项目目录：{ROOT}")
    _log(f"访问地址：{url}")

    created = init_db()
    if created:
        _log("[首次启动] 已建表并创建默认账号：admin/admin123、tester/tester123（首登强制改密）")

    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        URL_FILE.write_text(url, encoding="utf-8")
    except Exception:
        pass

    if os.environ.get("WB_NO_BROWSER") != "1":
        threading.Thread(target=_open_when_ready, args=(url,), daemon=True).start()

    import uvicorn

    try:
        uvicorn.run("app.main:app", host=host, port=port, log_level="info")
    finally:
        try:
            if URL_FILE.exists() and URL_FILE.read_text(encoding="utf-8").strip() == url:
                URL_FILE.unlink()
        except Exception:
            pass
        _log("服务已停止。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
