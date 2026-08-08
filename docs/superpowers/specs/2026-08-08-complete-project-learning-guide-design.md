# ExperimentOps 完整项目学习教材设计

**日期：** 2026-08-08

**状态：** 已获用户批准，等待实施计划

**目标文件：** `docs/complete-project-learning-guide.md`

## 1. 背景与问题

仓库已经包含 README、架构、技术速查、用户、部署、数据卡和开发历史等文档，但这些资料按用途分散。它们可以回答局部问题，却不足以让新读者形成以下完整认知：

- 项目解决什么生产问题，为什么值得建设；
- 用户从哪里进入，Agent 从哪里开始，最终结果从哪里输出；
- 一次调查如何跨越前端、API、数据库、Outbox、Worker、模型、工具、证据、审批和记忆；
- 每个模块的内部机制、结构化数据、失败路径和安全边界；
- 当前真正装配的 ExperimentOps 生产框架与仓库遗留 Research Copilot 模块有何区别；
- 如何沿源码和测试继续学习、调试及安全扩展。

本设计新增一份自包含的主教材，消除知识碎片化。现有文档继续承担速查、运维和规范职责，不被主教材替换。

## 2. 目标与非目标

### 2.1 目标

主教材必须：

1. 以具备 Python 基础的读者为起点，分层推进到源码级理解；
2. 深入讲解当前由 `app.main` 装配的 ExperimentOps 生产链路；
3. 从用户启动调查一直追踪到安全终点、审批、恢复和反馈；
4. 逐项解释技术栈在本项目中的实际职责、调用位置、替换边界和失效影响；
5. 对生产链路关键结构提供全量字段字典；
6. 对核心模块统一提供定位、源码、输入输出、机制、数据、示例、失败、安全、测试和扩展说明；
7. 使用一个 Android 支付回归案例贯穿各章，并使用 SRM、正常波动和模型故障作为反例；
8. 明确在线运行、离线 Runbook 构建、对齐训练和 IQL 实验的权限边界；
9. 将未由当前入口装配的历史模块放入独立附录并显式标记；
10. 通过自动化契约测试验证章节、关键符号、字段、链接和过期说法。

### 2.2 非目标

本任务不：

- 修改模型后端、Qdrant 运行机制、工具注册、Orchestrator、SFT/DPO、IQL 或 benchmark；
- 重复粘贴服务器和单 VM 部署文档的全部命令；
- 发布新的 benchmark 数字、效果优越性或未经真实验收的生产声明；
- 把历史 Research Copilot 模块描述为当前生产能力；
- 大段复制源码或绑定大量易失效行号；
- 执行 Step 14 的真实 Qdrant、真实 DeepSeek 或完整外部验收。

## 3. 读者与阅读体验

### 3.1 目标读者

读者具备基本 Python 阅读能力，但不假设已经熟悉 FastAPI、Celery、SQLAlchemy、Qdrant、混合检索或 LLM Agent。

教材采用三层深度：

1. **业务层：** 先理解问题、价值、用户和主要结果；
2. **系统层：** 再理解组件、数据链路、状态和权限边界；
3. **源码层：** 最后深入类、函数、结构字段、错误、测试和扩展。

### 3.2 源码引用规则

引用统一采用：

```text
backend/app/adaptive_orchestrator.py
  - AdaptiveInvestigationOrchestrator.run(...)
  - EvidenceGate.validate(...)
```

不为所有说明固定当前行号。关键机制可提供精简伪代码或小段示例，但不得复制大段实现。章节末尾提供源码与测试索引。

## 4. 范围边界

### 4.1 主体范围

主体详细覆盖当前 ExperimentOps 生产框架：

- `app.main` 和 `create_experiment_app` 装配；
- FastAPI 页面、认证、API、SSE、health/readiness；
- ExperimentStore 和生产数据库模型；
- Outbox、Celery、Worker 和持久事件；
- Policy Router、LLM Planner/Finalizer、模型后端；
- AgentState、上下文预算、工具注册和安全门；
- 证据、假设、Finalizer Evidence Gate；
- Runbook 离线构建、Qdrant alias 和在线检索；
- 事故记忆生命周期与持久向量索引；
- 审批、动作执行和恢复验证；
- SFT/DPO 数据协议及 IQL 离线边界；
- 可观测性、安全、测试和部署导读。

### 4.2 历史附录范围

以下未由当前 `app.main` 装配的早期 Research Copilot 模块只在附录介绍：

