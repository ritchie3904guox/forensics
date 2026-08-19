# Forensics

[English](README.md) | 简体中文

Forensics 是面向在线实验事故的可审计、LLM-first 调查服务。确定性 PreflightInspector 完成强制预检，独立 Planner 在受治理的只读工具目录中自适应选择下一次观测，系统持久化证据与假设，独立 Finalizer 再决定提出受控动作建议，还是安全进入 `needs_human`。Planner 与 Finalizer 分别接收按角色裁剪的上下文，Finalizer 的必需证据不会被静默省略。生产路径要求模型可用且离线 Runbook 索引已通过校验；模型或证据失败不会悄悄切换成启发式诊断。FastAPI 同时提供 API、Prometheus 指标和内置的角色化调查控制台。

## 解决的问题

实验告警出现后，分析人员通常要在指标、分群、事件漏斗、日志、Trace、发布元数据、数据质量、库存信号和 Runbook 之间来回取证。本项目把这套工作变成有预算、有证据、有审计轨迹的调查循环，并明确四条边界：

- LLM 负责推理和选择观测工具，不直接执行生产变更；
- 工具必须注册、参数化、只读，并声明成本与超时；
- 结论必须引用已持久化证据，冲突证据不得被摘要掩盖；
- 暂停或回滚只是建议，必须由有权限的审批人单独确认。

仓库内置正常波动、样本比例失衡、Android 支付回归、渠道结构变化、埋点丢失和库存耗尽六类合成场景。隐藏根因只供离线评测使用，不进入运行时 Prompt、工具响应、记忆或证据。

## 运行时闭环

```text
告警 -> 持久化 Outbox -> Celery Worker -> 确定性 PreflightInspector
     -> Planner 角色上下文
     -> LLM Planner -> 一个注册的只读工具 -> 持久化 Checkpoint
     -> 证据账本
     -> 更新假设 -> 在预算内继续
     -> 独立 LLM Finalizer -> 持久化 Checkpoint -> 证据门
     -> needs_human | completed | awaiting_approval
     -> 显式审批 -> 动作执行器 -> 恢复验证
     -> 人工反馈 -> 经审核的事故记忆
```

调查不是固定步骤列表。它会因证据充分、预算耗尽、模型响应无效、依赖不可用或安全边界而停止。`model_decisions`、工具调用、证据、假设、预算、审批和恢复验证都会持久化，并通过 SSE 推送与续传。LLM 路径会在 `planner_decided`、`tool_completed` 和 `finalizer_decided` 阶段保存 checkpoint；Worker 重试时复用已完成工作，不重复调用工具，也不重复扣减预算。

## 核心设计边界

- **生产 LLM-first：** 使用 `AGENT_POLICY=llm` 和 `LLM_REQUIRED=true`。传输重试耗尽、JSON/Schema 非法、Runbook 不可用或结论无证据时，系统返回 readiness 失败或 `needs_human`。
- **Runbook 离线发布：** 版本化 Markdown 使用 BGE-M3 稠密向量和 BM25 稀疏向量，在 Qdrant 影子 collection 中完成构建与校验，最后原子切换 `forensics_runbooks` alias。
- **最小工具目录：** 运行时只开放八个受治理的只读调查工具。审批、暂停、回滚、终结和转人工是工作流状态，不是模型可选择的工具。
- **真值隔离：** 合成数据隐藏根因不会进入调查上下文。
- **持久化异步流程：** MySQL 保存领域状态、Outbox 和版本化调查 checkpoint；Redis/Celery 使用延迟确认和 Worker 丢失重试执行调查；SSE 通过 `Last-Event-ID` 重放事件。
- **保守的实验策略：** IQL 只研究工具选择，复用相同状态和动作掩码，并以安全转人工结束；它不负责生产根因推断或动作执行。

规范性边界见 [LLM-first ADR](docs/architecture-decisions/2026-08-08-llm-first-agent-boundaries.md) 和 [设计规格](docs/superpowers/specs/2026-08-08-forensics-llm-first-agent-design.md)。

## 技术栈

- Python 3.11+、FastAPI、Pydantic v2
- SQLAlchemy、Alembic、MySQL 8.4
- Celery、Redis
- Qdrant、BGE-M3、BM25
- OpenAI-compatible 模型传输，当前配置提供商为 DeepSeek
- 部署栈预置 MinIO 作为对象存储集成边界；默认 Forensics API 尚未开放资产上传路由
- Nginx 单 VM 网关与 SSE 代理
- PyTorch 以及可选的 PEFT 对齐实验
- Prometheus 指标和结构化 JSON 日志

## Docker 快速启动

