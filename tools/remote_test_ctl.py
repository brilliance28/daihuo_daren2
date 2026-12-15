# -*- coding: utf-8 -*-
"""三人异地零云服务器公网测试控制器（固定 8765 端口 + 无感热重启不换公网网址）。

用法：
  runtime\\python.exe tools\\remote_test_ctl.py start   # 首次启动固定 8765 后台服务 + 检测 cpolar 国内穿透
  runtime\\python.exe tools\\remote_test_ctl.py reload  # 修复代码后热重启 8765 后端（不断开 cpolar，公网网址 100% 不变）
  runtime\\python.exe tools\\remote_test_ctl.py status  # 查看当前 8765 服务与 cpolar 9200 状态
"""
from __future__ import annotations

import os
import re
import socket
import subprocess
import sys
import time
import urllib.request
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TEST_HOST = "127.0.0.1"
TEST_PORT = 8765
CPOLAR_UI_PORT = 9200
SERVICE_MARK = "beauty-workbench"
_DIRECT = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _tcp_open(port: int, timeout: float = 0.35) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(timeout)
        return s.connect_ex((TEST_HOST, port)) == 0


def _workbench_healthy(port: int = TEST_PORT) -> bool:
    if not _tcp_open(port):
        return False
    try:
        req = urllib.request.Request(
            f"http://{TEST_HOST}:{port}/health",
            headers={"User-Agent": "workbench-remote-ctl"},
        )
        with _DIRECT.open(req, timeout=1.2) as resp:
            body = resp.read(512).decode("utf-8", "ignore")
        return SERVICE_MARK in body
    except Exception:
        return False


def _prevent_ac_sleep() -> None:
    if not sys.platform.startswith("win"):
        return
    try:
        subprocess.run(
            ["powercfg", "/change", "standby-timeout-ac", "0"],
            capture_output=True,
            timeout=5,
        )
    except Exception:
        pass


def _pythonw_executable() -> Path:
    pyw = ROOT / "runtime" / "pythonw.exe"
    if pyw.is_file():
        return pyw
    py = ROOT / "runtime" / "python.exe"
    if py.is_file():
        return py
    return Path(sys.executable)


def _spawn_workbench() -> None:
    env = dict(os.environ)
    env["HOST"] = TEST_HOST
    env["PORT"] = str(TEST_PORT)
    env["WB_NO_BROWSER"] = "1"
    exe = _pythonw_executable()
    flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    subprocess.Popen(
        [str(exe), str(ROOT / "run.py")],
        cwd=str(ROOT),
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=flags if sys.platform.startswith("win") else 0,
    )


def _wait_healthy(timeout_s: float = 18.0) -> bool:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        if _workbench_healthy(TEST_PORT):
            return True
        time.sleep(0.4)
    return False


def _stop_port_8765_only() -> list[int]:
    """仅终止监听 127.0.0.1:8765 的 Python 工作台进程，绝不触碰 cpolar 隧道进程！"""
    killed: list[int] = []
    if not sys.platform.startswith("win"):
        return killed
    try:
        out = subprocess.check_output(["netstat", "-ano", "-p", "TCP"], text=True, errors="ignore", timeout=8)
    except Exception:
        return killed
    pids: set[int] = set()
    pattern = re.compile(rf"^\s*TCP\s+(?:127\.0\.0\.1|0\.0\.0\.0):{TEST_PORT}\s+\S+\s+LISTENING\s+(\d+)\s*$", re.I)
    for line in out.splitlines():
        m = pattern.match(line)
        if m:
            pid = int(m.group(1))
            if pid > 4 and pid != os.getpid():
                pids.add(pid)
    for pid in sorted(pids):
        # 双重安全校验：确认进程名不是 cpolar，绝不断隧道
        try:
            tlist = subprocess.check_output(
                ["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"],
                text=True, errors="ignore", timeout=5,
            ).lower()
            if "cpolar" in tlist:
                continue
        except Exception:
            pass
        try:
            subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True, timeout=6)
            killed.append(pid)
        except Exception:
            pass
    deadline = time.time() + 5.0
    while time.time() < deadline and _tcp_open(TEST_PORT):
        time.sleep(0.25)
    return killed


