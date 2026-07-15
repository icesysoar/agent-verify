# ACI Agent 接入规范 v1.0

agent-verify 框架的 Agent Computer Interface（ACI）标准。
遵循本规范的任意 AI Agent 可**零改动**接入验证框架。

---

## 一、核心契约

| 输入 | 格式 | 说明 |
|------|------|------|
| task | `str` | 自然语言任务描述 |
| flags | `{str: bool}` | Feature Flag 开关 |
| feedback | `str` | 裁判/Hook 的修正建议（迭代模式） |

| 输出 | 格式 | 说明 |
|------|------|------|
| steps | `[{name, status}]` | 执行步骤列表，status: ok/failed |
| tool_calls | `[str]` | 调用的工具名列表 |
| state_data | `[{...}]` | 任意中间状态 KV |
| workflow_finished | `bool` | 是否正常完成 |
| final_output | `str` | 最终自然语言输出 |
| coverage | `{str: float}` | 覆盖率维度 0.0-1.0 |
| browser_trace | `{...}` | 浏览器交互留痕（可选） |

完整 JSON Schema：
```json
{
  "task": "帮我查一下天气",
  "flags": {"retry": false, "memory": true},
  "steps": [
    {"name": "理解任务", "status": "ok"},
    {"name": "检索信息", "status": "ok"},
    {"name": "生成回答", "status": "ok"}
  ],
  "tool_calls": ["search"],
  "state_data": [
    {"stage": "understand", "len": 8},
    {"stage": "search", "hits": 3}
  ],
  "workflow_finished": true,
  "final_output": "已完成天气查询，结果为...",
  "coverage": {"input_understood": 1.0, "tool_used": 1.0, "answer_delivered": 1.0},
  "iteration": 0,
  "refine_note": "",
  "browser_trace": {}
}
```

---

## 二、三种接入方式

### 方式 A：HTTP 端点（推荐，跨语言）

Agent 暴露 POST `/run` 端点：

```bash
# 请求
curl -X POST http://localhost:9000/run \
  -H "Content-Type: application/json" \
  -d '{"task":"...", "flags":{}, "feedback":""}'

# 响应：上述 JSON

# 可选 POST /refine（迭代模式）
curl -X POST http://localhost:9000/refine \
  -d '{"task":"...", "flags":{}, "feedback":"步骤执行失败——开启retry", "iteration":2}'
```

框架调用：
```bash
python run.py --agent http://localhost:9000
```

### 方式 B：CLI 子进程（适合命令行工具）

Agent CLI 从 stdin 读 JSON，向 stdout 写 ACIResult JSON：

```bash
echo '{"task":"...","flags":{},"feedback":""}' | marvis --json
# stdout: ACIResult JSON
```

框架调用：
```bash
python run.py --agent cli:"marvis --json"
python run.py --agent cli:"qclaw run --aci-mode"
python run.py --agent cli:"trae-exec --format=aci"
```

### 方式 C：Python Adapter（同进程）

```python
from agent_verify.agent_adapter import ACIResult, BaseAgent

class MarvisAgent(BaseAgent):
    def _run_impl(self, task, flags, feedback):
        result = marvis.run(task, flags, feedback)
        return ACIResult(
            task=task, flags=flags,
            steps=result.steps,
            tool_calls=result.tools_used,
            state_data=result.intermediate,
            workflow_finished=result.success,
            final_output=result.text,
            coverage=self.extract_coverage(result),
        )

    def extract_coverage(self, result):
        return {
            "input_understood": 1.0,
            "tool_used": 1.0 if result.tools_used else 0.0,
            "answer_delivered": 1.0 if result.text else 0.0,
            "robustness": 1.0 if result.success else 0.0,
        }
```

框架调用：
```bash
python run.py --agent adapter:marvis.MarvisAgent
```

---

## 三、Feature Flag 约定

框架通过 `flags` dict 传递开关。Agent 应识别以下标准 Flag：

| Flag 名 | 语义 | 标准行为 |
|---------|------|---------|
| `retry` | 失败自动重试 | 开启后遇到可恢复错误应重试 |
| `memory` | 长期记忆 | 开启后融合历史上下文 |
| `advanced_search` | 多源检索 | 开启后用多个数据源 |
| `browser` | 浏览器交互 | 开启后使用浏览器工具（需输出 browser_trace） |
| `*` | 自定义 | 任意扩展 Flag，Agent 自行解释 |

---

## 四、验证流程（Agent 端无需关心）

框架自动处理：
1. 断言层 — 检查 tool_calls / steps / workflow_finished 等硬指标
2. Hook 拦截 — 运行时检查步骤/工具/输出（可自定义规则）
3. LLM 裁判 — 独立模型根据验收标准打分
4. 迭代闭环 — 非 PASS 时自动反馈修正建议
5. 证据账本 — 持久化所有验证事件到 SQLite
6. Scorecard 门禁 — 聚合输出 PASS/REJECTED
