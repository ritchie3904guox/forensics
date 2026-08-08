# ExperimentOps Agent 框架深度重构实施计划

> 状态：已冻结，逐步执行。代码基线为 `9d2f96b`。每次对话只完成一个步骤，汇报并提交后停止，等待用户明确“继续”。

## 1. 目标与非目标

把当前“启发式调查器 + 可选 LLM”升级为 LLM-first Agent：DeepSeek 默认必需、模型后端可扩展、调查路径自适应、证据与模型判断分离、工具按状态最小化暴露、Qdrant 承担 Runbook 主检索、记忆自动分级沉淀、处置后进行真实统计恢复验证。

本轮同步更新 SFT/DPO 和 Agentic RL 的协议，但不训练模型、不生成新 benchmark、不宣称效果提升。启发式与 IQL 只保留为显式实验策略，不作为 LLM 主链故障兜底。

## 2. 已冻结的公共合约

- 生命周期：`pending / running / awaiting_approval / verifying / needs_human / completed / failed`。
- 推理阶段：`preflight / adaptive_investigation / synthesis / resolution`。
- 审计阶段标签：`triage / data_quality / segmentation / correlation / resolution`。
- Planner：返回决策类型、焦点、假设更新、工具调用、预期信号和简短审计理由。
- Finalizer：返回根因、结论、置信度、支持/冲突证据 ID、被排除假设、动作建议和验证计划。
- ModelBackend：DeepSeek 预设 + 通用 OpenAI-compatible 适配器；失败有限重试后转 `needs_human`。
- Runbook：部署阶段离线写入 Qdrant dense+sparse 索引，运行时只读 alias。
- Evidence：按 ID 追加，工具事实与模型判断分开；同动作重复调用不得覆盖。
- 高风险动作：不进入 LLM/RL 工具空间，必须经审批和独立执行器。

## 3. 分步任务

### Step 0：基线交接（完成）

- 审计上一轮结构化 DeepSeek 改动和文档清理。
- 排除本地虚拟环境、Obsidian 配置、乱码文档和无内容差异文件。
- 专项测试 5 passed，提交 `9d2f96b`。

### Step 1：设计冻结与版本规则（本步骤）

- 保存本计划和新的 LLM-first 权威规格。
- 记录“不采用固定五步、主链禁止 heuristic 回退、Runbook 离线建索引、暂缓 benchmark”四项决策。
- 将旧评测声明为历史协议、不兼容新框架。
- 提供给其他聊天的标准接手指令。
- 提交：`docs: freeze llm-first agent refactor design`。

### Step 2：调查状态、假设和证据模型

- 增加生命周期、推理阶段、Hypothesis、Evidence、ModelDecision、ContextSnapshot 及数据库迁移。
- Evidence 使用独立 ID 追加保存；模型理由与 Observation 分字段审计。
- 测试状态转换、非法引用、重复动作、乐观锁和显式 Demo reset。
- 提交：`feat: add investigation state hypothesis and evidence ledger`。

### Step 3：模型后端抽象与 LLM 强制配置

- 实现 ModelBackend、Provider Registry、DeepSeek Profile 和通用 OpenAI-compatible 适配器。
- 默认 `AGENT_POLICY=llm`、`LLM_REQUIRED=true`；缺 Key/Provider/Model 时 readiness 失败。
- 传输错误最多重试两次，结构错误一次修复；仍失败进入 `needs_human`，不回退 heuristic。
- 测试超时、429/5xx、非法 JSON、未知模型和脱敏 Trace。
- 提交：`feat: introduce required extensible llm backend`。

### Step 4：Qdrant Runbook 离线索引

- 将 Runbook/指标定义迁移到版本化 Markdown/YAML。
- 新增 `python -m app.commands.index_runbooks`，离线写入 BGE-M3 dense、BM25 sparse、payload index 和 manifest。
- 使用影子 collection 构建并原子切换 alias；运行时只读，不自动建库。
- `/readyz` 校验 Qdrant alias、Schema 和 manifest；内存实现只作为注入式测试/mock。
- 测试幂等构建、失败不切 alias、缺索引不 ready、真实 Qdrant 混合查询。
- 提交：`feat: add offline qdrant hybrid runbook indexing`。

### Step 5：动态最小工具注册

- ToolSpec 增加 Pydantic Schema、成本、风险、前置条件、超时、幂等和阶段标签。
- Capability Resolver 根据 AgentState 生成最小工具集合；Safety Gate 二次校验。
- 暂停/回滚不进入 LLM/RL 可调用工具。
- 测试状态相关工具集合、非法参数、重复高成本调用、越权和注入攻击。
- 提交：`feat: add state-aware minimal tool registry`。

### Step 6：自适应 LLM Orchestrator

- 移除硬编码 `_resolve()`，运行时不再复用 RL Training Environment。
- Orchestrator 强制 Preflight；Planner 在分群/关联之间自适应循环；Finalizer 经 Evidence Gate 结束。
- 正常波动/SRM 提前结束，其余场景允许跳过、重复、交错工具。
- 测试六类场景、重复参数化调用、模型错误无法绕过证据和审批。
- 提交：`feat: implement adaptive llm investigation orchestrator`。

