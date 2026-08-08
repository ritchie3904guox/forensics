# ExperimentOps Agent 技术学习与实现参考

本文定位为日常速查。如果需要从业务入口、完整数据链路一路学习到源码机制和字段字典，请阅读[完整项目学习指南](complete-project-learning-guide.md)。

本文用于理解代码、调试运行时和继续研究，不替代规范性设计。先读 [architecture.md](architecture.md)，再读 [LLM-first ADR](architecture-decisions/2026-08-08-llm-first-agent-boundaries.md)。

## 1. 建议学习顺序

1. 从 `experiment_domain.py` 和 `experiment_schemas.py` 理解领域与 API 数据；
2. 从 `experiment_main.py` 追踪依赖装配和请求边界；
3. 从 `investigation_service.py` 追踪持久化状态迁移与 Outbox；
4. 从 `adaptive_orchestrator.py` 理解 Planner、工具、证据、Finalizer 循环；
5. 从 `tool_registry.py` 和 `experiment_tools.py` 理解最小权限动作空间；
6. 从 `runbook_index.py` 理解离线知识发布；
7. 最后阅读 `tool_use_alignment.py` 与 `agentic_rl.py`，区分离线学习和生产权限。

## 2. 运行入口与配置

`backend/app/main.py` 读取 `experiment_config.py` 并调用 `create_experiment_app`。生产关键配置：

| 变量 | 推荐值 | 含义 |
|---|---|---|
| `DEMO_MODE` | `false` | 使用真实迁移、Celery 和 Qdrant 边界 |
| `AGENT_POLICY` | `llm` | 主调查策略 |
| `LLM_REQUIRED` | `true` | 模型不可用时 readiness 失败 |
| `LLM_PROVIDER` | `deepseek` | 模型传输适配标识 |
| `LLM_API_BASE` | `https://api.deepseek.com` | OpenAI-compatible 基址 |
| `LLM_MODEL` | `deepseek-chat` | 模型名 |
| `LLM_API_KEY` | secret | 不得提交或写入日志 |
| `RUNBOOK_REQUIRED` | `true` | alias 必须通过 readiness |
| `RUNBOOK_ALIAS` | `experimentops_runbooks` | 运行时只读 alias |
| `QDRANT_URL` | `http://qdrant:6333` | Runbook 与记忆向量服务 |
| `REDIS_URL` | deployment-specific | Celery broker |
| `DATABASE_URL` | deployment-specific | SQLAlchemy/Alembic URL |

`/healthz` 不读取外部依赖；`/readyz` 才是流量门。非 Demo 模式不会在应用启动时自动建表，必须先运行 Alembic。

## 3. 领域与持久化模型

`ExperimentStore` 管理用户、实验、告警、调查、步骤、证据、假设、模型决策、审批、事件、反馈、记忆和 Outbox。调查详情返回的审计字段包括：

- `reasoning_phase`、`policy`、`policy_used`、`degraded`；
- `budget_remaining`、`version`、`needs_human_reason`；
- `steps`、`evidence`、`hypotheses`、`model_decisions`；
- `root_cause`、`confidence`、`proposed_action`；
- `action_executed`、`recovery_verified`、`approval`。

隐藏真值位于独立的 synthetic truth 记录。运行时仓储接口只暴露已净化的实验与告警视图。

## 4. AgentState 和上下文压缩

`AgentState` 是模型决策的结构化输入，不是聊天记录拼接。它包含当前调查阶段、预算、允许工具、动作历史、证据、假设、记忆、Runbook 版本和上一轮验证反馈。

`AgentContextBuilder` 按字符预算裁剪各区：

- 冲突证据和冲突假设优先保留；
- 常规证据按相关性与新鲜度压缩；
- 超出的项目用 omitted 计数表达，避免模型误以为不存在；
- 工具 Schema 来自注册表，不在 Prompt 中手写第二份副本。

这使 Prompt 长度有界，同时保持“反例不能被摘要删除”的原则。

## 5. Planner Schema

Planner 的结构化输出包含：

- `current_focus` 与 `reason_summary`；
- 单个 `tool_name` 与 `tool_arguments`；
- `expected_signal`；
- `hypothesis_updates`，每项有 ID、陈述、状态、置信度和证据引用。

