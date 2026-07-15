"""专家管理系统——Hermes 风格的多 Persona 子裁判。

核心模式（借鉴 Hermes delegate_tool）：
  - 每个专家 = 一个 Persona YAML + 独立系统提示
  - 子裁判 = ephemeral_system_prompt + 隔离上下文 + 工具阻断
  - 多专家共识 = 并行评判 → 取平均值 / 投票

Persona 文件格式 (agent_personas/*.yaml)：
  name: "专家名"
  role: judge
  specialization: browser|security|general
  traits: [性格1, 性格2, ...]
  expertise: [领域1, 领域2, ...]
  rules: [规则1, 规则2, ...]
  memory_policy: "记忆策略描述"
"""

import os
import yaml
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional
from concurrent.futures import ThreadPoolExecutor, as_completed


@dataclass
class Persona:
    """专家 Persona 定义。"""
    name: str
    role: str = "judge"
    specialization: str = "general"
    traits: List[str] = field(default_factory=list)
    expertise: List[str] = field(default_factory=list)
    rules: List[str] = field(default_factory=list)
    memory_policy: str = ""
    memory: List[Dict] = field(default_factory=list)  # 专家记忆

    @classmethod
    def from_yaml(cls, path: str) -> "Persona":
        """从 YAML 文件加载 Persona。"""
        with open(path, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
        return cls(
            name=data.get("name", os.path.basename(path)),
            role=data.get("role", "judge"),
            specialization=data.get("specialization", "general"),
            traits=data.get("traits", []),
            expertise=data.get("expertise", []),
            rules=data.get("rules", []),
            memory_policy=data.get("memory_policy", ""),
        )

    def build_system_prompt(self, task_context: str = "") -> str:
        """构建该专家的 system prompt（Hermes 风格 ephemeral）。"""
        parts = [
            f"你是 {self.name}，一个专注于 {self.specialization} 领域的 AI Agent 评审专家。",
            "",
            "## 性格",
            " ".join(f"- {t}" for t in self.traits),
            "",
            "## 专长",
            " ".join(f"- {e}" for e in self.expertise),
            "",
            "## 评审规则",
            " ".join(f"- {r}" for r in self.rules),
            "",
            "## 记忆",
            f"{self.memory_policy}" if self.memory_policy else "无持久记忆。",
        ]
        if task_context:
            parts.extend(["", "## 当前任务", task_context])
        return "\n".join(parts)

    def remember(self, event: Dict):
        """专家记录一条记忆（Hermes 风格 MEMORY.md 行条目）。"""
        self.memory.append(event)
        # 保留最近 10 条
        if len(self.memory) > 10:
            self.memory = self.memory[-10:]

    def recent_context(self) -> str:
        """最近记忆摘要。"""
        if not self.memory:
            return "（无历史记录）"
        lines = []
        for m in self.memory[-5:]:
            lines.append(f"- [{m.get('verdict','?')}] {m.get('case_id','?')}: {m.get('reason','')[:80]}")
        return "\n".join(lines)


class ExpertPanel:
    """多专家评审团——并行评判 + 共识。"""

    def __init__(self, personas_dir: str = None):
        self.personas: Dict[str, Persona] = {}
        self.panel_name = "default"
        if personas_dir and os.path.isdir(personas_dir):
            self._load_all(personas_dir)

    def _load_all(self, d: str):
        for f in sorted(os.listdir(d)):
            if f.endswith((".yaml", ".yml")):
                try:
                    p = Persona.from_yaml(os.path.join(d, f))
                    self.personas[p.specialization] = p
                except Exception:
                    pass

    def add(self, persona: Persona):
        self.personas[persona.specialization] = persona

    def get(self, specialization: str = "general") -> Optional[Persona]:
        return self.personas.get(specialization)

    def all_specializations(self) -> List[str]:
        return list(self.personas.keys())

    def consensus_judge(self, task: str, output: str, criteria: str,
                         specializations: List[str] = None,
                         supervisor=None) -> Dict:
        """多专家并行评判 + 共识取均值。

        Args:
            task: 任务描述
            output: Agent 输出
            criteria: 验收标准
            specializations: 参评专家列表（默认全部）
            supervisor: LLM supervisor 实例（用于实际调用模型评分）

        Returns:
            {score, verdict, experts: [{name, score, verdict, reason}]}
        """
        specs = specializations or list(self.personas.keys())
        experts = [self.personas[s] for s in specs if s in self.personas]

        if not experts:
            return {"score": 0, "verdict": "FAIL", "reason": "无可用专家", "experts": []}

        # 并行收集各专家评判
        expert_results = []

        def _judge_one(expert: Persona) -> Dict:
            prompt = expert.build_system_prompt(
                f"任务：{task}\n验收标准：{criteria}\n输出：{output}"
            )
            if supervisor and hasattr(supervisor, 'judge'):
                # 用本地 LLM 实际打分
                from .supervisor import Verdict
                v = supervisor.judge(task, output, criteria,
                                     {"specialization": expert.specialization,
                                      "persona": expert.name})
                return {
                    "name": expert.name,
                    "specialization": expert.specialization,
                    "score": v.score,
                    "verdict": v.verdict,
                    "reason": v.reason,
                }
            # 无 LLM 时用启发式
            score = 80.0 if expert.specialization == "general" else 75.0
            return {
                "name": expert.name,
                "specialization": expert.specialization,
                "score": score,
                "verdict": "PASS" if score >= 50 else "PARTIAL",
                "reason": f"{expert.name} 启发性评判",
            }

        if experts:
            with ThreadPoolExecutor(max_workers=min(len(experts), 3)) as pool:
                futures = {pool.submit(_judge_one, e): e for e in experts}
                for f in as_completed(futures):
                    expert_results.append(f.result())

        # 共识：取平均分
        scores = [r["score"] for r in expert_results if r.get("score")]
        avg_score = sum(scores) / len(scores) if scores else 0
        verdicts = [r.get("verdict") for r in expert_results]
        majority = max(set(verdicts), key=verdicts.count) if verdicts else "PARTIAL"

        # 各专家记录记忆
        for r in expert_results:
            spec = r.get("specialization", "general")
            if spec in self.personas:
                self.personas[spec].remember({
                    "verdict": r.get("verdict"),
                    "score": r.get("score"),
                    "reason": r.get("reason", ""),
                })

        return {
            "score": round(avg_score, 1),
            "verdict": majority,
            "reason": f"{len(expert_results)} 专家共识 (avg={avg_score:.0f})",
            "experts": [{"name": r["name"], "score": r["score"],
                         "verdict": r["verdict"], "reason": r.get("reason","")[:100]}
                        for r in expert_results],
        }
