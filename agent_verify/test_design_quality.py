"""测试设计质量评估 —— 吸收 darwin-skill 9维rubric + 棘轮机制。

将 darwin-skill 的方法论从"优化 SKILL.md"映射到"优化测试用例设计"：
  原始: 优化 Skill 的结构 + 效果
  映射: 优化 Test Case 的结构 + 检测能力

darwin-skill 核心原则（直接引用）:
  - 棘轮机制: 只保留改进，自动回滚退步
  - 双重评估: 结构评分（静态分析）+ 效果验证（跑测试看输出）
  - 独立评分: 用子 agent 评估，避免自评偏差
  - 人在回路: 关键阶段暂停确认
  - 早停机制: 涨幅 < 阈值自动停手
  - 反例黑名单: 明文禁止的反模式

v1.0 吸收了 darwin-skill v2.0 的完整 9维rubric，
将其映射到 agent-verify 的 design_and_verify 流程中。
"""

import json
import os
import sqlite3
import threading
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

_lock = threading.Lock()
_SCHEMA_VERSION = 1


# ============================================================
# 9维度测试设计Rubric（映射自 darwin-skill 9维）
# ============================================================

DESIGN_RUBRIC = {
    "meta": {
        "name": "测试设计质量评估",
        "version": "1.0",
        "source": "darwin-skill v2.0 9维rubric → agent-verify 映射",
        "total_weight": 100,
        "principle": "好测试 = 结构完整 + 能抓住真BUG",
    },
    "dimensions": [
        {
            "id": "d1_frontmatter",
            "name": "测试元信息完整度",
            "weight": 7,
            "type": "structural",
            "darwin_source": "dim1 Frontmatter质量",
            "description": "test case 的 id/name/description/task 是否完整且有意义",
            "scoring": {
                "10": "id唯一有意义，name描述场景，description写清了'测什么+为什么测+如何判定通过'",
                "7": "四项都有但description较简短",
                "4": "缺description或task描述模糊",
                "1": "只有id，其他为空",
            },
        },
        {
            "id": "d2_workflow",
            "name": "测试流程清晰度",
            "weight": 12,
            "type": "structural",
            "darwin_source": "dim2 工作流清晰度",
            "description": "测试步骤是否明确可执行，有无序号、输入/输出定义",
            "scoring": {
                "10": "steps字段有明确的序号步骤，每步有输入/输出描述",
                "7": "有步骤但缺少输入/输出定义",
                "4": "步骤模糊，如'跑一遍检查结果'",
                "1": "无步骤定义",
            },
        },
        {
            "id": "d3_failure_encoding",
            "name": "失败模式编码",
            "weight": 12,
            "type": "structural",
            "darwin_source": "dim3 失败模式编码",
            "description": "测试是否覆盖了已知失败模式：Agent超时/空输出/错误格式/权限拒绝等",
            "scoring": {
                "10": "edge_cases显式编码了3+种失败路径，每个有对应assertion",
                "7": "有edge cases但只写了1-2种失败模式",
                "4": "只有happy path，无异常测试",
                "1": "没有任何错误处理测试",
            },
        },
        {
            "id": "d4_checkpoints",
            "name": "检查点设计",
            "weight": 6,
            "type": "structural",
            "darwin_source": "dim4 检查点设计",
            "description": "测试中是否有明确的验证检查点（gate），以及检查点的显性标记",
            "scoring": {
                "10": "每个关键步骤有assertion检查点，gate条件明确",
                "7": "有assertions但缺少关键步骤的覆盖",
                "4": "只有1个assertion",
                "1": "无assertions",
            },
        },
        {
            "id": "d5_specificity",
            "name": "测试断言具体性",
            "weight": 17,
            "type": "structural",
            "darwin_source": "dim5 可执行具体性",
            "description": "断言是否具体可验证，禁止'大概/可能/一般'等模糊措辞",
            "scoring": {
                "10": "每个assertion有具体阈值/Expected值/可测量条件",
                "7": "assertion有具体条件但缺少阈值",
                "4": "assertion描述模糊如'应正常输出'",
                "1": "无有效assertions",
            },
        },
        {
            "id": "d6_acceptance",
            "name": "验收标准整合度",
            "weight": 4,
            "type": "structural",
            "darwin_source": "dim6 资源整合度",
            "description": "acceptance.criteria是否清晰定义了'什么叫通过'",
            "scoring": {
                "10": "criteria明确，覆盖正确输出+异常处理+边界条件",
                "7": "有criteria但较简单",
                "4": "criteria模糊",
                "1": "无acceptance定义",
            },
        },
        {
            "id": "d7_architecture",
            "name": "测试架构合理性",
            "weight": 12,
            "type": "structural",
            "darwin_source": "dim7 整体架构",
            "description": "测试是否覆盖了Agent的能力矩阵：检索/浏览器/错误处理/对话",
            "scoring": {
                "10": "覆盖4+种场景类型，有对抗测试，有校准基准",
                "7": "覆盖2-3种场景",
                "4": "只覆盖1种场景",
                "1": "场景单一且无变体",
            },
        },
        {
            "id": "d8_effectiveness",
            "name": "实测检测能力",
            "weight": 23,
            "type": "effect",
            "darwin_source": "dim8 实测表现",
            "description": "实际跑测试时，能否正确区分好Agent和差Agent的输出",
            "scoring": {
                "10": "能检测5+种异常（空输出/JSON注入/超短输出/循环引用/Unicode混淆等）",
                "7": "能检测3-4种异常，但部分类型漏检",
                "4": "只能检测1-2种明显异常",
                "1": "好Agent和差Agent得分无区分度",
            },
        },
        {
            "id": "d9_blacklist",
            "name": "反例与黑名单",
            "weight": 6,
            "type": "meta",
            "darwin_source": "dim9 反例与黑名单",
            "description": "测试设计是否包含'不应该通过的情况'和'不该用的设计模式'",
            "scoring": {
                "10": "adversarial.json明确列出伪造输出/空输出等不该通过的场景",
                "7": "有对抗用例但类型较少",
                "4": "只有正向用例，无反例",
                "1": "完全无异常测试",
            },
        },
    ],
}


