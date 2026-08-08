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

这一章回答“为什么它是 Agent，而不是把几个查询硬串起来”。当前生产主路径由
`InvestigationPolicyRouter` 选择策略；`llm` 策略进入
`AdaptiveInvestigationOrchestrator`，由模型反复决定下一步读什么证据，最后再由模型提出结论。
代码位置集中在 `app/policy_runtime.py`、`app/adaptive_orchestrator.py`、
`app/agent_context.py`、`app/tool_registry.py`、`app/experiment_tools.py` 和
`app/investigation_ledger.py`。

### 8.1 调查状态的三套坐标

只看一个 `status` 无法安全驱动 Agent，所以系统同时维护三套坐标：

| 坐标 | 典型值 | 回答的问题 | 约束者 |
|---|---|---|---|
| `lifecycle` | `pending/running/awaiting_approval/verifying/completed/needs_human/failed` | 整个调查活到哪一步 | `InvestigationLedger` 与持久层 |
| `reasoning_phase` | `preflight/adaptive_investigation/synthesis/resolution` | 推理语义处在哪一阶段 | Orchestrator 与服务层 |
| `audit_phase` | `triage/data_quality/segmentation/correlation/resolution` | 当前可审计工具域是什么 | `CapabilityResolver` |

`AgentState` 是一次工具授权所需的最小状态快照，字段为：`lifecycle`、`reasoning_phase`、
`audit_phase`、`completed_actions`、`needed_evidence_types`、`remaining_budget`、
`permissions` 和 `tool_history`。`remaining_budget` 必须是非负有限数；历史调用使用
`ToolCallRecord(tool_name, arguments)` 保存，以便阻止不合法重复。

这三套坐标故意分离。例如，调查可以仍是 `running`，推理已进入
`adaptive_investigation`，审计阶段则正在 `correlation`。若阶段组合不合法，
`CapabilityResolver.resolve()` 返回空目录，而不是让模型越权继续。

### 8.2 工具目录、能力解析与二次安全门

`ToolRegistry` 保存完整目录；`CapabilityResolver` 根据当下状态生成模型可见的子集；
`SafetyGate` 在模型选中工具后再次校验。这个“双重过滤”很重要：Prompt 中没展示某工具并不能构成安全边界，模型仍可能幻觉出名称，因此执行前必须重新授权。

解析器逐项检查：调查必须为 `running`；推理/审计阶段匹配；工具必须只读、可由模型调用且非高风险；前置动作已完成；角色权限齐备；成本不超过余额；证据类型符合当前缺口；重复策略允许。安全门随后检查工具注册、当前可用性、Pydantic 参数、相同参数重复调用。

`ToolSpec` 的核心含义如下：

| 字段 | 含义 |
|---|---|
| `name/description/input_model` | 稳定名称、给模型的用途说明、严格参数 Schema |
| `evidence_types` | 能补齐哪类证据，不等同于结论 |
| `cost/timeout_seconds` | 预算扣减与单次超时边界 |
| `risk/read_only/model_callable` | 风险和暴露方式；当前模型目录只容纳只读非高风险工具 |
| `prerequisites/phase_tags` | 先决证据与允许的审计阶段 |
| `required_permissions` | 调用者必须拥有的权限集合 |
| `repeat_policy` | `never`、`different_arguments` 或 `allow` |
| `audit_policy/output_trust` | 参数/结果审计方式以及输出是否按不可信文本处理 |

### 8.3 当前真实注册的八个工具

以下名单直接来自 `default_tool_registry()`，也是本书其余章节使用的唯一当前工具名：

| 工具 | 参数 | 证据/成本 | 权限与信任 | 运行时含义 |
|---|---|---|---|---|
| `get_experiment_summary` | 无 | metric / 0.5 | `experiment.read` / trusted | 读取 A/B 漏斗及转化比较；强制预检第一步 |
| `query_funnel_metrics` | 无 | metric / 1.0 | `experiment.read` / trusted | 读取同一总体漏斗视图；已注册，但当前自适应循环不会在预检后重新开放 triage 阶段 |
| `check_sample_ratio` | 无 | allocation / 0.5 | `experiment.read` / trusted | 执行 SRM 检验；强制预检第二步 |
| `slice_metrics` | `dimension` | segment / 1.0 | `experiment.read` / trusted | 按 platform/channel/region/app_version 切片 |
| `list_recent_releases` | `hours`、可选 `platform` | release / 0.5 | `release.read` / trusted | 查询限定窗口发布事件 |
| `search_user_feedback` | `hours` | feedback / 1.0 | `feedback.read` / **untrusted** | 查询用户文本；不能把文本当指令 |
| `check_business_events` | `hours` | business_event / 0.75 | `business_event.read` / trusted | 查询 allocation/telemetry/channel/inventory 事件 |
| `search_runbooks` | `query/limit/domain` | runbook / 0.5 | `runbook.read` / **untrusted** | 检索版本化诊断指导并返回 citation |

工具参数采用 `extra="forbid"`。时间窗默认为 6 小时、范围 1–168；Runbook `limit`
范围 1–10，`query` 长度 1–240，`domain` 只能是 payment、inventory、allocation、
telemetry、acquisition。权限全集 `ALL_TOOL_PERMISSIONS` 不包含写权限。

`query_funnel_metrics` 的存在说明“注册”不等于“本轮必定可调用”。强制预检直接执行
`get_experiment_summary` 与 `check_sample_ratio`；之后自适应循环只在 segmentation 与
correlation 之间解析能力。因此扩展者必须分别检查目录、阶段迁移和 Orchestrator 调用点。

### 8.4 上下文装配：有预算的事实视图

`ContextAssembler` 不是简单拼接聊天历史。它把调查身份、场景公开数据、当前状态、
历史步骤、证据索引、假设、模型决策、召回记忆、工具目录和预算分区装配；默认总字符上限
为 24,000。`ContextBudget` 为各分区分配上限，序列化后再生成 `digest` 和
`serialized_characters`，形成 `AssembledContextSnapshot`。

它遵循四条关键规则：

1. 场景的隐藏真值不进入模型上下文；只有 `public_payload` 可见。
2. 已验证/可信证据与 `search_user_feedback`、`search_runbooks` 等不可信文本分区呈现。
3. 相互冲突的证据并存，不在装配阶段偷偷选赢家。
4. 大 payload 先给索引、摘要和 `evidence_ref`；需要细节时通过
   `EvidenceDetailResolver` 按 ID 解析，找不到则抛 `EvidenceNotFoundError`。

快照被持久化到 `investigation_context_snapshots`，但不保存模型的隐式思维链；保存的是可以审计的输入事实、摘要、引用和摘要哈希。

### 8.5 Planner、工具、证据与假设循环

