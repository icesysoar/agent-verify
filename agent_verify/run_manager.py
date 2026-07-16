"""异步运行管理 + 前置门禁 —— 吸收 L5Bridge RunManager 模式。

v1 核心能力:
  - RunManager: 管理验证运行生命周期（pending→running→done→stopped）
  - PreFlightCheck: 前置门禁（环境检查、文件校验、DB可写性）
  - dry_run 模式: 只跑前置检查，不实际执行
  - 异步状态轮询: start → poll status → get result

设计原则（来自 L5Bridge）:
  - 非阻塞: start 立即返回 run_id，后续通过 status 轮询
  - 前置门禁: 任一步失败立即返回，不误启动
  - dry_run: 安全预检，零副作用
  - 内存管理: 简单 in-memory 字典，支持 list/status/stop

用法:
  mgr = RunManager()
  run_id = mgr.start(project_dir, agent_spec, dry_run=True)  # 前置检查
  run_id = mgr.start(project_dir, agent_spec)                 # 实际运行
  status = mgr.status(run_id)
  mgr.stop(run_id)
"""

import os
import json
import uuid
import threading
import subprocess
from datetime import datetime
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional


class RunStatus(Enum):
    PENDING = "pending"
    PREFLIGHT = "preflight"
    RUNNING = "running"
    DONE = "done"
    STOPPED = "stopped"
    FAILED = "failed"


@dataclass
class RunInfo:
    """单次验证运行的状态快照。"""
    run_id: str
    project_dir: str
    agent_spec: str
    status: RunStatus = RunStatus.PENDING
    started_at: str = ""
    finished_at: str = ""
    dry_run: bool = False
    preflight_result: Dict = field(default_factory=dict)
    result: Dict = field(default_factory=dict)
    error: str = ""


class PreFlightCheck:
    """前置门禁 —— 吸收 L5Bridge 的 scaffolding + gate1 + bughunter 检查模式。

    简化为 agent-verify 需要的 3 项检查:
      1. 环境检查: Python 版本、配置文件存在
      2. 文件校验: 测试用例 JSON 合法
      3. DB 可写性: evidence.db / agent_memory.db 可创建
    """

    @staticmethod
    def check_environment(project_dir: str) -> Dict:
        """检查运行环境。"""
        issues = []
        checks = {}

        # Python 版本
        import sys
        py_ver = f"{sys.version_info.major}.{sys.version_info.minor}"
        checks["python_version"] = py_ver
        if sys.version_info < (3, 11):
            issues.append(f"Python {py_ver} < 3.11")

        # 配置文件
        required_files = [
            "config/flags.json",
            "config/hooks.json",
        ]
        for rf in required_files:
            path = os.path.join(project_dir, rf)
            exists = os.path.isfile(path)
            checks[f"config_{rf}"] = "ok" if exists else "missing"
            if not exists:
                issues.append(f"缺少配置文件: {rf}")

        return {
            "passed": len(issues) == 0,
            "checks": checks,
            "issues": issues,
        }

    @staticmethod
    def check_test_files(project_dir: str, case_files: List[str] = None) -> Dict:
        """校验测试用例文件。"""
        test_dir = os.path.join(project_dir, "tests")
        if not os.path.isdir(test_dir):
            return {"passed": False, "checks": {}, "issues": ["tests/ 目录不存在"]}

        issues = []
        checks = {}

        files_to_check = case_files or [
            f for f in os.listdir(test_dir) if f.endswith(".json")
        ]
        if not files_to_check:
            issues.append("tests/ 目录下无 JSON 测试文件")

        for fname in files_to_check[:10]:  # 最多检查 10 个
            fpath = os.path.join(test_dir, fname)
            if not os.path.isfile(fpath):
                checks[fname] = "missing"
                continue
            try:
                with open(fpath, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data, list) and len(data) > 0:
                    checks[fname] = f"ok ({len(data)} cases)"
                else:
                    checks[fname] = "empty_or_invalid"
                    issues.append(f"{fname}: 无有效用例")
            except json.JSONDecodeError as e:
                checks[fname] = f"invalid_json: {e}"
                issues.append(f"{fname}: JSON 解析失败")

        return {
            "passed": len(issues) == 0,
            "checks": checks,
            "issues": issues,
        }

    @staticmethod
    def check_db_writable(project_dir: str) -> Dict:
        """检查数据库可写性。"""
        import sqlite3
        import tempfile

        output_dir = os.path.join(project_dir, "output")
        os.makedirs(output_dir, exist_ok=True)

        checks = {}
        issues = []

        for db_name in ["evidence.db", "agent_memory.db"]:
            db_path = os.path.join(output_dir, db_name)
            try:
                conn = sqlite3.connect(db_path)
                conn.execute("CREATE TABLE IF NOT EXISTS _preflight_test (id INTEGER)")
                conn.execute("DROP TABLE _preflight_test")
                conn.close()
                checks[db_name] = "writable"
            except Exception as e:
                checks[db_name] = f"error: {e}"
                issues.append(f"{db_name}: 不可写 - {e}")

        return {
            "passed": len(issues) == 0,
            "checks": checks,
            "issues": issues,
        }

    @classmethod
    def run_all(cls, project_dir: str, case_files: List[str] = None) -> Dict:
        """运行全部前置检查。"""
        env = cls.check_environment(project_dir)
        tests = cls.check_test_files(project_dir, case_files)
        db = cls.check_db_writable(project_dir)

        all_passed = env["passed"] and tests["passed"] and db["passed"]
        return {
            "passed": all_passed,
            "environment": env,
            "test_files": tests,
            "database": db,
            "summary": (
                "全部检查通过" if all_passed
                else f"检查未通过: env={not env['passed']} tests={not tests['passed']} db={not db['passed']}"
            ),
        }


