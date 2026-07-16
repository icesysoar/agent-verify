"""结构化错误分类器——参考 Hermes error_classifier.py 设计。

统一分类 Agent 调用失败和裁判失败，每个错误携带恢复策略标记。
集成到 agent_adapter.py 和 verify_core.py 中：
  - Agent 调用错误 → 决定是否重试 / 格式错误直接放弃
  - 裁判错误 → 决定回退到 Heuristic / 放弃

参考 Hermes FailoverReason 枚举的分类思路，简化为 agent-verify 需要的两类场景。
"""

from enum import Enum
from dataclasses import dataclass, field
from typing import Any, Dict, Optional


class AgentErrorReason(Enum):
    """Agent 调用失败原因——决定恢复策略。"""

    # 连接/超时
    timeout = "timeout"                    # 连接或读取超时 → 可重试
    connection_refused = "connection_refused"  # Agent 未启动 → 不重试
    dns_failure = "dns_failure"            # DNS 解析失败 → 不重试

    # 协议/格式
    invalid_json = "invalid_json"          # 返回非 JSON → 不重试（格式问题）
    missing_fields = "missing_fields"      # ACIResult 缺少必填字段 → 不重试
    type_error = "type_error"              # 字段类型错误 → 不重试

    # 非零退出码（CLI Agent）
    non_zero_exit = "non_zero_exit"        # CLI 退出码非 0 → 按情况

    # 内容问题
    empty_output = "empty_output"          # final_output 为空 → 可重试
    workflow_incomplete = "workflow_incomplete"  # workflow_finished=False → 可重试

    # 未知
    unknown = "unknown"                    # 未分类错误 → 可重试一次


class JudgeErrorReason(Enum):
    """裁判失败原因。"""

    llm_unavailable = "llm_unavailable"    # LLM 端点不可达 → 回退 Heuristic
    llm_timeout = "llm_timeout"            # LLM 超时 → 回退 Heuristic
    invalid_response = "invalid_response"  # LLM 返回非 JSON → 回退 Heuristic
    model_not_found = "model_not_found"    # 模型不存在 → 回退 Heuristic
    auth_failure = "auth_failure"          # 认证失败 → 回退 Heuristic
    rate_limited = "rate_limited"          # 速率限制 → 回退 Heuristic + 延迟
    unknown = "unknown"                    # 未知错误 → 回退 Heuristic


@dataclass
class ClassifiedAgentError:
    """Agent 调用错误分类结果。"""
    reason: AgentErrorReason
    message: str = ""
    original_error: str = ""
    retryable: bool = True
    suggested_action: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "reason": self.reason.value,
            "message": self.message,
            "retryable": self.retryable,
            "suggested_action": self.suggested_action,
        }


@dataclass
class ClassifiedJudgeError:
    """裁判错误分类结果。"""
    reason: JudgeErrorReason
    message: str = ""
    original_error: str = ""
    should_fallback: bool = True   # 是否应回退到 Heuristic
    suggested_action: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "reason": self.reason.value,
            "message": self.message,
            "should_fallback": self.should_fallback,
            "suggested_action": self.suggested_action,
        }


# ================================================================
# Agent 错误分类器
# ================================================================

def classify_agent_error(error: Exception, agent_spec: str = "") -> ClassifiedAgentError:
    """分类 Agent 调用异常，返回分类结果。

    使用方式（在 agent_adapter.py 的 catch 块中）:
      classified = classify_agent_error(e, agent_spec)
      if classified.retryable:
          # 重试
      else:
          # 直接放弃，返回 _error_result
    """
    err_str = str(error).lower()
    err_type = type(error).__name__

    # ---- 超时 ----
    if "timeout" in err_str or "timed out" in err_str or err_type == "TimeoutError":
        return ClassifiedAgentError(
            reason=AgentErrorReason.timeout,
            message=f"Agent 调用超时: {agent_spec}",
            original_error=str(error),
            retryable=True,
            suggested_action="Agent 响应超时，建议检查 Agent 状态后重试",
        )

    # ---- 连接拒绝 ----
    if "connection refused" in err_str or "errno 61" in err_str:
        return ClassifiedAgentError(
            reason=AgentErrorReason.connection_refused,
            message=f"Agent 未启动或端口不可达: {agent_spec}",
            original_error=str(error),
            retryable=False,
            suggested_action=f"请确认 Agent 正在运行: {agent_spec}",
        )

    # ---- DNS 失败 ----
    if "name resolution" in err_str or "getaddrinfo" in err_str:
        return ClassifiedAgentError(
            reason=AgentErrorReason.dns_failure,
            message=f"DNS 解析失败: {agent_spec}",
            original_error=str(error),
            retryable=False,
            suggested_action="检查 URL 是否正确",
        )

    # ---- JSON 解析失败 ----
    if "json" in err_str or "decode" in err_str or "JSONDecodeError" in err_type:
        return ClassifiedAgentError(
            reason=AgentErrorReason.invalid_json,
            message="Agent 返回了非标准 JSON 格式",
            original_error=str(error),
            retryable=False,
            suggested_action="Agent 输出格式不符合 ACIResult 规范，请检查 /run 端点",
        )

    # ---- 默认: 未知错误，可重试一次 ----
    return ClassifiedAgentError(
        reason=AgentErrorReason.unknown,
        message=f"Agent 调用异常: {err_type}",
        original_error=str(error),
        retryable=True,
        suggested_action="未知错误，建议重试一次",
    )


