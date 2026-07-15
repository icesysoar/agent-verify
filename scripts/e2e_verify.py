#!/usr/bin/env python3
"""agent-verify 全流程 E2E 自动化测试——每次修改后跑一遍。
积累 evidence.db + audit.log + flow_templates 经验数据。
"""

import sys, os, json, time
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from agent_verify_mcp_server import *

def report(label, step, status, detail):
    print(f"  {step:20s} -> {status}  ({detail})")

print("=" * 60)
print(" agent-verify v3.4 全流程 E2E 测试")
print(" 时间:", time.strftime("%Y-%m-%d %H:%M:%S"))
print("=" * 60)

# =========== TAG ===========
AGENT = "http://e2e-agent:9000"

# Step 1: flow_status (new Agent)
print("\n--- Step 1: flow_status (全新 Agent) ---")
fs = tool_flow_status({"agent_spec": AGENT})
report("1", "flow_status", fs["progress"], fs["next_step"])

# Step 2: get_aci_spec
print("\n--- Step 2: get_aci_spec ---")
spec = tool_get_aci_spec({})
report("2", "get_aci_spec", "OK", f"{len(spec['sections'])} sections")

# Step 3: agent_probe register
print("\n--- Step 3: agent_probe register ---")
r = tool_agent_probe({
    "action": "register",
    "agent_spec": AGENT,
    "tools": ["search", "browser_navigate", "browser_snapshot", "browser_click"],
    "flags": ["memory", "retry", "browser"],
    "browser": "full",
    "scenarios": ["general", "web", "search", "security"],
    "description": "E2E测试Agent v3.4"
})
report("3", "agent_probe", r.get("registered"), "registered")

# Step 4: flow_status mid
print("\n--- Step 4: flow_status (已注册) ---")
fs2 = tool_flow_status({"agent_spec": AGENT})
report("4", "flow_status", fs2["progress"], fs2["next_step"])

# Step 5: design_and_verify (2 scenarios)
print("\n--- Step 5: design_and_verify (2场景) ---")
d1 = tool_design_and_verify({
    "requirement": "搜索北京天气并返回详细结果", "agent": AGENT,
    "scenario": "search", "run_now": False
})
d2 = tool_design_and_verify({
    "requirement": "打开浏览器导航到天气页面并截图", "agent": AGENT,
    "scenario": "web", "run_now": False
})
report("5", "design_and_verify", "OK",
       f"{d1['case_id']}+{d2['case_id']} ({d1['assertions_count']}+{d2['assertions_count']} assertions)")

# Step 6: validate_aci_result
print("\n--- Step 6: validate_aci_result ---")
v = tool_validate_aci_result({"aci_result": {
    "task": "test", "steps": [{"name": "理解任务", "status": "ok"}, {"name": "执行", "status": "ok"}],
    "tool_calls": ["search"], "workflow_finished": True,
    "final_output": "天气查询完成，结果包含温度信息",
    "coverage": {"input_understood": 1.0, "tool_used": 1.0, "answer_delivered": 1.0}
}})
report("6", "validate_aci", v["verdict"], v["score"])

# Step 7: verify_agent
print("\n--- Step 7: verify_agent ---")
r2 = tool_verify_agent({"agent": AGENT, "max_iterations": 1})
report("7", "verify_agent", r2["gate"],
       f"{r2['passed']}/{r2['total']} PASS, expert={r2['expert_panel_used']}, diag={'yes' if r2.get('diagnosis') else 'no'}")
print(f"  test_files: {r2['test_files_used']}")
print(f"  diagnosis: {(r2.get('diagnosis') or 'none')[:80]}")

# Step 8: get_scorecard
print("\n--- Step 8: get_scorecard ---")
sc = tool_get_scorecard({})
report("8", "get_scorecard", sc["status"], sc.get("scorecard", {}).get("gate", "?"))
for line in sc.get("human_readable", "").split("\n")[:4]:
    print(f"  {line}")

# Step 9: save_flow_template
print("\n--- Step 9: save_flow_template ---")
t = tool_save_flow_template({"agent_spec": AGENT, "template_name": "e2e-agent-v34"})
report("9", "save_template", t.get("saved"), f"{t.get('template_name','?')} ({len(t.get('scenarios',[]))} scenarios)")

# Step 10: flow_status complete
print("\n--- Step 10: flow_status (完成) ---")
fs3 = tool_flow_status({"agent_spec": AGENT})
report("10", "flow_status", fs3["progress"], fs3["next_step"])

# Step 11: verify_from_db
print("\n--- Step 11: verify_from_db ---")
db = tool_verify_from_db({})
report("11", "verify_from_db", db.get("verified"), f"{db['summary'].get('total_events', 0)} events")

# Step 12: match_flow_template
print("\n--- Step 12: match_flow_template ---")
m = tool_match_flow_template({
    "tools": ["search", "browser_navigate"],
    "flags": ["memory", "browser"],
    "browser": "full",
    "scenarios": ["general", "web"]
})
report("12", "match_template", m.get("matched"), m.get("recommendation", "N/A"))

print("\n" + "=" * 60)
print(" E2E 全流程完成")
print(" 工具: 26 | 步骤: 12 | 专家: 3 | 经验积累: evidence.db + audit.log + flow_templates.json")
print("=" * 60)
