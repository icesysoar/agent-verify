"""测试知识仓库——Obsidian Wiki 兼容格式。

每次验证运行后自动沉淀：
  1. 用例详情 → wiki/test-cases/{case_id}.md
  2. 运行历史 → wiki/history/{date}-{agent}.md
  3. 标准索引 → wiki/test-standards/INDEX.md
  4. 质量趋势 → wiki/quality-trends.md

设计理念：验证跑得越多，知识库越丰富，design_and_verify 越聪明。
"""

import os
import json
from datetime import datetime
from typing import Any, Dict, List, Optional


class KnowledgeRepo:
    """测试知识仓库——Obsidian Wiki 格式。"""

    def __init__(self, wiki_dir: str):
        self.wiki_dir = wiki_dir
        self._ensure_dirs()

    def _ensure_dirs(self):
        for d in ["test-cases", "history", "test-standards"]:
            os.makedirs(os.path.join(self.wiki_dir, d), exist_ok=True)

    # ================================================================
    # 用例沉淀
    # ================================================================

    def save_case(self, case_id: str, case_name: str, requirement: str,
                  assertions: List[Dict], acceptance: str,
                  flags_on: List[str] = None, flags_off: List[str] = None,
                  scenario: str = "general", source_agent: str = "unknown"):
        """将一个测试用例沉淀为 Wiki 页面，含 YAML frontmatter。"""
        case_path = os.path.join(self.wiki_dir, "test-cases", f"{case_id}.md")
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        assertion_detail = ""
        for a in assertions:
            t = a.get("type", "?")
            v = a.get("expected", a.get("count", a.get("dimension", "?")))
            assertion_detail += f"  - [[{t}]]: {v}\n"

        f_on = ", ".join(flags_on or [])
        f_off = ", ".join(flags_off or [])

        content = f"""---
case_id: "{case_id}"
case_name: "{case_name}"
scenario: "{scenario}"
source_agent: "{source_agent}"
created: "{now}"
flags_on: [{f_on}]
flags_off: [{f_off}]
assertions_count: {len(assertions)}
tags: [test-case, {scenario}]
---

# {case_id} — {case_name}

## 测试需求
{requirement}

## 断言清单
{assertion_detail}

## 验收标准
{acceptance}

## 场景标签
- 类型: `{scenario}`
- Flag: 开 [{f_on}] 关 [{f_off}]
- 来源 Agent: {source_agent}

## 相关用例
```dataview
LIST FROM "test-cases"
WHERE scenario = "{scenario}" AND file.name != "{case_id}"
```
"""
        with open(case_path, "w", encoding="utf-8") as f:
            f.write(content)
        return case_path

    # ================================================================
    # 运行历史
    # ================================================================

    def save_run_history(self, agent_spec: str, records: List[Dict],
                         scorecard: Dict):
        """保存一次完整验证运行的历史记录。"""
        today = datetime.now().strftime("%Y-%m-%d")
        time_str = datetime.now().strftime("%H-%M-%S")
        agent_short = agent_spec.split(":")[-1][:20].replace("/", "_")
        hist_path = os.path.join(self.wiki_dir, "history",
                                 f"{today}-{agent_short}-{time_str}.md")

        passed = sum(1 for r in records if r.get("assert_pass"))
        total = len(records)
        quality = scorecard.get("quality_score", 0)

        content = f"""---
date: "{today}"
agent: "{agent_spec}"
total_cases: {total}
passed: {passed}
failed: {total - passed}
gate: "{scorecard.get('gate', '?')}"
quality_score: {quality}
hard_fails: {scorecard.get('hard_fails', 0)}
soft_fails: {scorecard.get('soft_fails', 0)}
blind_spots: {scorecard.get('blind_spots', 0)}
adl_violations: {scorecard.get('adl_violations', 0)}
tags: [run-history, {scorecard.get('gate', 'unknown').lower()}]
---

# 验证运行 {today} {time_str}

## 摘要
- Agent: `{agent_spec}`
- 门禁: **{scorecard.get('gate', '?')}**
- 质量分: **{quality:.0f}**
- 断言: {passed}/{total} 通过

## 逐例结果
"""

        for r in records:
            sid = r.get("case", {}).id if hasattr(r.get("case", {}), "id") else r.get("case_id", "?")
            sv = r.get("supervisor", {})
            sc = r.get("scorecard", {})
            content += f"\n### {sid}\n"
            content += f"- 断言: {'PASS' if r.get('assert_pass') else 'FAIL'}\n"
            if sv and hasattr(sv, 'verdict'):
                content += f"- 裁判: {sv.verdict} ({sv.score:.0f})\n"
            elif isinstance(sv, dict):
                content += f"- 裁判: {sv.get('verdict','?')} ({sv.get('score',0):.0f})\n"
            if sc:
                hf = sc.get("hard_fails", 0)
                content += f"- 硬缺陷: {hf}\n"
            iters = r.get("iterations", 0)
            if iters:
                content += f"- 迭代: {iters} 轮\n"

        with open(hist_path, "w", encoding="utf-8") as f:
            f.write(content)
        return hist_path

    # ================================================================
    # 标准索引
    # ================================================================

    def update_index(self, all_cases: List[Dict]):
        """更新测试标准索引，按场景分类。"""
        index_path = os.path.join(self.wiki_dir, "test-standards", "INDEX.md")

        by_scenario: Dict[str, List[Dict]] = {}
        for c in all_cases:
            s = c.get("scenario", "general")
            by_scenario.setdefault(s, []).append(c)

        content = f"""---
updated: "{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}"
total_cases: {len(all_cases)}
scenario_types: {len(by_scenario)}
tags: [index, test-standards]
---

# 测试标准索引

## 场景分布

"""
        for scenario, cases in sorted(by_scenario.items()):
            content += f"### {scenario} ({len(cases)} 用例)\n"
            for c in cases[:10]:
                cid = c.get("case_id") or c.get("id", "?")
                cname = c.get("case_name") or c.get("name", "?")
                content += f"- [[{cid}]] — {cname}\n"
            content += "\n"

        # 从历史提取常用断言模式
        content += "## 常用断言模板\n\n"
        patterns = _extract_assertion_patterns(all_cases)
        for pattern, count in sorted(patterns.items(), key=lambda x: -x[1])[:10]:
            content += f"- `{pattern}` — 使用 {count} 次\n"

        with open(index_path, "w", encoding="utf-8") as f:
            f.write(content)
        return index_path


def _extract_assertion_patterns(cases: List[Dict]) -> Dict[str, int]:
    """从历史用例中提取断言签名模式。"""
    patterns: Dict[str, int] = {}
    for c in cases:
        assertions = c.get("assertions", [])
        # 生成模式签名：type1+type2+...
        sig = "+".join(a.get("type", "") for a in assertions[:6])
        if sig:
            patterns[sig] = patterns.get(sig, 0) + 1
    return patterns