class RunManager:
    """异步运行管理器 —— 吸收 L5Bridge RunManager 模式。

    支持:
      - start(): 异步启动验证（后台线程），立即返回 run_id
      - status(): 查询运行状态
      - stop(): 停止运行
      - list_runs(): 列出所有运行
      - dry_run(): 只跑前置检查
    """

    def __init__(self, project_dir: str = "."):
        self.project_dir = os.path.abspath(project_dir)
        self._runs: Dict[str, RunInfo] = {}
        self._lock = threading.Lock()
        self._threads: Dict[str, threading.Thread] = {}

    def start(self, agent_spec: str = "demo",
              case_files: List[str] = None,
              dry_run: bool = False,
              max_iters: int = 0,
              async_mode: bool = True) -> str:
        """启动验证运行。返回 run_id。

        Args:
            agent_spec: Agent 标识
            case_files: 测试用例文件列表
            dry_run: 仅前置检查
            max_iters: 最大迭代次数
            async_mode: 异步运行（后台线程）

        Returns:
            run_id: 运行 ID（用于 status/stop 查询）
        """
        run_id = uuid.uuid4().hex[:12]
        now = datetime.now().isoformat()

        run_info = RunInfo(
            run_id=run_id,
            project_dir=self.project_dir,
            agent_spec=agent_spec,
            status=RunStatus.PREFLIGHT,
            started_at=now,
            dry_run=dry_run,
        )

        with self._lock:
            self._runs[run_id] = run_info

        # 1. 前置门禁
        preflight = PreFlightCheck.run_all(self.project_dir, case_files)
        run_info.preflight_result = preflight

        if not preflight["passed"]:
            run_info.status = RunStatus.FAILED
            run_info.error = f"前置检查未通过: {preflight['summary']}"
            run_info.finished_at = datetime.now().isoformat()
            return run_id

        if dry_run:
            run_info.status = RunStatus.DONE
            run_info.finished_at = datetime.now().isoformat()
            return run_id

        # 2. 启动验证（后台线程或同步）
        run_info.status = RunStatus.RUNNING

        if async_mode:
            thread = threading.Thread(
                target=self._run_verification,
                args=(run_id, agent_spec, case_files or [], max_iters),
                daemon=True,
                name=f"verify-{run_id}",
            )
            self._threads[run_id] = thread
            thread.start()
        else:
            self._run_verification(run_id, agent_spec, case_files or [], max_iters)

        return run_id

    def status(self, run_id: str) -> Optional[Dict]:
        """查询运行状态。"""
        run_info = self._runs.get(run_id)
        if not run_info:
            return None

        return {
            "run_id": run_info.run_id,
            "status": run_info.status.value,
            "agent_spec": run_info.agent_spec,
            "dry_run": run_info.dry_run,
            "started_at": run_info.started_at,
            "finished_at": run_info.finished_at,
            "preflight_passed": run_info.preflight_result.get("passed", False),
            "error": run_info.error,
        }

    def stop(self, run_id: str) -> bool:
        """停止运行。"""
        run_info = self._runs.get(run_id)
        if not run_info or run_info.status != RunStatus.RUNNING:
            return False
        run_info.status = RunStatus.STOPPED
        run_info.finished_at = datetime.now().isoformat()
        run_info.error = "用户手动停止"
        return True

    def list_runs(self) -> List[Dict]:
        """列出所有运行。"""
        return [
            {
                "run_id": r.run_id,
                "status": r.status.value,
                "agent_spec": r.agent_spec,
                "started_at": r.started_at,
            }
            for r in self._runs.values()
        ]

    def _run_verification(self, run_id: str, agent_spec: str,
                          case_files: List[str], max_iters: int):
        """在后台线程中执行验证。"""
        run_info = self._runs.get(run_id)
        if not run_info:
            return

        try:
            # 调用 agent-verify CLI
            default_cases = [
                os.path.join(self.project_dir, "tests", "happy_path.json"),
                os.path.join(self.project_dir, "tests", "edge_cases.json"),
            ]
            cases = case_files or [
                c for c in default_cases if os.path.isfile(c)
            ]
            if not cases:
                cases = [c for c in default_cases]  # CLI 会报错但不会崩溃

            cmd = [
                "python", "run.py",
                "--agent", agent_spec,
                "--cases"] + cases + [
                "--max-iterations", str(max_iters),
                "-v",
            ]

            result = subprocess.run(
                cmd,
                cwd=self.project_dir,
                capture_output=True,
                text=True,
                timeout=600,  # 10 分钟超时
            )

            run_info.status = RunStatus.DONE
            run_info.finished_at = datetime.now().isoformat()
            run_info.result = {
                "exit_code": result.returncode,
                "stdout_tail": result.stdout[-2000:] if result.stdout else "",
                "stderr_tail": result.stderr[-500:] if result.stderr else "",
                "gate": "PASS" if result.returncode == 0 else "REJECTED",
            }

        except subprocess.TimeoutExpired:
            run_info.status = RunStatus.FAILED
            run_info.error = "验证超时 (10分钟)"
            run_info.finished_at = datetime.now().isoformat()
        except Exception as e:
            run_info.status = RunStatus.FAILED
            run_info.error = str(e)
            run_info.finished_at = datetime.now().isoformat()


