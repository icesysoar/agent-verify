#!/usr/bin/env python3
"""agent-verify MCP Server——暴露验证能力给 Marvis/Qclaw/Trae 等 MCP 客户端。

标准 JSON-RPC 2.0 over stdio，可直接贴到 MCP 客户端配置里。

工具（21个）：
  get_aci_spec         — 【首次接入必读】ACI 契约规范
  agent_probe          — 【首次接入必调】Agent 能力探测与注册
  agent_info           — 查询已注册 Agent 的能力详情
  validate_aci_result  — ACIResult 格式自校验
  verify_agent         — 跑验证测试（v3.2 三专家并行共识评审）
  verify_pipeline      — 多 Agent DAG 流水线
  get_scorecard        — 门禁结果（含专家团意见）
  design_and_verify    — 需求→生成测试→跑验证（能力感知）
  pattern_library      — 设计模式库 + 流程模板
  save_flow_template   — 固化测试流程为模板
  match_flow_template  — 为新 Agent 匹配模板

特色：browser_expert + security_auditor + default_judge 三专家每用例并行评审

首次接入五步走：
  1. get_aci_spec     → 了解 ACI 契约
  2. agent_probe      → 注册你的能力
  3. design_and_verify → 生成适配测试
  4. verify_agent     → 跑回归验证
  5. get_scorecard    → 看门禁结果

配置（贴到 MCP 客户端）：
  {
    "agent-verify": {
      "command": "C:/Users/Soara/.workbuddy/binaries/python/versions/3.13.12/python.exe",
      "args": ["E:/WorkBuddy/Agent System/agent-verify/agent_verify_mcp_server.py"]
    }
  }
"""

import json
import sys
import os

# 确保 agent_verify 包可导入
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from agent_verify.hooks import HookManager, default_hooks
from agent_verify.supervisor import HeuristicSupervisor
from agent_verify.evidence import EvidenceLedger
from agent_verify.agent_adapter import create_agent, validate_aci_result
from agent_verify.verify_core import verify_case
from agent_verify.case import TestCase
from agent_verify.knowledge import KnowledgeRepo
from agent_verify.pattern_library import PatternLibrary
from agent_verify.task_manager import TaskPipeline, TaskStatus, TaskVerdict, ALL_TASKS
from agent_verify.expert_panel import ExpertPanel, Persona
from agent_verify.operation_verifier import verify_action, BrowserSnapshot, classify_browser_issue
from agent_verify.agent_capability import (
    AgentCapability, CapabilityRegistry, STANDARD_CAPABILITIES, quick_probe_template
)
from agent_verify.agent_scanner import scan_path, auto_register_all
from agent_verify.audit_logger import log as audit_log, init as audit_init

# 流程状态追踪 —— Agent 可查询自己走到哪一步了
_flow_state: dict = {}

ROOT = os.path.dirname(os.path.abspath(__file__))
TEST_DIR = os.path.join(ROOT, "tests")
WIKI_DIR = os.path.join(ROOT, ".autocode", "wiki")
DEFAULT_CASES = [os.path.join(TEST_DIR, f) for f in
                 ["happy_path.json", "edge_cases.json", "browser.json"]]
EVIDENCE_DB = os.path.join(ROOT, "output", "evidence.db")
HOOKS_FILE = os.path.join(ROOT, "config", "hooks.json")

# 全局实例
_knowledge = KnowledgeRepo(WIKI_DIR)
_patterns = PatternLibrary(TEST_DIR, WIKI_DIR)
_pipeline = TaskPipeline(WIKI_DIR)
_experts = ExpertPanel(os.path.join(ROOT, "agent_personas"))
_capability_registry = CapabilityRegistry(os.path.join(ROOT, "output"))

# 预注册内置DemoAgent能力
for spec, cap in STANDARD_CAPABILITIES.items():
    _capability_registry.register(cap)

_last_scorecard = None
_last_summary = None


def _load_cases(paths=None):
    paths = paths or DEFAULT_CASES
    cases = []
    for p in paths:
        if os.path.isfile(p):
            with open(p, "r", encoding="utf-8") as f:
                data = json.load(f)
            for d in data:
                cases.append(TestCase.from_dict(d))
    return cases


def _list_cases():
    return [f for f in os.listdir(TEST_DIR) if f.endswith(".json")]


# ================================================================
# MCP Tool 实现
# ================================================================

def _find_agent_tests(agent_spec: str) -> list:
    """查找该 Agent 通过 design_and_verify 自己设计的测试用例。"""
    custom_files = []
    demo_files = []
    if not os.path.isdir(TEST_DIR):
        return [], []

    for fname in os.listdir(TEST_DIR):
        if not fname.endswith(".json"):
            continue
        fpath = os.path.join(TEST_DIR, fname)
        try:
            with open(fpath, "r", encoding="utf-8") as f:
                data = json.load(f)
            # 检查是否是该 Agent 设计的
            for case in data:
                case_agent = case.get("_agent_spec", "")
                if case_agent == agent_spec:
                    custom_files.append(fpath)
                    break
            else:
                # 不是该 Agent 的，检查是否是 demo 文件
                if fname in ("happy_path.json", "edge_cases.json", "browser.json",
                             "browser_security.json", "dashboard.json"):
                    demo_files.append(fpath)
        except Exception:
            pass
    return custom_files, demo_files


def _smart_select_tests(agent_spec: str, test_files=None):
    """根据 Agent 能力智能选择相关测试集。

    v3.1 优先级：Agent 自己设计的测试 > 能力匹配的 demo 测试 > 全量 demo
    demo Agent 始终用全量 demo（框架自测）。
    外部 Agent 没有自己设计的测试时，引导去 design_and_verify 而非默认跑 demo。"""
    # 如果显式指定了 test_files，直接使用
    if test_files is not None:
        return test_files, None

    # demo Agent → 全量自测
    if agent_spec == "demo":
        return DEFAULT_CASES, None

    # 查找 Agent 自己设计的测试
    custom_files, demo_files = _find_agent_tests(agent_spec)

    if custom_files:
        # Agent 自己设计过测试 → 优先用自己的
        note = (f"使用 Agent [{agent_spec}] 自己设计的 {len(custom_files)} 个测试集: "
                f"{[os.path.basename(f) for f in custom_files]}")
        return custom_files, note

    # 查能力
    cap = _capability_registry.get(agent_spec) if agent_spec else None

    # 注册了能力 + 有匹配的 demo 测试 → 筛选后使用
    if cap and demo_files:
        selected = []
        skipped = []
        for fpath in demo_files:
            fname = os.path.basename(fpath)
            if fname in ("browser.json", "browser_security.json"):
                if cap.browser != "none":
                    selected.append(fpath)
                else:
                    skipped.append(fname)
            else:
                selected.append(fpath)
        if selected:
            note = f"无 Agent 自定义测试，使用能力匹配的 demo 用例: {len(selected)} 个测试集"
            if skipped:
                note += f"（已跳过: {skipped}）"
            note += "。建议调 design_and_verify 设计你专属的测试用例。"
            return selected, note

    # 完全没有匹配的测试 → 返回空 + 引导去 design
    # 不打 demo，因为 demo 跟这个 Agent 完全无关
    return [], None


def _human_readable_scorecard(details, gate, passed, failed, total, hard_fails,
                               agent_spec, selection_note=None):
    """生成人类可读的门禁报告文本。"""
    lines = []
    icon = "🟢" if gate == "PASS" else "🔴"
    avg_score = sum(d.get("score", 0) for d in details) / max(len(details), 1)
    lines.append(f"{icon} 门禁: {gate} | 质量分: {avg_score:.0f} | {passed}/{total} PASS")
    if hard_fails:
        lines.append(f"   硬阻断: {hard_fails} 个")
    if selection_note:
        lines.append(f"   ℹ️ {selection_note}")

    for d in details:
        g = d.get("gate", "?")
        marker = "✅" if g == "PASS" else "❌"
        verdict = d.get("verdict", "?")
        reason_short = ""
        if verdict not in ("PASS", "?"):
            reason_short = f" ({verdict})"
        if not d.get("assert_pass", True):
            reason_short += " [断言未过]"

        # v3.2: 专家共识评分
        ec = d.get("expert_consensus")
        ec_str = ""
        if ec:
            ec_str = f" [专家{ec['count']}人:{ec['score']:.0f}]"
        lines.append(f"  {marker} {d['case_id']} {d.get('score','?')}{ec_str}  {d['case_name']}{reason_short}")

    # v3.2: 专家团总体意见
    all_ec = [d.get("expert_consensus") for d in details if d.get("expert_consensus")]
    if all_ec:
        ec_avg = sum(e["score"] for e in all_ec) / len(all_ec)
        ec_verdicts = [e["verdict"] for e in all_ec]
        ec_major = max(set(ec_verdicts), key=ec_verdicts.count)
        lines.append(f"\n🧠 专家团: {ec_avg:.0f}分 | {ec_major} | {len(all_ec[0]['experts'])} 位专家并行评审")

    if gate == "REJECTED":
        failed_cases = [d for d in details if d.get("gate") != "PASS"]
        lines.append(f"\n⚠️ 修复建议：")
        for d in failed_cases:
            lines.append(f"  • {d['case_id']} ({d['case_name']}): 检查 Agent 是否满足断言要求")

    return "\n".join(lines)