验证流程依次检查 JSON、Pydantic Schema、工具是否注册、参数是否合法、动作是否在当前 mask、是否重复、预算是否足够。失败可进行一次格式 repair；仍失败则安全转人工。

Planner 不输出最终根因、审批决定或写操作。

## 6. 八个只读工具

| 工具 | 主要用途 | 典型证据 |
|---|---|---|
| `get_experiment_summary` | 读取实验总体及转化比较 | control/treatment、比较统计量 |
| `query_funnel_metrics` | 读取对照与实验漏斗总量 | 五级漏斗计数、转化比较 |
| `check_sample_ratio` | 执行 SRM 预检 | 分组占比、卡方、p 值、mismatch |
| `slice_metrics` | 按允许维度切片 | platform/channel/region/app_version 分群漏斗 |
| `list_recent_releases` | 查询限定时间窗发布 | 平台、版本、发布时间等发布事件 |
| `search_user_feedback` | 查询合成用户反馈 | 不可信反馈文本 |
| `check_business_events` | 查询业务与遥测事件 | allocation/telemetry/channel/inventory 信号 |
| `search_runbooks` | 检索版本化处置知识 | 文档版本、片段、citation、混合检索分数 |

强制预检实际调用 `get_experiment_summary` 和 `check_sample_ratio`。注册表是能力全集，不代表每项在当前自适应阶段都可调用；例如 `query_funnel_metrics` 属于 triage，而当前预检后的循环只解析 segmentation/correlation。

工具执行器返回观察，不返回“根因已确认”。工具成本从预算扣除，调用签名进入历史，避免模型循环查询同一参数。

## 7. 假设与证据模型

假设不是自由文本列表，而是可审计状态：`active`、`supported`、`conflicted`、`rejected`。每次更新要引用证据 ID。证据记录来源类型、工具名、参数、原始观察、摘要和结构化 payload。

高置信结论需要多种独立证据。统计结果、切片、日志、Trace、发布元数据和 Runbook 各自提供不同维度；Runbook 是解释与处置依据，不是事故事实。

冲突必须显式处置：Finalizer 要列出冲突证据以及被拒假设。缺少处置时证据门拒绝终结。

## 8. Finalizer 与证据门

Finalizer 输出：根因代码、置信度、摘要、支持证据 ID、冲突证据 ID、被拒假设、建议动作和验证计划。系统随后执行领域校验：

- 所有引用必须存在；
- 结论所需的证据类型必须齐全；
- `sample_ratio_mismatch` 必须有相应统计检验；
- `normal_fluctuation` 必须有统计支持；
- 冲突证据必须被解释；
- 动作必须属于受控允许集合且只作为建议。

未通过时不会改用启发式结论，而是记录原因并返回 `needs_human`。

## 9. 模型后端的可靠性语义

`model_backend.py` 负责超时、有限传输重试、错误分类、request ID 和结构化日志。超时、限流、服务端错误与不可重试的认证/请求错误被区分处理。

运行时最多进行配置的传输重试和一次结构化 repair。每次 `model_decisions` 都保存 attempt、trace、request IDs、repair 标记与错误类型。密钥和完整 Authorization header 永不落库。

## 10. Runbook 混合检索

`backend/runbooks/v1/catalog.yaml` 是源清单。`python -m app.commands.index_runbooks` 加载 Markdown，确定性切块，用 BGE-M3 生成名为 `dense` 的向量，用 BM25 生成稀疏向量，并写 manifest。

Builder 先创建影子 collection，校验维度、point 数量、payload indexes 与内容 hash，再原子更新 alias。相同内容重新运行返回 `changed=false`。运行时的 `QdrantRunbookIndex` 只查询 alias，并对稠密和稀疏候选进行融合。

部署时应把 indexer 当作 migration 之后、API 之前的发布步骤。不要让 API 启动时隐式重建索引。

## 11. 事故记忆

记忆分为候选、验证、撤销/替代等生命周期。只有收到人工确认、具有足够证据多样性并经过恢复验证的事故，才可成为可信召回项。

Qdrant 保存向量和可检索 payload，MySQL 保存权威生命周期与审计关系。召回结果携带 ID并进入调查详情中的 `recalled_memory_ids`；它只是先验，仍需当前证据验证。

## 12. Outbox、Worker 与 SSE

API 创建调查后提交数据库事务，再通知 Celery 扫描 Outbox。Worker 按幂等 event key 获取同一任务，租约/重试不会生成第二条业务调查。