def cmd_start() -> int:
    print("=" * 64)
    print("  美妆带货智能体工作台 · 异地公网测试启动器（杭州国内直连方案）")
    print("=" * 64)
    _prevent_ac_sleep()
    print("[1/3] 已将接通电源时的系统睡眠设为「从不休眠」，防止异地连接中断。")

    if _workbench_healthy(TEST_PORT):
        print(f"[2/3] 工作台后台服务已在固定端口运行：http://{TEST_HOST}:{TEST_PORT}")
    else:
        print(f"[2/3] 正在后台静默启动工作台（固定端口 {TEST_PORT}，关闭本窗口也不会退出）…")
        _spawn_workbench()
        if not _wait_healthy(20.0):
            print(f"  [!] 等待端口 {TEST_PORT} 超时，请查看 data\\logs\\startup.log 排查。")
            return 1
        print(f"  [OK] 工作台后台服务启动成功：http://{TEST_HOST}:{TEST_PORT}")

    cpolar_up = _tcp_open(CPOLAR_UI_PORT)
    if cpolar_up:
        print(f"[3/3] 检测到 cpolar 国内穿透服务正在运行（管理台 http://127.0.0.1:{CPOLAR_UI_PORT}）！")
        print("  -> 请在即将打开的 cpolar 页面左侧点击：")
        print("     1) 若首次配置：【隧道管理 -> 创建隧道】名称填 meizhuang，协议选 http，本地地址填 8765，地区选 China VIP / China Top；")
        print("     2) 复制【状态 -> 在线隧道列表】里的 https://xxxx.cpolar.top（或 .cn）公网网址，直接微信发给杭州达人即可！")
        try:
            webbrowser.open(f"http://127.0.0.1:{CPOLAR_UI_PORT}")
        except Exception:
            pass
    else:
        print("[3/3] 尚未检测到本机 cpolar 服务（端口 9200 未开启）。")
        print("  -> 首次只需 2 分钟装好 cpolar（国内节点，杭州达人免翻墙 0.5 秒直开）：")
        print("     1) 访问 https://www.cpolar.com 注册并下载安装 Windows 客户端；")
        print("     2) 安装后浏览器打开 http://127.0.0.1:9200 登录；")
        print("     3) 新建一条 http 隧道，本地地址填 8765，启动后复制 https://... 网址发给杭州达人即可！")

    try:
        webbrowser.open(f"http://{TEST_HOST}:{TEST_PORT}")
    except Exception:
        pass
    print("-" * 64)
    print("提示：日后修改或拉取新代码后，直接双击【热更新重启服务_网址不变.bat】，")
    print("      仅 2 秒重启 8765 后台，cpolar 隧道不断开、发给达人的公网网址 100% 不变！")
    print("=" * 64)
    return 0


def cmd_reload() -> int:
    print("=" * 64)
    print("  美妆带货智能体工作台 · 无感热更新重启（公网穿透网址保持不变）")
    print("=" * 64)
    if (ROOT / ".git").exists():
        print("[1/3] 检查是否有可快进拉取的远端代码更新（本地未提交改动不会被覆盖）…")
        try:
            r = subprocess.run(
                ["git", "pull", "--ff-only"],
                cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15,
            )
            if r.returncode == 0:
                msg = (r.stdout or "").strip().splitlines()[-1] if (r.stdout or "").strip() else "已是最新"
                print(f"  [Git] {msg}")
            else:
                print("  [Git] 跳过自动拉取（直接使用当前本机最新代码重启）。")
        except Exception:
            print("  [Git] 跳过远端拉取（直接使用当前本机最新代码重启）。")
    else:
        print("[1/3] 当前为本地目录模式，直接加载本机最新代码。")

    print(f"[2/3] 正在重启 {TEST_PORT} 端口工作台进程（保持 cpolar 隧道不断开）…")
    killed = _stop_port_8765_only()
    if killed:
        print(f"  已平滑停止旧工作台进程 PID: {killed}")
    _spawn_workbench()
    if not _wait_healthy(20.0):
        print(f"  [!] 重启失败，请查看 data\\logs\\startup.log。")
        return 1

    print(f"[3/3] 热更新完成！新服务已就绪：http://{TEST_HOST}:{TEST_PORT}")
    if _tcp_open(CPOLAR_UI_PORT):
        print("  [OK] cpolar 隧道保持在线，发给杭州达人的 https 公网网址【完全不变】，达人刷新浏览器即刻生效！")
    else:
        print("  [提示] 本机 cpolar (9200) 当前未运行，如需外网访问请确认 cpolar 已启动。")
    print("=" * 64)
    return 0


def cmd_status() -> int:
    wb = _workbench_healthy(TEST_PORT)
    cp = _tcp_open(CPOLAR_UI_PORT)
    print(f"工作台后台 (127.0.0.1:{TEST_PORT}): {'运行中 (健康)' if wb else '未运行'}")
    print(f"cpolar 穿透服务 (127.0.0.1:{CPOLAR_UI_PORT}): {'运行中' if cp else '未检测到'}")
    return 0 if wb else 1


if __name__ == "__main__":
    action = (sys.argv[1] if len(sys.argv) > 1 else "start").strip().lower()
    if action == "reload":
        raise SystemExit(cmd_reload())
    if action == "status":
        raise SystemExit(cmd_status())
    raise SystemExit(cmd_start())
