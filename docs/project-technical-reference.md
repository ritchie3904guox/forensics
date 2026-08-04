# ExperimentOps Agent 技术速查

本文档用于快速定位当前实现。运行配置以 `backend/app/experiment_config.py`、`.env.example` 和 `docker-compose.yml` 为准；兼容目录中的历史模块不属于当前 `app.main:app` 产品 API。

## 1. 运行入口

- ASGI：`backend/app/main.py`
- App factory：`backend/app/experiment_main.py:create_experiment_app`
- Worker：`backend/app/worker_entrypoint.py`
- 数据迁移：`backend/alembic/versions/20260804_0001_experimentops_baseline.py`
- 控制台：`backend/app/static/experimentops.html`

本地 Demo 默认使用 `sqlite:///./experiment_ops.db`；Compose 使用 MySQL。

## 2. 核心配置

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `DEMO_MODE` | `true` | 允许本地自动建表并开放审批人破坏性 reset |
| `SYNTHETIC_SEED_ON_START` | 跟随 `DEMO_MODE` | 实验表为空时非破坏式写入 synthetic 账号与场景 |
| `AGENT_POLICY` | `heuristic` | `heuristic`、`llm` 或 `iql` |
| `JWT_SECRET` | 本地演示值 | 至少 32 字符，部署必须替换 |
| `DATABASE_URL` | 本地 SQLite | Compose 覆盖为 MySQL URL |
| `REDIS_URL` | `redis://redis:6379/0` | Celery/Redis 适配器连接 |
| `IQL_CHECKPOINT` | `artifacts/iql/policy.pt` | 本地策略权重路径 |
| `LLM_API_KEY` | 空 | 仅 LLM 策略需要 |
| `LLM_API_BASE` | DeepSeek API | LLM endpoint |
| `LLM_MODEL` | `deepseek-chat` | 结构化动作选择模型 |

Qdrant、MinIO、embedding 和 reranker 变量由 Compose 保留，用于可替换基础设施和 BGE 扩展；默认端到端调查不依赖远程向量库或对象存储。

## 3. 领域对象

| 对象 | 作用 |
| --- | --- |
| `UserRecord` | operator、analyst、approver |
| `ExperimentRecord` / `ScenarioTruthRecord` | 公共实验数据与隔离真值 |
| `AlertRecord` | 实验指标告警 |
| `InvestigationRecord` | 状态、策略、结论、预算、版本 |
| `InvestigationStepRecord` | 动作、参数、Observation、成本 |
| `EvidenceRecord` | 不可变结构化证据 |
| `ApprovalRequestRecord` | 高风险动作审批 |
| `ActionExecutionRecord` | 审批后的独立执行结果 |
| `OutboxEventRecord` | 事务任务投递 |
| `InvestigationEventRecord` | SSE 可恢复事件日志 |
| `IncidentMemoryRecord` / `MemoryConflictRecord` | 持久记忆与冲突 |
| `InvestigationFeedbackRecord` | 作为不可信数据保存的复盘反馈 |
| `EvaluationRunRecord` | 策略评测摘要 |

## 4. 合成场景

`backend/app/simulator.py` 使用固定 seed 生成：

- `normal_fluctuation`
- `sample_ratio_mismatch`
- `android_payment_regression`
- `channel_mix_shift`
- `telemetry_loss`
- `inventory_depletion`

`SyntheticScenario.public_payload()` 会移除 `hidden_root_cause`、`scenario_type`、`seed` 和 `split`。训练、验证、测试 seed 不重叠。

## 5. 统计方法

`backend/app/experiment_statistics.py` 提供：

- 转化率差异与相对变化
- 两比例 z 检验
- 置信区间
- SRM 卡方检验

统计值由工具层计算，不依赖 LLM 推理。

## 6. 工具目录

| 工具 | 证据类型 | 成本 |
| --- | --- | ---: |
| `get_experiment_summary` | metric | 0.5 |
| `query_funnel_metrics` | metric | 1.0 |
| `slice_metrics` | segment | 1.0 |
| `check_sample_ratio` | allocation | 0.5 |
| `list_recent_releases` | release | 0.5 |
| `search_user_feedback` | feedback | 1.0 |
| `check_business_events` | business_event | 0.75 |
| `search_runbooks` | runbook | 0.5 |

`slice_metrics` 只接受 `platform`、`channel`、`region` 和 `app_version`。Runbook query 不能为空，limit 为 1–10。未知工具直接拒绝。

## 7. Agent 与上下文

`InvestigationAgent` 默认预算 12、最大 10 步。`_PHASE_TOOLS` 实现 Progressive Disclosure，防止策略在不相关阶段看到全部工具。

`ContextEnvelope` 保存证据 ID、类型和摘要，并按字符预算生成决策上下文；完整 Payload 在 `EvidenceRecord` 中持久化。相关性查询可以线程池并行，写操作和状态迁移不并行。

停止原因包括：

- 统计上属于正常波动
- 发现 SRM 并停止业务归因
- 至少两类独立证据支持根因
- 需要审批
- 证据不足而升级人工
- 策略/工具失败后降级或失败

## 8. 策略路由

`InvestigationPolicyRouter` 接受 `heuristic`、`llm`、`iql`：

- heuristic 直接运行确定性五阶段 Agent。
- llm 使用 DeepSeek 返回单个白名单 `DiagnosticAction`；返回值经过 JSON、枚举和阶段校验。
- iql 加载 PyTorch checkpoint，通过离散策略选择下一类只读诊断动作。

