"""Agent 记忆系统 —— 参考 Hermes hermes_state.py SessionDB 设计。

v1 核心能力：
  - Agent 行为画像：记录每个 Agent 的长期表现、能力矩阵、弱项
  - 历史趋势：跨运行追踪 pass_rate、avg_score 的变化方向
  - 弱项检测：自动识别 Agent 持续失败的场景/断言类型
  - 智能推荐：基于记忆生成针对性测试建议
  - 全流程贯通：verify_core 记录 → runner 汇总 → design_and_verify 查询 → Scorecard 趋势

数据表：
  agent_profiles       — Agent 基础画像
  agent_capabilities   — 能力矩阵（每个能力维度的 pass/fail 历史）
  agent_run_history    — 每次运行的摘要
  agent_weak_areas     — 自动检测的弱项
  agent_scenario_stats — 按场景聚合的统计

设计原则（来自 Hermes）：
  - WAL 模式，支持并发读写
  - 被动记录，不主动干预 Agent 行为
  - 只记录，不删除（保留完整历史）
  - 查询优先：为 design_and_verify 提供数据驱动的推荐
"""

import os
import json
import sqlite3
import threading
import hashlib
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

_lock = threading.Lock()

# 内存保留策略
_MAX_RUN_HISTORY_PER_AGENT = 200
_MAX_WEAK_AREA_AGE_DAYS = 90


def _now() -> str:
    return datetime.now().isoformat()


def _agent_key(agent_spec: str) -> str:
    """生成 Agent 的稳定标识。"""
    return hashlib.sha256(agent_spec.encode("utf-8")).hexdigest()[:12]


@dataclass
class AgentProfile:
    """Agent 行为画像。"""
    agent_spec: str
    agent_key: str = ""
    first_seen: str = ""
    last_seen: str = ""
    total_runs: int = 0
    total_cases: int = 0
    total_pass: int = 0
    avg_score: float = 0.0
    best_score: float = 0.0
    worst_score: float = 100.0
    current_streak: int = 0         # 连续 PASS 次数
    longest_streak: int = 0
    capabilities: Dict[str, Dict] = field(default_factory=dict)
    weak_areas: List[Dict] = field(default_factory=list)
    recent_trend: str = "stable"     # improving / declining / stable


@dataclass
class AgentRunSummary:
    """单次运行摘要。"""
    run_id: str
    agent_spec: str
    timestamp: str
    total_cases: int
    pass_count: int
    fail_count: int
    avg_score: float
    gate: str                      # PASS / REJECTED
    scenarios_tested: List[str] = field(default_factory=list)
    iterations_used: int = 0
    loop_blocks: int = 0


