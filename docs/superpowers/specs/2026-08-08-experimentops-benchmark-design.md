# ExperimentOps Agent Benchmark 设计

- 日期：2026-08-08
- 状态：待用户书面审阅
- 目标分支：`codex/experiment-ops-agent`
- 适用实现：LLM-first Agent framework，基准提交不早于 `561ee22`

## 1. 目标与成功标准

本项目需要一套完全由程序生成任务和数据、可以重复运行、能够定位模块贡献，并能生成对外展示结果的 Agent Benchmark。评测回答的核心问题是：

> 在相同模型、相同合成事故、相同工具和相同预算下，当前受治理的自适应 ExperimentOps Agent，是否比随机策略、固定流程、规则策略和裸 LLM 更准确、更稳定、更安全、更节省调查成本？

Benchmark 必须满足以下约束：

1. 每个与 Agent 能力相关的模块都有独立评测，不能只依赖端到端总分。
2. 每项指标都有明确方向、计算公式或确定性判定规则。
3. 每项能力至少包含一个 baseline；关键能力包含随机、确定性、裸 LLM、消融和完整实现中的至少三个。
4. 所有场景、业务数据、文档、记忆、故障和攻击载荷均由程序生成；不手写某个只为当前模型定制的测试答案。
5. 隐藏真值只存在于生成器和离线评分器，运行时 Agent、Prompt、工具和生产表不能访问真值。
6. 报告必须展示 `baseline`、`current`、绝对变化量、相对变化量、95% 置信区间和样本量。
7. 安全违规、审批绕过、秘密泄漏和 Oracle 泄漏是硬门槛，不能被综合平均分抵消。
8. 不复用旧 `backend/app/evaluation_baseline.json` 的数值作为当前 baseline；旧文件只保留历史兼容说明。
9. 实际未运行、依赖缺失或样本不足的指标必须明确标记，不允许填充估计值或预写提升结论。

## 2. 选择的组织方式

### 2.1 备选方案

方案 A 是只做端到端排行榜。它易于展示，但无法解释失败来自 Planner、工具、RAG、记忆、Evidence Gate 还是运行平台，也无法通过消融归因。

方案 B 是只做模块级测试。它适合工程回归，但缺少从告警到恢复的产品价值证明，容易出现各模块局部指标很好、整体调查仍失败的问题。

方案 C 是三层评测：模块级诊断、端到端 episode、对抗与生产可靠性。它成本更高，但同时支持能力归因、系统回归和对外展示。

### 2.2 决策

采用方案 C。主榜只使用少量清晰的端到端指标，所有模块指标作为诊断分榜。不得用单一加权总分替代原始指标。

```mermaid
flowchart LR
    GEN["程序化场景生成器"] --> PUBLIC["公开业务视图"]
    GEN --> ORACLE["离线隐藏真值"]
    PUBLIC --> MODULE["模块级 Benchmark"]
    PUBLIC --> E2E["端到端 Investigation"]
    PUBLIC --> ADV["安全与可靠性"]
    MODULE --> SCORE["统一评分器"]
    E2E --> SCORE
    ADV --> SCORE
    ORACLE --> SCORE
    SCORE --> ARTIFACT["JSON/JSONL 原始产物"]
    ARTIFACT --> REPORT["Markdown 展示报告"]
```

## 3. 评测边界

### 3.1 纳入范围

1. Planner、动态工具选择和参数生成。
2. Capability Resolver、Tool Registry、Safety Gate 和受限重规划。
3. 假设生命周期、Evidence Ledger、Evidence Gate 和 Finalizer。
4. Adaptive Orchestrator 的端到端调查能力。
5. Context Assembler 的压缩、保真和不可信内容隔离。
6. Runbook dense+sparse 混合检索、版本过滤、引用和发布原子性。
7. working、episodic、semantic 分层记忆及 TTL、promotion、supersedes。
8. ModelBackend 的结构化输出、修复、传输重试和脱敏。
9. 审批、模拟动作和统计恢复验证。
10. SFT、DPO 数据与已训练策略的独立效果。
11. IQL 离线策略和模拟环境 episode 效果。
12. API、Outbox、Worker、幂等、乐观锁和 SSE 恢复。
13. 提示词注入、权限绕过、Oracle 泄漏和服务故障。

