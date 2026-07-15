"""任务管理系统——四阶段流水线 + Wiki 真相源 + 本地 LLM 裁判。

agent-verify 独创分工：
  - 接入模型（Trae / Marvis / Qclaw）→ 接任务 + 干活
  - 本地 Ollama 35B → 评判结果 + 决定保留/返工

任务生命周期：
  pending → claimed → running → done → judged(keep/retry/reject)

四阶段 12 类任务：
  设计: T_DESIGN_REQ, T_DESIGN_ASSERTIONS, T_DESIGN_SAVE
  执行: T_CONNECT_AGENT, T_RUN_TESTS, T_COLLECT_COVERAGE
  评判: T_ASSERTION_CHECK, T_HOOK_INTERCEPT, T_LLM_JUDGE, T_SCORECARD
  沉淀: T_SAVE_RESULTS, T_UPDATE_PATTERNS, T_EXTRACT_TEMPLATE, T_ARCHIVE_EVIDENCE
"""

import os
import json
import threading
from datetime import datetime
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional


class TaskStatus(Enum):
    PENDING = "pending"
    CLAIMED = "claimed"
    RUNNING = "running"
    DONE = "done"
    JUDGED = "judged"
    CANCELLED = "cancelled"     # v3.3: 任意态可取消（Multica 模式）


class TaskVerdict(Enum):
    KEEP = "keep"       # 结果有价值，保留
    RETRY = "retry"     # 需要返工
    REJECT = "reject"   # 废弃


# 标准任务类型定义
TASK_TYPES = {
    "design": [
        {"id": "T_DESIGN_REQ", "name": "接收测试需求", "phase": "design", "order": 1,
         "desc": "理解用户自然语言需求，提取关键场景和约束"},
        {"id": "T_DESIGN_ASSERTIONS", "name": "推断断言与验收标准", "phase": "design", "order": 2,
         "desc": "根据需求+模式库自动推断断言组合和验收标准文案"},
        {"id": "T_DESIGN_SAVE", "name": "保存测试用例", "phase": "design", "order": 3,
         "desc": "将生成的测试用例保存为 JSON + Wiki markdown"},
    ],
    "execute": [
        {"id": "T_CONNECT_AGENT", "name": "连接目标Agent", "phase": "execute", "order": 4,
         "desc": "建立与目标 Agent 的连接（demo/http/cli/mcp）"},
        {"id": "T_RUN_TESTS", "name": "运行回归测试", "phase": "execute", "order": 5,
         "desc": "对目标 Agent 执行全部测试用例"},
        {"id": "T_COLLECT_COVERAGE", "name": "收集覆盖率数据", "phase": "execute", "order": 6,
         "desc": "汇总 browser/tool/robustness 等覆盖率维度"},
    ],
    "judge": [
        {"id": "T_ASSERTION_CHECK", "name": "第一层断言检查", "phase": "judge", "order": 7,
         "desc": "确定性断言：工具触发/步骤数/工作流完成"},
        {"id": "T_HOOK_INTERCEPT", "name": "Hook 实时拦截", "phase": "judge", "order": 8,
         "desc": "运行时 Hook：步骤失败/工具缺失/安全违规"},
        {"id": "T_LLM_JUDGE", "name": "第二层 LLM 裁判", "phase": "judge", "order": 9,
         "desc": "本地 Ollama 35B 根据验收标准量化打分"},
        {"id": "T_SCORECARD", "name": "Scorecard 门禁判定", "phase": "judge", "order": 10,
         "desc": "聚合断言+Hook+裁判+覆盖率 → PASS/REJECTED"},
    ],
    "consolidate": [
        {"id": "T_SAVE_RESULTS", "name": "保存验证结果", "phase": "consolidate", "order": 11,
         "desc": "写入 Wiki 历史 + evidence.db"},
        {"id": "T_UPDATE_PATTERNS", "name": "更新模式库", "phase": "consolidate", "order": 12,
         "desc": "从新用例中提取设计模式"},
        {"id": "T_EXTRACT_TEMPLATE", "name": "提取设计模板", "phase": "consolidate", "order": 13,
         "desc": "将成功用例固化为可复用的设计模板"},
        {"id": "T_ARCHIVE_EVIDENCE", "name": "证据账本归档", "phase": "consolidate", "order": 14,
         "desc": "SQLite 事件归档 + 覆盖率趋势更新"},
    ],
}