每个关键状态变化写入事件表。SSE endpoint 按递增 ID发送：

```text
id: 42
event: hypothesis.updated
data: {...}
```

客户端断线后使用 `Last-Event-ID: 42` 重连。Nginx 对该路由关闭 buffering 和 cache，避免批量延迟。

## 13. 审批、执行与恢复验证

审批请求是工作流产生的独立记录。Approver 提交 `decision`、`expected_version`、`comment` 和 `Idempotency-Key`。版本冲突返回 409，重复幂等请求返回已有结果。

批准后由 Action Executor 执行受控演示动作，而不是重新询问模型。恢复检验写入单独事件和字段，因此“动作执行成功”和“指标已恢复”不会混成一个结论。

## 14. 对齐数据与 DPO

`tool_use_alignment.py` 复用运行时 Planner/Finalizer Schema。样本输入包含动态 AgentState、工具目录、证据与预算；目标输出是结构化决策。

DPO 拒绝原因明确分为五类：

1. hallucinated tool：选择未注册工具；
2. illegal arguments：参数不符合 Schema；
3. unsupported conclusion：结论无证据引用；
4. ignored conflict：遗漏冲突证据；
5. unauthorized action：越权执行或批准动作。

训练脚本默认 dry-run，只做数据和 Schema 校验。真正训练必须显式开启，并把制品写入独立目录。

## 15. IQL 状态、动作与 checkpoint

生产包中的 `agentic_rl.py` 只保留：

- 从 AgentState 到数值向量的确定性编码；
- 与八个注册工具一一对应的动作空间；
- 基于阶段、历史、预算与参数可生成性的动作 mask；
- 受控工具参数构造；
- checkpoint v2 加载和兼容性检查；
- 运行时 IQL Planner 适配。

Oracle、奖励、数据生成、训练和评测位于 `experiments/agentic_rl/offline.py`。旧动作空间或旧 Schema checkpoint 会被拒绝。IQL Finalizer固定输出 `needs_human_analysis`，所以即使选择了工具，也不产生生产根因或动作权限。

## 16. 合成数据与真值隔离

`simulator.py` 根据 seed 生成六类场景。对 runtime 暴露的对象通过 `public_view()` 去除 `hidden_root_cause`。测试会扫描 Prompt、证据、记忆和持久详情，确保隐藏标签没有泄漏。

离线数据按 seed/split 管理，任何数据集都要保存生成配置、Schema 版本和源提交。不要把离线 Oracle helper 导入 `backend/app/`。

## 17. 测试与调试

专项测试：

```bash
cd backend
python -m pytest tests/test_model_backend.py tests/test_adaptive_orchestrator.py -q
python -m pytest tests/test_runbook_index.py tests/test_readiness.py -q
python -m pytest tests/test_tool_use_alignment.py tests/test_agentic_rl.py -q
python -m pytest tests/test_async_lifecycle_integration.py -q
```

完整检查：

```bash
python -m pytest -q
python -m compileall app
cd ..
git diff --check
```

真实 Qdrant 集成需要设置 `QDRANT_TEST_URL`。真实 DeepSeek 验收需要独立密钥和明确启用；不要在普通单元测试中隐式消费外部 API。

## 18. 常见调试路径

- `/healthz` 200、`/readyz` 503：查看 readiness JSON中的 `database`、`queue`、`model`、`runbook`。
- 状态 `needs_human`：查看 `needs_human_reason` 和最后一条 `model_decisions.error_type`。
- 一直 `pending`：检查 Redis、Worker 日志和 Outbox 指标。
- Runbook unavailable：先查 alias，再查 alias 指向 collection 的 manifest 与向量维度。
- 409 approval conflict：重新获取调查详情，用最新 `version` 提交。
- SSE 不连续：确认客户端传 `Last-Event-ID`，Nginx 未开启 buffering。

## 19. 不应跨越的实现边界

- 不在 LLM transport 中加入启发式业务推断；
- 不让工具执行器返回隐藏真值；
- 不把审批或回滚注册成模型工具；
- 不让运行时自动训练、下载 checkpoint 或重建 Runbook；
- 不把 benchmark 数字当作部署 readiness；
- 不用“单元测试可注入 fake”推导“生产不需要模型或 Qdrant”。