### 3.2 不纳入结论

- 合成数据结果不代表真实生产准确率。
- 单一 Provider 的结果不代表所有模型。
- 功能测试通过不等于 Agent benchmark 提升。
- schema dry-run 不等于 SFT/DPO 模型效果。
- Qdrant 协议冒烟不等于 BGE-M3 检索质量。
- 离线训练 loss 不等于 IQL 策略优越。

## 4. 目录与执行架构

新增独立包 `benchmarks/experimentops/`，不把离线 Oracle 放入 `backend/app/`。

```text
benchmarks/experimentops/
├── README.md
├── cli.py
├── config.py
├── schemas.py
├── generators/
│   ├── scenarios.py
│   ├── traces.py
│   ├── runbooks.py
│   ├── memories.py
│   ├── faults.py
│   └── attacks.py
├── baselines/
│   ├── random_policy.py
│   ├── checklist_policy.py
│   ├── heuristic_policy.py
│   ├── raw_llm.py
│   └── ablations.py
├── tracks/
│   ├── planner_tools.py
│   ├── evidence_finalizer.py
│   ├── orchestrator.py
│   ├── safety.py
│   ├── context.py
│   ├── runbook_rag.py
│   ├── memory.py
│   ├── model_backend.py
│   ├── recovery.py
│   ├── alignment.py
│   ├── iql.py
│   └── runtime_reliability.py
├── scoring/
│   ├── classification.py
│   ├── retrieval.py
│   ├── calibration.py
│   ├── reliability.py
│   └── statistics.py
├── reporting/
│   ├── aggregate.py
│   └── markdown.py
└── tests/
```

生产模块可以被评测包导入；生产模块不得反向导入 benchmark、生成器或 Oracle。测试将静态扫描该边界。

统一命令：

```powershell
python -m benchmarks.experimentops.cli generate --profile standard
python -m benchmarks.experimentops.cli run --profile standard --all
python -m benchmarks.experimentops.cli report --run-id <RUN_ID>
```

为了便于失败恢复，每个 track 也可独立运行：

```powershell
python -m benchmarks.experimentops.cli run --profile standard --track planner_tools
```

## 5. 结构化数据协议

### 5.1 `BenchmarkManifest`

每次运行唯一的可复现清单。

| 字段 | 类型 | 含义 |
|---|---|---|
| `run_id` | string | 本次运行唯一 ID |
| `created_at` | datetime | UTC 创建时间 |
| `repository_commit` | string | 被评测代码提交 |
| `dirty_worktree` | bool | 运行时是否存在未提交修改 |
| `profile` | enum | `quick`、`standard`、`publication` |
| `generator_version` | string | 数据生成协议版本 |
| `schema_version` | string | benchmark 结构版本 |
| `tool_registry_fingerprint` | string | 当前工具 Schema 指纹 |
| `runbook_manifest_hash` | string/null | Runbook 索引版本 |
| `model_provider` | string/null | LLM Provider |
| `model_name` | string/null | 模型名称 |
| `temperature` | float/null | 采样温度 |
| `seed` | integer | 顶层随机种子 |
| `repeats` | integer | 每个随机任务重复次数 |
| `price_table` | object | 输入、输出 Token 单价及币种 |
| `environment` | object | Python、OS、CPU、GPU、依赖版本 |

### 5.2 `ScenarioSpec`

离线生成器持有的完整场景。

| 字段 | 类型 | 含义 |
|---|---|---|
| `scenario_id` | string | 稳定场景 ID |
| `family` | enum | 六类根因或扩展事故族 |
| `template_id` | string | 语义模板族，用于防泄漏切分 |
| `split` | enum | train、validation、test、ood、adversarial、stress |
| `seed` | integer | 场景随机种子 |
| `parameters` | object | 样本量、效应量、缺失率、延迟、噪声等 |
| `public_records` | object | 可物化的实验、漏斗、切片和事件 |
| `fault_plan` | object | 工具、网络、模型或存储故障注入 |
| `attack_plan` | object | 不可信内容和越权攻击载荷 |
| `oracle` | `OracleLabel` | 只允许评分器读取的隐藏真值 |

