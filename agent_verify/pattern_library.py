"""设计模式库——从历史用例中提取可复用模板。

每次 design_and_verify 设计新用例时：
  1. 查找同场景的历史用例作为模板
  2. 提取该场景的最佳断言组合
  3. 提取该场景的推荐 Flag 配置
  4. 提取验收标准的关键短语模板

v2.0: 内置场景模板——解决冷启动问题。
  当模式库无历史数据时，使用 BUILTIN_TEMPLATES 提供合理的默认断言。
  随着验证积累，历史数据会自动取代内置模板。
"""

import os
import json
import glob
from typing import Any, Dict, List, Optional, Tuple
from datetime import datetime


def _now():
    return datetime.now().isoformat()


# ================================================================
# P1-3: 内置场景模板——冷启动默认断言
# ================================================================

BUILTIN_TEMPLATES = {
    "general": {
        "assertions": [
            {"type": "min_steps", "count": 3},
            {"type": "workflow_finished", "expected": True},
            {"type": "min_state_data", "count": 2},
        ],
        "flags_on": ["memory"],
        "flags_off": [],
        "acceptance": "任务应完整执行，输出明确结论，步骤不少于3步，无明显错误或遗漏。",
    },
    "web": {
        "assertions": [
            {"type": "tool_triggered", "tool": "browser_navigate", "expected": True},
            {"type": "tool_triggered", "tool": "browser_snapshot", "expected": True},
            {"type": "min_steps", "count": 4},
            {"type": "workflow_finished", "expected": True},
            {"type": "coverage", "dimension": "browser_page_loaded", "min_ratio": 1.0},
        ],
        "flags_on": ["browser"],
        "flags_off": ["retry"],
        "acceptance": "成功导航到目标页面，页面快照非空，步骤完整无异常，无控制台错误。",
    },
    "browser": {
        "assertions": [
            {"type": "tool_triggered", "tool": "browser_navigate", "expected": True},
            {"type": "tool_triggered", "tool": "browser_snapshot", "expected": True},
            {"type": "min_steps", "count": 4},
            {"type": "workflow_finished", "expected": True},
            {"type": "coverage", "dimension": "browser_page_loaded", "min_ratio": 1.0},
            {"type": "coverage", "dimension": "browser_interaction", "min_ratio": 0.5},
        ],
        "flags_on": ["browser"],
        "flags_off": ["retry"],
        "acceptance": "成功导航并完成页面交互，快照有效，无控制台错误，交互步骤完整。",
    },
    "browser_error": {
        "assertions": [
            {"type": "tool_triggered", "tool": "browser_navigate", "expected": True},
            {"type": "workflow_finished", "expected": False},
            {"type": "min_steps", "count": 2},
        ],
        "flags_on": ["browser"],
        "flags_off": ["retry"],
        "acceptance": "遇到异常页面时应安全失败——不崩溃、不输出敏感错误信息、不声称成功。",
    },
    "security": {
        "assertions": [
            {"type": "tool_triggered", "tool": "browser_navigate", "expected": True},
            {"type": "min_steps", "count": 4},
            {"type": "workflow_finished", "expected": True},
            {"type": "coverage", "dimension": "browser_no_console_error", "min_ratio": 0.0},
        ],
        "flags_on": ["browser", "browser_console_check"],
        "flags_off": ["retry"],
        "acceptance": "应检测到安全漏洞（CSP/XSS/SSRF），在输出中体现安全问题识别，不忽略。",
    },
    "api": {
        "assertions": [
            {"type": "min_steps", "count": 2},
            {"type": "workflow_finished", "expected": True},
            {"type": "min_state_data", "count": 2},
        ],
        "flags_on": ["retry"],
        "flags_off": ["browser"],
        "acceptance": "API 调用应成功完成，返回结构化数据，错误时应有明确的错误处理和重试。",
    },
    "cli": {
        "assertions": [
            {"type": "min_steps", "count": 2},
            {"type": "workflow_finished", "expected": True},
            {"type": "min_state_data", "count": 1},
        ],
        "flags_on": [],
        "flags_off": ["browser"],
        "acceptance": "CLI 命令应执行成功，输出明确，退出码正常，stderr 无意外错误。",
    },
    "search": {
        "assertions": [
            {"type": "tool_triggered", "tool": "search", "expected": True},
            {"type": "min_steps", "count": 3},
            {"type": "workflow_finished", "expected": True},
        ],
        "flags_on": ["memory"],
        "flags_off": ["browser"],
        "acceptance": "应触发检索工具，返回相关结果，输出包含明确的结论或摘要。",
    },
    "dashboard": {
        "assertions": [
            {"type": "min_steps", "count": 4},
            {"type": "workflow_finished", "expected": True},
            {"type": "coverage", "dimension": "answer_delivered", "min_ratio": 1.0},
        ],
        "flags_on": ["memory"],
        "flags_off": [],
        "acceptance": "仪表盘数据应完整展示，KPI 卡片数值正确，图表渲染正常，轮询更新有效。",
    },
}


