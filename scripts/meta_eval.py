"""元评判脚本：用 Ollama 对 agent-verify 框架品质做多维度打分。

评测维度（每维 0-100）：
1. methodology_completeness — 转录方法论覆盖（ACI/双层裁判/回归集/Flag对比）
2. aci_compliance — ACI 合规性（脱离 UI / 中间状态 / 专属接口）
3. dual_layer_correctness — 双层裁判正确性（硬软分离 / 工作流信号融入）
4. extensibility — 可扩展性（接入 Agent / 新用例 / 替换裁判）
5. engineering_quality — 工程品质（零依赖 / CLI / 错误降级 / 超时处理）
6. report_quality — 报告质量（HTML 可读性 / KPI 清晰 / 溯源标记）
7. improvement_gain — 改进增益（预热 / 溯源 / Verbose / 超时可配）

用法：
  python meta_eval.py
（依赖 Ollama 已启动，模型从 AV_LLM_MODEL 读，默认 qwen3.6-35b-uncensored:IQ2_M）
"""

import os
import sys
import json
import urllib.request
from typing import Dict, Any, Optional

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def collect_evidence() -> Dict[str, Any]:
    root = os.path.dirname(os.path.abspath(__file__))
    ev: Dict[str, Any] = {}

    # 文件清单
    files = []
    for d in ["agent_verify", "tests", "config"]:
        dp = os.path.join(root, d)
        if os.path.isdir(dp):
            for f in sorted(os.listdir(dp)):
                if f.endswith(".py") or f.endswith(".json"):
                    fp = os.path.join(dp, f)
                    files.append(f"{d}/{f} ({os.path.getsize(fp)}B)")
    ev["files"] = files

    # 代码行数
    loc = {}
    for fname in ["case.py", "flags.py", "assertion.py", "supervisor.py",
                  "demo_agent.py", "report.py", "runner.py"]:
        fp = os.path.join(root, "agent_verify", fname)
        if os.path.isfile(fp):
            with open(fp, encoding="utf-8") as f:
                loc[fname] = len(f.readlines())
    ev["loc"] = loc

    # 最近运行报告
    json_report = os.path.join(root, "output", "report.json")
    if os.path.isfile(json_report):
        with open(json_report, encoding="utf-8") as f:
            rpt = json.load(f)
        ev["last_run"] = {
            "meta": rpt.get("meta", {}),
            "summary": rpt.get("summary", {}),
        }

    # 功能清单
    ev["features"] = [
        "Feature Flag 开关对比（同用例开/关 Flag 跑两次对比）",
        "确定性断言 5 种类型（tool_triggered/min_steps/min_state_data/workflow_finished/coverage）",
        "LLM 裁判 OpenAI / Ollama 双模式",
        "JSON format 自动降级（Ollama 不支持 response_format 时自动回退）",
        "工作流结构信号融入裁判（workflow_finished=False 强制压分）",
        "模型预热 pre_warm()",
        "裁判来源溯源 source 字段（llm/heuristic/dummy）",
        "Verbose 逐用例输出模式",
        "超时可配 AV_LLM_TIMEOUT",
        "HTML + JSON 双格式报告",
        "零第三方依赖（纯标准库）",
        "中文停用字 Heuristic 打分",
    ]

    return ev


def _call_ollama(prompt: str, model: str, timeout: int = 180) -> Optional[str]:
    url = "http://localhost:11434/v1/chat/completions"
    body = json.dumps({
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0,
    }).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.loads(r.read().decode("utf-8"))
        return data["choices"][0]["message"]["content"]
    except Exception as e:
        print(f"[meta_eval] LLM 调用失败: {e}")
        return None


