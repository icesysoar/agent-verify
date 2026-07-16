"""实时可视化仪表盘——HTTP 服务 + 静态文件 + API。

启动后访问 http://localhost:8765 查看：
- Dashboard（KPI + Chart.js 图表 + Flag 矩阵 + 用例详情）
- Reports（历史运行记录）
- Chat（AI 助手，SSE 流式）
"""

import json
import os
import socket
import threading
import urllib.parse
from http.server import HTTPServer, BaseHTTPRequestHandler
from socketserver import ThreadingMixIn
from typing import Any, Dict, Optional

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
WEB_DIR = os.path.join(ROOT, "web")


def _guess_step(agent_spec, cap, fs):
    """根据 flow_state 推断 Agent 当前在哪一步。"""
    if not cap:
        return {"step": "get_aci_spec", "label": "了解 ACI 规范", "idx": 0}
    if not fs.get("verified"):
        return {"step": "agent_probe", "label": "能力已注册", "idx": 1}
    return {"step": "verify_agent", "label": "验证中/已完成", "idx": 2}


_step_labels = [
    {"step": "get_aci_spec", "label": "了解 ACI", "color": "var(--verify-pending)"},
    {"step": "agent_probe", "label": "注册能力", "color": "var(--verify-running)"},
    {"step": "design_and_verify", "label": "设计测试", "color": "var(--verify-running)"},
    {"step": "verify_agent", "label": "验证中", "color": "var(--verify-running)"},
    {"step": "get_scorecard", "label": "门禁判定", "color": "var(--verify-pass)"},
    {"step": "save_flow_template", "label": "固化模板", "color": "var(--verify-pass)"},
    {"step": "completed", "label": "完成", "color": "var(--verify-expert)"},
]

_status_lock = threading.Lock()
_current_status: Dict[str, Any] = {
    "running": False,
    "progress": 0,
    "total": 0,
    "assert_pass": 0,
    "supervisor_pass": 0,
    "avg_score": 0,
    "llm_count": 0,
    "heuristic_count": 0,
    "converged": 0,
    "flag_matrix": False,
    "flag_names": [],
    "max_iterations": 0,
    "supervisor_type": "heuristic",
    "records": [],
}


def update_status(data: Dict[str, Any]):
    with _status_lock:
        _current_status.update(data)


def get_status() -> Dict[str, Any]:
    with _status_lock:
        return json.loads(json.dumps(_current_status, default=str))


# ---- MIME types for static files ----
_MIME = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
}