这条路径启动 LLM-first 服务，需要 Docker Compose、可访问模型端点的网络以及真实 API Key。

```bash
git clone <repository-url> forensics
cd forensics
cp .env.example .env
```

至少修改：

```dotenv
DEMO_MODE=true
SYNTHETIC_SEED_ON_START=true
AGENT_POLICY=llm
LLM_REQUIRED=true
LLM_PROVIDER=deepseek
LLM_MODEL=deepseek-chat
LLM_API_KEY=替换为真实密钥
JWT_SECRET=替换为至少32字符的随机值
RUNBOOK_REQUIRED=true
RUNBOOK_ALIAS=forensics_runbooks
```

必须先启动中间件、迁移数据库并发布 Runbook alias，再启动 API 和 Worker：

```bash
docker compose build
docker compose up -d mysql redis minio minio-init qdrant
docker compose run --rm migrate
docker compose run --rm --no-deps runtime-api python -m app.commands.index_runbooks \
  --qdrant-url http://qdrant:6333 \
  --alias forensics_runbooks
curl -fsS http://127.0.0.1:6333/collections/forensics_runbooks
docker compose up -d runtime-api
curl -fsS http://127.0.0.1:8001/readyz
```

访问 `http://127.0.0.1:8001`。首次索引可能需要下载 embedding 模型，耗时取决于网络和 CPU。`/healthz` 只代表进程存活；部署是否可接收调查必须以 `/readyz` 为准。

仓库提供的 `.env.example` 默认选择隔离演示模式：自动生成合成用户与数据、在 API 进程内派发 Outbox，并使用确定性的进程内记忆索引。若要验证接近生产的异步路径，请设置 `DEMO_MODE=false`，保持 MySQL、Redis、Qdrant 可用，并执行 `docker compose up -d runtime-api worker`。`SYNTHETIC_SEED_ON_START` 与演示模式相互独立，非测试环境应关闭。

当 `SYNTHETIC_SEED_ON_START=true` 时，演示账号如下：

| 角色 | 邮箱 | 密码 |
|---|---|---|
| Operator | `operator@demo.local` | `demo123` |
| Analyst | `analyst@demo.local` | `demo123` |
| Approver | `approver@demo.local` | `demo123` |

服务一旦离开隔离演示环境，应改用真实身份系统并轮换全部默认密钥。

## 本地开发

使用 Python 3.11 或更高版本创建虚拟环境：

```bash
python -m venv .venv
source .venv/bin/activate             # Windows PowerShell：.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -e ./backend
```

生产形态的本地运行仍需 MySQL、Redis、Qdrant、已发布的 alias 和 LLM Key。在 `backend/` 下分别运行：

```bash
alembic -c alembic.ini upgrade head
python -m app.commands.index_runbooks --qdrant-url http://127.0.0.1:6333
python -m uvicorn app.main:app --host 0.0.0.0 --port 8001
celery -A app.worker_entrypoint:celery_app worker --loglevel=INFO --concurrency=2
```

单元测试会注入或替换模型、Qdrant、队列和存储边界。这说明代码可测试，不代表生产调查可以在缺少必要依赖时完整运行。

## 调查操作流程

1. 使用 Analyst 登录并选择告警。
2. 携带唯一 `Idempotency-Key` 创建调查。
3. 观察 Planner 决策、活动假设、证据引用、成本和剩余预算。
4. 若状态为 `needs_human`，查看 `needs_human_reason` 和模型/依赖 Trace；系统没有伪造结论。
5. 若状态为 `awaiting_approval`，由 Approver 独立检查证据与动作建议。
6. 审批后核对 `action_executed` 和 `recovery_verified`，再提交确认反馈。

若 Celery Worker 在 LLM 调查期间丢失，重试的 Outbox 任务会读取最新持久化 checkpoint；已完成的工具观测、模型决策和预算消耗会被复用，而不是重新执行。

完整 API 示例见[用户手册](docs/user-manual.md)。Linux 服务部署见[服务器部署指南](docs/server-deployment.md)，Windows 宿主机加隔离 Linux VM 的逐命令 Runbook 见[单 VM 部署方案](docs/single-vm-deployment.md)。

## 策略与学习模式

| 模式 | 用途 | 生产结论权限 |
|---|---|---|
| `llm` | 主自适应调查路径 | 只有通过证据门才可终结 |
| `iql` | 离线/受控的工具选择研究 | 安全 `needs_human`，无根因与动作权限 |
| `heuristic` | 兼容性测试和历史基线 | 不是生产自动降级路径 |

对齐脚本默认只校验 Planner/Finalizer 数据 Schema；训练必须显式开启，制品位于运行时代码之外。IQL 默认同样只做 Schema dry-run，真实训练需要显式参数与兼容 checkpoint。任何训练命令都不会放宽运行时安全边界。

