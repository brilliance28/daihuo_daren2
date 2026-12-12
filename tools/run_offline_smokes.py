# -*- coding: utf-8 -*-
"""独立子进程 + 临时库运行全部离线冒烟；不启动工作台、不允许外部连接。"""
import concurrent.futures
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
CHILD = r'''
import runpy,sys,tempfile
sys.dont_write_bytecode = True
from pathlib import Path
sys.path.insert(0, str(Path(sys.argv[1]).resolve().parents[1]))
def audit(event,args):
    if event in ("socket.connect", "socket.getaddrinfo", "socket.sendto"):
        host = args[1][0] if event != "socket.getaddrinfo" and isinstance(args[1], tuple) else args[0]
        # Windows asyncio 的 socketpair 使用本机回环；不允许任何外部域名/IP。
        if host not in ("127.0.0.1", "::1", "localhost", None):
            print("OFFLINE NETWORK BLOCK", file=sys.stderr)
            raise RuntimeError("OFFLINE NETWORK BLOCK")
sys.addaudithook(audit)
from app.config import settings
from app.db.init_db import init_db
with tempfile.TemporaryDirectory(prefix="wb-offline-") as directory:
    p = Path(directory)
    settings.data_dir = p
    settings.db_path = p / "workbench.db"
    settings.jwt_secret_file = p / ".jwt.key"
    settings.fernet_key_file = p / ".fernet.key"
    if Path(sys.argv[1]).stem == "smoke_test_board_fixes":
        init_db()
    sys.argv = [sys.argv[1]]
    runpy.run_path(sys.argv[0], run_name="__main__")
'''


def run(test):
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONDONTWRITEBYTECODE="1", DATA_SOURCE_MODE="sample")
    proc = subprocess.run([sys.executable, "-c", CHILD, str(test)], cwd=ROOT, env=env,
                          capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=240)
    failed = proc.returncode != 0 or "OFFLINE NETWORK BLOCK" in proc.stderr
    return test, failed, proc


if __name__ == "__main__":
    paths = sorted((ROOT / "tools").glob("smoke_test_*.py"))
    failures = []
    with concurrent.futures.ThreadPoolExecutor(4) as pool:
        for path, failed, proc in pool.map(run, paths):
            print(f"{'FAIL' if failed else 'PASS'} {path.name}", flush=True)
            if failed:
                failures.append(path.name)
                print(proc.stdout[-4500:], proc.stderr[-3500:], flush=True)
    print(f"{len(paths)-len(failures)}/{len(paths)} passed; failed={len(failures)}", flush=True)
    sys.exit(bool(failures))
