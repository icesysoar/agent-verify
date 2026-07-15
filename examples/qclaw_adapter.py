# -*- coding: utf-8 -*-
"""Qclaw Agent 适配器示例——CLI 接入模式。

Qclaw CLI 从 stdin 读 JSON，stdout 输出 ACIResult。
运行：
  python run.py --agent cli:"qclaw run --aci-mode"

Qclaw 端需实现：
  1. 从 stdin 读取 {"task":"...","flags":{...},"feedback":"..."}
  2. 执行任务
  3. stdout 输出完整 ACIResult JSON
  4. exit 0

可选 --refine 模式用于迭代修正。
"""

import json
import sys


# ---- Qclaw 端 CLI 模板（甲方复制到 Qclaw 代码中）----

def qclaw_aci_main():
    """Qclaw CLI 的 ACI 入口——agent-verify 框架调用此函数。"""
    inp = json.load(sys.stdin)
    task = inp.get("task", "")
    flags = inp.get("flags", {})
    feedback = inp.get("feedback", "")

    # 调用 Qclaw 的实际执行逻辑
    result = {
        "task": task,
        "flags": flags,
        "steps": [
            {"name": "理解任务", "status": "ok"},
            {"name": "法律检索", "status": "ok"},
            {"name": "法条分析", "status": "ok"},
            {"name": "结论生成", "status": "ok"},
        ],
        "tool_calls": ["legal_search", "statute_query"],
        "state_data": [
            {"stage": "understand", "jurisdiction": "CN"},
            {"stage": "search", "statutes_found": 5},
            {"stage": "analysis", "precedents": 3},
        ],
        "workflow_finished": True,
        "final_output": f"已处理法律查询：{task}。依据相关法条分析如下...",
        "coverage": {
            "input_understood": 1.0,
            "tool_used": 1.0,
            "answer_delivered": 1.0,
            "robustness": 1.0,
            "citation_accuracy": 0.95,
        },
        "iteration": 0,
        "refine_note": "",
        "browser_trace": {},
    }

    if "refine" in sys.argv or feedback:
        result["iteration"] = int(inp.get("iteration", 0))

    json.dump(result, sys.stdout, ensure_ascii=False)


# 测试：直接运行此文件，模拟 CLI 调用
if __name__ == "__main__":
    test_input = {
        "task": "查合同法第52条关于合同无效的规定",
        "flags": {"memory": True, "retry": False},
        "feedback": "",
    }
    print("=== Test Input ===")
    print(json.dumps(test_input, ensure_ascii=False, indent=2))
    print("\n=== Simulated ACI Output ===")
    qclaw_aci_main()