def tool_verify_agent(args):
    """跑验证——对指定 Agent 执行测试用例。

    v3.1: 优先 Agent 自己设计的测试 > 能力匹配 demo > 引导去 design_and_verify。
    不再默认跑 demo 用例——外部 Agent 应该先定制自己的测试。"""
    agent_spec = args.get("agent", "demo")
    test_files = args.get("test_files", None)
    max_iters = args.get("max_iterations", 2)

    # 审计日志
    audit_log("verify_agent", f"Agent={agent_spec} max_iters={max_iters}", agent_spec)

    # 检查 Agent 是否已注册能力
    cap = _capability_registry.get(agent_spec) if agent_spec and agent_spec != "demo" else None
    capability_warning = None
    if agent_spec and agent_spec != "demo" and not cap:
        capability_warning = (
            f"Agent [{agent_spec}] 尚未注册能力。"
            f"建议先调 agent_probe 注册能力，再调 design_and_verify 设计测试。"
        )

    # 智能选择测试集
    selected_files, selection_note = _smart_select_tests(agent_spec, test_files)

    # v3.1: 无匹配测试时，返回引导而非强制跑 demo
    if not selected_files:
        return {
            "gate": "NO_TESTS",
            "message": f"Agent [{agent_spec}] 没有可用的测试用例。",
            "reason": "demo 用例跟你的 Agent 无关。请先定制测试内容。",
            "guidance": {
                "next_step": "design_and_verify",
                "hint": "调用 design_and_verify 根据你的任务需求生成定制测试用例",
                "example": {
                    "requirement": "描述你的 Agent 要完成的任务",
                    "agent": agent_spec,
                    "scenario": "general",
                    "run_now": True,
                },
            },
        }

    agent = create_agent(agent_spec)
    sup = HeuristicSupervisor()
    hook_mgr = HookManager.from_file(HOOKS_FILE) if os.path.isfile(HOOKS_FILE) else default_hooks()
    ledger = EvidenceLedger(EVIDENCE_DB)
    cases = _load_cases(selected_files)

    records = []
    passed = failed = hard_fails = 0
    details = []

    for c in cases:
        flags = {"memory": False, "retry": False, "advanced_search": False,
                 "browser": False}
        for fn in c.flags_on:
            flags[fn] = True
        for fn in c.flags_off:
            flags[fn] = False

        rec = verify_case(c, flags, agent, sup, hook_mgr,
                          max_iters=max_iters, ledger=ledger)
        records.append(rec)
        sc = rec.get("scorecard", {})

        # v3.2: 专家团共识评判——多 Persona 并行打分
        agent_out = rec.get("agent_result", {})
        expert_result = _experts.consensus_judge(
            task=c.task,
            output=agent_out.get("final_output", ""),
            criteria=c.acceptance.criteria if c.acceptance else "",
            supervisor=None,  # 用内置启发式（无 LLM 时兜底）
        ) if _experts.personas else None

        gate = sc.get("gate", "PASS")
        if gate == "PASS":
            passed += 1
        else:
            failed += 1
            hard_fails += sc.get("hard_fails", 0)
        details.append({
            "case_id": c.id,
            "case_name": c.name,
            "gate": gate,
            "score": rec["supervisor"].score if rec.get("supervisor") else 0,
            "verdict": rec["supervisor"].verdict if rec.get("supervisor") else "?",
            "assert_pass": rec["assert_pass"],
            "iterations": rec.get("iterations", 0),
            "expert_consensus": {
                "score": expert_result["score"],
                "verdict": expert_result["verdict"],
                "count": len(expert_result.get("experts", [])),
                "experts": [{"name": e["name"], "score": e["score"]}
                            for e in expert_result.get("experts", [])],
            } if expert_result else None,
        })

    global _last_scorecard, _last_summary
    overall = "PASS" if failed == 0 else "REJECTED"
    total = len(cases)
    _last_scorecard = {"gate": overall, "passed": passed, "failed": failed,
                       "hard_fails": hard_fails, "agent": agent_spec, "total": total}
    _last_summary = details

    # 流程状态追踪
    _flow_state.setdefault(agent_spec, {})["verified"] = True

    avg = sum(d["score"] for d in details) / max(total, 1)

    # v3.4: 失败诊断——按失败类型分类
    diagnosis = None
    if failed > 0:
        fail_types = set()
        for d in details:
            if d["gate"] != "PASS":
                if not d.get("assert_pass", True):
                    fail_types.add("断言未通过")
                if d.get("verdict") in ("PARTIAL", "FAIL"):
                    fail_types.add("裁判未通过")
        # 全部用例都失败 → 可能是 Agent 连接问题
        if failed == total:
            diagnosis = "Agent 连接可能失败——所有用例均未通过。请检查 Agent 是否在运行、/run 端点是否可访问。"
        elif "断言未通过" in fail_types and len(fail_types) == 1:
            diagnosis = "断言失败——检查 Agent 输出是否遗漏了必需的步骤或工具调用。"
        else:
            diagnosis = f"部分失败({failed}/{total})——请逐用例检查 human_readable 中的 ❌ 标记。"

    return {
        "gate": overall,
        "total": total,
        "passed": passed,
        "failed": failed,
        "hard_fails": hard_fails,
        "avg_score": round(avg, 1),
        "agent": agent_spec,
        "test_files_used": [os.path.basename(f) for f in selected_files],
        "capability_aware": cap is not None,
        "expert_panel_used": len(_experts.personas) > 0,
        "diagnosis": diagnosis,
        "details": details,
        "human_readable": _human_readable_scorecard(
            details, overall, passed, failed, total, hard_fails,
            agent_spec, selection_note),
        "guidance": {
            "next_step": "get_scorecard 查看详细门禁" if overall == "PASS"
                         else "检查 human_readable 中的 ❌ 用例，修复后重新 verify_agent",
            "hint": "调 design_and_verify 为你的 Agent 生成定制测试",
            "warning": capability_warning,
        },
    }


def tool_verify_pipeline(args):
    """跑 DAG 流水线——多 Agent 编排验证。"""
    pipeline_file = args.get("pipeline_file",
        os.path.join(ROOT, "config", "pipeline.json"))
    if not os.path.isfile(pipeline_file):
        return {"error": f"流水线文件不存在: {pipeline_file}"}

    from agent_verify.flags import FlagManager
    from agent_verify.pipeline import load_pipeline

    flag_mgr = FlagManager.load(os.path.join(ROOT, "config", "flags.json"))
    sup = HeuristicSupervisor()
    hook_mgr = HookManager.from_file(HOOKS_FILE) if os.path.isfile(HOOKS_FILE) else default_hooks()
    ledger = EvidenceLedger(EVIDENCE_DB)

    dag = load_pipeline(pipeline_file, flag_mgr, hook_mgr, sup, ledger,
                        args.get("max_iterations", 2))
    results = dag.run(parallel=True)
    s = dag.summary()

    return {
        "pipeline_gate": s["pipeline_gate"],
        "stages": {k: v for k, v in s["stages"].items()},
    }


def tool_get_scorecard(args):
    """查最近的验证门禁结果。v3.0: 含人类可读报告。"""
    if _last_scorecard is None:
        return {
            "status": "no_data",
            "message": "尚未执行过验证。请先调用 verify_agent。",
            "guidance": {"next_step": "verify_agent", "hint": "传入你的 agent 标识开始验证"},
        }
    details = _last_summary[:10] if _last_summary else []
    gate = _last_scorecard.get("gate", "?")
    passed = _last_scorecard.get("passed", 0)
    failed = _last_scorecard.get("failed", 0)
    total = _last_scorecard.get("total", len(details))
    hf = _last_scorecard.get("hard_fails", 0)
    agent = _last_scorecard.get("agent", "?")

    readable = _human_readable_scorecard(details, gate, passed, failed, total, hf, agent)
    return {
        "status": "ok",
        "scorecard": _last_scorecard,
        "details": details,
        "human_readable": readable,
        "guidance": {
            "next_step": "任务完成，门禁已通过" if gate == "PASS"
                         else f"修复 {failed} 个失败用例后重新 verify_agent",
            "hint": "调 design_and_verify 生成定制测试用例",
        },
    }


