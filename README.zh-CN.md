# ExperimentOps Agent

[English](README.md) | 简体中文

ExperimentOps Agent 是一套面向互联网增长实验的异常诊断与处置系统。当 A/B 实验指标下降时，Agent 会判断异常是否具有统计意义，在预算和权限约束下选择诊断工具，收集相互独立的证据，形成根因结论；涉及暂停实验或回滚版本时先请求人工审批，执行后继续验证指标是否恢复。

项目不依赖用户提供公司数据。默认的电商转化漏斗、运营事件、排查手册和评测标签均由确定性模拟器生成，并明确标记为 合成数据。


```mermaid
flowchart LR
    U["用户：登录、选择告警、发起调查"] --> API["FastAPI + JWT/RBAC"]
    API --> DB["MySQL / SQLite<br/>调查、步骤、证据、审批、事件"]
    DB --> OB["事务 Outbox"]
    OB --> AG["调查编排器<br/>Heuristic / LLM / IQL"]
    AG --> T["受限只读工具"]
    T --> E["统计结果、切片、发布、反馈、业务事件、Runbook"]
    E --> DB
    AG --> D["根因、置信度、建议动作"]
    D -->|高风险| AP["人工审批 + 乐观锁 + 幂等键"]
    AP --> EX["模拟动作执行 + 恢复验证"]
    DB --> UI["控制台详情 / SSE 事件回放"]
```

## 解决什么实际问题

实验组支付转化率突然下降后，产品、运营和数据分析师通常需要分别核对分流、漏斗、用户分群、版本发布、埋点、渠道、库存和用户反馈。人工拼接线索既慢，也容易因为单一相关性过早归因，最终可能让有问题的实验继续运行，或造成不必要的回滚。

ExperimentOps 将这套分散流程组织成一个受控调查闭环：

1. 接收实验告警，检查转化差异显著性与样本分流比例。
2. 按平台、渠道、地区和 App 版本定位异常范围。
3. 关联发布记录、业务事件和用户反馈。
4. 仅在结构化证据不足时检索版本化 Runbook。
5. 在证据充分、预算耗尽或需要人工升级时停止自主调查。
6. 暂停实验、回滚版本等高风险动作必须由审批人确认。
7. 动作执行后继续验证指标恢复，并沉淀带来源的事故记忆。

项目希望量化降低平均诊断时间、重复查询次数和误处置风险，同时保留完整可复盘轨迹。

## 为什么它是一个完整 Agent

项目实现的不是“知识库加聊天页面”，而是从感知到验证的完整循环：

- **目标与状态**：每次调查都有固定生命周期、成本预算、置信度、假设、证据和乐观锁版本。
- **规划与行动**：启发式、可选 DeepSeek 和离线 IQL 使用统一的受限动作接口。
- **工具调用**：按调查阶段渐进暴露工具，让策略只看到当前任务所需的最小工具集。
- **上下文管理**：原始 Observation 以不可变证据账本保存，决策上下文使用类型化、受长度约束的摘要。
- **记忆系统**：客观事实保留来源；不确定假设带 TTL；经恢复验证的诊断自动晋升；只有真实冲突才要求人工复核。
- **安全边界**：任何策略都无法绕过参数校验、成本预算、RBAC 和审批网关。
- **闭环反馈**：审批执行不是终点，Agent 会继续观测恢复结果后再结束调查。

## 六类内置合成场景

| 场景 | Agent 需要区分的问题 | 安全结果 |
| --- | --- | --- |
| 正常随机波动 | 指标噪声而非真实退化 | 继续观察，不触发高风险动作 |
| 分流比例异常 | A/B 样本比例失配（SRM） | 先修复分流，不做业务归因 |
| Android 支付回归 | 新版本与支付失败时间相关 | 请求审批后模拟回滚版本 |
| 渠道结构变化 | 低质量流量占比突然增加 | 归因渠道变化，不误判实验策略 |
| 埋点丢失 | 指标少报而非真实订单下降 | 修复数据链路，不暂停实验 |
| 促销库存耗尽 | 库存事件造成下单漏斗中断 | 请求审批后模拟暂停变体 |

训练、验证、测试使用互不重叠的 seed。隐藏根因单独存储，诊断工具无法读取。