# ================================================================
# MCP 工具接口（可挂到 agent_verify_mcp_server.py）
# ================================================================

_global_manager: Optional[RunManager] = None


def get_manager(project_dir: str = ".") -> RunManager:
    global _global_manager
    if _global_manager is None:
        _global_manager = RunManager(project_dir)
    return _global_manager


def mcp_start_async(project_dir: str, agent_spec: str = "demo",
                    case_files: List[str] = None,
                    dry_run: bool = False,
                    max_iters: int = 0) -> Dict:
    """MCP 工具: 异步启动验证。"""
    mgr = get_manager(project_dir)
    run_id = mgr.start(
        agent_spec=agent_spec,
        case_files=case_files,
        dry_run=dry_run,
        max_iters=max_iters,
        async_mode=True,
    )
    return mgr.status(run_id) or {"error": "启动失败"}


def mcp_async_status(run_id: str) -> Dict:
    """MCP 工具: 查询异步运行状态。"""
    mgr = get_manager()
    return mgr.status(run_id) or {"error": f"运行 {run_id} 不存在"}


def mcp_async_stop(run_id: str) -> Dict:
    """MCP 工具: 停止异步运行。"""
    mgr = get_manager()
    ok = mgr.stop(run_id)
    return {"stopped": ok, "run_id": run_id}


def mcp_async_list() -> List[Dict]:
    """MCP 工具: 列出所有异步运行。"""
    mgr = get_manager()
    return mgr.list_runs()


def mcp_preflight(project_dir: str, case_files: List[str] = None) -> Dict:
    """MCP 工具: 前置检查。"""
    return PreFlightCheck.run_all(project_dir, case_files)


# ================================================================
# Multica 管道: Completion Detection + Inbox Notification
# ================================================================

def run_verify_pipeline(project_dir: str = ".",
                        agent_spec: str = "demo",
                        case_files: List[str] = None,
                        origin_type: str = "manual",
                        origin_id: str = "",
                        notify: bool = True) -> Dict:
    """multica 风格完整验证管道: enqueue → execute → detect → notify。

    Args:
        project_dir: 项目目录
        agent_spec: Agent 标识
        case_files: 测试用例
        origin_type: 触发来源类型 (e.g. "pr", "schedule", "manual")
        origin_id: 触发来源 ID (e.g. PR number)
        notify: 是否写入通知

    Returns:
        {"run_id": str, "status": str, "notification": str}
    """
    import json as _json
    from datetime import datetime as _dt

    mgr = get_manager(project_dir)
    now = _dt.now().isoformat()

    # 1. Enqueue + Execute
    run_id = mgr.start(agent_spec=agent_spec, case_files=case_files,
                       async_mode=True)

    # 2. Completion Detection (轮询直到完成)
    import time as _time
    status = None
    for _ in range(60):  # 最多等 60 秒
        _time.sleep(1)
        status = mgr.status(run_id)
        if status and status["status"] in ("done", "failed", "stopped"):
            break

    # 3. Trace by origin
    if status:
        status["origin_type"] = origin_type
        status["origin_id"] = origin_id
        status["detected_at"] = _dt.now().isoformat()

    # 4. Inbox Notification
    notification = None
    if notify:
        notif_dir = os.path.join(project_dir, "output", "notifications")
        os.makedirs(notif_dir, exist_ok=True)
        notif = {
            "type": "verify_complete",
            "run_id": run_id,
            "status": status["status"] if status else "unknown",
            "origin_type": origin_type,
            "origin_id": origin_id,
            "timestamp": now,
            "gate": status.get("error", "PASS") if status else "UNKNOWN",
        }
        notif_path = os.path.join(notif_dir, f"verify-{run_id[:8]}.json")
        with open(notif_path, "w", encoding="utf-8") as f:
            _json.dump(notif, f, ensure_ascii=False, indent=2)
        notification = notif_path

    return {
        "run_id": run_id,
        "status": status["status"] if status else "timeout",
        "origin_type": origin_type,
        "origin_id": origin_id,
        "notification": notification,
    }
