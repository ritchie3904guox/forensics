# Forensics 系统架构

本文描述当前 LLM-first 运行时架构。规范冲突时，以 [LLM-first 边界 ADR](architecture-decisions/2026-08-08-llm-first-agent-boundaries.md) 和[设计规格](superpowers/specs/2026-08-08-forensics-llm-first-agent-design.md)为准。

## 1. 架构目标

系统处理实验事故调查，而不是提供通用聊天或自动化运维。设计目标是：

1. 让模型在明确预算内自适应选择下一次只读观测；
2. 让每条假设、结论和动作建议都可追溯到证据；
3. 把模型推理、工具观测、审批和动作执行隔离成不同权限边界；
4. 在模型、Runbook 或关键依赖失败时安全停止；
5. 将运行时数据与合成隐藏真值、离线训练和 benchmark 隔离。

生产配置是 `AGENT_POLICY=llm`、`LLM_REQUIRED=true`、`RUNBOOK_REQUIRED=true`。`heuristic` 仅保留为兼容与测试基线，不是失败回退；`iql` 是受控实验策略，不具有生产终结权限。

## 2. 总体拓扑

```text
Browser / API client
        |
      Nginx  ---- only published edge
        |
     FastAPI ---- MySQL (domain state, outbox, audit)
        |  \
        |   \---- Qdrant alias: forensics_runbooks
        |          Qdrant collection: forensics_memories
        |
      Redis ---- Celery worker ---- LLM provider
                                  |
                                  +---- read-only tool adapters

Offline publisher: versioned Runbooks -> BGE-M3 + BM25 -> shadow collection
                  -> validation -> atomic alias switch
```

### 2.1 FastAPI

`backend/app/experiment_main.py` 负责认证、权限、调查创建、查询、SSE、审批、反馈、liveness 和 readiness。路由只建立工作流边界，不在请求线程里完成非 Demo 调查。

### 2.2 MySQL 与 Outbox

MySQL 保存实验、告警、调查、步骤、证据、假设、`model_decisions`、审批、事件、反馈、记忆元数据和 Outbox。创建调查与写入 Outbox 在同一事务中完成，避免“API 已返回但任务丢失”。

### 2.3 Redis 与 Celery

非 Demo 模式由 Celery 消费 Outbox。任务使用晚确认、worker 丢失时拒绝并重排、有限重试和幂等键；秘密不放入任务参数。Worker 只按调查 ID重新读取持久状态。

### 2.4 Qdrant

Qdrant 有两个不同用途：

- `forensics_runbooks` 是离线构建并以 alias 发布的只读知识索引；
- `forensics_memories` 保存经过生命周期治理的事故记忆向量。

运行时不创建或修复 Runbook collection。alias 缺失、维度错误、manifest 不匹配或 payload index 缺失都会使 readiness 失败。

### 2.5 模型后端

模型后端实现 OpenAI-compatible 调用，当前环境默认 DeepSeek。生产路径把 Planner 和 Finalizer 装配为独立组件，二者使用不同 Schema、系统指令和角色上下文；旧的组合接口仅用于兼容已有调用方。后端记录 provider、model、trace、request ID、attempt、repair 和错误类型，但不记录密钥。

## 3. 调查状态模型

主要持久状态：

```text
pending -> running -> awaiting_approval -> completed
                  \-> needs_human
                  \-> failed
```

`reasoning_phase` 描述循环内部阶段，例如 preflight、planning、observation、synthesis、finalization。它不是固定流程模板；下一步由当前 `AgentState`、有效工具、证据缺口和预算决定。

终止规则包括：

- Finalizer 通过证据门并给出无需动作的结论：`completed`；
- 有充分证据且建议受控动作：`awaiting_approval`；
- 模型失败、Schema 修复失败、证据不足、预算耗尽或冲突未解决：`needs_human`；
- 工作流自身发生不可恢复的一致性错误：`failed`。

