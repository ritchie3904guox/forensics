# ExperimentOps 当前工作树交接

## 交接范围

本交接冻结 `3d60b9f` 之后由上一轮对话产生的结构化 LLM 策略基础工作，供后续“LLM-first Agent 框架深度重构”作为代码基线。它不是新框架的实现提交。

## 已完成修改

- `backend/app/policy_runtime.py`
  - 增加 `LLMToolDecision`，允许模型同时返回动作、受限参数和审计理由。
  - 将预算、历史步骤、证据摘要和召回记忆传入 DeepSeek 决策请求。
  - 增加切片、发布时间窗和 Runbook 参数的本地白名单校验。
  - 保留现有失败后回退启发式逻辑；该行为将在后续重构中移除。
- `backend/tests/test_policy_runtime.py`
  - 覆盖上下文传入、动态参数和非法决策回退。
- `README.md`、`README.zh-CN.md`
  - 补充当前 LLM 策略能力和系统链路说明。
- 删除旧 Research Copilot 研究提案、逐字稿和旧控制台图片，避免与 ExperimentOps 产品叙述并存。

## 尚未解决的架构问题

- DeepSeek 仍直接耦合在策略类中，没有统一模型后端协议。
- 默认策略仍是 heuristic，LLM 不可用时仍会静默回退。
- `PolicyDrivenInvestigationAgent` 仍复用可接触隐藏真值的 RL 环境。
- 根因综合仍包含硬编码 `_resolve()` 路径。
- 模型理由被拼入 Observation，尚未与工具事实分离。
- 工具目录不是基于 AgentState 动态生成的最小集合。
- Runbook 检索仍默认在进程内创建索引，Qdrant 尚未接入主调查链路。
- 重复动作的 Observation 仍可能按 action 键覆盖。

## 未纳入基线的本地内容

- `.demo-venv/`：本地虚拟环境。
- `.obsidian/`：本地编辑器配置。
- `docs/additional-explanation.md`：当前文件存在明显编码损坏，后续文档阶段重新整理，不在本次提交中采用。
- `AGENTS.md`：只有工作区换行/文件状态变化，没有内容差异。

## 验证记录

- `git diff --check`：通过，仅出现 Windows LF/CRLF 提示。
- `backend/tests/test_policy_runtime.py`：5 passed。
- 本机默认 Python 为 3.9；测试进程临时补充 `StrEnum` 与 `zip(strict=...)` 的 Python 3.11 兼容行为，未修改项目代码。
- Docker Desktop 未启动，无法在项目的 Python 3.11 容器内复验；后续开发恢复容器环境后应再次执行专项测试。

## 后续开发约束

后续步骤必须以新的详细重构计划为准，按模块独立提交。不得把本提交中的“LLM 回退启发式、RL 环境驱动运行时、硬编码根因”误认为目标设计；这些只是需要被后续步骤替换的现状。