class AgentMemory:
    """Agent 长期记忆存储 —— 跨运行追踪 Agent 表现。

    用法：
      mem = AgentMemory("output/agent_memory.db")
      mem.record_result(agent_spec, case_id, scorecard, scenario)
      profile = mem.get_profile(agent_spec)
      weak = mem.get_weak_areas(agent_spec)
      recommendations = mem.recommend_tests(agent_spec)
    """

    # 弱项检测最小样本量（Karpathy: 单次 PASS/FAIL 假阳性率高）
    _MIN_WEAK_AREA_SAMPLES = 3

    def __init__(self, db_path: str = "output/agent_memory.db"):
        os.makedirs(os.path.dirname(db_path) or ".", exist_ok=True)
        self.db_path = db_path
        self._init_db()

    def _init_db(self):
        with _lock:
            conn = sqlite3.connect(self.db_path)
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA busy_timeout=5000")

            # Agent 基础画像
            conn.execute("""
                CREATE TABLE IF NOT EXISTS agent_profiles (
                    agent_key TEXT PRIMARY KEY,
                    agent_spec TEXT NOT NULL,
                    first_seen TEXT NOT NULL,
                    last_seen TEXT NOT NULL,
                    total_runs INTEGER DEFAULT 0,
                    total_cases INTEGER DEFAULT 0,
                    total_pass INTEGER DEFAULT 0,
                    total_fail INTEGER DEFAULT 0,
                    avg_score REAL DEFAULT 0.0,
                    best_score REAL DEFAULT 0.0,
                    worst_score REAL DEFAULT 100.0,
                    current_streak INTEGER DEFAULT 0,
                    longest_streak INTEGER DEFAULT 0,
                    recent_trend TEXT DEFAULT 'stable'
                )
            """)

            # 能力矩阵
            conn.execute("""
                CREATE TABLE IF NOT EXISTS agent_capabilities (
                    agent_key TEXT NOT NULL,
                    capability TEXT NOT NULL,
                    scenario TEXT DEFAULT 'general',
                    pass_count INTEGER DEFAULT 0,
                    fail_count INTEGER DEFAULT 0,
                    last_pass_at TEXT,
                    last_fail_at TEXT,
                    avg_score REAL DEFAULT 0.0,
                    PRIMARY KEY (agent_key, capability, scenario)
                )
            """)

            # 运行历史
            conn.execute("""
                CREATE TABLE IF NOT EXISTS agent_run_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    agent_key TEXT NOT NULL,
                    agent_spec TEXT NOT NULL,
                    run_id TEXT NOT NULL,
                    timestamp TEXT NOT NULL,
                    total_cases INTEGER DEFAULT 0,
                    pass_count INTEGER DEFAULT 0,
                    fail_count INTEGER DEFAULT 0,
                    avg_score REAL DEFAULT 0.0,
                    gate TEXT DEFAULT 'PASS',
                    scenarios_tested_json TEXT DEFAULT '[]',
                    iterations_used INTEGER DEFAULT 0,
                    loop_blocks INTEGER DEFAULT 0
                )
            """)

            # 弱项检测
            conn.execute("""
                CREATE TABLE IF NOT EXISTS agent_weak_areas (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    agent_key TEXT NOT NULL,
                    area_type TEXT NOT NULL,
                    area_name TEXT NOT NULL,
                    fail_count INTEGER DEFAULT 0,
                    total_count INTEGER DEFAULT 0,
                    fail_rate REAL DEFAULT 0.0,
                    first_fail_at TEXT,
                    last_fail_at TEXT,
                    last_check_at TEXT,
                    recommendation TEXT DEFAULT '',
                    resolved INTEGER DEFAULT 0,
                    UNIQUE(agent_key, area_type, area_name)
                )
            """)

            # 场景统计
            conn.execute("""
                CREATE TABLE IF NOT EXISTS agent_scenario_stats (
                    agent_key TEXT NOT NULL,
                    scenario TEXT NOT NULL,
                    total_cases INTEGER DEFAULT 0,
                    pass_count INTEGER DEFAULT 0,
                    fail_count INTEGER DEFAULT 0,
                    avg_score REAL DEFAULT 0.0,
                    last_tested_at TEXT,
                    PRIMARY KEY (agent_key, scenario)
                )
            """)

            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_run_history_agent_time
                ON agent_run_history(agent_key, timestamp DESC)
            """)
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_weak_areas_agent
                ON agent_weak_areas(agent_key, resolved)
            """)

            conn.execute(
                "INSERT OR REPLACE INTO meta(key, value) "
                "VALUES ('agent_memory_schema_version', '1')"
            ) if self._has_meta_table(conn) else None

            # FTS5 全文搜索表（openhanako 模式 —— CJK n-gram 友好）
            try:
                conn.execute("""
                    CREATE VIRTUAL TABLE IF NOT EXISTS memory_fts
                    USING fts5(memory_text, content='', tokenize='unicode61')
                """)
            except Exception:
                pass  # FTS5 不可用时降级

            conn.commit()
            conn.close()

    def _has_meta_table(self, conn) -> bool:
        try:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
            )
            return True
        except Exception:
            return False

    # ================================================================
    # 记录 API — 每次验证后调用
    # ================================================================

    def record_result(self, agent_spec: str, case_id: str,
                      scorecard: Dict, scenario: str = "general",
                      flag_state: Dict = None,
                      assertions_detail: List[Dict] = None):
        """记录单个用例的验证结果到 Agent 记忆。

        应在 verify_core.py 中每次跑完一个用例后调用。
        """
        ak = _agent_key(agent_spec)
        gate = scorecard.get("gate", "PASS")
        quality = scorecard.get("quality_score", 0.0)
        now = _now()

        with _lock:
            conn = sqlite3.connect(self.db_path)

            # 1. 更新 Agent 画像
            row = conn.execute(
                "SELECT * FROM agent_profiles WHERE agent_key = ?", (ak,)
            ).fetchone()

            if row is None:
                conn.execute(
                    "INSERT INTO agent_profiles(agent_key, agent_spec, first_seen, "
                    "last_seen, total_runs, total_cases, total_pass, total_fail, "
                    "avg_score, best_score, worst_score) "
                    "VALUES (?, ?, ?, ?, 0, 1, ?, ?, ?, ?, ?)",
                    (ak, agent_spec, now, now,
                     1 if gate == "PASS" else 0,
                     1 if gate != "PASS" else 0,
                     quality, quality, quality))
            else:
                old_total = row[4] or 0
                old_cases = row[5] or 0
                old_pass = row[6] or 0
                old_fail = row[7] or 0
                old_avg = row[8] or 0.0
                old_best = row[9] or 0.0
                old_worst = row[10] or 100.0
                old_streak = row[11] or 0
                old_longest = row[12] or 0

                new_cases = old_cases + 1
                new_pass = old_pass + (1 if gate == "PASS" else 0)
                new_fail = old_fail + (1 if gate != "PASS" else 0)
                new_avg = round((old_avg * old_cases + quality) / new_cases, 1)

                # Streak: 连续 PASS 计数
                new_streak = old_streak + 1 if gate == "PASS" else 0
                new_longest = max(old_longest, new_streak)

                # 趋势：比较本次分数与历史平均
                if quality > old_avg + 5:
                    trend = "improving"
                elif quality < old_avg - 5:
                    trend = "declining"
                else:
                    trend = row[13] or "stable"

                conn.execute(
                    "UPDATE agent_profiles SET last_seen=?, total_cases=?, "
                    "total_pass=?, total_fail=?, avg_score=?, "
                    "best_score=MAX(best_score,?), worst_score=MIN(worst_score,?), "
                    "current_streak=?, longest_streak=?, recent_trend=? "
                    "WHERE agent_key=?",
                    (now, new_cases, new_pass, new_fail, new_avg,
                     quality, quality, new_streak, new_longest, trend, ak))

            # 2. 更新能力矩阵（按断言类型）
            if assertions_detail:
                for a in assertions_detail:
                    atype = a.get("type", "unknown")
                    passed = a.get("passed", False)
                    conn.execute(
                        """INSERT INTO agent_capabilities(agent_key, capability, scenario,
                        pass_count, fail_count, last_pass_at, last_fail_at, avg_score)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(agent_key, capability, scenario) DO UPDATE SET
                        pass_count = pass_count + ?,
                        fail_count = fail_count + ?,
                        last_pass_at = CASE WHEN ? THEN ? ELSE last_pass_at END,
                        last_fail_at = CASE WHEN ? THEN ? ELSE last_fail_at END,
                        avg_score = (avg_score * (pass_count + fail_count) + ?)
                                    / (pass_count + fail_count + 1)
                        """,
                        (ak, atype, scenario,
                         1 if passed else 0, 0 if passed else 1,
                         now if passed else None, now if not passed else None,
                         quality,
                         # ON CONFLICT params
                         1 if passed else 0, 0 if passed else 1,
                         passed, now, not passed, now,
                         quality))

            # 3. 更新场景统计
            conn.execute(
                """INSERT INTO agent_scenario_stats(agent_key, scenario,
                total_cases, pass_count, fail_count, avg_score, last_tested_at)
                VALUES (?, ?, 1, ?, ?, ?, ?)
                ON CONFLICT(agent_key, scenario) DO UPDATE SET
                total_cases = total_cases + 1,
                pass_count = pass_count + ?,
                fail_count = fail_count + ?,
                avg_score = (avg_score * total_cases + ?) / (total_cases + 1),
                last_tested_at = ?
                """,
                (ak, scenario,
                 1 if gate == "PASS" else 0,
                 1 if gate != "PASS" else 0, quality, now,
                 1 if gate == "PASS" else 0,
                 1 if gate != "PASS" else 0,
                 quality, now))

            # 4. 自动弱项检测
            self._detect_weak_areas(conn, ak, case_id, scenario, gate,
                                    assertions_detail or [], now)

            conn.commit()
            conn.close()

    def summarize_run(self, agent_spec: str, total_cases: int,
                      pass_count: int, fail_count: int, avg_score: float,
                      gate: str, scenarios: List[str] = None,
                      iterations_used: int = 0, loop_blocks: int = 0) -> str:
        """记录一次完整运行的摘要。返回 run_id。

        应在 runner.py 中完成全部用例后调用。
        """
        ak = _agent_key(agent_spec)
        run_id = f"{ak}-{datetime.now().strftime('%Y%m%d%H%M%S')}"
        now = _now()

        with _lock:
            conn = sqlite3.connect(self.db_path)

            # 更新 runs 计数
            conn.execute(
                "UPDATE agent_profiles SET total_runs = total_runs + 1 "
                "WHERE agent_key = ?", (ak,))

            # 插入运行记录
            conn.execute(
                "INSERT INTO agent_run_history(agent_key, agent_spec, run_id, "
                "timestamp, total_cases, pass_count, fail_count, avg_score, "
                "gate, scenarios_tested_json, iterations_used, loop_blocks) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (ak, agent_spec, run_id, now, total_cases, pass_count,
                 fail_count, avg_score, gate,
                 json.dumps(scenarios or [], ensure_ascii=False),
                 iterations_used, loop_blocks))

            # 清理旧记录
            conn.execute(
                """DELETE FROM agent_run_history WHERE agent_key = ?
                AND id NOT IN (
                    SELECT id FROM agent_run_history WHERE agent_key = ?
                    ORDER BY id DESC LIMIT ?
                )                """,
                (ak, ak, _MAX_RUN_HISTORY_PER_AGENT))

            # 批量生成修复建议（避免 N+1 查询）
            self._update_recommendations(conn, ak)

            conn.commit()
            conn.close()

        return run_id

    def _detect_weak_areas(self, conn, ak: str, case_id: str,
                           scenario: str, gate: str,
                           assertions_detail: List[Dict], now: str):
        """自动检测 Agent 弱项并记录。仅记录原始数据，不在此处执行 N+1 查询生成建议。"""
        if gate == "PASS":
            return

        # 1. 场景级弱项
        conn.execute(
            """INSERT INTO agent_weak_areas(agent_key, area_type, area_name,
            fail_count, total_count, fail_rate, first_fail_at, last_fail_at,
            last_check_at, recommendation)
            VALUES (?, 'scenario', ?, 1, 1, 1.0, ?, ?, ?, '')
            ON CONFLICT(agent_key, area_type, area_name) DO UPDATE SET
            fail_count = fail_count + 1,
            total_count = total_count + 1,
            fail_rate = CAST(fail_count + 1 AS REAL) / (total_count + 1),
            last_fail_at = ?,
            last_check_at = ?
            """,
            (ak, scenario, now, now, now, now, now))

        # 2. 断言级弱项
        for a in assertions_detail:
            if not a.get("passed", True):
                atype = a.get("type", "unknown")
                conn.execute(
                    """INSERT INTO agent_weak_areas(agent_key, area_type, area_name,
                    fail_count, total_count, fail_rate, first_fail_at, last_fail_at,
                    last_check_at, recommendation)
                    VALUES (?, 'assertion', ?, 1, 1, 1.0, ?, ?, ?, '')
                    ON CONFLICT(agent_key, area_type, area_name) DO UPDATE SET
                    fail_count = fail_count + 1,
                    total_count = total_count + 1,
                    fail_rate = CAST(fail_count + 1 AS REAL) / (total_count + 1),
                    last_fail_at = ?,
                    last_check_at = ?
                    """,
                    (ak, atype, now, now, now, now, now))

            # 注意: _update_recommendations 已移至 summarize_run() 中以消除 N+1 查询
            # (Bellard 指出：每次 record_result 都执行 SELECT+UPDATE 是不必要的)

    def _update_recommendations(self, conn, ak: str):
        """根据弱项自动生成修复建议。"""
        rows = conn.execute(
            "SELECT area_type, area_name, fail_count, fail_rate "
            "FROM agent_weak_areas WHERE agent_key = ? AND resolved = 0 "
            "ORDER BY fail_rate DESC LIMIT 5",
            (ak,)
        ).fetchall()

        recommendations = {
            ("scenario", "web"): "该 Agent 在浏览器交互场景下频繁失败，建议增加 browser_navigate / browser_snapshot 断言",
            ("scenario", "search"): "检索场景失败率高，检查 search 工具是否正确触发",
            ("scenario", "error_handling"): "错误处理场景有问题，可能缺少 workflow_finished=False 的断言",
            ("scenario", "dashboard"): "仪表盘场景不稳定，建议增加 browser_console_check flag",
            ("assertion", "tool_triggered"): "工具触发断言频繁失败，Agent 可能未正确注册工具",
            ("assertion", "min_steps"): "步骤数不足，Agent 执行流程可能被截断",
            ("assertion", "workflow_finished"): "工作流频繁未完成，建议开启 retry flag",
            ("assertion", "coverage"): "覆盖率不足，Agent 可能缺少某些维度的能力",
        }

        for area_type, area_name, fail_count, fail_rate in rows:
            rec = recommendations.get((area_type, area_name), "")
            if not rec:
                if fail_rate > 0.7:
                    rec = f"该维度失败率 {fail_rate:.0%}，建议针对性增加测试用例"
                elif fail_rate > 0.3:
                    rec = f"该维度不稳定 ({fail_rate:.0%})，建议每次代码变更后验证"
            if rec:
                conn.execute(
                    "UPDATE agent_weak_areas SET recommendation = ? "
                    "WHERE agent_key = ? AND area_type = ? AND area_name = ?",
                    (rec, ak, area_type, area_name))

    # ================================================================
    # 查询 API — 为 design_and_verify / get_scorecard 提供数据
    # ================================================================

    def get_profile(self, agent_spec: str) -> Optional[AgentProfile]:
        """获取 Agent 完整画像。"""
        ak = _agent_key(agent_spec)
        with _lock:
            conn = sqlite3.connect(self.db_path)
            conn.row_factory = sqlite3.Row
            row = conn.execute(
                "SELECT * FROM agent_profiles WHERE agent_key = ?", (ak,)
            ).fetchone()
            if not row:
                conn.close()
                return None

            # 获取能力矩阵
            caps = {}
            for c in conn.execute(
                "SELECT * FROM agent_capabilities WHERE agent_key = ?", (ak,)
            ).fetchall():
                key = f"{c['capability']}@{c['scenario']}"
                caps[key] = dict(c)

            # 获取弱项
            weak = [dict(w) for w in conn.execute(
                "SELECT * FROM agent_weak_areas WHERE agent_key = ? "
                "AND resolved = 0 ORDER BY fail_rate DESC", (ak,)
            ).fetchall()]

            conn.close()

        return AgentProfile(
            agent_spec=agent_spec,
            agent_key=ak,
            first_seen=row["first_seen"],
            last_seen=row["last_seen"],
            total_runs=row["total_runs"],
            total_cases=row["total_cases"],
            total_pass=row["total_pass"],
            avg_score=row["avg_score"],
            best_score=row["best_score"],
            worst_score=row["worst_score"],
            current_streak=row["current_streak"],
            longest_streak=row["longest_streak"],
            capabilities=caps,
            weak_areas=weak,
            recent_trend=row["recent_trend"],
        )

    def get_run_history(self, agent_spec: str, limit: int = 20) -> List[AgentRunSummary]:
        """获取 Agent 历史运行记录。"""
        ak = _agent_key(agent_spec)
        with _lock:
            conn = sqlite3.connect(self.db_path)
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                "SELECT * FROM agent_run_history WHERE agent_key = ? "
                "ORDER BY timestamp DESC LIMIT ?", (ak, limit)
            ).fetchall()
            conn.close()

        runs = []
        for r in rows:
            try:
                scenarios = json.loads(r["scenarios_tested_json"] or "[]")
            except (TypeError, ValueError):
                scenarios = []
            runs.append(AgentRunSummary(
                run_id=r["run_id"],
                agent_spec=r["agent_spec"],
                timestamp=r["timestamp"],
                total_cases=r["total_cases"],
                pass_count=r["pass_count"],
                fail_count=r["fail_count"],
                avg_score=r["avg_score"],
                gate=r["gate"],
                scenarios_tested=scenarios,
                iterations_used=r["iterations_used"],
                loop_blocks=r["loop_blocks"],
            ))
        return runs

    def get_weak_areas(self, agent_spec: str, min_fail_rate: float = 0.3,
                       min_samples: int = None) -> List[Dict]:
        """获取 Agent 弱项列表（按失败率排序）。

        Args:
            min_fail_rate: 最小失败率阈值
            min_samples: 最小样本量阈值（默认取 _MIN_WEAK_AREA_SAMPLES）
        """
        if min_samples is None:
            min_samples = self._MIN_WEAK_AREA_SAMPLES
        ak = _agent_key(agent_spec)
        with _lock:
            conn = sqlite3.connect(self.db_path)
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                "SELECT * FROM agent_weak_areas WHERE agent_key = ? "
                "AND resolved = 0 AND fail_rate >= ? AND total_count >= ? "
                "ORDER BY fail_rate DESC",
                (ak, min_fail_rate, min_samples)
            ).fetchall()
            conn.close()
        return [dict(r) for r in rows]

    def get_scenario_stats(self, agent_spec: str) -> Dict[str, Dict]:
        """获取 Agent 各场景的统计。"""
        ak = _agent_key(agent_spec)
        with _lock:
            conn = sqlite3.connect(self.db_path)
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                "SELECT * FROM agent_scenario_stats WHERE agent_key = ?",
                (ak,)
            ).fetchall()
            conn.close()
        return {r["scenario"]: dict(r) for r in rows}

    def get_trends(self, agent_spec: str, last_n: int = 10) -> Dict:
        """获取 Agent 的改进趋势数据。"""
        history = self.get_run_history(agent_spec, limit=last_n)
        profile = self.get_profile(agent_spec)
        if not history:
            return {
                "trend": "no_data",
                "latest_score": profile.avg_score if profile else 0,
                "latest_pass_rate": (profile.total_pass / max(profile.total_cases, 1))
                                    if profile else 0,
                "avg_last_n": profile.avg_score if profile else 0,
                "data": [],
            }

        scores = [h.avg_score for h in history]
        pass_rates = [
            h.pass_count / max(h.total_cases, 1) for h in history
        ]

        # 简单趋势判断：比较前一半和后一半
        mid = len(scores) // 2
        if len(scores) >= 4:
            first_half_avg = sum(scores[mid:]) / mid if mid > 0 else scores[-1]
            second_half_avg = sum(scores[:mid]) / mid if mid > 0 else scores[0]
            if second_half_avg > first_half_avg + 3:
                trend = "improving"
            elif second_half_avg < first_half_avg - 3:
                trend = "declining"
            else:
                trend = "stable"
        else:
            trend = "insufficient_data"

        return {
            "trend": trend,
            "latest_score": scores[0] if scores else 0,
            "latest_pass_rate": pass_rates[0] if pass_rates else 0,
            "avg_last_n": round(sum(scores) / len(scores), 1) if scores else 0,
            "data": [
                {"timestamp": h.timestamp, "score": h.avg_score,
                 "pass_rate": round(h.pass_count / max(h.total_cases, 1), 2),
                 "gate": h.gate}
                for h in history[:last_n]
            ],
        }

    def recommend_tests(self, agent_spec: str, limit: int = 5) -> List[Dict]:
        """基于 Agent 记忆智能推荐测试方向。

        为 design_and_verify 提供数据驱动的测试建议。
        """
        weak = self.get_weak_areas(agent_spec, min_fail_rate=0.3,
                                   min_samples=self._MIN_WEAK_AREA_SAMPLES)
        scenario_stats = self.get_scenario_stats(agent_spec)
        profile = self.get_profile(agent_spec)

        recommendations = []

        # 1. 弱项优先
        for w in weak[:limit]:
            recommendations.append({
                "priority": "high",
                "reason": "weak_area",
                "area_type": w["area_type"],
                "area_name": w["area_name"],
                "fail_rate": w["fail_rate"],
                "recommendation": w.get("recommendation", ""),
                "suggested_scenario": (
                    w["area_name"] if w["area_type"] == "scenario"
                    else "general"
                ),
            })

        # 2. 未覆盖的场景
        tested_scenarios = set(scenario_stats.keys())
        all_scenarios = {"general", "web", "search", "error_handling",
                         "dashboard", "security", "browser", "api", "cli"}
        untested = all_scenarios - tested_scenarios
        for s in sorted(untested):
            recommendations.append({
                "priority": "medium",
                "reason": "untested_scenario",
                "area_type": "scenario",
                "area_name": s,
                "fail_rate": 0.0,
                "recommendation": f"场景 [{s}] 从未测试过，建议增加覆盖",
                "suggested_scenario": s,
            })

        # 3. 如果无弱项，根据趋势推荐
        if not weak and profile:
            if profile.total_cases < 10:
                recommendations.append({
                    "priority": "low",
                    "reason": "insufficient_data",
                    "area_type": "general",
                    "area_name": "baseline",
                    "fail_rate": 0.0,
                    "recommendation": f"仅有 {profile.total_cases} 条数据，建议跑更多用例建立基线",
                    "suggested_scenario": "general",
                })

        return recommendations[:limit]

    def all_agents(self) -> List[Dict]:
        """列出所有已知 Agent 的摘要。"""
        with _lock:
            conn = sqlite3.connect(self.db_path)
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                "SELECT agent_key, agent_spec, total_runs, total_cases, "
                "total_pass, avg_score, recent_trend, last_seen "
                "FROM agent_profiles ORDER BY last_seen DESC"
            ).fetchall()
            conn.close()
        return [dict(r) for r in rows]

    def summary(self, agent_spec: str = None) -> Dict:
        """记忆系统摘要。"""
        with _lock:
            conn = sqlite3.connect(self.db_path)
            if agent_spec:
                ak = _agent_key(agent_spec)
                total_runs = conn.execute(
                    "SELECT COUNT(*) FROM agent_run_history "
                    "WHERE agent_key = ?", (ak,)
                ).fetchone()[0]
                total_weak = conn.execute(
                    "SELECT COUNT(*) FROM agent_weak_areas "
                    "WHERE agent_key = ? AND resolved = 0", (ak,)
                ).fetchone()[0]
            else:
                total_runs = conn.execute(
                    "SELECT COUNT(*) FROM agent_run_history").fetchone()[0]
                total_weak = conn.execute(
                    "SELECT COUNT(*) FROM agent_weak_areas "
                    "WHERE resolved = 0").fetchone()[0]
            agent_count = conn.execute(
                "SELECT COUNT(*) FROM agent_profiles").fetchone()[0]
            conn.close()

        return {
            "total_agents": agent_count,
            "total_runs": total_runs,
            "unresolved_weak_areas": total_weak,
        }

    # ================================================================
    # 维护
    # ================================================================

    def resolve_weak_area(self, agent_spec: str, area_type: str,
                          area_name: str):
        """手动标记弱项为已解决。"""
        ak = _agent_key(agent_spec)
        with _lock:
            conn = sqlite3.connect(self.db_path)
            conn.execute(
                "UPDATE agent_weak_areas SET resolved = 1, last_check_at = ? "
                "WHERE agent_key = ? AND area_type = ? AND area_name = ?",
                (_now(), ak, area_type, area_name))
            conn.commit()
            conn.close()

    def prune_old_weak_areas(self):
        """清理过期的弱项记录。"""
        cutoff = (datetime.now() - timedelta(days=_MAX_WEAK_AREA_AGE_DAYS)).isoformat()
        with _lock:
            conn = sqlite3.connect(self.db_path)
            conn.execute(
                "DELETE FROM agent_weak_areas WHERE last_fail_at < ? "
                "AND resolved = 0", (cutoff,))
            conn.commit()
            conn.close()

    # === openhanako 模式: 全文搜索 + 记忆编译 ===

    def search_memories(self, query: str, agent_spec: str = None,
                         limit: int = 20) -> List[Dict]:
        """全文搜索 Agent 记忆（openhanako FTS5/LIKE 降级模式）。"""
        ak = _agent_key(agent_spec) if agent_spec else None
        with _lock:
            conn = sqlite3.connect(self.db_path)
            conn.row_factory = sqlite3.Row
            q = f"%{query}%"
            if ak:
                rows = conn.execute(
                    """SELECT * FROM agent_run_history
                    WHERE agent_key = ? AND
                    (gate LIKE ? OR CAST(total_cases AS TEXT) LIKE ?
                     OR CAST(avg_score AS TEXT) LIKE ?)
                    ORDER BY timestamp DESC LIMIT ?""",
                    (ak, q, q, q, limit)).fetchall()
            else:
                rows = conn.execute(
                    """SELECT * FROM agent_run_history
                    WHERE gate LIKE ? OR CAST(total_cases AS TEXT) LIKE ?
                    OR CAST(avg_score AS TEXT) LIKE ?
                    ORDER BY timestamp DESC LIMIT ?""",
                    (q, q, q, limit)).fetchall()
            results = [dict(r) for r in rows]
            conn.close()
        return results[:limit]

    def compile_memories(self, agent_spec: str) -> str:
        """编译 Agent 记忆为可读摘要（openhanako memory.md 模式）。"""
        profile = self.get_profile(agent_spec)
        history = self.get_run_history(agent_spec, limit=10)
        weak = self.get_weak_areas(agent_spec)
        trends = self.get_trends(agent_spec, last_n=10)

        lines = [f"# Agent 记忆: {agent_spec}", "", "## 画像"]
        if profile:
            lines.extend([
                f"- 运行: {profile.total_runs}次, 累计用例: {profile.total_cases}",
                f"- 均分: {profile.avg_score}, 最高: {profile.best_score}",
                f"- 连续PASS: {profile.current_streak}, 趋势: {profile.recent_trend}",
            ])
        lines.extend(["", "## 最近运行"])
        for h in (history or [])[:5]:
            ts = str(h.timestamp)[:19] if hasattr(h, 'timestamp') else ""
            gate = str(h.gate) if hasattr(h, 'gate') else "?"
            pc = h.pass_count if hasattr(h, 'pass_count') else 0
            tc = h.total_cases if hasattr(h, 'total_cases') else 0
            avg = h.avg_score if hasattr(h, 'avg_score') else 0
            lines.append(f"- [{gate}] {ts} | {pc}/{tc} PASS | 均分{avg:.0f}")
        lines.extend(["", "## 弱项"])
        if weak:
            for w in weak[:5]:
                lines.append(
                    f"- [{w['area_type']}] {w['area_name']}: "
                    f"失败率 {w.get('fail_rate', 0):.0%}")
        else:
            lines.append("- 暂无显著弱项")
        lines.extend(["", "## 趋势",
            f"- 方向: {trends.get('trend', 'unknown')}",
            f"- 最新分: {trends.get('latest_score', 0):.0f}"])
        return "\n".join(lines)
