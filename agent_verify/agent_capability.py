"""Agent 能力自声明与探测 —— P0 修复。

解决外部 Agent 接入后框架不了解其能力的问题。
Agent 通过 agent_probe 声明自己支持什么，框架据此裁剪测试。

能力模型：
  - tools: 支持的工具列表 ["search", "browser_navigate", "calculator", ...]
  - flags: 支持的 Feature Flag ["memory", "retry", "browser", ...]
  - browser: 浏览器能力 "none" | "basic" | "full"
  - scenarios: 擅长的场景 ["general", "web", "api", "code", ...]
  - output_format: ACI 输出格式版本 "1.0"
"""

import json
import os
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Set


@dataclass
class AgentCapability:
    """Agent 能力宣言——Agent 接入后第一时间声明。"""
    agent_spec: str                          # "demo" / "http://..." / "cli:..."
    tools: List[str] = field(default_factory=list)
    flags: List[str] = field(default_factory=list)
    browser: str = "none"                    # "none" | "basic" | "full"
    scenarios: List[str] = field(default_factory=list)
    output_format: str = "1.0"
    max_iterations: int = 5
    timeout_seconds: int = 120
    description: str = ""                    # Agent 自描述

    def to_dict(self) -> Dict:
        return {
            "agent_spec": self.agent_spec,
            "tools": self.tools,
            "flags": self.flags,
            "browser": self.browser,
            "scenarios": self.scenarios,
            "output_format": self.output_format,
            "max_iterations": self.max_iterations,
            "timeout_seconds": self.timeout_seconds,
            "description": self.description,
        }

    @classmethod
    def from_dict(cls, d: Dict) -> "AgentCapability":
        return cls(
            agent_spec=d.get("agent_spec", ""),
            tools=d.get("tools", []),
            flags=d.get("flags", []),
            browser=d.get("browser", "none"),
            scenarios=d.get("scenarios", []),
            output_format=d.get("output_format", "1.0"),
            max_iterations=d.get("max_iterations", 5),
            timeout_seconds=d.get("timeout_seconds", 120),
            description=d.get("description", ""),
        )


class CapabilityRegistry:
    """Agent 能力注册中心——内存 + JSON 持久化。"""

    def __init__(self, data_dir: str = None):
        self.data_dir = data_dir or os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            "output")
        os.makedirs(self.data_dir, exist_ok=True)
        self._path = os.path.join(self.data_dir, "agent_capabilities.json")
        self._caps: Dict[str, AgentCapability] = {}
        self._load()

    def _load(self):
        if os.path.isfile(self._path):
            try:
                with open(self._path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                for d in data:
                    cap = AgentCapability.from_dict(d)
                    self._caps[cap.agent_spec] = cap
            except (json.JSONDecodeError, KeyError):
                pass

    def _save(self):
        data = [c.to_dict() for c in self._caps.values()]
        with open(self._path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)

    def register(self, cap: AgentCapability) -> Dict:
        """注册/更新一个 Agent 的能力。"""
        self._caps[cap.agent_spec] = cap
        self._save()
        return {"registered": True, "agent_spec": cap.agent_spec,
                "capabilities": cap.to_dict()}

    def get(self, agent_spec: str) -> Optional[AgentCapability]:
        return self._caps.get(agent_spec)

    def list_all(self) -> List[Dict]:
        return [c.to_dict() for c in self._caps.values()]

    def compatible_assertions(self, agent_spec: str,
                               scenario: str) -> List[str]:
        """返回该 Agent 在此场景下兼容的断言类型。"""
        cap = self.get(agent_spec)
        if not cap:
            # 无注册信息——返回全量，由 heuristic 决策
            return ["tool_triggered", "min_steps", "min_state_data",
                    "workflow_finished", "coverage"]

        compatible = ["min_steps", "workflow_finished", "min_state_data"]

        # 工具类断言——只包含 Agent 声明的工具
        for tool in cap.tools:
            compatible.append("tool_triggered")

        # 浏览器断言——只在 Agent 声明浏览器能力时开放
        if cap.browser != "none":
            compatible.append("coverage")
        else:
            # 无浏览器时，不生成 browser 相关断言
            pass

        # Flag 能力
        if "retry" in cap.flags:
            pass  # 可针对 retry 场景设计测试

        return compatible

    def compatible_flags(self, agent_spec: str) -> Dict[str, bool]:
        """返回 Agent 支持的 Flag 列表（默认全部关闭）。"""
        cap = self.get(agent_spec)
        if not cap:
            return {"memory": False, "retry": False,
                    "advanced_search": False, "browser": False}
        return {f: False for f in cap.flags}

    def compatible_tools(self, agent_spec: str) -> Set[str]:
        """返回 Agent 支持的工具集合。"""
        cap = self.get(agent_spec)
        if not cap:
            return set()
        return set(cap.tools)

    def has_tool(self, agent_spec: str, tool_name: str) -> bool:
        """检查 Agent 是否支持某个工具。"""
        cap = self.get(agent_spec)
        if not cap:
            return True  # 未知时默认放行
        return tool_name in cap.tools

    def has_scenario(self, agent_spec: str, scenario: str) -> bool:
        """检查 Agent 是否适合某场景。"""
        cap = self.get(agent_spec)
        if not cap:
            return True
        if not cap.scenarios:
            return True  # 未声明场景则全部放行
        return scenario in cap.scenarios


# ================================================================
# 标准能力模板——减少 Agent 声明负担
# ================================================================

STANDARD_CAPABILITIES = {
    "demo": AgentCapability(
        agent_spec="demo",
        tools=["search", "browser_navigate", "browser_snapshot",
               "browser_click", "browser_extract", "browser_console",
               "browser_network"],
        flags=["memory", "retry", "advanced_search", "browser",
               "browser_console_check"],
        browser="full",
        scenarios=["general", "web", "browser", "browser_error", "security"],
        description="内置 DemoAgent——模拟完整 ACI 行为，用于框架自测",
    ),
}


def quick_probe_template(agent_spec: str) -> Dict:
    """生成一个让 Agent 自我声明的引导模板。"""
    return {
        "hint": "请用以下格式声明你的能力，然后调 agent_probe 注册",
        "template": {
            "agent_spec": agent_spec,
            "tools": ["search", "browser_navigate"],
            "flags": ["memory", "retry"],
            "browser": "none",
            "scenarios": ["general"],
            "output_format": "1.0",
            "max_iterations": 5,
            "timeout_seconds": 120,
            "description": "我是 XXX Agent，擅长...",
        },
        "fields_guide": {
            "tools": "你拥有的工具/MCP工具列表",
            "flags": "你支持的 Feature Flag 列表",
            "browser": "none | basic(快照+点击) | full(含console/network)",
            "scenarios": "general | web | browser | browser_error | security | api",
        },
    }
