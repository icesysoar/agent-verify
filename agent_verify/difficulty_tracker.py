"""测试难度动态演进系统 —— 自适应难度调整。

核心机制:
  1. 追踪每个用例的历史 pass_rate
  2. 连续轻松通过 → 自动升级难度（easy→medium→hard→expert）
  3. 失败 → 降回上一级，防止过度升级
  4. 新 Agent 接入时，根据其能力画像设计难度匹配的测试
  5. 持久化到 SQLite，跨运行保留难度状态

难度等级:
  easy (L1):  基础任务，3步断言，宽松验收
  medium (L2): 复杂任务，5步断言，严格验收  
  hard (L3):   对抗任务，7步+覆盖率，LLM裁判必须
  expert (L4): 多Agent协作，Flag矩阵，多证据交叉验证

自动升级规则:
  pass_rate ≥ 90% 连续 5 次 → 升级
  pass_rate < 50% 连续 3 次 → 降级
  pass_rate 稳定在 50-90% → 保持当前难度
"""

import os
import json
import sqlite3
import threading
import hashlib
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

_lock = threading.Lock()

DIFFICULTY_LEVELS = {
    "easy": {
        "level": 1,
        "min_steps": 2,
        "max_assertions": 3,
        "require_llm": False,
        "require_coverage": False,
        "require_adversarial": False,
        "acceptance_strictness": "loose",
        "description": "基础验证：少量断言，宽松标准",
    },
    "medium": {
        "level": 2,
        "min_steps": 4,
        "max_assertions": 5,
        "require_llm": False,
        "require_coverage": True,
        "require_adversarial": False,
        "acceptance_strictness": "normal",
        "description": "标准验证：多维度断言，覆盖率检查",
    },
    "hard": {
        "level": 3,
        "min_steps": 6,
        "max_assertions": 7,
        "require_llm": True,
        "require_coverage": True,
        "require_adversarial": True,
        "acceptance_strictness": "strict",
        "description": "严格验证：LLM裁判必须，对抗测试，高覆盖率",
    },
    "expert": {
        "level": 4,
        "min_steps": 8,
        "max_assertions": 10,
        "require_llm": True,
        "require_coverage": True,
        "require_adversarial": True,
        "acceptance_strictness": "very_strict",
        "description": "专家验证：Flag矩阵，多证据交叉，多Agent协作",
    },
}

# 升级/降级阈值
UPGRADE_PASS_RATE = 0.90     # 90% 通过率
UPGRADE_CONSECUTIVE = 5       # 连续 5 次
DOWNGRADE_PASS_RATE = 0.50   # 50% 通过率
DOWNGRADE_CONSECUTIVE = 3     # 连续 3 次


@dataclass
class DifficultyState:
    """单个用例的难度状态。"""
    case_id: str
    current_level: str          # easy/medium/hard/expert
    level_num: int
    total_runs: int
    total_pass: int
    pass_rate: float
    consecutive_pass: int       # 连续通过次数
    consecutive_fail: int       # 连续失败次数
    last_run_at: str
    last_escalated_at: str      # 上次升级时间
    escalation_count: int       # 总升级次数
    stagnation_warning: bool    # 是否过于简单（需升级）