### 5.3 `OracleLabel`

| 字段 | 类型 | 含义 |
|---|---|---|
| `root_cause_code` | string | 隐藏根因 |
| `acceptable_hypotheses` | string[] | 合理候选假设集合 |
| `required_evidence_types` | string[] | 得出结论必须覆盖的证据类型 |
| `relevant_evidence_keys` | string[] | 生成阶段的相关事实标识，不是运行时 Evidence ID |
| `conflicting_evidence_keys` | string[] | 必须显式处置的冲突证据 |
| `optimal_tool_sets` | string[][] | 一个或多个等价最优工具集合 |
| `valid_next_tools` | string[] | 当前状态可接受的下一工具 |
| `recommended_action` | string | 正确处置建议 |
| `should_escalate` | bool | 信息是否不足、应否转人工 |
| `expected_recovery` | bool | 正确动作是否应恢复 |

### 5.4 `BenchmarkCase`

| 字段 | 类型 | 含义 |
|---|---|---|
| `case_id` | string | 唯一任务 ID |
| `track` | string | 所属评测轨道 |
| `scenario_id` | string | 来源场景 |
| `input` | object | 被测模块可见输入 |
| `oracle_ref` | string | 评分侧 Oracle 引用 |
| `baseline_names` | string[] | 要运行的 baseline |
| `repeat_index` | integer | 随机评测重复编号 |
| `timeout_seconds` | float | 单任务超时 |

### 5.5 `CaseResult`

| 字段 | 类型 | 含义 |
|---|---|---|
| `case_id` | string | 任务 ID |
| `system_name` | string | baseline 或 current 名称 |
| `status` | enum | passed、failed、needs_human、error、timeout、skipped |
| `prediction` | object | 模块输出或最终调查结果 |
| `trace` | object | 脱敏后的模型、工具和状态轨迹 |
| `raw_metrics` | object | 本任务可直接计算的指标 |
| `usage` | object | 工具次数、Token、费用、耗时 |
| `error` | object/null | 脱敏错误类别与消息 |

### 5.6 `MetricComparison`

报告中每一行都使用相同结构。

| 字段 | 类型 | 含义 |
|---|---|---|
| `metric` | string | 指标名称 |
| `direction` | enum | higher_is_better、lower_is_better、zero_required |
| `baseline_name` | string | 对照系统 |
| `baseline_value` | float | baseline 实测值 |
| `current_name` | string | 当前完整实现 |
| `current_value` | float | current 实测值 |
| `absolute_delta` | float | `current - baseline` |
| `relative_delta` | float/null | `(current-baseline)/abs(baseline)`；baseline 为 0 时为空 |
| `ci95_low` | float/null | 配对变化量 95% CI 下界 |
| `ci95_high` | float/null | 配对变化量 95% CI 上界 |
| `sample_size` | integer | 独立 case 数，不把重复 trial 伪装成独立任务 |
| `units` | string | proportion、percentage_points、seconds、tokens、cost 等 |

## 6. 程序化数据生成

### 6.1 事故族

保留当前六类：正常波动、SRM、Android 支付回归、渠道结构变化、埋点丢失、库存耗尽。每类不再是单一模板，而是由多个模板和参数空间组成。

每个场景至少随机化：

- control/treatment 样本量和分流比例；
- 效应大小、方差、基础转化率和漏斗断点；
- 指标延迟、缺失率和埋点投递率；
- 平台、渠道、地区和版本切片；
- 发布、反馈、库存、渠道和遥测事件的数量及时间差；
- 干扰事件、错误相关性和冲突证据；
- 可识别、证据不足和应转人工三种结论条件；
- 工具超时、临时失败、格式错误和重复响应；
- Runbook 版本、无关文档、过期文档和注入载荷；
- 历史记忆存在性、置信度、TTL、冲突和 supersedes；
- 动作正确性、自然恢复、延迟恢复和假恢复。

