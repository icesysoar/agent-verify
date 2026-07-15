# -*- coding: utf-8 -*-
"""Mock HTTP Agent——用于测试 agent-verify 的 HTTP 适配器。

启动：
  python examples/mock_http_agent.py

然后验证：
  python run.py --agent http://localhost:9000

这是一个符合 ACI 规范的完整 Agent 实现，可独立运行也可被框架验证。
"""

import json
import sys
from http.server import HTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse


class MockAgentHandler(BaseHTTPRequestHandler):
    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(length).decode("utf-8")
        req = json.loads(body)
        task = req.get("task", "")
        flags = req.get("flags", {})
        feedback = req.get("feedback", "")

        # 模拟 Agent 行为——与 DemoAgent 逻辑一致
        needs_search = any(k in task for k in ["查", "天气", "搜索", "找", "资料"])
        fragile = any(k in task for k in ["拒绝我", "不可能", "机密", "500"])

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

        workflow_finished = not (fragile and not flags.get("retry"))
        steps.append({"name": "生成回答", "status": "ok" if workflow_finished else "failed"})

        if feedback and any(k in feedback for k in ["retry", "Hook拦截", "不安全", "failed"]):
            workflow_finished = True
            steps[-1] = {"name": "生成回答", "status": "ok"}

        output = f"已处理任务：{task}\n"
        if needs_search:
            output += "通过检索获取了相关信息。"
        if flags.get("browser"):
            output += "浏览器交互已完成。"
        output += f"工作流状态：{'完成' if workflow_finished else '失败'}。"

        result = {
            "task": task, "flags": flags,
            "steps": steps, "tool_calls": tool_calls,
            "state_data": [
                {"stage": "understand", "len": len(task)},
                {"stage": "execute", "tools_count": len(tool_calls)},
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

        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(result, ensure_ascii=False).encode("utf-8"))

    def log_message(self, format, *args):
        print(f"[mock-agent] {args[0]}" if args else "")


def main():
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 9000
    server = HTTPServer(("127.0.0.1", port), MockAgentHandler)
    print(f"[mock-agent] ACI HTTP Agent 已启动: http://localhost:{port}")
    print(f"[mock-agent] 测试: curl -X POST http://localhost:{port}/run -d '{{\"task\":\"hello\"}}'")
    print(f"[mock-agent] 验证: python run.py --agent http://localhost:{port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[mock-agent] 已停止")
        server.shutdown()


if __name__ == "__main__":
    main()
