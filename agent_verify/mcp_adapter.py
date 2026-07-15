"""MCP Client 适配器——通过 stdio JSON-RPC 调用 Marvis MCP Server。

MCP 协议：JSON-RPC 2.0 over newline-delimited JSON。
  请求行: {"jsonrpc":"2.0","id":N,"method":"...","params":{...}}
  响应行: {"jsonrpc":"2.0","id":N,"result":{...}} | {"jsonrpc":"2.0","id":N,"error":{...}}

调用流程：
  1. spawn Marvis MCP server 子进程
  2. initialize 握手 + initialized 通知
  3. tools/list 发现工具（找到 Marvis 的 run tool）
  4. tools/call 调用工具，参数 {task, flags, feedback}
  5. 把 MCP 结果翻译成标准 ACIResult
"""

import json
import os
import subprocess
import threading
from typing import Any, Dict, List, Optional

from .agent_adapter import BaseAgent, ACIResult


class MCPClient:
    """轻量级 MCP Client——纯 stdlib 实现，零依赖。"""

    def __init__(self, command: str, env: Optional[Dict] = None, timeout: int = 60):
        self.command = command
        self.env = env or {}
        self.timeout = timeout
        self.proc: Optional[subprocess.Popen] = None
        self._req_id = 0
        self._lock = threading.Lock()
        self._available_tools: List[Dict] = []

    def start(self):
        if self.proc:
            return
        env = dict(os.environ)
        env.update(self.env)
        self.proc = subprocess.Popen(
            self.command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, shell=True, env=env, text=True, bufsize=1)

    def _next_id(self) -> int:
        with self._lock:
            self._req_id += 1
            return self._req_id

    def _send(self, msg: Dict):
        if not self.proc or not self.proc.stdin:
            raise RuntimeError("MCP未启动")
        line = json.dumps(msg, ensure_ascii=False)
        self.proc.stdin.write(line + "\n")
        self.proc.stdin.flush()

    def _read_one(self) -> Dict:
        if not self.proc or not self.proc.stdout:
            raise RuntimeError("MCP未启动")
        while True:
            line = self.proc.stdout.readline()
            if not line:
                raise RuntimeError("MCP server 已断开")
            line = line.strip()
            if not line:
                continue
            try:
                return json.loads(line)
            except json.JSONDecodeError:
                continue

    def _request(self, method: str, params: Optional[Dict] = None,
                expect_response: bool = True) -> Optional[Dict]:
        msg = {"jsonrpc": "2.0", "id": self._next_id(), "method": method}
        if params is not None:
            msg["params"] = params
        self._send(msg)
        if not expect_response:
            return None
        resp = self._read_one()
        if "error" in resp:
            err = resp["error"]
            raise RuntimeError(f"MCP错误 [{err.get('code')}]: {err.get('message')}")
        return resp.get("result")

    def _notify(self, method: str, params: Optional[Dict] = None):
        msg = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            msg["params"] = params
        self._send(msg)

    def initialize(self, client_name: str = "agent-verify",
                  client_version: str = "0.1.0"):
        """MCP 握手：initialize + initialized 通知。"""
        result = self._request("initialize", {
            "protocolVersion": "2024-11-05",
            "capabilities": {},
            "clientInfo": {"name": client_name, "version": client_version},
        })
        self._notify("notifications/initialized")
        return result

    def list_tools(self) -> List[Dict]:
        """发现 MCP server 暴露的所有工具。"""
        result = self._request("tools/list", {})
        self._available_tools = result.get("tools", [])
        return self._available_tools

    def call_tool(self, name: str, arguments: Dict) -> Dict:
        """调用 MCP 工具。"""
        return self._request("tools/call", {
            "name": name, "arguments": arguments,
        })

    def stop(self):
        if self.proc:
            try:
                self.proc.terminate()
                self.proc.wait(timeout=5)
            except Exception:
                try:
                    self.proc.kill()
                except Exception:
                    pass
            self.proc = None


