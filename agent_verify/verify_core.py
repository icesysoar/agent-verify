"""验证核心逻辑——单用例完整执行为一个验证单元。

被 runner.py（单Agent模式）和 pipeline.py（多Agent DAG模式）共享。
避免循环引用。
"""

from .case import TestCase
from .assertion import evaluate
from .supervisor import Verdict
from .hooks import HookAction, Scorecard
from .evidence import EvidenceLedger


def _dummy_verdict() -> Verdict:
    return Verdict(0.0, "FAIL", "无验收标准", source="dummy")


def verify_case(case, flag_state, agent, sup, hook_mgr=None,
                iteration=0, max_iters=0, feedback="", ledger=None):
    """跑一个 (用例, Flag组合) 的完整验证单元，返回 record dict。"""
    iter_history = []
    result = agent.run(case.task, flag_state, feedback)
    result.iteration = iteration

    # Hook 评估
    hook_results = []
    if hook_mgr:
        for step in result.steps:
            hook_results.extend(hook_mgr.evaluate("post_step", step))
        for tool in result.tool_calls:
            hook_results.extend(hook_mgr.evaluate("post_tool", {"tool_name": tool}))
        ctx = result.to_dict()
        hook_results.extend(hook_mgr.evaluate("post_run", ctx))

    ares = evaluate(result, case.assertions)
    apass = all(a.passed for a in ares)
    sv = sup.judge(case.task, result.final_output, case.acceptance.criteria,
                   result.to_dict()) if case.acceptance else _dummy_verdict()

    if ledger:
        for hr in hook_results:
            ledger.record(case.id, "hook", hr.action.value.upper(), hr.hook_name, hr.message)
        for a in ares:
            ledger.record(case.id, "assertion", "PASS" if a.passed else "FAIL", a.type, a.detail)
        if case.acceptance:
            ledger.record(case.id, "supervisor", sv.verdict, sv.source, sv.reason, sv.score)
        ledger.record_coverage(case.id, result.coverage)

    sc = Scorecard()
    sc.add_hook_results(hook_results)
    sc.add_assertions(ares)
    if case.acceptance:
        sc.add_supervisor(sv)
    sc.add_coverage(result.coverage)
    sc._supervisor_score = sv.score if case.acceptance else 100.0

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
    }

    should_refine = (sv.verdict != "PASS" or
                     any(hr.action == HookAction.BLOCK for hr in hook_results))
    if max_iters > 0 and should_refine and case.acceptance:
        for i in range(iteration + 1, iteration + max_iters):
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
            sv2 = sup.judge(case.task, result2.final_output,
                            case.acceptance.criteria, result2.to_dict())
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

    return record
