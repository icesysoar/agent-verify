"""Agent ACI 接入标准——外部 Agent 插拔接口。

三类适配器：
  PythonAdapter  — 同进程：实现 BaseAgent 抽象类
  HttpAdapter    — 跨进程 REST：框架调 Agent HTTP 端点
  CLIAdapter     — 子进程：框架调 Agent CLI，stdin/stdout JSON

AgentResult 契约（JSON Schema）：
  {
    "task": str,               // 原始任务
    "flags": {str: bool},      // Feature Flag 状态
    "steps": [{name, status}], // 执行步骤
    "tool_calls": [str],       // 调用的工具列表
    "state_data": [{...}],     // 中间状态
    "workflow_finished": bool, // 是否正常完成
    "final_output": str,       // 最终输出
    "coverage": {str: float},  // 覆盖率维度
    "iteration": int,          // 迭代轮次（可选）
    "refine_note": str,        // 修正说明（可选）
    "browser_trace": {...}     // 浏览器交互留痕（可选）
  }

用法：
  python run.py --agent http://localhost:9000          # HTTP Agent
  python run.py --agent cli:"marvis --json"            # CLI Agent
  python run.py --agent adapter:my_agent_module.MyAgent # Python Adapter
"""

import json
import os
import subprocess
import urllib.request
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from .error_classifier import classify_agent_error, ClassifiedAgentError

# ================================================================
# MCP 工具效果分类 —— 参考 Hermes tool_result_classification.py
# ================================================================

# 无副作用工具（只读操作）
_NO_EFFECT_TOOL_NAMES = frozenset({
    "get_aci_spec", "agent_probe", "agent_info", "validate_aci_result",
    "verify_agent", "verify_pipeline", "get_scorecard",
    "pattern_library", "match_flow_template",
    "expert_panel", "expert_consensus",
    "task_list", "list_test_cases",
    "flow_status", "self_test",
    "verify_from_db", "verify_browser_action", "classify_bug",
    "design_and_verify",
})

# 有副作用工具（写操作）
_MUTATING_TOOL_NAMES = frozenset({
    "save_flow_template", "task_create_pipeline",
    "task_claim", "task_complete", "task_judge",
    "task_cancel", "task_recover_orphans",
})

# 未知工具 → 默认安全：假定有副作用（白名单模式）
_TOOL_MAY_HAVE_SIDE_EFFECT_DEFAULT = True


def tool_has_side_effect(tool_name: str) -> bool:
    """判断 MCP 工具是否有副作用。

    参考 Hermes tool_may_have_side_effect() 的白名单+默认安全模式。
    未知工具默认假定有副作用。
    """
    if tool_name in _NO_EFFECT_TOOL_NAMES:
        return False
    if tool_name in _MUTATING_TOOL_NAMES:
        return True
    return _TOOL_MAY_HAVE_SIDE_EFFECT_DEFAULT  # 未知 → 安全默认


# ================================================================
# ACI AgentResult 标准契约
# ================================================================

@dataclass
class ACIResult:
    """ACI 标准输出格式——所有接入 Agent 必须返回此结构。

    这是 agent-verify 框架与外部的合约。Agent 只管输出这个结构，
    框架负责断言、裁判、Hook、迭代等一切验证逻辑。
    """
    task: str
    flags: Dict[str, bool] = field(default_factory=dict)
    steps: List[Dict[str, str]] = field(default_factory=list)
    tool_calls: List[str] = field(default_factory=list)
    state_data: List[Dict[str, Any]] = field(default_factory=list)
    workflow_finished: bool = True
    final_output: str = ""
    coverage: Dict[str, float] = field(default_factory=dict)
    iteration: int = 0
    refine_note: str = ""
    browser_trace: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "task": self.task, "flags": self.flags,
            "steps": self.steps, "tool_calls": self.tool_calls,
            "state_data": self.state_data, "workflow_finished": self.workflow_finished,
            "final_output": self.final_output, "coverage": self.coverage,
            "iteration": self.iteration, "refine_note": self.refine_note,
            "browser_trace": self.browser_trace,
        }

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "ACIResult":
        return cls(
            task=d.get("task", ""),
            flags=d.get("flags", {}),
            steps=d.get("steps", []),
            tool_calls=d.get("tool_calls", []),
            state_data=d.get("state_data", []),
            workflow_finished=d.get("workflow_finished", True),
            final_output=d.get("final_output", ""),
            coverage=d.get("coverage", {}),
            iteration=d.get("iteration", 0),
            refine_note=d.get("refine_note", ""),
            browser_trace=d.get("browser_trace", {}),
        )


