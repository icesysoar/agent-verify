"""代码自评引擎 —— darwin 9维rubric 应用于 agent-verify 自身代码。

将 darwin-skill 的 Skill 优化方法论映射到 Python 代码质量评估:
  dim1 → 模块docstring + 类型注解
  dim2 → 函数签名清晰度 + 调用链
  dim3 → 异常处理覆盖 + fallback 路径
  dim4 → 关键断言 + gate 检查点
  dim5 → 参数具体性 + 禁止魔法数字
  dim6 → import 组织 + 依赖管理
  dim7 → 架构分层 + 模块内聚
  dim8 → 测试覆盖率 + 实际运行
  dim9 → 反模式检测（裸except/全局变量/循环导入）

棘轮: 每次代码变更后评分，只保留改进。
独立评分: 自评不可信（darwin实证），建议 spawn 子进程跑。
"""

import ast
import hashlib
import json
import os
import sqlite3
import threading
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

_lock = threading.Lock()


# ============================================================
# Python 代码质量 9维rubric（darwin → Python 映射）
# ============================================================

CODE_RUBRIC = {
    "d1_docs": {
        "name": "文档与类型注解",
        "weight": 7,
        "type": "structural",
        "check": "模块级docstring + 公有函数docstring + 类型注解",
        "scoring": {
            10: "所有模块和公有函数有docstring + 类型注解",
            7: "80%+ 有docstring，关键函数有类型注解",
            4: "部分有docstring，无类型注解",
            1: "无docstring或类型注解",
        },
    },
    "d2_workflow": {
        "name": "函数设计清晰度",
        "weight": 12,
        "type": "structural",
        "check": "单函数<50行、参数<5个、单一职责",
        "scoring": {
            10: "90%函数<50行，参数<5，单一职责清晰",
            7: "70%函数<50行",
            4: "有>100行函数或8+参数",
            1: "大量巨型函数",
        },
    },
    "d3_error_handling": {
        "name": "异常处理编码",
        "weight": 12,
        "type": "structural",
        "check": "显式异常类型、fallback路径、不吞异常",
        "scoring": {
            10: "所有网络/文件操作有明确异常类型和fallback",
            7: "80%异常有明确类型",
            4: "有裸except:或pass吞异常",
            1: "大量裸except或无异常处理",
        },
    },
    "d4_gates": {
        "name": "检查点与断言",
        "weight": 6,
        "type": "structural",
        "check": "关键路径有assert/raise、输入校验",
        "scoring": {
            10: "公共API入口有参数校验，关键路径有assert",
            7: "主要入口有校验",
            4: "部分有校验",
            1: "无输入校验",
        },
    },
    "d5_specificity": {
        "name": "代码具体性",
        "weight": 17,
        "type": "structural",
        "check": "禁止魔法数字、模糊变量名、注释兜底",
        "scoring": {
            10: "无魔法数字，变量名自解释，注释只解释'为什么'",
            7: "<5处魔法数字",
            4: "5-15处魔法数字或模糊变量名",
            1: "大量魔法数字",
        },
    },
    "d6_imports": {
        "name": "导入与依赖管理",
        "weight": 4,
        "type": "structural",
        "check": "import组织规范、无循环导入、依赖最小化",
        "scoring": {
            10: "标准库→第三方→本地分组，无循环导入，零新依赖",
            7: "分组规范，无循环导入",
            4: "有import *或混合风格",
            1: "有循环导入",
        },
    },
    "d7_architecture": {
        "name": "架构分层",
        "weight": 12,
        "type": "structural",
        "check": "模块内聚、接口清晰、无跨层调用",
        "scoring": {
            10: "清晰分层（数据/业务/接口），模块<500行",
            7: "有分层但有少量跨层",
            4: "模块职责模糊",
            1: "面条代码",
        },
    },
    "d8_tests": {
        "name": "测试覆盖",
        "weight": 23,
        "type": "effect",
        "check": "每个模块有对应测试，实测能跑通",
        "scoring": {
            10: "每个核心模块有测试，覆盖happy+edge+error",
            7: "主要模块有测试",
            4: "少量测试",
            1: "无测试",
        },
    },
    "d9_anti_patterns": {
        "name": "反模式检测",
        "weight": 6,
        "type": "meta",
        "check": "检测裸except/全局可变状态/深嵌套/f-string注入等",
        "scoring": {
            10: "无已知反模式",
            7: "≤2个低危反模式",
            4: "3-5个反模式",
            1: "5+个反模式",
        },
    },
}

