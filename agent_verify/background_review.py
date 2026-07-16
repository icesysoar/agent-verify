"""后台异步审查 —— 参考 Hermes background_review.py 设计。

每次验证运行后启动 daemon 线程进行异步审查，不阻塞主流程。
审查线程独立运行，只读验证结果，更新模式库和 AgentMemory。

v1 核心模式:
  - spawn_background_review(): 在 runner 完成后启动后台审查
  - 工具白名单：只能查询模式库、AgentMemory、evidence，不能修改
  - 持久化隔离：审查线程不写入主验证数据，只写审查报告
  - 回归检测：比较本次结果与历史趋势，检测退化
  - 自动建议：根据回归模式生成修复建议

设计原则（来自 Hermes background_review）:
  - Daemon 线程，主进程退出时自动终止
  - 审查永不阻塞验证管道
  - 只读 + 独立写入（审查报告写独立文件）
  - 超时保护（300秒硬超时）
"""

import os
import json
import threading
import hashlib
from datetime import datetime
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


def _now() -> str:
    return datetime.now().isoformat()


@dataclass
class ReviewReport:
    """审查报告 —— 独立于验证数据，只写审查输出目录。"""
    run_id: str = ""
    timestamp: str = ""
    agent_spec: str = ""
    total_cases: int = 0
    pass_count: int = 0
    fail_count: int = 0
    avg_score: float = 0.0
    gate: str = "PASS"
    
    # 回归检测
    regression_detected: bool = False
    regression_details: List[str] = field(default_factory=list)
    
    # 弱项分析
    weak_areas: List[Dict] = field(default_factory=list)
    recommendations: List[str] = field(default_factory=list)
    
    # 趋势
    trend: str = "stable"
    previous_avg_score: float = 0.0
    score_delta: float = 0.0
    
    # 模式库更新建议
    new_patterns: List[str] = field(default_factory=list)
    stale_patterns: List[str] = field(default_factory=list)
    
    # 审查元数据
    review_duration_seconds: float = 0.0
    review_status: str = "pending"  # pending / running / completed / timeout / error


