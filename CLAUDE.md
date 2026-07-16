# agent-verify

AI Agent 自动化验证框架——任何 Agent 接入后自动获得测试设计、回归执行、Scorecard 门禁能力。

## 速查表

| 项 | 值 |
|---|-----|
| 名称 | agent-verify |
| 版本 | 2.0.0 |
| 入口 | `python run.py` |
| MCP 入口 | `python agent_verify_mcp_server.py` |
| 仪表盘 | `python run.py --dashboard` (localhost:19999) |
| 技能仓库 | `skills/agent-verify/SKILL.md` |
| Wiki 真相源 | `.autocode/wiki/` |
| 证据账本 | `output/evidence.db` (SQLite v2, WAL + stale 追踪) |
| Agent 记忆 | `output/agent_memory.db` (SQLite, 4表画像+弱项+趋势) |
| 设计模式库 | `agent_verify/pattern_library.py` (含 Curator 生命周期) |
| 后台审查 | `output/reviews/` (daemon 线程异步审查报告) |

## 项目结构

```
agent-verify/
├── run.py                          # CLI 入口
├── agent_verify_mcp_server.py      # MCP Server (5 tools)
├── agent_verify/                   # 核心引擎 (31 个模块, ~7900 行)
│   ├── verify_core.py             # 单用例验证逻辑 (v3: stale + loop + memory)
│   ├── runner.py                  # CLI + Pipeline + CI + Schedule
│   ├── pipeline.py                # 多 Agent DAG 编排
│   ├── case.py                    # 测试用例模型
│   ├── evidence.py                # 证据账本 v2 (stale 追踪 + 时效性)
│   ├── agent_memory.py            # Agent 行为记忆 (画像+弱项+趋势)
│   ├── error_classifier.py        # 结构化错误分类 (30+ 类型)
│   ├── sub_verifier.py            # 子代理隔离 (独立 run_id + 并行)
│   ├── background_review.py       # 后台异步审查 (daemon 线程)
│   ├── atomic.py                  # 原子写入 v2 (权限保留 + EXDEV fallback)
│   ├── truthy.py                  # 共享布尔转换 (集中化解析)
│   ├── flags.py                   # Feature Flag 管理
│   ├── assertion.py               # 第一层：确定性断言
│   ├── supervisor.py              # 第二层：LLM 裁判
│   ├── hooks.py                   # Hook 拦截 + Scorecard 门禁
│   ├── evidence.py                # 验证证据账本 (SQLite)
│   ├── knowledge.py               # Wiki 知识沉淀
│   ├── pattern_library.py         # 设计模式库
│   ├── agent_adapter.py           # Agent ACI 接入 (HTTP/CLI/Python/MCP)
│   ├── mcp_adapter.py             # MCP Client (JSON-RPC stdio)
│   ├── demo_agent.py              # 内置示例 Agent
│   ├── report.py                  # HTML/JSON 报告
│   └── dashboard.py               # 实时仪表盘
├── config/                        # 配置
│   ├── flags.json                 # Flag 定义
│   ├── hooks.json                 # Hook 规则
│   └── pipeline.json              # DAG 流水线定义
├── tests/                         # 测试用例集 (13 cases, 5 scenarios)
├── examples/                      # 适配器示例
├── output/                        # 报告 + evidence.db
├── .autocode/wiki/                # Wiki 真相源
│   ├── test-cases/               # 用例详情 .md
│   ├── history/                  # 运行历史 .md
│   ├── test-standards/           # 标准索引 INDEX.md
│   ├── tasks/                    # 任务
│   ├── vision/                   # 里程碑
│   ├── features/                 # 功能
│   ├── concepts/                 # 编译概念
│   └── reference/                # 设计文档
├── .workbuddy/skills/agent-verify/ # Skill 定义
└── ACI_SPEC.md                    # ACI 接入规范
```

## Wiki 真相源→派生缓存

| 真相源 | 派生缓存 | 重建命令 |
|--------|---------|---------|
| `tests/*.json` | `pattern_library.py` 内存缓存 | 自动加载 |
| `.autocode/wiki/test-cases/*.md` | `design_and_verify` 模板 | 每次 run |
| `output/evidence.db` | `.autocode/wiki/history/*.md` | 每次 run |
| `config/hooks.json` | `hooks.py` 规则缓存 | 启动时加载 |

## 开发规范

- Python 3.13.12 managed (`C:/Users/Soara/.workbuddy/binaries/python/versions/3.13.12/python.exe`)
- 零第三方依赖（纯标准库）
- Ollama 本地模型做裁判（qwen3.6-35b-uncensored:IQ2_M）
- 中文 commit message
- 技能同步：`E:/WorkBuddy/AIproject-team/scripts/sync-skills.ps1`

## 连入 AIproject-team

- 技能名册：`E:/WorkBuddy/AIproject-team/skills/agent-verify/SKILL.md`
- MCP 配置：`~/.workbuddy/mcp.json` → `agent-verify` server
- Skill 同步：`AIproject-team/scripts/sync-skills.ps1` 自动分发到 6 平台