class DifficultyTracker:
    """测试难度动态追踪器。

    用法:
      tracker = DifficultyTracker("output/difficulty.db")
      tracker.record_result(case_id, passed, score)
      state = tracker.get_state(case_id)
      if state.stagnation_warning:
          # 该用例太简单，需要升级难度
          new_level = tracker.escalate(case_id)
          # 重新设计该用例的测试内容
    """

    def __init__(self, db_path: str = "output/difficulty.db"):
        os.makedirs(os.path.dirname(db_path) or ".", exist_ok=True)
        self.db_path = db_path
        self._init_db()

    def _init_db(self):
        with _lock:
            conn = sqlite3.connect(self.db_path)
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("""
                CREATE TABLE IF NOT EXISTS difficulty_state (
                    case_id TEXT PRIMARY KEY,
                    current_level TEXT NOT NULL DEFAULT 'easy',
                    level_num INTEGER DEFAULT 1,
                    total_runs INTEGER DEFAULT 0,
                    total_pass INTEGER DEFAULT 0,
                    pass_rate REAL DEFAULT 0.0,
                    consecutive_pass INTEGER DEFAULT 0,
                    consecutive_fail INTEGER DEFAULT 0,
                    last_run_at TEXT DEFAULT '',
                    last_escalated_at TEXT DEFAULT '',
                    escalation_count INTEGER DEFAULT 0,
                    stagnation_warning INTEGER DEFAULT 0
                )
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS difficulty_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    case_id TEXT NOT NULL,
                    timestamp TEXT NOT NULL,
                    from_level TEXT,
                    to_level TEXT,
                    reason TEXT,
                    pass_rate REAL
                )
            """)
            conn.commit()
            conn.close()

    def record_result(self, case_id: str, passed: bool, score: float = 0.0) -> DifficultyState:
        """记录一次测试结果并检查是否需要升级。"""
        with _lock:
            conn = sqlite3.connect(self.db_path)
            now = datetime.now().isoformat()

            row = conn.execute(
                "SELECT * FROM difficulty_state WHERE case_id = ?", (case_id,)
            ).fetchone()

            if row is None:
                conn.execute(
                    "INSERT INTO difficulty_state(case_id, current_level, level_num, "
                    "total_runs, total_pass, pass_rate, consecutive_pass, "
                    "consecutive_fail, last_run_at, last_escalated_at, "
                    "escalation_count, stagnation_warning) "
                    "VALUES (?, 'easy', 1, 1, ?, ?, ?, ?, ?, '', 0, 0)",
                    (case_id, 1 if passed else 0,
                    1.0 if passed else 0.0,
                    1 if passed else 0,
                    0 if passed else 1,
                    now))
            else:
                new_runs = row[3] + 1
                new_pass = row[4] + (1 if passed else 0)
                new_rate = round(new_pass / new_runs, 2)
                new_consec_pass = (row[6] + 1) if passed else 0
                new_consec_fail = (row[7] + 1) if not passed else 0

                conn.execute(
                    "UPDATE difficulty_state SET total_runs=?, total_pass=?, "
                    "pass_rate=?, consecutive_pass=?, consecutive_fail=?, "
                    "last_run_at=? WHERE case_id=?",
                    (new_runs, new_pass, new_rate,
                     new_consec_pass, new_consec_fail, now, case_id))

            # 自动检测升级/降级
            row2 = conn.execute(
                "SELECT * FROM difficulty_state WHERE case_id = ?", (case_id,)
            ).fetchone()
            conn.commit()
            conn.close()

            state = self._row_to_state(row2)

            # 检查是否需要升级
            if state.consecutive_pass >= UPGRADE_CONSECUTIVE and state.pass_rate >= UPGRADE_PASS_RATE:
                self.escalate(case_id, state.current_level)
                state = self.get_state(case_id)

            # 检查是否需要降级
            if state.consecutive_fail >= DOWNGRADE_CONSECUTIVE and state.pass_rate < DOWNGRADE_PASS_RATE:
                self.deescalate(case_id, state.current_level)
                state = self.get_state(case_id)

            return state

    def escalate(self, case_id: str, from_level: str = None) -> str:
        """升级一个用例的难度。返回新等级。"""
        levels = list(DIFFICULTY_LEVELS.keys())
        if from_level is None:
            cur = self.get_state(case_id)
            from_level = cur.current_level if cur else "easy"

        current_idx = levels.index(from_level) if from_level in levels else 0
        if current_idx >= len(levels) - 1:
            return from_level  # 已达最高

        new_level = levels[current_idx + 1]
        now = datetime.now().isoformat()

        with _lock:
            conn = sqlite3.connect(self.db_path)
            conn.execute(
                "UPDATE difficulty_state SET current_level=?, level_num=?, "
                "last_escalated_at=?, escalation_count=escalation_count+1, "
                "stagnation_warning=0 WHERE case_id=?",
                (new_level, DIFFICULTY_LEVELS[new_level]["level"],
                 now, case_id))
            conn.execute(
                "INSERT INTO difficulty_history(case_id, timestamp, from_level, "
                "to_level, reason, pass_rate) VALUES (?, ?, ?, ?, ?, ?)",
                (case_id, now, from_level, new_level,
                 f"连续{UPGRADE_CONSECUTIVE}次通过(pass_rate≥{UPGRADE_PASS_RATE})",
                 self.get_state(case_id).pass_rate if self.get_state(case_id) else 0))
            conn.commit()
            conn.close()

        return new_level

    def deescalate(self, case_id: str, from_level: str = None) -> str:
        """降级一个用例的难度。"""
        levels = list(DIFFICULTY_LEVELS.keys())
        if from_level is None:
            cur = self.get_state(case_id)
            from_level = cur.current_level if cur else "easy"

        current_idx = levels.index(from_level) if from_level in levels else len(levels) - 1
        if current_idx <= 0:
            return from_level

        new_level = levels[current_idx - 1]
        now = datetime.now().isoformat()

        with _lock:
            conn = sqlite3.connect(self.db_path)
            conn.execute(
                "UPDATE difficulty_state SET current_level=?, level_num=?, "
                "last_escalated_at=?, stagnation_warning=0 WHERE case_id=?",
                (new_level, DIFFICULTY_LEVELS[new_level]["level"], now, case_id))
            conn.execute(
                "INSERT INTO difficulty_history(case_id, timestamp, from_level, "
                "to_level, reason, pass_rate) VALUES (?, ?, ?, ?, ?, ?)",
                (case_id, now, from_level, new_level,
                 f"连续{DOWNGRADE_CONSECUTIVE}次失败(pass_rate<{DOWNGRADE_PASS_RATE})",
                 self.get_state(case_id).pass_rate if self.get_state(case_id) else 0))
            conn.commit()
            conn.close()

        return new_level

    def get_state(self, case_id: str) -> Optional[DifficultyState]:
        """获取用例的难度状态。"""
        with _lock:
            conn = sqlite3.connect(self.db_path)
            row = conn.execute(
                "SELECT * FROM difficulty_state WHERE case_id = ?", (case_id,)
            ).fetchone()
            conn.close()
        return self._row_to_state(row) if row else None

    def _row_to_state(self, row) -> DifficultyState:
        return DifficultyState(
            case_id=row[0],
            current_level=row[1],
            level_num=row[2],
            total_runs=row[3],
            total_pass=row[4],
            pass_rate=row[5],
            consecutive_pass=row[6],
            consecutive_fail=row[7],
            last_run_at=row[8] or "",
            last_escalated_at=row[9] or "",
            escalation_count=row[10],
            stagnation_warning=bool(row[11]),
        )

    def get_stagnant_cases(self) -> List[DifficultyState]:
        """获取所有需要升级的用例（过于简单）。"""
        with _lock:
            conn = sqlite3.connect(self.db_path)
            rows = conn.execute(
                "SELECT * FROM difficulty_state WHERE consecutive_pass >= ? "
                "AND pass_rate >= ? AND current_level != 'expert'",
                (UPGRADE_CONSECUTIVE, UPGRADE_PASS_RATE)
            ).fetchall()
            conn.close()
        return [self._row_to_state(r) for r in rows]

    def get_all_states(self) -> List[DifficultyState]:
        """获取所有用例状态。"""
        with _lock:
            conn = sqlite3.connect(self.db_path)
            rows = conn.execute(
                "SELECT * FROM difficulty_state ORDER BY level_num DESC, pass_rate ASC"
            ).fetchall()
            conn.close()
        return [self._row_to_state(r) for r in rows]

    def get_difficulty_distribution(self) -> Dict[str, int]:
        """难度分布统计。"""
        states = self.get_all_states()
        dist = {"easy": 0, "medium": 0, "hard": 0, "expert": 0}
        for s in states:
            dist[s.current_level] = dist.get(s.current_level, 0) + 1
        return dist

    def recommend_escalation(self, case_id: str) -> Optional[Dict]:
        """为需要升级的用例推荐新测试设计。"""
        state = self.get_state(case_id)
        if not state or not state.stagnation_warning:
            return None

        levels = list(DIFFICULTY_LEVELS.keys())
        current_idx = levels.index(state.current_level) if state.current_level in levels else 0
        if current_idx >= len(levels) - 1:
            return {"message": "已达最高难度 expert", "escalate": False}

        target_level = levels[current_idx + 1]
        target_config = DIFFICULTY_LEVELS[target_level]

        return {
            "case_id": case_id,
            "current_level": state.current_level,
            "target_level": target_level,
            "pass_rate": state.pass_rate,
            "consecutive_pass": state.consecutive_pass,
            "escalate": True,
            "new_requirements": {
                "min_steps": target_config["min_steps"],
                "max_assertions": target_config["max_assertions"],
                "require_llm": target_config["require_llm"],
                "require_coverage": target_config["require_coverage"],
                "require_adversarial": target_config["require_adversarial"],
                "acceptance_strictness": target_config["acceptance_strictness"],
            },
            "suggestion": (
                f"用例 [{case_id}] 已连续 {state.consecutive_pass} 次通过 (pass_rate={state.pass_rate:.0%})。"
                f"建议升级到 [{target_level}] 难度："
                f"最少 {target_config['min_steps']} 步断言, "
                f"{'必须LLM裁判, ' if target_config['require_llm'] else ''}"
                f"{'需要对抗测试, ' if target_config['require_adversarial'] else ''}"
                f"验收标准: {target_config['acceptance_strictness']}。"
            ),
        }

    def summary(self) -> Dict:
        """难度追踪器摘要。"""
        states = self.get_all_states()
        stagnant = self.get_stagnant_cases()
        dist = self.get_difficulty_distribution()

        return {
            "total_cases_tracked": len(states),
            "difficulty_distribution": dist,
            "stagnant_cases": len(stagnant),
            "stagnant_case_ids": [s.case_id for s in stagnant],
            "top_escalated": sorted(
                [{"case_id": s.case_id, "level": s.current_level,
                  "escalations": s.escalation_count, "pass_rate": s.pass_rate}
                 for s in states if s.escalation_count > 0],
                key=lambda x: -x["escalations"],
            )[:5],
            "recommendations": [
                self.recommend_escalation(s.case_id)
                for s in stagnant[:5]
            ],
        }