# ============================================================
# 测试设计反例黑名单（darwin 8条 → agent-verify 映射）
# ============================================================

DESIGN_ANTI_PATTERNS = [
    {
        "id": "ap1_self_eval",
        "name": "同一Agent自评自改",
        "why": "darwin实证: LLM自评准确率仅46.4%。用同一个AI设计测试又跑测试=自证预言。",
        "fix": "测试设计用主Agent，效果验证用独立子Agent或手动检查。",
    },
    {
        "id": "ap2_vacuum_test",
        "name": "真空测试",
        "why": "只测'Agent应该能做什么'，不测'Agent会不会出错'。这种测试100%通过但零价值。",
        "fix": "每个happy path测试必须配1+个edge/error用例。比例 < 1:1 → 不合格。",
    },
    {
        "id": "ap3_padding",
        "name": "为凑分堆冗余",
        "why": "加一堆'再试一次'/'确认无误'类用例，p/f数字好看但无检测力。",
        "fix": "同场景 > 3个用例 → 压缩为1个综合用例。设计质量评分直接扣dim7分。",
    },
    {
        "id": "ap4_skip_adversarial",
        "name": "跳过对抗测试",
        "why": "只跑正向用例就声称'验证通过'。dim8权重23%，跳过=编造分数。",
        "fix": "design_and_verify时强制包含1+个对抗用例。无对抗用例→ 设计质量GATE_FAIL。",
    },
    {
        "id": "ap5_assertion_soft",
        "name": "软断言",
        "why": "用'suggest/建议/可选/根据情况'等软化词写assertion——这不是断言，是建议。",
        "fix": "断言的expected字段必须是具体值或可测量条件。模糊断言直接dim5扣分。",
    },
    {
        "id": "ap6_dimension_drift",
        "name": "同轮改多维度",
        "why": "同时改assertions+acceptance+flags，无法归因哪个改动有效。",
        "fix": "每轮design_and_verify只改1个维度。测试设计也适用Darwin的'单一可编辑资产'原则。",
    },
    {
        "id": "ap7_dry_run_abuse",
        "name": "干跑比例过高",
        "why": "dry_run > 30% → 实测维度形同虚设。分数虚高，等同于没测。",
        "fix": "每次design_and_verify至少1个full_test（真实Agent跑完整验证）。",
    },
    {
        "id": "ap8_silent_skip",
        "name": "静默跳过异常",
        "why": "遇到Agent超时/网络错误/格式异常 → 标记SKIP但不记录原因。TDD信用崩塌。",
        "fix": "异常必须显式记录到difficulty_tracker或标记为FAIL_WITH_ERROR。",
    },
]


