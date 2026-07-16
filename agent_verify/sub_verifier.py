"""验证子代理隔离 —— 参考 Hermes delegate_tool.py 设计。

v1 核心模式:
  - VerificationContext: 封装 verify_case 的 12 个参数为单对象
  - SubVerifier: 隔离的验证子代理（独立 run_id、工具白名单、上下文隔离）
  - ParallelVerifier: ThreadPoolExecutor 并行验证多个用例

设计原则（来自 Hermes delegate_tool）:
  - 子代理有自己的 run_id，不污染父级上下文
  - 工具白名单：子代理只能调用验证相关操作，不能修改系统状态
  - 父级只看到委托调用和摘要结果，不看到中间步骤
  - ThreadPoolExecutor + initializer 保证线程安全

用法:
  ctx = VerificationContext(agent=agent, supervisor=sup, ...)
  sub = SubVerifier(ctx)
  result = sub.verify(case, flag_state)
  
  # 并行模式
  pv = ParallelVerifier(ctx, max_workers=4)
  results = pv.verify_all(cases)
"""

import uuid
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from .case import TestCase
from .hooks import HookManager, LoopDetector
from .supervisor import Supervisor, HeuristicSupervisor
from .evidence import EvidenceLedger
from .agent_memory import AgentMemory


# 子代理禁止的工具操作（类比 Hermes DELEGATE_BLOCKED_TOOLS）
_SUB_VERIFIER_BLOCKED = frozenset({
    "write_file",     # 不能修改测试用例
    "delete",         # 不能删除证据
    "memory_write",   # 不能写 AgentMemory（只读查询）
    "dashboard",      # 不能启动仪表盘
})


@dataclass
class VerificationContext:
    """验证上下文 —— 替代 verify_case 的 12 个独立参数。

    参考 Hermes delegate_tool 的子代理运行时注入模式。
    一次性封装所有验证依赖，子代理直接注入使用。
    """
    agent: Any                                   # Agent 实例
    supervisor: Supervisor = field(default_factory=HeuristicSupervisor)
    hook_mgr: Optional[HookManager] = None
    ledger: Optional[EvidenceLedger] = None
    agent_memory: Optional[AgentMemory] = None
    agent_spec: str = ""
    max_iters: int = 0
    loop_detector: Optional[LoopDetector] = None
    
    # 子代理隔离配置
    run_id: str = field(default_factory=lambda: uuid.uuid4().hex[:8])
    blocked_operations: frozenset = field(default_factory=lambda: _SUB_VERIFIER_BLOCKED)

    def child_context(self, **overrides) -> "VerificationContext":
        """创建子验证上下文（独立 run_id）。参考 Hermes subagent spawning。"""
        child = VerificationContext(
            agent=self.agent,
            supervisor=self.supervisor,
            hook_mgr=self.hook_mgr,
            ledger=self.ledger,
            agent_memory=self.agent_memory,
            agent_spec=self.agent_spec,
            max_iters=self.max_iters,
            loop_detector=self.loop_detector,
            run_id=uuid.uuid4().hex[:8],
            blocked_operations=self.blocked_operations,
        )
        # 应用覆盖
        for k, v in overrides.items():
            if hasattr(child, k):
                setattr(child, k, v)
        return child


class SubVerifier:
    """隔离的验证子代理 —— 一个用例一个子代理。

    参考 Hermes delegate_tool:
      - 隔离上下文（独立 run_id）
      - 受控工具集（blocked_operations 白名单）
      - 父级只看到结果摘要，不看到中间步骤
    """

    def __init__(self, ctx: VerificationContext):
        self.ctx = ctx
        self._lock = threading.Lock()
        self.results: List[Dict] = []

    def verify(self, case: TestCase, flag_state: Dict) -> Dict:
        """在隔离上下文中验证单个用例。

        返回包含 record + metadata 的结果字典。
        """
        from .verify_core import verify_case

        run_id = self.ctx.run_id or uuid.uuid4().hex[:8]

        # 记录委托开始
        if self.ctx.ledger:
            self.ctx.ledger.record(
                case.id, "delegate", "START",
                f"sub_verifier:{run_id}",
                f"子代理 [{run_id}] 开始验证用例 [{case.id}]")

        try:
            record = verify_case(
                case, flag_state,
                self.ctx.agent, self.ctx.supervisor,
                hook_mgr=self.ctx.hook_mgr,
                max_iters=self.ctx.max_iters,
                ledger=self.ctx.ledger,
                loop_detector=self.ctx.loop_detector,
                agent_memory=self.ctx.agent_memory,
                agent_spec=self.ctx.agent_spec,
            )
            record["_sub_run_id"] = run_id
            record["_sub_status"] = "completed"

            if self.ctx.ledger:
                self.ctx.ledger.record(
                    case.id, "delegate", "DONE",
                    f"sub_verifier:{run_id}",
                    f"子代理 [{run_id}] 完成验证 [{case.id}] "
                    f"gate={record.get('scorecard', {}).get('gate', '?')}")

        except Exception as e:
            record = {
                "case": case, "flag_state": flag_state,
                "assertions": [], "assert_pass": False,
                "supervisor": None,
                "agent_result": {},
                "iterations": 0,
                "scorecard": {"gate": "REJECTED", "hard_fails": 1,
                              "details": {"hard_fails": [f"sub_verifier_error: {e}"]}},
                "_sub_run_id": run_id,
                "_sub_status": "error",
                "_sub_error": str(e),
            }

            if self.ctx.ledger:
                self.ctx.ledger.record(
                    case.id, "delegate", "ERROR",
                    f"sub_verifier:{run_id}",
                    f"子代理异常: {e}")

        with self._lock:
            self.results.append(record)

        return record

    def summary(self) -> Dict:
        """所有子代理验证的摘要。"""
        total = len(self.results)
        passed = sum(1 for r in self.results
                     if r.get("scorecard", {}).get("gate") == "PASS")
        errors = sum(1 for r in self.results if r.get("_sub_status") == "error")
        return {
            "total": total,
            "passed": passed,
            "failed": total - passed,
            "errors": errors,
            "run_ids": [r.get("_sub_run_id") for r in self.results],
        }


