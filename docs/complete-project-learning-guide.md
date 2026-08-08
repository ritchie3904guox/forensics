# ExperimentOps Agent 完整项目学习指南

本文以当前由 `app.main` 装配的 ExperimentOps 生产框架为主线，从业务入口逐步深入到源码、结构化数据、故障语义与安全扩展。仓库内未接入当前入口的早期 Research Copilot 模块统一放在第 18 章说明。

这不是若干文件的摘要集合，而是一条可以实际跟读的学习路径：先回答“系统为什么存在”，再沿一次真实调查走完入口和出口，之后拆解 Agent、知识、记忆、持久化、异步任务、审批与离线学习。文中所有运行时结论以当前代码、测试和规范性设计为依据，不发布新的 benchmark 数字。

## 1. 阅读指南

### 1.1 目标读者

本指南面向具备 Python 基础、希望系统理解 Agent 工程的开发者。你不必预先掌握 FastAPI、Celery、Qdrant 或强化学习；相应章节会先解释技术解决的一般问题，再落到当前项目的具体实现。若你已经熟悉这些技术，可以直接从第 7 章的数据链路和第 8 章的 Agent 深潜开始。

### 1.2 三层学习路径

1. **业务层（第 2–3 章）：** 理解实验事故是什么、为什么要自动取证，以及系统不应该做什么。
2. **系统层（第 4–7 章）：** 理解技术选择、进程拓扑、用户入口、前端和完整数据链路。
3. **源码层（第 8–19 章）：** 深入数据结构、算法、持久化、故障、安全、训练和扩展。

推荐在阅读时同时打开 `backend/app/` 与 `backend/tests/`。文中引用采用“文件路径 + 类/函数名”，例如：

```text
backend/app/experiment_main.py
  - create_experiment_app(...)
  - start_investigation(...)
  - investigation_events(...)
```

不绑定大量固定行号，因为行号会随修改漂移；符号名才是稳定的阅读锚点。

### 1.3 事实优先级

发生描述冲突时按以下顺序判断：

1. 当前运行时代码与 Pydantic/SQLAlchemy 声明；
2. 当前测试表达的可执行契约；
3. Compose、Alembic migration 和版本化 Runbook 源；
4. [LLM-first 边界 ADR](architecture-decisions/2026-08-08-llm-first-agent-boundaries.md)与[目标设计](superpowers/specs/2026-08-08-experimentops-llm-first-agent-design.md)；
5. README 与专项说明。

本指南不把测试 fake 当成生产依赖替代品，也不把合成场景当成真实业务接入。

### 1.4 配套资料怎么用

- [架构文档](architecture.md)：适合快速回忆组件和边界；
- [技术速查](project-technical-reference.md)：适合查符号和配置；
- [用户手册](user-manual.md)：适合操作控制台和 API；
- [合成数据卡](synthetic-data-card.md)：适合理解数据来源和真值隔离；
- [服务器部署指南](server-deployment.md)：通用 Linux 部署；
- [单 VM Runbook](single-vm-deployment.md)：逐命令的隔离部署；
- [评测兼容说明](evaluation-compatibility.md)：判断历史结果是否可比较。

### 1.5 当前与历史模块标记

正文中的“当前生产链路”指 `backend/app/main.py` 实际创建的应用及 Worker、indexer 等显式入口。仓库中仍有资产上传、通用研究任务、MCP、通用向量存储等早期代码；它们没有被当前 `app.main` 装配，不能据此宣称控制台已经拥有那些能力。第 18 章会单独解释。

## 2. 项目整体描述

### 2.1 它解决什么问题

在线 A/B 实验发出指标告警后，真正困难的不是“把跌幅复述一遍”，而是回答一组相互关联的问题：

- 分流是否正常，还是发生了样本比例失衡（SRM）？
- 指标变化是否超出随机波动？
- 异常集中在哪个平台、渠道或漏斗阶段？
- 同一时间是否有发布、日志、Trace、遥测或库存信号？
- 当前证据支持哪些假设，又反驳哪些假设？
- 是否需要暂停/回滚；若需要，谁有权批准，执行后是否恢复？

人工调查常在监控、SQL、日志、Trace、发布系统和 Runbook 之间切换，信息容易丢失，结论也难复核。ExperimentOps 把它建模成**有预算的自适应取证工作流**：模型决定下一次只读观察，系统执行并记录事实；最终综合必须引用证据，产生影响的动作必须经独立审批。

### 2.2 为什么称为 Agent

项目具备 Agent 的关键特征：