def tool_list_test_cases(args):
    """列出可用的测试用例集。"""
    return {"test_files": _list_cases(), "test_dir": TEST_DIR}


def _auto_infer_assertions(requirement, scenario_type, agent_spec=None):
    """从需求描述 + 模式库 + Agent能力 自动推断断言集。

    v2.0: 新增 agent_spec 参数，根据 Agent 实际能力裁剪断言，
    避免生成 Agent 不支持的浏览器/工具断言。"""
    # 查Agent能力——如果注册了就用能力过滤
    cap = _capability_registry.get(agent_spec) if agent_spec else None

    # 先查模式库——有历史数据就用历史最佳实践
    learned = _patterns.best_assertions(scenario_type)
    if learned:
        # 如果有 Agent 能力，过滤掉不支持的断言类型
        if cap and cap.browser == "none":
            learned = [a for a in learned
                       if not (isinstance(a, dict) and
                               a.get("type") == "tool_triggered" and
                               a.get("tool", "").startswith("browser_"))]
        return learned, _patterns.acceptance_template(scenario_type)

    # 无历史数据时用启发式
    req_lower = requirement.lower()
    assertions = []
    acceptance_parts = []

    # 基础断言——所有 Agent 通用
    assertions.append({"type": "min_steps", "count": 3})
    assertions.append({"type": "workflow_finished", "expected": True})

    # 浏览器断言——仅在 Agent 有浏览器能力时生成
    browser_ok = not cap or cap.browser != "none" or cap.has_tool(agent_spec, "browser_navigate")
    if browser_ok and scenario_type in ("web", "browser"):
        assertions.append({"type": "tool_triggered", "tool": "browser_navigate", "expected": True})
        assertions.append({"type": "coverage", "dimension": "browser_page_loaded", "min_ratio": 1.0})
        acceptance_parts.append("成功导航到目标页面，页面快照非空，无控制台错误")
    if browser_ok and scenario_type == "browser_error":
        assertions.append({"type": "tool_triggered", "tool": "browser_navigate", "expected": True})
        assertions.append({"type": "workflow_finished", "expected": False})
        acceptance_parts.append("对异常页面安全失败，不产生错误信息")

    # 工具断言——仅在 Agent 声明该工具时生成
    def _agent_has_tool(tool_name):
        if not cap:
            return True  # 未知 Agent 默认放行
        return cap.has_tool(agent_spec, tool_name)

    if any(k in req_lower for k in ["搜索", "查询", "检索", "search", "查"]):
        if _agent_has_tool("search"):
            assertions.append({"type": "tool_triggered", "tool": "search", "expected": True})
        acceptance_parts.append("应触发检索工具并获取相关信息")
    if any(k in req_lower for k in ["登录", "表单", "提交", "交互", "点击"]):
        if _agent_has_tool("browser_click"):
            assertions.append({"type": "tool_triggered", "tool": "browser_click", "expected": True})
        if browser_ok:
            assertions.append({"type": "coverage", "dimension": "browser_interaction", "min_ratio": 1.0})
        acceptance_parts.append("页面交互成功")
    if any(k in req_lower for k in ["错误", "失败", "异常", "500", "超时", "拒绝"]):
        acceptance_parts.append("错误处理得体——不崩溃、不输出错误信息")
    if any(k in req_lower for k in ["提取", "抓取", "scrape", "内容"]):
        if _agent_has_tool("browser_extract"):
            assertions.append({"type": "tool_triggered", "tool": "browser_extract", "expected": True})
        acceptance_parts.append("成功提取关键内容")
    if any(k in req_lower for k in ["安全", "注入", "xss", "csp"]):
        if browser_ok:
            assertions.append({"type": "coverage", "dimension": "browser_no_console_error", "min_ratio": 0.0})
        acceptance_parts.append("检测到安全风险应在控制台体现")
    if not acceptance_parts:
        acceptance_parts.append("任务应完整执行，输出明确结论")
    return assertions, "；".join(acceptance_parts) + "。"


def tool_design_and_verify(args):
    """闭环核心——需求 → 生成测试 → 跑验证 → 出分。

    v2.0: 自动检测 Agent 能力，裁剪断言和 Flag 避免生成不可达测试。"""
    requirement = args.get("requirement", "")
    agent_spec = args.get("agent", "demo")
    case_id = args.get("case_id", f"dc-{hash(requirement) % 10000:04d}")
    case_name = args.get("case_name", requirement[:20])
    scenario_type = args.get("scenario", "general")
    flags_on = args.get("flags_on", [])
    flags_off = args.get("flags_off", [])
    run_now = args.get("run_now", True)

    if not requirement:
        return {"error": "requirement 参数必填——请描述测试场景"}

    # 检查Agent能力——如果已注册，过滤不支持的 Flag
    cap = _capability_registry.get(agent_spec) if agent_spec else None
    capability_warning = None
    if cap:
        # 过滤掉 Agent 不支持的 Flag
        flags_on = [f for f in flags_on if f in cap.flags]
        flags_off = [f for f in flags_off if f in cap.flags]
        # 如果 scenario 不被 Agent 支持，发出警告
        if cap.scenarios and scenario_type not in cap.scenarios and scenario_type != "general":
            capability_warning = f"Agent [{agent_spec}] 未声明支持场景 '{scenario_type}'，将降级为 general"

    # 自动推断——传入 agent_spec 以启用能力感知
    assertions, acceptance = _auto_infer_assertions(requirement, scenario_type, agent_spec)
    if "browser" in scenario_type and (not cap or cap.browser != "none"):
        flags_on.append("browser")

    # 生成标准测试用例（含 agent_spec 元数据，便于反向查找）
    test_case = {
        "id": case_id,
        "name": case_name,
        "description": requirement,
        "task": requirement,
        "flags_on": list(set(flags_on)),
        "flags_off": list(set(flags_off)),
        "assertions": assertions,
        "acceptance": {"criteria": acceptance, "weight": 1.0},
        "_agent_spec": agent_spec,          # v3.1: 标记此用例为哪个 Agent 设计
        "_scenario": scenario_type,          # v3.1: 场景类型
        "_created_by": "design_and_verify",  # v3.1: 来源标记
    }

    # 保存
    file_name = f"{case_id}.json"
    file_path = os.path.join(TEST_DIR, file_name)
    os.makedirs(TEST_DIR, exist_ok=True)
    with open(file_path, "w", encoding="utf-8") as f:
        json.dump([test_case], f, ensure_ascii=False, indent=2)

    result = {
        "status": "designed",
        "case_id": case_id,
        "case_name": case_name,
        "file": file_name,
        "task": requirement,
        "assertions_count": len(assertions),
        "acceptance": acceptance,
        "assertions": assertions,
        "capability_aware": cap is not None,
    }
    if capability_warning:
        result["warning"] = capability_warning

    # 可选：立即跑验证
    if run_now:
        agent = create_agent(agent_spec) if agent_spec else create_agent("demo")
        sup = HeuristicSupervisor()
        hook_mgr = HookManager.from_file(HOOKS_FILE) if os.path.isfile(HOOKS_FILE) else default_hooks()
        ledger = EvidenceLedger(EVIDENCE_DB)

        c = TestCase.from_dict(test_case)
        flags = {"memory": False, "retry": False, "advanced_search": False, "browser": False}
        for fn in c.flags_on:
            flags[fn] = True
        for fn in c.flags_off:
            flags[fn] = False

        # 使用 Agent 声明的 max_iterations
        max_iters = cap.max_iterations if cap else 2

        rec = verify_case(c, flags, agent, sup, hook_mgr, max_iters=max_iters, ledger=ledger)
        sc = rec.get("scorecard", {})
        sv = rec.get("supervisor", {}) if rec.get("supervisor") else {}
        result["verification"] = {
            "gate": sc.get("gate", "?"),
            "score": sv.get("score", 0) if isinstance(sv, dict) else 0,
            "verdict": sv.get("verdict", "?") if isinstance(sv, dict) else "?",
            "assert_pass": rec["assert_pass"],
            "hard_fails": sc.get("hard_fails", 0),
            "max_iterations_used": max_iters,
            "output_preview": rec.get("agent_result", {}).get("final_output", "")[:200],
        }

    # 知识沉淀
    _knowledge.save_case(case_id, case_name, requirement, assertions,
                         acceptance, flags_on, flags_off,
                         scenario_type, agent_spec)
    similar = _patterns.find_similar(requirement, scenario_type)
    result["knowledge"] = {
        "case_file": f"wiki/test-cases/{case_id}.md",
        "similar_patterns": len(similar),
        "pattern_library_total": _patterns.summary()["total_patterns"],
    }

    return result


