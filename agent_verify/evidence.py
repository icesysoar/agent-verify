"""验证证据账本 v2 —— 参考 Hermes verification_evidence.py 设计。

v2 新增:
  - case_hash: 测试用例内容哈希，用于检测用例修改导致证据过期
  - stale 检测: 用例修改后自动标记历史证据为 stale
  - mark_case_edited(): 测试用例变更时调用，标记相关证据过期
  - get_evidence_status(): 查询某用例的证据状态 (fresh/stale/never_verified)
  - 非代码文件过滤: .md/.json 等文档修改不触发 stale（可配置）
  - 数据保留策略: 30 天自动清理旧事件

被动记录每次 Hook 拦截、断言判定、裁判打分，持久化到 SQLite。
可查询: "Agent 验证过 X 吗？"、"哪些用例有未解决 BLOCK？"、"覆盖率缺口"、
"哪些证据已经过期需要重跑？"
"""

import os
import json
import sqlite3
import hashlib
import threading
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

_lock = threading.Lock()

# 保留策略
_MAX_EVIDENCE_AGE_DAYS = 30
_MAX_EVENTS_PER_CASE = 200

# 非代码文件扩展名 —— 这些文件的修改不触发证据过期
# 参照 Hermes _NON_CODE_VERIFY_EXTENSIONS
_NON_CODE_EXTENSIONS = frozenset({
    ".md", ".markdown", ".mdx", ".rst", ".txt", ".text",
    ".adoc", ".asciidoc", ".org", ".log", ".csv", ".tsv",
})

_NON_CODE_FILENAMES = frozenset({
    "license", "licence", "notice", "authors",
    "contributors", "changelog", "codeowners", "readme",
})


@dataclass
class EvidenceStatus:
    """单个用例的证据状态。"""
    case_id: str
    status: str                      # fresh | stale | unverified | passed | failed
    last_verified_at: Optional[str] = None
    last_edit_at: Optional[str] = None
    last_score: Optional[float] = None
    last_verdict: str = ""
    changed_files: List[str] = field(default_factory=list)
    event_count: int = 0
    stale_reason: str = ""


def _is_non_code_path(raw: str) -> bool:
    """判断变更路径是否为纯文档，无需验证。参照 Hermes _is_non_code_path。"""
    from pathlib import Path
    try:
        p = Path(str(raw))
    except Exception:
        return False
    suffix = p.suffix.lower()
    if suffix in _NON_CODE_EXTENSIONS:
        return True
    if not suffix and p.name.lower() in _NON_CODE_FILENAMES:
        return True
    return False


def _case_hash(case: Any) -> str:
    """计算测试用例的稳定哈希，用于检测用例内容是否变更。"""
    try:
        raw = json.dumps({
            "id": getattr(case, "id", ""),
            "task": getattr(case, "task", ""),
            "flags_on": getattr(case, "flags_on", []),
            "flags_off": getattr(case, "flags_off", []),
            "assertions": [{"type": a.type, "expected": str(a.expected),
                            "count": a.count, "dimension": a.dimension,
                            "min_ratio": a.min_ratio, "tool": a.tool}
                           for a in (getattr(case, "assertions", None) or [])],
            "acceptance": getattr(case, "acceptance", None) and {
                "criteria": case.acceptance.criteria,
                "weight": case.acceptance.weight,
            },
        }, sort_keys=True, ensure_ascii=False, default=str)
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]
    except Exception:
        return "unknown"


def _retention_cutoff() -> str:
    return (datetime.now() - timedelta(days=_MAX_EVIDENCE_AGE_DAYS)).isoformat()


