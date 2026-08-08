# 评测兼容性声明

`backend/app/evaluation_baseline.json` 是固定流程 v1 的历史产物，只能用于复现旧实现。它依赖旧状态向量、固定动作顺序、旧终止条件以及与运行时耦合的 RL 环境。

2026-08-08 开始的 LLM-first 重构将改变 AgentState、动态工具集合、证据门槛、真值边界和运行时 Policy，因此旧结果与新框架不可比较，也不能用于简历、README 或面试中说明新 Agent 的效果。

本轮不会生成替代 benchmark。框架完成后，由用户另行确定：

- 需要回答的评测问题；
- 训练/验证/测试数据切分；
- LLM、heuristic、checklist、随机和 IQL 中实际需要的基线；
- 根因、成本、步数、安全、审批和恢复验证指标；
- 是否运行真实模型、置信区间与统计检验。

在新评测被明确指定并真实执行前，控制台/API 中的旧数字必须解释为 `legacy historical only`。