# ================================================================
# BaseAgent — 所有模式继承此接口
# ================================================================

class BaseAgent(ABC):
    """Agent ACI 抽象基类。

    外部 Agent 只需实现 run()，框架自动处理断言/裁判/Hook/迭代。
    """

    def run(self, task: str, flags: Dict[str, bool],
            feedback: str = "") -> ACIResult:
        """执行任务，返回标准 ACIResult。"""
        return self._run_impl(task, flags, feedback)

    @abstractmethod
    def _run_impl(self, task, flags, feedback) -> ACIResult:
        ...

    def refine(self, task: str, flags: Dict[str, bool],
               feedback: str, iteration: int) -> ACIResult:
        """迭代修正：反馈驱动重新执行。默认等价于 run()，子类可覆盖。"""
        result = self.run(task, flags, feedback)
        result.iteration = iteration
        return result


# ================================================================
# HTTP 适配器 — Agent 暴露 REST 端点，框架跨进程调用
# ================================================================

class HttpAgent(BaseAgent):
    """通过 HTTP 调用外部 Agent。

    Agent 需暴露 POST /run 端点：
      请求: {"task": "...", "flags": {...}, "feedback": "..."}
      响应: ACIResult JSON

    Agent 需暴露 POST /refine 端点（可选，默认复用 /run）

    用法：
      python run.py --agent http://localhost:9000
      python run.py --agent http://marvis:8080/agent
    """

    def __init__(self, base_url: str, timeout: int = 120, headers: Dict = None):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.headers = headers or {"Content-Type": "application/json"}

    def _run_impl(self, task, flags, feedback) -> ACIResult:
        body = json.dumps({
            "task": task,
            "flags": flags,
            "feedback": feedback,
        }).encode("utf-8")
        req = urllib.request.Request(
            f"{self.base_url}/run", data=body, headers=self.headers,
            method="POST")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                data = json.loads(r.read().decode("utf-8"))
            return ACIResult.from_dict(data)
        except Exception as e:
            classified = classify_agent_error(e, self.base_url)
            return self._error_result(task, flags,
                f"[{classified.reason.value}] {classified.message}")

    def refine(self, task, flags, feedback, iteration):
        # 尝试 /refine 端点，失败则复用 /run
        try:
            body = json.dumps({
                "task": task, "flags": flags,
                "feedback": feedback, "iteration": iteration,
            }).encode("utf-8")
            req = urllib.request.Request(
                f"{self.base_url}/refine", data=body, headers=self.headers,
                method="POST")
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                data = json.loads(r.read().decode("utf-8"))
            result = ACIResult.from_dict(data)
        except Exception:
            result = self.run(task, flags, feedback)
        result.iteration = iteration
        return result

    def _error_result(self, task, flags, reason):
        return ACIResult(
            task=task, flags=flags,
            steps=[{"name": "HTTP调用", "status": "failed"}],
            workflow_finished=False,
            final_output=f"Agent 调用失败: {reason}",
        )


# ================================================================
# CLI 适配器 — Agent 为命令行工具，框架通过子进程调用
# ================================================================

class CLIAgent(BaseAgent):
    """通过子进程调用外部 Agent CLI。

    Agent CLI 从 stdin 读 JSON 输入，向 stdout 写 ACIResult JSON。

    用法：
      python run.py --agent cli:"marvis --json"
      python run.py --agent cli:"qclaw run --aci-mode"
      python run.py --agent cli:"trae-exec --format=aci"
    """

    def __init__(self, command: str, timeout: int = 300):
        self.command = command
        self.timeout = timeout

    def _run_impl(self, task, flags, feedback) -> ACIResult:
        inp = json.dumps({"task": task, "flags": flags, "feedback": feedback})
        try:
            proc = subprocess.run(
                self.command, input=inp, capture_output=True,
                text=True, timeout=self.timeout, shell=True)
            if proc.returncode != 0:
                return self._error_result(task, flags,
                    f"[non_zero_exit] CLI退出码 {proc.returncode}: {proc.stderr[:200]}")
            data = json.loads(proc.stdout)
            return ACIResult.from_dict(data)
        except subprocess.TimeoutExpired:
            return self._error_result(task, flags, "[timeout] CLI超时")
        except json.JSONDecodeError as e:
            return self._error_result(task, flags,
                f"[invalid_json] CLI输出非JSON: {e}\nstdout:{proc.stdout[:200] if 'proc' in dir() else ''}")

    def refine(self, task, flags, feedback, iteration):
        inp = json.dumps({
            "task": task, "flags": flags,
            "feedback": feedback, "iteration": iteration,
        })
        try:
            proc = subprocess.run(
                f"{self.command} --refine", input=inp, capture_output=True,
                text=True, timeout=self.timeout, shell=True)
            if proc.returncode == 0:
                data = json.loads(proc.stdout)
                result = ACIResult.from_dict(data)
                result.iteration = iteration
                return result
        except Exception:
            pass
        return self.run(task, flags, feedback)

    def _error_result(self, task, flags, reason):
        return ACIResult(
            task=task, flags=flags,
            steps=[{"name": "CLI调用", "status": "failed"}],
            workflow_finished=False,
            final_output=f"Agent CLI 调用失败: {reason}",
        )