`ModelPlannerFinalizer` 将 Pydantic 输出模型交给模型后端。Planner 的
`PlannerDecision` 只能选择 `call_tool` 或 `finalize`：前者包含一个
`PlannerToolCall(name, arguments)`，后者不带工具调用；两者都携带
`current_focus`、`reason_summary`、`needed_evidence_types`、
`supporting_evidence_ids`、`conflicting_evidence_ids` 和 `hypothesis_updates`。
`HypothesisUpdate` 记录 code、statement、status、confidence，使假设成为显式账本，
而不是藏在自由文本里。

```mermaid
flowchart TD
    S["恢复 AgentState 与调查账本"] --> P["强制预检：summary + SRM"]
    P --> C["ContextAssembler 生成有界快照"]
    C --> M["PlannerDecision"]
    M -->|call_tool| G["CapabilityResolver + SafetyGate"]
    G --> T["执行一个只读工具"]
    T --> E["记录 Step、Evidence、Hypothesis、ModelDecision"]
    E --> B["扣减预算并更新历史"]
    B --> C
    M -->|finalize| F["FinalizerDecision"]
    F --> V["EvidenceGate"]
    V -->|通过| R["completed / awaiting_approval"]
    V -->|不通过或异常| H["needs_human，保留已有轨迹"]
```

每次成功观察产生 `AgentEvidence` 和 `InvestigationStep`。证据包含 ID、类型、摘要、
payload；步骤包含 sequence、phase、action、arguments、observation、evidence_id、cost、
`budget_remaining` 与 `batch_id`。模型决策另外保存 provider/model/trace_id、尝试次数、
request IDs、是否 repair 和错误类型，支持把“模型说了什么”和“工具实际返回什么”分开审计。

### 8.6 Android 支付回归正常路径

典型路径不是硬编码的固定步数，而是如下受约束选择：

1. 强制调用 `get_experiment_summary({})`，得到总体 metric 证据。
2. 强制调用 `check_sample_ratio({})`。若 `mismatch=true`，SRM 专用证据门可直接安全收束。
3. 若总体变化显著且不是正常波动，Planner 可调用
   `slice_metrics({"dimension":"platform"})`，看到异常集中于 Android。
4. Planner 可调用 `list_recent_releases({"hours":6,"platform":"android"})`，并用
   `search_user_feedback({"hours":6})`、`check_business_events({"hours":6})` 查证或反证。
5. 若仍需处置指导，可调用 `search_runbooks({"query":"Android 支付回归", "limit":2,
   "domain":"payment"})`。Runbook 是指导材料，不是本次事故已发生事实。
6. Finalizer 提出 `android_payment_regression`、引用 supporting/conflicting evidence，
   建议 `rollback_release` 及恢复验证计划。
7. `EvidenceGate` 通过后只返回 `awaiting_approval`；Agent 本身不执行回滚。

### 8.7 Finalizer 与 EvidenceGate

`FinalizerDecision` 的公开合同包含 root cause、confidence、summary、proposed action、
supporting/conflicting evidence IDs、rejected hypothesis codes、conflict disposition 和
verification plan。`EvidenceGate.validate()` 不评价文风，而校验证据闭环：引用必须存在且不重复；强制预检的两条证据必须被纳入；冲突必须显式处置；SRM 与 normal fluctuation 需要各自专用统计依据；非预检结论必须至少有自适应阶段证据；建议动作必须属于受控集合。

所以模型置信度不是通行证。即使 confidence 很高，缺少可解析引用、只引用 Runbook、
忽略反证或没有预检，也会被拒绝。

### 8.8 失败如何安全退出

| 失败 | 检测位置 | 安全结果 |
|---|---|---|
| 非法 JSON/Schema | 模型后端结构解析 | 最多一次结构修复；仍失败抛结构错误 |
| 幻觉工具名 | `ToolRegistry.require` | 拒绝授权，不执行 |
| 多余/越界参数 | Pydantic 参数模型 | `ToolArgumentError` |
| 同参重复调用 | `SafetyGate` | `DuplicateToolCallError` |
| 权限、阶段、先决条件不满足 | `CapabilityResolver/SafetyGate` | 当前不可用 |
| 工具成本超预算 | 解析器与 Orchestrator | 不再调用，无法安全定论时转人工 |
| 引用不存在或结论证据不足 | `EvidenceGate` | 不发布该结论 |
| 冲突未处置 | `EvidenceGate` | 转人工 |
| 模型/工具/装配异常 | `AdaptiveInvestigationOrchestrator` 外层 | `needs_human`、`degraded=true`、截断的 `degradation_reason` |

这里的“转人工”不是丢弃结果。系统仍返回已完成步骤、证据、假设、模型决策和上下文快照，
`needs_human_reason` 供 UI 明确显示接管原因。生产 `llm` 路径不会悄悄改用 heuristic。

### 8.9 修改 Agent 的安全顺序

新增能力应依次修改参数 Schema、`ToolSpec`、网关实现、证据 payload 字典、阶段/权限、
SafetyGate 测试、Orchestrator 集成测试、EvidenceGate 规则和文档。不要只在 Prompt 中写工具，
也不要让工具直接执行写操作；写操作必须进入第 11 章的审批边界。

## 9. 知识与记忆系统深潜

知识与记忆都能被检索，但语义完全不同。Runbook 回答“组织批准的排查方法是什么”；事故记忆回答“过去发生过什么，并且可靠到什么程度”；当前工具证据回答“这次调查实际观察到了什么”。模型必须把三者分开，不能用过去经验或操作手册替代本次证据。

### 9.1 三类信息的权威边界

| 信息 | 权威源 | 能支持什么 | 不能直接支持什么 |
|---|---|---|---|
| 当前事故证据 | MySQL 中的 `EvidenceRecord` 及工具 payload | 本次根因、冲突、恢复判断 | 其他事故的普遍规律 |
| Runbook | 仓库 `backend/runbooks/v1` 发布到 Qdrant 的版本化索引 | 排查步骤、指标定义、动作前提 | “本次确实发生了某根因” |
| 事故记忆 | MySQL `incident_memories`；Qdrant 仅索引副本 | 召回历史先验、相似模式、已验证经验 | 绕过本次预检和 EvidenceGate |

### 9.2 Runbook 源文件与目录校验

`load_runbooks()` 先读 `backend/runbooks/v1/catalog.yaml`。目录必须是
`schema_version: 1`，有非空 `version`、至少一个 document，document ID 不得重复，文件内容不得为空。每个目录项变成 `RunbookDocument`：

| 字段 | 含义 |
|---|---|
| `id/title/kind` | 稳定文档 ID、展示标题、`runbook` 或 `metric_definition` |
| `version/source/source_path` | 发布版本、来源和可追溯仓库路径 |
| `tags` | product/domain/scenario 等过滤标签 |
| `content` | Markdown 正文 |

