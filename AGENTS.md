# AGENTS.md — agent-verify 开发规范

> 参考 Hermes AGENTS.md 意图层模式。既是人类评审标准，也是自动化 PR 分类依据。

---

## 设计原则

### 窄腰原则
**核心尽量小，能力在边缘。** 新功能优先作为外部 Agent 适配器或 MCP 工具接入，不修改 `verify_core.py` 的核心验证逻辑。

### 增强 ≠ 重构
**现有模块已有 80% 能力，优先打补丁而非新建系统。** 参考 Footprint Ladder 决策。

### 被动验证
**验证系统从不替用户做决定。** 记录证据、输出门禁，但不自动修改代码、不自动合并、不自动部署。

---

## Footprint Ladder — 新能力决策框架

参考 Hermes Footprint Ladder（6级），简化为 3 级：

| 级别 | 策略 | 成本 | 示例 |
|------|------|------|------|
| **L1** | 扩展已有模块 | 零新表面 | Hook 加新事件、assertion 加新类型 |
| **L2** | 新建 agent_verify/ 模块 | 低表面 | error_classifier.py, agent_memory.py |
| **L3** | 新 MCP 工具 | 高表面 | 新增 MCP tool 到 agent_verify_mcp_server.py |

**决策规则**：先问"L1 能解决吗？"→ 不能则"L2 能解决吗？"→ 不能才用 L3。

---

## 我们想要什么 / 我们不想要什么

| ✅ 想要 | ❌ 不想要 |
|--------|----------|
| 行为契约测试（输入→期望输出） | 快照测试（数据 dump 对比） |
| 纯函数式检测器（无副作用） | 检测器修改被测对象 |
| 被动记录 + 门禁阻断 | 自动修复 / 自动合并 |
| 模块独立（最小依赖） | 模块间循环引用 |
| 零第三方依赖（标准库优先） | 引入重量级框架 |
| 显式错误分类 + 恢复策略 | 裸 try/except pass |
| WAL 模式 + 原子写入 | 直接文件覆写 |
| 新代码必须同步更新 CLAUDE.md | 代码改了文档没改 |

---

## 代码规范

### 导入约定
```python
# ✅ 正确：最小化导入
from .hooks import HookAction, Scorecard

# ❌ 禁止：循环引用
# agent_verify/runner.py 不能导入 agent_verify_mcp_server.py
```

### 布尔值解析
```python
# ✅ 正确：使用集中的 truthy 模块
from .truthy import is_truthy
if is_truthy(config.get("enabled"), default=False):
    ...

# ❌ 禁止：裸字符串比较
# if config.get("enabled") == "true":
```

### 错误处理
```python
# ✅ 正确：分类 + 恢复策略
from .error_classifier import classify_agent_error
classified = classify_agent_error(e, agent_spec)
if classified.retryable:
    retry()
else:
    return error_result

# ❌ 禁止：吞没异常
# except Exception:
#     pass
```

### 数据库操作
```python
# ✅ 正确：WAL + busy_timeout + 显式 close
conn = sqlite3.connect(db_path)
conn.execute("PRAGMA journal_mode=WAL")
conn.execute("PRAGMA busy_timeout=5000")
try:
    ...
finally:
    conn.close()

# ❌ 禁止：忘记 close 连接
```

---

## 评审清单（PR 必须全部通过）

- [ ] 新功能在 Footprint Ladder 的哪一级？有更低级别的替代方案吗？
- [ ] 代码是否引入新的第三方依赖？
- [ ] 是否有对应的测试用例（至少一个 happy path + 一个 edge case）？
- [ ] 错误是否使用 error_classifier 分类？
- [ ] 数据库操作是否使用 WAL 模式？
- [ ] 布尔值解析是否使用 `truthy.is_truthy()`？
- [ ] CLAUDE.md 是否需要更新？
- [ ] 运行 `python run.py --agent demo --cases tests/happy_path.json -v` 是否仍 PASS？
- [ ] 🔴 **裁判校准**: `python tests/run_calibration.py` 是否全部通过？（ADL 硬门禁）
- [ ] 🔴 **设计质量门禁**: `design_quality.gate == "PASS"`？（darwin 棘轮 — 测试设计只升不降）
- [ ] 🔴 **反例黑名单**: 真空测试？软断言？（darwin 8条反模式）