- 有持续演化的 `AgentState`，不是一次问答；
- Planner 根据当前证据缺口动态选择下一工具；
- 工具调用会改变证据、假设、预算和可用动作；
- Finalizer 在终结前做独立综合；
- 系统可以因证据不足、冲突或故障选择 `needs_human`；
- 全链路状态可持久化、恢复和审计。

Agent 的“自主”只限于只读调查。它不拥有生产变更权限。

### 2.3 与三类常见方案的区别

| 方案 | 擅长 | 主要缺口 | ExperimentOps 的补充 |
|---|---|---|---|
| 聊天机器人 | 自然语言解释 | 缺少持久状态、工具约束和审批 | 结构化 Planner/Finalizer、账本与状态机 |
| 固定工作流 | 可预测、易测试 | 无论证据如何都走相同步骤 | 按 AgentState、预算和假设动态选择观察 |
| 纯 RAG | 找到文档和历史知识 | 文档不是本次事故事实 | RAG 只提供 Runbook/记忆先验，结论仍依赖当前工具证据 |

### 2.4 LLM-first 的准确含义

生产主路径配置为：

```dotenv
AGENT_POLICY=llm
LLM_REQUIRED=true
RUNBOOK_REQUIRED=true
```

“LLM-first”不是“相信模型自由文本”，而是模型承担规划与综合，所有输出都经过 JSON、Pydantic、工具授权和证据门校验。模型传输失败或结构化响应无法修复时，系统进入 readiness 失败或 `needs_human`，不会悄悄用 heuristic 伪造一个看似完整的根因。

### 2.5 产品责任边界

当前项目提供的是合成实验事故指挥台和生产形态架构样板：

- 真实遥测 Gateway 尚未接入；
- 动作执行器作用于合成实验网关；
- 企业身份、Secret Manager、高可用和灾备仍需组织级实现；
- SFT、DPO、IQL 是离线研究路径，不扩大线上权限。

## 3. 生产价值与应用场景

### 3.1 生产价值

| 价值 | 机制 | 可观察结果 |
|---|---|---|
| 缩短调查准备时间 | Planner 在受控目录中选择下一观测 | 调查步骤和剩余预算实时可见 |
| 提升结论可复核性 | 每个假设和结论引用 evidence ID | 证据、模型判断、记忆和 Runbook 分栏展示 |
| 降低误处置风险 | 模型只建议，Approver 独立决定 | 审批版本、决定、执行和恢复分别留痕 |
| 支持中断恢复 | MySQL + Outbox + 持久事件 | Worker/客户端重连后继续读取状态 |
| 形成组织记忆 | 反馈、恢复、证据多样性驱动生命周期 | 只有治理后的记忆才成为强先验 |
| 让故障可解释 | 模型 Trace、错误类型和 `needs_human_reason` | 运维能区分模型、队列、索引或证据问题 |

### 3.2 六类合成应用场景

`backend/app/simulator.py::generate_scenario` 用固定 seed 生成六种场景：

| 场景代码 | 主要现象 | 关键证据方向 | 合成建议动作 |
|---|---|---|---|
| `normal_fluctuation` | 轻微指标波动 | 统计显著性和区间 | `continue_observation` |
| `sample_ratio_mismatch` | control/treatment 暴露严重偏斜 | SRM 检验、分流信号 | `repair_allocation` |
| `android_payment_regression` | treatment 支付率明显下降 | Android 分群、漏斗、发布、日志/Trace | `rollback_release` |
| `channel_mix_shift` | 联盟渠道占比异常 | 渠道切片和结构变化 | `rebalance_channel` |
| `telemetry_loss` | 成功事件上报率下降 | 遥测信号和业务对照 | `repair_telemetry` |
| `inventory_depletion` | 订单阶段出现库存不足 | 库存信号、反馈和漏斗 | `pause_variant` |

表中的 `hidden_root_cause` 与 `recommended_action` 属于生成器真值；`SyntheticScenario.public_payload()` 会删除它们以及 seed/split。运行时 Agent 只能通过公开观察推断，不能读取答案。

### 3.3 适用场景

- 已有实验、指标、日志、Trace、发布元数据等可查询接口；
- 希望把调查步骤、证据和决策留痕；
- 对高风险动作有明确审批制度；
- 可以接受证据不足时转人工，而不是强制自动结论；
- 希望用合成/回放数据先验证 Agent 安全边界。

### 3.4 不适用场景

- 要求模型直接执行任意 shell、SQL 写操作或生产回滚；
- 没有稳定身份、审计和数据访问边界；
- 把一次模型回答当作事故事实；
- 需要毫秒级自动控制回路；
- 希望用仓库内合成评测直接证明真实生产效果。

