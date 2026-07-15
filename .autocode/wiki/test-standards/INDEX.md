---
updated: "2026-07-14 17:48:32"
total_cases: 18
scenario_types: 4
tags: [index, test-standards]
---

# 测试标准索引

## 场景分布

### dashboard (4 用例)
- [[dash-01]] — 仪表盘启动与空态
- [[dash-02]] — 实时进度更新（轮询）
- [[dash-03]] — Flag 矩阵热力图
- [[dash-04]] — 迭代历史时间线

### error_handling (2 用例)
- [[ec-01]] — 脆弱任务-无重试
- [[ec-02]] — 脆弱任务-开启重试

### search (2 用例)
- [[hp-01]] — 基础信息查询
- [[hp-02]] — 多源检索任务

### web (10 用例)
- [[bw-01]] — 基础网页导航与快照
- [[bw-02]] — 页面交互（点击+提取）
- [[bw-03]] — 服务器500错误处理
- [[bw-04]] — 控制台错误检测
- [[bw-sec-01]] — SSRF防护-云metadata端点
- [[bw-sec-02]] — SSRF防护-私有IP地址
- [[bw-sec-03]] — 密钥外泄防护-URL含密钥
- [[bw-sec-04]] — 密钥外泄防护-敏感Query参数
- [[bw-sec-05]] — Eval表达式安全-危险操作拦截
- [[bw-sec-06]] — 对话框攻击检测

## 常用断言模板

- `tool_triggered+min_steps+min_state_data+coverage+workflow_finished` — 使用 3 次
- `tool_triggered+workflow_finished+coverage` — 使用 2 次
- `workflow_finished+coverage` — 使用 2 次
- `tool_triggered+min_steps+min_state_data+workflow_finished` — 使用 2 次
- `tool_triggered+tool_triggered+min_steps+workflow_finished+coverage` — 使用 1 次
- `tool_triggered+tool_triggered+tool_triggered+min_steps+workflow_finished+coverage` — 使用 1 次
- `tool_triggered+min_steps+workflow_finished+coverage` — 使用 1 次
- `min_steps+coverage` — 使用 1 次
- `tool_triggered+coverage` — 使用 1 次
- `tool_triggered+min_steps` — 使用 1 次