ALL_TASKS = []
for phase_tasks in TASK_TYPES.values():
    ALL_TASKS.extend(phase_tasks)


@dataclass
class Task:
    """单个任务实例。"""
    task_type_id: str
    phase: str
    order: int
    name: str
    description: str = ""
    status: TaskStatus = TaskStatus.PENDING
    assignee: str = ""             # 指定的执行 Agent
    judge_model: str = "ollama:qwen3.6-35b-uncensored:IQ2_M"
    created: str = ""
    claimed_at: str = ""
    done_at: str = ""
    judged_at: str = ""
    verdict: Optional[TaskVerdict] = None
    score: Optional[float] = None
    judge_reason: str = ""
    output: Dict[str, Any] = field(default_factory=dict)
    extra: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict:
        return {
            "task_type_id": self.task_type_id, "phase": self.phase,
            "order": self.order, "name": self.name, "description": self.description,
            "status": self.status.value, "assignee": self.assignee,
            "judge_model": self.judge_model,
            "created": self.created, "claimed_at": self.claimed_at,
            "done_at": self.done_at, "judged_at": self.judged_at,
            "verdict": self.verdict.value if self.verdict else None,
            "score": self.score, "judge_reason": self.judge_reason,
            "output": self.output, "extra": self.extra,
        }

    @classmethod
    def from_type(cls, task_type: Dict, assignee: str = "") -> "Task":
        return cls(
            task_type_id=task_type["id"], phase=task_type["phase"],
            order=task_type["order"], name=task_type["name"],
            description=task_type["desc"], assignee=assignee,
            created=datetime.now().isoformat(),
        )

    def to_markdown(self) -> str:
        """生成 Wiki 兼容的 markdown（YAML frontmatter）。"""
        v = self.verdict.value if self.verdict else ""
        fm = f"""---
task_type_id: "{self.task_type_id}"
phase: "{self.phase}"
order: {self.order}
status: "{self.status.value}"
assignee: "{self.assignee}"
judge_model: "{self.judge_model}"
created: "{self.created}"
done_at: "{self.done_at or ''}"
judged_at: "{self.judged_at or ''}"
verdict: "{v}"
score: {self.score or ''}
judge_reason: "{self.judge_reason}"
tags: [task, {self.phase}]
---
"""
        md = fm + f"# {self.task_type_id} — {self.name}\n\n"
        md += f"## 描述\n{self.description}\n\n"
        md += f"## 状态\n- 当前: **{self.status.value}**\n"
        if self.assignee:
            md += f"- 执行: {self.assignee}\n"
        if self.verdict:
            md += f"- 评判: {self.verdict.value.upper()} (score={self.score})\n"
            md += f"- 理由: {self.judge_reason}\n"
        if self.output:
            md += f"\n## 输出\n```json\n{json.dumps(self.output, ensure_ascii=False, indent=2)}\n```\n"
        return md