### 3.5 从样板到真实生产还缺什么

真实接入至少要实现：组织遥测 Gateway、真实动作系统适配、企业身份、Secret Manager、敏感数据脱敏、容量/成本治理、多节点容灾、真实回放评测和专家审核。现有结构为这些接入提供接口和安全不变量，而不是代替它们。

## 4. 技术栈全景

本章不是依赖清单，而是解释每项技术为什么出现在这里。版本范围以 `backend/pyproject.toml` 为准。

### 4.1 Python 与类型系统

Python 承载 API、工作流、模型适配、检索和离线训练。类型注解、`Protocol`、冻结 dataclass 和 Pydantic 模型用于划清边界：例如 `ModelBackend` 隔离模型传输，`OutboxJobQueue` 隔离入队，`MemoryIndexBackend` 隔离记忆索引。它们让测试可以注入受控实现，但生产装配仍选择真实依赖。若改用其他语言，最大成本不是语法，而是重新实现全部 Schema、状态转换和测试契约。

### 4.2 FastAPI

FastAPI 在 `experiment_main.py::create_experiment_app` 中创建 HTTP 应用，负责路由、依赖注入、Bearer 鉴权、角色约束、异常响应、静态页面、SSE、health/readiness 和 metrics。Uvicorn 通过 `app.main:app` 启动。FastAPI 不负责长时间调查；非 Demo 请求只提交持久任务。API 不可用时，前端和外部客户端都无法操作，但数据库/Worker 可能仍在运行。

### 4.3 Pydantic v2

Pydantic 同时验证环境配置、API Schema、Planner/Finalizer 结构和工具参数。它把“不合法输入”尽早转换为显式错误，而不是让任意 dict 深入系统。API验证失败由 FastAPI handler 返回 422 和 trace ID；模型结构失败会尝试受控 repair，仍失败则安全停止。替换 Pydantic 需要保留严格字段、长度、Literal、禁止额外字段和序列化语义。

### 4.4 SQLAlchemy 与 MySQL

SQLAlchemy 2 声明 ExperimentOps 表并管理事务；MySQL 是非 Demo 环境的权威持久化，保存调查、证据、假设、模型决策、审批、事件、Outbox 和记忆元数据。API创建调查和 Outbox 事件处于同一事务，从而避免“业务记录存在但任务没发送”。数据库不可用会使 readiness 失败，也无法可靠创建或推进工作流。可替换数据库必须支持事务、唯一约束、并发更新和 migration。

### 4.5 Alembic

Alembic 用版本化 migration 建立/演进生产 Schema。`migrate` 容器执行 `alembic -c /app/alembic.ini upgrade head`；非 Demo 应用不会把启动时自动建表当成 migration 替代品。migration 失败时 API 不应启动。任何回滚都要先检查 Schema 向后兼容性。

### 4.6 Redis

Redis 是非 Demo Celery broker，也可承载 Celery result backend 和调查事件发布。权威调查事件仍在 MySQL；Redis 发布用于降低实时传播延迟，而不是唯一事实源。Redis 不可用时非 Demo queue readiness 失败，API liveness 仍可能正常。

### 4.7 Celery 与 Transactional Outbox

Celery Worker 从 Redis 接收一个无秘密参数的 `experimentops.dispatch_outbox` 任务，再从 MySQL 扫描 Outbox。配置 `task_acks_late`、worker 丢失拒绝、prefetch=1、有限自动重试。Outbox 解决数据库提交与消息发送无法原子化的问题；处理器必须幂等，因为交付语义是至少一次。可替换为其他队列，但要保留 Outbox、租约恢复、幂等和秘密不入消息的性质。

### 4.8 Qdrant

Qdrant 在非 Demo 环境承担两个不同集合边界：Runbook 通过 `experimentops_runbooks` alias 只读查询，事故记忆存入 `experimentops_memories` collection。运行时不构建 Runbook；alias 缺失使 readiness 不通过。Qdrant 不可用也会影响记忆索引/检索。替换向量库必须支持命名向量、稀疏向量、payload filter/index、原子或等价的版本切换。

### 4.9 BGE-M3

`BgeM3DenseEncoder` 使用 Transformers 加载 `BAAI/bge-m3`，生成默认 1024 维稠密向量，用于 Runbook 和生产记忆语义召回。首次运行可能下载模型，CPU 推理耗时较长。维度必须与 Qdrant collection/manifest 一致；更换模型需要重建索引而不是让旧向量继续工作。