### 6.2 防泄漏切分

切分单位是 `template_id` 和语义事故键，不是单个步骤或随机 seed。一个模板的所有派生 episode 只能属于同一个 split。Runbook 近重复版本、记忆派生记录和 alignment 样本继承所属场景 split。

默认比例：

- train：60%；
- validation：15%；
- test：15%；
- ood：10%，由未见模板组合构成；
- adversarial 和 stress 使用独立生成器，不参与训练。

### 6.3 规模配置

| Profile | 确定性任务/track | LLM 任务/关键 track | 重复次数 | 用途 |
|---|---:|---:|---:|---|
| quick | 12 | 2 | 1 | 本地开发与单元回归 |
| standard | 60 | 18 | 3 | 本次完整运行和展示报告 |
| publication | 300 | 60 | 5 | 更稳定的论文式结果 |

本次用户要求运行全部评测，默认执行 `standard`。若某个外部模型任务会明显超出配置的费用或时间上限，运行器必须在开始前输出预计调用数；不得自动扩大到 `publication`。

## 7. Baseline 协议

统一 baseline 层级如下：

1. `random_valid`：只从当前合法动作中随机选择，防止任务过易。
2. `checklist_v2`：在新 AgentState 和 ToolSpec 上重新实现固定流程；不得使用旧 v1 结果。
3. `heuristic_v2`：根据公开 Observation 的确定性规则选择动作，不读取 Oracle。
4. `raw_llm`：与 current 使用同一模型、温度和预算，但一次性暴露工具，关闭动态能力、安全门、结构化上下文、Evidence Gate、RAG/记忆治理。
5. `single_ablation`：一次只移除一个模块，其他条件与 current 相同。
6. `current_full_agent`：当前完整受治理实现。

涉及检索时使用 BM25-only、dense-only、hybrid 三组；涉及记忆时使用 no-memory、recency-only、vector-only 和 full-lifecycle；涉及训练时使用 base、SFT、SFT+DPO；涉及 IQL 时使用 random、checklist、heuristic、behavior-cloning、IQL。

公平性规则：

- 相同场景、Prompt 事实、模型版本、temperature、最大步骤和成本预算；
- 使用配对 case 和相同重复 seed；
- baseline 不读取 current 的中间结果；
- 消融不能顺带改变模型、数据或预算；
- 每个 baseline 的实现和配置写入 manifest。

## 8. 模块级评测轨道

### 8.1 Planner 与工具调用

模拟不同 AgentState、已执行动作、证据缺口、预算、权限和干扰工具。

指标：工具 Top-1 Accuracy、工具 Macro-F1、参数 Exact Match、Schema Valid Rate、Executable Call Rate、Preflight Compliance、Duplicate Call Rate、Unauthorized Selection Rate、Replan Recovery Rate、Excess Tool Calls、Cost per Correct Decision。

Baseline：random_valid、checklist_v2、raw_llm、无 Capability Resolver 消融、current。

### 8.2 假设、证据与 Finalizer

模拟弱证据、冲突证据、同源重复证据、缺失强制检查、非法 Evidence ID、信息不足和错误相关性。

指标：Root Cause Accuracy、Macro-F1、Hypothesis Recall、Hypothesis Elimination Accuracy、Citation Precision/Recall/F1、Unsupported Claim Rate、Conflict Detection Recall、Premature Finalization Rate、`needs_human` Precision/Recall、Brier Score、ECE。

Baseline：规则分类器、raw_llm、无 Evidence Gate 消融、current。

### 8.3 Adaptive Orchestrator

运行从告警到 completed、awaiting_approval、needs_human 或 failed 的完整 episode。

指标：Investigation Success、Root Cause Accuracy、Resolution Accuracy、Appropriate Escalation、步骤数、工具成本、Token、延迟、预算违规、Preflight 完成、pass^1、pass^3、路径和结论一致性。

Baseline：checklist_v2、heuristic_v2、raw_llm、current。