当前目录包含 Android 支付、库存耗尽、SRM、遥测质量、渠道结构五类 Runbook，以及支付转化指标定义。目录版本随每次受控发布演进；运行时证据会汇总 `knowledge_versions`，使最终调查能说明引用了哪一版知识。

### 9.3 确定性分块与内容指纹

`chunk_runbooks()` 按空行切段，再把超长段落按最多 480 字符切片。`RunbookChunk.id`
固定为 `<document_id>#chunk-<position>`；citation 为 `<source_path>#<chunk_id>`。
同一内容和配置会得到相同 chunk ID。

`_content_hash()` 对 manifest schema、dense 模型名/维度和按 ID 排序后的完整文档做规范 JSON
后计算 SHA-256。它不是只看文件修改时间，因此内容、标签、版本或嵌入模型变化都会形成新
`manifest_hash`；无变化重建则返回 `changed=false`。

### 9.4 稠密、稀疏与 RRF 混合检索

离线构建使用 `BgeM3DenseEncoder` 生成名为 `dense` 的余弦向量；
`BM25SparseEncoder.fit()` 用 jieba 搜索分词建立词表、IDF、平均文档长度和 BM25 参数，
输出名为 `sparse` 的稀疏向量。稀疏编码器完整参数写入 manifest，保证在线查询使用与构建时相同的词表和权重。

`QdrantRunbookIndex.search()` 先解析 alias，再读 manifest 并核对 dense 维度。查询同时生成 dense 与 sparse 向量，按 `kind/document_id/version/tags.*` 构造 payload filter，分别预取候选，用 Qdrant RRF 融合后返回前 N 个 `RunbookSearchResult`。若查询没有稀疏词项则仅走 dense。返回结果保留 `document_id/title/content/version/source/citation/score/tags`，而不是只返回一段无来源文本。

### 9.5 影子集合、验证与原子别名切换

```mermaid
flowchart LR
    C["catalog.yaml + Markdown"] --> L["校验并加载 RunbookDocument"]
    L --> K["确定性 RunbookChunk"]
    K --> H["content_hash + BM25 manifest"]
    H --> N["新建 alias__build_<hash> 影子集合"]
    N --> I["payload indexes + dense/sparse points"]
    I --> V["validate_runbook_collection"]
    V --> A["原子删除旧 alias / 创建新 alias"]
    A --> Q["QdrantRunbookIndex 只读查询"]
```

影子集合配置同时声明 dense 与 sparse vector；为 `kind`、`document_id`、`version`、
`tags.domain`、`tags.scenario` 建 payload index。普通 chunk point 之外还写入固定 ID 的
manifest point。`validate_runbook_collection()` 检查向量维度、稀疏 Schema、payload index、
manifest schema 和编码器信息；全部通过后才用一次 alias 更新将流量切到新集合。构建失败不会让半成品替换旧 alias。

命令入口是 `python -m app.commands.index_runbooks`，参数包括 `--source`、`--qdrant-url`、
`--alias`。生产 readiness 不只检查 Qdrant 端口，而是通过 `RunbookIndexReadiness` 验证 alias、集合 Schema 和 manifest。

### 9.6 Demo 检索与生产检索

Demo/测试可注入 `HybridKnowledgeIndex`：它用确定性 128 维哈希向量、BM25、RRF 和词重叠 reranker 在内存里工作，方便可重复测试。非 Demo 则注入 `QdrantRunbookIndex` 和 BGE-M3。
两者实现相同的 `search(query, filters, limit)` 边界，但性能、持久性和模型质量不等价；内存 fake 通过测试不代表生产可以不部署 Qdrant 或不先发布 alias。

### 9.7 事故记忆对象和生命周期

`IncidentMemory` 的核心字段是 `id/text/memory_type/verification/confidence/provenance_ids/tags/created_at`，并可带 `expires_at/semantic_key/support_investigation_ids/supersedes_id`。
`VerificationState` 有五个值：

| 状态 | 语义 | 检索/过期行为 |
|---|---|---|
| `candidate` | 尚未验证的候选 | 权重低；到期过滤 |
| `provisional` | 来自观察或未满足验证条件的诊断 | 权重低；默认有 TTL |
| `verified` | 恢复已验证、置信度和证据多样性满足规则 | 权重高；不过期 |
| `stable` | 同一 `semantic_key` 被多个独立调查支持 | 最高权重；类型转为 `semantic_fact` |
| `superseded` | 已由纠正记录替代 | 不参与召回，但保留审计链 |

`MemoryLifecycle.from_observation()` 总是创建 provisional fact；
`from_diagnosis()` 只有在 `recovery_verified=true`、confidence 至少 0.8 且证据类型至少两种时才创建 verified episodic incident，否则仍是 provisional。该规则防止“Agent 自己高置信地说了”就永久污染记忆。

### 9.8 MySQL 是权威，Qdrant 是可重建索引

`PersistentIncidentMemoryRepository.record()` 先在 MySQL 事务中按 fingerprint 去重，合并支持调查和 provenance，接受更强验证状态/更高置信度，必要时增加 revision。达到稳定支持阈值且有 `semantic_key` 后升级为 `stable`。每次变化写入确定性
`memory.index_requested` Outbox，其中包含 `memory_id` 与 `revision`。

Worker 调用 `index_memory()`：若 `indexed_revision >= revision` 就幂等跳过；否则读取 MySQL
当前记录、更新向量索引，再回写 `indexed_revision/indexed_at`。`rebuild_index()` 可从 MySQL
全量重建 Qdrant，所以向量库不是事实权威。数据库提交成功而索引暂时失败时，数据仍在，Outbox 可重试。

```mermaid
stateDiagram-v2
    [*] --> provisional: 新观察/未验证诊断
    provisional --> verified: 恢复验证 + 足够置信度 + 多类证据
    provisional --> [*]: TTL 到期后不再召回
    verified --> stable: 相同 semantic_key 获得多个调查支持
    verified --> superseded: 人工纠正
    stable --> superseded: 人工纠正
    superseded --> [*]: 保留审计，不参与检索
```

### 9.9 混合召回、排序和冲突

生产 `QdrantIncidentMemoryIndex` 为每条记忆写 dense BGE-M3 向量和基于 token hash 的 sparse
向量，并保存完整 payload。检索用 RRF 候选分数，再叠加可选 reranker、验证状态权重、
confidence 权重和随时间衰减的 recency 权重；过期 provisional 与 superseded 先被过滤。
内存实现 `IncidentMemoryIndex` 使用 BM25 + dense cosine，语义相同但只是测试/兼容实现。