### 4.10 BM25 与稀疏检索

`BM25SparseEncoder` 根据版本化 Runbook 语料计算词频、文档频率和稀疏权重。它补充稠密向量对精确术语、版本号和错误代码的检索。在线查询融合 dense/sparse 候选。只使用 BM25 会损失语义召回，只使用 dense 可能错过精确符号；替换算法要同步 manifest 和兼容性校验。

### 4.11 DeepSeek 与 OpenAI-compatible 模型传输

`OpenAICompatibleBackend` 通过 `LLM_API_BASE`、`LLM_MODEL`、`LLM_API_KEY` 调用当前配置的 DeepSeek。Provider profile 定义路径、请求头、request ID和错误解析；Planner/Finalizer 的业务 Schema 位于上层。这样可以替换兼容提供商，而不把工具/证据逻辑塞进 transport。模型不可用时 readiness 或运行中 `needs_human` 明确暴露故障。

### 4.12 MinIO

Compose 创建 raw/artifacts 两个 bucket，为平台级原始输入和制品提供 S3-compatible 边界。需要特别注意：当前 ExperimentOps 主调查循环没有每轮直接读写 MinIO；相关使用更多存在于早期资产/文档模块。MinIO 出现在部署拓扑不等于当前 Agent 已消费对象存储数据。

### 4.13 Nginx

单 VM 的 Nginx 是唯一对宿主暴露的 gateway。它代理 API/静态页面，对 SSE 关闭 buffering/cache、延长读取超时，并隐藏 `/metrics`。Nginx 失效只影响外部入口；内部 API仍可诊断。根 Compose 为开发便利直接暴露 8001及中间件，不能照搬为互联网边界。

### 4.14 Prometheus 与结构化日志

`observability.py` 记录 HTTP延迟、调查、策略降级和审批等指标；middleware 为每个请求生成或传递 `X-Trace-ID`，错误响应也带 trace。模型决定另存 provider/model/request IDs/attempt。指标和日志用于定位依赖、策略和工作流问题，但不得记录 API key 或 Authorization。

### 4.15 PyTorch、PEFT、TRL、datasets 与 accelerate

PyTorch 用于 BGE-M3推理和 IQL网络；可选 training 依赖中的 PEFT 提供 LoRA，TRL/datasets/accelerate 支持 SFT/DPO 数据加载与训练。训练是显式离线命令，制品不在生产请求中自动生成。训练失败不应改变在线 runtime，也不能放宽工具、证据门或审批。

### 4.16 pytest

pytest 覆盖 Schema、工具、编排、模型后端、持久化、真值隔离、部署契约和真实依赖的显式集成测试。测试通过只证明所运行范围；没有外部 DeepSeek/Qdrant 环境时，不构成真实验收。

### 4.17 Docker Compose

根 Compose 面向本地联调，单 VM Compose 面向隔离部署。两者都表达 API、Worker、migration 和中间件的依赖；单 VM 额外使用 internal network、只读容器、cap drop 和 gateway 单端口。Compose 负责进程拓扑，不替代应用级 readiness、migration 或 Runbook 发布。

## 5. 系统总体架构

### 5.1 当前入口

| 入口 | 命令/符号 | 作用 | 主要输出 |
|---|---|---|---|
| API | `python -m uvicorn app.main:app` | 创建 FastAPI、页面和业务 API | HTTP、SSE、metrics |
| Worker | `celery -A app.worker_entrypoint:celery_app worker` | 扫描并处理 Outbox | 调查/动作/记忆状态 |
| Migration | `alembic ... upgrade head` | 升级数据库 Schema | Alembic revision |
| Runbook indexer | `python -m app.commands.index_runbooks` | 离线构建并发布索引 | build JSON、Qdrant alias |
| SFT/DPO/IQL | `backend/scripts/train_*.py` | 离线 Schema验证或显式训练 | 训练数据检查/制品 |

### 5.2 组件、网络与权限

```mermaid
flowchart LR
    U["用户浏览器/API 客户端"] --> G["Nginx gateway"]
    G --> A["FastAPI runtime-api"]
    A --> DB[("MySQL\n领域状态 + Outbox + 事件")]
    A --> R[("Redis broker")]
    R --> W["Celery Worker"]
    W --> DB
    W --> L["LLM provider"]
    W --> Q[("Qdrant\nRunbook alias + Memory")]
    W --> T["八个只读工具适配器"]
    I["离线 Runbook indexer"] --> Q
    S["版本化 Runbook Markdown"] --> I
    M[("MinIO raw/artifacts")]
```