class _DashboardHandler(BaseHTTPRequestHandler):
    """HTTP 请求处理器：静态文件 + API 路由。"""

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        if path == "/" or path == "/index.html":
            return self._serve_static("index.html")
        if path.startswith("/css/") or path.startswith("/js/") or path.startswith("/assets/"):
            return self._serve_static(path.lstrip("/"))

        if path == "/api/status":
            status = get_status()
            # 附加 evidence 数据，供前端趋势图用
            try:
                from .evidence import EvidenceLedger
                ledger = EvidenceLedger(os.path.join(ROOT, "output", "evidence.db"))
                status["evidence"] = ledger.summary()
            except Exception:
                status["evidence"] = {"total_events": 0}
            # 附加 Agent 接入流程状态
            try:
                from ..agent_verify_mcp_server import _flow_state, _capability_registry
                agents = []
                for spec, fs in _flow_state.items():
                    cap = _capability_registry.get(spec)
                    step = _guess_step(spec, cap, fs)
                    agents.append({
                        "spec": spec[:50], "step": step["step"], "label": step["label"],
                        "registered": cap is not None,
                    })
                status["agents"] = agents
            except Exception:
                status["agents"] = []
            return self._serve_json(status)
        if path == "/api/history":
            return self._serve_history_list()
        if path.startswith("/api/history/"):
            run_id = path[len("/api/history/"):]
            return self._serve_history_run(run_id)
        if path == "/api/trends":
            return self._serve_trends()
        if path == "/api/tasks":
            return self._serve_tasks()
        if path == "/api/difficulty":
            return self._serve_difficulty()
        if path == "/api/design_quality":
            return self._serve_design_quality()
        if path == "/api/code_review":
            return self._serve_code_review()
        if path == "/api/judge_tracker":
            return self._serve_judge_tracker()
        if path == "/api/agents":
            return self._serve_agents()
        if path.startswith("/api/agent_memory/"):
            return self._serve_agent_memory(path[len("/api/agent_memory/"):])
        if path == "/api/memory/search":
            return self._serve_memory_search()
        if path == "/api/experts":
            return self._serve_experts()
        if path.startswith("/api/expert/"):
            return self._serve_expert_detail(path[len("/api/expert/"):])
        if path == "/api/models":
            return self._serve_models()

        self.send_error(404)

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        if path == "/api/chat":
            content_len = int(self.headers.get("Content-Length", 0))
            body = self.rfile.read(content_len)
            try:
                data = json.loads(body)
            except json.JSONDecodeError:
                self.send_error(400)
                return
            prompt = data.get("prompt", "")
            context = data.get("context", "")
            model = data.get("model", "")
            return self._serve_chat(prompt, context, model)

        self.send_error(404)

    def _serve_static(self, rel_path: str):
        """服务 web/ 目录下的静态文件。"""
        safe = rel_path.replace("..", "").replace("\\", "/")
        filepath = os.path.join(WEB_DIR, safe)
        if not os.path.isfile(filepath):
            self.send_error(404)
            return
        ext = os.path.splitext(filepath)[1].lower()
        mime = _MIME.get(ext, "application/octet-stream")
        try:
            with open(filepath, "rb") as f:
                content = f.read()
            self.send_response(200)
            self.send_header("Content-Type", mime)
            if ext in (".html", ".css", ".js"):
                self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            self.wfile.write(content)
        except Exception:
            self.send_error(500)

    def _serve_json(self, data):
        body = json.dumps(data, ensure_ascii=False, default=str)
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(body.encode("utf-8"))

    def _serve_history_list(self):
        """GET /api/history —— 最近 20 次运行摘要。"""
        try:
            from . import history
            runs = history.list_runs(20)
            self._serve_json(runs)
        except Exception as e:
            self._serve_json({"error": str(e)})

    def _serve_history_run(self, run_id: str):
        """GET /api/history/<run_id> —— 单次运行完整数据。"""
        try:
            from . import history
            run = history.get_run(run_id)
            if run is None:
                self.send_error(404)
                return
            self._serve_json(run)
        except Exception as e:
            self._serve_json({"error": str(e)})

    def _serve_trends(self):
        """GET /api/trends —— 质量分趋势数据。"""
        try:
            from . import history
            trends = history.get_trends(20)
            self._serve_json(trends)
        except Exception as e:
            self._serve_json({"error": str(e)})

    def _serve_tasks(self):
        """GET /api/tasks —— 任务列表。"""
        try:
            from .task_manager import TASK_TYPES, ALL_TASKS
            phases = {}
            for phase, tasks in TASK_TYPES.items():
                phases[phase] = [{
                    "id": t["id"], "name": t["name"],
                    "phase": t["phase"], "order": t["order"],
                    "description": t["desc"],
                } for t in tasks]
            self._serve_json({
                "phases": phases, "total": len(ALL_TASKS),
                "phase_order": ["design", "execute", "judge", "consolidate"],
            })
        except Exception as e:
            self._serve_json({"error": str(e), "phases": {}, "total": 0})

    def _serve_difficulty(self):
        """GET /api/difficulty —— 难度状态。"""
        try:
            from .difficulty_tracker import DifficultyTracker
            dt = DifficultyTracker(os.path.join(ROOT, "output", "difficulty.db"))
            self._serve_json(dt.summary())
        except Exception as e:
            self._serve_json({"error": str(e), "total_cases_tracked": 0})

    def _serve_design_quality(self):
        """GET /api/design_quality —— 测试设计质量评估（darwin 9维rubric）。"""
        try:
            from .test_design_quality import evaluate_test_design_for_case_set
            result = evaluate_test_design_for_case_set(
                os.path.join(ROOT, "tests"))
            self._serve_json(result)
        except Exception as e:
            self._serve_json({"error": str(e), "total_files": 0})

    def _serve_code_review(self):
        """GET /api/code_review —— 代码自评（darwin 9维rubric → Python）。"""
        try:
            from .code_review import evaluate_project
            result = evaluate_project()
            self._serve_json(result)
        except Exception as e:
            self._serve_json({"error": str(e), "total_files": 0})

    def _serve_judge_tracker(self):
        """GET /api/judge_tracker —— 评委轮换合规状态。"""
        try:
            from .model_dispatcher import get_judge_tracker
            jt = get_judge_tracker()
            self._serve_json(jt.summary())
        except Exception as e:
            self._serve_json({"error": str(e)})

    def _serve_agents(self):
        """GET /api/agents —— 已知 Agent 列表（含画像）。"""
        try:
            from .agent_memory import AgentMemory
            am = AgentMemory(os.path.join(ROOT, "output", "agent_memory.db"))
            agents = am.all_agents()
            result = []
            for a in agents:
                profile = am.get_profile(a["agent_spec"])
                result.append({
                    "key": a["agent_key"],
                    "spec": a["agent_spec"],
                    "runs": a.get("total_runs", 0),
                    "cases": a.get("total_cases", 0),
                    "avg_score": profile.avg_score if profile else 0,
                    "streak": profile.current_streak if profile else 0,
                    "trend": profile.recent_trend if profile else "unknown",
                })
            self._serve_json({"agents": result, "total": len(result)})
        except Exception as e:
            self._serve_json({"agents": [], "error": str(e)})

    def _serve_agent_memory(self, subpath: str):
        """GET /api/agent_memory/<agent_key> —— Agent 记忆详情。
           支持 ?search=xxx 搜索参数。"""
        try:
            from .agent_memory import AgentMemory
            from urllib.parse import parse_qs, urlparse
            am = AgentMemory(os.path.join(ROOT, "output", "agent_memory.db"))
            parsed = urlparse(subpath)
            agent_key = parsed.path.strip("/")
            params = parse_qs(parsed.query) if parsed.query else {}

            search = params.get("search", [""])[0].strip()

            # 获取画像
            agents = am.all_agents()
            spec = None
            for a in agents:
                if a["agent_key"] == agent_key:
                    spec = a["agent_spec"]
                    break
            if not spec:
                self._serve_json({"error": f"Agent '{agent_key}' not found"})
                return

            profile = am.get_profile(spec)
            history = am.get_run_history(spec, limit=20)
            weak = am.get_weak_areas(spec)

            # 搜索记忆
            search_results = []
            if search and history:
                q = search.lower()
                for h in history:
                    if q in str(h).lower():
                        search_results.append({
                            "timestamp": str(h.timestamp) if hasattr(h, 'timestamp') else "",
                            "gate": str(h.gate) if hasattr(h, 'gate') else "",
                            "cases": h.total_cases if hasattr(h, 'total_cases') else 0,
                            "pass_count": h.pass_count if hasattr(h, 'pass_count') else 0,
                            "avg_score": h.avg_score if hasattr(h, 'avg_score') else 0,
                        })

            self._serve_json({
                "agent_key": agent_key,
                "agent_spec": spec,
                "profile": {
                    "runs": profile.total_runs if profile else 0,
                    "cases": profile.total_cases if profile else 0,
                    "avg_score": profile.avg_score if profile else 0,
                    "best_score": profile.best_score if profile else 0,
                    "streak": profile.current_streak if profile else 0,
                    "trend": profile.recent_trend if profile else "unknown",
                } if profile else {},
                "run_history": [
                    {"ts": str(h.timestamp)[:19] if hasattr(h, 'timestamp') else "",
                     "gate": str(h.gate) if hasattr(h, 'gate') else "",
                     "pass": h.pass_count if hasattr(h, 'pass_count') else 0,
                     "total": h.total_cases if hasattr(h, 'total_cases') else 0,
                     "avg": h.avg_score if hasattr(h, 'avg_score') else 0}
                    for h in (history or [])[:20]
                ],
                "weak_areas": weak,
                "search_results": search_results,
            })
        except Exception as e:
            self._serve_json({"error": str(e)})

    def _serve_memory_search(self):
        """GET /api/memory/search?q=xxx&agent=<spec> —— 全文搜索记忆（openhanako模式）。"""
        try:
            from .agent_memory import AgentMemory
            from urllib.parse import parse_qs, urlparse
            parsed = urlparse(self.path)
            params = parse_qs(parsed.query) if parsed.query else {}
            q = params.get("q", [""])[0]
            agent = params.get("agent", [None])[0]

            if not q or len(q) < 2:
                self._serve_json({"results": [], "total": 0, "query": q})
                return

            am = AgentMemory(os.path.join(ROOT, "output", "agent_memory.db"))
            results = am.search_memories(q, agent_spec=agent, limit=20)

            # openhanako风格：编译 + 搜索结果
            compiled = ""
            if agent:
                compiled = am.compile_memories(agent)

            self._serve_json({
                "query": q,
                "total": len(results),
                "results": results,
                "compiled_memory": compiled,
            })
        except Exception as e:
            self._serve_json({"results": [], "error": str(e)})

    def _serve_experts(self):
        """GET /api/experts —— 专家列表（含记忆摘要）。"""
        try:
            import yaml, glob as _glob
            persona_dir = os.path.join(ROOT, "agent_personas")
            experts = []
            for f in _glob.glob(os.path.join(persona_dir, "*.yaml")):
                name = os.path.basename(f).replace(".yaml", "")
                try:
                    with open(f, "r", encoding="utf-8") as fh:
                        data = yaml.safe_load(fh) or {}
                except Exception:
                    continue
                if data.get("role") != "expert":
                    continue
                memories = data.get("memory", [])
                experts.append({
                    "key": name,
                    "name": data.get("name", name),
                    "specialization": data.get("specialization", "general"),
                    "traits": data.get("traits", [])[:3],
                    "memory_count": len(memories),
                    "last_memory": memories[-1]["date"] if memories else None,
                    "avg_score": round(sum(m.get("score", 0) for m in memories) / max(len(memories), 1), 1) if memories else 0,
                    "verdict": memories[-1].get("verdict", "") if memories else "",
                })
            self._serve_json({"experts": experts, "total": len(experts)})
        except Exception as e:
            self._serve_json({"experts": [], "error": str(e)})

    def _serve_expert_detail(self, key: str):
        """GET /api/expert/<key> —— 专家详情含完整记忆。"""
        try:
            import yaml
            path = os.path.join(ROOT, "agent_personas", key + ".yaml")
            if not os.path.isfile(path):
                self._serve_json({"error": f"Expert '{key}' not found"})
                return
            with open(path, "r", encoding="utf-8") as fh:
                data = yaml.safe_load(fh) or {}
            self._serve_json({
                "key": key,
                "name": data.get("name", key),
                "specialization": data.get("specialization", ""),
                "traits": data.get("traits", []),
                "expertise": data.get("expertise", []),
                "memory_policy": data.get("memory_policy", ""),
                "memories": data.get("memory", []),
                "rules": data.get("rules", [])[:10],
            })
        except Exception as e:
            self._serve_json({"error": str(e)})

    def _serve_models(self):
        """GET /api/models —— Ollama 可用模型列表。"""
        try:
            from . import chat
            models = chat.list_models()
            self._serve_json({"models": models, "current": chat.get_model()})
        except Exception as e:
            self._serve_json({"models": [], "error": str(e)})

    def _serve_chat(self, prompt: str, context: str, model: str = ""):
        """POST /api/chat —— SSE 流式聊天。"""
        if not prompt:
            self.send_error(400)
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "keep-alive")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()

        try:
            from . import chat
            for event in chat.stream_chat(prompt, context, model):
                self.wfile.write(f"data: {event}\n\n".encode("utf-8"))
                self.wfile.flush()
        except Exception as e:
            err = json.dumps({"error": str(e)}, ensure_ascii=False)
            self.wfile.write(f"data: {err}\n\n".encode("utf-8"))
            self.wfile.flush()

    def log_message(self, format, *args):
        pass  # 静默日志


class _ThreadingHTTPServer(ThreadingMixIn, HTTPServer):
    """多线程 HTTP 服务器，聊天 SSE 不阻塞其他请求。"""
    daemon_threads = True


class DashboardServer:
    """启动后台 HTTP 服务，渲染仪表盘 + API。"""

    def __init__(self, port: int = 19999, web_dir: str = None):
        self.port = port
        self._server: Optional[HTTPServer] = None
        self._thread: Optional[threading.Thread] = None
        if web_dir:
            global WEB_DIR
            WEB_DIR = web_dir

    def start(self):
        self._server = _ThreadingHTTPServer(("127.0.0.1", self.port), _DashboardHandler)
        self._server.socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()

    def stop(self):
        if self._server:
            self._server.shutdown()
            self._server = None