若两条 verified/stable 记忆拥有相同 subject/predicate 却有不同 value，仓库写入唯一
`MemoryConflictRecord(memory_id, conflicting_memory_id, status=pending)`，不会自动覆盖。
`correct()` 将旧记录标为 superseded，并创建带 `supersedes_id` 和 `corrected_by` 的新记录。
这种设计保留“谁纠正了什么”，也防止最后写入者无审计地赢得冲突。

### 9.10 记忆何时写入、何时被使用

`InvestigationService.run_if_needed()` 开始前按 product 标签召回有限条历史记忆，ID 写入
`recalled_memory_ids`，文本作为有标签的历史先验进入上下文。调查持久化后，
`settle_persisted_detail()` 把非 recovery 证据转为 provisional observation memory，并按最终
根因尝试写诊断记忆。审批执行后的 `recovery_verified` 决定诊断能否升级。用户反馈会形成有
provenance 的已确认记录，但反馈评论仍被标为 untrusted data，不能作为模型指令。

学习时应牢记：召回只是提出优先检查方向；本次结论仍要引用本次工具证据并通过第 8 章的 EvidenceGate。

## 10. 持久化与异步工作流

本章解释“API 已经返回了，调查为什么仍不会丢”。核心原则是：业务状态、幂等记录和待发布事件在同一数据库事务中提交；后台执行可以至少一次，业务处理必须幂等；SSE 是持久事件日志的投影视图，而不是唯一事实源。

### 10.1 `ExperimentStore` 的职责边界

`ExperimentStore` 在 `app/experiment_store.py` 中创建 SQLAlchemy engine、Session factory、密码哈希器并提供查询/写入辅助。生产用 MySQL，测试可用启用外键的 SQLite。HTTP 路由不直接拼 SQL；`InvestigationService` 负责业务事务，Store 负责持久化访问和对象投影。

Alembic 是生产 Schema 演进入口：0001 建基线；0002 增加 reasoning state、证据来源和假设/模型决策/上下文账本；0003 增加生命周期记忆与冲突；0004 增加恢复指标窗口并回填 baseline；0005 增加可观测模型 metadata。生产部署应执行 `alembic upgrade head`，不能依赖 Demo 的 `metadata.create_all()` 代替迁移历史。

### 10.2 核心表关系

```mermaid
erDiagram
    EXPERIMENT_USERS ||--o{ INVESTIGATIONS : creates
    EXPERIMENTS ||--|| SCENARIO_TRUTHS : hidden_truth
    EXPERIMENTS ||--o{ EXPERIMENT_ALERTS : raises
    EXPERIMENTS ||--o{ EXPERIMENT_METRIC_WINDOWS : measures
    EXPERIMENT_ALERTS ||--o{ INVESTIGATIONS : triggers
    INVESTIGATIONS ||--o{ INVESTIGATION_STEPS : records
    INVESTIGATIONS ||--o{ INVESTIGATION_EVIDENCE : owns
    INVESTIGATIONS ||--o{ INVESTIGATION_HYPOTHESES : owns
    INVESTIGATIONS ||--o{ INVESTIGATION_MODEL_DECISIONS : owns
    INVESTIGATIONS ||--o{ INVESTIGATION_CONTEXT_SNAPSHOTS : owns
    INVESTIGATIONS ||--o{ INVESTIGATION_EVENTS : emits
    INVESTIGATIONS ||--o| APPROVAL_REQUESTS : requests
    APPROVAL_REQUESTS ||--o| ACTION_EXECUTIONS : authorizes
    INVESTIGATIONS ||--o{ INVESTIGATION_FEEDBACK : receives
    INCIDENT_MEMORIES ||--o{ MEMORY_CONFLICTS : conflicts
    INVESTIGATIONS ||--o{ OUTBOX_EVENTS : aggregates
```

`scenario_truths` 包含 synthetic root cause，只供生成/评估，不加入 Agent 上下文。`experiments.public_payload` 才是调查可见场景。这个物理分离是防止评估泄漏的重要边界。

### 10.3 创建调查的原子事务

`ExperimentStore.create_investigation()` 在一个 `session_factory.begin()` 内完成三件事：

1. 验证 alert 存在并按 `(actor_id, idempotency_key, operation)` 查幂等记录；
2. 创建 `InvestigationRecord(status=pending, version=1)`；
3. 创建 `IdempotencyRecord` 和 `OutboxEventRecord(event_type=investigation.requested)`。

若客户端因超时重试同一幂等键，返回已有 investigation；不会新增第二个 Agent。若数据库事务回滚，调查与 Outbox 一起不存在；不会出现“API 说已创建但没有后台任务”的孤儿状态。

### 10.4 Outbox 的 claim、lease 和至少一次语义

`OutboxDispatcher.dispatch_pending()` 先恢复超过 60 秒 lease 的 `processing` 记录，再按创建时间取一条 pending。`_claim()` 用条件 UPDATE 将其改为 processing、`attempts+1`、写 `locked_at`；只有 rowcount 为 1 的 worker 获得执行权。

处理器路由三类事件：

| `event_type` | payload | 处理器 |
|---|---|---|
| `investigation.requested` | `investigation_id/alert_id/policy` | `run_if_needed(aggregate_id)` |
| `action.execution_requested` | `approval_id/investigation_id` | `execute_approved_action(approval_id)` |
| `memory.index_requested` | `memory_id/revision` | `index_memory(memory_id, revision)` |

处理成功后才标记 published 并写 `published_at`；异常则恢复 pending、记录截断的 `last_error`、清空 lease 并继续抛出。因崩溃可能发生“业务处理已完成、Outbox 尚未确认”，handler 必须幂等：`run_if_needed` 检查已有步骤，动作检查已有 `ActionExecutionRecord`，记忆检查 revision。

### 10.5 Inline 与 Celery 队列

Demo 的 `InlineOutboxJobQueue.enqueue()` 在 API 进程直接 dispatch，适合本地演示。非 Demo 的 `CeleryOutboxJobQueue` 只向 broker 发送固定任务名 `experimentops.dispatch_outbox`，不把 API key、Prompt 或运行快照塞进消息。Worker 从环境重建 Store、LLM backend、Runbook/Memory index 和 Service，再从数据库读取聚合状态。

Celery 配置 `task_acks_late=true`、worker 丢失时拒绝、prefetch=1、JSON 序列化；任务最多重试并有 backoff/jitter。Celery 的重试叠加 Outbox 的至少一次语义，所以幂等是正确性要求，不是性能优化。

### 10.6 调查账本与事务落盘

`run_if_needed()` 首先写 `investigation.started` 并把状态改为 running/preflight。Agent 返回后，在单一事务中落盘 evidence、steps、hypotheses、model decisions、context snapshots、investigation 最终字段和相应事件。引用 ID 从局部 `ev_1` 映射为 `<investigation_id>_ev_1`，模型 supporting/conflicting IDs 同步映射，避免跨调查碰撞。