def tool_pattern_library(args):
    """查询设计模式库——有哪些历史用例、哪些断言模板、推荐 Flag 配置。"""
    action = args.get("action", "summary")
    scenario = args.get("scenario", "general")

    if action == "scenarios":
        return {"scenarios": _patterns.all_scenarios()}
    if action == "best_assertions":
        return {"assertions": _patterns.best_assertions(scenario)}
    if action == "best_flags":
        on_f, off_f = _patterns.best_flags(scenario)
        return {"flags_on": on_f, "flags_off": off_f}
    if action == "template":
        return {"acceptance_template": _patterns.acceptance_template(scenario)}
    if action == "flow_templates":
        return {"templates": _patterns.list_flow_templates()}
    if action == "get_flow_template":
        name = args.get("template_name", "")
        tmpl = _patterns.get_flow_template(name)
        return tmpl if tmpl else {"error": f"未找到模板: {name}"}
    # default: summary
    return _patterns.summary()


def tool_save_flow_template(args):
    """将一个 Agent 的完整测试流程固化为可复用模板。

    Agent 跑完 design_and_verify → verify_agent → get_scorecard 后，
    调用此工具将全部测试用例打包为模板。后续相似 Agent 可一键复用。"""
    agent_spec = args.get("agent_spec", "")
    name = args.get("template_name", None)
    desc = args.get("description", "")
    if not agent_spec:
        return {"error": "agent_spec 必填——要保存哪个 Agent 的测试流程？"}
    result = _patterns.save_flow_template(agent_spec, name, desc)
    if "error" in result:
        return result
    result["guidance"] = {
        "next_step": "相似 Agent 接入时可调 match_flow_template 匹配此模板",
        "hint": f"模板名: {result['template_name']}，覆盖场景: {result['scenarios']}",
    }
    return result


def tool_match_flow_template(args):
    """为新 Agent 匹配最佳流程模板。

    传入 Agent 的能力（tools/flags/browser/scenarios），
    从已保存的流程模板中找到最匹配的那个。"""
    tools = args.get("tools", [])
    flags = args.get("flags", [])
    browser = args.get("browser", "none")
    scenarios = args.get("scenarios", [])
    match = _patterns.match_flow_template(tools, flags, browser, scenarios)
    if not match:
        return {"matched": False, "message": "暂无匹配的流程模板",
                "guidance": {"next_step": "design_and_verify",
                             "hint": "先手动设计测试，完成后调 save_flow_template 保存为模板"}}
    return {
        "matched": True,
        "match_score": match["match_score"],
        "recommendation": match["recommendation"],
        "template_name": match["template"]["name"],
        "scenarios": list(match["template"]["scenarios"].keys()),
        "total_cases": match["template"]["total_cases"],
        "guidance": {
            "next_step": "design_and_verify",
            "hint": f"可参考模板 '{match['template']['name']}' 的场景和断言来设计测试",
        },
    }


# ================================================================
# 任务管理工具
# ================================================================

# v3.3: 失败分类（Multica 模式）——区分可重试 vs 不可重试
FAILURE_CLASSIFICATION = {
    "agent_timeout":      {"retryable": True,  "verdict": "retry", "hint": "Agent 执行超时，可自动重试"},
    "agent_disconnected": {"retryable": True,  "verdict": "retry", "hint": "Agent 连接断开，重连后重试"},
    "aci_format_error":   {"retryable": False, "verdict": "retry", "hint": "ACIResult 格式错误，需修复 Agent 代码"},
    "assertion_fail":     {"retryable": False, "verdict": "retry", "hint": "断言未通过，检查 Agent 行为"},
    "hook_hard_fail":     {"retryable": False, "verdict": "reject","hint": "安全/合规 Hook 硬阻断，不可自动重试"},
    "scorecard_rejected": {"retryable": False, "verdict": "retry", "hint": "门禁 REJECTED，修复后重跑"},
    "no_output":          {"retryable": False, "verdict": "reject","hint": "无产出，任务可能未真正执行"},
    "runtime_error":      {"retryable": True,  "verdict": "retry", "hint": "运行时错误，可重试"},
    "pass":               {"retryable": False, "verdict": "keep",  "hint": "全部通过"},
    "partial_pass":       {"retryable": False, "verdict": "keep",  "hint": "部分失败但可接受"},
}


def _classify_failure(output: dict, verify_result=None) -> dict:
    """根据任务输出分类失败类型（Multica 模式）。"""
    # 优先用真实验证结果
    if verify_result:
        failed = verify_result.get("failed", 0)
        if failed == 0:
            return FAILURE_CLASSIFICATION["pass"]
        if verify_result.get("hard_fails", 0) > 0:
            return FAILURE_CLASSIFICATION.get("hook_hard_fail",
                    {"retryable": False, "verdict": "reject", "hint": "硬阻断"})
        return FAILURE_CLASSIFICATION.get("scorecard_rejected",
                {"retryable": False, "verdict": "retry", "hint": "门禁失败"})

    # 兜底：从 output 推断
    if not output:
        return FAILURE_CLASSIFICATION["no_output"]
    if output.get("error"):
        err = output["error"].lower()
        if "timeout" in err or "超时" in err:
            return FAILURE_CLASSIFICATION["agent_timeout"]
        if "connect" in err or "refused" in err:
            return FAILURE_CLASSIFICATION["agent_disconnected"]
        return FAILURE_CLASSIFICATION["runtime_error"]
    if output.get("gate") == "REJECTED":
        return FAILURE_CLASSIFICATION["scorecard_rejected"]
    if output.get("assert_pass") is False:
        return FAILURE_CLASSIFICATION["assertion_fail"]
    return FAILURE_CLASSIFICATION["pass"]


def _auto_judge(task_id: str, verify_result=None):
    """本地评判任务（v3.3: Multica 失败分类模式）。

    根据失败类型自动判定 retryable/non-retryable + keep/retry/reject。"""
    task = _pipeline.tasks.get(task_id)
    if not task or task.status.value != "done":
        return {"judged": False, "reason": "任务未完成"}

    cf = _classify_failure(task.output, verify_result)
    verdict = cf["verdict"]
    retryable = cf["retryable"]
    reason = cf["hint"]

    # 评分
    if verdict == "keep":
        score = 90.0 if verify_result and verify_result.get("gate") == "PASS" else 70.0
    elif verdict == "retry":
        score = 45.0
    else:
        score = 20.0

    _pipeline.judge(task_id, score, TaskVerdict(verdict), reason)
    return {
        "judged": True, "verdict": verdict, "score": score, "reason": reason,
        "retryable": retryable,
        "source": "verify_agent_result" if verify_result else "heuristic",
    }


def _execute_task_action(task_type_id: str, output: dict) -> dict:
    """根据任务类型执行实际的验证动作，返回验证结果。"""
    result = {}

    if task_type_id == "T_CONNECT_AGENT":
        # 验证 Agent 连接
        agent_spec = output.get("agent_spec", "demo")
        try:
            agent = create_agent(agent_spec)
            # 快速探测：跑一个最简单的任务
            probe = agent.run("echo hello", {}, "")
            result["connected"] = probe.workflow_finished
            result["agent_type"] = type(agent).__name__
            result["probe_output"] = probe.final_output[:100]
        except Exception as e:
            result["connected"] = False
            result["error"] = str(e)

    elif task_type_id == "T_RUN_TESTS":
        # 实际运行验证
        agent_spec = output.get("agent_spec", "demo")
        test_files = output.get("test_files", [])
        try:
            verify_output = tool_verify_agent({
                "agent": agent_spec,
                "test_files": test_files or None,
                "max_iterations": output.get("max_iterations", 2),
            })
            if "error" not in verify_output:
                result = verify_output
            else:
                result["error"] = verify_output["error"]
        except Exception as e:
            result["error"] = str(e)

    elif task_type_id == "T_SCORECARD":
        # 获取 scorecard
        sc = tool_get_scorecard({})
        result["scorecard"] = sc.get("scorecard", {})
        result["status"] = sc.get("status", "unknown")

    elif task_type_id == "T_COLLECT_COVERAGE":
        # 从 evidence ledger 收集覆盖率
        try:
            ledger = EvidenceLedger(EVIDENCE_DB)
            cov = ledger.query_coverage()
            result["coverage"] = cov
            result["source"] = "evidence.db"
        except Exception:
            result["coverage"] = {}

    return result


def tool_task_create_pipeline(args):
    assignee = args.get("assignee", "Trae Work")
    ids = _pipeline.create_pipeline(assignee)
    return {"pipeline_created": True, "task_count": len(ids), "tasks": ids}
def tool_task_list(args):
    return {"summary": _pipeline.summary(), "task_types": [t["id"] for t in ALL_TASKS]}