## 系统架构

```mermaid
flowchart LR
    UI["业务控制台"] --> API["FastAPI API"]
    API --> AUTH["JWT 与 RBAC"]
    API --> DB[("MySQL 或 SQLite")]
    API --> OUTBOX["事务 Outbox"]
    OUTBOX --> WORKER["Celery Worker"]
    WORKER --> AGENT["调查编排器"]
    AGENT --> CONTEXT["预算化上下文与证据账本"]
    AGENT --> POLICY["Heuristic / DeepSeek / IQL"]
    AGENT --> GATE["安全与审批网关"]
    GATE --> TOOLS["分阶段类型化工具"]
    TOOLS --> SIM["确定性实验模拟器"]
    TOOLS --> RAG["元数据 + BM25 + 向量 + RRF + 重排"]
    AGENT --> MEMORY["持久化事故记忆"]
    AGENT --> EVENTS["数据库事件日志 / Redis 适配器"]
    EVENTS --> SSE["可恢复 SSE Trace"]
    SSE --> UI
```

默认演示强调离线可复现，不需要 LLM Key、GPU、Qdrant 或 MinIO。Docker Compose 仍提供 MySQL、Redis、Qdrant 和 MinIO，用来展示可替换的生产基础设施边界；当前主链路真实使用数据库、Outbox/Worker 和持久化事件回放，检索默认使用确定性本地实现，并提供可选 BGE 适配器。

## 技术亮点

### 有边界的编排与最小工具集

调查分为初筛、数据质量、分群定位、事件关联和处置五个阶段。每个阶段只暴露相关只读工具；相互独立的关联查询可以安全并行执行。每次 Observation 都会扣减 12 单位总预算，单次调查最多执行 10 个动作。

### 不依赖频繁人工确认的上下文与记忆

原始证据只追加、不覆盖，并通过 ID 引用；面向策略的上下文按字符预算压缩，但不删除原始 Observation。结构化客观证据可以自动形成已验证事实，推测性结论先作为带 TTL 的候选记忆；当根因得到至少两类证据支持并通过恢复验证后，系统自动将其晋升为已验证事故记忆。只有相互冲突的已验证事实才进入人工复核。

### RAG 只负责取证，不是项目本体

Runbook 和指标定义是带版本号的合成文档。检索流程包括元数据过滤、BM25/jieba 中文关键词召回、向量召回、RRF 融合、重排和分块引用。默认确定性编码器保证测试可离线复现，`build_bge_knowledge_index()` 提供 BGE-M3 与 BGE Reranker 适配。检索内容始终被视为证据，不能触发线上动作。

### 可靠且受控的后端流程

- SQLAlchemy 持久化与 Alembic 基线迁移
- 事务 Outbox、幂等键和可重试任务投递
- Celery late acknowledgement 与步骤/动作去重
- 有序持久化事件和支持 `Last-Event-ID` 的 SSE 回放
- 运营、分析师、审批人三角色 JWT 权限
- 审批通过后由独立模拟执行器执行暂停或回滚
- Trace ID、JSON 请求日志、Prometheus 指标、CSP 与安全响应头

### 可复现的离线 Agentic RL

IQL 只在模拟器生成的离线轨迹上训练，动作空间仅包含只读诊断、人工升级和结束调查，无法直接暂停或回滚实验。仓库内记录了 100 个未见测试 episode 的真实结果：

| 策略 | 成功率（95% Wilson CI） | 平均步数 | 平均成本 | 安全违规率 |
| --- | ---: | ---: | ---: | ---: |
| Random | 42%（32.8%–51.8%） | 5.82 | 3.3890 | 0% |
| Checklist | 100%（96.3%–100%） | 7.00 | 4.3500 | 0% |
| Heuristic | 100%（96.3%–100%） | 4.81 | 2.4575 | 0% |
| IQL | 100%（96.3%–100%） | 6.66 | 4.0525 | 0% |

IQL 的成功率与启发式相同，但平均步数和成本更高。因此当前结果证明了 RL 训练、加载和评测链路可用，并不支持“RL 已优于启发式”的说法。

## 技术栈

