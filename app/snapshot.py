# -*- coding: utf-8 -*-
"""省积分护栏⑤：把某轮实时取到的真实数据固化为本地样例快照。

用途：首轮真数验完后，一键保存为「测试样例模式」数据源，随后切回样例
继续调脚本/改版式，0 蝉妈妈积分。快照严格脱敏——不含 API Key、Bearer、
Cookie 等任何凭证字段。
"""
from __future__ import annotations

import json
import time
from pathlib import Path

from app.config import settings
from app.db.base import connect

# 任何命中即整键丢弃；宁可少存字段，也不把凭证写进样例文件
_SENSITIVE_KEYS = (
    "api_key", "apikey", "key_encrypted", "secret", "token",
    "authorization", "cookie", "password", "bearer",
)


def _scrub(obj):
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if any(s in str(k).lower() for s in _SENSITIVE_KEYS):
                continue
            out[k] = _scrub(v)
        return out
    if isinstance(obj, list):
        return [_scrub(x) for x in obj]
    if isinstance(obj, str):
        if obj.lower().startswith("bearer ") or "api_key=" in obj.lower():
            return ""
        return obj
    return obj


def _seeds_dir() -> Path:
    return Path(__file__).resolve().parent / "seeds"


def save_run_snapshot(run_id: int, data_dir: Path | None = None,
                      seeds_dir: Path | None = None,
                      conn=None) -> dict:
    """把 run_pulls 里的真实商品/视频写成本地样例快照。

    - 归档：data/samples/snapshot-run-<id>-<时间>.json（完整，含 meta）
    - 激活：app/seeds/sample_products.json + sample_videos.json
      （覆盖前先把旧文件备份到 data/samples/）
    """
    own = conn is None
    conn = conn or connect()
    try:
        pull = conn.execute(
            "SELECT * FROM run_pulls WHERE run_id = ?", (run_id,)
        ).fetchone()
        if not pull:
            raise ValueError("本轮没有已取数的真实数据快照（样例模式或提前失败），无法固化")
        try:
            products = json.loads(pull["products_json"] or "[]")
            video = json.loads(pull["video_json"] or "{}")
        except Exception as exc:
            raise ValueError(f"快照内容损坏：{exc}") from exc
        if not products:
            raise ValueError("快照里没有商品数据，无法固化")
        videos = list(video.get("videos") or [])
        mode = pull["mode"] or ""
    finally:
        if own:
            conn.close()

    data_root = Path(data_dir or settings.data_dir)
    seeds = Path(seeds_dir or _seeds_dir())
    sample_dir = data_root / "samples"
    sample_dir.mkdir(parents=True, exist_ok=True)

    ts = time.strftime("%Y%m%d-%H%M%S")
    meta = {
        "snapshot_name": f"第 {run_id} 轮真实数据快照",
        "source_run_id": run_id,
        "source_mode": mode,
        "saved_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "product_count": len(products),
        "video_count": len(videos),
        "is_live_result": True,
        "warning": "这是某一时刻的真实接口快照，不是实时结果；样例模式下使用时禁止冒充实时。",
        "api_key_written_to_file": False,
    }
    payload = {
        "meta": meta,
        "products": _scrub(products),
        "videos": _scrub(videos),
        "video_note": _scrub(video.get("note") or ""),
        "video_source": _scrub(video.get("source") or ""),
    }
    archive = sample_dir / f"snapshot-run-{run_id}-{ts}.json"
    archive.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    seeds.mkdir(parents=True, exist_ok=True)
    product_seed = seeds / "sample_products.json"
    video_seed = seeds / "sample_videos.json"
    backups: list[str] = []
    for old in (product_seed, video_seed):
        if old.exists():
            bak = sample_dir / f"{old.stem}-backup-{ts}.json"
            bak.write_text(old.read_text(encoding="utf-8"), encoding="utf-8")
            backups.append(str(bak))
    product_seed.write_text(
        json.dumps(_scrub(products), ensure_ascii=False, indent=2), encoding="utf-8"
    )
    if videos:
        video_seed.write_text(
            json.dumps(_scrub(videos), ensure_ascii=False, indent=2), encoding="utf-8"
        )
    return {
        "ok": True,
        "run_id": run_id,
        "products": len(products),
        "videos": len(videos),
        "archive": str(archive),
        "sample_products": str(product_seed),
        "sample_videos": str(video_seed) if videos else "",
        "backups": backups,
        "note": "已固化为测试样例快照。可在后台「数据源」切到测试样例模式，继续 0 积分迭代。",
    }