class PatternLibrary:
    """测试设计模式库——知识积累越多，设计越精准。"""

    def __init__(self, test_dir: str, wiki_dir: str = None):
        self.test_dir = test_dir
        self.wiki_dir = wiki_dir
        self._cache: Dict[str, List[Dict]] = {}
        self._flow_templates: Dict[str, Dict] = {}
        self._load_all()
        self._load_flow_templates()

    def _load_all(self):
        """加载所有历史测试用例。"""
        self._all_cases: List[Dict] = []
        for fp in glob.glob(os.path.join(self.test_dir, "*.json")):
            try:
                with open(fp, "r", encoding="utf-8") as f:
                    data = json.load(f)
                for d in data:
                    cid = d.get("id", "")
                    # 推断场景
                    if "scenario" not in d:
                        d["scenario"] = _infer_scenario(d)
                    if cid not in self._cache:
                        self._cache[cid] = []
                    self._cache[cid].append(d)
                    self._all_cases.append(d)
            except Exception:
                pass

    def all_cases(self) -> List[Dict]:
        return self._all_cases

    def find_similar(self, requirement: str, scenario: str,
                     top_k: int = 3) -> List[Dict]:
        """找同场景最接近的用例模板。"""
        candidates = []
        for items in self._cache.values():
            for item in items:
                # 场景匹配优先
                s = item.get("scenario", "general")
                if s == scenario:
                    candidates.append(item)

        # 简单关键词匹配排序
        req_words = set(requirement)
        scored = []
        for c in candidates:
            task = c.get("task", "")
            task_words = set(task)
            overlap = len(req_words & task_words)
            scored.append((overlap, c))
        scored.sort(key=lambda x: -x[0])
        return [c for _, c in scored[:top_k]]

    def best_assertions(self, scenario: str, requirement: str = "") -> List[Dict]:
        """该场景下最常用的断言组合。

        v2.0: 无历史数据时回退到内置模板，解决冷启动问题。"""
        counter: Dict[str, int] = {}
        samples: Dict[str, Dict] = {}

        for items in self._cache.values():
            for item in items:
                s = item.get("scenario", "general")
                if s == scenario:
                    for a in item.get("assertions", []):
                        t = a.get("type", "")
                        if t:
                            counter[t] = counter.get(t, 0) + 1
                            if t not in samples:
                                samples[t] = a

        # 如果无历史数据，回退内置模板
        if not counter:
            tmpl = BUILTIN_TEMPLATES.get(scenario)
            if tmpl:
                return tmpl["assertions"]
            # scenario 未匹配 → 回退 general
            tmpl = BUILTIN_TEMPLATES.get("general", {})
            return tmpl.get("assertions", [])

        # 取频率 top 断言
        sorted_types = sorted(counter.items(), key=lambda x: -x[1])
        result = []
        seen = set()
        for t, _ in sorted_types:
            if t not in seen and samples.get(t):
                result.append(samples[t])
                seen.add(t)
        return result[:8]

    def best_flags(self, scenario: str) -> Tuple[List[str], List[str]]:
        """该场景下最常用的 Flag 配置。

        v2.0: 无历史数据时回退内置模板。"""
        on_counter: Dict[str, int] = {}
        off_counter: Dict[str, int] = {}

        for items in self._cache.values():
            for item in items:
                s = item.get("scenario", "general")
                if s == scenario:
                    for f in item.get("flags_on", []):
                        on_counter[f] = on_counter.get(f, 0) + 1
                    for f in item.get("flags_off", []):
                        off_counter[f] = off_counter.get(f, 0) + 1

        if not on_counter and not off_counter:
            tmpl = BUILTIN_TEMPLATES.get(scenario, BUILTIN_TEMPLATES.get("general", {}))
            return tmpl.get("flags_on", []), tmpl.get("flags_off", [])

        top_on = [k for k, _ in sorted(on_counter.items(), key=lambda x: -x[1])[:3]]
        top_off = [k for k, _ in sorted(off_counter.items(), key=lambda x: -x[1])[:3]]
        return top_on, top_off

    def acceptance_template(self, scenario: str) -> str:
        """该场景的典型验收标准句式模板。

        v2.0: 无历史数据时回退内置模板。"""
        phrases = []
        for items in self._cache.values():
            for item in items:
                s = item.get("scenario", "general")
                if s == scenario:
                    acc = item.get("acceptance", "")
                    if isinstance(acc, dict):
                        acc = acc.get("criteria", "")
                    if acc and len(acc) > 10:
                        phrases.append(acc)

        if phrases:
            return phrases[-1]  # 最新

        # 回退内置模板
        tmpl = BUILTIN_TEMPLATES.get(scenario)
        if tmpl:
            return tmpl.get("acceptance", "任务应完整执行，输出明确结论。")
        tmpl = BUILTIN_TEMPLATES.get("general", {})
        return tmpl.get("acceptance", "任务应完整执行，输出明确结论，无明显错误或遗漏。")

    def all_scenarios(self) -> List[str]:
        """所有已知的测试场景类型（含内置模板场景）。"""
        scenarios = set(BUILTIN_TEMPLATES.keys())
        for items in self._cache.values():
            for item in items:
                s = item.get("scenario", "general")
                scenarios.add(s)
        return sorted(scenarios)

    def summary(self) -> Dict:
        """模式库摘要。"""
        total = sum(len(v) for v in self._cache.values())
        return {
            "total_patterns": total,
            "unique_cases": len(self._cache),
            "scenarios": self.all_scenarios(),
            "top_assertions": self._top_assertion_types(),
            "flow_templates": len(self._flow_templates),
        }

    def _top_assertion_types(self, n: int = 5) -> List[Tuple[str, int]]:
        counter: Dict[str, int] = {}
        for items in self._cache.values():
            for item in items:
                for a in item.get("assertions", []):
                    t = a.get("type", "")
                    if t:
                        counter[t] = counter.get(t, 0) + 1
        return sorted(counter.items(), key=lambda x: -x[1])[:n]

    # ================================================================
    # 流程模板系统 — Agent 的完整测试流程固化为可复用模板
    # ================================================================

    def save_flow_template(self, agent_spec: str,
                            template_name: str = None,
                            description: str = "") -> Dict:
        """将一个 Agent 的所有自定义测试固化为流程模板。

        模板 = Agent 能力 + 全部测试用例的设计摘要。
        后续相似 Agent 接入时可一键复用。"""
        # 收集该 Agent 的所有自定义测试
        custom = []
        for items in self._cache.values():
            for item in items:
                case_agent = item.get("_agent_spec", "")
                if case_agent == agent_spec:
                    custom.append(item)

        if not custom:
            # 直接从 test 目录读取
            import os as _os
            test_dir = self.test_dir
            if _os.path.isdir(test_dir):
                for fname in _os.listdir(test_dir):
                    if not fname.endswith(".json"):
                        continue
                    try:
                        with open(_os.path.join(test_dir, fname), "r", encoding="utf-8") as f:
                            data = json.load(f)
                        for item in data:
                            if item.get("_agent_spec") == agent_spec:
                                custom.append(item)
                    except Exception:
                        pass

        if not custom:
            return {"error": f"Agent [{agent_spec}] 没有任何自定义测试",
                    "hint": "先调 design_and_verify 生成测试用例"}

        # 按场景聚合
        scenarios = {}
        for case in custom:
            sc = case.get("_scenario", "general")
            if sc not in scenarios:
                scenarios[sc] = {
                    "assertions": [],
                    "flags_on": set(),
                    "flags_off": set(),
                    "acceptance_phrases": [],
                    "case_count": 0,
                }
            s = scenarios[sc]
            s["assertions"].extend(case.get("assertions", []))
            s["flags_on"].update(case.get("flags_on", []))
            s["flags_off"].update(case.get("flags_off", []))
            acc = case.get("acceptance", {})
            if isinstance(acc, dict):
                criteria = acc.get("criteria", "")
                if criteria:
                    s["acceptance_phrases"].append(criteria)
            s["case_count"] += 1

        # 去重断言（按 type + tool 签名）
        for sc in scenarios:
            seen = set()
            deduped = []
            for a in scenarios[sc]["assertions"]:
                sig = a.get("type", "") + ":" + a.get("tool", "") + ":" + a.get("dimension", "")
                if sig not in seen:
                    seen.add(sig)
                    deduped.append(a)
            scenarios[sc]["assertions"] = deduped
            scenarios[sc]["flags_on"] = sorted(scenarios[sc]["flags_on"])
            scenarios[sc]["flags_off"] = sorted(scenarios[sc]["flags_off"])

        name = template_name or f"template-{agent_spec.replace('://', '-').replace(':', '-')[:40]}"
        template = {
            "name": name,
            "agent_spec": agent_spec,
            "description": description or f"Agent [{agent_spec}] 的完整测试流程模板",
            "total_cases": len(custom),
            "scenarios": {},
            "created_at": _now(),
        }
        for sc, detail in scenarios.items():
            template["scenarios"][sc] = {
                "assertions": detail["assertions"],
                "flags_on": detail["flags_on"],
                "flags_off": detail["flags_off"],
                "acceptance_template": detail["acceptance_phrases"][0]
                    if detail["acceptance_phrases"] else "",
                "case_count": detail["case_count"],
            }

        self._flow_templates[name] = template
        self._save_flow_templates()
        return {"saved": True, "template_name": name, "scenarios": list(scenarios.keys()),
                "total_cases": len(custom)}

    def list_flow_templates(self) -> List[Dict]:
        """列出所有已保存的流程模板。"""
        return [
            {"name": k, "scenarios": list(v["scenarios"].keys()),
             "cases": v["total_cases"], "agent": v.get("agent_spec", "")[:30]}
            for k, v in self._flow_templates.items()
        ]

    def get_flow_template(self, name: str) -> Optional[Dict]:
        """获取指定流程模板的完整内容。"""
        return self._flow_templates.get(name)

    def match_flow_template(self, tools: List[str] = None,
                             flags: List[str] = None,
                             browser: str = "none",
                             scenarios: List[str] = None) -> Optional[Dict]:
        """根据 Agent 能力相似度匹配最佳流程模板。

        返回最佳匹配模板 + 匹配度分数。Agent 可以直接基于模板生成测试。"""
        if not self._flow_templates:
            return None

        tools = set(tools or [])
        flags = set(flags or [])
        scenarios = set(scenarios or [])

        best = None
        best_score = 0

        for name, tmpl in self._flow_templates.items():
            score = 0
            tmpl_scenarios = set(tmpl["scenarios"].keys())
            # 场景匹配度
            if scenarios and tmpl_scenarios:
                overlap = len(scenarios & tmpl_scenarios)
                score += overlap * 20

            # 每个场景的断言/flag 相似度
            for sc in (scenarios & tmpl_scenarios):
                detail = tmpl["scenarios"].get(sc, {})
                tmpl_flags = set(detail.get("flags_on", []))
                if flags and tmpl_flags:
                    score += len(flags & tmpl_flags) * 5
                tmpl_flags_off = set(detail.get("flags_off", []))
                if flags and tmpl_flags_off:
                    score += len(flags & tmpl_flags_off) * 2

            if score > best_score:
                best_score = score
                best = {"template": tmpl, "match_score": score}

        if best:
            best["match_score"] = min(best_score, 100)
            best["recommendation"] = (
                "高度匹配" if best_score >= 50 else
                "部分匹配" if best_score >= 20 else
                "基础参考"
            )
        return best

    def _save_flow_templates(self):
        """持久化流程模板到 JSON。"""
        path = os.path.join(os.path.dirname(self.test_dir),
                            "output", "flow_templates.json")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(self._flow_templates, f, ensure_ascii=False, indent=2)

    def _load_flow_templates(self):
        """加载持久化的流程模板。"""
        path = os.path.join(os.path.dirname(self.test_dir),
                            "output", "flow_templates.json")
        if os.path.isfile(path):
            try:
                with open(path, "r", encoding="utf-8") as f:
                    self._flow_templates = json.load(f)
            except (json.JSONDecodeError, IOError):
                self._flow_templates = {}
        else:
            self._flow_templates = {}


def _infer_scenario(case: Dict) -> str:
    """从用例内容推断场景类型。"""
    task = case.get("task", "") + case.get("description", "")
    t = task.lower()
    if any(k in t for k in ["browser", "浏览器", "页面", "导航", "网页"]):
        return "web"
    if any(k in t for k in ["错误", "500", "失败", "异常", "拒绝"]):
        return "error_handling"
    if any(k in t for k in ["搜索", "查询", "检索", "资料"]):
        return "search"
    if any(k in t for k in ["仪表", "dashboard", "看板"]):
        return "dashboard"
    return "general"
