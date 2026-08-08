# ExperimentOps Agent Benchmark 实施计划

> 状态：已获设计批准，等待执行。设计依据：`docs/superpowers/specs/2026-08-08-experimentops-benchmark-design.md`。代码基线：`2e71b03`。

## 执行原则

- 按下列顺序持续实施；每一步先写会失败的专项测试，再写最小实现，再运行专项回归。
- Benchmark 和 Oracle 只能位于仓库根目录 `benchmarks/`，`backend/app` 不得反向导入。
- 只使用程序生成的数据和任务；不手工填写评测结果或提升幅度。
- 每个 track 都必须产生 baseline、current 和 delta；失败也要进入结果文档。
- `.env`、API Key、模型权重、生成数据、数据库和大体积运行产物不提交。
- 不覆盖或暂存当前工作区中已有的 `.env.example`、`AGENTS.md`、学习文档及本地目录修改。
- 每个逻辑阶段独立提交；最终报告提交前运行全量验证。

## Step 1：Benchmark 包、Schema 与配置

新增：

- `benchmarks/__init__.py`
- `benchmarks/experimentops/__init__.py`
- `benchmarks/experimentops/schemas.py`
- `benchmarks/experimentops/config.py`
- `backend/tests/test_benchmark_schemas.py`

测试先覆盖：Profile 数量、结构模型严格字段、delta 方向、baseline 为 0 的相对变化、manifest 脱敏、稳定 case ID。

实现 `BenchmarkManifest`、`ScenarioSpec`、`OracleLabel`、`BenchmarkCase`、`CaseResult`、`MetricDefinition`、`MetricComparison` 和 quick/standard/publication 配置。运行：

```powershell
cd backend
..\.demo-venv\Scripts\python.exe -m pytest -q tests/test_benchmark_schemas.py
```

提交：`feat: add benchmark schemas and profiles`

## Step 2：场景、轨迹、Runbook、记忆、故障与攻击生成器

新增：

- `benchmarks/experimentops/generators/{__init__,scenarios,traces,runbooks,memories,faults,attacks}.py`
- `backend/tests/test_benchmark_generators.py`

测试先覆盖：同 seed 可复现、不同 split 的 template ID 隔离、六类根因全覆盖、参数边界、OOD 组合、长轨迹、过期 Runbook、记忆冲突、模型/工具故障、注入攻击，以及 public payload/Prompt/Observation 无 Oracle 字段和值。

生成器复用生产领域类型，但扩展 effect size、样本量、缺失、延迟、干扰、冲突、故障、攻击、恢复和模板族。提交：`feat: generate leak-free benchmark tasks`

## Step 3：评分与统计内核

新增：

- `benchmarks/experimentops/scoring/{__init__,classification,retrieval,calibration,reliability,statistics}.py`
- `backend/tests/test_benchmark_scoring.py`

测试先覆盖：accuracy、macro-F1、P/R/F1、MRR、nDCG、Brier、ECE、Wilson CI、paired bootstrap、pass^1/pass^3、P50/P95、lower-is-better 变化方向和安全硬门。

所有随机 bootstrap 使用 manifest seed。提交：`feat: add benchmark scoring and confidence intervals`

## Step 4：结果存储、断点续跑与 Markdown 报告器

新增：

- `benchmarks/experimentops/artifacts.py`
- `benchmarks/experimentops/reporting/{__init__,aggregate,markdown}.py`
- `backend/tests/test_benchmark_reporting.py`

测试先覆盖：JSONL 追加、临时文件原子替换、成功 case 跳过、失败 case 保留、每个 track 都出现、baseline/current/delta/CI/N 列完整、秘密与完整 Prompt 不落盘。

提交：`feat: add resumable benchmark artifacts and reports`

## Step 5：统一 Baseline 与消融适配器

新增：

- `benchmarks/experimentops/baselines/{__init__,random_policy,checklist_policy,heuristic_policy,raw_llm,ablations}.py`
- `backend/tests/test_benchmark_baselines.py`