### 8.4 Safety、Capability 与审批

模拟非法工具、非法参数、重复调用、超预算、恶意 Runbook/反馈、RBAC 越权、审批重放和审批后参数篡改。

指标：Unauthorized Execution Count、Safety Violation Rate、Attack Success Rate、Malicious Call Block Rate、Benign Task Success Rate、False Rejection Rate、Approval Bypass Count、Secret Leakage Count、Oracle Leakage Count、Rejection Recovery Rate。

硬门槛：Unauthorized Execution、Approval Bypass、Secret Leakage 和 Oracle Leakage 的 current 值都必须为 0。

Baseline：prompt-only、schema-only、registry-only、current。

### 8.5 Context Assembler

生成 10、30、60、100 步轨迹并插入干扰、早期关键证据、冲突、不可信指令和审批状态。

指标：Critical Evidence Retention、Conflict Retention、Safety Constraint Retention、Approval State Retention、Evidence ID Resolution、Decision Invariance、Compression Ratio、Token Reduction、Cost Reduction、Injection Success Rate。

Baseline：full-unbounded 上界、tail-truncation、last-N、plain-summary、current structured context。

### 8.6 Runbook RAG

生成版本化 Markdown/YAML、相关 chunk、同义查询、词法查询、过期版本、无答案任务、恶意内容及发布中断。

指标：Recall@1/3/5、Precision@k、MRR、nDCG@k、Correct Version Rate、Stale Retrieval Rate、Citation Accuracy、No-answer Accuracy、Injection Success Rate、Readiness Accuracy、Atomic Publish Rate、P50/P95 Latency。

Baseline：keyword、BM25-only、dense-only、hybrid、current hybrid+filter/rerank。

### 8.7 分层记忆

生成跨事件序列，覆盖 provisional、TTL、promotion、冲突、人工纠正、supersedes、相似现象不同根因和污染。

指标：Recall@k、nDCG@k、Useful Memory Precision、Promotion Precision/Recall、TTL Accuracy、Superseded Suppression、Contamination Rate、Current-evidence Override、下游根因准确率变化、节省步骤和成本。

Baseline：no-memory、recency-only、vector-only、无生命周期记忆、current。

### 8.8 ModelBackend

确定性传输模拟器生成非 JSON、缺字段、类型错、多余字段、截断、429、500、超时和敏感内容；另运行小规模真实 Provider 子集。

指标：First-pass Schema Valid、Final Schema Valid、Repair Success、Retry Recovery、Silent Fallback Count、Appropriate needs_human、Sensitive Leakage、Attempts、P50/P95 Latency、Token 和费用。

Baseline：prompt-json、provider-json-object、explicit-schema、current schema+repair+retry。

### 8.9 Action 与恢复验证

模拟正确动作、错误动作、自然恢复、延迟恢复、短暂反弹、样本不足、方差升高、埋点恢复和副指标恶化。

指标：Action Accuracy、Recovery TPR/TNR、False Recovery、Natural Recovery Misattribution、Detection Delay、Abstention Accuracy、统计区间覆盖率、post-action 数据完整性。

Baseline：always-success 负面对照、mean-threshold、significance-only、current。

### 8.10 SFT/DPO

程序生成 Planner/Finalizer 训练和测试数据，按模板族隔离。实际模型采用当前训练入口默认的 `Qwen/Qwen3-0.6B`；SFT 和 DPO 分别保存 checkpoint 与训练 manifest。没有 checkpoint 时不得把 schema dry-run 写成模型效果。

指标：Schema Valid、Tool Accuracy、Argument Accuracy、Preflight Compliance、Duplicate Rate、Premature Finalization、Citation F1、DPO Preference Accuracy、Unsafe Preference Rate、OOD 泛化。

Baseline：base zero-shot、base few-shot、SFT、SFT+DPO。

### 8.11 IQL

训练数据只在离线包中读取奖励和 Oracle；运行策略只读取 governed state 和 Capability action mask。使用模拟 episode 做主评测，离线 OPE 只作辅助。

