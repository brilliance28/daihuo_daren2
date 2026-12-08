# -*- coding: utf-8 -*-
"""桌面安装器：把工作台安装到 %LOCALAPPDATA%，生成桌面/开始菜单快捷方式。

用法：双击「安装到桌面.bat」或运行  python install.py
快捷方式默认指向 runtime\\pythonw.exe run.py（无窗口、不依赖 VBScript 引擎）；
pythonw.exe 缺失时才退回 launcher.vbs。
"""
import os
import shutil
import sys
from pathlib import Path

SOURCE = Path(__file__).resolve().parent
INSTALL_DIR = Path(os.environ["LOCALAPPDATA"]) / "美妆带货智能体工作台"

# 顶层目录里这些绝不复制：data/ 是本机数据库（蝉妈妈 Key、账号、历史、缓存），
# 复制过去等于把别人的 Key 装到自己机器上。
TOP_SKIP_DIRS = {"data", ".workbuddy", ".git", "dist", "outputs"}
# 任意层级都跳过的目录与后缀：编译产物与日志，没有分发价值。
ANY_SKIP_DIRS = {"__pycache__"}
SKIP_SUFFIXES = {".pyc", ".pyo", ".log"}


def copy_files():
    """覆盖安装程序文件，但**保留安装目录已有的 data/**。

    早期版本用 rmtree + copytree：重装会把本机 data/ 整个删掉，用户填过的
    蝉妈妈 Key、账号、历史记录全部丢失；FileExistsError 兜底分支又没套 ignore，
    反而把源目录的 data/ 复制过来覆盖本机库——于是出现「重装后 Key 变成别人的」
    和「改了密码又被覆盖回去」。现在两条路径统一为：只覆盖程序文件，data/ 原样保留。
    """
    print(f"  复制文件到 {INSTALL_DIR} ...")
    INSTALL_DIR.mkdir(parents=True, exist_ok=True)
    data_dir = INSTALL_DIR / "data"
    preserved = data_dir.exists() and any(data_dir.iterdir())
    copied = skipped = 0
    for src in SOURCE.rglob("*"):
        rel = src.relative_to(SOURCE)
        if rel.parts and rel.parts[0] in TOP_SKIP_DIRS:
            continue
        if any(part in ANY_SKIP_DIRS for part in rel.parts):
            continue
        if not src.is_file() or src.suffix in SKIP_SUFFIXES:
            continue
        dst = INSTALL_DIR / rel
        try:
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            copied += 1
        except (PermissionError, OSError):
            # 正在运行的 pythonw.exe 等被占用文件：跳过，不中断安装
            skipped += 1
    if not (INSTALL_DIR / "start.bat").exists():
        print("  [错误] 文件复制失败")
        return False
    print(f"  完成：更新 {copied} 个文件" + (f"，跳过 {skipped} 个被占用文件" if skipped else ""))
    if preserved:
        print("  已保留本机数据（data/）：蝉妈妈 Key、账号与历史记录不变，无需重新配置。")
    else:
        print("  首次安装：data/ 将在首次启动时自动创建，届时请在后台「数据源」页录入本机蝉妈妈 Key。")
    return True


def _ps_quote(text: str) -> str:
    """PowerShell 单引号字符串转义：内部单引号翻倍。"""
    return "'" + str(text).replace("'", "''") + "'"


def create_shortcut_via_powershell(target, shortcut_path, working_dir, icon, arguments=""):
    """兜底方案：用系统自带 PowerShell 的 WScript.Shell 建 .lnk。

    部分干净电脑没有 pywin32（或包内 runtime 未带），此时仍要保证桌面图标
    能生成——否则「桌面双击启动」这条主流程直接断掉。
    """
    script = (
        "$ErrorActionPreference='Stop';"
        "$ws=New-Object -ComObject WScript.Shell;"
        f"$s=$ws.CreateShortcut({_ps_quote(shortcut_path)});"
        f"$s.TargetPath={_ps_quote(target)};"
        f"$s.Arguments={_ps_quote(arguments)};"
        f"$s.WorkingDirectory={_ps_quote(working_dir)};"
        f"$s.IconLocation={_ps_quote(str(icon) + ',0')};"
        "$s.Description='美妆带货智能体工作台';"
        "$s.Save()"
    )
    try:
        import subprocess
        r = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True, text=True, timeout=60,
        )
        return r.returncode == 0 and Path(shortcut_path).exists()
    except Exception:
        return False