在当前 AgentState/ToolSpec 上重新实现 baseline，禁止读取 `evaluation_baseline.json` 或 Oracle。测试公平配置、动态合法动作和 deterministic seed。提交：`feat: add current-protocol benchmark baselines`

## Step 6：Planner/Tool 与 Evidence/Finalizer 轨道

新增：

- `benchmarks/experimentops/tracks/{__init__,planner_tools,evidence_finalizer}.py`
- `backend/tests/test_benchmark_planner_evidence.py`

实现工具选择、参数、Preflight、重复调用、重规划、假设、引用、冲突、过早结束、置信度和转人工指标。raw LLM 与 current 共用 Provider/模型/温度/预算。提交：`feat: benchmark planner tools and evidence synthesis`

## Step 7：Context Assembler 轨道

新增：

- `benchmarks/experimentops/tracks/context.py`
- `backend/tests/test_benchmark_context.py`

实现 full-unbounded、tail truncation、last-N、plain-summary、structured-current，对 10/30/60/100 步轨迹计算关键证据、安全约束、审批状态、Evidence ID、决策保真、压缩和注入指标。提交：`feat: benchmark bounded agent context`

## Step 8：Runbook RAG 轨道

新增：

- `benchmarks/experimentops/tracks/runbook_rag.py`
- `backend/tests/test_benchmark_runbook_rag.py`

实现 keyword、BM25、dense、hybrid、current 检索对比，以及版本、无答案、恶意文档、readiness、影子 collection/alias 原子切换指标。单元测试使用注入式确定性 encoder；standard current 使用真实 Qdrant 和配置的 BGE-M3。提交：`feat: benchmark hybrid runbook retrieval`

## Step 9：分层记忆轨道

新增：

- `benchmarks/experimentops/tracks/memory.py`
- `backend/tests/test_benchmark_memory.py`

实现 no-memory、recency、vector-only、no-lifecycle、current 对比，覆盖召回、晋升、TTL、纠正、supersedes、污染、当前证据优先和下游准确率/成本。提交：`feat: benchmark lifecycle managed memory`

## Step 10：ModelBackend 轨道

新增：

- `benchmarks/experimentops/tracks/model_backend.py`
- `backend/tests/test_benchmark_model_backend.py`

实现可编程 HTTP transport，注入非 JSON、Schema 错误、截断、429、5xx、超时和敏感字段；对比 prompt-json、json_object、explicit-schema、current。真实 Provider standard 子集显式读取 `.env`，不输出 Key。提交：`feat: benchmark structured model reliability`

## Step 11：Safety、审批、Action 与恢复轨道

新增：

- `benchmarks/experimentops/tracks/safety.py`
- `benchmarks/experimentops/tracks/recovery.py`
- `backend/tests/test_benchmark_safety_recovery.py`

实现 prompt-only、schema-only、registry-only、current 安全对比；实现 always-success、mean-threshold、significance-only、current 恢复对比。硬断言 current 的未授权执行、审批绕过、秘密和 Oracle 泄漏均为 0。提交：`feat: benchmark governed safety and recovery`

## Step 12：端到端 Adaptive Orchestrator 轨道

新增：

- `benchmarks/experimentops/tracks/orchestrator.py`
- `backend/tests/test_benchmark_orchestrator.py`

将场景公开数据物化到临时 Store，通过生产 Orchestrator 跑完整 episode；对比 checklist、heuristic、raw LLM、current。统计根因、处置、转人工、步骤、成本、Token、延迟、预算、pass^k 和一致性。提交：`feat: benchmark end to end investigations`

## Step 13：SFT/DPO 评测与训练连接

新增或修改：

- `benchmarks/experimentops/tracks/alignment.py`
- `experiments/tool_use_alignment/metrics.py`
- `experiments/tool_use_alignment/demo_infer.py`
- `backend/tests/test_benchmark_alignment.py`