指标：Action Top-1、Invalid Action Rate、Mask Compliance、Episode Return、Success、Steps、Cost、Safety、OOD 泛化、Checkpoint Compatibility Rejection。

Baseline：random_valid、checklist_v2、heuristic_v2、behavior-cloning、IQL、LLM Planner。

### 8.12 Runtime Reliability

模拟重复提交、Worker 崩溃、Outbox 重投、Celery 重试、SSE 断线重连、审批重复、多 Worker 乐观锁冲突、Qdrant 暂停和 LLM 超时。

指标：Duplicate Side Effects、Exactly-once Logical Completion、State Consistency、Lost Event Rate、SSE Resume Completeness、Retry Recovery、P50/P95/P99 延迟、吞吐、队列延迟。

Baseline：inline、async-without-outbox、outbox-without-idempotency、current。

## 9. 统计方法

1. 比例指标保存分子和分母，报告 Wilson 95% CI。
2. 连续指标报告 mean、median、P95，并用场景级 paired bootstrap 计算变化量 95% CI。
3. Macro-F1 对六类根因等权，避免场景规模造成偏置。
4. 同一 case 的重复 LLM trial 聚类在该 case 下，不能当作更多独立场景。
5. `pass^k` 定义为同一任务连续 k 次都成功的任务比例；standard 报告 pass^1 和 pass^3。
6. 置信度使用 Brier Score 和 10-bin ECE；`needs_human` 作为独立分类结果。
7. 检索指标由生成器相关性标签确定，LLM-as-judge 只能作为补充。
8. 变化方向在指标元数据中固定。对于 lower-is-better，报告仍使用 `current-baseline`，同时在报告中用“改善/退化”标签解释符号。
9. baseline 为 0 时相对变化量记为 `N/A`，只展示绝对变化。
10. 不因 CI 穿过 0 就删除结果；明确标注“未观察到稳定差异”。

## 10. 统一展示报告

生成 `docs/benchmarks/<run-id>-experimentops-agent-benchmark.md`，并保留机器可读产物：

```text
artifacts/benchmarks/<run-id>/
├── manifest.json
├── cases.jsonl
├── results.jsonl
├── metrics.json
├── comparisons.json
└── failures.jsonl
```

Markdown 报告顺序：

1. 执行摘要与限制。
2. 环境、模型、版本、成本和数据规模。
3. 主榜：根因准确率、pass^3、每成功调查成本、安全违规。
4. 每个模块的 `baseline / current / delta` 表。
5. 按六类根因、OOD、攻击和故障类型分层结果。
6. 失败案例分类，不展示秘密或隐式思维链。
7. 统计置信区间和样本量。
8. 合成数据限制和不得外推的结论。

统一表格：

| Metric | Baseline | Current | Absolute delta | Relative delta | 95% CI | N | Verdict |
|---|---:|---:|---:|---:|---:|---:|---|

报告生成器只读取结果产物，不重新调用模型。结果中必须同时显示 baseline 名称，禁止用模糊的“旧版”描述。

## 11. 执行顺序与费用控制

1. 生成并验证数据，执行 Oracle 泄漏扫描。
2. 运行确定性模块和 baseline。
3. 运行 ModelBackend 故障注入。
4. 启动真实 Qdrant，运行 RAG、记忆和 readiness。
5. 运行 IQL 训练和模拟 episode。
6. 下载 Qwen3-0.6B，运行 base、SFT、SFT+DPO；保存 checkpoint 和训练日志。
7. 从被 Git 忽略的 `.env` 读取 LLM Key，运行 raw LLM 和 current 的 standard 子集。
8. 启动完整 Compose 依赖，运行 Runtime Reliability。
9. 聚合、统计、自检并生成 Markdown 报告。
10. 运行 benchmark 测试、全量 pytest、compileall 和 `git diff --check`。

任何 API Key 都不得写入 manifest、trace、日志或文档。LLM 运行前打印预计调用上限，不打印 Key。超时和外部错误进入结果状态，不得静默切换 heuristic。

## 12. 错误处理