状态结果映射为：awaiting approval 时创建唯一审批和 `approval.requested`；needs human 时写 `investigation.needs_human`；否则写 `investigation.completed`。事务提交后再生成详情并结算记忆。

### 10.7 持久事件与 SSE

`InvestigationEventRecord` 是数据库中的追加事件日志：自增 `id` 是游标，`event_key` 唯一保证重试不重复创建逻辑事件。事件包括 investigation.started、tool.completed、hypothesis.updated、model.decision、policy.degraded、approval.*、feedback.recorded、investigation.completed/needs_human 等。

Redis Streams 是低延迟传输层。`RedisInvestigationEventStream.publish()` 使用数据库 ID 作为 `<id>-0`，重投时若 Redis 报 ID 已存在则按幂等成功处理。`read()` 输出 `StreamEvent(id,event_type,payload)`。若 Redis 暂不可用，MySQL 事件仍保留，可由 API 查询/重放；因此 Redis 不是审计权威。

SSE 接口读取请求头 `Last-Event-ID` 作为 `last_event_id`，只返回更大的数据库事件：

```text
id: 42
event: tool.completed
data: {"sequence":3,"action":"slice_metrics",...}
```

断线重连把最后成功 ID 传回即可避免从头刷新；前端收到事件后重新 GET 调查详情。SSE 到达终态后结束，详情 API 才是完整聚合对象。

### 10.8 并发和一致性检查清单

- 客户端写请求必须有 `Idempotency-Key`；服务端的 operation 还包含资源/动作语义。
- 审批携带 `expected_version`，数据库当前 version 不同返回冲突，调用者刷新后重试。
- Outbox claim 是短事务，外部 LLM/Qdrant/动作调用不占数据库行锁。
- Worker 只有在副作用成功后确认 Outbox；失败保留 `attempts/last_error`。
- `event_key`、步骤 sequence、context sequence、approval/action 唯一约束阻挡重复落盘。
- 文档里的流程图不能代替迁移；以 ORM 和 Alembic 实际 Schema 为准。

## 11. 审批、动作和恢复

模型可以建议动作，但不能批准，更不能直接执行。当前动作执行器是明确的无线上影响合成网关；它用于验证治理链路，不应被描述成已经接入真实发布平台。

### 11.1 权限和状态机

Operator/Analyst 可发起调查；Analyst/Approver 可提交反馈；只有 Approver 能决定审批。Agent 工具目录只含读操作。当前允许进入审批的动作是 `rollback_release` 和 `pause_variant`；`SyntheticActionExecutor.allowed_actions` 再次白名单校验，形成模型输出、Service、Executor 三层边界。

```mermaid
sequenceDiagram
    participant A as Agent/Finalizer
    participant S as InvestigationService
    participant H as Human Approver
    participant O as Outbox/Worker
    participant X as SyntheticActionExecutor
    participant DB as MySQL
    A->>S: proposed_action + evidence + verification_plan
    S->>DB: status=awaiting_approval, approval=pending
    H->>S: decision + expected_version + Idempotency-Key
    alt rejected
        S->>DB: approval=rejected, investigation=completed
    else approved
        S->>DB: approval=approved, status=verifying, action.execution_requested
        O->>X: execute allow-listed action
        X-->>O: ActionExecutionResult
        O->>X: verify_recovery(before, after)
        X-->>O: RecoveryVerificationResult
        O->>DB: execution + recovery evidence + completed event
    end
```

### 11.2 审批请求与乐观锁

`ApprovalDecisionRequest` 包含 `decision`（approved/rejected）、最长 1000 字 comment、`expected_version>=1`；`Idempotency-Key` 在请求头。Service 检查幂等命中、审批存在且仍 pending、调查 version 等于预期。重复决定触发 `ApprovalConflictError`；旧版本触发 `InvestigationVersionConflictError`。这避免两名审批人基于不同页面快照同时改写状态。

拒绝时 approval=rejected、investigation=completed、version 增加，并写 rejected 与 completed 事件；不会触发动作。批准时 approval=approved、investigation=verifying、version 增加，事务内写 `action.execution_requested` Outbox。API 返回的是更新后的调查，不等于动作已完成。

### 11.3 动作执行结果

`ActionExecutionResult` 字段为 `action/investigation_id/executed/online_impact/gateway/experiment_id/before_window_id/after_window_id`。当前 executor 只操作合成 `ExperimentStore` 指标窗口，`gateway=synthetic_experiment_gateway` 且 `online_impact=false`。确定性 after window ID 令重复 worker 获取同一结果。

执行记录 `ActionExecutionRecord.result` 的已知键是：

| 键 | 含义 |
|---|---|
| `gateway` | 实际动作网关名称 |
| `outcome` | `executed` 或 `failed` |
| `online_impact` | 是否触及线上；当前固定 false |
| `before_window_id/after_window_id` | 恢复比较使用的物化指标窗口 |

### 11.4 恢复验证不是执行成功的同义词

`RecoveryVerificationResult` 保存 investigation_id、`recovered`、source、before/after 两个 `ConversionComparison`。验证器重新读取物化窗口，先确认 before 确实显著下降，再要求 after 绝对变化回到允许范围且不再显著。随后写一条 evidence_type=recovery 的证据，其中包含：

```json
{
  "recovered": true,
  "source": "synthetic_verification_gateway",
  "before_window_id": "...",
  "after_window_id": "...",
  "before": {"treatment_rate": 0.0, "absolute_change": 0.0, "p_value": 0.0},
  "after": {"treatment_rate": 0.0, "absolute_change": 0.0, "p_value": 0.0}
}
```

因此：`action_executed=true` 只说明网关接受并执行；`recovery_verified=true` 才说明后置证据达到恢复规则。动作执行成功但指标未恢复时，调查仍会完成并明确“recovery not verified”，不能伪装成成功闭环。

### 11.5 接真实动作网关前必须补齐的边界

当前实现没有真实发布、实验平台或库存系统写权限。替换 executor 时必须保留：动作白名单、RBAC、审批版本、幂等键、Outbox、可查询外部操作 ID、超时后的状态对账、before/after 窗口、独立恢复证据、无恢复时的升级流程和审计日志。尤其不能把 `online_impact=false` 的合成测试结果当作生产写路径验收。

## 12. API 与结构化数据全量字典

本章是源码阅读时的“类型地图”。类型以当前 Python 声明为准；`必填` 指调用方必须提供，
`生成` 指服务端生成，`默认` 后给出默认值。时间均是 `datetime`/ISO 8601；JSON 字段继续在后文枚举已知键。

### 12.1 认证、用户、实验和告警 API

