"""多模型调度器 —— darwin 评委轮换 + 反自评强制 + 4 Tier 路由。

核心原则（吸收 darwin-skill v2.0）:
  1. 评委不复用: 同一模型不能既跑测试又当裁判 (SkillLens实证:自评准确率46.4%)
  2. 每轮换法官: 连续验证自动切换模型，避免锚定效应
  3. 早停触顶: 连续2轮涨幅<阈值 → 停手

v2.2 新增 JudgeTracker:
  - 追踪每个模型的使用历史
  - 强制轮换策略 (consecutive>=3 → warn)
  - 反自评检测 + 合规报告
"""

import os
import sqlite3
import threading
from datetime import datetime
from typing import Any, Dict, List, Tuple

_lock = threading.Lock()

# Tier 配置
MODEL_TIERS = {
    "critical": {
        "models": ["qwen3.6-35b-uncensored:IQ2_M"],
        "tasks": ["adversarial", "calibration", "gate_review", "security_audit"],
        "timeout": 180,
    },
    "standard": {
        "models": ["qwen2.5:14b", "qwen3.5:14b"],
        "tasks": ["standard", "daily_verify", "design_and_verify"],
        "timeout": 120,
    },
    "fast": {
        "models": ["qwen2.5:7b", "qwen2.5:3b"],
        "tasks": ["quick_check", "preflight", "warmup"],
        "timeout": 60,
    },
    "reasoning": {
        "models": ["qwen3.5:9b"],
        "tasks": ["complex_reasoning", "thinking"],
        "timeout": 120,
    },
}

ANTI_SELF_EVAL_RULE = (
    "darwin-skill v2.0: SkillLens实证LLM自评准确率仅46.4%。"
    "judge_model MUST != executor_model。"
)


class JudgeTracker:
    """评委轮换追踪器。darwin 规则强制法官不复用。"""

    def __init__(self, db_path: str = None):
        self.db_path = db_path or os.path.join("output", "judge_tracker.db")
        os.makedirs(os.path.dirname(self.db_path), exist_ok=True)
        self._init_db()

    def _init_db(self):
        with _lock:
            conn = sqlite3.connect(self.db_path)
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA busy_timeout=5000")
            conn.execute("""CREATE TABLE IF NOT EXISTS judge_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp TEXT NOT NULL, case_id TEXT NOT NULL,
                executor_model TEXT NOT NULL DEFAULT '',
                judge_model TEXT NOT NULL, score REAL, verdict TEXT,
                is_self_eval INTEGER DEFAULT 0
            )""")
            conn.execute("""CREATE TABLE IF NOT EXISTS model_usage (
                model_name TEXT PRIMARY KEY,
                total_judges INTEGER DEFAULT 0,
                last_judge_at TEXT, consecutive_judges INTEGER DEFAULT 0
            )""")
            conn.commit()
            conn.close()

    def record(self, case_id: str, executor_model: str,
               judge_model: str, score: float, verdict: str) -> Dict:
        now = datetime.now().isoformat()
        is_self = executor_model == judge_model

        with _lock:
            conn = sqlite3.connect(self.db_path)
            conn.execute("""INSERT INTO judge_history
                VALUES (NULL,?,?,?,?,?,?,?)""",
                (now, case_id, executor_model, judge_model, score, verdict,
                 1 if is_self else 0))
            conn.execute("""INSERT INTO model_usage VALUES (?,1,?,1)
                ON CONFLICT(model_name) DO UPDATE SET
                total_judges=total_judges+1,
                last_judge_at=excluded.last_judge_at,
                consecutive_judges=CASE WHEN model_name=?
                THEN consecutive_judges+1 ELSE 1 END""",
                (judge_model, now, judge_model))
            cons = conn.execute(
                "SELECT consecutive_judges FROM model_usage WHERE model_name=?",
                (judge_model,)).fetchone()
            consecutive = cons[0] if cons else 0
            conn.commit()
            conn.close()

        return {
            "case_id": case_id, "executor": executor_model,
            "judge": judge_model, "is_self_eval": is_self,
            "consecutive_uses": consecutive,
            "rotation_warning": consecutive >= 3,
            "message": (
                "🔴 自评违规! darwin规则: 实证LLM自评准确率仅46.4%"
                if is_self else
                f"⚠️ 连续使用{consecutive}次" if consecutive >= 3
                else "✅ 合规"
            ),
        }

    def get_next_judge(self, executor_model: str,
                        preferred_tier: str = "standard") -> str:
        tier = MODEL_TIERS.get(preferred_tier, MODEL_TIERS["standard"])
        candidates = [m for m in tier["models"] if m != executor_model]
        if not candidates:
            for t in ["fast", "reasoning", "critical"]:
                if t != preferred_tier:
                    fb = [m for m in MODEL_TIERS[t]["models"]
                         if m != executor_model]
                    if fb: candidates = fb; break
        if not candidates:
            return executor_model

        with _lock:
            conn = sqlite3.connect(self.db_path)
            conn.row_factory = sqlite3.Row
            rows = conn.execute("SELECT * FROM model_usage").fetchall()
            usage = {r["model_name"]: r for r in rows}
            best = min(candidates, key=lambda m: usage.get(m, {}).get(
                "consecutive_judges", 0) if isinstance(usage.get(m, {}), dict) else 0)
            conn.execute(
                "UPDATE model_usage SET consecutive_judges=0 WHERE model_name!=?",
                (best,))
            conn.commit()
            conn.close()
        return best

    def summary(self) -> Dict:
        with _lock:
            conn = sqlite3.connect(self.db_path)
            conn.row_factory = sqlite3.Row
            total = conn.execute("SELECT COUNT(*) as c FROM judge_history").fetchone()
            selfs = conn.execute(
                "SELECT COUNT(*) as c FROM judge_history WHERE is_self_eval=1"
            ).fetchone()
            usage = {r["model_name"]: {
                "total": r["total_judges"], "consecutive": r["consecutive_judges"],
                "last": r["last_judge_at"]}
                for r in conn.execute("SELECT * FROM model_usage").fetchall()}
            conn.close()
        tc = total["c"] if total else 0
        sc = selfs["c"] if selfs else 0
        return {
            "total_judgements": tc, "self_evaluations": sc,
            "self_eval_rate": sc / max(tc, 1),
            "model_usage": usage, "darwin_compliance": sc == 0,
        }