# Python 反模式检测规则
PYTHON_ANTI_PATTERNS = [
    {
        "id": "ap_bare_except",
        "name": "裸except",
        "pattern": "裸except:或except:不指定类型",
        "severity": "high",
        "deduction": 4,
        "fix": "改为 except SpecificException as e:",
    },
    {
        "id": "ap_magic_number",
        "name": "魔法数字",
        "pattern": "函数体内硬编码数值（非0/1/-1/2）",
        "severity": "medium",
        "deduction": 2,
        "fix": "提取为模块级常量",
    },
    {
        "id": "ap_global_state",
        "name": "全局可变状态",
        "pattern": "模块级 list/dict/set 可变对象",
        "severity": "high",
        "deduction": 4,
        "fix": "封装到类或工厂函数",
    },
    {
        "id": "ap_deep_nesting",
        "name": "深嵌套",
        "pattern": ">4层缩进嵌套（if/for/while/try）",
        "severity": "medium",
        "deduction": 3,
        "fix": "提前return或抽取子函数",
    },
    {
        "id": "ap_long_function",
        "name": "巨型函数",
        "pattern": "单个函数>100行",
        "severity": "high",
        "deduction": 5,
        "fix": "拆分为多个小函数",
    },
    {
        "id": "ap_swallow_exception",
        "name": "吞异常",
        "pattern": "except后直接pass或只打印不处理",
        "severity": "high",
        "deduction": 5,
        "fix": "记录日志 + 显式fallback或重抛",
    },
    {
        "id": "ap_not_threadsafe",
        "name": "无线程保护",
        "pattern": "共享状态的函数无锁保护",
        "severity": "medium",
        "deduction": 3,
        "fix": "添加threading.Lock或使用queue",
    },
    {
        "id": "ap_over_1000_lines",
        "name": "超大模块",
        "pattern": "单文件>1000行",
        "severity": "low",
        "deduction": 1,
        "fix": "拆分为多个模块",
    },
]


# ============================================================
# AST 静态分析
# ============================================================

@dataclass
class ModuleAnalysis:
    path: str
    lines: int = 0
    functions: List[Dict] = field(default_factory=list)
    imports: List[str] = field(default_factory=list)
    has_docstring: bool = False
    has_type_annotations: int = 0
    bare_excepts: int = 0
    magic_numbers: int = 0
    deep_nests: int = 0
    long_functions: int = 0
    swallowed_exceptions: int = 0
    global_mutables: int = 0
    classes: int = 0
    anti_patterns: List[Dict] = field(default_factory=list)


