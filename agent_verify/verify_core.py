"""验证核心逻辑 v3 —— 单用例完整执行为一个验证单元。

v3 新增:
  - Agent 记忆集成: 每次验证后记录到 AgentMemory，形成长期行为画像
v2 新增:
  - 证据时效性: 验证前检查证据状态，stale 时标记并纳入 scorecard
  - record_verification_result: 验证完成后记录完整证据状态
  - 循环检测集成: 可选 LoopDetector 检测无效迭代

被 runner.py（单Agent模式）和 pipeline.py（多Agent DAG模式）共享。
避免循环引用。
"""

from .case import TestCase
from .assertion import evaluate
from .supervisor import Verdict
from .hooks import HookAction, Scorecard, HookManager
from .evidence import EvidenceLedger


def _infer_scenario(case) -> str:
    """从用例推断场景类型。"""
    task = getattr(case, "task", "")
    desc = getattr(case, "description", "")
    t = (task + desc).lower()
    if any(k in t for k in ["browser", "浏览器", "页面", "导航", "网页"]):
        return "web"
    if any(k in t for k in ["错误", "500", "失败", "异常", "拒绝"]):
        return "error_handling"
    if any(k in t for k in ["搜索", "查询", "检索", "资料"]):
        return "search"
    if any(k in t for k in ["仪表", "dashboard", "看板"]):
        return "dashboard"
    return "general"


def _dummy_verdict() -> Verdict:
    return Verdict(0.0, "FAIL", "无验收标准", source="dummy")


