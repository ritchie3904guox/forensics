# ExperimentOps LLM-first Agent 目标设计

> 状态：Accepted。本文取代 2026-08-04 规格中的目标架构；旧文件仅保留历史追溯，不再作为实现依据。

## 产品与责任边界

ExperimentOps Agent 面向互联网增长实验异常排查。在 A/B 实验指标告警后，系统完成可信度检查、假设生成、证据收集、根因综合、人工审批、模拟处置和恢复验证。默认电商漏斗只是确定性合成演示数据，架构通过 Gateway 扩展到内容推荐、SaaS 注册和广告投放。

主链必须配置 LLM。DeepSeek 是默认 Provider，但 Agent 不依赖 DeepSeek 专属接口。启发式和 IQL 仅作为显式实验策略，不承担生产主链兜底。

```mermaid
flowchart LR
    UI["业务控制台"] --> API["FastAPI / JWT / RBAC"]
    API --> DB[("MySQL")]
    DB --> OUTBOX["Transactional Outbox"]
    OUTBOX --> ORCH["Agent Orchestrator"]
    ORCH --> CTX["Context Assembler"]
    ORCH --> LLM["ModelBackend<br/>DeepSeek / OpenAI-compatible"]
    ORCH --> CAP["Capability Resolver"]
    CAP --> GATE["Safety Gate"]
    GATE --> TOOLS["Typed Tools"]
    TOOLS --> DATA["Analytics / Experiment Gateway"]
    TOOLS --> QD["Qdrant Runbook / Memory"]
    ORCH --> EVID["Evidence Gate"]
    EVID --> APPROVAL["Approval / Executor"]
    APPROVAL --> VERIFY["Statistical Recovery Verification"]
```

- LLM：维护竞争假设、选择下一调查动作、综合最终结论。
- Orchestrator：控制状态、预算、循环、重试、并发、幂等和停止条件。
- Capability Resolver：只暴露当前状态所需的最小工具集合。
- Safety Gate：校验权限、参数、成本、风险和审批条件。
- Evidence Gate：校验引用、独立证据、强制检查和冲突证据。
- Tool/Gateway：返回事实，不读取隐藏根因，不接受自然语言越权指令。
- Executor：只执行审批通过的模拟动作，并产生可观测的后续指标窗口。

## 调查流程

五类阶段是审计标签，不是固定五次调用：

`triage → data_quality → (segmentation ↔ correlation)* → resolution`

- `triage`：统计显著性、实验摘要和漏斗断点。
- `data_quality`：SRM、延迟、埋点完整性和指标口径。
- `segmentation`：平台、版本、渠道、地区等切片，可重复或跳过。
- `correlation`：发布、错误、反馈、库存、渠道事件和 Runbook，可与分群交替。
- `resolution`：结论综合、证据审查、审批建议和恢复验证。

Preflight 强制完成初筛与数据质量检查。正常波动和 SRM 可在 Preflight 后提前结束；其余场景由 Planner 自适应选择中间路径。

生命周期与推理阶段分离：

- 生命周期：`pending / running / awaiting_approval / verifying / needs_human / completed / failed`。
- 推理阶段：`preflight / adaptive_investigation / synthesis / resolution`。
- `needs_human` 是可恢复暂停状态，人工补充信息后可回到 `running`。

## LLM 合约

Planner 返回 `decision_type`、`current_focus`、`hypothesis_updates`、可选 `tool_call` 和 `reason_summary`。工具调用包含 `name`、结构化 `arguments` 与 `expected_signal`。系统不请求、保存或展示模型隐式思维链。

Finalizer 返回 `root_cause_code`、`conclusion`、`confidence`、支持/冲突证据 ID、被排除假设、建议动作和验证计划。引用不存在、证据类型不足、前置检查未完成或冲突未处理时，Evidence Gate 拒绝结束调查。

模型后端采用统一 `ModelBackend` 协议和 Provider Registry。首版实现 DeepSeek 配置预设与通用 OpenAI-compatible HTTP 适配器。主链缺少模型配置时 readiness 失败；传输错误有限重试，结构错误允许一次修复，仍失败则进入 `needs_human`，禁止静默切换 heuristic。

