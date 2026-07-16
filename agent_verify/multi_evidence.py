"""多证据合规门禁 —— 吸收 AIproject-team soara-watcher 四证据模式。

不依赖单一信号，多个维度交叉验证，任一维度不达标 = GATE_FAIL。

四证据维度（参考 soara-watcher 的 status/claimed_by/subtask/journal 模式）:
  1. 断言全部通过 (assert_all_pass)
  2. 工作流正常完成 (workflow_finished) 
  3. 覆盖率达标 (coverage_ratio)
  4. 证据未过期 (evidence_fresh)

所有四维通过 → PASS；任一 FAIL → GATE_FAIL（硬阻断）。

设计原则（来自 soara-watcher）:
  - 纯决策器：只输出 verdict，不修改任何数据
  - 非自评：不信任 Agent 自己的声明，独立核验
  - 原子性：所有维度在同一次检查中评估，不部分通过
"""

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


@dataclass
class EvidenceDimension:
    """单个证据维度。"""
    name: str
    passed: bool
    detail: str
    required: bool = True  # 是否为硬性要求


@dataclass
class MultiEvidenceVerdict:
    """多证据交叉验证结果。"""
    passed: bool
    gate: str                      # PASS / GATE_FAIL
    dimensions: List[EvidenceDimension] = field(default_factory=list)
    failed_required: List[str] = field(default_factory=list)
    failed_optional: List[str] = field(default_factory=list)
    summary: str = ""


class MultiEvidenceGate:
    """多证据门禁 —— 吸收 soara-watcher 四证据合规模式。

    用法:
      gate = MultiEvidenceGate()
      verdict = gate.evaluate(
          assert_all_pass=True,
          workflow_finished=True,
          coverage_ratio=0.85,
          evidence_stale=False,
      )
      if verdict.gate == "GATE_FAIL":
          print(f"FAIL: {verdict.failed_required}")
    """

    # 四证据维度定义（参考 soara-watcher 的四项检查）
    DIMENSIONS = [
        {
            "key": "assert_all_pass",
            "name": "断言全部通过",
            "required": True,
            "fail_message": "存在断言失败，验证不完整",
        },
        {
            "key": "workflow_finished",
            "name": "工作流正常完成",
            "required": True,
            "fail_message": "Agent 工作流未正常结束",
        },
        {
            "key": "coverage_ratio",
            "name": "覆盖率达标",
            "required": True,
            "threshold": 0.5,
            "fail_message": "覆盖率低于 50%，测试覆盖不充分",
        },
        {
            "key": "evidence_fresh",
            "name": "证据未过期",
            "required": True,
            "fail_message": "存在 stale 证据，必须重新验证",
        },
        # 可选维度
        {
            "key": "no_hard_fails",
            "name": "无 Hook 阻断",
            "required": False,
            "fail_message": "存在 HARD_FAIL 的 Hook 拦截",
        },
        {
            "key": "supervisor_pass",
            "name": "裁判通过",
            "required": False,
            "fail_message": "LLM/Heuristic 裁判判定未通过",
        },
    ]

    def evaluate(self, **evidence) -> MultiEvidenceVerdict:
        """评估所有证据维度，返回多证据裁决。

        Args:
            assert_all_pass: 是否所有断言通过
            workflow_finished: Agent 工作流是否正常完成
            coverage_ratio: 覆盖率比例 [0.0-1.0]
            evidence_stale: 是否存在 stale 证据
            no_hard_fails: 是否存在 HARD_FAIL (可选)
            supervisor_pass: 裁判是否通过 (可选)

        Returns:
            MultiEvidenceVerdict
        """
        dimensions = []
        failed_required = []
        failed_optional = []

        for dim_def in self.DIMENSIONS:
            key = dim_def["key"]
            required = dim_def.get("required", True)

            # 获取证据值
            if key == "coverage_ratio":
                value = evidence.get(key, 0)
                threshold = dim_def.get("threshold", 0.5)
                passed = value >= threshold
                detail = f"{value:.0%} (阈值 {threshold:.0%})" if not passed else f"{value:.0%}"
            elif key == "evidence_fresh":
                stale = evidence.get("evidence_stale", False)
                passed = not stale
                detail = "stale" if stale else "fresh"
            else:
                passed = bool(evidence.get(key, False))
                detail = "PASS" if passed else dim_def.get("fail_message", "FAIL")

            dim = EvidenceDimension(
                name=dim_def["name"],
                passed=passed,
                detail=detail,
                required=required,
            )
            dimensions.append(dim)

            if not passed:
                if required:
                    failed_required.append(dim_def["name"])
                else:
                    failed_optional.append(dim_def["name"])

        passed = len(failed_required) == 0
        gate = "PASS" if passed else "GATE_FAIL"

        # 生成摘要
        if passed:
            summary = f"全部 {len(dimensions)} 维证据通过"
        else:
            summary = (f"{len(failed_required)} 维硬性证据未通过: "
                       f"{', '.join(failed_required)}")

        return MultiEvidenceVerdict(
            passed=passed,
            gate=gate,
            dimensions=dimensions,
            failed_required=failed_required,
            failed_optional=failed_optional,
            summary=summary,
        )

    def evaluate_from_record(self, record: Dict) -> MultiEvidenceVerdict:
        """从 verify_core 的 record dict 自动提取证据并评估。"""
        sc = record.get("scorecard", {})
        ar = record.get("agent_result", {})

        return self.evaluate(
            assert_all_pass=record.get("assert_pass", False),
            workflow_finished=ar.get("workflow_finished", True),
            coverage_ratio=self._calc_coverage(ar.get("coverage", {})),
            evidence_stale=record.get("evidence_stale", False),
            no_hard_fails=sc.get("hard_fails", 1) == 0,
            supervisor_pass=record.get("supervisor", None) and
                           getattr(record.get("supervisor"), "verdict", "") == "PASS",
        )

    def _calc_coverage(self, coverage: Dict) -> float:
        if not coverage:
            return 0.0
        return sum(coverage.values()) / len(coverage)

    @classmethod
    def batch_evaluate(cls, records: List[Dict]) -> Dict:
        """批量评估多条记录，返回聚合结果。"""
        gate = cls()
        all_verdicts = []
        failed_cases = []

        for r in records:
            v = gate.evaluate_from_record(r)
            all_verdicts.append(v)
            if v.gate == "GATE_FAIL":
                case_id = r.get("case", None)
                cid = getattr(case_id, "id", "?") if case_id else "?"
                failed_cases.append({
                    "case_id": cid,
                    "failed_dimensions": v.failed_required,
                })

        overall = "PASS" if not failed_cases else "GATE_FAIL"
        return {
            "gate": overall,
            "total": len(records),
            "passed": len(records) - len(failed_cases),
            "failed": len(failed_cases),
            "failed_cases": failed_cases,
            "verdicts": [
                {"gate": v.gate, "failed": v.failed_required}
                for v in all_verdicts
            ],
        }