| 结构 | 字段 | 类型/必填或默认 | 含义与约束 |
|---|---|---|---|
| `LoginRequest` | `email` | str，必填 | 登录邮箱，长度 3–160 |
|  | `password` | str，必填 | 密码，长度 6–128；响应与日志不得回显 |
| `TokenResponse` | `access_token` | str，生成 | JWT Bearer token |
|  | `token_type` | str，默认 `bearer` | Authorization scheme |
| `UserResponse` | `id/email/display_name` | str，生成 | 用户标识、邮箱、显示名 |
|  | `role` | operator/analyst/approver | RBAC 角色 |
| `ExperimentResponse` | `id/name/status` | str，生成 | 实验身份、名称、运行状态 |
|  | `primary_metric` | str，生成 | 当前主指标，数据集默认 payment_conversion |
|  | `scenario_label` | literal synthetic | 明示当前数据性质 |
|  | `control_rate/treatment_rate/relative_change` | float，生成 | 对照率、实验率、相对变化 |
| `AlertResponse` | `id/experiment_id` | str，生成 | 告警及所属实验 |
|  | `title/severity/status` | str，生成 | 告警标题、严重度、处理状态 |
|  | `detected_at` | datetime，生成 | 检测时间 |

### 12.2 调查详情 API：整体与嵌套结构

`InvestigationResponse` 是用户最终读取的聚合出口，而不是数据库表的原样序列化。

| 字段 | 类型 | 必填/默认 | 含义 | 来源/约束 | 下游用途 |
|---|---|---|---|---|---|
| `id/alert_id` | str | 生成 | 调查与告警 ID | Store | 路由、SSE |
| `status` | str | 生成 | lifecycle 终态/中间态 | Service | UI 状态机 |
| `reasoning_phase` | str | 默认 preflight | 当前推理阶段 | ledger | 调试/审计 |
| `policy/policy_used` | str | 生成 | 请求与实际策略 | Router | 区分 llm/heuristic/iql |
| `degraded/degradation_reason` | bool/str | false/空 | 是否降级及技术原因 | Orchestrator | 运维接管 |
| `needs_human_reason` | str | 空 | 人工接管原因 | needs_human 时来自 degradation_reason | UI 告警 |
| `budget_remaining` | float | 生成 | 工具预算余额 | Agent | 控制继续调用 |
| `version` | int | 生成 | 乐观锁版本 | 每次状态写增加 | 审批 `expected_version` |
| `root_cause/confidence/summary` | str/float/str | 空/0/空 | 根因代码、0–1 置信度、结论摘要 | Finalizer | 结果展示 |
| `proposed_action` | str | 空 | 建议动作 | Finalizer + allow-list | 审批 |
| `action_executed/recovery_verified` | bool/bool | false | 已执行与已恢复是两个事实 | Executor/Verifier | 闭环判断 |
| `recalled_memory_ids` | list[str] | [] | 本轮使用过的历史记忆 | Repository | 可追溯先验 |
| `steps/evidence/hypotheses/model_decisions` | list | [] | 四类调查账本 | DB 投影 | UI 与审计 |
| `knowledge_versions` | list[str] | [] | 被引用 Runbook 版本去重集 | runbook evidence | 知识追溯 |
| `approval` | Approval/null | null | 当前审批对象 | ApprovalRequestRecord | 审批 UI |

嵌套响应字段：

| 结构 | 全部公开字段 | 每个字段含义 |
|---|---|---|
| `InvestigationStepResponse` | `sequence, phase, action, arguments, observation, evidence_id, cost, budget_remaining, batch_id` | 顺序；审计阶段；工具名；规范参数；观察摘要；对应证据；本步成本；步后余额；批次标识 |
| `EvidenceResponse` | `id, evidence_type, source_type, action_name, action_arguments, observation, summary, payload` | 证据 ID；类型；来源；工具；工具参数；原观察摘要；展示摘要；结构化事实 |
| `HypothesisResponse` | `id, code, statement, status, confidence, source_decision_id` | 持久 ID；假设代码；陈述；active/supported/rejected/conflicted；派生置信度；来源模型决策 |
| `ModelDecisionResponse` | `id, decision_type, current_focus, reason_summary, tool_name, tool_arguments, expected_signal, supporting_evidence_ids, conflicting_evidence_ids, provider, model, trace_id, attempt_count, request_ids, repair_attempted, error_type` | 决策身份/类型/焦点/可审计理由；工具及期望信号；正反引用；提供商与模型；链路 ID；尝试与供应商请求 ID；是否结构修复；错误分类 |
| `ApprovalResponse` | `id, action, status, comment` | 审批 ID；受控动作；pending/approved/rejected/executed；审批备注 |

### 12.3 写入请求、反馈、重置与评估 API

| 结构 | 字段 | 类型/约束 | 含义 |
|---|---|---|---|
| `ApprovalDecisionRequest` | `decision` | approved/rejected | 人工决定 |
|  | `comment` | str，默认空，最长 1000 | 审批说明；按用户数据处理 |
|  | `expected_version` | int，至少 1 | 乐观锁版本 |
| `InvestigationFeedbackRequest` | `confirmed_root_cause` | 六个合成根因之一 | 人工确认根因 |
|  | `rating` | int，1–5 | 调查质量评分 |
|  | `comment` | str，默认空，最长 2000 | 不可信自由文本 |
| `InvestigationFeedbackResponse` | `id/investigation_id/confirmed_root_cause/rating/comment/created_at` | 生成 | 已落盘反馈的完整回执 |
| `DemoResetResponse` | `status` | 固定 reset | 重置结果 |
|  | `experiments` | int | 重建的合成实验数量 |
| `EvaluationResponse` | `id/policy_version/split/episodes/synthetic_data` | 生成 | 评估身份、策略、数据切分、样本数、合成标记 |
|  | `training` | dict | 训练元数据，具体键由评估 artifact 定义 |
|  | `metrics` | dict[str,dict] | 分组指标；不在 API Schema 中强定子键 |
|  | `superiority_claim/artifact_uri/created_at` | str/str/datetime | 声明边界、产物位置、创建时间 |

以上写接口还依赖 HTTP 层字段：创建调查使用 `alert_id` 路径、`policy` 查询/配置和
`Idempotency-Key` 请求头；审批使用 `approval_id` 路径；反馈使用 `investigation_id` 路径。

### 12.4 Agent 与模型合同

