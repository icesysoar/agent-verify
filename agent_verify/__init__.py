"""AI Agent 自动化验证框架。

对应《AI Agent 开发效率优化》转录中的方法论：
- ACI 架构改造：被测 Agent 脱离 UI 独立运行、留存中间状态、支持命令行调用
- 双层裁判：确定性断言(Assertion) + LLM 量化裁判(Supervisor)
- 回归测试集：快乐路径 + 真实/边缘场景 + Feature Flag 开关对比
- 自动验证闭环：跑全套回归 -> 量化评分 -> 反向优化
"""
__version__ = "0.1.0"