def main():
    model = os.environ.get("AV_LLM_MODEL", "qwen3.6-35b-uncensored:IQ2_M")
    evidence = collect_evidence()

    prompt = (
        "你是一个独立的软件质量评审专家。请对以下 AI Agent 自动化验证框架（agent-verify）"
        "的品质进行多维度打分。\n\n"
        "【背景】该框架实现了《AI Agent 开发效率优化》转录中的方法论：ACI 架构改造、"
        "双层裁判（确定性断言 + LLM 量化裁判）、回归测试集、Feature Flag 对比。"
        "本次改进增加了：模型预热、裁判来源溯源、Verbose 输出、可配超时等。\n\n"
        "【框架证据】\n"
        + json.dumps(evidence, ensure_ascii=False, indent=2) + "\n\n"
        "【评分规则】对以下 7 个维度打分（每维 0-100），并给出平均总分。"
        "返回 **严格 JSON** 且不含任何额外文字。JSON 格式如下：\n"
        "{\n"
        '  "methodology_completeness": {"score":0-100, "reason":"中文简述"},\n'
        '  "aci_compliance": {"score":0-100, "reason":"中文简述"},\n'
        '  "dual_layer_correctness": {"score":0-100, "reason":"中文简述"},\n'
        '  "extensibility": {"score":0-100, "reason":"中文简述"},\n'
        '  "engineering_quality": {"score":0-100, "reason":"中文简述"},\n'
        '  "report_quality": {"score":0-100, "reason":"中文简述"},\n'
        '  "improvement_gain": {"score":0-100, "reason":"中文简述"},\n'
        '  "overall_score": 0-100,\n'
        '  "overall_verdict": "一句话总评（中文）"\n'
        "}\n\n"
        "严格只返回 JSON，不要有任何前缀或后缀文字。"
    )

    print(f"[meta_eval] 模型: {model}")
    print(f"[meta_eval] 证据: {len(evidence.get('files',[]))} 文件, "
          f"{sum(evidence.get('loc',{}).values())} 行代码")
    print("[meta_eval] Ollama 评判中（预计 30-60s）...\n")

    raw = _call_ollama(prompt, model)
    if not raw:
        print("[meta_eval] 调用失败")
        return 1

    # 尝试解析 JSON（Ollama 有时会在 JSON 外包裹说明文字）
    try:
        # 提取第一个 { 到最后一个 } 的内容
        start = raw.find("{")
        end = raw.rfind("}") + 1
        result = json.loads(raw[start:end])
    except json.JSONDecodeError:
        print(f"[meta_eval] JSON 解析失败，原始响应:\n{raw[:500]}")
        return 1

    # 漂亮输出
    dims = ["methodology_completeness", "aci_compliance", "dual_layer_correctness",
            "extensibility", "engineering_quality", "report_quality", "improvement_gain"]
    dim_labels = {
        "methodology_completeness": "方法论完整性",
        "aci_compliance": "ACI 合规性",
        "dual_layer_correctness": "双层裁判正确性",
        "extensibility": "可扩展性",
        "engineering_quality": "工程品质",
        "report_quality": "报告质量",
        "improvement_gain": "改进增益",
    }

    print("=" * 60)
    lines = []
    for d in dims:
        if d not in result:
            continue
        entry = result[d]
        s = entry.get("score", "?")
        r = entry.get("reason", "-")
        label = dim_labels.get(d, d)
        # 根据分数选颜色标记
        if isinstance(s, (int, float)) and s >= 80:
            tag = "+++++"
        elif isinstance(s, (int, float)) and s >= 60:
            tag = " +++ "
        elif isinstance(s, (int, float)) and s >= 40:
            tag = "  ~  "
        else:
            tag = "  -  "
        print(f"  {tag}  {label:10s}  {s:5.1f}  {r}")
        lines.append(s if isinstance(s, (int, float)) else 0)

    avg = sum(lines) / len(lines) if lines else 0
    print("-" * 60)
    print(f"  维度平均  {avg:.1f}")
    if "overall_score" in result:
        print(f"  LLM 总评  {result['overall_score']}")
    if "overall_verdict" in result:
        print(f"\n  > {result['overall_verdict']}")

    # 保存为 JSON
    out_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "output", "meta_eval.json")
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump({"evidence": evidence, "evaluation": result}, f, ensure_ascii=False, indent=2)
    print(f"\n[meta_eval] 结果已保存: {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