```bash
python experiments/tool_use_alignment/generate_data.py --seed 42 --validate
python experiments/tool_use_alignment/evaluate.py
cd backend
python -m scripts.train_iql
```

前两条命令只生成并校验与运行时 Schema 对齐的 SFT/DPO 数据，不执行训练。IQL 命令只有显式加入 `--train` 才会训练。安装 `backend[training]` 后，可分别显式运行 `experiments/tool_use_alignment/train_sft.py` 和 `train_dpo.py` 进行可选模型训练。

数据字段、DPO 拒绝类型、IQL 状态编码、动作掩码和 checkpoint 兼容规则详见[技术学习资料](docs/project-technical-reference.md)。

## 可复现基准测试

当前 benchmark 包注册了 13 条轨道，覆盖工具授权、证据终结、完整编排、安全、上下文压缩、Runbook RAG、生命周期记忆、模型传输、恢复验证、对齐、IQL、运行时幂等/SSE 续传和 durable checkpoint 恢复。默认套件使用生产组件配合确定性合成输入或 fake transport；真实 LLM、Qdrant/BGE-M3 和训练后模型使用独立命令，结果不能与确定性分数混为一谈。

安装 backend 后，在仓库根目录运行快速确定性套件：

```bash
python -m benchmarks.forensics.cli generate --profile quick --run-id local-quick
python -m benchmarks.forensics.cli run --profile quick --all --run-id local-quick
python -m benchmarks.forensics.cli report --run-id local-quick
```

生成数据和报告位于 Git 忽略的 `artifacts/benchmarks/`。执行模式、限制和 live 命令见[基准复现手册](docs/benchmarks/README.md)，版本化结果位于 `docs/benchmarks/`。

## 主要 API

- `GET /healthz`：进程存活
- `GET /readyz`：数据库、队列、模型和 Runbook 就绪性
- `GET /metrics`：Prometheus 指标
- `POST /api/v1/auth/login`
- `GET /api/v1/auth/me`
- `GET /api/v1/experiments`、`/api/v1/alerts`、`/api/v1/evaluations`
- `POST /api/v1/alerts/{alert_id}/investigations`
- `GET /api/v1/investigations/{id}`
- `GET /api/v1/investigations/{id}/events`
- `POST /api/v1/approvals/{approval_id}/decision`
- `POST /api/v1/investigations/{id}/feedback`
- `POST /api/v1/demo/reset`：仅 Approver 可调用，并且只在演示模式开放

## 仓库结构

```text
backend/app/                 运行时、Schema、服务、工具和策略
backend/runbooks/v1/         版本化 Runbook 源文件
backend/alembic/             数据库 migration
backend/tests/               单元、契约、集成和部署测试
benchmarks/forensics/        确定性与 live benchmark runner
experiments/                 离线 IQL 与 SFT/DPO 研究流程
deploy/single-vm/            加固 Compose、Nginx、检查和备份脚本
docs/                        架构、学习、运维与决策文档
specs/workflows/             工作流契约
artifacts/                   生成报告、模型与 checkpoint（Git 忽略）
```

## 测试

```bash
python -m pytest -q backend/tests
python -m compileall backend/app benchmarks/forensics
docker compose config --quiet
git diff --check
```

真实 Qdrant 与真实模型验收需要外部服务和凭据，因此采用显式启用方式。单元测试通过本身不是生产部署结论。

## 当前限制

- 当前事故来自合成实验，不包含生产遥测连接器。
- 审批后的动作执行器仍是受控演示边界，生产接入前需连接组织自己的变更系统。
- MinIO 已作为对象存储边界部署，但默认 `app.main` 入口没有资产上传 API。
- Runbook 建索引和模型调用需要仓库外的网络与计算资源。
- 确定性、真实模型、真实服务、训练策略和训练模型 benchmark 的含义不同；版本化报告只是特定环境快照，不构成生产准确率保证。
- 多节点高可用、企业身份、Secret Manager 和灾难恢复仍需继续建设。

## 文档

- [完整项目学习指南](docs/complete-project-learning-guide.md)：从业务、数据链路到源码和字段字典的系统教材。
- [系统架构](docs/architecture.md)
- [技术学习资料](docs/project-technical-reference.md)
- [用户手册](docs/user-manual.md)
- [合成数据卡](docs/synthetic-data-card.md)
- [开发历史](docs/development-history.md)
- [服务器部署指南](docs/server-deployment.md)
- [单 VM 部署方案](docs/single-vm-deployment.md)
- [基准复现手册](docs/benchmarks/README.md)