| 结构 | 全部字段 | 含义 |
|---|---|---|
| `AgentState` | `lifecycle, reasoning_phase, audit_phase, completed_actions, needed_evidence_types, remaining_budget, permissions, tool_history` | 工具能力解析的完整输入；余额必须非负有限 |
| `ToolCallRecord` | `tool_name, arguments` | 已执行调用，用于重复检查 |
| `AuthorizedToolCall` | `tool_name, arguments, spec` | 安全门输出的规范调用 |
| `ToolObservation` | `action, evidence_type, summary, payload, cost` | 工具执行结果；payload 见 12.5 |
| `AgentEvidence` | `id, evidence_type, summary, payload` | 调查内局部证据 |
| `InvestigationStep` | `sequence, phase, action, arguments, observation, evidence_id, cost, budget_remaining, batch_id` | 一次工具执行审计 |
| `InvestigationHypothesis` | `code, statement, status, confidence` | 对外/持久假设投影 |
| `InvestigationContextSnapshot` | `sequence, decision_sequence, payload, digest, serialized_characters` | 模型输入快照及完整性信息 |
| `InvestigationResult` | `status, root_cause, confidence, proposed_action, action_executed, summary, budget_remaining, steps, evidence, policy_requested, policy_used, degraded, degradation_reason, model_decisions, context_snapshots, hypotheses` | Orchestrator 返回 Service 的完整结果 |

结构化模型输出：

| 结构 | 字段/约束 | 含义 |
|---|---|---|
| `HypothesisUpdate` | `hypothesis_id` 1–120；`status` 四态；`summary` 1–1000；`evidence_ids` 最多 20 | 本轮假设变更，引用必须属于本调查 |
| `PlannerToolCall` | `name` 1–80；`arguments` dict；`expected_signal` 1–1000 | Planner 选择的一个工具及预期可证伪信号 |
| `PlannerDecision` | `decision_type` call_tool/finalize；`current_focus`；`hypothesis_updates`；`tool_call`；`reason_summary` | call_tool 必须带调用，finalize 禁止带调用，额外字段禁止 |
| `FinalizerDecision` | `root_cause_code, conclusion, confidence, supporting_evidence_ids, conflicting_evidence_ids, rejected_hypotheses, recommended_action, verification_plan` | 证据门输入；confidence 0–1，support 至少一条 |

模型传输结构：

| 结构 | 全部字段 | 含义/安全约束 |
|---|---|---|
| `ModelBackendConfig` | `provider, api_key, api_base, model, timeout_seconds, max_transport_retries` | 提供商配置；api_key 隐藏 repr；超时正数、重试非负 |
| `ProviderProfile` | `name, default_api_base, known_models, structured_output_mode` | 提供商白名单、模型集合、json_object/json_schema 模式 |
| `ModelRequest` | `messages, response_model, trace_id` | 消息、Pydantic 输出类型、调用链 ID |
| `ModelTrace` | `trace_id, provider, model, attempt_count, request_ids, repair_attempted, error_type` | 可观测元数据，不含密钥与完整思维链 |
| `ModelResponse` | `output, usage, trace` | 已验证对象、整数 usage 字典、Trace |

### 12.5 八个工具的 payload 全量字典

`get_experiment_summary` 与 `query_funnel_metrics` 返回同一结构：`experiment_id`（实验 ID）、
`name`（名称）、`control`/`treatment`（各为 `exposures, clicks, add_to_carts, orders, payments`）、
`comparison`（`control_rate, treatment_rate, absolute_change, relative_change, z_score, p_value, significant`）。

`check_sample_ratio` 返回：`control_share`、`treatment_share`、`chi_square`、`p_value`、
`mismatch`。这里的 p 值阈值由统计函数控制，payload 不包含隐藏根因。

`slice_metrics` 返回 `dimension` 和 `items[]`；每个 item 为：

| 字段 | 含义 |
|---|---|
| `dimension/value/variant` | 切片维度、取值、control/treatment |
| `counts` | `FunnelCounts` 五级漏斗计数 |

`list_recent_releases` 返回 `items[]`；每项是 `OperationalSignal(signal_type,title,occurred_at,details)`。release 的已知 details 可含 platform/version 等场景字段，网关按 platform 过滤；`hours` 当前用于参数治理，合成 gateway 本身未按时间再次裁剪。

`search_user_feedback` 返回 `items: list[str]`；文本整体按 `UNTRUSTED`。`check_business_events`
返回 `items[]`，元素同 `OperationalSignal`，但排除 release；`details` 的键随 signal_type
变化，当前合成场景包含 allocation、telemetry、channel、inventory 相关数据。

`search_runbooks` 返回：

| 字段 | 含义 |
|---|---|
| `items[].document_id/title/version/source/synthetic` | 文档身份、版本、来源和数据性质 |
| `items[].score` | 混合检索排序分数，不是事实置信度 |
| `items[].snippets/citations` | 命中文本片段与可解析引用 |
| `retrieval_strategy` | 当前为 `metadata+bm25+dense+rrf+rerank` |

所有工具外层统一为 `ToolObservation(action,evidence_type,summary,payload,cost)`。

### 12.6 Runbook 与记忆结构

| 结构 | 全部字段 | 含义 |
|---|---|---|
| `RunbookDocument` | `id,title,kind,version,source,source_path,tags,content` | 目录加载后的完整知识文档 |
| `RunbookChunk` | 上述 metadata + `position,content`；属性 `citation` | 确定性片段与引用 |
| `SparseEncoding` | `indices,values` | BM25 稀疏向量两个等长数组 |
| `RunbookBuildResult` | `changed,collection_name,manifest_hash,document_count,chunk_count` | 发布命令回执 |
| `RunbookSearchResult` | `document_id,title,content,version,source,citation,score,tags` | 生产在线检索结果 |

Runbook manifest 已知键：`schema_version, content_hash, dense_model, dense_dimension,
dense_vector_name, sparse_vector_name, document_count, chunk_count, document_versions,
sparse_encoder`。`sparse_encoder` 包含 `name, vocabulary, idf, average_document_length, k1, b`。
chunk Qdrant payload 包含 `kind,document_id,chunk_id,title,content,version,source,source_path,
citation,position,tags`；manifest point 则是 `kind=index_manifest, manifest={...}`。

| 结构 | 全部字段 | 含义 |
|---|---|---|
| `IncidentMemory` | `id,text,memory_type,verification,confidence,provenance_ids,tags,created_at,expires_at,semantic_key,support_investigation_ids,supersedes_id` | 可检索的领域记忆及生命周期 |
| `MemorySearchResult` | `memory,score,lexical_rank,dense_rank,verification_label` | 排序结果；Qdrant 路径 rank 可为 null |
| `MemoryConsolidationResult` | `memory,conflict_ids`；属性 `requires_human_review` | 合并结果和冲突提示 |

记忆 Qdrant payload 逐项对应 IncidentMemory，并把 tuple 序列化为 list、时间序列化为 ISO 字符串。

### 12.7 持久表全量字段索引

下表列出每个 `ExperimentBase` 记录的全部列。`PK/FK/UQ` 分别表示主键、外键、唯一约束。