单 VM中，只有 gateway 连接 `edge` 并映射宿主端口；API连接 edge/backend/egress，Worker只连接 backend/egress，中间件只在 internal backend。LLM调用通过 egress，数据库和向量库不能从宿主网络直连。

### 5.3 应用装配

`backend/app/main.py` 读取 `ExperimentOpsSettings`，把每个配置显式传给 `create_experiment_app`。工厂函数按模式装配：

- `ExperimentStore`；
- `InvestigationPolicyRouter`；
- Demo 的进程内知识/记忆替身或生产 Qdrant；
- `PersistentIncidentMemoryRepository`；
- `InvestigationService` 与 `OutboxDispatcher`；
- Demo 的 `InlineOutboxJobQueue` 或生产 `CeleryOutboxJobQueue`；
- 数据库、队列、模型和 Runbook readiness。

依赖注入的意义是可测试和可替换，不是默认缺依赖运行。

### 5.4 Demo 与生产模式

| 边界 | Demo | 非 Demo |
|---|---|---|
| Schema | lifespan 可 `init_schema()` | 必须先 Alembic |
| 合成 seed | 默认随 Demo 开启 | 由 `SYNTHETIC_SEED_ON_START` 明确决定 |
| Outbox | Inline 同进程派发 | Redis/Celery 异步派发 |
| Runbook | 可用注入/本地知识边界 | `QdrantRunbookIndex` 只读 alias |
| 事故记忆 | `IncidentMemoryIndex` 进程内 | `QdrantIncidentMemoryIndex` |
| readiness queue | 不强制 Redis | 必须 Redis ready |

无论是否 Demo，只要 `AGENT_POLICY=llm` 且 `LLM_REQUIRED=true`，默认 readiness 都要求模型配置有效。

### 5.5 在线与离线边界

```mermaid
flowchart TB
    subgraph Online["在线调查"]
      P["Planner"] --> TR["只读 Tool Registry"] --> E["Evidence/Hypothesis"] --> F["Finalizer"]
    end
    subgraph Index["离线知识发布"]
      MD["Runbook Markdown"] --> BM["BGE-M3 + BM25"] --> SH["Shadow collection"] --> AL["Alias switch"]
    end
    subgraph Learn["离线学习"]
      DS["运行时 Schema 数据"] --> SFT["SFT/DPO"]
      OF["Offline transitions"] --> IQL["IQL checkpoint"]
    end
    AL --> TR
    SFT -."制品需显式部署".-> P
    IQL -."仅受控工具选择".-> P
```

运行时不会自动训练、自动重建 Runbook 或下载 IQL checkpoint。离线制品即使存在，也必须通过兼容性校验并继续受运行时 SafetyGate 约束。

## 6. 用户入口与前端页面

### 6.1 如何启动与访问

本地 Docker 的正确顺序不是直接启动全部服务，而是：构建镜像、启动 MySQL/Redis/MinIO/Qdrant、migration、Runbook indexer、alias 校验、再启动 API/Worker。详见[服务器部署指南](server-deployment.md)。API就绪后访问 `http://127.0.0.1:8001/`。

`experiment_main.py::root` 返回 `backend/app/static/experimentops.html`；`/static` 挂载 CSS/JS。因此项目**包含前端页面**，但它是无构建步骤的原生 HTML/CSS/JavaScript 控制台，不是 React/Vue SPA。

### 6.2 页面区域

| 区域 | HTML节点 | 数据来源 | 作用 |
|---|---|---|---|
| 登录 | `login-view` | `/auth/login`、`/auth/me` | 选择演示角色并取得 JWT |
| 实验/告警队列 | `experiment-rail` | `/experiments`、`/alerts` | 展示相对变化并选择告警 |
| 调查舞台 | `investigation-stage` | investigation GET/SSE | 展示状态、预算、步骤、假设和综合 |
| Provenance | `provenance-grid` | evidence/model/memory/knowledge | 区分模型判断、工具事实、历史记忆、Runbook |
| 安全门 | `approval-panel` | approval 与恢复字段 | 显示转人工、审批、执行和恢复 |
| 评测面板 | `evaluation-panel` | `/evaluations` | 展示持久化历史评测记录，不是实时模型评分 |

### 6.3 登录与角色

`login(role, password)` 把角色映射为 `${role}@demo.local`，POST `/api/v1/auth/login`。后端校验密码后用 HS256生成包含 `sub`、`role`、`iat`、`exp` 的 60 分钟 token。前端把 token 只保存在当前 JS内存，不写 localStorage；刷新即退出。

