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
            return self._serve_json(get_status())
        if path == "/api/history":
            return self._serve_history_list()
        if path.startswith("/api/history/"):
            run_id = path[len("/api/history/"):]
            return self._serve_history_run(run_id)
        if path == "/api/trends":
            return self._serve_trends()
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