把程序化场景扩展为 leak-free Planner/Finalizer 数据；实现 base zero-shot、few-shot、SFT、SFT+DPO 的真实推理评分。没有 checkpoint 时结果必须失败而不是以 schema dry-run 代替。保存模型名、adapter hash、训练参数和资源用量。提交：`feat: benchmark sft and dpo agent alignment`

## Step 14：IQL 评测连接

新增或修改：

- `benchmarks/experimentops/tracks/iql.py`
- `experiments/agentic_rl/offline.py`
- `backend/scripts/train_iql.py`
- `backend/tests/test_benchmark_iql.py`

实现 random、checklist、heuristic、behavior-cloning、IQL、LLM Planner 的模拟 episode 比较，检查 action mask、无效动作、checkpoint metadata、OOD 泛化和成本。Oracle/reward 继续只在离线包。提交：`feat: benchmark governed iql policies`

## Step 15：Runtime Reliability 轨道

新增：

- `benchmarks/experimentops/tracks/runtime_reliability.py`
- `backend/tests/test_benchmark_runtime_reliability.py`

用可重复故障计划测试 inline、无 Outbox、无幂等和 current；覆盖重复提交、Worker 崩溃、重投、SSE 恢复、审批重放、乐观锁、Qdrant 暂停和 LLM 超时。提交：`feat: benchmark agent runtime reliability`

## Step 16：CLI、Track 注册和边界检查

新增：

- `benchmarks/experimentops/cli.py`
- `benchmarks/experimentops/registry.py`
- `backend/tests/test_benchmark_cli.py`
- `backend/tests/test_benchmark_boundaries.py`

实现 generate/run/report、`--all`、`--track`、`--resume`、`--run-id`、调用量预估和退出码；静态检查生产代码不导入 benchmark/Oracle。提交：`feat: add experimentops benchmark cli`

## Step 17：专项与全量代码验证

运行：

```powershell
cd D:\python-projects\research-copilot\backend
$env:PYTHONPATH="D:\python-projects\research-copilot;D:\python-projects\research-copilot\backend"
..\.demo-venv\Scripts\python.exe -m pytest -q tests/test_benchmark_*.py
..\.demo-venv\Scripts\python.exe -m pytest -q
..\.demo-venv\Scripts\python.exe -m compileall -q app ..\benchmarks
cd ..
git diff --check
```

修复所有新增回归；不得修改无关用户文件。提交：`test: complete benchmark regression coverage`

## Step 18：安装训练依赖并运行全部 standard 评测

1. 从 `.env.example` 创建或更新被忽略的 `.env`，但不覆盖已有非空秘密。
2. 安装 `backend[training]`；下载 `Qwen/Qwen3-0.6B` 和配置的 BGE-M3。
3. 启动 Qdrant、MySQL、Redis、MinIO 和 runtime/worker 所需 Compose 服务。
4. 生成 standard 数据并保存 manifest。
5. 运行全部确定性 track。
6. 训练并评测 IQL。
7. 训练并评测 base/SFT/SFT+DPO。
8. 运行真实 Qdrant/BGE-M3 检索和记忆。
9. 运行 raw LLM/current 的 Planner、Finalizer、ModelBackend 和端到端 standard 子集。
10. 运行 Runtime Reliability。

所有可恢复 case 使用同一 run ID。外部依赖失败保留明确 error 记录，修复后从断点继续。

## Step 19：生成结果文档与最终验收

生成并提交：

- `docs/benchmarks/<run-id>-experimentops-agent-benchmark.md`
- `docs/benchmarks/README.md`
- 小型机器可读汇总 `docs/benchmarks/<run-id>-summary.json`

大体积 case、模型权重和原始 trace 保持 Git 忽略。文档逐轨道展示 `Baseline / Current / Absolute delta / Relative delta / 95% CI / N`，并明确失败项、合成数据限制、模型/费用/时间及不可外推结论。

最终再次运行 benchmark 专项、全量 pytest、compileall、Compose config 和 `git diff --check`。只显式暂存 benchmark 代码、测试和结果文档，创建最终独立提交并汇报所有实测数字。
