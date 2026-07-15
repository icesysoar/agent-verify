# -*- coding: utf-8 -*-
"""Marvis Agent 适配器示例——HTTP 接入模式。

假设 Marvis 在 localhost:9000 暴露了 ACI 端点。
直接运行测试：
  python run.py --agent http://localhost:9000
"""

# Marvis 不需要额外代码——直接用 HttpAgent
# 启动 Marvis 时确保有 /run 和 /refine 端点：

# Marvis 端示例（FastAPI）：
# @app.post("/run")
# async def run(req: ACIRequest):
#     result = marvis_agent.execute(req.task, req.flags, req.feedback)
#     return ACIResponse(
#         task=req.task, flags=req.flags,
#         steps=result.steps, tool_calls=result.tool_calls,
#         state_data=result.state_data,
#         workflow_finished=result.success,
#         final_output=result.text,
#         coverage=marvis.get_coverage(result),
#     )
#
# 然后运行：
#   python run.py --agent http://localhost:9000 --supervisor llm
"""

print("Marvis agent requires a running HTTP endpoint.")
print("Start marvis with ACI endpoint, then run:")
print("  python run.py --agent http://localhost:9000")