- `models.py`、`db_models.py` 和通用 research 数据模型；
- `services.py` 中的研究规划、检索、回答和通用 Agent 辅助；
- `asset_ingest.py`、`document_processing.py`；
- `memory_manager.py`、`semantic_store.py`、`vector_store.py`；
- `mcp_client.py`、`live_tools.py`；
- `specs/workflows/research-copilot.yaml`。

附录必须对每组模块说明原始职责、当前装配状态、与 ExperimentOps 的关系、可复用思想以及不可误认的能力。附录不对每个历史结构做全量字段字典。

## 5. 文档组织方案

采用“端到端主线教材 + 模块深潜 + 字段字典”，而不是按文件罗列或拆成多个专题。

### 5.1 章节结构

主教材包含以下有序章节：

1. 阅读指南；
2. 项目整体描述；
3. 生产价值与应用场景；
4. 技术栈全景；
5. 系统总体架构；
6. 用户入口与前端页面；
7. 一次调查的完整数据链路；
8. Agent 核心机制深潜；
9. 知识与记忆系统深潜；
10. 持久化与异步工作流；
11. 审批、动作和恢复；
12. API 与结构化数据全量字典；
13. 策略与离线学习；
14. 可靠性、安全与可观测性；
15. 测试体系；
16. 部署、运行和调试导读；
17. 扩展指南；
18. 历史/未启用模块附录；
19. 术语表与源码索引。

### 5.2 现有文档关系

- `README.md` 和 `README.zh-CN.md` 增加主教材入口；
- `docs/project-technical-reference.md` 保持“速查”定位并链接主教材；
- 主教材链接架构 ADR、设计规格、用户手册、数据卡和部署文档；
- 现有专项文档不复制到主教材，只对需要建立理解的机制做解释并交叉引用。

## 6. 端到端数据链路设计

教材的中心主线如下：

```text
用户/前端
-> FastAPI 鉴权与调查创建
-> MySQL 调查记录 + Transactional Outbox
-> Redis/Celery Worker
-> Policy Router
-> AgentState + ContextAssembler
-> LLM Planner
-> Tool Registry + SafetyGate
-> ToolObservation -> Evidence -> Hypothesis
-> 循环或 LLM Finalizer
-> Evidence Gate
-> completed | needs_human | awaiting_approval
-> Approver -> Action Executor -> Recovery Verification
-> Feedback -> Incident Memory Lifecycle
```

数据链路按步骤拆解。每一步必须列出：

| 维度 | 必须回答的问题 |
|---|---|
| 调用方 | 谁触发这一步 |
| 入口 | API、函数、任务或命令是什么 |
| 输入 | 类型、字段和来源 |
| 校验 | Schema、权限、状态、预算或版本检查 |
| 处理 | 核心算法或状态转换 |
| 持久化 | 写入哪些表、记录或事件 |
| 外部副作用 | 是否调用模型、Redis、Qdrant 或执行器 |
| 输出 | 返回类型、字段和消费者 |
| 失败 | 异常、HTTP、状态或错误字段 |
| 下一跳 | 成功或失败后进入哪里 |

入口与出口至少覆盖：

- 用户通过静态前端或 API登录；
- Analyst 创建调查；
- API 返回 202/pending；
- Worker 异步推进调查；
- 前端通过 GET 与 SSE 获取实时/持久状态；
- 调查进入 `completed`、`needs_human` 或 `awaiting_approval`；
- Approver 决定并触发受控执行；
- 恢复验证结果回写；
- Analyst 提交反馈，形成记忆候选。

## 7. 技术栈讲解设计

每项技术不得只列名称。统一说明：

1. 技术本身解决什么通用问题；
2. 在本项目中的具体职责；
3. 对应源码或配置；
4. 与上下游如何交互；
5. 为什么当前选择适合此边界；
6. 可替换点与替换成本；
7. 不可用时用户和系统看到什么。

必须覆盖：

- Python 与类型注解；
- FastAPI、Pydantic v2；
- SQLAlchemy、Alembic、MySQL；
- Redis、Celery、Transactional Outbox；
- Qdrant；
- BGE-M3、BM25 和融合检索；
- DeepSeek/OpenAI-compatible model transport；
- MinIO；
- Nginx；
- Prometheus 与结构化日志；
- PyTorch、PEFT、TRL/datasets/accelerate；
- pytest；
- Docker Compose。

