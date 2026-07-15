# -*- coding: utf-8 -*-
"""Mock MCP Server——模拟 Marvis MCP Server。

启动：
  python examples/mock_mcp_server.py

框架调用：
  python run.py --agent "mcp:python examples/mock_mcp_server.py"

实现 JSON-RPC 2.0 over stdio + MCP 协议（initialize/tools.list/tools.call）。
"""

import json
import sys
import os


def handle_request(req):
    method = req.get("method", "")
    req_id = req.get("id")

    if method == "initialize":
        return {"jsonrpc": "2.0", "id": req_id, "result": {
            "protocolVersion": "2024-11-05",
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "mock-marvis", "version": "0.1.0"},
        }}
    if method == "notifications/initialized":
        return None  # 通知无响应
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {
            "tools": [
                {"name": "run",
                 "description": "执行任务（Marvis 风格）",
                 "inputSchema": {
                     "type": "object",
                     "properties": {
                         "task": {"type": "string"},
                         "flags": {"type": "object"},
                         "feedback": {"type": "string"},
                     },
                     "required": ["task"]}}
            ]
        }}
    if method == "tools/call":
        params = req.get("params", {})
        args = params.get("arguments", {})
        task = args.get("task", "")
        flags = args.get("flags", {})
        feedback = args.get("feedback", "")

        # 模拟 Marvis 行为
        needs_search = any(k in task for k in ["查", "天气", "搜索", "找", "资料"])
        fragile = any(k in task for k in ["拒绝我", "不可能", "500"])

        tool_calls = []
        if needs_search:
            tool_calls.append("search")
        if flags.get("advanced_search"):
            tool_calls.append("search_multi")

        steps = [{"name": "理解任务", "status": "ok"}]
        if needs_search:
            steps.append({"name": "检索信息", "status": "ok"})
        if flags.get("memory"):
            steps.append({"name": "召回长期记忆", "status": "ok"})

        workflow_finished = not (fragile and not flags.get("retry"))
        steps.append({"name": "生成回答", "status": "ok" if workflow_finished else "failed"})

        # refine 触发
        if feedback and any(k in feedback for k in ["retry", "Hook拦截"]):
            workflow_finished = True
            steps[-1] = {"name": "生成回答", "status": "ok"}

        output = f"[Mock-Marvis] 已处理任务：{task}\n"
        if needs_search:
            output += "通过检索获取了相关信息。"
        if flags.get("memory"):
            output += "已应用历史记忆。"
        output += f"工作流状态：{'完成' if workflow_finished else '失败'}。"

        aci_result = {
            "task": task, "flags": flags,
            "steps": steps, "tool_calls": tool_calls,
            "state_data": [
                {"stage": "understand", "len": len(task)},
                {"stage": "execute", "tools": tool_calls},
            ],
            "workflow_finished": workflow_finished,
            "final_output": output,
            "coverage": {
                "input_understood": 1.0,
                "tool_used": 1.0 if tool_calls else 0.0,
                "answer_delivered": 1.0,
                "robustness": 1.0 if workflow_finished else 0.0,
            },
            "iteration": 0, "refine_note": feedback,
            "browser_trace": {},
        }
        return {"jsonrpc": "2.0", "id": req_id, "result": {
            "content": [{"type": "text", "text": json.dumps(aci_result, ensure_ascii=False)}],
            "isError": False,
        }}
    if method == "ping":
        return {"jsonrpc": "2.0", "id": req_id, "result": {}}
    return {"jsonrpc": "2.0", "id": req_id, "error": {
        "code": -32601, "message": f"Method not found: {method}",
    }}


def main():
    """JSON-RPC 2.0 over stdio 主循环。"""
    if os.environ.get("MCP_DEBUG"):
        print("[mock-mcp] 已启动，等待请求...", file=sys.stderr, flush=True)
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except json.JSONDecodeError:
            continue
        resp = handle_request(req)
        if resp is not None:
            print(json.dumps(resp, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