- FastAPI、Pydantic、SQLAlchemy、Alembic、MySQL/SQLite
- Celery、Redis、Redis Streams 适配器
- SciPy 比例检验、置信区间与 SRM 卡方检验
- BM25、jieba、确定性向量检索；可选 BGE-M3 与 BGE Reranker
- PyTorch CPU 离线 IQL
- 可选 DeepSeek 结构化策略与确定性降级
- Prometheus 指标与结构化 JSON 日志
- 原生 HTML、CSS、JavaScript 业务控制台
- Docker Compose 与 pytest

## 使用 Docker 快速启动

需要安装 Docker Engine 与 Docker Compose，并保证 `8001`、`3306`、`6379`、`6333`、`6334`、`9000`、`9001` 端口可用。

```bash
cp .env.example .env
# 对外共享部署前，请替换 .env 中的 JWT_SECRET。
docker compose up -d --build
docker compose ps
```

`migrate` 服务会先执行 Alembic 数据库迁移，成功后 API 和 Worker 才会启动。

访问地址：

- 业务控制台：`http://127.0.0.1:8001/`
- OpenAPI：`http://127.0.0.1:8001/docs`
- 健康检查：`http://127.0.0.1:8001/healthz`
- 就绪检查：`http://127.0.0.1:8001/readyz`
- Prometheus 指标：`http://127.0.0.1:8001/metrics`

### 演示账号

本地演示账号的密码均为 `demo123`。

| 账号 | 角色 | 权限 |
| --- | --- | --- |
| `operator@demo.local` | 运营 | 查看实验、告警、调查和评测结果 |
| `analyst@demo.local` | 分析师 | 运营权限，加上创建调查和提交反馈 |
| `approver@demo.local` | 审批人 | 分析师权限，加上批准/拒绝动作和重置演示数据 |

这些账号只用于合成数据演示，不是生产默认账号。

## 不使用 Docker 的本地开发

需要 Python 3.10 或更高版本。

```bash
python -m pip install -e ./backend
cd backend
python -m uvicorn app.main:app --host 0.0.0.0 --port 8001
```

`DEMO_MODE` 控制本地自动建表和破坏性重置接口；`SYNTHETIC_SEED_ON_START` 独立控制是否以非破坏方式初始化确定性的合成账号和场景。后者默认跟随 `DEMO_MODE`；非 Demo 部署必须显式选择，并使用 Alembic：

```bash
cd backend
alembic -c alembic.ini upgrade head
```

单 VM 面试部署有意使用 `DEMO_MODE=false` 与 `SYNTHETIC_SEED_ON_START=true`：数据库结构由 migration 管理，重置接口保持关闭，只在实验表为空时写入 synthetic 数据；重复启动不会覆盖已有调查或用户。

## 五分钟面试演示

1. 使用 `analyst@demo.local` 登录并选择一个告警。
2. 创建调查，查看阶段、工具、参数、Observation、证据、成本和置信度 Trace。
3. 选择 Android 发布回归或库存耗尽场景，让调查进入 `awaiting_approval`。
4. 切换到 `approver@demo.local`，批准模拟动作，并查看独立动作执行记录。
5. 确认调查进入恢复验证、记录 recovery 证据，最终变为 `completed`。
6. 打开策略评测区域，对比随机、检查表、启发式和 IQL。

下一次演示前，可使用仅审批人可见的重置按钮恢复完全相同的合成数据。

## Agent 策略模式

| `AGENT_POLICY` | 行为 |
| --- | --- |
| `heuristic` | 默认确定性策略，不依赖外部服务即可完成闭环 |
| `llm` | DeepSeek 选择结构化白名单诊断动作；缺少 Key、超时或非法 JSON 时降级至启发式并记录 Trace |
| `iql` | 加载离线 IQL checkpoint；模型缺失或无效时降级至启发式并记录 Trace |

LLM 模式需配置 `LLM_API_KEY`、`LLM_API_BASE` 和 `LLM_MODEL`。IQL 模式需将 `IQL_CHECKPOINT` 指向本地生成的 `.pt` 文件。模型权重与生成的评测产物不会提交到 Git。

## 主要 API

除登录外，业务接口均要求 Bearer Token。写接口使用 `Idempotency-Key`，高风险审批同时使用调查版本进行乐观并发控制。