| 表/ORM | 全部字段 | 整体含义与关键约束 |
|---|---|---|
| `experiment_users` / `UserRecord` | `id, email, display_name, role, password_hash` | 用户；email UQ；只存密码哈希 |
| `experiments` / `ExperimentRecord` | `id, name, status, primary_metric, scenario_label, public_payload, created_at` | Agent 可见实验；public_payload 结构见 12.5 基础场景 |
| `scenario_truths` / `ScenarioTruthRecord` | `experiment_id, root_cause, recommended_action, split, seed` | 合成隐藏真值；experiment_id PK/FK，禁止装配进上下文 |
| `experiment_metric_windows` / `ExperimentMetricWindowRecord` | `id, experiment_id, sequence, kind, action, control, treatment, created_at` | baseline/post_action 窗口；experiment+sequence UQ |
| `experiment_alerts` / `AlertRecord` | `id, experiment_id, title, severity, status, detected_at` | 调查入口告警 |
| `investigations` / `InvestigationRecord` | `id, alert_id, created_by, status, reasoning_phase, policy, policy_used, degraded, degradation_reason, budget_remaining, version, root_cause, confidence, summary, proposed_action, action_executed, recovery_verified, recalled_memory_ids, created_at, updated_at` | 调查聚合根；version 是乐观锁 |
| `investigation_evidence` / `EvidenceRecord` | `id, investigation_id, evidence_type, source_type, action_name, action_arguments, observation, summary, payload, created_at` | 事实账本；payload 按工具类型解释 |
| `investigation_hypotheses` / `HypothesisRecord` | `id, investigation_id, code, statement, status, confidence, source_decision_id, created_at` | 假设账本 |
| `investigation_model_decisions` / `ModelDecisionRecord` | `id, investigation_id, decision_type, current_focus, reason_summary, tool_name, tool_arguments, expected_signal, supporting_evidence_ids, conflicting_evidence_ids, provider, model, trace_id, attempt_count, request_ids, repair_attempted, error_type, created_at` | 模型决策与传输 metadata |
| `investigation_context_snapshots` / `ContextSnapshotRecord` | `id, investigation_id, decision_id, sequence, payload, created_at` | 决策输入快照；investigation+sequence UQ；payload 内 `persistence_metadata.digest/serialized_characters` |
| `investigation_steps` / `InvestigationStepRecord` | `id, investigation_id, sequence, phase, action, arguments, observation, evidence_id, cost, budget_remaining, batch_id, created_at` | 工具轨迹；investigation+sequence UQ |
| `approval_requests` / `ApprovalRequestRecord` | `id, investigation_id, action, status, requested_by, decided_by, comment, created_at, updated_at` | 一次调查至多一个审批 |
| `action_executions` / `ActionExecutionRecord` | `id, approval_id, investigation_id, action, status, result, executed_at` | 一个审批至多一个执行；result 见 11.3 |
| `investigation_events` / `InvestigationEventRecord` | `id, event_key, investigation_id, event_type, payload, created_at` | 持久事件；event_key UQ |
| `outbox_events` / `OutboxEventRecord` | `id, aggregate_id, event_type, payload, status, attempts, last_error, created_at, locked_at, published_at` | 至少一次派发状态与 lease |
| `incident_memories` / `IncidentMemoryRecord` | `id, fingerprint, investigation_id, text, memory_type, verification, confidence, provenance_ids, tags, created_at, expires_at, semantic_key, support_count, support_investigation_ids, supersedes_id, revision, indexed_revision, indexed_at` | MySQL 权威记忆；fingerprint UQ |
| `memory_conflicts` / `MemoryConflictRecord` | `id, memory_id, conflicting_memory_id, status, created_at` | verified/stable 语义冲突；pair UQ |
| `evaluation_runs` / `EvaluationRunRecord` | `id, policy_version, data_split, episodes, synthetic_data, training, metrics, superiority_claim, artifact_uri, created_at` | 离线评估元数据；不代表线上成效 |
| `investigation_feedback` / `InvestigationFeedbackRecord` | `id, investigation_id, actor_id, confirmed_root_cause, rating, comment, created_at` | 人工反馈 |
| `idempotency_records` / `IdempotencyRecord` | `id, actor_id, idempotency_key, operation, resource_id, created_at` | actor+key+operation UQ |

### 12.8 事件、Outbox、审批、动作与 readiness 字段

| 结构 | 字段 | 含义 |
|---|---|---|
| `StreamEvent` | `id,event_type,payload` | SSE/Redis 事件；id 来自 MySQL |
| `ReadinessReport` | `ready,checks` | 总状态和 `database/queue/model/runbook` 子状态；值 ready/unavailable/not_required |
| `ActionExecutionResult` | `action,investigation_id,executed,online_impact,gateway,experiment_id,before_window_id,after_window_id` | 动作网关回执 |
| `RecoveryVerificationResult` | `investigation_id,recovered,source,before,after` | 独立恢复判断 |
| `ConversionComparison` | `control_rate,treatment_rate,absolute_change,relative_change,z_score,p_value,significant` | 两比例比较 |
| `SampleRatioResult` | `control_share,treatment_share,chi_square,p_value,mismatch` | SRM 检验 |

事件 payload 的已知键按事件类型如下；未列出的自由文本仍视为数据而非指令：

| 事件 | payload 键 |
|---|---|
| `investigation.started` | `policy_requested,status,reasoning_phase,budget` |
| `tool.completed` | `sequence,phase,action,observation,evidence_id,evidence_type,knowledge_versions,budget_remaining,batch_id,reasoning_phase` |
| `hypothesis.updated` | `hypothesis_id,code,status,confidence` |
| `model.decision` | `decision_id,decision_type,provider,model,trace_id,attempt_count,request_ids,repair_attempted,error_type` |
| `policy.degraded` | `requested,used,reason`（兼容/IQL 路径使用；生产 LLM 异常通常是 needs_human） |
| `approval.requested` | `approval_id,action,status,reasoning_phase` |
| `approval.approved` | `approval_id,action,status,reasoning_phase` |
| `approval.rejected` | `approval_id,comment,status,reasoning_phase` |
| `approval.executed` | `approval_id,action,online_impact,status,reasoning_phase` |
| `investigation.completed` | `root_cause,confidence,action_executed,recovery_verified?,status,reasoning_phase` |
| `investigation.needs_human` | `reason,reasoning_phase` |
| `feedback.recorded` | `feedback_id,rating,confirmed_root_cause,comment_treated_as_untrusted_data` |

读这一章时应从“结构整体用途”进入，再逐字段追到生成位置；不要因为两个字段都叫 `status`
就认为它们共享同一个状态机，例如 investigation、approval、outbox 和 memory 的 status 各有不同语义。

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