MinIO 当前位于平台存储边界，但 ExperimentOps 主调查链路不应被误写为每轮都直接使用 MinIO。教材必须区分“已装配主链路”“基础设施边界”和“历史模块用途”。

## 8. 核心模块统一模板

每个核心模块使用下列十段结构。

### 8.1 模块定位

说明问题、职责、边界、上下游、权限和明确禁止事项。

### 8.2 源码组成

列出文件、类、函数及职责，描述跨文件协作，不用一句话代替机制。

### 8.3 输入与输出

使用统一 I/O 表：输入来源、输入结构、前置条件、正常输出、持久化、外部副作用、失败输出和下一跳。

### 8.4 内部执行机制

使用编号过程和伪代码解释判断顺序、转换、持久化、重试、授权、恢复和终止。

### 8.5 结构化数据

解释整体用途、生产者、消费者、生命周期、持久位置及逐字段语义。

### 8.6 正常链路示例

使用贯穿 Android 支付回归案例展示真实输入、输出与状态变化。

### 8.7 失败链路示例

解释用户观察、数据库痕迹和运维定位路径。

### 8.8 设计权衡与安全不变量

解释当前设计原因、替代方案风险及不能跨越的边界。

### 8.9 测试与阅读练习

列出测试文件、专项命令、证明范围、未证明范围和源码跟踪练习。

### 8.10 扩展点

列出接口、Schema、测试、安全约束和常见错误实现。

## 9. 结构化数据字典

生产链路全量字段字典覆盖：

1. FastAPI 请求与响应 Schema；
2. ExperimentStore SQLAlchemy 表；
3. 调查生命周期、阶段和事件；
4. AgentState、ToolSpec、AuthorizedToolCall 和 ToolCallRecord；
5. PlannerDecision、PlannerToolCall、HypothesisUpdate；
6. FinalizerDecision 和 Evidence Gate 引用；
7. AgentEvidence、InvestigationStep、InvestigationResult；
8. ToolObservation 及八个工具的具体 payload；
9. RunbookDocument、RunbookChunk、manifest、build/search result；
10. IncidentMemory、搜索与 consolidation result；
11. ModelBackendConfig、ModelRequest、ModelTrace、ModelResponse；
12. Outbox、SSE event、approval、action execution 和 recovery verification；
13. ReadinessReport；
14. IQL state、argument context、action mask、checkpoint metadata、offline transition 和 training config。

每个结构先描述整体：用途、生产者、消费者、生命周期和持久位置。字段表格式固定为：

| 字段 | 类型 | 必填/默认 | 含义 | 来源 | 约束 | 下游用途 |
|---|---|---|---|---|---|---|

嵌套结构继续展开。对 `dict[str, Any]` 不得统一写成“附加数据”；若实际键由具体工具或事件决定，则逐工具或逐事件列出实际键和含义。

普通内部辅助类型按职责归组说明，不需要机械展开每个私有实现字段。

## 10. 贯穿示例与反例

### 10.1 主案例

Android 支付回归贯穿全书：

```text
实验告警
-> Android 分群异常
-> 支付漏斗下降
-> 日志错误集中
-> Trace 指向支付服务
-> 发布元数据建立时间关联
-> Runbook 提供处置建议
-> Finalizer 形成带证据引用的结论
-> Approver 批准受控动作
-> 恢复验证
-> 人工反馈
-> 事故记忆候选与晋升
```

示例中的具体字段和值必须来自 simulator、工具实现或测试 fixture，不得虚构不存在的生产连接器。

### 10.2 反例

- SRM：说明专用统计证据门；
- 正常波动：说明无动作结论也需统计支持；
- 模型无效 JSON：说明 repair 和 `needs_human`；
- 幻觉工具/非法参数：说明注册表与 Schema；
- 重复动作/预算不足：说明 mask 和 SafetyGate；
- alias 缺失：说明 readiness 与运行时只读边界；
- 审批版本冲突：说明乐观锁；
- SSE 断线：说明持久事件和 `Last-Event-ID`。

## 11. 图表设计

使用 Markdown/Mermaid，至少包含：

1. 系统组件、网络与权限边界图；
2. 用户到最终结果的完整时序图；
3. 调查生命周期状态机；
4. Planner、工具、证据和假设循环图；
5. Runbook 影子 collection 与 alias 原子切换图；
6. 事故记忆生命周期图；
7. 审批、执行与恢复时序图；
8. 在线运行、对齐训练和 IQL 离线边界图；
9. ExperimentOps 核心表关系图；
10. 故障传播与 `needs_human` 决策图。

