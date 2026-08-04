# ExperimentOps Agent 系统架构

## 1. 架构目标

ExperimentOps Agent 面向互联网增长实验的异常诊断与安全处置。系统的核心不是生成一段分析文字，而是维护一次可恢复、可审计的调查：读取告警、规划诊断动作、调用受限工具、积累证据、形成根因、申请高风险动作、执行后验证恢复并沉淀事故记忆。

默认环境使用确定性合成数据，无需 LLM Key 或 GPU。真实企业接入时，通过 Analytics、Experiment 和 Knowledge Gateway 替换模拟器，不改变 Agent、安全网关和调查状态机。

## 2. 总体架构

```mermaid
flowchart LR
    UI["原生业务控制台"] --> API["FastAPI"]
    API --> AUTH["JWT / RBAC"]
    API --> DB[("MySQL / SQLite")]
    API --> OUTBOX["事务 Outbox"]
    OUTBOX --> WORKER["Celery Worker"]
    WORKER --> SERVICE["Investigation Service"]
    SERVICE --> ROUTER["Policy Router"]
    ROUTER --> HEU["Heuristic"]
    ROUTER --> LLM["DeepSeek 可选"]
    ROUTER --> IQL["Offline IQL 可选"]
    SERVICE --> AGENT["Bounded Agent"]
    AGENT --> CONTEXT["Context Envelope"]
    AGENT --> GATE["Safety Gate"]
    GATE --> TOOLS["Typed Tool Registry"]
    TOOLS --> SIM["Synthetic Gateways"]
    TOOLS --> RAG["Hybrid Retrieval"]
    SERVICE --> MEMORY["Incident Memory"]
    SERVICE --> ACTION["Synthetic Action Executor"]
    SERVICE --> EVENTS["Persisted Event Log"]
    EVENTS --> REDIS["Redis Streams Adapter"]
    EVENTS --> SSE["SSE Replay"]
    SSE --> UI
    API --> METRICS["Prometheus / JSON Logs"]
```

### 组件职责

| 层 | 职责 |
| --- | --- |
| API | 登录、实验/告警查询、调查创建、反馈、审批、SSE 和统一错误响应 |
| Domain Store | 持久化实验、告警、步骤、证据、审批、动作、事件、记忆和幂等记录 |
| Investigation Service | 调查状态迁移、策略路由、审批恢复、处置执行和记忆结算 |
| Agent | 在步数和成本预算内执行五阶段调查，维护上下文与证据账本 |
| Policy Router | 选择 heuristic、LLM 或 IQL；不可用或非法输出时确定性降级 |
| Safety Boundary | 检查阶段工具集合、参数、预算、角色和审批，高风险动作不能由策略直达 |
| Gateway / Tools | 提供统计、分群、发布、反馈、业务事件与 Runbook 证据 |
| Memory / Retrieval | 保存带来源的事故事实；混合检索历史事故和版本化知识 |
| Reliability | Outbox、Celery、幂等键、乐观锁、有序事件和断点续传 |

## 3. 调查状态机

```mermaid
stateDiagram-v2
    [*] --> pending
    pending --> running: Outbox dispatch
    running --> completed: 低风险结论或人工升级
    running --> awaiting_approval: 需要暂停或回滚
    awaiting_approval --> completed: rejected
    awaiting_approval --> verifying: approved + synthetic execution
    verifying --> completed: recovery verified
    running --> failed: unrecoverable failure
    verifying --> failed: verification failure
```

审批状态独立维护为 `pending → approved/rejected → executed`。批准只代表允许执行；实际动作由独立执行器创建 `ActionExecution`，避免 Agent 伪造执行结果。

## 4. Agent 决策与上下文

Agent 默认总成本预算为 12，最多执行 10 个动作。调查分为五个阶段：

| 阶段 | 最小工具集合 | 目的 |
| --- | --- | --- |
| `triage` | `get_experiment_summary` | 判断指标变化大小和显著性 |
| `data_quality` | `check_sample_ratio` | 优先排除 SRM |
| `segmentation` | `slice_metrics` | 定位平台、渠道、地区或版本异常 |
| `correlation` | 发布、反馈、业务事件、Runbook | 关联时间线并补充证据 |
| `resolution` | 无只读工具 | 形成结论、升级或申请动作 |

Context Envelope 只向策略提供当前阶段、剩余预算、已覆盖证据类型和受长度限制的摘要。完整 Observation 不塞入每一轮 Prompt，而是以不可变证据记录保存并通过 ID 引用。这样同时控制 Token 成本、避免摘要覆盖原始事实，并支持后续审计。

相互独立的发布、反馈和业务事件查询允许并行执行；状态迁移和有副作用动作保持串行。

## 5. 工具与安全边界

工具注册表包含名称、描述、证据类型、成本和只读属性。调用前同时检查：

1. 工具是否属于当前阶段。
2. 参数是否满足白名单 Schema。
3. 单次成本是否超过剩余预算。
4. 策略是否出现重复或非法动作。
5. 操作是否需要角色或人工审批。

LLM 返回的 JSON、用户反馈和检索文本均视为不可信输入。LLM 和 IQL 的动作空间不包含直接暂停实验或回滚版本；它们最多提出建议，由服务层生成审批请求。

## 6. 统计与证据

结构化诊断使用 SciPy 和显式统计函数完成：

