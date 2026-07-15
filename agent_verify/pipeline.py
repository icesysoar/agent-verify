"""多 Agent Pipeline DAG 调度引擎。

agent-verify 自带的编排能力——不依赖外部调度器。
流水线 JSON 定义 → 拓扑排序 → 并行执行 → Gate 阻断 → Scorecard 汇总。

流水线 JSON 格式：
{
  "name": "multi-agent-qa-pipeline",
  "stages": [
    {
      "id": "search",
      "agent": "http://localhost:9000",
      "case": {"task": "查天气", "flags": {"retry": true},
               "assertions": [...], "acceptance": {...}},
      "depends_on": [],
      "block_on_fail": true
    },
    {
      "id": "validate",
      "agent": "adapter:qclaw.QclawAgent",
      "case": {"task": "验证检索结果", ...},
      "depends_on": ["search"],
      "inherit": "search.final_output"
    },
    {
      "id": "publish_gate",
      "depends_on": ["validate"],
      "gate": {"require_all_pass": true}
    }
  ]
}
"""

import json
import threading
from collections import deque
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Set

from .case import TestCase
from .flags import FlagManager
from .hooks import HookManager
from .supervisor import Supervisor
from .agent_adapter import create_agent

from .verify_core import verify_case
from .evidence import EvidenceLedger


@dataclass
class StageDef:
    id: str
    agent_spec: str
    case: Optional[TestCase] = None
    depends_on: List[str] = field(default_factory=list)
    block_on_fail: bool = True        # 失败是否阻断下游
    inherit: Optional[str] = None     # "upstream_id.field" 引用上游输出
    gate: Optional[Dict] = None       # {"require_all_pass": true}


@dataclass
class StageResult:
    stage_id: str
    agent_spec: str
    scorecard: Dict[str, Any]
    gate: str              # PASS | REJECTED | SKIPPED
    record: Optional[Dict] = None
    error: Optional[str] = None