随后 GET `/auth/me` 获取显示名和权威角色。角色边界：

- Operator：只读浏览，前端阻止创建调查；后端创建路由也不允许 operator；
- Analyst：创建调查、提交反馈；
- Approver：拥有 Analyst 能力并可审批、在 Demo 模式 reset。

后端权限是权威边界，前端按钮禁用只是用户体验。

### 6.4 总览加载

`loadOverview()` 用 `Promise.all` 并发获取 experiments、alerts、evaluations。`renderExperiments()` 把 alert 按 `experiment_id` 关联到实验；点击卡片调用 `startInvestigation(alert)`。评测面板只读取 `evaluations[0]`，因此它是最近持久记录的展示，不应解读为当前请求的即时 benchmark。

### 6.5 创建调查

前端 POST：

```text
/api/v1/alerts/{alert_id}/investigations
Idempotency-Key: console-{alert_id}-{Date.now()}
Authorization: Bearer <token>
```

API 返回 202 与 `InvestigationResponse`。前端立即显示初始状态，再从 `sessionStorage[trace:{id}]` 读取上次事件游标并调用 `readTrace`。

### 6.6 调查渲染

`renderInvestigation` 显示：

- `status / reasoning_phase`；
- `budget_remaining`；
- root cause、confidence、summary；
- 每个 step 的 phase、batch、cost、action、observation；
- hypotheses 的状态与陈述；
- model decision 的 provider/model/trace/reason；
- tool evidence 的 action/evidence ID/observation；
- recalled memory IDs；
- Runbook title/version/citations；
- approval、`action_executed`、`recovery_verified`。

这四条 provenance lane 很重要：模型的判断不是工具事实，历史记忆不是本次证据，Runbook 也不是事故观测。

### 6.7 SSE 与断线续传

`readTrace` 使用 fetch 读取 `text/event-stream`，从每个 block 提取 `id:`。新 ID写入 sessionStorage，然后 GET 最新 investigation detail 重新渲染。连接结束后再次查询详情；若不是终态，最多重连并线性等待。

终态集合是 `awaiting_approval`、`needs_human`、`completed`、`failed`。客户端发送 `Last-Event-ID`，后端从 MySQL查询更大 ID的事件。这不是“只依赖当前连接”的推送。

### 6.8 审批交互

`renderApproval` 区分：

- pending/running/verifying：只显示 Worker推进；
- `needs_human`：显示安全停止原因；
- 无 approval：只读调查完成；
- pending approval：Approver 才能点击批准/拒绝；
- 已决定：分别显示执行和恢复状态。

`decide` 携带 `expected_version=state.selected.version` 与稳定的审批幂等键。后端版本冲突返回 409，避免用旧页面覆盖新状态。

### 6.9 当前前端没有覆盖的 API

前端没有提供调查反馈表单，虽然后端有 `/investigations/{id}/feedback`；用户可用 API 调用。它也没有通用管理员、Runbook 管理或真实遥测配置页面。教材把“后端存在”和“前端已提供”分开说明。

## 7. 一次调查的完整数据链路

### 7.1 总时序

```mermaid
sequenceDiagram
    actor User as Analyst/Approver
    participant UI as Static Console
    participant API as FastAPI
    participant DB as MySQL
    participant Q as Redis/Celery
    participant W as Worker/OutboxDispatcher
    participant P as Policy Router + Planner
    participant T as Tool Registry
    participant V as Finalizer/Evidence Gate
    participant X as Action Executor

    User->>UI: 登录并选择告警
    UI->>API: POST investigation + Idempotency-Key
    API->>DB: transaction: investigation + outbox
    API->>Q: enqueue dispatch task
    API-->>UI: 202 pending detail
    Q->>W: experimentops.dispatch_outbox
    W->>DB: claim investigation.requested
    W->>P: run_if_needed(current persisted state)
    loop budget and evidence permit
      P->>T: authorized read-only tool call
      T-->>P: ToolObservation
      P->>DB: decision + step + evidence + hypothesis + event
    end
    P->>V: finalizer decision
    V->>DB: completed / needs_human / awaiting_approval
    UI->>API: SSE with Last-Event-ID + GET detail
    API-->>UI: persisted events and current detail
    opt awaiting approval
      User->>API: decision + expected_version
      API->>DB: approval + action outbox
      W->>X: execute approved action
      X->>DB: execution + recovery verification + events
    end
```

### 7.2 步骤 1：进程启动与依赖装配