# ================================================================
# Python 适配器 — 同进程 import
# ================================================================

class PythonAgent(BaseAgent):
    """通过 Python import 加载外部 Agent 模块。

    用法：
      python run.py --agent adapter:marvis_agent.MarvisAgent
      python run.py --agent adapter:qclaw_adapters.QclawWrapper
    """

    def __init__(self, module_path: str):
        parts = module_path.rsplit(".", 1)
        if len(parts) == 2:
            module_name, class_name = parts
        else:
            module_name, class_name = module_path, "Agent"
        mod = __import__(module_name, fromlist=[class_name])
        self.wrapped = getattr(mod, class_name)()

    def _run_impl(self, task, flags, feedback) -> ACIResult:
        raw = self.wrapped.run(task, flags, feedback)
        # 如果 Agent 已经返回 ACIResult，直接用；否则尝试包装
        if isinstance(raw, ACIResult):
            return raw
        if isinstance(raw, dict):
            return ACIResult.from_dict(raw)
        return ACIResult(
            task=task, flags=flags,
            steps=[{"name": "Agent执行", "status": "ok"}],
            final_output=str(raw),
        )

    def refine(self, task, flags, feedback, iteration):
        if hasattr(self.wrapped, "refine"):
            raw = self.wrapped.refine(task, flags, feedback, iteration)
            if isinstance(raw, ACIResult):
                return raw
            if isinstance(raw, dict):
                return ACIResult.from_dict(raw)
        result = self.run(task, flags, feedback)
        result.iteration = iteration
        return result


# ================================================================
# Agent 工厂——字符串 → Agent 实例
# ================================================================

def create_agent(spec: str) -> BaseAgent:
    """从字符串 spec 创建 Agent 实例。

    spec 格式：
      http://host:port[/path]   → HttpAgent
      cli:"command args"        → CLIAgent
      mcp:"mcp-server command"  → MCPAgent (JSON-RPC over stdio)
      adapter:module.Class      → PythonAgent
      demo                       → DemoAgent (default)

    示例：
      create_agent("http://localhost:9000")
      create_agent("cli:marvis --json")
      create_agent("mcp:npx -y marvis-mcp-server")
      create_agent("adapter:qclaw.QclawAgent")
      create_agent("demo")
    """
    from .demo_agent import DemoAgent

    if spec == "demo" or spec == "default":
        return DemoAgent()

    if spec.startswith("http://") or spec.startswith("https://"):
        return HttpAgent(spec)

    if spec.startswith("cli:"):
        return CLIAgent(spec[4:].strip())

    if spec.startswith("mcp:"):
        from .mcp_adapter import MCPAgent
        return MCPAgent(spec[4:].strip())

    if spec.startswith("adapter:"):
        return PythonAgent(spec[8:].strip())

    # fallback: treat as Python module path
    return PythonAgent(spec)


# ================================================================
# ACI 自校验 —— P1: Agent 在正式跑验证前自测输出格式
# ================================================================

# ACIResult 字段规范定义
ACI_SCHEMA = {
    "task": {"type": str, "required": True},
    "flags": {"type": dict, "required": False, "default": {}},
    "steps": {"type": list, "required": True, "item_schema": {"name": str, "status": str}},
    "tool_calls": {"type": list, "required": True, "item_type": str},
    "state_data": {"type": list, "required": False, "default": []},
    "workflow_finished": {"type": bool, "required": True},
    "final_output": {"type": str, "required": True},
    "coverage": {"type": dict, "required": True},
    "iteration": {"type": int, "required": False, "default": 0},
    "refine_note": {"type": str, "required": False, "default": ""},
    "browser_trace": {"type": dict, "required": False, "default": {}},
}

