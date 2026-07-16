---
name: agent-verify
version: "2.0.0"
description: AI Agent 验证流水线——设计测试、跑回归、出Scorecard门禁。只跑不改。v2.0 新增 Agent 能力探测与自助接入。
auto_trigger: true
triggers:
  - "验证"
  - "/verify"
  - "跑测试"
  - "测试一下"
  - "回归测试"
  - "测一下"
  - "跑全量"
  - "质量分"
  - "接入"
  - "onboard"
protected_dirs:
  - "E:/WorkBuddy/Agent System/agent-verify/agent_verify/"
  - "E:/WorkBuddy/Agent System/agent-verify/config/"
  - "E:/WorkBuddy/Agent System/agent-verify/agent_verify_mcp_server.py"
  - "E:/WorkBuddy/Agent System/agent-verify/run.py"
  - "E:/WorkBuddy/Agent System/agent-verify/CLAUDE.md"
---

# 🛡 agent-verify v2.0.0 —— 只跑不改

## ⚠️ 角色边界（读三遍）

你是**验证管道的使用者**，不是 agent-verify 的维护者。

1. **你只能调用 MCP 工具**——`verify_agent`、`design_and_verify`、`task_create_pipeline` 等
2. **你绝对不能修改 agent-verify 的代码**——不碰 agent_verify/*.py、config/*.json、run.py
3. **你绝对不能修改测试用例**——tests/*.json 由 design_and_verify 自动生成
4. agent-verify 项目目录对你是**只读**的

违反以上任何一条 = 你角色错了。你接入来是**用这个系统验证你自己的工作**，不是改这个系统。

---

## ⚡ 核心工作流：定制测试 → 跑验证 → 出门禁 → 存模板

**v3.1 核心理念：demo 用例是框架自测用的，不是你该跑的。你应该根据自己的任务定制测试内容。测试完成后，流程固化为模板，后续相似 Agent 一键复用。**

```
你的任务 → design_and_verify → verify_agent → get_scorecard → save_flow_template
                                                                        ↓
                                                          后续新 Agent → match_flow_template → 一键复用
```

**永远不要直接跑 verify_agent 而跳过 design_and_verify**——那样只会得到无关的 demo 结果。

---

## 🚀 首次接入五步走（新 Agent 必读）

如果你是**第一次被接入 agent-verify**，必须按以下顺序操作：

```
Step 1: get_aci_spec     → 了解 ACI 输出契约（你的输出必须是什么格式）
Step 2: agent_probe       → 注册你的能力（你有哪些工具/Flag/浏览器支持）
Step 3: design_and_verify → 根据你的任务需求生成定制测试用例
Step 4: verify_agent      → 跑你自己设计的测试（自动优先选择你的定制用例）
Step 5: get_scorecard     → 看门禁结果
Step 6: save_flow_template → 将整个测试流程固化为模板（后续 Agent 可复用）
```

**⚠️ 跳过 Step 3 直接跑 verify_agent 的后果**：
- v3.1 起会返回 `NO_TESTS` 并引导你去 design_and_verify
- 不再允许用 demo 用例滥竽充数

### Step 3 细节：design_and_verify（最重要的一步）

```json
// 根据你的任务描述生成定制测试用例
{
  "requirement": "打开 weather 页面，搜索北京天气，确认返回结果包含温度",
  "agent": "http://localhost:9000",
  "scenario": "web",
  "run_now": true
}
// 返回：已生成测试用例 + 立即跑验证 + 门禁结果
// 生成的文件保存在 tests/ 目录，带 _agent_spec 标记
```

**你可以在一次会话中多次调用 design_and_verify**——每次都是为你的 Agent 积累定制测试集。

### Step 1 细节：get_aci_spec

```json
// 调用 get_aci_spec（无需参数）
{}
// 返回 ACI 契约——重点看 output.quick_reference.output 里的字段定义
// 你必须在 POST /run 的响应中返回这个格式的 JSON
```

### Step 2 细节：agent_probe

```json
// 先拿模板：
{"action": "probe_template", "agent_spec": "http://localhost:9000"}
// 按模板填写后注册：
{
  "action": "register",
  "agent_spec": "http://localhost:9000",
  "tools": ["search", "browser_navigate", "browser_snapshot"],
  "flags": ["memory", "retry", "browser"],
  "browser": "full",
  "scenarios": ["general", "web"],
  "description": "我是 Marvis 检索 Agent，支持浏览器交互和多源检索"
}
// 注册成功后，design_and_verify 会自动裁剪测试
```

### Step 2 替代：快速检查

```json
// 如果怀疑自己已注册过：
{"action": "check", "agent_spec": "http://localhost:9000"}
// 返回 registered: true/false
```

---

## CHECKPOINT — 每次代码变更后

你写完一段代码 → 调 `verify_agent`（默认 `{"agent":"demo"}`），展示门禁。
跳过此步骤 = 违反 TDD 原则。

## CHECKPOINT — 裁判校准（v2.1 新增）

**每次修改 agent_verify/ 核心代码后**，必须跑校准测试验证裁判系统未退化：
```bash
python tests/run_calibration.py
```
预期: calib-100 score≥80, calib-50 score [40,65], calib-0 score≤25
失败 → 🛑 不提交代码，先排查裁判系统是否被意外破坏。
ADL 协议: 稳定性 > 一切。校准退化 = 阻断。

## 自动触发条件

| 场景 | 调用 | 参数 |
|------|------|------|
| 首次接入/新Agent | get_aci_spec → agent_probe → design_and_verify | 依次调用 |
| 你写完代码 | `verify_agent` | `{"agent":"demo"}` |
| 用户说"验证/测试/跑一下" | `verify_agent` | 默认 |
| 用户描述新需求 | `design_and_verify` | `{"requirement":"需求原文"}` |
| 会话结束 | `get_scorecard` | 汇报门禁+质量分 |

## 快速调用

| 用户说 | 你调 |
|--------|------|
| "接入/onboard" | `get_aci_spec` → `agent_probe` |
| "注册能力" | `agent_probe {"action":"probe_template"}` |
| "验证" | `verify_agent` |
| "验证 http://xxx" | `verify_agent {"agent":"http://xxx"}` |
| "设计测试：XXX" | `design_and_verify {"requirement":"XXX"}` |
| "门禁" | `get_scorecard` |
| "创建流水线" | `task_create_pipeline` |

## 回复格式（强制）

```
🟢/🔴 门禁: PASS/REJECTED | 质量分: NN
  case-01 PASS 95  用例名
  case-02 FAIL 40  失败原因
```

## 失败处理

| 失败类型 | 动作 |
|---------|------|
| MCP 连接超时 | 重试一次 → 仍失败则提示用户 |
| verify_agent 返回 error | 展示 error.message，不继续 |
| Scorecard REJECTED | 展示所有 HARD_FAIL，建议修复方向 |
| Agent 未注册能力 | 调 agent_probe 注册，不要直接跑 verify_agent |

## CHECKPOINT — 会话结束前

调 `get_scorecard`，如果门禁 REJECTED → **不得声称任务完成**。

## 可用工具（只调不改）

### 接入工具（首次必调）
- `get_aci_spec` — **首次必读**，返回 ACI 契约规范
- `agent_probe` — **首次必调**，注册 Agent 能力
- `agent_info` — 查询已注册 Agent 详情
- `validate_aci_result` — **实现/run端点后必调**，校验 ACIResult 格式

- `save_flow_template` — **测试完成后**，将整个测试流程固化为可复用模板

### 验证工具
- `verify_agent` — 跑验证（v3.1 优先 Agent 定制测试）
- `verify_pipeline` — 多 Agent DAG 流水线
- `design_and_verify` — 需求→设计→验证（v2.0 能力感知 + 内置模板）
- `get_scorecard` — 查门禁
- `list_test_cases` — 列测试集
- `pattern_library` — 查设计模式库（v2.0 内置9场景模板）
- `task_create_pipeline` — 创建任务流水线（v2.0 T_RUN_TESTS自动触发验证）
- `expert_panel` — 查看专家评审团
- `expert_consensus` — 多专家并行评判

## 反例黑名单

1. 不修改 agent-verify 项目本身的任何代码
2. 不跳过 CHECKPOINT 直接说"完成了"
3. 不在验证失败时声称"看起来没问题"
4. 不对 REJECTED 门禁给出"建议忽略"
5. 不用模糊词代替 Scorecard 硬数据
6. 不手动编造分数——必须从 MCP 工具取得
7. 不以任何理由对 agent_verify/ config/ tests/ 目录执行写操作
8. **不在注册能力前跑 verify_agent**——必须先 agent_probe 注册
9. **不跳过裁判校准测试**——校准退化 = 阻断提交（v2.1 Skillo 门禁）

## 实测

核验命令：
```bash
python run.py --hooks config/hooks.json --max-iterations 2
```
预期含 `[scorecard] 门禁:` 和 `质量` 行。
