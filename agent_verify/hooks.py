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
import hashlib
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

    # ================================================================
    # 声明式门禁评估 —— 吸收 AIproject-team scorecard.json 模式
    # ================================================================

    def evaluate_declarative(self, gate_configs: List[Dict],
                             metrics: Dict = None) -> Dict:
        """按声明式门禁配置评估，返回详细结果。

        吸收 AIproject-team scorecard.json 的 5 种门禁类型:
          metric      — 指标阈值检查
          no_blocked  — 不允许存在阻断项
          node_success — (适配为) 所有断言通过
          gate_pass   — (适配为) 综合门禁通过
          all_success — (适配为) 断言+裁判同时通过

        Args:
            gate_configs: 门禁配置列表 (来自 config/scorecard.json)
            metrics: 额外指标字典 (如 weak_area_count, score_delta 等)

        Returns:
            {"gate": "PASS"|"REJECTED", "gate_results": [...], ...}
        """
        m = metrics or {}
        gate_results = []
        hard_failures = []
        soft_failures = []

        for gc in gate_configs:
            result = {"id": gc["id"], "name": gc["name"],
                      "passed": True, "detail": ""}
            gtype = gc.get("type", "metric")
            severity = gc.get("severity", "hard")

            if gtype == "metric":
                metric_name = gc.get("metric", "")
                threshold = gc.get("threshold", 0)
                operator = gc.get("operator", "gte")  # gte/lte

                if metric_name == "assert_pass_rate":
                    value = self._assert_ratio
                elif metric_name == "supervisor_pass_rate":
                    value = m.get("supervisor_pass_rate", self._supervisor_score / 100)
                elif metric_name == "quality_score":
                    value = self.quality_score
                elif metric_name == "coverage_ratio":
                    value = m.get("coverage_ratio", 0)
                elif metric_name == "weak_area_count":
                    value = m.get("weak_area_count", 0)
                elif metric_name == "score_delta":
                    value = m.get("score_delta", 0)
                else:
                    value = m.get(metric_name, 0)

                if operator == "gte":
                    passed = value >= threshold
                else:
                    passed = value <= threshold

                if not passed:
                    result["passed"] = False
                    result["detail"] = (
                        f"{gc['name']}: {value} (阈值 {operator} {threshold})")

            elif gtype == "no_blocked":
                passed = len(self.hard_fails) == 0
                if not passed:
                    result["passed"] = False
                    result["detail"] = f"存在 {len(self.hard_fails)} 个阻断项"

            elif gtype == "node_success":
                passed = self._assert_ratio >= 1.0
                if not passed:
                    result["passed"] = False
                    result["detail"] = "断言未全部通过"

            elif gtype == "all_success":
                passed = (self._assert_ratio >= 1.0 and
                          self._supervisor_score >= 80)
                if not passed:
                    result["passed"] = False
                    result["detail"] = "断言或裁判未同时通过"

            elif gtype == "gate_pass":
                passed = self.gate() == "PASS"
                if not passed:
                    result["passed"] = False
                    result["detail"] = "综合门禁未通过"

            else:
                result["passed"] = True
                result["detail"] = f"未知门禁类型: {gtype}"

            gate_results.append(result)

            if not result["passed"]:
                if severity == "hard":
                    hard_failures.append(result)
                else:
                    soft_failures.append(result)

        overall = "REJECTED" if hard_failures else "PASS"

        return {
            "gate": overall,
            "gate_results": gate_results,
            "hard_failures": [g["id"] for g in hard_failures],
            "soft_failures": [g["id"] for g in soft_failures],
            "hard_count": len(hard_failures),
            "soft_count": len(soft_failures),
            "all_passed": len(hard_failures) == 0,
        }

    @classmethod
    def from_declarative_config(cls, config_path: str) -> List[Dict]:
        """从声明式配置文件加载门禁规则。"""
        import json
        with open(config_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data.get("gates", [])


# ================================================================
# LoopDetector — 迭代循环检测（参考 Hermes tool_guardrails.py）
# ================================================================

class LoopDetector:
    """纯函数式循环检测器——在迭代闭环中检测无效重复。

    参考 Hermes ToolCallGuardrailController 设计:
      - 无副作用，只返回决策
      - 三个检测维度: 分数停滞 / 输出不变 / 断言重复失败
      - 可配置阈值，默认 warn 后 block
      - 运行时决定如何响应决策

    用法:
      detector = LoopDetector(warn_after=2, block_after=4)
      for i in range(max_iters):
          decision = detector.check_iteration(case_id, i,
              supervisor_score=..., supervisor_verdict=...,
              assert_pass=..., final_output=...)
          if decision["action"] in ("block", "halt"):
              break  # 停止无效迭代
    """

    def __init__(self, warn_after: int = 2, block_after: int = 4,
                 score_delta_threshold: float = 2.0):
        """
        Args:
            warn_after: 连续多少轮无改进后发出警告
            block_after: 连续多少轮无改进后阻断迭代
            score_delta_threshold: 分数变化低于此阈值视为"无改进"
        """
        self.warn_after = warn_after
        self.block_after = block_after
        self.score_delta_threshold = score_delta_threshold
        self.reset()

    def reset(self):
        """重置所有追踪状态（每个新用例调用）。"""
        self._case_id = ""
        self._iteration_count = 0
        self._last_score: float = -1.0
        self._last_verdict: str = ""
        self._last_output_hash: str = ""
        self._no_progress_count: int = 0
        self._stalled_count: int = 0
        self._same_failure_count: int = 0
        self._halt_decision: Optional[Dict] = None

    def check_iteration(self, case_id: str, iteration: int,
                        supervisor_score: float = 0.0,
                        supervisor_verdict: str = "",
                        assert_pass: bool = False,
                        final_output: str = "") -> dict:
        """检查当前迭代是否在无效循环中。返回决策字典。

        Returns:
          {"action": "allow"|"warn"|"block"|"halt",
           "code": str, "message": str, "count": int}
        """
        if case_id != self._case_id:
            self.reset()
            self._case_id = case_id

        self._iteration_count += 1

        # ---- 维度 1: 分数停滞检测 ----
        if self._last_score >= 0:
            delta = abs(supervisor_score - self._last_score)
            if delta < self.score_delta_threshold:
                self._stalled_count += 1
            else:
                self._stalled_count = max(0, self._stalled_count - 1)

        # ---- 维度 2: 输出不变检测 ----
        output_hash = hashlib.sha256(
            (final_output or "").encode("utf-8")).hexdigest()[:12]
        if output_hash == self._last_output_hash and self._last_output_hash:
            self._no_progress_count += 1
        else:
            self._no_progress_count = max(0, self._no_progress_count - 1)

        # ---- 维度 3: 连续相同失败检测 ----
        if supervisor_verdict != "PASS" and (
                supervisor_verdict == self._last_verdict):
            self._same_failure_count += 1
        else:
            self._same_failure_count = max(0, self._same_failure_count - 1)

        # ---- 生成决策 ----
        max_stalled = max(self._stalled_count, self._no_progress_count,
                          self._same_failure_count)

        if max_stalled >= self.block_after:
            decision = {
                "action": "block",
                "code": "loop_stalled",
                "message": (
                    f"迭代 {iteration}: 连续 {max_stalled} 轮无实质改进 "
                    f"(分数停滞={self._stalled_count}, "
                    f"输出不变={self._no_progress_count}, "
                    f"持续失败={self._same_failure_count})。"
                    f"建议: 改变策略而非继续重试。"
                ),
                "count": max_stalled,
            }
            self._halt_decision = decision
        elif max_stalled >= self.warn_after:
            decision = {
                "action": "warn",
                "code": "loop_warning",
                "message": (
                    f"迭代 {iteration}: {max_stalled} 轮无实质改进，"
                    f"可能在无效循环中"
                ),
                "count": max_stalled,
            }
        else:
            decision = {"action": "allow", "code": "ok",
                        "message": "", "count": 0}

        # 更新状态
        self._last_score = supervisor_score
        self._last_verdict = supervisor_verdict
        self._last_output_hash = output_hash

        return decision

    @property
    def halted(self) -> bool:
        return self._halt_decision is not None

    @property
    def halt_reason(self) -> str:
        if self._halt_decision:
            return self._halt_decision.get("message", "")
        return ""


