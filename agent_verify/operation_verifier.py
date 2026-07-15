"""浏览器操作验证器——借鉴 Soara_browser verifyAction 模式。

核心协议：
  1. snapshot_before → 操作前快照
  2. execute_action → 执行操作
  3. snapshot_after  → 操作后快照
  4. verify         → 对比验证

验证维度：
  - expected_text 是否出现
  - URL 是否按预期变化
  - confidence = matched / total
  - confidence < 0.5 → BLOCK
"""

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple


@dataclass
class BrowserSnapshot:
    """页面快照。"""
    url: str = ""
    title: str = ""
    body_text: str = ""
    element_count: int = 0
    console_errors: List[str] = field(default_factory=list)
    network_errors: List[Dict] = field(default_factory=list)
    broken_images: int = 0
    scroll_height: int = 0
    overflow_elements: int = 0

    @classmethod
    def from_agent_trace(cls, trace: Dict) -> "BrowserSnapshot":
        """从 Agent 的 browser_trace 提取快照。"""
        pages = trace.get("pages_visited", [])
        last_page = pages[-1] if pages else {}
        return cls(
            url=last_page.get("url", ""),
            title=last_page.get("title", ""),
            body_text=trace.get("snapshots", [{}])[-1].get("aria_elements", "text"),
            element_count=trace.get("snapshots", [{}])[-1].get("aria_elements", 0),
            console_errors=trace.get("console_errors", []),
            network_errors=trace.get("network_errors", []),
        )


@dataclass
class VerificationResult:
    """操作验证结果。"""
    verified: bool
    confidence: float         # 0.0 - 1.0
    checks: List[Dict]        # 每项检查的详情
    before_url: str = ""
    after_url: str = ""

    def to_hook_result(self) -> str:
        """转为 Hook 消息。"""
        checks_str = "; ".join(
            f"{'✓' if c['passed'] else '✗'} {c['name']}" for c in self.checks)
        if self.verified:
            return f"操作验证通过 (confidence={self.confidence:.0%}): {checks_str}"
        return f"操作验证失败 (confidence={self.confidence:.0%}): {checks_str}"


def verify_action(before: BrowserSnapshot, after: BrowserSnapshot,
                  expected_text: str = "", expected_url_change: bool = False,
                  expected_url_part: str = "") -> VerificationResult:
    """验证一次页面操作的结果。"""
    checks = []

    # 1. 文本检查
    if expected_text:
        text_found = expected_text in str(after.body_text)
        checks.append({
            "name": "expected_text_present",
            "passed": text_found,
            "expected": expected_text,
            "got": str(after.body_text)[:100],
        })
    else:
        checks.append({
            "name": "page_content_not_empty",
            "passed": bool(after.body_text),
        })

    # 2. URL 变化检查
    if expected_url_change:
        url_changed = after.url != before.url
        checks.append({
            "name": "url_changed",
            "passed": url_changed,
            "expected": f"不同于 {before.url}",
            "got": after.url,
        })

    if expected_url_part:
        url_contains = expected_url_part in after.url
        checks.append({
            "name": "url_contains",
            "passed": url_contains,
            "expected": expected_url_part,
            "got": after.url,
        })

    # 3. 控制台无新错误
    new_errors = len(after.console_errors) - len(before.console_errors)
    checks.append({
        "name": "no_new_console_errors",
        "passed": new_errors <= 0,
        "expected": "0新错误",
        "got": f"{new_errors}新错误",
    })

    # 4. 页面高度正常
    if after.scroll_height > 0:
        checks.append({
            "name": "page_not_zero_height",
            "passed": True,
        })
    else:
        checks.append({
            "name": "page_not_zero_height",
            "passed": False,
            "expected": ">0",
            "got": f"{after.scroll_height}",
        })

    passed = sum(1 for c in checks if c["passed"])
    total = len(checks)
    confidence = passed / total if total > 0 else 0.0

    return VerificationResult(
        verified=confidence >= 0.5,
        confidence=confidence,
        checks=checks,
        before_url=before.url,
        after_url=after.url,
    )


# ================================================================
# BugHunter 严重度映射
# ================================================================

SEVERITY_MAP = {
    "P0": {  # 阻断 → HARD_FAIL
        "patterns": ["blank_page", "zero_height", "stuck_loading", "js_crash",
                     "react_blank", "network_500", "empty_body", "critical_missing"],
        "hook_action": "hard_fail",
    },
    "P1": {  # 严重 → BLOCK (触发refine)
        "patterns": ["console_error", "cors_blocked", "api_404", "broken_image",
                     "key_element_missing", "form_js_error", "navigation_error"],
        "hook_action": "block",
    },
    "P2": {  # 一般 → WARN
        "patterns": ["layout_overflow", "font_issues", "form_validation",
                     "no_feedback", "duplicate_name", "loading_long"],
        "hook_action": "warn",
    },
    "P3": {  # 建议 → BLIND_SPOT
        "patterns": ["invalid_link", "missing_alt", "missing_viewport",
                     "mixed_lang_spacing", "console_log_remnants"],
        "hook_action": "blind_spot",
    },
}


def classify_browser_issue(issue_type: str, detail: str = "") -> Tuple[str, str]:
    """BugHunter 问题分类 → HookAction + 消息。"""
    for severity, info in SEVERITY_MAP.items():
        if issue_type in info["patterns"]:
            return info["hook_action"], f"[{severity}] {detail or issue_type}"
    return "warn", f"[?] {detail or issue_type}"