- 两比例检验与支付转化率差异
- 置信区间和相对变化
- A/B 样本比例 SRM 卡方检验
- 平台、渠道、地区、App 版本切片
- 发布记录、业务事件与合成反馈的时间关联

合成根因保存在独立的 `ScenarioTruthRecord` 中，只用于评测和奖励计算，公共实验 Payload 与工具 Gateway 不暴露该字段。

## 7. RAG 与事故记忆

### Runbook 检索

版本化合成 Runbook 经过元数据过滤、BM25/jieba、dense recall、RRF 融合和 rerank，结果返回文档版本、来源、分块片段和 citation。默认编码器为确定性哈希向量，保证离线测试可复现；可选工厂可切换 BGE-M3 与 BGE Reranker。

RAG 只用于补充诊断证据，不能成为高风险动作的唯一依据，也不能把文档内容当作系统指令。

### 记忆生命周期

- 结构化指标、分流、发布、业务事件和分群证据可自动形成已验证事实。
- 用户反馈和暂未证实的诊断保存为带 TTL 的候选记忆。
- 根因只有在置信度达标、至少两类独立证据支持且恢复验证成功后自动晋升。
- 相同事实按指纹去重并合并来源。
- 同一 subject/predicate 出现不同 verified value 时创建冲突，才需要人工处理。

历史事故召回同样使用标签过滤、BM25、确定性 dense recall、RRF 和 rerank，并排除过期候选。

## 8. 可靠性与并发控制

- 创建调查和写入 Outbox 在同一数据库事务中完成。
- Worker 使用 late acknowledgement；步骤、审批、动作和写请求均有幂等保护。
- 调查 `version` 用于乐观锁，过期审批请求返回 409。
- 事件先写持久化数据库日志，可选发布至 Redis Streams。
- SSE 使用有序事件 ID，客户端通过 `Last-Event-ID` 断点续传。
- Demo API 为降低演示依赖也可同步派发待处理 Outbox；生产部署同时运行 Celery Worker。

## 9. 策略边界

| 策略 | 运行条件 | 失败处理 |
| --- | --- | --- |
| Heuristic | 默认，无外部依赖 | 确定性完成六类场景 |
| DeepSeek | 配置 API Key | 超时、HTTP 错误、非法 JSON 或越界动作时降级 |
| IQL | 配置本地 checkpoint | 权重缺失、加载失败或非法动作时降级 |

所有降级都会写入 Investigation、Trace 和 Prometheus 指标。离线 IQL 不在线探索，也不能越过审批网关。

## 10. 可观测与安全

- 每个 HTTP 请求具有 `X-Trace-ID`，并输出不包含授权头的结构化 JSON 日志。
- `/healthz` 只表示进程存活；`/readyz` 检查数据库，非 Demo 模式同时检查 Redis Broker，并在失败时返回 503。
- `/metrics` 暴露请求量/耗时、调查创建、策略降级和审批决策指标。
- JWT 区分 operator、analyst、approver。
- 写接口使用 `Idempotency-Key`；审批使用角色、幂等键和乐观版本三重约束。
- API 返回 CSP、`nosniff` 和 `Referrer-Policy` 等安全响应头。
- 参数错误统一返回 `code`、`message`、`details`、`trace_id`。

## 11. 部署拓扑

Docker Compose 包含 `runtime-api`、`migrate`、`worker`、`mysql`、`redis`、`minio`、`minio-init` 和 `qdrant`。API 与 Worker 在迁移成功后启动。默认端到端演示不依赖 Qdrant/MinIO，但保留它们作为企业适配与产物存储边界。

仓库同时规划[单宿主机 + 单虚拟机部署方案](single-vm-deployment.md)：Windows 宿主机作为访问与运维端，Linux 虚拟机运行 Nginx、API、Worker、迁移任务和全部中间件。该拓扑通过私网、反向代理和端口收敛模拟生产边界，但整台虚拟机仍是单点故障，因此不称为分布式或高可用部署。

生产接入仍需补充真实数据 Gateway、外部身份提供方、Secret Manager、TLS/反向代理、备份与保留策略，不能直接把合成演示配置当作正式生产配置。

## 12. 关键源码

| 文件 | 作用 |
| --- | --- |
| `backend/app/experiment_main.py` | API、JWT/RBAC、SSE、监控入口 |
| `backend/app/experiment_store.py` | 新领域模型与持久化操作 |
| `backend/app/investigation_service.py` | 调查、审批、执行、验证与记忆编排 |
| `backend/app/investigation_agent.py` | 五阶段 Agent、工具最小集与上下文 |
| `backend/app/experiment_tools.py` | 工具 Schema、成本和 Gateway |
| `backend/app/knowledge_retrieval.py` | 混合 Runbook 检索 |
| `backend/app/persistent_memory.py` | 持久化事故记忆与混合召回 |
| `backend/app/policy_runtime.py` | Heuristic/LLM/IQL 路由和降级 |
| `backend/app/agentic_rl.py` | 离线环境、IQL 训练与评测 |
| `backend/app/outbox.py` | 可靠任务投递 |
| `backend/app/event_stream.py` | Redis Streams 适配 |
| `backend/app/action_executor.py` | 审批后的合成动作执行 |
| `backend/app/observability.py` | Prometheus 与结构化日志 |