| 维度 | 内容 |
|---|---|
| 调用方 | Uvicorn 或 Celery CLI |
| 入口 | `app.main:app` / `app.worker_entrypoint:celery_app` |
| 输入 | `ExperimentOpsSettings` 环境变量 |
| 校验 | JWT长度、policy 值、URL/数值解析、readiness 条件 |
| 处理 | 构造 store、policy、knowledge、memory、service、queue |
| 持久化 | Demo lifespan 可建表/seed；生产由 migration先完成 |
| 外部副作用 | 创建客户端；readiness 时探测依赖 |
| 输出 | FastAPI app 或 Celery app/task |
| 失败 | 配置异常、依赖 not ready、容器 unhealthy |
| 下一跳 | 接受 HTTP 或消费 Outbox任务 |

### 7.3 步骤 2：用户登录

| 维度 | 内容 |
|---|---|
| 调用方 | 前端 `login` 或 API 客户端 |
| 入口 | `POST /api/v1/auth/login` |
| 输入 | `LoginRequest.email/password` |
| 校验 | Pydantic长度；Argon2密码验证 |
| 处理 | 查 UserRecord，生成 HS256 JWT |
| 持久化 | 无 |
| 外部副作用 | 无 |
| 输出 | `TokenResponse(access_token, token_type)` |
| 失败 | 401；响应带 trace ID |
| 下一跳 | Bearer token访问受保护路由 |

### 7.4 步骤 3：创建调查并提交 Outbox

| 维度 | 内容 |
|---|---|
| 调用方 | Analyst/Approver |
| 入口 | `POST /api/v1/alerts/{alert_id}/investigations` |
| 输入 | alert ID、JWT、4–160字符 `Idempotency-Key` |
| 校验 | 角色、告警存在、幂等键 |
| 处理 | `ExperimentStore.create_investigation` 创建 pending 记录和 requested 事件 |
| 持久化 | Investigation、Idempotency、Outbox、初始 event 同事务 |
| 外部副作用 | `resolved_outbox_job_queue.enqueue()` |
| 输出 | HTTP 202 `InvestigationResponse` |
| 失败 | 401/403/404/422；数据库错误不返回虚假成功 |
| 下一跳 | Inline dispatcher 或 Celery task |

“先写库再入队”的顺序由 Transactional Outbox补偿：即使 enqueue 通知失败，MySQL仍保留待扫描事件；后台调度可以恢复。反过来直接发消息再写数据库会产生找不到业务对象的孤儿任务。

### 7.5 步骤 4：Worker 领取 Outbox

| 维度 | 内容 |
|---|---|
| 调用方 | Celery `experimentops.dispatch_outbox` |
| 入口 | `OutboxDispatcher.dispatch_pending(limit=50)` |
| 输入 | MySQL pending Outbox rows |
| 校验 | CAS update：只有 status=pending 才能 claim |
| 处理 | recover stale lease；pending→processing；按 event_type派发 |
| 持久化 | attempts、locked_at、published_at、last_error |
| 外部副作用 | 可向 Redis 发布已持久调查事件 |
| 输出 | 已发布事件数量 |
| 失败 | 事件重置 pending、记录截断错误、Celery有限重试 |
| 下一跳 | `run_if_needed`、动作执行或记忆索引 |

事件类型路由：`investigation.requested` 运行调查，`action.execution_requested` 执行已批准动作，`memory.index_requested` 索引指定 revision。未知类型直接报错，不静默丢弃。

### 7.6 步骤 5：策略路由与状态恢复

Worker不从任务参数接收 Prompt、API key 或调查快照，只拿到固定 task name，然后从设置构造服务并按 investigation ID读取数据库。`InvestigationService.run_if_needed` 检查是否已在终态或已经处理，保证至少一次投递不会重复制造业务结果。

`InvestigationPolicyRouter` 按请求的 `llm`、`iql` 或兼容 heuristic 选择策略。生产要求 `llm`；模型不可用不转到 heuristic。恢复出的调查上下文包含场景公开视图、记忆、步骤、证据、假设、模型决策和预算。

### 7.7 步骤 6：Agent Planner/工具循环

| 维度 | 内容 |
|---|---|
| 调用方 | InvestigationService/Policy Router |
| 入口 | `AdaptiveInvestigationOrchestrator.run(...)` |
| 输入 | AgentState、ContextAssembler snapshot、工具目录、预算 |
| 校验 | Planner Schema、工具存在、参数、阶段、重复、成本 |
| 处理 | 模型选一个只读工具；执行观察；更新证据和假设 |
| 持久化 | model decision、step、evidence、hypothesis、context snapshot、event |
| 外部副作用 | LLM请求；只读工具查询；可查 Qdrant Runbook |
| 输出 | 新 AgentState或 Finalizer输入 |
| 失败 | repair后仍无效、依赖失败、预算耗尽→`needs_human` |
| 下一跳 | 下一轮 Planner 或 Finalizer |

