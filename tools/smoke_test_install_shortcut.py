# -*- coding: utf-8 -*-
"""回归自测：桌面快捷方式创建能力（分发阻断级缺陷）。

背景：安装器建 .lnk 依赖 pywin32，而绿色包 runtime/ 原先不带 pywin32。
本机因用户级 site-packages 里有 pywin32 而「看起来正常」，干净电脑会
ModuleNotFoundError → 桌面图标生不出来 → 「桌面双击启动」主流程断掉。

验证点：
- runtime/ 自带 pywin32（win32 / win32com / win32comext / pywin32_system32 DLL）。
- 禁用用户级 site（PYTHONNOUSERSITE=1，等价于别人的干净电脑）仍能 import win32com。
- install.py 提供 PowerShell 兜底，且两条路径都能真实建出 .lnk。
- 打包脚本会把 runtime/ 带上、且绝不带 data/。
"""
import os
import pathlib
import subprocess
import sys
import tempfile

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
    sp = ROOT / "runtime" / "Lib" / "site-packages"

    # ---------- 1. runtime 自带 pywin32 ----------
    for d in ("win32", "win32com", "win32comext", "pywin32_system32"):
        check(f"runtime 自带 {d}", (sp / d).is_dir(), str(sp / d))
    check("runtime 自带 pythoncom312.dll",
          (sp / "pywin32_system32" / "pythoncom312.dll").exists())
    check("runtime 自带 pywintypes312.dll",
          (sp / "pywin32_system32" / "pywintypes312.dll").exists())
    check("runtime 自带 pythoncom.py", (sp / "pythoncom.py").exists())
    check("runtime 自带 pywin32.pth", (sp / "pywin32.pth").exists())
    check("win32/lib 含 pywin32_bootstrap.py",
          (sp / "win32" / "lib" / "pywin32_bootstrap.py").exists())

    # ---------- 2. 干净环境（无用户级 site）可导入 ----------
    env = dict(os.environ, PYTHONNOUSERSITE="1")
    py = str(ROOT / "runtime" / "python.exe")
    code = ("import win32com.client, pythoncom, pywintypes, sys;"
            "print('OK', win32com.__file__)")
    r = subprocess.run([py, "-c", code], capture_output=True, text=True,
                       env=env, timeout=120)
    out = (r.stdout + r.stderr).strip()
    check("禁用用户 site 后仍可 import win32com", r.returncode == 0 and "OK" in out,
          out[-300:])
    check("win32com 解析到 runtime 内部",
          "runtime" in out.replace("\\", "/"), out[-300:])

    # ---------- 3. install.py 两条创建路径 ----------
    import install as I

    check("install.py 有 PowerShell 兜底函数",
          hasattr(I, "create_shortcut_via_powershell"))
    src = (ROOT / "install.py").read_text(encoding="utf-8")
    check("create_shortcut 失败会退回 PowerShell",
          "create_shortcut_via_powershell" in src.split("def create_shortcut(")[1][:1200])

    tmp = pathlib.Path(tempfile.mkdtemp(prefix="lnk_test_"))
    target = ROOT / "runtime" / "pythonw.exe"
    icon = ROOT / "app_icon.ico"
    ok1 = I.create_shortcut(target, tmp / "a.lnk", ROOT, icon, "run.py")
    ok2 = I.create_shortcut_via_powershell(target, tmp / "b.lnk", ROOT, icon, "run.py")
    check("pywin32 路径建出 .lnk", ok1 and (tmp / "a.lnk").exists())
    check("PowerShell 兜底建出 .lnk", ok2 and (tmp / "b.lnk").exists())

    try:
        import win32com.client
        shell = win32com.client.Dispatch("WScript.Shell")
        for name in ("a.lnk", "b.lnk"):
            p = tmp / name
            if not p.exists():
                check(f"{name} 可回读", False, "文件不存在")
                continue
            sc = shell.CreateShortcut(str(p))
            check(f"{name} 指向 pythonw.exe",
                  str(sc.TargetPath).lower().endswith("pythonw.exe"), sc.TargetPath)
            check(f"{name} 参数为 run.py", sc.Arguments == "run.py", sc.Arguments)
            check(f"{name} 工作目录正确",
                  pathlib.Path(sc.WorkingDirectory) == ROOT, sc.WorkingDirectory)
    except Exception as e:  # pragma: no cover
        check("回读 .lnk", False, repr(e))

    # ---------- 4. 打包规则 ----------
    bp = (ROOT / "tools" / "build_package.py").read_text(encoding="utf-8")
    check("打包包含 runtime", '"runtime"' in bp)
    check("打包排除 data", '"data"' in bp.split("EXCLUDE_DIRS")[1][:200])

    print(f"\n通过 {passed} 项，失败 {failed} 项")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