class PipelineDAG:
    """多 Agent 流水线 DAG 执行器。"""

    def __init__(self, stages: List[StageDef], flag_mgr: FlagManager,
                 hook_mgr: HookManager, supervisor: Supervisor,
                 ledger: EvidenceLedger, max_iters: int = 2):
        self.stages = {s.id: s for s in stages}
        self.flag_mgr = flag_mgr
        self.hook_mgr = hook_mgr
        self.supervisor = supervisor
        self.ledger = ledger
        self.max_iters = max_iters
        self.results: Dict[str, StageResult] = {}
        self._topo = self._topological_sort()
        self._lock = threading.Lock()

    def _topological_sort(self) -> List[str]:
        indeg = {s.id: len(s.depends_on) for s in self.stages.values()}
        q = deque([k for k, v in indeg.items() if v == 0])
        order = []
        while q:
            nid = q.popleft()
            order.append(nid)
            for sid, s in self.stages.items():
                if nid in s.depends_on:
                    indeg[sid] -= 1
                    if indeg[sid] == 0:
                        q.append(sid)
        if len(order) != len(self.stages):
            raise ValueError(f"DAG含环！已排序:{order} 总:{len(self.stages)}")
        return order

    def _deps_satisfied(self, stage_id: str, completed: Set[str]) -> bool:
        stage = self.stages[stage_id]
        for dep in stage.depends_on:
            if dep not in completed:
                return False
            # 如果上游 block_on_fail 且 stage 被 REJECTED，当前 stage 跳过
            dep_result = self.results.get(dep)
            if dep_result and dep_result.gate == "REJECTED":
                dep_stage = self.stages[dep]
                if dep_stage.block_on_fail:
                    return False
        return True

    def _resolve_inherit(self, stage: StageDef, flag_state: Dict) -> Dict:
        """将上游 Agent 输出注入当前 stage 的 flag 或 task。"""
        if stage.inherit and "." in stage.inherit:
            dep_id, field = stage.inherit.split(".", 1)
            dep_result = self.results.get(dep_id)
            if dep_result and dep_result.record:
                val = dep_result.record.get("agent_result", {}).get(field, "")
                flag_state = dict(flag_state)
                flag_state["_inherited_context"] = val
        return flag_state

    def _execute_stage(self, stage_id: str) -> StageResult:
        stage = self.stages[stage_id]

        # 纯 Gate 节点：聚合上游 scorecard
        if stage.gate or not stage.case:
            return self._execute_gate(stage)

        agent = create_agent(stage.agent_spec)
        case = stage.case
        flag_state = self.flag_mgr.resolve(case.flags_on, case.flags_off)
        flag_state = self._resolve_inherit(stage, flag_state)

        try:
            record = verify_case(
                case, flag_state, agent, self.supervisor,
                hook_mgr=self.hook_mgr, max_iters=self.max_iters,
                ledger=self.ledger)
            sc = record.get("scorecard", {})
            gate = sc.get("gate", "PASS")
            return StageResult(stage_id, stage.agent_spec, sc, gate, record=record)
        except Exception as e:
            return StageResult(stage_id, stage.agent_spec,
                               {"gate": "REJECTED", "hard_fails": 1},
                               "REJECTED", error=str(e))

    def _execute_gate(self, stage: StageDef) -> StageResult:
        """聚合所有上游的 Scorecard。"""
        hf, sf, bs = 0, 0, 0
        for dep in stage.depends_on:
            if dep in self.results:
                sc = self.results[dep].scorecard
                hf += sc.get("hard_fails", 0)
                sf += sc.get("soft_fails", 0)
                bs += sc.get("blind_spots", 0)
        gate = "REJECTED" if hf > 0 else "PASS"
        sc = {"gate": gate, "hard_fails": hf, "soft_fails": sf, "blind_spots": bs}
        return StageResult(stage.id, "gate", sc, gate)

    def run(self, parallel: bool = True) -> Dict[str, StageResult]:
        """执行流水线。并行模式下同级 stage 并发跑。"""
        completed: Set[str] = set()
        remaining = list(self._topo)

        while remaining:
            # 找出所有依赖已满足的stage
            ready = [sid for sid in remaining
                     if self._deps_satisfied(sid, completed)]
            if not ready:
                # 死锁——标记所有剩余为 SKIPPED
                for sid in remaining:
                    self.results[sid] = StageResult(
                        sid, "", {"gate": "SKIPPED"}, "SKIPPED",
                        error="上游阻断")
                    completed.add(sid)
                break

            if parallel and len(ready) > 1:
                with ThreadPoolExecutor(max_workers=len(ready)) as pool:
                    futures = {pool.submit(self._execute_stage, sid): sid
                               for sid in ready}
                    for f in as_completed(futures):
                        sid = futures[f]
                        self.results[sid] = f.result()
                        completed.add(sid)
            else:
                for sid in ready:
                    self.results[sid] = self._execute_stage(sid)
                    completed.add(sid)

            remaining = [sid for sid in remaining if sid not in completed]

        return self.results

    def summary(self) -> Dict:
        stages_out = {}
        for sid, r in self.results.items():
            stages_out[sid] = {
                "gate": r.gate,
                "agent": r.agent_spec,
                "hard_fails": r.scorecard.get("hard_fails", 0),
                "error": r.error,
            }
        overall = "PASS" if all(r.gate == "PASS" for r in self.results.values()) else "REJECTED"
        return {"pipeline_gate": overall, "stages": stages_out}


def load_pipeline(path: str, flag_mgr: FlagManager,
                  hook_mgr: HookManager, supervisor: Supervisor,
                  ledger: EvidenceLedger, max_iters: int = 2) -> PipelineDAG:
    """从 JSON 文件加载流水线定义。"""
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    stages = []
    for s in data.get("stages", []):
        case_data = s.get("case")
        tc = TestCase.from_dict(case_data) if case_data else None
        stages.append(StageDef(
            id=s["id"],
            agent_spec=s.get("agent", "demo"),
            case=tc,
            depends_on=s.get("depends_on", []),
            block_on_fail=s.get("block_on_fail", True),
            inherit=s.get("inherit"),
            gate=s.get("gate"),
        ))
    return PipelineDAG(stages, flag_mgr, hook_mgr, supervisor, ledger, max_iters)
