"""审计日志——AIproject-team 模式的 audit.log。

异步队列 + 单消费者线程写入。所有 MCP 工具调用和验证操作自动记录。
格式：[timestamp] operation | summary | operator
"""

import os
import threading
import atexit
from datetime import datetime
from queue import Queue
from typing import Optional


_queue: Queue = Queue()
_consumer: Optional[threading.Thread] = None
_log_file: Optional[str] = None
_running = True


def init(log_dir: str = None):
    """初始化审计日志消费者线程。"""
    global _log_file, _consumer
    if _consumer and _consumer.is_alive():
        return
    d = log_dir or os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "output")
    os.makedirs(d, exist_ok=True)
    _log_file = os.path.join(d, "audit.log")
    _consumer = threading.Thread(target=_drain, daemon=True)
    _consumer.start()


def log(operation: str, summary: str = "", operator: str = "system"):
    """记录一条审计日志（非阻塞入队）。"""
    if not _log_file:
        init()
    entry = {
        "timestamp": datetime.now().isoformat(),
        "operation": operation,
        "summary": summary,
        "operator": operator,
    }
    _queue.put(entry)


def _drain():
    """消费者线程：从队列取条目写入文件。"""
    global _running
    buf = []
    while _running:
        try:
            entry = _queue.get(timeout=3)
            buf.append(entry)
            _queue.task_done()
        except Exception:
            pass
        if buf and (len(buf) >= 10 or _queue.empty()):
            _flush(buf)
            buf.clear()


def _flush(entries: list):
    if not _log_file:
        return
    try:
        with open(_log_file, "a", encoding="utf-8") as f:
            for e in entries:
                line = f"[{e['timestamp']}] {e['operation']} | {e['summary']} | {e['operator']}\n"
                f.write(line)
    except OSError:
        pass


def shutdown():
    """优雅停止消费者线程（atexit 触发）。"""
    global _running
    _running = False
    if _consumer:
        _consumer.join(timeout=2)


atexit.register(shutdown)