`needs_human` 是预期的安全结果，不等价于系统崩溃。

## 4. AgentState、假设与证据

每轮 Planner 接收裁剪后的受信上下文，核心字段包括：

- 调查 ID、告警摘要、当前阶段和剩余预算；
- 有效工具目录及其参数 Schema、成本和超时；
- 已执行动作签名，防止无意义重复；
- 活动、支持、冲突和拒绝的假设；
- 按类型组织的证据摘要与不可压缩的冲突证据；
- Runbook 引用和召回记忆的版本信息；
- 上一轮模型错误或验证反馈。

Planner 输出“一个工具调用 + 假设更新 + 预期信号”。工具返回后，系统先持久化原始观察和证据引用，再进入下一轮。Finalizer 不接收 Planner 的工具目录、调用历史或召回记忆，只接收预检报告、完整证据索引、必需证据详情、假设和审批边界，再输出根因代码、置信度、支持/冲突证据 ID、被拒假设、动作建议和验证计划。

上下文按角色组装：Planner 上下文保留下一步观测所需的工具、预算、历史和不可信先验；Finalizer 上下文移除这些规划信息，并保证本次调查的必需证据详情不被静默压缩。若必需证据超过上下文预算，系统安全进入 `needs_human`，而不是让模型在缺失证据的情况下终结。

证据门拒绝以下结果：引用不存在、证据类型不足、冲突证据未处置、SRM 诊断缺少专用检验、正常波动缺少统计支持、动作不在允许集合或建议超出授权范围。

## 5. 工具与权限边界

工具注册表位于 `backend/app/experiment_tools.py` 和 `backend/app/tool_registry.py`。当前动作空间恰好是八个只读工具：

1. `get_experiment_summary`
2. `query_funnel_metrics`
3. `check_sample_ratio`
4. `slice_metrics`
5. `list_recent_releases`
6. `search_user_feedback`
7. `check_business_events`
8. `search_runbooks`

独立 `PreflightInspector` 确定性执行 `get_experiment_summary` 与 `check_sample_ratio` 两项强制预检，并生成包含必需证据 ID 的结构化报告；预检不依赖 LLM。其余工具是否可见取决于阶段、前置动作、权限、预算、重复策略和所需证据类型。`query_funnel_metrics` 已注册在 triage 阶段，但当前强制预检完成后，自适应循环只开放 segmentation/correlation 阶段，因此“已注册”不等同于“每轮可达”。

注册项定义名称、说明、Pydantic 参数模型、成本、超时、阶段约束和执行函数。Orchestrator 只接受注册表生成的名称和 Schema，拒绝任意命令、未知参数、超预算调用和重复动作。

以下内容不属于工具：批准、拒绝、转人工、暂停、回滚、终结、恢复验证。它们由 API 权限、工作流状态机或独立执行器控制。

## 6. LLM Planner 与 Finalizer

Planner 的职责是形成可证伪假设并选择信息增益高的下一次观测。它不能宣告最终根因，也不能要求执行写操作。

Finalizer 的职责是对已收集证据做独立综合。其输出首先经过 Pydantic Schema，再经过领域证据门。模型文本本身不修改状态；只有验证后的结构化结果可以驱动状态迁移。

默认运行时分别实例化 `ModelInvestigationPlanner` 与 `ModelEvidenceFinalizer`。二者共享模型传输边界，但不共享角色内部状态；Orchestrator 只通过持久化证据、假设和结构化预检报告完成交接。

模型响应解析允许一次受控 repair。传输重试只处理配置的临时故障。重试耗尽或 repair 失败后进入 `needs_human`，并保存结构化错误供运维定位。

## 7. Runbook 检索与发布

Runbook 源位于 `backend/runbooks/v1/`，catalog 声明文档 ID、版本、路径和标签。离线 indexer：