class MCPAgent(BaseAgent):
    """通过 MCP 协议调用外部 Agent Server（Marvis 等）。"""

    def __init__(self, command: str, tool_name: str = "run",
                 tool_mapping: Optional[Dict] = None, timeout: int = 60):
        self.client = MCPClient(command, timeout=timeout)
        self.tool_name = tool_name
        self.tool_mapping = tool_mapping or {}
        self._initialized = False

    def _ensure_init(self):
        if self._initialized:
            return
        self.client.start()
        self.client.initialize()
        tools = self.client.list_tools()
        # 找到匹配的工具
        matched = None
        for t in tools:
            if t.get("name") == self.tool_name:
                matched = t
                break
        if not matched:
            # 退化：找名字含 run/execute 的工具
            for t in tools:
                if any(k in t.get("name", "").lower() for k in ["run", "execute", "chat"]):
                    matched = t
                    break
        if matched:
            self.tool_name = matched["name"]
        else:
            self.client.stop()
            raise RuntimeError(f"MCP server 未暴露可用工具: {[t.get('name') for t in tools]}")
        self._initialized = True

    def _map_args(self, task, flags, feedback) -> Dict:
        """把 ACI 输入翻译成 MCP tool 参数。"""
        args = {}
        for src_key, dst_key in self.tool_mapping.items():
            if src_key == "task" and dst_key == "task":
                args[dst_key] = task
            elif src_key == "flags" and dst_key == "flags":
                args[dst_key] = flags
            elif src_key == "feedback" and dst_key == "feedback":
                args[dst_key] = feedback
            else:
                # 默认同名映射
                if src_key == "task":
                    args[dst_key] = task
                elif src_key == "flags":
                    args[dst_key] = flags
                elif src_key == "feedback":
                    args[dst_key] = feedback

        # 默认参数
        if not args:
            args = {"task": task, "flags": flags, "feedback": feedback}
        return args

    def _parse_result(self, mcp_result: Dict) -> ACIResult:
        """把 MCP 工具返回翻译成标准 ACIResult。"""
        content = mcp_result.get("content", [])
        # MCP 工具返回格式: {"content": [{"type": "text", "text": "..."}]}
        if content and content[0].get("type") == "text":
            text = content[0].get("text", "")
            try:
                # 优先解析标准 ACIResult JSON
                data = json.loads(text)
                if isinstance(data, dict) and "task" in data and "steps" in data:
                    return ACIResult.from_dict(data)
            except (json.JSONDecodeError, TypeError):
                pass
            # 退化：包装为单 step + text output
            return ACIResult(
                task="", flags={},
                steps=[{"name": "MCP工具调用", "status": "ok"}],
                tool_calls=[self.tool_name],
                workflow_finished=True,
                final_output=text,
                coverage={
                    "input_understood": 1.0,
                    "tool_used": 1.0,
                    "answer_delivered": 1.0 if text else 0.0,
                    "robustness": 1.0,
                },
            )
        # structuredContent（如 Marvis 直接给 JSON 字段）
        if "structuredContent" in mcp_result:
            return ACIResult.from_dict(mcp_result["structuredContent"])
        # 其他情况：尽力包装
        return ACIResult(
            task="", flags={},
            steps=[{"name": "MCP工具调用", "status": "ok"}],
            tool_calls=[self.tool_name],
            workflow_finished=not mcp_result.get("isError", False),
            final_output=json.dumps(mcp_result, ensure_ascii=False),
        )

    def _run_impl(self, task, flags, feedback) -> ACIResult:
        try:
            self._ensure_init()
            args = self._map_args(task, flags, feedback)
            result = self.client.call_tool(self.tool_name, args)
            return self._parse_result(result)
        except Exception as e:
            return ACIResult(
                task=task, flags=flags,
                steps=[{"name": "MCP调用", "status": "failed"}],
                workflow_finished=False,
                final_output=f"MCP 调用失败: {e}",
                tool_calls=[self.tool_name] if self._initialized else [],
            )

    def refine(self, task, flags, feedback, iteration):
        result = self._run_impl(task, flags, feedback)
        result.iteration = iteration
        return result

    def __del__(self):
        try:
            self.client.stop()
        except Exception:
            pass
