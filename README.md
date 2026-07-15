# Agent 自动化验证框架 (agent-verify)

把《AI Agent 开发效率优化》转录里的「自动化验证体系」做成一个**可立即运行的 Python CLI 系统**，
目标是把 90% 的人工手动验证耗时，转成标准化、可重复、可量化的机器验证。

> 纯标准库实现，零第三方依赖，`python run.py` 即可跑通。

---

## 一、与转录方法论的一一对应

| 转录模块 | 本框架实现 | 文件 |
|---|---|---|
| 验证不对称性 / 验证者定律 | 把"主观人工验证"固化为断言 + 量化裁判 | `assertion.py` / `supervisor.py` |
| 第一步：ACI 架构改造（前后端分离、命令行调用、留存中间状态） | `DemoAgent.run()` 脱离 UI 独立运行，返回完整 `AgentResult`（steps/tool_calls/state_data/coverage） | `demo_agent.py` |
| 第二步：双层裁判（确定性断言 + LLM 量化裁判） | 第一层 `evaluate()` 硬指标；第二层 `Supervisor.judge()` 软性打分 | `assertion.py` / `supervisor.py` |
| 第三步：回归测试集 + Feature Flag 开关对比 | `TestCase` + `FlagManager`，同一用例开/关 Flag 对比 | `case.py` / `flags.py` |
| 第四步：全自动验证闭环 | `runner.main()` 批量跑全套回归 -> 生成 HTML/JSON 报告 | `runner.py` / `report.py` |

**ACI 三大核心问题验证**：
1. 脱离 UI 能否独立运行？→ `DemoAgent` 纯函数式 `run(task, flags)`，无前端依赖。
2. 是否留存完整中间状态？→ `AgentResult` 含 steps / tool_calls / state_data。
3. 是否配置专属接口供 AI 调用？→ 本框架即"调用方"，直接读取 `to_dict()`。

---

## 二、快速开始

```bash
cd agent-verify
python run.py
# 产出：output/report.html  output/report.json
```

常用参数：

```bash
python run.py --cases tests/hp_01.json          # 只跑指定用例
python run.py --supervisor llm                  # 用真实 LLM 裁判（需配环境变量）
python run.py --out dist                        # 指定报告目录
```

用 LLM 裁判（独立、中立，优于兜底启发式）：

**OpenAI / 云端 API**：
```bash
# Windows CMD
set AV_LLM_URL=https://api.openai.com/v1/chat/completions
set AV_LLM_KEY=sk-xxx
set AV_LLM_MODEL=gpt-4o-mini
python run.py --supervisor llm
```

**Ollama 本地模型**（需先在后台启动 `ollama serve`）：
```bash
# Windows CMD
set AV_LLM_URL=http://localhost:11434/v1/chat/completions
set AV_LLM_MODEL=qwen2.5:7b
set AV_LLM_USE_JSON_FORMAT=0
python run.py --supervisor llm
```
Ollama 无需 `AV_LLM_KEY`；`AV_LLM_USE_JSON_FORMAT=0` 跳过 `response_format`（部分模型不支持 JSON mode，裁判通过 Prompt 强制 JSON 输出）。

---

## 三、目录结构

```
agent-verify/
├── run.py                 # CLI 入口
├── agent_verify/
│   ├── case.py            # 测试用例 / 断言 / 验收标准模型
│   ├── flags.py           # Feature Flag 管理
│   ├── assertion.py       # 第一层：确定性断言
│   ├── supervisor.py      # 第二层：裁判（Heuristic 兜底 + LLM 可选）
│   ├── demo_agent.py      # ACI 兼容示例 Agent（可替换为真实 Agent）
│   ├── report.py          # HTML / JSON 报告
│   └── runner.py          # 编排：加载用例 -> 跑 Agent -> 双层裁判 -> 报告
├── config/flags.json      # Flag 定义（默认开关）
├── tests/happy_path.json  # 快乐路径回归集
├── tests/edge_cases.json  # 边缘/脆弱场景（演示 Flag 对比）
└── output/                # 生成的报告
```

---

## 四、扩展：接入你真实的 Agent

框架与具体 Agent 解耦，只需让真实 Agent 满足 ACI 契约：

1. 实现 `run(task: str, flags: dict) -> AgentResult`（或写一个适配层把你的 Agent 输出映射成 `AgentResult`）。
2. 在 `runner.py` 的 `agent = DemoAgent()` 处替换为你的 Agent。
3. 在 `tests/*.json` 增补回归用例：写明 `task`、开/关哪些 `flags`、第一层 `assertions`、第二层 `acceptance` 验收标准。
4. 配置 LLM 裁判环境变量，获得可靠 PASS/FAIL。

这样即构成一个"定义正确标准 -> AI 自主迭代 -> 双层裁判量化 -> 反向优化"的自动闭环，
开发者从"反复手动验证"转为"搭建可验证的系统架构"。
