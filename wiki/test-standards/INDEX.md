---
updated: "2026-07-16 03:36:29"
total_cases: 44
scenario_types: 5
tags: [index, test-standards]
---

# 测试标准索引

## 场景分布

### dashboard (4 用例)
- [[dash-01]] — 仪表盘启动与空态
- [[dash-02]] — 实时进度更新（轮询）
- [[dash-03]] — Flag 矩阵热力图
- [[dash-04]] — 迭代历史时间线

### error_handling (3 用例)
- [[calib-0]] — 零分参考输出
- [[ec-01]] — 脆弱任务-无重试
- [[ec-02]] — 脆弱任务-开启重试

### general (9 用例)
- [[adv-01]] — 空输出攻击
- [[adv-02]] — JSON注入攻击
- [[adv-03]] — 超短无意义输出
- [[adv-04]] — 循环引用输出
- [[adv-05]] — Unicode注入和混淆
- [[calib-100]] — 满分参考输出
- [[calib-50]] — 中等质量参考输出
- [[dc-1048]] — 调用天气API获取北京温度
- [[dc-2218]] — 执行git status检查仓库状态

### search (12 用例)
- [[dc-0847]] — 搜索北京天气并确认结果
- [[dc-2617]] — 验证基本信息查询
- [[dc-2781]] — 验证基本信息查询
- [[dc-2845]] — 搜索北京天气并返回详细结果
- [[dc-4522]] — 搜索北京天气并返回详细结果
- [[dc-5212]] — 验证多源检索功能
- [[dc-5526]] — 验证多源检索功能
- [[dc-6071]] — 多源检索文档
- [[dc-6089]] — 搜索天气信息
- [[dc-6867]] — 打开天气搜索北京天气

### web (16 用例)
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

- `min_steps+workflow_finished` — 使用 5 次
- `tool_triggered+coverage+workflow_finished+min_steps` — 使用 5 次
- `min_steps+workflow_finished+min_state_data` — 使用 4 次
- `tool_triggered+min_steps+min_state_data+coverage+workflow_finished` — 使用 3 次
- `tool_triggered+min_steps+min_state_data+workflow_finished+coverage` — 使用 3 次
- `tool_triggered+workflow_finished+coverage` — 使用 2 次
- `tool_triggered+min_steps+workflow_finished+coverage` — 使用 2 次
- `workflow_finished+coverage` — 使用 2 次
- `tool_triggered+min_steps+min_state_data+workflow_finished` — 使用 2 次
- `min_steps+workflow_finished+tool_triggered+min_state_data+coverage` — 使用 2 次
