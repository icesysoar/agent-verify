"""Agent CLI 自动发现——Multica 模式的 PATH 扫描。

扫描系统 PATH 检测已安装的 AI Agent CLI 工具，自动生成能力配置。
支持 login shell 回退处理 nvm/fnm/pyenv 等 PATH 操作工具。

集成到 agent_probe：action=auto_detect 一键扫描并注册。
"""

import os
import shutil
import subprocess
from dataclasses import dataclass, field
from typing import Dict, List, Optional


# 已知 AI Agent CLI 工具及其能力推断
KNOWN_CLIS = {
    "claude": {
        "tools": ["search", "file_read", "file_write", "bash", "browser"],
        "flags": ["memory", "retry"],
        "browser": "full",
        "scenarios": ["general", "web", "browser", "code"],
        "min_version": "2.0.0",
    },
    "codex": {
        "tools": ["search", "file_read", "file_write", "bash"],
        "flags": ["memory", "retry"],
        "browser": "none",
        "scenarios": ["general", "code"],
        "min_version": "0.100.0",
    },
    "codebuddy": {
        "tools": ["search", "file_read", "file_write", "bash", "browser"],
        "flags": ["memory", "retry", "browser"],
        "browser": "basic",
        "scenarios": ["general", "web", "code"],
        "min_version": "1.0.0",
    },
    "hermes": {
        "tools": ["search", "file_read", "file_write", "bash", "browser",
                   "delegate", "kanban", "cron"],
        "flags": ["memory", "retry", "browser"],
        "browser": "full",
        "scenarios": ["general", "web", "browser", "code", "api"],
        "min_version": "1.0.0",
    },
    "copilot": {
        "tools": ["search", "file_read", "file_write", "bash"],
        "flags": ["memory"],
        "browser": "none",
        "scenarios": ["general", "code"],
        "min_version": "1.0.0",
    },
    "opencode": {
        "tools": ["search", "file_read", "file_write", "bash"],
        "flags": ["memory", "retry"],
        "browser": "none",
        "scenarios": ["general", "code"],
        "min_version": "1.0.0",
    },
    "cursor-agent": {
        "tools": ["search", "file_read", "file_write", "bash"],
        "flags": ["memory"],
        "browser": "none",
        "scenarios": ["general", "code"],
        "min_version": "1.0.0",
    },
    "kimi": {
        "tools": ["search", "file_read", "browser_navigate"],
        "flags": ["memory", "browser"],
        "browser": "basic",
        "scenarios": ["general", "web"],
        "min_version": "1.0.0",
    },
    "trae": {
        "tools": ["search", "file_read", "file_write", "bash", "browser"],
        "flags": ["memory", "retry", "browser"],
        "browser": "basic",
        "scenarios": ["general", "web", "code"],
        "min_version": "1.0.0",
    },
}


@dataclass
class DiscoveredAgent:
    """自动发现的 Agent。"""
    name: str                     # CLI 名（claude/codebuddy/...）
    path: str                     # 可执行文件完整路径
    version: str = ""             # --version 输出
    tools: List[str] = field(default_factory=list)
    flags: List[str] = field(default_factory=list)
    browser: str = "none"
    scenarios: List[str] = field(default_factory=list)
    min_version: str = ""
    version_ok: bool = True

    def to_capability(self) -> dict:
        """转为 AgentCapability 注册格式。"""
        return {
            "tools": self.tools,
            "flags": self.flags,
            "browser": self.browser,
            "scenarios": self.scenarios,
            "description": f"自动发现: {self.name} v{self.version} @ {self.path}",
        }

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "path": self.path,
            "version": self.version,
            "tools": self.tools,
            "flags": self.flags,
            "browser": self.browser,
            "scenarios": self.scenarios,
            "min_version": self.min_version,
            "version_ok": self.version_ok,
        }


def scan_path() -> List[DiscoveredAgent]:
    """扫描 PATH 中的所有已知 AI CLI。"""
    found = []
    for cli_name, profile in KNOWN_CLIS.items():
        # 先查直接路径
        cmd_path = _find_executable(cli_name)
        if not cmd_path:
            cmd_path = _resolve_via_shell(cli_name)

        if cmd_path:
            version = _detect_version(cmd_path)
            version_ok = _check_version(version, profile.get("min_version", ""))
            found.append(DiscoveredAgent(
                name=cli_name,
                path=cmd_path,
                version=version,
                tools=profile["tools"],
                flags=profile["flags"],
                browser=profile.get("browser", "none"),
                scenarios=profile["scenarios"],
                min_version=profile.get("min_version", ""),
                version_ok=version_ok,
            ))
    return found


