# -*- coding: utf-8 -*-
"""第 33 轮补丁同步：整目录备份 → 16 文件增量同步 → SHA-256 核对。

前置：用户已退出安装版工作台。全程不启动进程、不写 workbench.db。
"""
import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INSTALL = Path(os.environ["LOCALAPPDATA"]) / "美妆带货智能体工作台"
FILES = [
    "app/chanmama/client.py", "app/chanmama/videos.py",
    "app/workflow/run.py", "app/workflow/products.py", "app/workflow/prompts.py",
    "app/workflow/sanitize.py", "app/workflow/validate.py", "app/workflow/admission.py",
    "app/workflow/steps/analyze.py", "app/workflow/steps/breakdown.py",
    "app/workflow/steps/common.py", "app/workflow/steps/compliance.py",
    "app/workflow/steps/select.py",
    "app/board/parse.py", "app/board/render.py", "app/board/templates/board.html.j2",
]


def sha(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def main() -> int:
    stamp = time.strftime("%Y%m%d_%H%M%S")
    backup = ROOT / "outputs" / "backups" / f"workbench-before-round33-patch-{stamp}"
    report_path = ROOT / "outputs" / "sync_round33_patch_report.json"

    missing = [name for name in FILES if not (ROOT / name).is_file()]
    if missing:
        print(f"FATAL 工作区缺文件: {missing}")
        return 2
    db = INSTALL / "data" / "workbench.db"
    if not db.is_file():
        print(f"FATAL 安装库不存在: {db}")
        return 2
    for name in FILES:
        if not (INSTALL / name).is_file():
            print(f"FATAL 安装目录缺文件: {name}")
            return 2

    # 1 整目录备份（robocopy /E；退出码 0-7 均为成功复制）
    proc = subprocess.run(["robocopy", str(INSTALL), str(backup), "/E", "/NFL", "/NDL", "/NP", "/R:1", "/W:1"],
                          capture_output=True, text=True, encoding="mbcs", errors="replace")
    if proc.returncode > 7:
        print(f"FATAL robocopy 失败 exit={proc.returncode}\n{proc.stdout[-2000:]}")
        return 2
    copied = [p for p in backup.rglob("*") if p.is_file()]
    manifest = {
        "source": str(INSTALL), "backup": str(backup),
        "robocopy_exit": proc.returncode,
        "files": len(copied), "bytes": sum(p.stat().st_size for p in copied),
        "created_at": stamp,
    }
    (backup / "_backup_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"BACKUP OK {backup} 文件 {manifest['files']} 字节 {manifest['bytes']}")

    db_before = sha(db)

    # 2 增量同步 16 个文件
    rows = []
    for name in FILES:
        src, dst = ROOT / name, INSTALL / name
        before = sha(dst)
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(src.read_bytes())
        rows.append({"file": name, "workspace": sha(src),
                     "install_before": before, "install_after": sha(dst)})
        assert rows[-1]["install_after"] == rows[-1]["workspace"], name

    # 3 安装库前后哈希
    db_after = sha(db)
    report = {
        "backup": manifest,
        "db_before": db_before, "db_after": db_after,
        "db_unchanged": db_before == db_after,
        "install_matches_workspace": all(r["install_after"] == r["workspace"] for r in rows),
        "rows": rows,
    }
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    for row in rows:
        status = "CHANGED" if row["install_before"] != row["install_after"] else "SAME"
        print(f"{status} {row['file']} {row['install_after'][:16]}…")
    print(f"DB {db_before} -> {db_after} unchanged={report['db_unchanged']}")
    print(f"REPORT {report_path}")
    return 0 if report["db_unchanged"] and report["install_matches_workspace"] else 1


if __name__ == "__main__":
    sys.exit(main())