_judge_tracker = None

def get_judge_tracker(db_path: str = None) -> JudgeTracker:
    global _judge_tracker
    if _judge_tracker is None:
        _judge_tracker = JudgeTracker(db_path)
    return _judge_tracker


class ModelDispatcher:
    def get_model_for_task(self, task: str,
                           executor_model: str = "demo") -> str:
        tracker = get_judge_tracker()
        tier = "standard"
        for t_name, t_config in MODEL_TIERS.items():
            if task in t_config["tasks"]: tier = t_name; break
        return tracker.get_next_judge(executor_model, tier)

    def get_timeout(self, task: str) -> int:
        for t_config in MODEL_TIERS.values():
            if task in t_config["tasks"]: return t_config["timeout"]
        return 120

    def print_routing_table(self):
        print("╔════════════════════════════════════╗")
        print("║ 多模型调度 (darwin 反自评规则)      ║")
        print("╠════════════════════════════════════╣")
        for tn, tc in MODEL_TIERS.items():
            e = {"critical":"🔴","standard":"🟡","fast":"🟢","reasoning":"🔵"}.get(tn,"⚪")
            print(f"║ {e} {tn:12s} | {','.join(tc['tasks'][:3]):25s} | {','.join(tc['models']):30s} ║")
        print("╠════════════════════════════════════╣")
        print("║ 📋 judge_model != executor_model  ║")
        print("║ 📋 连续3次 → 强制轮换               ║")
        print("╚════════════════════════════════════╝")


def create_supervisor_for_task(task: str,
                                executor_model: str = "demo") -> Tuple[Any, str]:
    dispatcher = ModelDispatcher()
    model = dispatcher.get_model_for_task(task, executor_model)
    timeout = dispatcher.get_timeout(task)
    os.environ["AV_LLM_URL"] = os.environ.get(
        "AV_LLM_URL", "http://127.0.0.1:11434/v1/chat/completions")
    os.environ["AV_LLM_MODEL"] = model
    os.environ["AV_LLM_USE_JSON_FORMAT"] = "0"
    os.environ["AV_LLM_TIMEOUT"] = str(timeout)
    from .supervisor import LLMSupervisor
    return LLMSupervisor(), model


def create_llm_supervisor(model_name: str = None):
    if model_name: os.environ["AV_LLM_MODEL"] = model_name
    if not os.environ.get("AV_LLM_URL"):
        os.environ["AV_LLM_URL"] = "http://127.0.0.1:11434/v1/chat/completions"
    if not os.environ.get("AV_LLM_USE_JSON_FORMAT"):
        os.environ["AV_LLM_USE_JSON_FORMAT"] = "0"
    os.environ["AV_LLM_TIMEOUT"] = os.environ.get("AV_LLM_TIMEOUT", "180")
    from .supervisor import LLMSupervisor
    return LLMSupervisor()
