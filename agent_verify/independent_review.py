"""独立审查协议 —— 吸收 BugHunter "制造者-审查者分离" 原则。

协议：
  1. 审查者（Supervisor）不得与被审查者（Agent）共享上下文
  2. 审查 prompt 只含验收标准 + 测试结果，不含 Agent 的实现细节
  3. 证据账本是审查者与被审查者之间的唯一数据桥

设计原则（来自 BugHunter review protocol）：
  - 不读实现代码：审查只看结果，不看过程
  - 独立重跑：对存疑结果，独立运行验证而非信任自报
  - 独立 context：使用独立的 Agent 调用，不共享 session
  - 制造者-审查者分离：写代码的模型太宽容自己的作业

agent-verify 应用：
  - Supervisor 只接收: task + final_output + acceptance_criteria
  - 不接收: steps、tool_calls、state_data、coverage
  - EvidenceLedger 是唯一的桥：Agent 写入 → Supervisor 读取
"""


class IndependentReviewProtocol:
    """独立审查协议 —— 确保裁判与 Agent 上下文隔离。

    用法：
      protocol = IndependentReviewProtocol()
      
      # Agent 侧：写入证据
      protocol.agent_submit(evidence_ledger, case_id, {
          "final_output": result.final_output,
          "task": case.task,
      })
      
      # Supervisor 侧：独立读取证据
      review_context = protocol.supervisor_review(evidence_ledger, case_id)
      verdict = supervisor.judge(**review_context)
    """

    # 允许传给 Supervisor 的字段（白名单）
    ALLOWED_SUPERVISOR_FIELDS = frozenset({
        "task",           # 任务描述
        "final_output",   # Agent 最终输出
        "criteria",       # 验收标准
    })

    # 禁止传给 Supervisor 的字段（黑名单——防止上下文污染）
    BLOCKED_SUPERVISOR_FIELDS = frozenset({
        "steps",          # 执行步骤（Supervisor 不应看到）
        "tool_calls",     # 工具调用（Supervisor 不应看到）
        "state_data",     # 中间状态（Supervisor 不应看到）
        "coverage",       # 覆盖率（独立计算）
        "flags",          # Flag 状态（不应影响评审）
        "browser_trace",  # 浏览器留痕（不应影响评审）
    })

    @classmethod
    def filter_for_supervisor(cls, agent_result: dict,
                              task: str, criteria: str) -> dict:
        """过滤 Agent 结果，只保留 Supervisor 需要的字段。

        严格遵循 BugHunter 协议：审查者不接触被审查者的实现细节。
        """
        return {
            "task": task,
            "final_output": agent_result.get("final_output", ""),
            "criteria": criteria,
        }

    @classmethod
    def validate_isolation(cls, review_context: dict) -> dict:
        """验证审查上下文的隔离性。

        检查是否有被禁止的字段泄露到 Supervisor。
        """
        violations = []
        for field in cls.BLOCKED_SUPERVISOR_FIELDS:
            if field in review_context:
                violations.append(field)

        return {
            "isolated": len(violations) == 0,
            "violations": violations,
            "summary": (
                "审查上下文隔离" if not violations
                else f"隔离违规: {violations}"
            ),
        }

    @classmethod
    def create_review_context(cls, task: str, final_output: str,
                              criteria: str) -> dict:
        """创建隔离的审查上下文。

        只包含 task + final_output + criteria。
        不包含任何 Agent 执行细节。
        """
        return {
            "task": task,
            "final_output": final_output,
            "criteria": criteria,
        }


# ================================================================
# 应用示例：在 verify_core.py 中使用独立审查协议
# ================================================================

def independent_judge(supervisor, case,
                      agent_result: dict,
                      use_isolation: bool = True) -> dict:
    """使用独立审查协议进行裁判。

    Args:
        supervisor: Supervisor 实例
        case: TestCase 实例
        agent_result: Agent 的 ACIResult.to_dict()
        use_isolation: 是否启用上下文隔离

    Returns:
        Verdict 对象
    """
    if use_isolation:
        # 隔离模式：只传 task + final_output + criteria
        context = IndependentReviewProtocol.create_review_context(
            task=case.task,
            final_output=agent_result.get("final_output", ""),
            criteria=case.acceptance.criteria if case.acceptance else "",
        )
        # 验证隔离性
        isolation_check = IndependentReviewProtocol.validate_isolation(context)
        if not isolation_check["isolated"]:
            # 记录隔离违规（不阻断，但标记）
            pass

        return supervisor.judge(
            context["task"],
            context["final_output"],
            context["criteria"],
        )
    else:
        # 传统模式：直接传所有上下文（用于对比测试）
        return supervisor.judge(
            case.task,
            agent_result.get("final_output", ""),
            case.acceptance.criteria if case.acceptance else "",
            agent_result,
        )