def scan_single(cli_name: str) -> Optional[DiscoveredAgent]:
    """扫描单个 CLI。"""
    profile = KNOWN_CLIS.get(cli_name)
    if not profile:
        return None
    cmd_path = _find_executable(cli_name)
    if not cmd_path:
        cmd_path = _resolve_via_shell(cli_name)
    if not cmd_path:
        return None
    version = _detect_version(cmd_path)
    version_ok = _check_version(version, profile.get("min_version", ""))
    return DiscoveredAgent(
        name=cli_name,
        path=cmd_path,
        version=version,
        tools=profile["tools"],
        flags=profile["flags"],
        browser=profile.get("browser", "none"),
        scenarios=profile["scenarios"],
        min_version=profile.get("min_version", ""),
        version_ok=version_ok,
    )


def auto_register_all(capability_registry) -> List[dict]:
    """自动扫描并注册所有发现的 Agent。"""
    results = []
    for agent in scan_path():
        spec = f"cli:{agent.path}"
        from .agent_capability import AgentCapability
        cap = AgentCapability(
            agent_spec=spec,
            tools=agent.tools,
            flags=agent.flags,
            browser=agent.browser,
            scenarios=agent.scenarios,
            description=f"自动发现: {agent.name} v{agent.version}",
        )
        capability_registry.register(cap)
        results.append({
            "agent_spec": spec,
            "name": agent.name,
            "version": agent.version,
            "version_ok": agent.version_ok,
            "registered": True,
        })
    return results


# ================================================================
# 内部辅助
# ================================================================

def _find_executable(cmd: str) -> Optional[str]:
    """查找可执行文件路径。"""
    path = shutil.which(cmd)
    if path:
        try:
            return os.path.realpath(path)
        except OSError:
            return path
    # Windows: 尝试常见扩展名
    if os.name == "nt":
        for ext in [".exe", ".cmd", ".bat", ".ps1"]:
            p = shutil.which(cmd + ext)
            if p:
                return os.path.realpath(p)
    return None


def _resolve_via_shell(cmd: str) -> Optional[str]:
    """通过 login shell 解析（处理 nvm/fnm/volta 等 PATH 操作工具）。

    Multica 模式：bash -lc 'command -v xxx' """
    try:
        if os.name == "nt":
            result = subprocess.run(
                ["cmd", "/c", f"where {cmd}"],
                capture_output=True, text=True, timeout=5, shell=False,
            )
        else:
            result = subprocess.run(
                ["bash", "-lc", f"command -v {cmd}"],
                capture_output=True, text=True, timeout=5, shell=False,
            )
        if result.returncode == 0:
            lines = result.stdout.strip().split("\n")
            if lines and lines[0]:
                return lines[0].strip()
    except (subprocess.TimeoutExpired, FileNotFoundError, OSError):
        pass
    return None


def _detect_version(cmd_path: str) -> str:
    """检测 CLI 版本号。"""
    try:
        result = subprocess.run(
            [cmd_path, "--version"],
            capture_output=True, text=True, timeout=5, shell=False,
        )
        if result.returncode == 0 and result.stdout:
            return result.stdout.strip().split("\n")[0][:80]
        if result.stderr:
            return result.stderr.strip().split("\n")[0][:80]
    except (subprocess.TimeoutExpired, FileNotFoundError, OSError):
        pass
    return "unknown"


def _check_version(detected: str, minimum: str) -> bool:
    """简单版本比较。"""
    if not minimum or detected == "unknown":
        return True  # 无法判断时放行
    try:
        # 提取数字部分
        import re
        d = re.findall(r"\d+", detected)
        m = re.findall(r"\d+", minimum)
        for dv, mv in zip(d, m):
            if int(dv) < int(mv):
                return False
            if int(dv) > int(mv):
                return True
        return len(d) >= len(m)
    except (ValueError, IndexError):
        return True