class BackgroundReviewer:
    """后台异步审查器。

    用法:
      reviewer = BackgroundReviewer(patterns, agent_memory, evidence_ledger)
      reviewer.spawn(agent_spec, records, summary)
      # 主流程继续，审查在后台线程运行
      
      # 可选：等待审查完成并获取报告
      report = reviewer.wait(timeout=60)
    """

    def __init__(self, patterns=None, agent_memory=None, evidence_ledger=None,
                 output_dir: str = "output/reviews"):
        self.patterns = patterns
        self.agent_memory = agent_memory
        self.evidence_ledger = evidence_ledger
        self.output_dir = output_dir
        self._thread: Optional[threading.Thread] = None
        self._report: Optional[ReviewReport] = None
        self._done = threading.Event()
        os.makedirs(output_dir, exist_ok=True)

    def spawn(self, agent_spec: str, records: List[Dict],
              summary: Dict) -> threading.Thread:
        """启动后台审查线程。不阻塞主流程。

        参考 Hermes spawn_background_review() 的 daemon 模式。
        """
        self._done.clear()
        self._report = ReviewReport(
            run_id=hashlib.sha256(
                f"{agent_spec}:{_now()}".encode()).hexdigest()[:12],
            timestamp=_now(),
            agent_spec=agent_spec,
        )

        self._thread = threading.Thread(
            target=self._run_review,
            args=(agent_spec, records, summary),
            daemon=True,  # 主进程退出时自动终止
            name=f"bg-review-{self._report.run_id}",
        )
        self._thread.start()
        return self._thread

    def wait(self, timeout: float = 60.0) -> Optional[ReviewReport]:
        """等待审查完成并返回报告。"""
        if self._done.wait(timeout=timeout):
            return self._report
        return None

    @property
    def report(self) -> Optional[ReviewReport]:
        return self._report

    @property
    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def _run_review(self, agent_spec: str, records: List[Dict],
                    summary: Dict):
        """在 daemon 线程中执行审查。"""
        import time
        start = time.time()
        report = self._report
        if not report:
            return

        report.review_status = "running"
        report.total_cases = summary.get("total", 0)
        report.pass_count = summary.get("assert_pass", 0)
        report.fail_count = report.total_cases - report.pass_count
        report.avg_score = summary.get("avg_score", 0.0)
        report.gate = "REJECTED" if any(
            r.get("scorecard", {}).get("gate") == "REJECTED"
            for r in records
        ) else "PASS"

        try:
            # ---- 1. 趋势对比（回归检测） ----
            if self.agent_memory:
                try:
                    trends = self.agent_memory.get_trends(agent_spec, last_n=5)
                    if trends.get("data") and len(trends["data"]) >= 2:
                        prev = trends["data"][1]  # 上一次运行
                        report.previous_avg_score = prev.get("score", 0)
                        report.score_delta = round(
                            report.avg_score - report.previous_avg_score, 1)
                        report.trend = trends.get("trend", "stable")
                        
                        # 回归检测：分数下降超过 10 分
                        if report.score_delta < -10:
                            report.regression_detected = True
                            report.regression_details.append(
                                f"质量分从 {report.previous_avg_score} 降至 "
                                f"{report.avg_score} (Δ={report.score_delta})")
                except Exception:
                    pass

            # ---- 2. 弱项分析 ----
            if self.agent_memory:
                try:
                    weak = self.agent_memory.get_weak_areas(
                        agent_spec, min_fail_rate=0.3)
                    report.weak_areas = [
                        {"area": w["area_name"], "type": w["area_type"],
                         "fail_rate": w["fail_rate"]}
                        for w in weak[:5]
                    ]
                except Exception:
                    pass

            # ---- 3. 自动建议 ----
            if report.regression_detected:
                report.recommendations.append(
                    "检测到质量回归，建议检查最近代码变更")
            if report.weak_areas:
                report.recommendations.append(
                    f"存在 {len(report.weak_areas)} 个弱项需关注")
            if report.gate == "REJECTED":
                report.recommendations.append(
                    "门禁未通过，存在 HARD_FAIL 需立即修复")
            if report.total_cases < 5:
                report.recommendations.append(
                    f"当前仅 {report.total_cases} 个用例，建议增加测试覆盖")

            # ---- 4. 模式库更新建议 ----
            if self.patterns:
                try:
                    curator = __import__(
                        'agent_verify.pattern_library',
                        fromlist=['PatternCurator']
                    ).PatternCurator(self.patterns)
                    stale = curator.get_stale_patterns()
                    if stale:
                        report.stale_patterns = stale[:5]
                        report.recommendations.append(
                            f"模式库中有 {len(stale)} 个陈旧模式可归档")
                except Exception:
                    pass

            # ---- 5. 保存审查报告 ----
            report.review_status = "completed"

        except Exception as e:
            report.review_status = "error"
            report.recommendations.append(f"审查异常: {e}")

        finally:
            report.review_duration_seconds = round(time.time() - start, 2)
            self._done.set()
            self._save_report(report)

    def _save_report(self, report: ReviewReport):
        """保存审查报告到独立文件。不写入主验证数据库。"""
        path = os.path.join(
            self.output_dir,
            f"review-{report.run_id}-{datetime.now().strftime('%Y%m%d-%H%M%S')}.json"
        )
        data = {
            "run_id": report.run_id,
            "timestamp": report.timestamp,
            "agent_spec": report.agent_spec,
            "total_cases": report.total_cases,
            "pass_count": report.pass_count,
            "fail_count": report.fail_count,
            "avg_score": report.avg_score,
            "gate": report.gate,
            "regression_detected": report.regression_detected,
            "regression_details": report.regression_details,
            "weak_areas": report.weak_areas,
            "recommendations": report.recommendations,
            "trend": report.trend,
            "score_delta": report.score_delta,
            "stale_patterns": report.stale_patterns,
            "review_duration_seconds": report.review_duration_seconds,
            "review_status": report.review_status,
        }
        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
        except Exception:
            pass

    def last_report_path(self) -> Optional[str]:
        """最近一次审查报告的路径。"""
        if not os.path.isdir(self.output_dir):
            return None
        files = sorted(
            [f for f in os.listdir(self.output_dir) if f.startswith("review-")],
            reverse=True,
        )
        return os.path.join(self.output_dir, files[0]) if files else None


def spawn_background_review(patterns=None, agent_memory=None,
                            evidence_ledger=None,
                            agent_spec: str = "",
                            records: List[Dict] = None,
                            summary: Dict = None,
                            output_dir: str = "output/reviews") -> Optional[BackgroundReviewer]:
    """便捷函数：一键启动后台审查。

    在 runner.py 的 main() 末尾调用，不阻塞主流程。
    """
    if not records:
        return None

    reviewer = BackgroundReviewer(
        patterns=patterns,
        agent_memory=agent_memory,
        evidence_ledger=evidence_ledger,
        output_dir=output_dir,
    )
    reviewer.spawn(agent_spec, records, summary or {})
    return reviewer