每张图后必须有文字说明。即使渲染器不支持 Mermaid，读者仍可理解。

## 12. 前端与用户交互设计

教材明确回答“是否包含前端页面”：当前 FastAPI 在 `/` 返回 `experimentops.html`，并挂载 `/static` 的 CSS/JS。前端不是独立 SPA构建，而是仓库内原生 HTML/CSS/JavaScript 控制台。

讲解覆盖：

- 页面组成和角色；
- 登录与 token 保存；
- experiments、alerts、evaluations 查询；
- 调查创建和 idempotency key；
- 调查详情渲染；
- SSE 订阅、终态判断和重连；
- `needs_human` 显示；
- 审批表单和恢复结果；
- Demo reset 的模式与角色限制。

必须以 `experimentops.js` 的实际调用为事实源，不能把文档中的 curl 示例误写成前端实现。

## 13. 可靠性、安全与失败语义

教材必须说明：

- `/healthz` 与 `/readyz` 的差别；
- LLM required、Runbook required 和 queue required 的条件；
- 模型传输重试、结构 repair 和错误分类；
- 模型失败不自动回退 heuristic；
- `needs_human` 是安全终点，不是伪造诊断；
- JWT、RBAC、idempotency、乐观锁；
- Planner 只有只读工具权限；
- 审批、动作、恢复是独立工作流；
- synthetic hidden truth 的隔离；
- 日志/Trace/metrics 中的秘密保护；
- Worker 重试和持久事件恢复。

## 14. 测试与真实性校验

### 14.1 事实来源

教材内容按以下优先级核对：

1. 当前运行时代码和 Schema；
2. 当前测试契约；
3. 当前 Compose、migration 和 Runbook 源；
4. 规范性 ADR/设计规格；
5. 现有 README 和专项文档。

若文档与当前代码冲突，以代码、测试和规范性边界综合判断，并在教材中说明实际状态。

### 14.2 文档契约测试

扩展 `backend/tests/test_documentation.py`，验证：

- `docs/complete-project-learning-guide.md` 存在；
- 十九章按顺序存在；
- README 中英文及技术速查链接主教材；
- 教材覆盖 `app.main`、Worker、Runbook indexer、前端与训练入口；
- 八个工具名称全部出现；
- 关键 API、表、Agent/模型/证据/记忆/Outbox/审批/IQL 结构均出现；
- 关键结构字段被字段字典覆盖；
- 历史模块具有明确“当前未装配”说明；
- Markdown 本地链接有效；
- 不包含固定五步、模型失败自动回退或无需必需依赖即可完整生产运行等旧说法；
- 不包含新的 benchmark 数字。

### 14.3 验证命令

```powershell
Set-Location D:\python-projects\research-copilot\backend
..\.demo-venv\Scripts\python.exe -m pytest tests/test_documentation.py tests/test_single_vm_deployment.py -q
Set-Location ..
git diff --check
```

实施时还要执行源码符号和结构字段覆盖扫描。Step 14 的真实外部验收不属于本任务。

## 15. 文件变更设计

### 15.1 新增

- `docs/complete-project-learning-guide.md`：完整主教材。

### 15.2 修改

- `README.md`：增加完整学习教材入口；
- `README.zh-CN.md`：增加完整学习教材入口；
- `docs/project-technical-reference.md`：明确速查定位并链接主教材；
- `backend/tests/test_documentation.py`：增加教材契约、覆盖和链接测试。

不修改运行时代码、部署配置、训练代码或 benchmark。

## 16. 完成标准

任务完成必须同时满足：

1. 新读者可从用户入口完整追踪到最终出口；
2. 技术栈逐项说明在当前项目中的真实作用；
3. 每个核心模块都使用统一十段模板，或在同一大章中明确覆盖模板全部维度；
4. 生产链路关键结构具有逐字段字典；
5. 主案例和反例与当前源码/fixture 一致；
6. 当前生产模块和历史模块边界无歧义；
7. 所有 Mermaid 图有文字替代说明；
8. 无坏链接、占位符、过期运行时说法、新 benchmark 或未经验证声明；
9. 文档专项测试和 `git diff --check` 通过；
10. 只暂存学习文档任务文件并创建独立 commit；
11. 提交后停止，询问用户是否继续执行 Step 14。

## 17. 建议提交

```text
docs: add complete experimentops learning guide
```