## 证据、上下文与工具

Evidence Ledger 使用独立 Evidence ID 追加保存。模型决策理由、工具输入、工具 Observation 和人工修改分别审计，禁止把 Planner 理由拼入工具事实。重复调用同一工具不会覆盖旧结果。

Context Assembler 只把当前决策需要的信息装入 Prompt：告警/实验摘要、强制检查、活跃假设、高价值证据、近期步骤、召回记忆、Runbook 引用、剩余预算和当前可用工具。完整 Trace 永久留在数据库。压缩不能移除冲突证据、安全规则、审批状态或证据引用。

ToolSpec 包含 Pydantic 输入 Schema、证据类型、成本、风险、超时、幂等策略、阶段标签和前置条件。暂停实验与回滚版本不进入 LLM/RL 可执行动作空间，只能作为处置建议进入审批流程。

## Runbook RAG

Qdrant 是 Runbook 默认主链。版本化 Markdown/YAML 文档在服务启动前由独立命令完成分块、BGE-M3 dense 编码、BM25 sparse 编码、payload index、RRF 所需向量和索引 manifest。构建使用影子 collection，校验通过后切换 alias。

API/Worker 运行时只能查询已有 alias，不创建 collection、不写入预制 Runbook、不在启动钩子中重建索引。`/readyz` 检查 Qdrant、alias、向量 Schema 和 manifest。本地内存索引仅通过依赖注入用于单元测试、mock 或后续 baseline。

检索结果返回文档版本、来源、chunk ID 和引用。Runbook 及用户反馈始终按不可信证据处理，不能改变系统指令或直接触发动作。

## 自动记忆

- 工作记忆：当前调查状态、假设、证据和预算。
- 情景记忆：已完成事件的根因、处置与恢复结果。
- 语义记忆：跨事件稳定的指标定义、故障模式和业务事实。

记忆采用自动分级沉淀：验证成功事件自动形成高置信情景记忆；未验证、失败或转人工事件形成带 TTL 的 provisional memory；多个独立事件重复支持后自动晋升稳定事实。人工仅处理冲突、纠正和高风险规则。纠正通过 `supersedes` 保留审计链。

MySQL 是记忆事实源，Qdrant 是可重建检索索引。增量索引由 Outbox 异步驱动。召回结合 dense/sparse、元数据过滤、时间衰减、置信度与重排；历史记忆只能作为先验，不能覆盖当前证据。

## 合成数据、安全与恢复

隐藏根因只存在于数据生成和离线评测侧。运行时 Service、Gateway、Agent、模型 Prompt 和 IQL Policy 不得导入或读取 Oracle。合成数据先物化到业务表，Agent 只能经工具访问公开视图。

高风险动作需要 approver 审批。模拟执行必须改变合成环境并生成新的指标时间窗口，`verify_recovery` 使用处置前后统计比较，不能固定返回成功。错误动作、错误归因和自然恢复不得伪装成处置成功。

## SFT/DPO、RL 与评测边界

SFT/DPO 数据复用运行时 Planner/Finalizer Schema，包含动态 `available_tools`、AgentState、假设、Evidence ID 和预算；Prompt 不得泄漏隐藏真值。DPO rejected 样本覆盖跳过 Preflight、重复调用、忽略冲突、越权和过早结束。

IQL 运行时 Policy 与 Training Environment 完全分离。IQL 只从 Capability Resolver 给出的只读候选动作中选择动作类型，参数由受控解析器生成；奖励和 Oracle 只存在于离线环境。审批与执行动作不属于 RL 动作空间。

旧 `evaluation_baseline.json` 只代表固定流程 v1 历史结果，与新 AgentState、动态工具集和 LLM-first 协议不兼容。本轮只更新接口，不训练、不生成 benchmark、不预写提升结论。

## 可观测性

API/SSE 暴露生命周期、推理阶段、假设、证据、模型元数据、知识索引版本和转人工原因，但不暴露 API Key、完整 Prompt 或隐式思维链。模型调用、工具调用、审批和记忆写入均使用幂等键并保留 Trace ID。
