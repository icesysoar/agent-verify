"""验证证据账本——参考 Hermes verification_evidence.py。

被动记录每次 Hook 拦截、断言判定、裁判打分，持久化到 SQLite。
可查询："Agent 验证过 X 吗？"、"哪些用例有未解决 BLOCK？"、"覆盖率缺口"。
"""

import os
import json
import sqlite3
import threading
from datetime import datetime
from typing import Any, Dict, List, Optional

_lock = threading.Lock()


class EvidenceLedger:
    """SQLite 验证证据存储。"""

    def __init__(self, db_path: str = "output/evidence.db"):
        os.makedirs(os.path.dirname(db_path), exist_ok=True)
        self.db_path = db_path
        self._init_db()

    def _init_db(self):
        with _lock:
            conn = sqlite3.connect(self.db_path)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp TEXT NOT NULL,
                    case_id TEXT NOT NULL,
                    event_type TEXT NOT NULL,  -- hook | assertion | supervisor | refine
                    verdict TEXT NOT NULL,      -- PASS | FAIL | PARTIAL
                    source TEXT DEFAULT '',     -- llm | heuristic | hook_name
                    detail TEXT DEFAULT '',
                    score REAL,
                    extra TEXT DEFAULT ''       -- JSON blob
                )
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS coverage (
                    case_id TEXT NOT NULL,
                    dimension TEXT NOT NULL,    -- tool_used | browser_* | robustness etc
                    value REAL,
                    PRIMARY KEY (case_id, dimension)
                )
            """)
            conn.commit()
            conn.close()

    def record(self, case_id: str, event_type: str, verdict: str,
               source: str = "", detail: str = "", score: Optional[float] = None,
               extra: Optional[Dict] = None):
        with _lock:
            conn = sqlite3.connect(self.db_path)
            conn.execute(
                "INSERT INTO events (timestamp, case_id, event_type, verdict, source, detail, score, extra) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (datetime.now().isoformat(), case_id, event_type, verdict,
                 source, detail, score, json.dumps(extra) if extra else ""))
            conn.commit()
            conn.close()

    def record_coverage(self, case_id: str, dimensions: Dict[str, float]):
        with _lock:
            conn = sqlite3.connect(self.db_path)
            for dim, val in dimensions.items():
                conn.execute(
                    "INSERT OR REPLACE INTO coverage (case_id, dimension, value) VALUES (?, ?, ?)",
                    (case_id, dim, val))
            conn.commit()
            conn.close()

    def query_coverage(self) -> Dict[str, float]:
        """聚合覆盖率：每个维度所有用例的平均值。"""
        with _lock:
            conn = sqlite3.connect(self.db_path)
            rows = conn.execute(
                "SELECT dimension, AVG(value) FROM coverage GROUP BY dimension").fetchall()
            conn.close()
        return {r[0]: round(r[1], 2) for r in rows}

    def query_failures(self) -> List[Dict]:
        """查询所有 FAIL/PARTIAL 事件。"""
        with _lock:
            conn = sqlite3.connect(self.db_path)
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                "SELECT * FROM events WHERE verdict != 'PASS' ORDER BY timestamp DESC").fetchall()
            conn.close()
        return [dict(r) for r in rows]

    def query_case_evidence(self, case_id: str) -> List[Dict]:
        """查询某个用例的全部证据链。"""
        with _lock:
            conn = sqlite3.connect(self.db_path)
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                "SELECT * FROM events WHERE case_id = ? ORDER BY timestamp", (case_id,)).fetchall()
            conn.close()
        return [dict(r) for r in rows]

    def summary(self) -> Dict[str, Any]:
        """账本摘要——总事件数、PASS/FAIL/PARTIAL 分布、覆盖盲区。"""
        with _lock:
            conn = sqlite3.connect(self.db_path)
            total = conn.execute("SELECT COUNT(*) FROM events").fetchone()[0]
            passed = conn.execute("SELECT COUNT(*) FROM events WHERE verdict='PASS'").fetchone()[0]
            failed = conn.execute("SELECT COUNT(*) FROM events WHERE verdict='FAIL'").fetchone()[0]
            partial = conn.execute("SELECT COUNT(*) FROM events WHERE verdict='PARTIAL'").fetchone()[0]
            cases = [r[0] for r in conn.execute("SELECT DISTINCT case_id FROM events").fetchall()]
            conn.close()
        return {
            "total_events": total,
            "PASS": passed, "FAIL": failed, "PARTIAL": partial,
            "unique_cases": len(cases),
            "coverage": self.query_coverage(),
        }