def create_shortcut(target, shortcut_path, working_dir, icon, arguments=""):
    """创建 .lnk 快捷方式：优先 pywin32，失败则退回 PowerShell。"""
    try:
        import win32com.client
        shell = win32com.client.Dispatch("WScript.Shell")
        sc = shell.CreateShortcut(str(shortcut_path))
        sc.TargetPath = str(target)
        sc.Arguments = arguments
        sc.WorkingDirectory = str(working_dir)
        sc.IconLocation = str(icon) + ",0"
        sc.Description = "美妆带货智能体工作台"
        sc.save()
        if Path(shortcut_path).exists():
            return True
    except Exception:
        pass
    return create_shortcut_via_powershell(target, shortcut_path, working_dir, icon, arguments)


def resolve_launch_target():
    """决定快捷方式指向什么。

    首选 runtime\\pythonw.exe run.py —— 无控制台窗口、不依赖 VBScript 引擎
    （Win11 24H2 起 VBScript 逐步移除，指向 .vbs 会静默失效）。
    仅当 pythonw.exe 缺失时，才退回 launcher.vbs。
    """
    pythonw = INSTALL_DIR / "runtime" / "pythonw.exe"
    if pythonw.exists() and (INSTALL_DIR / "run.py").exists():
        return pythonw, "run.py", "pythonw"
    return INSTALL_DIR / "launcher.vbs", "", "vbs"


def desktop_dir() -> Path:
    """取真实桌面路径。

    企业电脑常开 OneDrive 备份，桌面被重定向到
    %USERPROFILE%\\OneDrive\\桌面，直接拼 USERPROFILE\\Desktop 会
    把图标生成在空目录里，用户看不见。
    """
    try:
        import winreg
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders",
        ) as key:
            raw = winreg.QueryValueEx(key, "Desktop")[0]
        path = Path(os.path.expandvars(raw))
        if path.exists():
            return path
    except Exception:
        pass
    for name in ("Desktop", "桌面"):
        p = Path(os.environ["USERPROFILE"]) / name
        if p.exists():
            return p
    return Path(os.environ["USERPROFILE"]) / "Desktop"


def refresh_icon_cache():
    """通知资源管理器重建图标缓存，避免换了图标仍显示旧图。"""
    try:
        import subprocess
        subprocess.run(["ie4uinit.exe", "-show"], check=False,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:
        pass


def create_shortcuts():
    desktop = desktop_dir()
    start_menu = Path(os.environ["APPDATA"]) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "美妆带货智能体工作台"
    start_menu.mkdir(parents=True, exist_ok=True)

    target, arguments, kind = resolve_launch_target()
    icon = INSTALL_DIR / "app_icon.ico"
    if kind == "pythonw":
        print(f"  启动方式：pythonw.exe（无控制台，不依赖 VBScript）")
    else:
        print(f"  [提示] 未找到 pythonw.exe，退回 launcher.vbs")

    ok = True
    for label, folder in [("桌面", desktop), ("开始菜单", start_menu)]:
        lnk = folder / "美妆带货智能体工作台.lnk"
        if create_shortcut(str(target), lnk, str(INSTALL_DIR), str(icon), arguments):
            print(f"  {label}快捷方式已创建：{lnk}")
        else:
            print(f"  [警告] {label}快捷方式创建失败，可手动双击 {target}")
            ok = False
    refresh_icon_cache()
    return ok


def _pause():
    """双击运行时有控制台，等回车；无 stdin（管道/自动化）时直接返回。"""
    try:
        input("按回车退出...")
    except Exception:
        pass


def main():
    print()
    print("  正在安装「美妆带货智能体工作台」到桌面...")
    print()
    if not copy_files():
        _pause()
        return 1
    create_shortcuts()
    print()
    print("  ================================================")
    print("    安装完成！")
    print()
    print("    桌面上已生成「美妆带货智能体工作台」图标。")
    print("    双击图标即可启动，浏览器会自动打开。")
    print("    首次使用请用 admin / admin123 登录，强制改密码。")
    print()
    print("    蝉妈妈 Key：登录后进「后台管理 → 数据源」页填入本机自己的 Key，")
    print("    点「保存蝉妈妈接口配置」即可；之后长期不用再填。")
    print("    重新安装不会清掉已填的 Key、账号和历史记录。")
    print()
    print("    如需卸载：删除桌面图标 + 删除安装目录即可。")
    print("    安装目录：" + str(INSTALL_DIR))
    print("  ================================================")
    print()
    _pause()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