ACI_COVERAGE_DIMENSIONS = [
    "input_understood", "tool_used", "answer_delivered", "robustness",
    "browser_page_loaded", "browser_interaction", "browser_no_network_error",
    "browser_no_console_error",
]


def validate_aci_result(data: dict) -> dict:
    """校验一个 JSON dict 是否符合 ACIResult 规范。

    Agent 在实现 /run 端点后，先调此函数自测输出格式，
    避免跑 verify_agent 时因格式问题全 FAIL。

    返回：
      {valid: bool, errors: [...], warnings: [...], suggestions: [...], score: int}
      score: 100=完全合规, 80-99=基本合规有警告, <80=有错误
    """
    errors = []
    warnings = []
    suggestions = []
    check_count = 0
    pass_count = 0

    if not isinstance(data, dict):
        return {
            "valid": False, "score": 0,
            "errors": ["输入不是 JSON 对象 (dict)"],
            "warnings": [], "suggestions": ["请确保返回的是 JSON 对象而非数组或字符串"]
        }

    # 检查所有已定义字段
    for field, spec in ACI_SCHEMA.items():
        check_count += 1
        present = field in data
        value = data.get(field)

        if spec["required"] and not present:
            errors.append(f"缺少必填字段: '{field}' ({spec['type'].__name__})")
            continue

        if present and not isinstance(value, spec["type"]):
            errors.append(
                f"字段 '{field}' 类型错误: 期望 {spec['type'].__name__}, "
                f"实际 {type(value).__name__}"
            )
            continue

        pass_count += 1

    # 深度校验 steps
    if "steps" in data and isinstance(data["steps"], list):
        for i, step in enumerate(data["steps"]):
            if not isinstance(step, dict):
                errors.append(f"steps[{i}] 不是 dict")
                continue
            if "name" not in step:
                errors.append(f"steps[{i}] 缺少 'name' 字段")
            if "status" not in step:
                errors.append(f"steps[{i}] 缺少 'status' 字段")
            elif step.get("status") not in ("ok", "failed", "error"):
                warnings.append(f"steps[{i}].status='{step['status']}' 非标准值 (建议 ok/failed)")

    # 深度校验 tool_calls
    if "tool_calls" in data and isinstance(data["tool_calls"], list):
        for i, tc in enumerate(data["tool_calls"]):
            if not isinstance(tc, str):
                errors.append(f"tool_calls[{i}] 不是字符串: {type(tc).__name__}")

    # 深度校验 coverage
    if "coverage" in data and isinstance(data["coverage"], dict):
        cov = data["coverage"]
        for dim in ACI_COVERAGE_DIMENSIONS:
            if dim in cov:
                v = cov[dim]
                if not isinstance(v, (int, float)):
                    errors.append(f"coverage['{dim}'] 不是数值: {type(v).__name__}")
                elif not (0.0 <= v <= 1.0):
                    warnings.append(f"coverage['{dim}']={v} 超出 [0.0, 1.0] 范围")

    # 检查额外字段——不报错，但提示
    extra = [k for k in data if k not in ACI_SCHEMA]
    if extra:
        warnings.append(f"存在未定义的额外字段: {extra}（不会导致失败，但建议保持精简）")

    # 友好建议
    if "workflow_finished" in data and not data["workflow_finished"]:
        suggestions.append(
            "workflow_finished=False 会导致裁判分数降低，请确保只在真正失败时设为 False"
        )
    if "final_output" in data and isinstance(data.get("final_output"), str):
        if len(data["final_output"]) < 10:
            warnings.append("final_output 过短 (<10字符)，可能被视为无意义输出")
    if "steps" in data and isinstance(data.get("steps"), list):
        if len(data["steps"]) == 0:
            warnings.append("steps 为空列表，建议至少包含一个步骤")
        if not all(s.get("status") == "ok" for s in data["steps"] if isinstance(s, dict)):
            suggestions.append("包含非 ok 状态的步骤会导致裁判扣分")

    # 计分
    total_checks = check_count + len(errors)  # 错误也算检查了
    score = max(0, 100 - len(errors) * 15 - len(warnings) * 3)

    return {
        "valid": len(errors) == 0,
        "score": score,
        "checks_passed": pass_count,
        "checks_total": check_count,
        "errors": errors,
        "warnings": warnings,
        "suggestions": suggestions,
        "verdict": "READY" if len(errors) == 0 and len(warnings) == 0
                   else "PASSABLE" if len(errors) == 0
                   else "NEEDS_FIX",
        "next_step": "可以直接跑 verify_agent" if len(errors) == 0
                     else f"请先修复 {len(errors)} 个错误再跑 verify_agent",
    }