class EvidenceLedger:
    """SQLite 验证证据存储 v2 —— 带时效性追踪。"""

    def __init__(self, db_path: str = "output/evidence.db"):
        os.makedirs(os.path.dirname(db_path) or ".", exist_ok=True)
        self.db_path = db_path
        self._init_db()

    def _init_db(self):
        with _lock:
            conn = sqlite3.connect(self.db_path)
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA busy_timeout=5000")

            # 元数据表
            conn.execute("""
                CREATE TABLE IF NOT EXISTS meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                )
            """)

            # 事件表
            conn.execute("""
                CREATE TABLE IF NOT EXISTS events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp TEXT NOT NULL,
                    case_id TEXT NOT NULL,
                    case_hash TEXT DEFAULT '',
                    event_type TEXT NOT NULL,
                    verdict TEXT NOT NULL,
                    source TEXT DEFAULT '',
                    detail TEXT DEFAULT '',
                    score REAL,
                    extra TEXT DEFAULT ''
                )
            """)

            # 迁移 v1 → v2: 为旧 events 表添加 case_hash 列
            cols = [r[1] for r in conn.execute(
                "PRAGMA table_info(events)").fetchall()]
            if "case_hash" not in cols:
                conn.execute(
                    "ALTER TABLE events ADD COLUMN case_hash TEXT DEFAULT ''")

            # 覆盖率表
            conn.execute("""
                CREATE TABLE IF NOT EXISTS coverage (
                    case_id TEXT NOT NULL,
                    dimension TEXT NOT NULL,
                    value REAL,
                    PRIMARY KEY (case_id, dimension)
                )
            """)

            # v2 新增: 证据状态表
            conn.execute("""
                CREATE TABLE IF NOT EXISTS evidence_state (
                    case_id TEXT NOT NULL PRIMARY KEY,
                    last_event_id INTEGER,
                    last_verified_at TEXT,
                    last_edit_at TEXT,
                    last_score REAL,
                    last_verdict TEXT DEFAULT '',
                    case_hash TEXT DEFAULT '',
                    changed_files_json TEXT NOT NULL DEFAULT '[]',
                    stale_reason TEXT DEFAULT ''
                )
            """)

            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_events_case_time
                ON events(case_id, timestamp DESC)
            """)

            conn.execute(
                "INSERT OR REPLACE INTO meta(key, value) "
                "VALUES ('schema_version', '2')"
            )
            conn.commit()
            conn.close()

    # ================================================================
    # 基础记录 API（与原版兼容）
    # ================================================================

    def record(self, case_id: str, event_type: str, verdict: str,
               source: str = "", detail: str = "", score: Optional[float] = None,
               extra: Optional[Dict] = None, case_hash: str = ""):
        """记录一条验证事件。"""
        with _lock:
            conn = sqlite3.connect(self.db_path)
            cur = conn.execute(
                "INSERT INTO events (timestamp, case_id, case_hash, event_type, "
                "verdict, source, detail, score, extra) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (datetime.now().isoformat(), case_id, case_hash, event_type,
                 verdict, source, detail, score,
                 json.dumps(extra, ensure_ascii=False) if extra else ""))
            event_id = cur.lastrowid
            conn.commit()
            conn.close()
        return event_id

    def record_coverage(self, case_id: str, dimensions: Dict[str, float]):
        with _lock:
            conn = sqlite3.connect(self.db_path)
            for dim, val in dimensions.items():
                conn.execute(
                    "INSERT OR REPLACE INTO coverage (case_id, dimension, value) "
                    "VALUES (?, ?, ?)", (case_id, dim, val))
            conn.commit()
            conn.close()

    # ================================================================
    # v2 新增: 证据状态追踪
    # ================================================================

    def record_verification_result(self, case_id: str, scorecard: Dict,
                                   case: Any = None, flag_state: Dict = None):
        """完整记录一次验证结果，更新证据状态。

        应在 verify_core.py 中每次跑完一个用例后调用。
        """
        ch = _case_hash(case) if case else ""
        gate = scorecard.get("gate", "PASS")
        quality = scorecard.get("quality_score", 0.0)
        now = datetime.now().isoformat()

        with _lock:
            conn = sqlite3.connect(self.db_path)

            # 记录一条聚合事件
            cur = conn.execute(
                "INSERT INTO events (timestamp, case_id, case_hash, event_type, "
                "verdict, source, detail, score, extra) "
                "VALUES (?, ?, ?, 'verification', ?, 'scorecard', ?, ?, ?)",
                (now, case_id, ch, gate,
                 f"质量分={quality:.0f} flag={json.dumps(flag_state or {}, ensure_ascii=False)}",
                 quality,
                 json.dumps(scorecard.get("details", {}), ensure_ascii=False)))
            event_id = cur.lastrowid

            # 更新状态表: 置空 edit_at, 更新 last_verified_at
            conn.execute(
                """INSERT INTO evidence_state(
                    case_id, last_event_id, last_verified_at, last_edit_at,
                    last_score, last_verdict, case_hash, changed_files_json, stale_reason
                ) VALUES (?, ?, ?, NULL, ?, ?, ?, '[]', '')
                ON CONFLICT(case_id) DO UPDATE SET
                    last_event_id = excluded.last_event_id,
                    last_verified_at = excluded.last_verified_at,
                    last_edit_at = NULL,
                    last_score = excluded.last_score,
                    last_verdict = excluded.last_verdict,
                    case_hash = excluded.case_hash,
                    changed_files_json = '[]',
                    stale_reason = ''
                """,
                (case_id, event_id, now, quality, gate, ch))

            self._prune_old_events(conn, case_id)
            conn.commit()
            conn.close()

    def mark_case_edited(self, case_id: str, case: Any = None,
                         changed_files: List[str] = None):
        """标记测试用例被修改，使历史证据过期。

        case: 修改后的用例对象（用于计算新 hash 对比）
        changed_files: 变更的文件路径列表
        自动过滤纯文档文件的修改。如果所有变更都是非代码文件，不触发过期。
        """
        # 过滤非代码文件
        verifiable = [f for f in (changed_files or [])
                      if not _is_non_code_path(f)] if changed_files else None

        # 如果变更的只是文档文件，不触发过期
        if changed_files and verifiable is not None and not verifiable:
            return

        edited_at = datetime.now().isoformat()
        new_hash = _case_hash(case) if case else None

        with _lock:
            conn = sqlite3.connect(self.db_path)
            row = conn.execute(
                "SELECT case_hash, changed_files_json FROM evidence_state "
                "WHERE case_id = ?", (case_id,)
            ).fetchone()

            old_hash = ""
            existing_files: List[str] = []
            if row:
                old_hash = row[0] or ""
                try:
                    existing_files = json.loads(row[1] or "[]")
                except (TypeError, ValueError):
                    existing_files = []

            # 合并变更文件列表（去重，最多保留 200 条）
            if verifiable:
                merged = sorted(set(existing_files + verifiable))[-200:]
            else:
                merged = existing_files

            # 判断: hash 变了才算真正的证据过期
            is_stale = (new_hash is not None and new_hash != old_hash)
            reason = ""
            if is_stale:
                changed_desc = ", ".join(merged[-5:]) if merged else "用例内容变更"
                reason = f"用例内容已变更 ({changed_desc})"

            conn.execute(
                """INSERT INTO evidence_state(
                    case_id, last_event_id, last_verified_at, last_edit_at,
                    last_score, last_verdict, case_hash, changed_files_json, stale_reason
                ) VALUES (?, NULL, NULL, ?, NULL, '', ?, ?, ?)
                ON CONFLICT(case_id) DO UPDATE SET
                    last_edit_at = excluded.last_edit_at,
                    case_hash = COALESCE(excluded.case_hash, evidence_state.case_hash),
                    changed_files_json = excluded.changed_files_json,
                    stale_reason = excluded.stale_reason
                """,
                (case_id, edited_at, new_hash or "",
                 json.dumps(merged, ensure_ascii=False), reason))
            conn.commit()
            conn.close()

    def get_evidence_status(self, case_id: str) -> EvidenceStatus:
        """查询单个用例的证据状态。返回 EvidenceStatus dataclass。

        状态:
          unverified  — 从未验证过
          fresh       — 已验证，证据未过期
          stale       — 已验证但用例已变更，需要重跑
          passed      — 最新验证通过
          failed      — 最新验证未通过
        """
        with _lock:
            conn = sqlite3.connect(self.db_path)
            conn.row_factory = sqlite3.Row
            row = conn.execute(
                "SELECT * FROM evidence_state WHERE case_id = ?", (case_id,)
            ).fetchone()

            if not row:
                conn.close()
                return EvidenceStatus(
                    case_id=case_id,
                    status="unverified",
                )

            changed_files = []
            try:
                changed_files = json.loads(row["changed_files_json"] or "[]")
            except (TypeError, ValueError):
                pass

            event_count = conn.execute(
                "SELECT COUNT(*) FROM events WHERE case_id = ?",
                (case_id,)).fetchone()[0] if row["last_verified_at"] else 0
            conn.close()

        # 判断状态
        if row["last_edit_at"] and row["last_verified_at"]:
            if row["last_edit_at"] > row["last_verified_at"]:
                status = "stale"
            elif row["last_verdict"] == "PASS":
                status = "passed"
            else:
                status = "failed"
        elif row["last_verified_at"] and not row["last_edit_at"]:
            status = row["last_verdict"] if row["last_verdict"] else "passed"
        elif row["last_edit_at"] and not row["last_verified_at"]:
            status = "stale"
        else:
            status = "unverified"

        return EvidenceStatus(
            case_id=case_id,
            status=status,
            last_verified_at=row["last_verified_at"],
            last_edit_at=row["last_edit_at"],
            last_score=row["last_score"],
            last_verdict=row["last_verdict"] or "",
            changed_files=changed_files,
            event_count=event_count,
            stale_reason=row["stale_reason"] or "",
        )

    def get_all_statuses(self) -> List[EvidenceStatus]:
        """获取所有用例的证据状态。"""
        with _lock:
            conn = sqlite3.connect(self.db_path)
            case_ids = [r[0] for r in conn.execute(
                "SELECT DISTINCT case_id FROM evidence_state").fetchall()]
            conn.close()
        return [self.get_evidence_status(cid) for cid in case_ids]

    def stale_cases(self) -> List[EvidenceStatus]:
        """获取所有证据过期的用例列表。"""
        all_statuses = self.get_all_statuses()
        return [s for s in all_statuses if s.status == "stale"]

    def unverified_cases(self) -> List[str]:
        """获取所有从未验证的用例 ID。"""
        with _lock:
            conn = sqlite3.connect(self.db_path)
            verified = set(r[0] for r in conn.execute(
                "SELECT DISTINCT case_id FROM evidence_state "
                "WHERE last_verified_at IS NOT NULL").fetchall())
            conn.close()
        # 这需要外部传入所有用例列表才能判断
        return []  # 由调用方比较

    # ================================================================
    # 查询 API（与原版兼容）
    # ================================================================

    def query_coverage(self) -> Dict[str, float]:
        with _lock:
            conn = sqlite3.connect(self.db_path)
            rows = conn.execute(
                "SELECT dimension, AVG(value) FROM coverage GROUP BY dimension"
            ).fetchall()
            conn.close()
        return {r[0]: round(r[1], 2) for r in rows}

    def query_failures(self) -> List[Dict]:
        with _lock:
            conn = sqlite3.connect(self.db_path)
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                "SELECT * FROM events WHERE verdict != 'PASS' "
                "ORDER BY timestamp DESC"
            ).fetchall()
            conn.close()
        return [dict(r) for r in rows]

    def query_case_evidence(self, case_id: str) -> List[Dict]:
        with _lock:
            conn = sqlite3.connect(self.db_path)
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                "SELECT * FROM events WHERE case_id = ? ORDER BY timestamp",
                (case_id,)
            ).fetchall()
            conn.close()
        return [dict(r) for r in rows]

    def query_case_history(self, case_id: str, limit: int = 10) -> List[Dict]:
        """查询某个用例的历史验证记录（仅 verification 事件）。"""
        with _lock:
            conn = sqlite3.connect(self.db_path)
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                "SELECT timestamp, verdict, score, detail FROM events "
                "WHERE case_id = ? AND event_type = 'verification' "
                "ORDER BY timestamp DESC LIMIT ?",
                (case_id, limit)
            ).fetchall()
            conn.close()
        return [dict(r) for r in rows]

    def summary(self) -> Dict[str, Any]:
        """账本摘要 v2 —— 含时效性信息。"""
        with _lock:
            conn = sqlite3.connect(self.db_path)
            total = conn.execute("SELECT COUNT(*) FROM events").fetchone()[0]
            passed = conn.execute(
                "SELECT COUNT(*) FROM events WHERE verdict='PASS'").fetchone()[0]
            failed = conn.execute(
                "SELECT COUNT(*) FROM events WHERE verdict='FAIL'").fetchone()[0]
            partial = conn.execute(
                "SELECT COUNT(*) FROM events WHERE verdict='PARTIAL'").fetchone()[0]
            cases = [r[0] for r in conn.execute(
                "SELECT DISTINCT case_id FROM events").fetchall()]
            conn.close()

        stale_count = len(self.stale_cases())

        return {
            "total_events": total,
            "PASS": passed, "FAIL": failed, "PARTIAL": partial,
            "unique_cases": len(cases),
            "stale_cases": stale_count,
            "coverage": self.query_coverage(),
        }

    # ================================================================
    # 内部维护
    # ================================================================

    def _prune_old_events(self, conn: sqlite3.Connection, case_id: str):
        """限制每个用例的事件数量，清理过期数据。"""
        cutoff = _retention_cutoff()

        # 按时间清理
        conn.execute(
            "DELETE FROM events WHERE timestamp < ?", (cutoff,)
        )

        # 按数量限制每个用例的事件数
        conn.execute(
            """DELETE FROM events WHERE case_id = ?
            AND id NOT IN (
                SELECT id FROM events WHERE case_id = ?
                ORDER BY id DESC LIMIT ?
            )""",
            (case_id, case_id, _MAX_EVENTS_PER_CASE),
        )

        # 清理无关联的状态记录
        conn.execute(
            """DELETE FROM evidence_state
            WHERE last_verified_at IS NULL
            AND last_edit_at < ?""",
            (cutoff,),
        )