1. 验证 catalog 与 Markdown；
2. 确定性切块并计算内容 hash；
3. 生成 BGE-M3 稠密向量和 BM25 稀疏向量；
4. 写入 `forensics_runbooks__build_<hash>` 影子 collection；
5. 写入 manifest 并检查点数、维度、payload index；
6. 原子切换 `forensics_runbooks` alias。

相同内容重复构建是幂等的。失败不会覆盖当前 alias。运行时只查询 alias，返回带文档 ID、版本、来源和 chunk 的 citation。

## 8. 事故记忆生命周期

调查记录不是自动成为可信记忆。候选记忆需要人工反馈、根因确认、证据多样性和恢复验证；之后才能进入 verified 状态并被召回。记忆携带语义键、版本、证据摘要和失效信息，可被替代、撤销或隔离。

召回结果只作为历史先验，不能替代当前事故的工具证据。冲突时以当前观测为准。

## 9. 审批与动作执行

Finalizer 只能提出允许集合内的建议。`awaiting_approval` 会生成带版本号的审批记录。只有 `approver` 角色可以携带 `expected_version` 和幂等键提交决定；并发或过期版本返回 409。

批准后，独立 Action Executor 执行受控动作，随后执行恢复检验，分别写入 `action_executed` 和 `recovery_verified`。模型不持有审批令牌，也不直接调用执行器。

## 10. 安全、可靠性与可观测性

- JWT 保护业务 API，角色限制调查、审批和 Demo reset；
- 所有外部输入经过 Pydantic 与领域约束双重验证；
- 幂等键覆盖调查、审批和反馈；
- 乐观版本控制防止审批竞态；
- SSE 从持久事件表按 `Last-Event-ID` 续传；
- 结构化日志关联 trace、investigation、decision、tool 与 request ID；
- Prometheus 指标覆盖调查、策略、审批、Outbox 和依赖状态；
- `/healthz` 只检查进程，`/readyz` 检查数据库、队列、模型和 Runbook。

## 11. 离线学习边界

对齐数据复用运行时 Planner/Finalizer Schema，并记录动态 `AgentState`、工具 Schema、证据与预算。DPO 拒绝样本区分幻觉工具、非法参数、无证据结论、忽略冲突和越权动作。

IQL 的运行时模块只保留状态编码、动作 mask、受控参数和 checkpoint 适配；Oracle、奖励、训练和评测位于 `experiments/agentic_rl/`。IQL 动作空间与八个只读工具完全一致，旧 checkpoint 会被拒绝。

训练制品不能改变运行时注册表、证据门、审批边界或 readiness 条件。

## 12. 部署边界

单 VM 只向宿主网络发布 Nginx。MySQL、Redis、MinIO 和 Qdrant 仅在内部网络可见；Worker 不连接 edge 网络。正确启动顺序是：打包、密钥、中间件、migration、Runbook indexer、alias 校验、API/Worker/Nginx、readiness、宿主访问、LLM 闭环。

详细命令见 [single-vm-deployment.md](single-vm-deployment.md)。通用 Linux 服务器说明见 [server-deployment.md](server-deployment.md)。

## 13. 关键源码

| 关注点 | 路径 |
|---|---|
| 应用装配和 API | `backend/app/experiment_main.py` |
| 自适应编排 | `backend/app/adaptive_orchestrator.py` |
| Agent 状态 | `backend/app/agent_state.py`、`agent_context.py` |
| 工具目录 | `backend/app/tool_registry.py`、`experiment_tools.py` |
| 模型传输 | `backend/app/model_backend.py` |
| Runbook 索引 | `backend/app/runbook_index.py` |
| 工作流服务 | `backend/app/investigation_service.py` |
| 持久化 | `backend/app/experiment_store.py` |
| 策略路由 | `backend/app/policy_runtime.py` |
| IQL 适配 | `backend/app/agentic_rl.py` |
| 离线 IQL | `experiments/agentic_rl/offline.py` |