def verify_case(case, flag_state, agent=None, sup=None, hook_mgr=None,
                iteration=0, max_iters=0, feedback="", ledger=None,
                loop_detector=None, agent_memory=None, agent_spec="",
                ctx=None):
    """跑一个 (用例, Flag组合) 的完整验证单元，返回 record dict。

    支持两种调用方式：
      1. 直接参数: verify_case(case, fs, agent, sup, ...)
      2. VerificationContext: verify_case(case, fs, ctx=ctx)
    """
    # 从 ctx 提取参数（ctx 优先）
    if ctx is not None:
        agent = agent or ctx.agent
        sup = sup or ctx.supervisor
        hook_mgr = hook_mgr or ctx.hook_mgr
        ledger = ledger or ctx.ledger
        agent_memory = agent_memory or ctx.agent_memory
        agent_spec = agent_spec or ctx.agent_spec
        max_iters = max_iters or ctx.max_iters
        loop_detector = loop_detector or ctx.loop_detector

    # 确保 agent 可用
    if agent is None:
        from .agent_adapter import create_agent
        agent = create_agent("demo")
    if sup is None:
        from .supervisor import HeuristicSupervisor
        sup = HeuristicSupervisor()
    iter_history = []

    # ---- 证据时效性检查 ----
    evidence_stale = False
    if ledger:
        status = ledger.get_evidence_status(case.id)
        evidence_stale = status.status == "stale"
        if evidence_stale:
            ledger.record(case.id, "evidence", "STALE",
                         "evidence_stale_check",
                         f"证据已过期: {status.stale_reason}")

    result = agent.run(case.task, flag_state, feedback)
    result.iteration = iteration

    # Hook 评估
    hook_results = []
    if hook_mgr:
        for step in result.steps:
            hook_results.extend(hook_mgr.evaluate("post_step", step))
        for tool in result.tool_calls:
            hook_results.extend(hook_mgr.evaluate("post_tool", {"tool_name": tool}))
        result_ctx = result.to_dict()
        hook_results.extend(hook_mgr.evaluate("post_run", result_ctx))

    ares = evaluate(result, case.assertions)
    apass = all(a.passed for a in ares)

    # 独立审查协议（吸收 BugHunter "制造者-审查者分离"）
    # Supervisor 只接收 task + final_output + criteria，不接触 Agent 执行细节
    if case.acceptance:
        sv = sup.judge(case.task, result.final_output,
                       case.acceptance.criteria)
    else:
        sv = _dummy_verdict()

    # ---- 记录到证据账本（细粒度事件） ----
    if ledger:
        for hr in hook_results:
            ledger.record(case.id, "hook", hr.action.value.upper(),
                         hr.hook_name, hr.message)
        for a in ares:
            ledger.record(case.id, "assertion",
                         "PASS" if a.passed else "FAIL", a.type, a.detail)
        if case.acceptance:
            ledger.record(case.id, "supervisor", sv.verdict,
                         sv.source, sv.reason, sv.score)
        ledger.record_coverage(case.id, result.coverage)

    sc = Scorecard()
    sc.add_hook_results(hook_results)
    sc.add_assertions(ares)
    if case.acceptance:
        sc.add_supervisor(sv)
    sc.add_coverage(result.coverage)
    sc._supervisor_score = sv.score if case.acceptance else 100.0

    # 证据过期 → HARD_FAIL 阻断门禁（Feynman 指出：不阻断 = 系统可信度崩塌）
    if evidence_stale:
        sc.hard_fails.append(
            f"evidence_stale: 用例 [{case.id}] 已变更，历史证据过期，必须重新验证。"
            f"原因: {status.stale_reason}")
        sc.adl_violations.append("evidence_stale: 用例已变更，历史证据过期")

    record = {
        "case": case, "flag_state": flag_state,
        "assertions": ares, "assert_pass": apass,
        "supervisor": sv, "agent_result": result.to_dict(),
        "iterations": iteration, "iteration_history": iter_history,
        "hook_results": [{"action": hr.action.value, "name": hr.hook_name,
                          "message": hr.message, "suggestion": hr.suggestion}
                         for hr in hook_results],
        "initial_hook_results": [{"action": hr.action.value, "name": hr.hook_name,
                                   "message": hr.message, "suggestion": hr.suggestion}
                                  for hr in hook_results],
        "scorecard": sc.summary(),
        "evidence_stale": evidence_stale,
    }

    # ---- 判断是否需要迭代修正 ----
    should_refine = (sv.verdict != "PASS" or
                     any(hr.action == HookAction.BLOCK for hr in hook_results))

    if max_iters > 0 and should_refine and case.acceptance:
        for i in range(iteration + 1, iteration + max_iters):
            # ---- 循环检测: 检查是否在无效迭代 ----
            if loop_detector:
                loop_decision = loop_detector.check_iteration(
                    case.id, i,
                    supervisor_verdict=sv.verdict,
                    supervisor_score=sv.score,
                    assert_pass=apass,
                    final_output=result.final_output,
                )
                if loop_decision["action"] in ("block", "halt"):
                    record["loop_blocked"] = True
                    record["loop_block_reason"] = loop_decision["message"]
                    if ledger:
                        ledger.record(case.id, "loop_detect", "BLOCK",
                                     "loop_detector",
                                     loop_decision["message"])
                    break

            blocks = [hr for hr in hook_results if hr.action == HookAction.BLOCK]
            warns = [hr for hr in hook_results if hr.action == HookAction.WARN]
            fb_parts = [sv.reason]
            if blocks:
                fb_parts.append("Hook拦截: " + "; ".join(hr.suggestion for hr in blocks[:3]))
            if warns:
                fb_parts.append("Hook警告: " + "; ".join(hr.message for hr in warns[:2]))
            feedback_text = " | ".join(fb_parts)

            result2 = agent.refine(case.task, flag_state, feedback_text, i)
            hook_results2 = []
            if hook_mgr:
                for step in result2.steps:
                    hook_results2.extend(hook_mgr.evaluate("post_step", step))
                for tool in result2.tool_calls:
                    hook_results2.extend(hook_mgr.evaluate("post_tool", {"tool_name": tool}))
                hook_results2.extend(hook_mgr.evaluate("post_run", result2.to_dict()))
            ares2 = evaluate(result2, case.assertions)
            apass2 = all(a.passed for a in ares2)
            # 独立审查：迭代中也不传 Agent 上下文
            sv2 = sup.judge(case.task, result2.final_output,
                            case.acceptance.criteria) if case.acceptance else _dummy_verdict()
            iter_history.append({
                "iteration": i, "assert_pass": apass2,
                "supervisor": sv2, "agent_result": result2.to_dict(),
                "hook_results": [{"action": hr.action.value, "name": hr.hook_name,
                                  "message": hr.message, "suggestion": hr.suggestion}
                                 for hr in hook_results2],
            })
            ares, apass, sv, result, hook_results = ares2, apass2, sv2, result2, hook_results2
            record["assertions"] = ares
            record["assert_pass"] = apass
            record["supervisor"] = sv
            record["agent_result"] = result2.to_dict()
            record["iterations"] = i
            record["hook_results"] = [{"action": hr.action.value, "name": hr.hook_name,
                                       "message": hr.message, "suggestion": hr.suggestion}
                                      for hr in hook_results2]

            if sv2.verdict == "PASS" and not any(
                    hr.action == HookAction.BLOCK for hr in hook_results2):
                break

    # ---- 记录验证完成状态（v2 证据时效性） ----
    if ledger:
        sc_final = Scorecard()
        sc_final.add_hook_results(hook_results)
        sc_final.add_assertions(ares)
        if case.acceptance:
            sc_final.add_supervisor(sv)
        if record.get("loop_blocked"):
            sc_final.soft_fails.append(
                f"loop_blocked: {record.get('loop_block_reason', '')}")
        ledger.record_verification_result(
            case.id, sc_final.summary(), case=case, flag_state=flag_state)

    # ---- 记录到 Agent 记忆（v3） ----
    if agent_memory and agent_spec:
        scenario = _infer_scenario(case)
        assertions_detail = [
            {"type": a.type, "passed": a.passed, "detail": a.detail}
            for a in ares
        ]
        agent_memory.record_result(
            agent_spec, case.id,
            sc.summary() if 'sc' in dir() else {'gate': 'PASS', 'quality_score': 0},
            scenario=scenario,
            flag_state=flag_state,
            assertions_detail=assertions_detail,
        )

    return record