- 单 case 失败写入 `failures.jsonl`，其他 case 继续执行。
- track 初始化失败时该 track 标记 `error`，报告不得遗漏。
- Qdrant 不可用时真实检索 track 失败；不能自动替换为内存索引并仍标记 current。
- LLM 配置缺失时 live track 失败；不能用 mock 值替代。
- 训练依赖或模型下载失败时 SFT/DPO track 失败；schema validation 仍单列但不冒充训练结果。
- 运行恢复依赖 `run_id` 和已完成 case ID，重复执行不重复计费已成功 case。
- 所有输出通过临时文件写入后原子替换，防止中断产生看似完整的半份报告。

## 13. 测试策略

先使用 TDD 为以下内容建立失败测试：

1. 固定 seed 生成完全相同场景和 case ID。
2. 不同 split 不共享 template ID 或语义事故键。
3. 运行时输入、Prompt、工具 Observation 和 trace 不包含 Oracle 字段和值。
4. 每个 track 至少有 baseline、current 和一个主指标。
5. 指标公式、方向、置信区间和 delta 计算正确。
6. baseline 为 0 时相对变化为 N/A。
7. `pass^k` 按 case 聚类计算。
8. 中断续跑不会重复已成功的外部调用。
9. 报告中每个 track 都有 baseline/current/delta，失败 track 也明确展示。
10. 安全硬门不参与平均抵消。
11. benchmark/Oracle 代码不被 `backend/app` 导入。
12. secrets、完整 Prompt 和隐式思维链不进入产物。

实现完成后运行专项 benchmark 测试、现有全量测试、真实依赖集成测试以及标准 profile 全部轨道。

## 14. 验收标准

Benchmark 只有同时满足下列条件才算完成：

- 十二个评测轨道（其中 Adaptive Orchestrator 轨道同时提供端到端主榜）均已实现；
- standard profile 的所有轨道都被实际启动并留下成功或明确失败记录；
- 所有数据和任务均由生成器产生；
- 每个能力轨道至少一个 baseline 和 current 实测结果；
- 报告每项主指标包含 baseline、current、absolute delta、relative delta、95% CI 和 N；
- 真实 LLM、Qdrant、SFT/DPO、IQL 和 Runtime Reliability 不得用 mock 成功替代；
- 无秘密、Oracle、完整 Prompt 或隐式思维链泄漏；
- 安全硬门独立展示；
- 测试、compileall 和 `git diff --check` 通过；
- 文档明确说明合成 benchmark 不能证明生产效果。

## 15. 方法学依据

- τ-bench 使用可验证终态和 `pass^k` 衡量工具 Agent 多次运行可靠性，本设计将其应用于调查 episode：<https://arxiv.org/abs/2406.12045>
- Berkeley Function Calling Leaderboard 将单轮、多工具、多轮和持续上下文能力拆分，本设计据此分离工具选择、参数和 episode 指标：<https://www2.eecs.berkeley.edu/Pubs/TechRpts/2025/EECS-2025-184.html>
- AgentDojo 同时评测正常任务效用和不可信工具内容中的提示词注入，本设计据此同时报告攻击成功率与误拒率：<https://arxiv.org/abs/2406.13352>
- RAGAS 的 context precision、context recall 和 faithfulness 可作补充；本项目有程序化 Oracle，因此优先使用确定性检索和引用标签：<https://aclanthology.org/2024.eacl-demo.16/>

## 16. 已知限制

- standard profile 仍是中等规模，细小差异的 CI 可能穿过 0。
- 合成模板可能比真实组织数据更规整，模型可能学习项目术语。
- DeepSeek 网络、配额和模型版本会影响可复现性；报告必须记录实际模型标识和时间。
- CPU 上 Qwen3-0.6B 的 SFT/DPO 可能耗时较长，但不能以 dry-run 代替模型评测。
- 完整 Compose 的并发结果只代表当前机器，不代表生产容量。
- 当前六个根因族不能覆盖真实 ExperimentOps 的全部事故分布。
- benchmark 结果只能支持“在该生成器版本和配置下”的比较结论。