### Step 7：上下文裁剪与工作记忆

- Context Assembler 按分区预算装配实验、强制检查、假设、证据、近期步骤、记忆、Runbook、预算和工具。
- 完整 Trace 持久化，模型上下文只保留结构化快照；冲突、安全和审批信息不可裁剪。
- 测试长调查上限、稳定快照、Evidence ID 详情恢复和不可信文本隔离。
- 提交：`feat: add bounded auditable agent context management`。

### Step 8：自动记忆沉淀与检索

- 工作/情景/语义三层记忆；验证成功自动高置信沉淀，未验证事件进入带 TTL provisional memory。
- 多事件重复支持后自动晋升，人工只处理冲突、纠正和高风险规则；用 `supersedes` 保留历史。
- MySQL 为事实源，Qdrant 为异步可重建索引；召回结合 dense/sparse、过滤、时间衰减、置信度与重排。
- 测试等级、去重、纠正、TTL、幂等 Outbox 和无需逐条人工审核。
- 提交：`feat: add automatic lifecycle-managed incident memory`。

### Step 9：隐藏真值隔离与恢复仿真

- Oracle 只留在数据生成/离线评测模块，运行时只能读物化业务数据。
- 模拟动作改变环境并生成后续指标窗口；恢复验证使用处置前后统计比较。
- 测试运行时无 Oracle import、错误动作不恢复、正常波动无高风险动作。
- 提交：`feat: isolate scenario truth and simulate measurable recovery`。

### Step 10：异步、API、SSE 与控制台

- Outbox/Celery 承载调查推进、模型重试、记忆索引和恢复验证；所有调用幂等。
- API/SSE 增加状态、阶段、假设、证据、模型元数据、知识版本和 `needs_human` 事件。
- 控制台区分模型判断、工具事实、历史记忆和 Runbook 引用。
- 测试 Worker 重试、SSE 重连、权限与敏感配置隔离。
- 提交：`feat: integrate llm agent lifecycle with api and console`。

### Step 11：SFT/LoRA/DPO 对齐

- Planner/Finalizer 样本复用运行时 Schema，包含 AgentState、动态工具、假设、Evidence ID 和预算。
- Prompt 不泄漏真值；DPO rejected 覆盖跳过 Preflight、重复、冲突、越权和过早结束。
- 只验证 Schema 与 dry-run，不训练、不产出效果数字。
- 提交：`refactor: align sft and dpo data with adaptive agent protocol`。

### Step 12：Agentic RL 对齐

- 分离 Runtime Policy 与 Training Environment；运行时看不到 Oracle/reward。
- IQL 只在 Capability Resolver 的候选动作中选择，参数由受控解析器生成，审批动作不在空间内。
- 更新状态向量、Action Mask、轨迹和 Checkpoint metadata；拒绝旧版不兼容权重。
- 不训练、不比较策略、不生成 benchmark。
- 提交：`refactor: align offline iql with governed agent state`。

### Step 13：README、学习与部署文档

- 更新中英文 README、架构、技术学习、用户手册、数据卡和开发历史。
- 删除“无 LLM/Qdrant 可完整运行”“固定五步”等过期说法，不写新 benchmark 数字。
- 单 VM 顺序改为：打包 → 配置密钥 → 启动中间件 → migration → Runbook indexer → 校验 alias → API/Worker/Nginx → readiness → 宿主机访问 → LLM 调查闭环。
- 提交：`docs: document production llm agent workflow and deployment`。

### Step 14：功能验收与版本记录

- 执行全量 pytest、compileall、Compose 校验、Qdrant 索引烟测和一个真实 DeepSeek 调查闭环。
- 验证缺索引不 ready、模型故障转人工、未审批执行数为 0、动作后产生新指标窗口、运行时无真值访问。
- 本步骤不是 benchmark，不产生策略优越性结论。
- 提交：`chore: complete llm agent framework acceptance`。

## 4. 每步执行协议

1. 开始前读取本计划、目标设计、交接文档、最近提交和 `git status --short`。
2. 一次只实施当前最早未完成步骤；不得顺带做下一步。
3. 先写失败测试或契约测试，再实现，再做相关回归。
4. 只显式暂存本步骤路径，禁止 `git add -A`。
5. 提交前运行 `git diff --check`、专项测试和必要回归；失败时不得提交“完成”。
6. 每步创建独立 commit，更新开发记录时只写实际 hash 和测试结果。
7. 汇报修改位置、目的、测试、commit、限制和下一步，然后停止等待用户“继续”。
8. 不提交密钥、`.env`、虚拟环境、模型权重、缓存、数据库或生成 benchmark。
9. 发现用户/其他聊天未提交修改时先停下审计，不覆盖、不回滚、不擅自暂存。

## 5. Benchmark 冻结规则

`backend/app/evaluation_baseline.json` 属于旧固定流程 v1，只保留历史追溯。新 Agent 的状态、动作集合、工具掩码、终止条件和真值边界均会变化，因此旧数字不得用于新框架效果说明。直到用户在 Step 14 后另行确认任务集、指标、基线和数据切分，不新增评测文件、不更新旧数字、不在 README 宣称提升。
