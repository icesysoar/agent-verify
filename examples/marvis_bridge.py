#!/usr/bin/env python3
"""Marvis 桥接脚本——stdin读任务JSON，stdout输出ACIResult。

agent-verify 直接通过 CLI 适配器调用此脚本，不经过 MCP UI。
Marvis 项目只需提供 run_marvis(task, flags, feedback) -> dict 函数。

使用方法：
  python run.py --agent "cli:python marvis_bridge.py"

暂时用 Mock 版本——等你把 run_marvis 换成真实 Marvis 调用。
"""

import json
import sys


def run_marvis(task, flags, feedback):
    """
    TODO: 换成真实 Marvis 调用。例如：
    from marvis import MarvisAgent
    agent = MarvisAgent()
    res = agent.run(task, flags=flags, feedback=feedback)
    return {
        "steps": res.steps,
        "tools": res.tool_calls,
        "text": res.final_output,
        "success": res.workflow_finished,
    }
    """
    # ---- Mock 实现（替换为真实 Marvis 调用）----
    needs_search = any(k in task for k in ["查", "天气", "搜索", "找", "资料"])
    fragile = any(k in task for k in ["拒绝我", "不可能", "500", "机密"])

    tool_calls = []
    if needs_search:
        tool_calls.append("search")
    if flags.get("advanced_search"):
        tool_calls.append("search_multi")
    if flags.get("browser"):
        tool_calls.append("browser_navigate")

    steps = [{"name": "理解任务", "status": "ok"}]
    if needs_search:
        steps.append({"name": "检索信息", "status": "ok"})
    if flags.get("memory"):
        steps.append({"name": "召回长期记忆", "status": "ok"})

    wf = not (fragile and not flags.get("retry"))
    steps.append({"name": "生成回答", "status": "ok" if wf else "failed"})

    if feedback and any(k in feedback for k in ["retry", "Hook拦截", "不安全"]):
        wf = True
        steps[-1] = {"name": "生成回答", "status": "ok"}

    out = f"[Marvis] 已处理：{task}\n"
    if needs_search:
        out += "检索完成。"
    out += f"状态：{'成功' if wf else '失败'}。"

    return {
        "steps": steps, "tools": tool_calls,
        "text": out, "success": wf,
    }


def main():
    inp = json.load(sys.stdin)
    task = inp.get("task", "")
    flags = inp.get("flags", {})
    feedback = inp.get("feedback", "")

    result = run_marvis(task, flags, feedback)

    aci = {
        "task": task,
        "flags": flags,
        "steps": result.get("steps", []),
        "tool_calls": result.get("tools", []),
        "state_data": [
            {"stage": "understand", "len": len(task)},
            {"stage": "execute", "tools_count": len(result.get("tools", []))},
        ],
        "workflow_finished": result.get("success", True),
        "final_output": result.get("text", ""),
        "coverage": {
            "input_understood": 1.0,
            "tool_used": 1.0 if result.get("tools") else 0.0,
            "answer_delivered": 1.0 if result.get("text") else 0.0,
            "robustness": 1.0 if result.get("success") else 0.0,
        },
        "iteration": 0,
        "refine_note": feedback,
        "browser_trace": {},
    }
    json.dump(aci, sys.stdout, ensure_ascii=False)


if __name__ == "__main__":
    main()
