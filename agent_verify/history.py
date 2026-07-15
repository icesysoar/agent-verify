"""运行历史管理——索引 output/*.json 文件，提供时间序列聚合。

每跑完一次验证，runner 调用 `save_run()` 将结果写入 output/history/。
Dashboard 的 /api/history 和 /api/trends 读取这些文件。
"""

import json
import os
from datetime import datetime
from typing import Any, Dict, List, Optional

_HISTORY_DIR: Optional[str] = None


def set_history_dir(path: str):
    global _HISTORY_DIR
    _HISTORY_DIR = path
    os.makedirs(path, exist_ok=True)


def save_run(meta: Dict[str, Any], summary: Dict[str, Any], records: List[Dict]) -> str:
    """保存一次运行记录，返回 run_id（时间戳）。"""
    if _HISTORY_DIR is None:
        return ""
    run_id = datetime.now().strftime("%Y%m%d-%H%M%S")
    data = {
        "run_id": run_id,
        "time": datetime.now().isoformat(),
        "meta": meta,
        "summary": summary,
        "records": records,
    }
    path = os.path.join(_HISTORY_DIR, f"{run_id}.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    return run_id


def list_runs(limit: int = 20) -> List[Dict[str, Any]]:
    """列出最近的运行记录摘要。"""
    if _HISTORY_DIR is None or not os.path.isdir(_HISTORY_DIR):
        return []
    files = sorted(
        [f for f in os.listdir(_HISTORY_DIR) if f.endswith(".json")],
        reverse=True,
    )
    result = []
    for f in files[:limit]:
        try:
            with open(os.path.join(_HISTORY_DIR, f), "r", encoding="utf-8") as fh:
                data = json.load(fh)
            s = data.get("summary", {})
            result.append({
                "run_id": data.get("run_id", f.replace(".json", "")),
                "time": data.get("time", ""),
                "agent": data.get("meta", {}).get("agent", ""),
                "total": s.get("total", 0),
                "assert_pass": s.get("assert_pass", 0),
                "supervisor_pass": s.get("supervisor_pass", 0),
                "avg_score": s.get("avg_score", 0),
                "converged": s.get("converged", 0),
            })
        except Exception:
            pass
    return result


def get_run(run_id: str) -> Optional[Dict[str, Any]]:
    """获取单次运行的完整数据。"""
    if _HISTORY_DIR is None:
        return None
    # Sanitize run_id to prevent path traversal
    safe_id = run_id.replace("..", "").replace("/", "").replace("\\", "")
    path = os.path.join(_HISTORY_DIR, f"{safe_id}.json")
    if not os.path.isfile(path):
        return None
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def get_trends(limit: int = 20) -> Dict[str, Any]:
    """返回质量分趋势数据，用于前端 Chart.js 折线图。"""
    runs = list_runs(limit)
    runs.reverse()  # oldest first for time series
    return {
        "dates": [r["time"][:16] for r in runs],
        "scores": [r["avg_score"] for r in runs],
        "pass_rates": [round(r["supervisor_pass"] / r["total"] * 100, 1) if r["total"] else 0 for r in runs],
        "totals": [r["total"] for r in runs],
    }