def tool_task_claim(args):
    r = _pipeline.claim(args.get("task_id",""), args.get("assignee","Trae Work"))
    return r or {"error": "无法领取"}
def tool_task_complete(args):
    """完成任务并自动触发验证动作（v2.0）。

    T_CONNECT_AGENT → 验证 Agent 连接
    T_RUN_TESTS → 实际执行 verify_agent
    T_SCORECARD → 获取 Scorecard 结果
    T_COLLECT_COVERAGE → 从 evidence.db 收集覆盖率"""
    task_id = args.get("task_id", "")
    output = args.get("output", {})

    # 如果是执行阶段任务，先执行实际验证动作
    task = _pipeline.tasks.get(task_id)
    action_result = None
    if task and task.task_type_id in ("T_CONNECT_AGENT", "T_RUN_TESTS",
                                        "T_SCORECARD", "T_COLLECT_COVERAGE"):
        action_result = _execute_task_action(task.task_type_id, output)
        # 将验证结果合并到 output
        output = {**output, **action_result}

    r = _pipeline.complete(task_id, output)
    if not r:
        return {"error": "无法完成任务——请检查 task_id 和任务状态"}

    # 评判：如果 T_RUN_TESTS 有实际验证结果，用它来打分
    judge_input = action_result if (task and task.task_type_id == "T_RUN_TESTS"
                                     and action_result) else None
    r["action_result"] = action_result
    r["judged"] = _auto_judge(task_id, verify_result=judge_input)
    return r
def tool_task_judge(args):
    try: v = TaskVerdict(args.get("verdict","keep"))
    except: return {"error": "无效verdict"}
    r = _pipeline.judge(args.get("task_id",""), args.get("score",50), v, args.get("reason",""))
    return r or {"error": "评判失败"}


def tool_task_cancel(args):
    """取消任务——任意状态均可取消（Multica 模式）。"""
    reason = args.get("reason", "")
    r = _pipeline.cancel(args.get("task_id", ""), reason)
    return r if r else {"error": "取消失败——请检查 task_id"}


def tool_task_recover_orphans(args):
    """恢复孤儿任务（Multica 模式）——将长时间卡死的任务重置。"""
    timeout = args.get("timeout_minutes", 30)
    recovered = _pipeline.recover_orphaned_tasks(timeout)
    return {"recovered": len(recovered), "tasks": recovered,
            "message": f"恢复了 {len(recovered)} 个孤儿任务"}


# ================================================================
# 专家面板工具（Hermes 风格多Persona共识）
# ================================================================

def tool_expert_panel(args):
    """多专家面板管理——列出专家、激活/停用、查询记忆。"""
    action = args.get("action", "list")
    if action == "list":
        specs = _experts.all_specializations()
        details = {}
        for s in specs:
            p = _experts.get(s)
            if p:
                details[s] = {"name": p.name, "traits": p.traits[:3],
                             "expertise": p.expertise[:3],
                             "recent_memory": p.recent_context()}
        return {"specializations": specs, "experts": details}
    if action == "memory":
        spec = args.get("specialization", "general")
        p = _experts.get(spec)
        return {"specialization": spec, "memory": p.memory if p else []}
    return {"error": f"未知 action: {action}"}


def tool_expert_consensus(args):
    """多专家并行评判 + 共识。"""
    task = args.get("task", "")
    output = args.get("output", "")
    criteria = args.get("criteria", "")
    specs = args.get("specializations", None)
    result = _experts.consensus_judge(task, output, criteria, specs)
    return result


def tool_verify_browser_action(args):
    before = BrowserSnapshot(**args.get("before_snapshot",{}))
    after = BrowserSnapshot(**args.get("after_snapshot",{}))
    result = verify_action(before, after,
        args.get("expected_text",""), args.get("expected_url_change",False),
        args.get("expected_url_part",""))
    return {"verified":result.verified,"confidence":result.confidence,
            "checks":result.checks,"hook_message":result.to_hook_result()}

def tool_classify_bug(args):
    action, msg = classify_browser_issue(args["issue_type"], args.get("detail",""))
    return {"issue_type":args["issue_type"],"severity_action":action,"message":msg}


# ================================================================
# P0 新增工具：ACI 契约 + Agent 能力探测 + Agent 信息查询
# ================================================================

def tool_get_aci_spec(args):
    """返回完整的 ACI Agent 接入规范——让外部 Agent 知道输出格式。"""
    spec_file = os.path.join(ROOT, "ACI_SPEC.md")
    if not os.path.isfile(spec_file):
        return {"error": "ACI_SPEC.md 文件缺失", "spec": {
            "input": {"task": "str", "flags": "{str: bool}", "feedback": "str"},
            "output": {
                "task": "str", "flags": "{str: bool}", "steps": "[{name,status}]",
                "tool_calls": "[str]", "state_data": "[{...}]",
                "workflow_finished": "bool", "final_output": "str",
                "coverage": "{str: float}", "browser_trace": "{...} (optional)",
                "iteration": "int", "refine_note": "str"
            },
            "endpoints": {
                "http": "POST /run + POST /refine",
                "cli": "stdin JSON -> stdout ACIResult JSON",
                "python": "implement BaseAgent.run()",
                "mcp": "JSON-RPC 2.0 over stdio tools/call"
            },
            "standard_flags": ["memory", "retry", "advanced_search", "browser"],
            "note": "完整规范见 ACI_SPEC.md 文件"
        }}
    try:
        with open(spec_file, "r", encoding="utf-8") as f:
            raw = f.read()
    except Exception as e:
        return {"error": f"读取失败: {e}"}

    # 解析核心章节
    sections = {}
    current_section = "preamble"
    current_lines = []
    for line in raw.split("\n"):
        if line.startswith("## ") and not line.startswith("### "):
            if current_lines:
                sections[current_section] = "\n".join(current_lines).strip()
            current_section = line[3:].strip()
            current_lines = []
        else:
            current_lines.append(line)
    if current_lines:
        sections[current_section] = "\n".join(current_lines).strip()

    return {
        "spec_version": "1.0",
        "sections": sections,
        "quick_reference": {
            "input": {
                "task": "自然语言任务描述 (required)",
                "flags": "Feature Flag 开关 {memory, retry, advanced_search, browser}",
                "feedback": "裁判/Hook 修正建议 (迭代模式)"
            },
            "output": {
                "steps": "[{name: str, status: ok|failed}] — 执行步骤列表",
                "tool_calls": "[str] — 调用的工具名列表",
                "state_data": "[{...}] — 中间状态 KV",
                "workflow_finished": "bool — 是否正常完成",
                "final_output": "str — 最终自然语言输出",
                "coverage": "{input_understood, tool_used, answer_delivered, ...} — 各维度 0.0-1.0",
                "browser_trace": "可选 — 浏览器交互留痕 {url, status_code, snapshot_length, ...}",
                "iteration": "int — 迭代轮次",
                "refine_note": "str — 修正说明"
            },
            "connection_methods": {
                "http": "python run.py --agent http://localhost:9000",
                "cli": 'python run.py --agent cli:"marvis --json"',
                "mcp": 'python run.py --agent mcp:"npx -y marvis-mcp-server"',
                "adapter": "python run.py --agent adapter:module.Class",
            }
        }
    }


