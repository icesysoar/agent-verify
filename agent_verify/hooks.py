"""Hook 拦截系统——运行时实时验证引擎。

参考 claude-code hookify 插件：在 Agent 执行的关键节点注入验证逻辑，
支持 5 种事件、3 级动作、regex 条件匹配、规则文件加载。

事件（event）：
  pre_step    — 步骤执行前（传入 step_name）
  post_step   — 步骤执行后（传入 step_name, step_status）
  pre_tool    — 工具调用前（传入 tool_name）
  post_tool   — 工具调用后（传入 tool_name）
  post_run    — Agent 运行完成后（传入完整 AgentResult.to_dict()）

动作（action）：
  ALLOW      — 放行
  WARN       — 警告
  BLOCK      — 阻止，携带修正建议（自动触发 Agent.refine）
  HARD_FAIL  — 发布阻断（Scorecard REJECTED）
  BLIND_SPOT — 覆盖盲区（标记未验证路径）

规则文件格式（JSON）：
[
  {"name":"必用检索", "event":"post_tool", "action":"block",
   "condition_type":"regex", "condition_pattern":"search",
   "message":"必须触发 search 工具", "suggestion":"检查任务是否需要检索"},
  {"name":"步骤不失败", "event":"post_step", "action":"warn",
   "condition_type":"match", "condition_field":"step_status", "condition_value":"failed",
   "message":"步骤执行失败，建议开启 retry"}
]
"""

import json
import re
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional


class HookAction(Enum):
    ALLOW = "allow"
    WARN = "warn"
    BLOCK = "block"
    HARD_FAIL = "hard_fail"      # 发布阻断
    BLIND_SPOT = "blind_spot"    # 覆盖盲区


@dataclass
class HookResult:
    action: HookAction
    hook_name: str = ""
    message: str = ""
    suggestion: str = ""


@dataclass
class HookRule:
    """单条 Hook 规则。"""
    name: str
    event: str            # pre_step | post_step | pre_tool | post_tool | post_run
    action: HookAction
    condition_type: str = "match"  # match | regex | lambda_name
    condition_field: str = ""      # match: field name; regex: field name (if applicable)
    condition_value: Any = None    # match: expected value; regex: pattern string
    condition_pattern: str = ""    # regex: compiled pattern text
    message: str = ""
    suggestion: str = ""

    def evaluate(self, context: Dict[str, Any]) -> HookResult:
        triggered = False
        if self.condition_type == "regex":
            pattern = self.condition_pattern
            if self.condition_field and self.condition_field in context:
                field_val = str(context[self.condition_field])
            else:
                field_val = json.dumps(context, ensure_ascii=False)
            if re.search(pattern, field_val):
                triggered = True
        elif self.condition_type == "absent":
            # 检查某个字段不存在或为空
            val = context.get(self.condition_field)
            if val is None or val == "" or val == []:
                triggered = True
        else:  # match
            actual = context.get(self.condition_field)
            if actual == self.condition_value:
                triggered = True
            elif isinstance(self.condition_value, bool) and not self.condition_value:
                # 匹配 falsy
                if not actual:
                    triggered = True

        if triggered:
            return HookResult(self.action, self.name, self.message, self.suggestion)
        return HookResult(HookAction.ALLOW)


class HookManager:
    """Hook 规则引擎——注册、评估、累积反馈。"""

    def __init__(self):
        self.rules: List[HookRule] = []

    def register(self, rule: HookRule):
        self.rules.append(rule)

    def evaluate(self, event: str, context: Dict[str, Any]) -> List[HookResult]:
        results: List[HookResult] = []
        for rule in self.rules:
            if rule.event == event:
                result = rule.evaluate(context)
                if result.action != HookAction.ALLOW:
                    results.append(result)
        return results

    def has_block(self, event: str, context: Dict[str, Any]) -> bool:
        return any(r.action == HookAction.BLOCK for r in self.evaluate(event, context))

    @classmethod
    def from_file(cls, path: str) -> "HookManager":
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        mgr = cls()
        for item in data:
            mgr.register(HookRule(
                name=item.get("name", "unnamed"),
                event=item.get("event", "post_run"),
                action=HookAction(item.get("action", "warn")),
                condition_type=item.get("condition_type", "match"),
                condition_field=item.get("condition_field", ""),
                condition_value=item.get("condition_value"),
                condition_pattern=item.get("condition_pattern", ""),
                message=item.get("message", ""),
                suggestion=item.get("suggestion", ""),
            ))
        return mgr

    @classmethod
    def from_test_case(cls, test_case) -> "HookManager":
        """从 TestCase 的 assertions + acceptance 自动生成 Hook 规则集。"""
        from .case import TestCase
        mgr = cls()
        for a in test_case.assertions:
            if a.type == "tool_triggered" and a.expected:
                mgr.register(HookRule(
                    name=f"require_{a.tool}",
                    event="post_run",
                    action=HookAction.BLOCK,
                    condition_type="absent",
                    condition_field="tool_calls",
                    message=f"必须触发工具 [{a.tool}]",
                    suggestion=f"检查任务是否需要调用 {a.tool}",
                ))
            elif a.type == "workflow_finished":
                mgr.register(HookRule(
                    name=f"assert_workflow",
                    event="post_run",
                    action=HookAction.BLOCK if not a.expected else HookAction.WARN,
                    condition_type="match",
                    condition_field="workflow_finished",
                    condition_value=not a.expected,  # 只拦截不符预期的情况
                    message=f"工作流{'应' if a.expected else '不应'}正常结束",
                    suggestion="检查 fragilty 逻辑或开启 retry",
                ))
            elif a.type == "min_steps" and a.count:
                mgr.register(HookRule(
                    name=f"min_steps_{a.count}",
                    event="post_run",
                    action=HookAction.WARN,
                    condition_type="regex",
                    condition_field="",
                    condition_pattern=f'"steps"\\s*:\\s*\\[(.{{0,200}})\\]',
                    message=f"步骤数可能不足（要求 >={a.count}）",
                    suggestion="检查执行流程是否完整",
                ))
        return mgr