LLM/IQL 不可用时，Result 的 `policy_requested` 保持请求值，`policy_used=heuristic`，同时写入 `degraded` 与 `degradation_reason`。

## 9. Hybrid RAG

`HybridKnowledgeIndex.search()` 的顺序：

1. `doc_type`、`domain` 等元数据过滤。
2. jieba/正则分词后的 BM25 排名。
3. dense cosine 排名。
4. Reciprocal Rank Fusion。
5. rerank 分数加权。
6. 按父文档聚合最佳两个 chunk，返回 citation。

默认使用 128 维确定性哈希向量和词项重合 reranker。`build_bge_knowledge_index()` 可加载现有 `BgeM3Embedder` 与 `BgeReranker`。当前默认未把 Qdrant 作为必需路径。

## 10. 事故记忆

`PersistentIncidentMemoryRepository` 将内存生命周期与 SQLAlchemy 记录结合：

- 文本归一化后计算 fingerprint，重复事实合并 provenance。
- objective evidence 且置信度足够时为 verified。
- 候选 Observation/诊断默认 7 天 TTL。
- recovery verified、confidence ≥ 0.8 且证据类型不少于两类时诊断晋升。
- verified subject/predicate 的 value 冲突时创建 `MemoryConflictRecord`。
- 召回使用标签、BM25、dense、RRF、rerank，并过滤过期项。

这套规则不会要求人工逐条批准记忆，只在确认冲突时引入人工。

## 11. 审批与动作执行

高风险建议由 Agent Result 转为 `ApprovalRequestRecord`。审批 API 要求：

- approver 角色
- `Idempotency-Key`
- 当前 `expected_version`
- 审批仍为 pending

批准后 `SyntheticActionExecutor` 创建唯一 ActionExecution，然后进入恢复验证。未批准时执行记录数量必须为 0。

## 12. Outbox、Worker 与事件

创建 Investigation 与 `investigation.requested` Outbox 事件位于同一事务。`OutboxDispatcher` 使用确定性消费键，重复派发不会产生重复步骤。

Celery 设置 late acknowledgement。调查事件首先写 `InvestigationEventRecord`，`RedisInvestigationEventStream` 可作为发布/消费适配。SSE 从持久事件表按递增 ID 回放，并读取 `Last-Event-ID`。

## 13. API 与权限

| API | operator | analyst | approver |
| --- | :---: | :---: | :---: |
| 实验/告警/调查/评测读取 | ✓ | ✓ | ✓ |
| 创建调查 |  | ✓ | ✓ |
| 提交反馈 |  | ✓ | ✓ |
| 审批动作 |  |  | ✓ |
| Demo reset |  |  | ✓ |

写接口使用幂等键。HTTP/校验错误使用统一 JSON，响应和结构化日志共享 Trace ID。

## 14. 可观测性

`backend/app/observability.py` 定义：

- `experimentops_http_requests_total`
- `experimentops_http_request_duration_seconds`
- `experimentops_investigations_started_total`
- `experimentops_policy_degradations_total`
- `experimentops_approval_decisions_total`

`/metrics` 输出 Prometheus 文本。日志包含 trace、method、route、status 和 duration，不记录认证凭据。

`backend/app/readiness.py` 区分 liveness 与 readiness：`/healthz` 不访问依赖；`/readyz` 始终执行数据库 `SELECT 1`，非 Demo 模式额外执行带 1 秒连接/读取超时的 Redis `PING`。探针只返回 `ready`、`unavailable` 或 `not_required`，不把异常或连接 URL 暴露给客户端。

## 15. 离线 IQL

`backend/app/agentic_rl.py` 包含 Gym 风格环境、离线轨迹、IQL 网络、训练、checkpoint 保存/加载和策略套件评测。状态包含调查覆盖、显著性、SRM、分群、发布、反馈、业务事件、预算、重复调用和审批状态。

动作只包含只读诊断、`ESCALATE` 与 `FINALIZE`。奖励惩罚重复调用、高成本、错误归因和安全违规。仓库基线位于 `backend/app/evaluation_baseline.json`；当前 IQL 与 heuristic 成功率相同但成本更高，不支持优越性结论。

## 16. 测试入口

```bash
python -m compileall backend/app
python -m pytest backend/tests -q
docker compose config --quiet
```

重点测试文件：

- `test_experiment_domain.py`
- `test_experiment_tools.py`
- `test_investigation_agent.py`
- `test_experiment_api.py`
- `test_persistent_incident_memory.py`
- `test_investigation_events.py`
- `test_agentic_rl.py`
- `test_policy_runtime.py`
- `test_production_hardening.py`

## 17. 可选 SFT/LoRA/DPO

`experiments/tool_use_alignment/` 使用 40 条确定性合成案例生成 ExperimentOps SFT/LoRA/DPO 数据：八个只读诊断动作、`escalate_investigation` 和 `finalize_investigation` 各四条，按 action 分层切分为 30 条训练与 10 条评测。每条记录包含 `domain=experimentops`、`synthetic_data=true` 和 Schema 版本。暂停/回滚不在目录内，高风险请求的 chosen action 必须是人工升级。训练依赖位于 `backend/pyproject.toml` 的 `training` extra，不是主线 CPU 验收条件，也不参与运行时授权。