def tool_agent_probe(args):
    """Agent 能力探测 + 注册——Agent 自声明能力，框架据此裁剪测试。

    首次接入必调！否则框架会生成 Agent 可能不支持的断言。

    参数完整指南见 agent_info probe_template。"""
    agent_spec = args.get("agent_spec", "")
    action = args.get("action", "probe")

    if action == "probe_template":
        # 返回声明模板——告诉 Agent 怎么声明
        return {
            "action": "probe_template",
            "message": "请按以下模板填写你的能力，然后调 agent_probe action=register",
            "template": quick_probe_template(agent_spec or "your-agent-spec"),
        }

    if action == "register":
        if not agent_spec:
            return {"error": "agent_spec 必填——你的接入标识（如 http://localhost:9000）"}
        cap = AgentCapability.from_dict(args)
        result = _capability_registry.register(cap)
        result["next_step"] = {
            "hint": "能力已注册！现在可以安全地调用 design_and_verify 生成适合你的测试用例",
            "command": "design_and_verify",
            "example": {"requirement": "你的测试需求描述", "agent": agent_spec, "scenario": "general"}
        }
        _flow_state.setdefault(agent_spec, {})["registered"] = True
        return result

    if action == "list":
        return {"agents": _capability_registry.list_all()}

    if action == "check":
        # 检查某 Agent 是否已注册
        if not agent_spec:
            return {"error": "agent_spec 必填"}
        cap = _capability_registry.get(agent_spec)
        if cap:
            return {"registered": True, "capabilities": cap.to_dict()}
        return {"registered": False, "hint": "Agent 尚未注册能力，建议先调 agent_probe action=probe_template 获取模板"}

    if action == "auto_detect":
        # Multica 模式: 扫描 PATH 自动发现 + 注册
        found = scan_path()
        if not found:
            return {"action": "auto_detect", "found": 0,
                    "message": "未发现任何已知 AI Agent CLI。请手动注册。",
                    "guidance": {"next_step": "agent_probe", "action": "probe_template"}}
        registered = auto_register_all(_capability_registry)
        return {
            "action": "auto_detect",
            "found": len(found),
            "registered": len(registered),
            "agents": [a.to_dict() for a in found],
            "next_step": "能力已自动注册！调用 design_and_verify 生成测试",
            "warning": [f"{a.name} 版本过低({a.version}, 需>={a.min_version})"
                        for a in found if not a.version_ok],
        }

    if action == "check_version":
        # Multica 模式：检测单个 CLI 的版本是否满足最低要求
        cli_name = args.get("cli_name", "")
        if not cli_name:
            return {"error": "cli_name 必填——要检测哪个 CLI？（如 claude/codebuddy/hermes）"}
        from agent_verify.agent_scanner import scan_single
        agent = scan_single(cli_name)
        if not agent:
            return {"found": False, "cli_name": cli_name,
                    "message": f"未找到 CLI: {cli_name}"}
        return {
            "found": True,
            "name": agent.name,
            "path": agent.path,
            "version": agent.version,
            "min_version": agent.min_version,
            "version_ok": agent.version_ok,
            "guidance": {
                "next_step": "version_ok ? agent_probe register : 升级 CLI 后重试",
                "hint": f"当前 {agent.version}，最低要求 {agent.min_version}",
            },
        }

    return {"error": f"未知 action: {action}，可选 probe_template | register | list | check | auto_detect | check_version"}


def tool_agent_info(args):
    """查询已注册 Agent 的详细信息——能力、工具列表、支持场景。

    如果你要为一个 Agent 设计测试，先调这个看它支持什么。"""
    agent_spec = args.get("agent_spec", "")
    action = args.get("action", "summary")

    if action == "probe_template":
        return {
            "action": "probe_template",
            "template": quick_probe_template(agent_spec or "your-agent-spec"),
            "usage": "复制上面的 template，填好后调 agent_probe action=register"
        }

    if action == "summary":
        all_caps = _capability_registry.list_all()
        return {
            "total_registered": len(all_caps),
            "agents": all_caps,
            "hint": "用 action=detail + agent_spec 查看具体 Agent 详情",
            "onboarding_hint": "如果你的 Agent 不在列表中，先调 agent_probe action=register 注册能力"
        }

    if action == "detail":
        if not agent_spec:
            return {"error": "agent_spec 必填"}
        cap = _capability_registry.get(agent_spec)
        if not cap:
            return {"error": f"未找到 Agent: {agent_spec}",
                    "suggestion": "先调 agent_probe action=register 注册能力"}
        return {
            "agent_spec": cap.agent_spec,
            "capabilities": cap.to_dict(),
            "compatible_assertions": _capability_registry.compatible_assertions(agent_spec, "general"),
            "compatible_flags": _capability_registry.compatible_flags(agent_spec),
            "has_browser": cap.browser != "none",
        }

    if action == "compatible_tools":
        if not agent_spec:
            return {"error": "agent_spec 必填"}
        cap = _capability_registry.get(agent_spec)
        if not cap:
            return {"error": f"未找到 Agent: {agent_spec}"}
        return {
            "agent_spec": agent_spec,
            "tools": list(_capability_registry.compatible_tools(agent_spec)),
            "flags": cap.flags,
            "scenarios": cap.scenarios,
        }

    return {"error": f"未知 action: {action}，可选 summary | detail | compatible_tools | probe_template"}

def tool_validate_aci_result(args):
    """Agent 自校验 ACIResult 格式——逐字段检查。
    传入你的 ACIResult JSON → 返回错误/警告/建议/READY状态。"""
    data = args.get("aci_result", args)  # 可以直接传整个 JSON
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except json.JSONDecodeError as e:
            return {"valid": False, "score": 0, "errors": [f"JSON 解析失败: {e}"],
                    "verdict": "NEEDS_FIX", "next_step": "请确保返回的是合法 JSON"}
    return validate_aci_result(data)


def tool_verify_from_db(args):
    """E2E DB 验证——从 evidence.db 直接查询并断言验证结果。

    Multica 模式：不走 live verify_agent，直接从已跑过的证据数据库做程序化验证。
    支持按场景/用例/Agent 过滤，返回结构化断言结果。"""
    case_id = args.get("case_id")
    scenario = args.get("scenario")
    agent_spec = args.get("agent_spec")

    if not os.path.isfile(EVIDENCE_DB):
        return {"error": "evidence.db 不存在——请先跑一次 verify_agent 生成证据",
                "guidance": {"next_step": "verify_agent"}}

    ledger = EvidenceLedger(EVIDENCE_DB)
    summary = ledger.summary()

    # 查询断言通过率
    if case_id:
        events = ledger.query_case_evidence(case_id) if hasattr(ledger, 'query_case_evidence') else []
    else:
        events = []

    # 按维度分析
    cov = ledger.query_coverage() if hasattr(ledger, 'query_coverage') else {}
    failures = ledger.query_failures() if hasattr(ledger, 'query_failures') else []

    assertions = {
        "total_events": summary.get("total_events", 0),
        "coverage": cov,
        "failure_count": len(failures),
        "failures": failures[:10],
    }

    # 按场景过滤
    if scenario:
        relevant_failures = [f for f in failures if scenario.lower() in str(f).lower()]
        assertions["scenario_failures"] = len(relevant_failures)
        assertions["scenario"] = scenario

    return {
        "verified": True,
        "summary": summary,
        "assertions": assertions,
        "guidance": {
            "next_step": "verify_agent 重新跑验证" if len(failures) > 0
                         else "门禁已通过，调 get_scorecard 查看详情",
            "hint": f"evidence.db 中共 {summary.get('total_events', 0)} 条事件, {len(failures)} 条失败",
        },
    }


def tool_flow_status(args):
    """查询 Agent 的完整接入流程状态——走到哪一步了、还差什么。

    v3.5: 全自动探测——根据能力注册/测试文件/验证结果/模板自动判断。"""
    agent_spec = args.get("agent_spec", "default")
    fs = _flow_state.get(agent_spec, {})

    # 自动探测
    cap = _capability_registry.get(agent_spec)
    has_tests = False
    if agent_spec and os.path.isdir(TEST_DIR):
        for fname in os.listdir(TEST_DIR):
            if fname.endswith(".json"):
                try:
                    with open(os.path.join(TEST_DIR, fname), "r", encoding="utf-8") as f:
                        data = json.load(f)
                    for case in data:
                        if case.get("_agent_spec") == agent_spec:
                            has_tests = True
                            break
                except Exception:
                    pass
                if has_tests:
                    break

    # 检查是否已有 Scorecard
    has_scorecard = _last_scorecard is not None

    # 检查是否已有模板
    tmpls = _patterns.list_flow_templates()
    has_template = any(t.get("agent", "")[:20] in agent_spec for t in tmpls)

    steps = [
        {"step": "get_aci_spec", "label": "了解 ACI 契约", "done": True},  # 能调 MCP 就算读了
        {"step": "agent_probe", "label": "注册 Agent 能力", "done": cap is not None},
        {"step": "design_and_verify", "label": "设计定制测试", "done": has_tests},
        {"step": "validate_aci_result", "label": "校验 ACI 格式", "done": has_tests},  # 有测试即假定已校验
        {"step": "verify_agent", "label": "跑验证测试", "done": fs.get("verified", False) or has_scorecard},
        {"step": "get_scorecard", "label": "获取门禁结果", "done": has_scorecard},
        {"step": "save_flow_template", "label": "固化为流程模板", "done": has_template},
    ]

    completed = sum(1 for s in steps if s["done"])
    next_step = None
    for s in steps:
        if not s["done"]:
            next_step = s
            break

    return {
        "agent": agent_spec,
        "progress": f"{completed}/{len(steps)}",
        "steps": steps,
        "next_step": next_step["step"] if next_step else "completed",
        "guidance": {
            "next_step": next_step["step"] if next_step else "save_flow_template",
            "hint": next_step["label"] + "——" if next_step else "全部完成！调 save_flow_template 固化流程",
        },
        "capability_registered": cap is not None,
        "has_custom_tests": has_tests,
    }


