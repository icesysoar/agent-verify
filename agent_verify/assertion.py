from dataclasses import dataclass
from typing import List, Any

from .case import AssertionSpec


@dataclass
class AssertionResult:
    type: str
    passed: bool
    detail: str


def evaluate(result: Any, specs: List[AssertionSpec]) -> List[AssertionResult]:
    """第一层裁判：对可量化的硬性指标做确定性校验。"""
    out: List[AssertionResult] = []
    for s in specs:
        if s.type == "tool_triggered":
            triggered = s.tool in result.tool_calls
            passed = triggered == bool(s.expected)
            out.append(AssertionResult(s.type, passed,
                       f"tool={s.tool} triggered={triggered} expected={s.expected}"))
        elif s.type == "min_steps":
            n = len(result.steps)
            passed = n >= int(s.count)
            out.append(AssertionResult(s.type, passed, f"steps={n} required>={s.count}"))
        elif s.type == "min_state_data":
            n = len(result.state_data)
            passed = n >= int(s.count)
            out.append(AssertionResult(s.type, passed, f"state_data={n} required>={s.count}"))
        elif s.type == "workflow_finished":
            passed = bool(result.workflow_finished) == bool(s.expected)
            out.append(AssertionResult(s.type, passed,
                       f"finished={result.workflow_finished} expected={s.expected}"))
        elif s.type == "coverage":
            ratio = float(result.coverage.get(s.dimension, 0.0))
            passed = ratio >= float(s.min_ratio)
            out.append(AssertionResult(s.type, passed,
                       f"{s.dimension}={ratio:.2f} required>={s.min_ratio}"))
        else:
            out.append(AssertionResult(s.type, False, f"unknown assertion type: {s.type}"))
    return out