# 内置通用 Hook 规则集
def default_hooks() -> HookManager:
    """默认 Hook 集：通用安全检查与最佳实践。"""
    mgr = HookManager()
    mgr.register(HookRule(
        name="no_empty_output",
        event="post_run",
        action=HookAction.WARN,
        condition_type="match",
        condition_field="final_output",
        condition_value="",
        message="Agent 输出为空",
        suggestion="检查回答生成逻辑",
    ))
    mgr.register(HookRule(
        name="step_not_failed",
        event="post_step",
        action=HookAction.WARN,
        condition_type="match",
        condition_field="step_status",
        condition_value="failed",
        message="步骤执行失败",
        suggestion="开启 retry 或检查逻辑",
    ))
    mgr.register(HookRule(
        name="workflow_not_hung",
        event="post_run",
        action=HookAction.HARD_FAIL,
        condition_type="match",
        condition_field="workflow_finished",
        condition_value=False,
        message="工作流未正常结束——发布阻断",
        suggestion="开启 retry 或修订执行逻辑",
    ))
    return mgr


# ================================================================
# Scorecard 门禁系统
# ================================================================

class Scorecard:
    """发布质量门禁——聚合所有 Hook 结果，输出 PASS / REJECTED 决策。

    参考 AIproject-team 的 Scorecard 模式：
    - hard_failed → REJECTED（必须修复）
    - soft_failed → WARN（建议修复）
    - blind_spot  → 覆盖盲区（未验证路径）
    - quality_gate / handoff_blockers / source_issue 三类来源
    """

    def __init__(self):
        self.hard_fails: List[str] = []   # 阻断原因
        self.soft_fails: List[str] = []   # 警告原因
        self.blind_spots: List[str] = []  # 未覆盖的路径
        self.adl_violations: List[str] = []  # ADL 防漂移违规
        self.passed: int = 0
        self.total: int = 0
        # 质量三角：assertion + supervisor + stability 三维归一化分 (0-100)
        self.quality_score: float = 0.0
        self._assert_ratio: float = 0.0
        self._supervisor_score: float = 0.0
        self._stability_score: float = 100.0  # 初始满分，每次 violation 扣分

    def add_hook_results(self, results: List[HookResult]):
        for hr in results:
            if hr.action == HookAction.HARD_FAIL:
                self.hard_fails.append(f"{hr.hook_name}: {hr.message}")
            elif hr.action == HookAction.BLOCK:
                self.soft_fails.append(f"BLOCK:{hr.hook_name}: {hr.message}")
            elif hr.action == HookAction.WARN:
                self.soft_fails.append(f"WARN:{hr.hook_name}: {hr.message}")
            elif hr.action == HookAction.BLIND_SPOT:
                self.blind_spots.append(f"{hr.hook_name}: {hr.message}")

    def add_assertions(self, results):
        for a in results:
            self.total += 1
            if a.passed:
                self.passed += 1
            else:
                self.hard_fails.append(f"assertion:{a.type}: {a.detail}")

    def add_supervisor(self, verdict):
        if verdict.verdict == "FAIL":
            self.hard_fails.append(f"supervisor: {verdict.reason}")
        elif verdict.verdict == "PARTIAL":
            self.soft_fails.append(f"supervisor: {verdict.reason}")

    def add_coverage(self, coverage: Dict[str, float], threshold: float = 0.5):
        for dim, val in coverage.items():
            if val < threshold and dim != "tool_used":
                self.blind_spots.append(f"{dim}={val:.0%} (<{threshold:.0%})")

    def compute_quality(self):
        """质量三角：assertion 占比 40% + supervisor 30% + stability 30%。"""
        ar = self.passed / max(self.total, 1)
        self._assert_ratio = ar
        self.quality_score = round(
            100 * (ar * 0.4 + self._supervisor_score / 100 * 0.3 +
                   self._stability_score / 100 * 0.3), 1)

    def gate(self) -> str:
        """门禁判定：PASS 或 REJECTED。"""
        if self.hard_fails:
            return "REJECTED"
        return "PASS"

    def summary(self) -> Dict:
        self.compute_quality()
        return {
            "gate": self.gate(),
            "quality_score": self.quality_score,
            "hard_fails": len(self.hard_fails),
            "soft_fails": len(self.soft_fails),
            "blind_spots": len(self.blind_spots),
            "adl_violations": len(self.adl_violations),
            "assert_pass": f"{self.passed}/{self.total}",
            "details": {
                "hard_fails": self.hard_fails[:5],
                "soft_fails": self.soft_fails[:5],
                "blind_spots": self.blind_spots[:5],
                "adl_violations": self.adl_violations[:3],
                "assert_ratio": round(self._assert_ratio, 2),
                "supervisor_score": self._supervisor_score,
                "stability_score": self._stability_score,
            },
        }

    def __str__(self):
        return (f"Scorecard[{self.gate()}] Q={self.quality_score:.0f} "
                f"H:{len(self.hard_fails)} S:{len(self.soft_fails)} "
                f"B:{len(self.blind_spots)} ADL:{len(self.adl_violations)} "
                f"A:{self.passed}/{self.total}")