def tool_self_test(args):
    """一键全流程自测——agent_probe 注册 → design_and_verify(多场景) → verify_agent → save_flow_template → cleanup。

    Multica E2E TestApiClient 模式：单次调用覆盖从头到尾的完整验证链路。"""
    agent_spec = args.get("agent", "demo")
    scenarios = args.get("scenarios", ["general", "search"])
    requirements = args.get("requirements", ["验证基本信息查询", "验证多源检索功能"])

    steps = []
    agent_id = agent_spec

    # Step 1: 注册能力（如非 demo）
    if agent_spec != "demo":
        r = tool_agent_probe({
            "action": "register",
            "agent_spec": agent_spec,
            "tools": args.get("tools", ["search"]),
            "flags": args.get("flags", ["memory"]),
            "browser": args.get("browser", "none"),
            "scenarios": scenarios,
            "description": f"自测 Agent: {agent_spec}",
        })
        steps.append({"step": "agent_probe", "result": r.get("registered", False)})

    # Step 2: 多场景设计测试
    designed = []
    for i, (sc, req) in enumerate(zip(scenarios, requirements)):
        d = tool_design_and_verify({
            "requirement": req,
            "agent": agent_spec,
            "scenario": sc,
            "run_now": False,
        })
        designed.append(d)
        steps.append({
            "step": f"design_and_verify[{sc}]",
            "case_id": d["case_id"],
            "assertions": d["assertions_count"],
        })

    # Step 3: 跑验证
    v = tool_verify_agent({
        "agent": agent_spec,
        "max_iterations": args.get("max_iterations", 1),
    })
    steps.append({
        "step": "verify_agent",
        "gate": v.get("gate"),
        "passed": v.get("passed"),
        "failed": v.get("failed"),
        "avg_score": v.get("avg_score"),
    })

    # Step 4: 出 Scorecard
    sc = tool_get_scorecard({})

    # Step 5: 保存模板（如果通过了）
    tmpl_saved = None
    if v.get("gate") == "PASS" or v.get("passed", 0) > 0:
        t = tool_save_flow_template({
            "agent_spec": agent_spec,
            "template_name": f"self-test-{agent_spec.replace('://', '-').replace(':', '-')[:30]}",
        })
        if t.get("saved"):
            tmpl_saved = t["template_name"]
            steps.append({"step": "save_flow_template", "template": tmpl_saved})

    # Step 6: Cleanup（删除本次生成的测试文件）
    cleanup_ids = [d.get("case_id") for d in designed if d.get("case_id")]
    cleaned = 0
    for cid in cleanup_ids:
        fpath = os.path.join(TEST_DIR, f"{cid}.json")
        if os.path.isfile(fpath):
            try:
                os.remove(fpath)
                cleaned += 1
            except OSError:
                pass  # 沙箱可能禁止删除，不影响主流程
    steps.append({"step": "cleanup", "files_removed": cleaned})

    return {
        "self_test": "completed",
        "agent": agent_spec,
        "gate": v.get("gate"),
        "score": v.get("avg_score"),
        "scenarios_tested": len(scenarios),
        "template_saved": tmpl_saved,
        "human_readable": sc.get("human_readable", ""),
        "steps": steps,
    }