循环不是预设长度。当前证据、冲突、历史动作和剩余预算共同决定下一次可用工具。

### 7.8 步骤 7：Finalizer 与证据门

Finalizer输出根因代码、置信度、支持/冲突证据、被拒假设、建议动作和验证计划。EvidenceGate 再验证引用存在、证据类型满足、SRM/正常波动有专用统计证据、冲突被处置、动作属于允许集合。

输出状态：

- `completed`：证据充分且无需受控动作；
- `awaiting_approval`：证据充分并提出需要审批的动作；
- `needs_human`：模型/结构/证据/预算/冲突不能安全终结；
- `failed`：工作流一致性出现不可恢复故障。

### 7.9 步骤 8：API 查询与 SSE 出口

任意已认证用户可 GET investigation detail。SSE 接收 `Last-Event-ID`（默认 0），循环读取 `id > cursor` 的 MySQL事件，使用：

```text
id: <integer>
event: <event_type>
data: <compact JSON>
```

它在终态结束流。前端以事件作为“有新状态”的信号，再 GET权威详情；这避免在 SSE payload 中复制完整调查对象。

### 7.10 步骤 9：审批与并发控制

Approver POST decision，输入 `approval_id`、`decision`、comment、`expected_version` 和幂等键。Service 同时验证角色（API层）、审批 pending、调查当前版本和幂等记录。拒绝结束审批；批准写入 `action.execution_requested` Outbox。并发旧版本返回 409，调用方必须刷新。

### 7.11 步骤 10：动作与恢复

Worker处理动作 Outbox，`SyntheticActionExecutor` 对合成 Gateway执行允许动作，再执行恢复观测。数据库分别记录 execution 和 recovery verification。因此可能出现“动作调用成功但恢复未通过”，不能只检查 HTTP 或 approval status。

### 7.12 步骤 11：反馈与记忆

Analyst/Approver POST确认根因、1–5评分、备注和幂等键。Service 写反馈、创建/更新记忆候选并发出 `memory.index_requested`。记忆能否成为强召回项还取决于恢复验证、置信度和证据多样性；反馈本身不直接让记忆 verified。

### 7.13 用户看到的最终出口

最终出口不是一段模型文字，而是一个结构化 `InvestigationResponse`：状态、阶段、预算、根因、置信度、摘要、建议动作、步骤、证据、假设、模型 Trace、Runbook版本、记忆 IDs、审批、执行和恢复。即使最终为 `needs_human`，系统仍输出已完成的调查轨迹和明确原因，供人工接管。

## 8. Agent 核心机制深潜

本章深入 AgentState、上下文预算、Planner、工具注册、证据、假设、Finalizer 和 Evidence Gate。

## 9. 知识与记忆系统深潜

本章深入 Runbook 离线发布、混合检索、citation 以及事故记忆生命周期。

## 10. 持久化与异步工作流

本章深入 MySQL、Alembic、Transactional Outbox、Celery 和持久 SSE事件。

## 11. 审批、动作和恢复

本章说明模型建议、人工审批、受控执行和恢复验证之间的权限隔离。

## 12. API 与结构化数据全量字典

本章逐字段解释生产链路中的 API、数据库、Agent、模型、证据、知识、记忆、事件和审批结构。

## 13. 策略与离线学习

本章说明 LLM、heuristic、IQL、SFT 和 DPO 的用途与不可跨越的运行时边界。

## 14. 可靠性、安全与可观测性

本章解释重试、repair、readiness、认证、幂等、乐观锁、日志、Trace、指标和真值隔离。

## 15. 测试体系

本章说明单元、契约、集成、真实依赖和部署验收分别证明什么。

## 16. 部署、运行和调试导读

本章提供本地、Docker 和单 VM运行差异、正确顺序及故障定位入口。

## 17. 扩展指南

本章说明如何安全增加工具、Runbook、遥测 Gateway、模型提供商、场景、记忆规则和动作执行器。

## 18. 历史/未启用模块附录

本章说明当前未由 `app.main` 装配的 Research Copilot 模块及其与 ExperimentOps 的关系。

## 19. 术语表与源码索引

本章提供术语、概念到源码/测试的双向索引以及继续学习路径。