class CodeAnalyzer(ast.NodeVisitor):
    """AST 静态分析器。"""

    def __init__(self):
        self.analysis = ModuleAnalysis(path="")
        self._current_func = None
        self._nesting = 0
        self._import_style_issues = 0

    def analyze(self, filepath: str) -> ModuleAnalysis:
        with open(filepath, "r", encoding="utf-8") as f:
            source = f.read()

        self.analysis = ModuleAnalysis(path=filepath)
        self.analysis.lines = source.count("\n") + 1

        try:
            tree = ast.parse(source)
            self.visit(tree)
        except SyntaxError as e:
            self.analysis.anti_patterns.append({
                "id": "ap_syntax",
                "name": f"语法错误: {e.msg}",
                "severity": "critical",
                "deduction": 10,
                "fix": f"修复语法错误 line {e.lineno}",
            })
            return self.analysis

        return self.analysis

    def visit_Module(self, node):
        # 检查模块 docstring
        if (node.body and isinstance(node.body[0], ast.Expr)
                and isinstance(node.body[0].value, (ast.Str, ast.Constant))):
            self.analysis.has_docstring = True
        self.generic_visit(node)

    def visit_FunctionDef(self, node):
        self._current_func = node.name

        # 函数行数
        func_lines = node.end_lineno - node.lineno if node.end_lineno else 0
        if func_lines > 100:
            self.analysis.long_functions += 1
            self.analysis.anti_patterns.append({
                "id": "ap_long_function",
                "name": f"巨型函数 {node.name}({func_lines}行)",
                "severity": "high",
                "deduction": 5,
                "fix": f"拆分为多个子函数",
            })

        # 参数数量
        args = node.args.args + node.args.kwonlyargs
        # 排除 self/cls
        real_args = [a for a in args if a.arg not in ("self", "cls")]
        if len(real_args) > 5:
            self.analysis.anti_patterns.append({
                "id": "ap_many_args",
                "name": f"过多参数 {node.name}({len(real_args)}个)",
                "severity": "medium",
                "deduction": 2,
                "fix": "封装为dataclass或字典",
            })

        # 类型注解
        if node.returns:
            self.analysis.has_type_annotations += 1
        self.analysis.has_type_annotations += sum(
            1 for a in real_args if a.annotation)

        self.analysis.functions.append({
            "name": node.name,
            "lineno": node.lineno,
            "lines": func_lines,
            "args": len(real_args),
        })

        self.generic_visit(node)
        self._current_func = None

    def visit_ClassDef(self, node):
        self.analysis.classes += 1
        self.generic_visit(node)

    def visit_ExceptHandler(self, node):
        # 裸except
        if node.type is None:
            self.analysis.bare_excepts += 1
            self.analysis.anti_patterns.append({
                "id": "ap_bare_except",
                "name": f"裸except at line {node.lineno}",
                "severity": "high",
                "deduction": 4,
                "fix": "改为 except SpecificException as e:",
            })

        # 吞异常
        if len(node.body) <= 1:
            first = node.body[0]
            if isinstance(first, ast.Pass):
                self.analysis.swallowed_exceptions += 1
                self.analysis.anti_patterns.append({
                    "id": "ap_swallow_exception",
                    "name": f"吞异常 at line {node.lineno}",
                    "severity": "high",
                    "deduction": 5,
                    "fix": "记录日志或重抛异常",
                })

        self.generic_visit(node)

    def visit_Constant(self, node):
        # 魔法数字检测
        if isinstance(node.value, (int, float)):
            v = node.value
            if v not in (0, 1, -1, 2, -2, 0.0, 1.0, -1.0, 0.5):
                # 检查是否在赋值或比较中
                self.analysis.magic_numbers += 1
        self.generic_visit(node)

    def visit_If(self, node):
        self._nesting += 1
        if self._nesting > 4:
            self.analysis.deep_nests += 1
            self.analysis.anti_patterns.append({
                "id": "ap_deep_nesting",
                "name": f"深嵌套{self._nesting}层 at line {node.lineno}",
                "severity": "medium",
                "deduction": 3,
                "fix": "提取子函数或提前return",
            })
        self.generic_visit(node)
        self._nesting -= 1

    def visit_For(self, node):
        self._nesting += 1
        if self._nesting > 4:
            self.analysis.deep_nests += 1
        self.generic_visit(node)
        self._nesting -= 1

    def visit_While(self, node):
        self._nesting += 1
        if self._nesting > 4:
            self.analysis.deep_nests += 1
        self.generic_visit(node)
        self._nesting -= 1


# ============================================================
# 评分引擎
# ============================================================

