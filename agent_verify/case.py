from dataclasses import dataclass, field
from typing import Dict, Any, List, Optional


@dataclass
class AssertionSpec:
    """第一层：确定性断言（零成本、100% 可靠）。"""
    type: str
    tool: Optional[str] = None
    expected: Optional[bool] = None
    count: Optional[int] = None
    dimension: Optional[str] = None
    min_ratio: Optional[float] = None


@dataclass
class AcceptanceSpec:
    """第二层：LLM 裁判的验收标准（模糊、无标准答案的软性结果）。"""
    criteria: str
    weight: float = 1.0


@dataclass
class TestCase:
    """回归测试用例。"""
    id: str
    name: str
    description: str
    task: str
    flags_on: List[str] = field(default_factory=list)
    flags_off: List[str] = field(default_factory=list)
    assertions: List[AssertionSpec] = field(default_factory=list)
    acceptance: Optional[AcceptanceSpec] = None

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "TestCase":
        assertions = [AssertionSpec(**a) for a in d.get("assertions", [])]
        acc = d.get("acceptance")
        acceptance = AcceptanceSpec(**acc) if acc else None
        return cls(
            id=d["id"],
            name=d["name"],
            description=d.get("description", ""),
            task=d["task"],
            flags_on=d.get("flags_on", []),
            flags_off=d.get("flags_off", []),
            assertions=assertions,
            acceptance=acceptance,
        )