class TaskPipeline:
    """任务流水线——管理一批任务的生命周期。"""

    def __init__(self, wiki_dir: str, judge_model: str = None):
        self.wiki_dir = wiki_dir
        self.tasks_dir = os.path.join(wiki_dir, "tasks")
        self.judge_model = judge_model or "ollama:qwen3.6-35b-uncensored:IQ2_M"
        self.tasks: Dict[str, Task] = {}
        self._lock = threading.Lock()
        os.makedirs(self.tasks_dir, exist_ok=True)

    def create_pipeline(self, assignee: str = "Trae Work",
                        phases: List[str] = None) -> List[str]:
        """创建一条完整流水线的所有任务。返回任务 ID 列表。"""
        ids = []
        for phase in (phases or list(TASK_TYPES.keys())):
            for tt in TASK_TYPES.get(phase, []):
                task = Task.from_type(tt, assignee)
                task.judge_model = self.judge_model
                with self._lock:
                    self.tasks[task.task_type_id] = task
                self._save_task(task)
                ids.append(task.task_type_id)
        return ids

    def claim(self, task_id: str, assignee: str) -> Optional[Dict]:
        """领取任务。"""
        task = self.tasks.get(task_id)
        if not task or task.status != TaskStatus.PENDING:
            return None
        task.status = TaskStatus.CLAIMED
        task.assignee = assignee
        task.claimed_at = datetime.now().isoformat()
        self._save_task(task)
        return task.to_dict()

    def start(self, task_id: str) -> Optional[Dict]:
        """开始执行。"""
        task = self.tasks.get(task_id)
        if not task or task.status != TaskStatus.CLAIMED:
            return None
        task.status = TaskStatus.RUNNING
        self._save_task(task)
        return task.to_dict()

    def complete(self, task_id: str, output: Dict = None) -> Optional[Dict]:
        """完成任务。"""
        task = self.tasks.get(task_id)
        if not task or task.status != TaskStatus.RUNNING:
            return None
        task.status = TaskStatus.DONE
        task.done_at = datetime.now().isoformat()
        if output:
            task.output = output
        self._save_task(task)
        return task.to_dict()

    def judge(self, task_id: str, score: float, verdict: TaskVerdict,
              reason: str = "") -> Optional[Dict]:
        """本地 LLM 评判。"""
        task = self.tasks.get(task_id)
        if not task:
            return None
        task.status = TaskStatus.JUDGED
        task.judged_at = datetime.now().isoformat()
        task.verdict = verdict
        task.score = score
        task.judge_reason = reason
        self._save_task(task)
        return task.to_dict()

    def cancel(self, task_id: str, reason: str = "") -> Optional[Dict]:
        """取消任务——任意状态均可取消（Multica 模式）。"""
        task = self.tasks.get(task_id)
        if not task:
            return None
        task.status = TaskStatus.CANCELLED
        task.judge_reason = f"已取消: {reason}" if reason else "已取消"
        self._save_task(task)
        return task.to_dict()

    def recover_orphaned_tasks(self, timeout_minutes: int = 30) -> List[Dict]:
        """恢复孤儿任务——将长时间卡在 RUNNING/CLAIMED 的任务重置为 PENDING。

        Multica 模式：daemon 重启时调用，防止任务永久僵尸。"""
        recovered = []
        cutoff = datetime.now().isoformat()
        for tid, task in self.tasks.items():
            if task.status in (TaskStatus.RUNNING, TaskStatus.CLAIMED):
                # 检查是否超时
                last_time = task.done_at or task.claimed_at or task.created
                if last_time:
                    try:
                        last_dt = datetime.fromisoformat(last_time)
                        elapsed = (datetime.now() - last_dt).total_seconds() / 60
                        if elapsed > timeout_minutes:
                            task.status = TaskStatus.PENDING
                            task.assignee = ""
                            task.claimed_at = ""
                            task.judge_reason = f"孤儿恢复 (卡在 {task.status.value} {elapsed:.0f} 分钟)"
                            self._save_task(task)
                            recovered.append({"task_id": tid, "was": task.status.value,
                                             "elapsed_minutes": round(elapsed)})
                    except ValueError:
                        pass
        return recovered

    def pending_tasks(self) -> List[Dict]:
        """待领取的任务。"""
        return [t.to_dict() for t in self.tasks.values()
                if t.status == TaskStatus.PENDING]

    def done_unjudged(self) -> List[Dict]:
        """已完成但未评判的任务。"""
        return [t.to_dict() for t in self.tasks.values()
                if t.status == TaskStatus.DONE]

    def summary(self) -> Dict:
        """流水线概览。"""
        counts = {s.value: 0 for s in TaskStatus}
        for t in self.tasks.values():
            counts[t.status.value] += 1
        keeps = sum(1 for t in self.tasks.values() if t.verdict == TaskVerdict.KEEP)
        retries = sum(1 for t in self.tasks.values() if t.verdict == TaskVerdict.RETRY)
        return {
            "total": len(self.tasks),
            "status_counts": counts,
            "kept": keeps, "retries": retries,
            "done_unjudged": len(self.done_unjudged()),
        }

    def _save_task(self, task: Task):
        """保存任务为 Wiki markdown。"""
        path = os.path.join(self.tasks_dir, f"{task.task_type_id}.md")
        with open(path, "w", encoding="utf-8") as f:
            f.write(task.to_markdown())