def evaluate_module(filepath: str) -> Dict:
    """评估单个 Python 模块的代码质量。"""
    analyzer = CodeAnalyzer()
    analysis = analyzer.analyze(filepath)

    scores = {}

    # d1: 文档与类型注解
    has_doc = analysis.has_docstring
    has_types = analysis.has_type_annotations
    total_funcs = max(len(analysis.functions), 1)
    type_ratio = has_types / total_funcs if total_funcs else 0
    if has_doc and type_ratio > 0.8:
        scores["d1_docs"] = 10
    elif has_doc and type_ratio > 0.4:
        scores["d1_docs"] = 7
    elif has_doc:
        scores["d1_docs"] = 4
    else:
        scores["d1_docs"] = 1

    # d2: 函数设计
    if total_funcs == 0:
        scores["d2_workflow"] = 7
    else:
        good_funcs = sum(1 for f in analysis.functions
                         if f["lines"] <= 50 and f["args"] <= 5)
        ratio = good_funcs / total_funcs
        if ratio > 0.9: scores["d2_workflow"] = 10
        elif ratio > 0.7: scores["d2_workflow"] = 7
        elif ratio > 0.4: scores["d2_workflow"] = 4
        else: scores["d2_workflow"] = 1

    # d3: 异常处理
    if analysis.bare_excepts == 0 and analysis.swallowed_exceptions == 0:
        scores["d3_error_handling"] = 10
    elif analysis.bare_excepts <= 1 and analysis.swallowed_exceptions == 0:
        scores["d3_error_handling"] = 7
    elif analysis.bare_excepts <= 3:
        scores["d3_error_handling"] = 4
    else:
        scores["d3_error_handling"] = 1

    # d4: 检查点
    # 简单启发: 类数量>0且有异常处理
    if analysis.classes > 0 and scores["d3_error_handling"] >= 7:
        scores["d4_gates"] = 10
    elif scores["d3_error_handling"] >= 4:
        scores["d4_gates"] = 7
    else:
        scores["d4_gates"] = 4

    # d5: 具体性（魔法数字密度）
    loc = max(analysis.lines, 1)
    magic_density = analysis.magic_numbers / loc
    if magic_density < 0.01: scores["d5_specificity"] = 10
    elif magic_density < 0.05: scores["d5_specificity"] = 7
    elif magic_density < 0.1: scores["d5_specificity"] = 4
    else: scores["d5_specificity"] = 1

    # d6: 导入
    scores["d6_imports"] = 7  # 默认良好，详细import分析需扩展

    # d7: 架构（模块规模）
    if analysis.lines < 500:
        scores["d7_architecture"] = 10
    elif analysis.lines < 800:
        scores["d7_architecture"] = 7
    elif analysis.lines < 1000:
        scores["d7_architecture"] = 4
    else:
        scores["d7_architecture"] = 1

    # d8: 测试覆盖（需外部输入，默认给基础分）
    has_test_file = os.path.exists(
        filepath.replace("agent_verify/", "tests/").replace(".py", "_test.py"))
    alt_test = os.path.exists(
        filepath.replace("agent_verify\\", "tests\\").replace(".py", "_test.py"))
    if has_test_file or alt_test:
        scores["d8_tests"] = 10
    else:
        scores["d8_tests"] = 4

    # d9: 反模式
    anti_count = len(analysis.anti_patterns)
    if anti_count == 0:
        scores["d9_anti_patterns"] = 10
    elif anti_count <= 2:
        scores["d9_anti_patterns"] = 7
    elif anti_count <= 5:
        scores["d9_anti_patterns"] = 4
    else:
        scores["d9_anti_patterns"] = 1

    # 加权总分
    total = sum(CODE_RUBRIC[d]["weight"] * scores[d] / 10
                for d in scores)
    total = round(total, 1)

    # 反例扣分
    anti_deduction = sum(ap["deduction"] for ap in analysis.anti_patterns)

    return {
        "file": os.path.basename(filepath),
        "lines": analysis.lines,
        "functions": len(analysis.functions),
        "classes": analysis.classes,
        "total_score": total,
        "adjusted_score": max(0, total - anti_deduction * 0.5),
        "dimensions": scores,
        "anti_patterns": analysis.anti_patterns,
        "anti_count": anti_count,
        "anti_deduction": anti_deduction,
        "bare_excepts": analysis.bare_excepts,
        "magic_numbers": analysis.magic_numbers,
        "long_functions": analysis.long_functions,
        "gate": "PASS" if total >= 50 else "WARN",
    }


def evaluate_project(src_dir: str = None) -> Dict:
    """评估整个项目的代码质量。"""
    if src_dir is None:
        src_dir = os.path.join(os.path.dirname(__file__), "..")
        src_dir = os.path.join(src_dir, "agent_verify")

    results = []
    for root, _, files in os.walk(src_dir):
        for f in files:
            if not f.endswith(".py") or f.startswith("_"):
                continue
            # 跳过测试类文件
            if "test_" in f or f.endswith("_test.py"):
                continue
            filepath = os.path.join(root, f)
            r = evaluate_module(filepath)
            results.append(r)

    results.sort(key=lambda x: x["total_score"], reverse=True)

    all_scores = [r["total_score"] for r in results]
    avg = round(sum(all_scores) / len(all_scores), 1) if all_scores else 0

    # 反模式汇总
    all_anti = []
    for r in results:
        for ap in r["anti_patterns"]:
            all_anti.append({
                "file": r["file"],
                **ap,
            })

    # dist
    dist = {
        "excellent (80+)": len([s for s in all_scores if s >= 80]),
        "good (60-79)": len([s for s in all_scores if 60 <= s < 80]),
        "fair (40-59)": len([s for s in all_scores if 40 <= s < 60]),
        "poor (<40)": len([s for s in all_scores if s < 40]),
    }

    return {
        "total_files": len(results),
        "avg_score": avg,
        "distribution": dist,
        "total_anti_patterns": len(all_anti),
        "anti_patterns": all_anti[:20],
        "modules": results,
        "worst_3": [r for r in results[-3:]] if len(results) >= 3 else results,
        "best_3": results[:3],
    }