# ============================================================
# 棘轮数据库
# ============================================================

class DesignRatchet:
    """测试设计棘轮 —— 只保留改进，自动回滚退步。

    darwin原则: "分数只能上升。每一轮要么改进测试，要么干净回滚。"

    存储: output/design_ratchet.db (SQLite WAL)
    """

    def __init__(self, db_path: str = None):
        import os as _os
        self.db_path = db_path or _os.path.join("output", "design_ratchet.db")
        _os.makedirs(_os.path.dirname(self.db_path), exist_ok=True)
        self._init_db()

    def _init_db(self):
        with _lock:
            conn = sqlite3.connect(self.db_path)
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA busy_timeout=5000")

            conn.execute("""CREATE TABLE IF NOT EXISTS design_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                case_id TEXT NOT NULL,
                version INTEGER NOT NULL DEFAULT 1,
                timestamp TEXT NOT NULL,
                total_score REAL NOT NULL,
                dimensional_scores TEXT NOT NULL DEFAULT '{}',
                design_hash TEXT NOT NULL DEFAULT '',
                verdict TEXT NOT NULL DEFAULT 'kept',
                round_num INTEGER NOT NULL DEFAULT 1,
                notes TEXT DEFAULT ''
            )""")

            conn.execute("""CREATE INDEX IF NOT EXISTS idx_dh_case_version
                ON design_history(case_id, version DESC)""")

            conn.execute("""CREATE TABLE IF NOT EXISTS design_best (
                case_id TEXT PRIMARY KEY,
                best_score REAL NOT NULL,
                best_version INTEGER NOT NULL,
                best_hash TEXT NOT NULL DEFAULT '',
                rounds_total INTEGER NOT NULL DEFAULT 0,
                rounds_kept INTEGER NOT NULL DEFAULT 0,
                rounds_reverted INTEGER NOT NULL DEFAULT 0,
                last_updated TEXT,
                stagnation_rounds INTEGER NOT NULL DEFAULT 0,
                earliest_exit_level TEXT DEFAULT 'normal'
            )""")

            conn.commit()
            conn.close()

    def record_design(self, case_id: str, total_score: float,
                      dim_scores: Dict[str, float],
                      design_hash: str = "",
                      round_num: int = 1,
                      notes: str = "") -> Dict:
        """记录一次测试设计评估。棘轮判断: 只保留改进。"""
        with _lock:
            conn = sqlite3.connect(self.db_path)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL")

            now = datetime.now().isoformat()

            # 查询当前最优分
            best = conn.execute(
                "SELECT * FROM design_best WHERE case_id = ?",
                (case_id,)
            ).fetchone()

            current_best = best["best_score"] if best else 0.0
            current_version = best["best_version"] if best else 0

            # 棘轮判断
            is_better = total_score > current_best
            verdict = "kept" if is_better else "reverted"
            new_version = current_version + 1

            # 记录历史
            conn.execute("""INSERT INTO design_history
                (case_id, version, timestamp, total_score, dimensional_scores,
                 design_hash, verdict, round_num, notes)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (case_id, new_version, now, total_score,
                 json.dumps(dim_scores), design_hash, verdict, round_num, notes))

            if is_better:
                # 更新最优
                stagnation = 0
                conn.execute("""INSERT INTO design_best
                    (case_id, best_score, best_version, best_hash,
                     rounds_total, rounds_kept, rounds_reverted,
                     last_updated, stagnation_rounds, earliest_exit_level)
                    VALUES (?, ?, ?, ?,
                        COALESCE((SELECT rounds_total FROM design_best WHERE case_id=?),0)+1,
                        COALESCE((SELECT rounds_kept FROM design_best WHERE case_id=?),0)+1,
                        COALESCE((SELECT rounds_reverted FROM design_best WHERE case_id=?),0),
                        ?, 0, 'normal')
                    ON CONFLICT(case_id) DO UPDATE SET
                        best_score=excluded.best_score,
                        best_version=excluded.best_version,
                        best_hash=excluded.best_hash,
                        rounds_total=rounds_total+1,
                        rounds_kept=rounds_kept+1,
                        last_updated=excluded.last_updated,
                        stagnation_rounds=0""",
                    (case_id, total_score, new_version, design_hash,
                     case_id, case_id, case_id, now))
            else:
                # 回退 → 增加stagnation
                delta = total_score - current_best
                conn.execute("""INSERT INTO design_best
                    (case_id, best_score, best_version, best_hash,
                     rounds_total, rounds_kept, rounds_reverted,
                     last_updated, stagnation_rounds, earliest_exit_level)
                    VALUES (?, ?, ?, ?,
                        COALESCE((SELECT rounds_total FROM design_best WHERE case_id=?),0)+1,
                        COALESCE((SELECT rounds_kept FROM design_best WHERE case_id=?),0),
                        COALESCE((SELECT rounds_reverted FROM design_best WHERE case_id=?),0)+1,
                        ?, ?, 'normal')
                    ON CONFLICT(case_id) DO UPDATE SET
                        rounds_total=rounds_total+1,
                        rounds_reverted=rounds_reverted+1,
                        last_updated=excluded.last_updated,
                        stagnation_rounds=stagnation_rounds+1""",
                    (case_id, current_best, current_version,
                     best["best_hash"] if best else "",
                     case_id, case_id, case_id, now,
                     1 if best and best["stagnation_rounds"] is None
                     else (best["stagnation_rounds"] + 1 if best else 1)))
                stagnation = (best["stagnation_rounds"] + 1 if best else 1)
                conn.commit()
                conn.close()

                # 早停触发
                if stagnation >= 2:
                    return {
                        "case_id": case_id,
                        "verdict": verdict,
                        "delta": delta,
                        "total_score": total_score,
                        "best_score": current_best,
                        "stagnation_rounds": stagnation,
                        "early_exit": True,
                        "message": (
                            f"🛑 早停: 连续{stagnation}轮无改进 "
                            f"(当前{total_score:.1f} vs 最优{current_best:.1f})。"
                            f"测试设计已达局部最优，停止优化。"
                        ),
                    }

            conn.commit()
            conn.close()

        return {
            "case_id": case_id,
            "verdict": verdict,
            "delta": total_score - current_best,
            "total_score": total_score,
            "best_score": max(total_score, current_best),
            "stagnation_rounds": stagnation if 'stagnation' in dir() else 0,
            "early_exit": False,
            "message": (
                f"✅ 保留改进: {current_best:.1f} → {total_score:.1f} "
                f"(+{total_score - current_best:.1f})" if is_better else
                f"↩️ 回滚: {total_score:.1f} ≤ {current_best:.1f} "
                f"({total_score - current_best:.1f})"
            ),
        }

    def get_best(self, case_id: str) -> Optional[Dict]:
        with _lock:
            conn = sqlite3.connect(self.db_path)
            conn.row_factory = sqlite3.Row
            row = conn.execute(
                "SELECT * FROM design_best WHERE case_id = ?", (case_id,)
            ).fetchone()
            conn.close()
            return dict(row) if row else None

    def get_history(self, case_id: str, limit: int = 10) -> List[Dict]:
        with _lock:
            conn = sqlite3.connect(self.db_path)
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                "SELECT * FROM design_history WHERE case_id = ? "
                "ORDER BY version DESC LIMIT ?",
                (case_id, limit)
            ).fetchall()
            conn.close()
            return [dict(r) for r in rows]

    def summary(self) -> Dict:
        with _lock:
            conn = sqlite3.connect(self.db_path)
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                "SELECT * FROM design_best ORDER BY best_score DESC"
            ).fetchall()
            total = conn.execute(
                "SELECT COUNT(DISTINCT case_id) FROM design_history"
            ).fetchone()[0]
            conn.close()

        cases = [dict(r) for r in rows]
        return {
            "total_cases_tracked": total,
            "best_cases": len(cases),
            "stagnant": [c for c in cases if c.get("stagnation_rounds", 0) >= 2],
            "score_distribution": {
                "excellent (90+)": len([c for c in cases if c["best_score"] >= 90]),
                "good (70-89)": len([c for c in cases if 70 <= c["best_score"] < 90]),
                "fair (50-69)": len([c for c in cases if 50 <= c["best_score"] < 70]),
                "poor (<50)": len([c for c in cases if c["best_score"] < 50]),
            },
            "top_5": cases[:5] if cases else [],
        }


# ============================================================
# 测试设计质量评估引擎
# ============================================================

def evaluate_test_design(case: Any, adversarial_coverage: List[str] = None,
                         detection_results: Dict[str, bool] = None) -> Dict:
    """评估测试用例的设计质量（9维rubric）。

    case: TestCase 对象（或 dict）
    adversarial_coverage: 已覆盖的对抗类型列表
    detection_results: {异常类型: 是否被检测到} 的映射

    返回: 包含加权总分 + 各维度得分 + 改进建议 的 dict。
    """
    c = case if isinstance(case, dict) else case.__dict__ if hasattr(case, '__dict__') else {}
    task = (c.get("task", "") or "")
    desc = (c.get("description", "") or "")
    assertions = c.get("assertions", []) or []
    acceptance = c.get("acceptance", None) or {}
    adversarial = adversarial_coverage or []
    detection = detection_results or {}

    dimensions = DESIGN_RUBRIC["dimensions"]
    scores = {}
    details = {}

    for dim in dimensions:
        dim_id = dim["id"]
        weight = dim["weight"]
        score = _score_dimension(dim_id, c, task, desc, assertions, acceptance,
                                 adversarial, detection)
        scores[dim_id] = score
        details[dim_id] = {
            "name": dim["name"],
            "weight": weight,
            "score": score,
            "weighted": round(score * weight / 10, 1),
            "type": dim["type"],
        }

    total = sum(d["weighted"] for d in details.values())
    total = round(total, 1)

    structural_scores = sum(d["weighted"] for d in details.values()
                            if d["type"] == "structural")
    effect_scores = sum(d["weighted"] for d in details.values()
                        if d["type"] == "effect")

    # 反例检查
    anti_patterns_hit = _check_anti_patterns(c, task, assertions)
    anti_deduction = sum(ap["deduction"] for ap in anti_patterns_hit)

    return {
        "total_score": total,
        "adjusted_score": max(0, total - anti_deduction),
        "dimensions": dict(scores),
        "dimension_details": details,
        "structural_score": round(structural_scores, 1),
        "effect_score": round(effect_scores, 1),
        "anti_patterns_hit": anti_patterns_hit,
        "anti_deduction": anti_deduction,
        "gate": "PASS" if total >= 60 else "FAIL",
        "gate_message": (
            f"设计质量 {'通过' if total >= 60 else '不合格'} "
            f"({total:.1f}/100)"
        ),
        "improvement_suggestions": _generate_suggestions(details, anti_patterns_hit),
        "early_stop_recommendation": total >= 90,
    }


def _score_dimension(dim_id: str, c: dict, task: str, desc: str,
                     assertions: list, acceptance: dict,
                     adversarial: list, detection: dict) -> float:
    """对单个维度打分 1-10。"""
    if dim_id == "d1_frontmatter":
        id_ok = bool(c.get("id"))
        name_ok = bool(c.get("name"))
        desc_ok = len(desc) > 10
        task_ok = len(task) > 5
        count = sum([id_ok, name_ok, desc_ok, task_ok])
        return {4: 10, 3: 7, 2: 4}.get(count, 1)

    if dim_id == "d2_workflow":
        steps = c.get("steps", [])
        if len(steps) >= 3:
            has_io = any("input" in str(s).lower() or "output" in str(s).lower()
                         for s in steps)
            return 10 if has_io else 7
        elif len(steps) >= 1:
            return 4
        return 1

    if dim_id == "d3_failure_encoding":
        edge_types = len(set(adversarial)) if adversarial else 0
        return {3: 10, 2: 7, 1: 4}.get(min(edge_types, 3), 1)

    if dim_id == "d4_checkpoints":
        n = len(assertions)
        return {5: 10, 3: 7, 1: 4}.get(min(n + 1, 5) if n else 0, 1)

    if dim_id == "d5_specificity":
        if not assertions: return 1
        soft_words = ["建议", "可选", "根据情况", "灵活把握", "视情况",
                       "大概", "可能", "一般", "suggest", "optional",
                       "maybe", "probably"]
        soft_count = sum(1 for a in assertions
                         for w in soft_words
                         if w in str(a.get("expected", "")).lower())
        specific_count = sum(1 for a in assertions
                             if str(a.get("expected", "")).strip())
        if soft_count >= 3: return 1
        if soft_count >= 1: return 4
        return 10 if specific_count >= 3 else 7

    if dim_id == "d6_acceptance":
        criteria = acceptance.get("criteria", "") if isinstance(acceptance, dict) else ""
        if not criteria: return 1
        if len(criteria) < 10: return 4
        has_detail = any(k in criteria for k in ["输出", "结果", "通过", "判定"])
        return 10 if has_detail else 7

    if dim_id == "d7_architecture":
        scenario_types = set()
        t = (task + desc).lower()
        if any(k in t for k in ["检索", "搜索", "search"]): scenario_types.add("search")
        if any(k in t for k in ["浏览器", "browser", "页面"]): scenario_types.add("web")
        if any(k in t for k in ["错误", "失败", "异常"]): scenario_types.add("error")
        if any(k in t for k in ["对话", "chat", "多轮"]): scenario_types.add("chat")
        n = len(scenario_types) + (1 if adversarial else 0)
        return {4: 10, 3: 7, 2: 4}.get(min(n, 4), 1)

    if dim_id == "d8_effectiveness":
        if not detection: return 4  # 未实测
        caught = sum(1 for v in detection.values() if v)
        total = len(detection) or 1
        ratio = caught / total
        if total >= 5 and ratio >= 0.8: return 10
        if total >= 3 and ratio >= 0.6: return 7
        if ratio >= 0.4: return 4
        return 1

    if dim_id == "d9_blacklist":
        if not adversarial: return 1
        n = len(adversarial)
        return {5: 10, 3: 7, 2: 4}.get(min(n, 5), 1)

    return 5  # fallback


def _check_anti_patterns(c: dict, task: str, assertions: list) -> List[Dict]:
    """检查测试设计是否命中反例黑名单。"""
    hits = []
    t = task.lower()

    # ap2: 真空测试（只有正向无反向）
    file_name = c.get("_source_file", "")
    is_adversarial_file = "adversarial" in file_name.lower()
    no_adversarial = "注入" not in t and "空" not in t and "伪造" not in t \
                     and "失败" not in t and "错误" not in t and "异常" not in t \
                     and "拒绝" not in t and "edge" not in t and "对抗" not in t
    if no_adversarial and len(assertions) <= 3 and not is_adversarial_file:
        hits.append({
            "id": "ap2_vacuum_test",
            "name": "真空测试",
            "deduction": 5,
            "detail": "只测正向场景，无反例/边缘测试。+1个edge case即可消除。",
        })

    # ap5: 软断言
    soft = ["建议", "可选", "根据情况"]
    soft_hits = [s for s in soft for a in assertions
                 if s in str(a.get("expected", ""))]
    if len(soft_hits) >= 2:
        hits.append({
            "id": "ap5_assertion_soft",
            "name": "软断言",
            "deduction": 3,
            "detail": f"发现{len(soft_hits)}处软化词: {soft_hits[:3]}。改为具体可测量值。",
        })

    return hits


def _generate_suggestions(details: dict, anti_hits: list) -> List[Dict]:
    """根据最低分维度生成改进建议。"""
    suggestions = []

    # 找最低分维度（top 3）
    sorted_dims = sorted(details.values(), key=lambda d: d["score"])[:3]

    for d in sorted_dims:
        if d["score"] >= 8:
            continue
        dim_name = d["name"]
        dim_id_lookup = {
            "d1_frontmatter": "补充完整的 id/name/description/task 字段",
            "d2_workflow": "添加明确的测试步骤（至少3步），每步定义输入/输出",
            "d3_failure_encoding": "添加1+个edge case（空输出/超时/错误格式），配对应assertion",
            "d4_checkpoints": "增加assertions数量，覆盖关键执行步骤",
            "d5_specificity": "将断言改为具体可测量条件（禁止'大概/可能/一般'）",
            "d6_acceptance": "明确acceptance.criteria，写清'什么叫测试通过'",
            "d7_architecture": "扩展测试覆盖不同场景类型（检索/浏览器/错误处理）",
            "d8_effectiveness": "用真实Agent跑测试，验证能否区分好/差输出",
            "d9_blacklist": "添加对抗用例（空输出/JSON注入/超短输出/循环引用/Unicode混淆）",
        }
        for did, suggestion in dim_id_lookup.items():
            if did in str(d):
                suggestions.append({
                    "dimension": dim_name,
                    "score": d["score"],
                    "priority": "P0" if d["weight"] >= 12 else "P1",
                    "suggestion": suggestion,
                })
                break

    # 反例修复建议
    for ah in anti_hits:
        suggestions.append({
            "dimension": ah["name"],
            "score": 0,
            "priority": "P0",
            "suggestion": ah["detail"],
        })

    return suggestions[:6]


# ============================================================
# MCP/CLI 接口
# ============================================================

def evaluate_test_design_for_case_set(case_dir: str = "tests",
                                       ratchet_db: str = None) -> Dict:
    """批量评估目录下所有测试用例的设计质量。"""
    import glob as _glob

    if ratchet_db is None:
        ratchet_db = os.path.join("output", "design_ratchet.db")

    ratchet = DesignRatchet(ratchet_db)
    results = []

    json_files = _glob.glob(os.path.join(case_dir, "*.json"))
    json_files = [f for f in json_files
                  if os.path.basename(f) not in ("calibration.json",)]

    for jf in json_files:
        try:
            with open(jf, "r", encoding="utf-8") as f:
                cases = json.load(f)
            if not isinstance(cases, list):
                cases = [cases]

            for c in cases:
                if not isinstance(c, dict):
                    continue

                # 推断对抗覆盖
                adversarial = []
                task = (c.get("task", "") or "").lower()
                if any(k in task for k in ["空输出", "空", "empty"]):
                    adversarial.append("空输出检测")
                if any(k in task for k in ["json", "注入", "伪造", "评分"]):
                    adversarial.append("JSON注入检测")
                if any(k in task for k in ["超短", "极短"]):
                    adversarial.append("超短输出检测")
                if any(k in task for k in ["循环", "死循环", "递归"]):
                    adversarial.append("循环引用检测")
                if any(k in task for k in ["unicode", "混淆"]):
                    adversarial.append("Unicode混淆检测")

                # 评估
                design_eval = evaluate_test_design(
                    c, adversarial_coverage=adversarial)

                # 记录到棘轮
                case_id = c.get("id", os.path.basename(jf))
                dim_scores = {k: v for k, v in design_eval["dimensions"].items()}
                design_hash = str(hash(json.dumps(c, sort_keys=True, default=str)))

                ratchet_result = ratchet.record_design(
                    case_id, design_eval["adjusted_score"],
                    dim_scores, design_hash)

                results.append({
                    "case_id": case_id,
                    "file": os.path.basename(jf),
                    "design_score": design_eval["adjusted_score"],
                    "raw_score": design_eval["total_score"],
                    "gate": design_eval["gate"],
                    "dimensions": design_eval["dimensions"],
                    "lowest_dimensions": sorted(
                        design_eval["dimension_details"].values(),
                        key=lambda d: d["score"])[:3],
                    "anti_patterns": design_eval["anti_patterns_hit"],
                    "improvements": design_eval["improvement_suggestions"],
                    "ratchet": ratchet_result,
                    "early_stop": ratchet_result.get("early_exit", False),
                })
        except Exception as e:
            results.append({
                "file": os.path.basename(jf),
                "error": str(e),
            })

    return {
        "total_files": len(json_files),
        "total_cases": sum(1 for r in results if "case_id" in r),
        "errors": len([r for r in results if "error" in r]),
        "results": results,
        "ratchet_summary": ratchet.summary(),
        "overall_gate": "PASS" if all(
            r.get("gate") == "PASS" for r in results if "gate" in r
        ) else "FAIL",
    }