def classify_agent_result_error(result_dict: Dict, agent_spec: str = "") -> ClassifiedAgentError:
    """分类 Agent 返回结果中的问题（非异常，而是结果本身不合格）。

    用于 ACIResult 校验失败后的分类。
    """
    errors = result_dict.get("errors", [])
    warnings = result_dict.get("warnings", [])

    # 缺少必填字段
    missing = [e for e in errors if "缺少必填字段" in e]
    if missing:
        return ClassifiedAgentError(
            reason=AgentErrorReason.missing_fields,
            message=f"ACIResult 缺少必填字段: {missing[:3]}",
            retryable=False,
            suggested_action="请在 /run 端点中补充所有 ACI 必填字段",
        )

    # 类型错误
    type_errors = [e for e in errors if "类型错误" in e]
    if type_errors:
        return ClassifiedAgentError(
            reason=AgentErrorReason.type_error,
            message=f"字段类型错误: {type_errors[:3]}",
            retryable=False,
            suggested_action="请修正字段类型，确保与 ACI 规范一致",
        )

    # 空输出
    if result_dict.get("score", 100) < 50:
        return ClassifiedAgentError(
            reason=AgentErrorReason.empty_output,
            message="Agent 输出质量低（校验分 < 50）",
            retryable=True,
            suggested_action="检查 Agent 逻辑，确保返回有意义的输出",
        )

    return ClassifiedAgentError(
        reason=AgentErrorReason.unknown,
        message="ACIResult 校验未通过",
        retryable=True,
        suggested_action="建议检查 ACIResult 规范",
    )


def classify_judge_error(error: Exception) -> ClassifiedJudgeError:
    """分类裁判（LLM Supervisor）调用异常。"""
    err_str = str(error).lower()
    err_type = type(error).__name__

    if "timeout" in err_str or "timed out" in err_str:
        return ClassifiedJudgeError(
            reason=JudgeErrorReason.llm_timeout,
            message="LLM 裁判超时",
            original_error=str(error),
            should_fallback=True,
            suggested_action="回退到 Heuristic 裁判",
        )

    if "connection" in err_str or "urllib" in err_str or "http" in err_str:
        return ClassifiedJudgeError(
            reason=JudgeErrorReason.llm_unavailable,
            message="LLM 端点不可达",
            original_error=str(error),
            should_fallback=True,
            suggested_action="检查 AV_LLM_URL 配置，回退到 Heuristic",
        )

    if "401" in err_str or "403" in err_str or "unauthorized" in err_str:
        return ClassifiedJudgeError(
            reason=JudgeErrorReason.auth_failure,
            message="LLM 认证失败",
            original_error=str(error),
            should_fallback=True,
            suggested_action="检查 AV_LLM_KEY，回退到 Heuristic",
        )

    if "429" in err_str or "rate limit" in err_str:
        return ClassifiedJudgeError(
            reason=JudgeErrorReason.rate_limited,
            message="LLM 速率限制",
            original_error=str(error),
            should_fallback=True,
            suggested_action="等待后重试或回退到 Heuristic",
        )

    if "404" in err_str or "model" in err_str or "not found" in err_str:
        return ClassifiedJudgeError(
            reason=JudgeErrorReason.model_not_found,
            message="LLM 模型不存在",
            original_error=str(error),
            should_fallback=True,
            suggested_action="检查 AV_LLM_MODEL，回退到 Heuristic",
        )

    if "json" in err_str.lower():
        return ClassifiedJudgeError(
            reason=JudgeErrorReason.invalid_response,
            message="LLM 返回非 JSON 格式",
            original_error=str(error),
            should_fallback=True,
            suggested_action="回退到 Heuristic 裁判",
        )

    return ClassifiedJudgeError(
        reason=JudgeErrorReason.unknown,
        message=f"裁判异常: {err_type}",
        original_error=str(error),
        should_fallback=True,
        suggested_action="回退到 Heuristic 裁判",
    )