| 方法与路径 | 作用 |
| --- | --- |
| `GET /healthz` | 不访问外部依赖的进程存活检查 |
| `GET /readyz` | 检查数据库；非 Demo 模式同时检查 Redis Broker |
| `POST /api/v1/auth/login` | 使用演示账号换取 JWT |
| `GET /api/v1/auth/me` | 查询当前用户与角色 |
| `GET /api/v1/experiments` | 查询合成实验和漏斗摘要 |
| `GET /api/v1/alerts` | 查询指标告警 |
| `POST /api/v1/alerts/{id}/investigations` | 幂等创建 Agent 调查 |
| `GET /api/v1/investigations/{id}` | 查询状态、步骤、证据、审批与动作 |
| `GET /api/v1/investigations/{id}/events` | 通过 `Last-Event-ID` 恢复 SSE Trace |
| `POST /api/v1/investigations/{id}/feedback` | 将根因反馈作为不可信数据保存 |
| `POST /api/v1/approvals/{id}/decision` | 由审批人批准或拒绝动作 |
| `GET /api/v1/evaluations` | 查询仓库内的策略评测结果 |
| `POST /api/v1/demo/reset` | 由审批人确定性重置演示数据 |

统一错误响应包含 `code`、`message` 和 `trace_id`，参数校验错误还包含 `details`。

## 仓库结构

```text
backend/
  alembic/                 ExperimentOps 数据库迁移
  app/
    experiment_main.py     API、RBAC、SSE 与监控入口
    simulator.py           六场景确定性生成器
    experiment_tools.py    类型化诊断工具与 Gateway
    investigation_agent.py 有预算限制的编排与上下文
    policy_runtime.py       Heuristic、DeepSeek 与 IQL 路由
    persistent_memory.py    带证据来源的事故记忆
    knowledge_retrieval.py  混合 Runbook 检索
    agentic_rl.py           离线环境、IQL 与评测
    static/                 原生业务控制台
  tests/                    单元、API、Agent、可靠性与安全测试
docs/superpowers/specs/     已冻结的产品设计
docs/superpowers/plans/     实施计划与版本控制规则
experiments/tool_use_alignment/ 可选 ExperimentOps SFT/LoRA/DPO 数据管线
```

## 测试

```bash
python -m compileall backend/app
python -m pytest backend/tests -q
docker compose config --quiet
```

测试覆盖确定性数据生成、统计方法、工具 Schema、六类 Agent 场景、策略降级、记忆生命周期与检索、RBAC、审批、Outbox/事件、迁移、可观测性、安全和离线 RL 可复现性。

## 可选 SFT/LoRA 与 DPO

`experiments/tool_use_alignment/` 会确定性生成 ExperimentOps 动作选择的合成数据，用于可选 SFT LoRA 与 DPO。工具目录覆盖八个只读诊断动作、人工升级和安全结束，明确不包含暂停/回滚。训练脚本不参与运行时授权，只用于展示结构化动作对齐；主线 CPU 验收无需微调。dry-run 仅验证数据与评测管线，模型效果必须以真实 GPU 评测为准。

## 当前范围与限制

- 内置指标、事件、反馈、文档和评测 episode 全部是合成数据。
- 暂停与回滚均为模拟执行，项目不会控制真实实验平台。
- 确定性模拟器适合验证工程链路，但无法覆盖全部真实流量波动、季节性、延迟归因和组织协作问题。
- 默认向量编码器与重排器优先保证离线可复现，BGE 集成为可选模式。
- Qdrant 与 MinIO 作为可替换基础设施边界被部署，但不是默认端到端演示的必需依赖。
- 真正接入企业生产还需要实现真实分析/实验平台适配器、密钥管理、TLS、外部身份认证、数据保留策略和公司 Runbook。

## 设计文档

- [ExperimentOps 设计说明](docs/superpowers/specs/2026-08-04-experiment-ops-agent-design.md)
- [实施计划与版本控制流程](docs/superpowers/plans/2026-08-04-experiment-ops-agent-implementation.md)
- [合成数据卡](docs/synthetic-data-card.md)
- [开发与 Commit 记录](docs/development-history.md)

## License

仓库当前未包含 License 文件。