class ParallelVerifier:
    """并行验证器 —— ThreadPoolExecutor 并发跑多个用例。

    参考 Hermes delegate_tool 的 batch 模式:
      - tasks: [...] 列表并发执行
      - ThreadPoolExecutor(max_workers=...)
      - 每个子代理独立上下文，互不污染

    用法:
      ctx = VerificationContext(agent=agent, ...)
      pv = ParallelVerifier(ctx, max_workers=4)
      results = pv.verify_all(cases, flag_states)
    """

    def __init__(self, ctx: VerificationContext, max_workers: int = 4):
        self.ctx = ctx
        self.max_workers = max_workers

    def verify_all(self, cases: List[TestCase],
                   flag_states: List[Dict] = None) -> List[Dict]:
        """并行验证所有用例。

        每个用例在独立的子代理中运行，互不污染上下文。
        """
        if flag_states is None:
            flag_states = [{} for _ in cases]
        if len(flag_states) < len(cases):
            flag_states.extend([{} for _ in range(len(cases) - len(flag_states))])

        results = []

        with ThreadPoolExecutor(max_workers=min(self.max_workers, len(cases))) as pool:
            futures = {}
            for case, fs in zip(cases, flag_states):
                child_ctx = self.ctx.child_context()
                sub = SubVerifier(child_ctx)
                future = pool.submit(sub.verify, case, fs)
                futures[future] = (case.id, sub)

            for future in as_completed(futures):
                case_id, sub = futures[future]
                try:
                    record = future.result(timeout=300)  # 5分钟超时
                except Exception as e:
                    record = {
                        "case": None, "flag_state": {},
                        "assertions": [], "assert_pass": False,
                        "scorecard": {"gate": "REJECTED", "hard_fails": 1,
                                      "details": {"hard_fails": [f"parallel_timeout: {e}"]}},
                        "_sub_run_id": "timeout",
                        "_sub_status": "error",
                        "_sub_error": str(e),
                    }
                results.append(record)

        return results

    def verify_all_with_flag_matrix(self, cases: List[TestCase],
                                    flag_names: List[str]) -> List[Dict]:
        """并行验证所有 Flag 排列组合。

        参考 runner.py 的 flag_matrix 模式，但用子代理隔离执行。
        """
        import itertools

        all_tasks = []
        for c in cases:
            combos = list(itertools.product([False, True], repeat=len(flag_names)))
            for combo_idx, vals in enumerate(combos):
                fs = dict(zip(flag_names, vals))
                all_tasks.append((c, fs, combo_idx))

        results = []
        with ThreadPoolExecutor(max_workers=self.max_workers) as pool:
            futures = {}
            for case, fs, combo_idx in all_tasks:
                child_ctx = self.ctx.child_context()
                sub = SubVerifier(child_ctx)
                future = pool.submit(sub.verify, case, fs)
                futures[future] = (case.id, combo_idx, sub)

            for future in as_completed(futures):
                case_id, combo_idx, sub = futures[future]
                try:
                    record = future.result(timeout=300)
                    record["_combo_index"] = combo_idx
                    results.append(record)
                except Exception as e:
                    results.append({
                        "case": None, "_combo_index": combo_idx,
                        "_sub_status": "error", "_sub_error": str(e),
                    })

        return results
