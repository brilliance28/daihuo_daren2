"""Offline tests for banned-word normalization and deterministic screening."""
import sqlite3
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.workflow.banned_words import load_patterns, screen


def main():
    checks = 0
    with TemporaryDirectory(prefix="banned-words-") as temp_dir:
        db_path = Path(temp_dir) / "fixture.sqlite"
        conn = sqlite3.connect(db_path)
        conn.row_factory = sqlite3.Row
        conn.execute(
            "CREATE TABLE banned_words (id INTEGER PRIMARY KEY, word TEXT, category TEXT, "
            "replacement TEXT, is_active INTEGER NOT NULL DEFAULT 1)"
        )
        conn.executemany(
            "INSERT INTO banned_words(word, category, replacement, is_active) VALUES (?, ?, ?, 1)",
            [
                ("  最[好强]  ", "A1", "相对描述"),
                ("最[好强]", "B1", "删除"),
                ("   ", "B2", "空词忽略"),
                ("[", "B3", "非法正则忽略"),
                ("包治", "B4", "删除"),
                ("永远最好", "A1", "改写"),
            ],
        )
        conn.commit()

        with unittest.TestCase().assertLogs("app.workflow.banned_words", level="WARNING") as logs:
            loaded = load_patterns(conn)
        assert len(loaded) == 3, f"期望 3 条有效且折叠后的规则，实际 {len(loaded)}"
        checks += 1
        assert loaded[0] == {"pattern": "最[好强]", "category": "B1", "replacement": "删除"}
        checks += 1
        assert any("非法违禁词正则" in line for line in logs.output)
        assert any("忽略空违禁词条" in line for line in logs.output)
        checks += 2

        supplied = [
            {"pattern": "永远最好", "category": "A1", "replacement": "改写"},
            {"pattern": "最好", "category": "人工核对", "replacement": "核对"},
            {"pattern": "最好", "category": "B7", "replacement": "删除"},
            {"pattern": "最好", "category": "B8", "replacement": "硬拦截"},
            {"pattern": "[", "category": "B9", "replacement": "无效"},
            {"pattern": "永远", "category": "B2", "replacement": "删除"},
        ]
        expected = [
            {"word": "永远最好", "index": 0, "category": "A1", "replacement": "改写"},
            {"word": "永远", "index": 0, "category": "B2", "replacement": "删除"},
            {"word": "最好", "index": 2, "category": "B7", "replacement": "删除"},
        ]
        with unittest.TestCase().assertLogs("app.workflow.banned_words", level="WARNING"):
            hits1 = screen("永远最好", supplied)
            hits2 = screen("永远最好", supplied)
        assert hits1 == expected, f"同位优先级或位置次序不符：{hits1!r}"
        assert hits2 == expected, "重复运行结果不确定"
        checks += 2
        assert hits1[-1]["category"] == "B7"
        checks += 1
        conn.close()

    print(f"PASS: {checks}/7 checks")
    print("PASS: duplicate pattern folded to highest-risk classification")
    print("PASS: empty and invalid regex rules warned and skipped")
    print("PASS: same-position priority and same-level rule-order tie-break")
    print("PASS: output ordering and repeated-run determinism")


if __name__ == "__main__":
    main()