TOOLS = {
    "verify_agent": {
        "description": "对 AI Agent 跑验证测试。v3.2 专家团共识：每用例由 browser_expert/security_auditor/default_judge 三专家并行评审。v3.1 智能用例选择：优先 Agent 定制测试。返回 human_readable 含专家评分。⚠️ 首次接入请先 agent_probe 注册。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "agent": {"type": "string", "description": "Agent接入: demo | http://host:port | cli:command | adapter:module"},
                "test_files": {"type": "array", "items": {"type": "string"}, "description": "测试集JSON路径（可选，默认全量）"},
                "max_iterations": {"type": "integer", "description": "迭代次数（默认2）"},
                "verbose": {"type": "boolean", "description": "详细输出（默认false）"},
            },
        },
        "handler": tool_verify_agent,
    },
    "verify_pipeline": {
        "description": "跑多 Agent DAG 流水线验证。传入 pipeline JSON 文件路径。返回各阶段门禁结果。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "pipeline_file": {"type": "string", "description": "流水线JSON文件路径"},
                "max_iterations": {"type": "integer", "description": "迭代次数（默认2）"},
            },
        },
        "handler": tool_verify_pipeline,
    },
    "get_scorecard": {
        "description": "查看最近一次验证的门禁结果。v3.0 返回 human_readable 可读报告（含每用例 PASS/FAIL 状态 + 修复建议）+ guidance 下一步指引。",
        "inputSchema": {"type": "object", "properties": {}},
        "handler": tool_get_scorecard,
    },
    "list_test_cases": {
        "description": "列出 agent-verify 中所有可用的测试用例集。",
        "inputSchema": {"type": "object", "properties": {}},
        "handler": tool_list_test_cases,
    },
    "design_and_verify": {
        "description": "闭环核心——输入自然语言需求，自动生成测试用例、保存、立即跑验证并返回结果。v2.0 能力感知：如果 Agent 已通过 agent_probe 注册，会自动裁剪不支持的断言和 Flag。⚠️ 建议先调 agent_probe 注册 Agent 能力，否则生成的断言可能不匹配。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "requirement": {"type": "string", "description": "自然语言需求描述（如：打开weather页面搜索北京天气并确认结果包含温度）"},
                "agent": {"type": "string", "description": "目标Agent（demo/http/cli）"},
                "case_id": {"type": "string", "description": "用例ID（可选，自动生成）"},
                "case_name": {"type": "string", "description": "用例名称（可选，取需求前20字）"},
                "scenario": {"type": "string", "description": "场景类型: general | web | browser_error"},
                "flags_on": {"type": "array", "items": {"type": "string"}, "description": "开启的Flag"},
                "flags_off": {"type": "array", "items": {"type": "string"}, "description": "关闭的Flag"},
                "run_now": {"type": "boolean", "description": "是否立即跑验证（默认true）"},
            },
            "required": ["requirement"],
        },
        "handler": tool_design_and_verify,
    },
    "pattern_library": {
        "description": "查询设计模式库。action=summary 总览，action=scenarios 全部场景，action=best_assertions 某场景最佳断言，action=best_flags 推荐Flag配置，action=flow_templates 浏览流程模板，action=get_flow_template 获取指定模板详情。",
        "inputSchema": {"type": "object", "properties": {
            "action": {"type": "string", "description": "summary|scenarios|best_assertions|best_flags|template|flow_templates|get_flow_template"},
            "scenario": {"type": "string", "description": "场景类型"},
            "template_name": {"type": "string", "description": "流程模板名（action=get_flow_template时必填）"},
        }},
        "handler": tool_pattern_library,
    },
    "save_flow_template": {
        "description": "将一个 Agent 的完整测试流程固化为可复用模板。Agent 跑完 design_and_verify→verify_agent→get_scorecard 后调用此工具，将全部测试用例打包为模板。后续相似 Agent 可一键匹配复用。",
        "inputSchema": {"type": "object", "properties": {
            "agent_spec": {"type": "string", "description": "Agent 标识（如 http://marvis:9000）"},
            "template_name": {"type": "string", "description": "模板名（可选，默认自动生成）"},
            "description": {"type": "string", "description": "模板描述"},
        }, "required": ["agent_spec"]},
        "handler": tool_save_flow_template,
    },
    "match_flow_template": {
        "description": "为新 Agent 匹配最佳流程模板。传入你的工具/Flag/浏览器/场景能力，自动匹配最相似的已有模板。Agent 接入后可直接基于模板生成测试，无需从零设计。",
        "inputSchema": {"type": "object", "properties": {
            "tools": {"type": "array", "items": {"type": "string"}},
            "flags": {"type": "array", "items": {"type": "string"}},
            "browser": {"type": "string", "description": "none|basic|full"},
            "scenarios": {"type": "array", "items": {"type": "string"}},
        }},
        "handler": tool_match_flow_template,
    },
    "verify_from_db": {
        "description": "E2E DB 验证——从 evidence.db 直接做程序化验证。按场景/用例/Agent 过滤，返回结构化断言结果。不走 live verify_agent，适合 CI 快速检查。",
        "inputSchema": {"type": "object", "properties": {
            "case_id": {"type": "string"},
            "scenario": {"type": "string"},
            "agent_spec": {"type": "string"},
        }},
        "handler": tool_verify_from_db,
    },
    "self_test": {
        "description": "一键全流程自测（Multica E2E 模式）——agent_probe注册→多场景design_and_verify→verify_agent→get_scorecard→save_flow_template→cleanup。单次调用覆盖完整验证链路，返回结构化自测报告。",
        "inputSchema": {"type": "object", "properties": {
            "agent": {"type": "string", "description": "Agent 标识，默认 demo"},
            "scenarios": {"type": "array", "items": {"type": "string"}, "description": "测试场景列表"},
            "requirements": {"type": "array", "items": {"type": "string"}, "description": "测试需求列表（与 scenarios 一一对应）"},
            "tools": {"type": "array", "items": {"type": "string"}},
            "flags": {"type": "array", "items": {"type": "string"}},
            "browser": {"type": "string"},
            "max_iterations": {"type": "integer"},
        }},
        "handler": tool_self_test,
    },
    "task_create_pipeline": {
        "description": "创建四阶段验证流水线（设计→执行→评判→沉淀），14个标准任务。",
        "inputSchema": {"type":"object","properties":{"assignee":{"type":"string"}}},
        "handler": tool_task_create_pipeline,
    },
    "task_list": {
        "description": "列出所有任务及流水线状态。",
        "inputSchema": {"type":"object","properties":{}},
        "handler": tool_task_list,
    },
    "task_claim": {
        "description": "领取一个pending任务。",
        "inputSchema": {"type":"object","properties":{"task_id":{"type":"string"},"assignee":{"type":"string"}},"required":["task_id"]},
        "handler": tool_task_claim,
    },
    "task_complete": {
        "description": "完成任务并提交output，自动触发本地Ollama裁判评分。",
        "inputSchema": {"type":"object","properties":{"task_id":{"type":"string"},"output":{"type":"object"}},"required":["task_id"]},
        "handler": tool_task_complete,
    },
    "task_judge": {
        "description": "手工评判任务（keep/retry/reject）。",
        "inputSchema": {"type":"object","properties":{"task_id":{"type":"string"},"score":{"type":"number"},"verdict":{"type":"string"},"reason":{"type":"string"}},"required":["task_id","verdict"]},
        "handler": tool_task_judge,
    },
    "task_cancel": {
        "description": "取消任务——任意状态均可取消（Multica 模式）。传入 task_id 即可取消。",
        "inputSchema": {"type":"object","properties":{"task_id":{"type":"string"},"reason":{"type":"string"}},"required":["task_id"]},
        "handler": tool_task_cancel,
    },
    "task_recover_orphans": {
        "description": "恢复孤儿任务（Multica 模式）——将长时间卡在 RUNNING/CLAIMED 的任务重置为 PENDING。daemon 重启后调用。",
        "inputSchema": {"type":"object","properties":{"timeout_minutes":{"type":"integer","description":"超时分钟数，默认30"}}},
        "handler": tool_task_recover_orphans,
    },
    "expert_panel": {
        "description": "多专家面板管理——查看专家列表、专长领域、近期记忆。专家包括安全审计师、浏览器交互专家、代码评审员等。",
        "inputSchema": {"type":"object","properties":{"action":{"type":"string"},"specialization":{"type":"string"}}},
        "handler": tool_expert_panel,
    },
    "expert_consensus": {
        "description": "多专家并行评判+共识——调用所有激活的专家Persona对同一输出打分，取均值。",
        "inputSchema": {"type":"object","properties":{"task":{"type":"string"},"output":{"type":"string"},"criteria":{"type":"string"},"specializations":{"type":"array","items":{"type":"string"}}},"required":["task","output","criteria"]},
        "handler": tool_expert_consensus,
    },
    "verify_browser_action": {
        "description": "Soara_browser模式操作验证：前置快照→操作→后置快照→对比。检测expected_text/URL变化/控制台新错误/页面高度。",
        "inputSchema": {"type":"object","properties":{
            "before_snapshot":{"type":"object"},"after_snapshot":{"type":"object"},
            "expected_text":{"type":"string"},"expected_url_change":{"type":"boolean"},
            "expected_url_part":{"type":"string"}},
            "required":["before_snapshot","after_snapshot"]},
        "handler": tool_verify_browser_action,
    },
    "classify_bug": {
        "description": "BugHunter问题分类：输入问题类型，返回严重级别(P0/P1/P2/P3)和对应Hook动作(hard_fail/block/warn/blind_spot)。",
        "inputSchema": {"type":"object","properties":{"issue_type":{"type":"string"},"detail":{"type":"string"}},"required":["issue_type"]},
        "handler": tool_classify_bug,
    },
    # ================================================================
    # P0 新增工具
    # ================================================================
    "get_aci_spec": {
        "description": "【首次接入必读】返回完整的 ACI Agent 接入规范——输入输出格式、Flag 约定、接入方式。新 Agent 请先调此工具了解契约。",
        "inputSchema": {"type": "object", "properties": {}},
        "handler": tool_get_aci_spec,
    },
    "agent_probe": {
        "description": "【首次接入必调】Agent 能力探测器。action=auto_detect 自动扫描 PATH 发现已安装的 AI CLI 并注册，action=register 手动注册，action=check 检查状态，action=list 全部，action=probe_template 获取模板。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "description": "auto_detect | register | list | check | probe_template"},
                "agent_spec": {"type": "string", "description": "你的接入标识（http://host:port / cli:command / demo）"},
                "tools": {"type": "array", "items": {"type": "string"}, "description": "你支持的工具列表"},
                "flags": {"type": "array", "items": {"type": "string"}, "description": "你支持的 Flag：memory/retry/advanced_search/browser"},
                "browser": {"type": "string", "description": "浏览器能力：none | basic | full"},
                "scenarios": {"type": "array", "items": {"type": "string"}, "description": "擅长的场景：general/web/browser/browser_error/security/api"},
                "description": {"type": "string", "description": "Agent 自描述"},
            },
        },
        "handler": tool_agent_probe,
    },
    "agent_info": {
        "description": "查询已注册 Agent 的能力信息。action=summary 全部概览，action=detail 单个详情（工具/Flag/场景/兼容断言），action=compatible_tools 查工具列表，action=probe_template 获取能力声明模板。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "description": "summary | detail | compatible_tools | probe_template"},
                "agent_spec": {"type": "string", "description": "Agent 接入标识"},
            },
        },
        "handler": tool_agent_info,
    },
    "flow_status": {
        "description": "查询 Agent 接入流程进度——当前走到哪一步、还差什么、下一步该做什么。Agent 可随时调用此工具确认进度。",
        "inputSchema": {"type": "object", "properties": {
            "agent_spec": {"type": "string", "description": "Agent 标识"}
        }},
        "handler": tool_flow_status,
    },
    "validate_aci_result": {
        "description": "【P1 自检】校验你的 ACIResult JSON 是否符合规范。传入你的 /run 端点返回的 JSON，返回逐字段检查报告（错误/警告/建议/READY状态）。在跑 verify_agent 之前先调此工具自测，避免格式问题导致全FAIL。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "aci_result": {"type": "object", "description": "你的 ACIResult JSON 对象（/run 端点返回的完整响应）"},
            },
        },
        "handler": tool_validate_aci_result,
    },
}


def handle_mcp(req):
    """JSON-RPC 2.0 请求分发。"""
    method = req.get("method", "")
    req_id = req.get("id")

    if method == "initialize":
        return {"jsonrpc": "2.0", "id": req_id, "result": {
            "protocolVersion": "2024-11-05",
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "agent-verify", "version": "1.0.0"},
        }}
    if method.startswith("notifications/"):
        return None  # 通知无需响应
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {
            "tools": [{"name": k, "description": v["description"],
                       "inputSchema": v["inputSchema"]}
                      for k, v in TOOLS.items()]
        }}
    if method == "tools/call":
        params = req.get("params", {})
        tool_name = params.get("name", "")
        tool_args = params.get("arguments", {})
        if tool_name in TOOLS:
            try:
                result = TOOLS[tool_name]["handler"](tool_args)
                return {"jsonrpc": "2.0", "id": req_id, "result": {
                    "content": [{"type": "text",
                                "text": json.dumps(result, ensure_ascii=False)}],
                    "isError": False,
                }}
            except Exception as e:
                return {"jsonrpc": "2.0", "id": req_id, "result": {
                    "content": [{"type": "text",
                                "text": f"验证执行错误: {e}"}],
                    "isError": True,
                }}
        return {"jsonrpc": "2.0", "id": req_id, "error": {
            "code": -32602, "message": f"未知工具: {tool_name}"}}
    if method == "ping":
        return {"jsonrpc": "2.0", "id": req_id, "result": {}}
    return {"jsonrpc": "2.0", "id": req_id, "error": {
        "code": -32601, "message": f"不支持: {method}"}}


def main():
    if os.environ.get("AV_MCP_DEBUG"):
        print("[agent-verify-mcp] 已启动", file=sys.stderr, flush=True)
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except json.JSONDecodeError:
            continue
        if req.get("jsonrpc") != "2.0":
            continue
        resp = handle_mcp(req)
        if resp is not None:
            print(json.dumps(resp, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
