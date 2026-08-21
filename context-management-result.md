# 上下文管理机制改造与评测结果

## 1. 结论

本次在不改变 Planner/Finalizer 生产编排流程的前提下，修复了上下文组装模块的三项缺陷：固定分区预算无法复用、普通证据按输入顺序裁剪、完整证据索引缺少独立边界。同时重做上下文 Benchmark，删除将 Baseline 指标直接写成 0 的做法，并用可运行的旧策略作为对照。

当前实现相较固定分区 FIFO Baseline：

- 关键证据详情直接保留率由 72.55% 提升至 95.41%，增加 22.86 个百分点；
- 决策关键信息完整保留率由 35.04% 提升至 82.48%，增加 47.45 个百分点；
- 关键证据索引、冲突证据、安全约束、信任分区和索引引用解析在两种方案中均保持 100%，不再把结构性不变量包装成 Current 独有提升；
- 137 个 Current 快照全部满足 24,000 字符硬预算，Baseline 有 1 个样本超限；
- Current 相对等价未裁剪上下文平均节省 43.93% 字符，但比 Baseline 多使用 14.86 个百分点的字符预算。额外字符用于把更多关键证据详情直接提供给模型，因此这是“预算内提高信息保留”的取舍，不是压缩率全面优于 Baseline。

## 2. 修改后的机制

### 2.1 角色和信任分区

保留原有角色化上下文：

- Planner 接收调查状态、可用工具、假设、证据、近期步骤和历史记忆；
- Finalizer 只接收形成结论所需的状态、假设和证据，不携带 Planner 工具目录及历史记忆；
- 指标、分群和发布等可信事实进入 `trusted_context`；
- 反馈、Runbook 和历史记忆进入 `untrusted_context`，并标注为只能作为数据使用。

### 2.2 证据优先级

旧实现使用输入顺序执行贪心裁剪，早期普通证据可能占满预算，导致后出现或被当前假设引用的证据详情被删除。

当前实现按以下信息调整普通可信证据的保留顺序：

1. 被当前假设引用的证据优先；
2. 同一优先级内，较新的证据优先；
3. 已识别的冲突证据、实验摘要和强制预检证据仍进入保护区，不参与普通详情裁剪；
4. `supported`、`active` 和 `open` 假设优先于 `rejected` 假设。

该排序只决定预算不足时谁直接进入模型快照，不修改完整调查账本中的原始证据。

### 2.3 动态预算复用

旧实现为假设、证据、步骤、记忆、Runbook、反馈和工具分别设置固定预算。某个分区为空时，其预算不能被其他分区使用。

当前实现分两阶段分配预算：

1. 各分区先在自己的基础预算内选择内容；
2. 汇总未使用预算，并按“证据、假设、工具、近期步骤、记忆、Runbook、反馈”的顺序分配给仍有内容被裁剪的分区。

因此在没有反馈、Runbook 或历史记忆的调查中，空闲预算可以用于保留更多证据详情，而不会突破总预算。

### 2.4 证据索引和总快照边界

新增 `evidence_index_characters=8_000` 独立预算。索引超限时优先保留：

- 被假设引用的证据；
- 强制预检证据；
- 已标记的冲突证据；
- 较新的证据。

索引恢复为原始时间顺序输出，方便审计。`compaction.omitted_evidence_index_entries` 记录被省略的索引数量。

分区选择完成后，系统再次核对完整 canonical JSON 大小。若仍超过 24,000 字符，则按低优先级顺序继续删除可选内容，最后才删除未被假设或强制规则引用的证据索引。保护区本身超过预算时仍抛出 `ContextBudgetExceeded`，不会静默删除强制证据或冲突证据。

新增的 220 条证据边界测试验证：快照保持在 24,000 字符内，同时保留被假设引用的早期证据和最新证据索引。

## 3. 具体代码改动

- `backend/app/agent_context.py`
  - 新增 `ContextAssemblyPolicy`，可分别控制证据优先级、空闲预算复用和索引边界；
  - `ContextBudget` 新增证据索引字符预算；
  - 新增证据与假设优先级排序；
  - 新增跨分区空闲预算重分配；
  - 新增索引裁剪计数和总快照二次收缩；
  - 保持 Finalizer 超预算时失败关闭的行为。
- `benchmarks/forensics/generators/traces.py`
  - 关键证据由固定三个位置改为每例随机 2～6 个位置；
  - 冲突证据由固定中点改为每例随机 1～3 个关键位置；
  - 不可信证据不再按固定步长生成。
- `benchmarks/forensics/tracks/context.py`
  - Baseline 改为可运行的固定分区 FIFO 策略；
  - Baseline 与 Current 使用相同的角色分区、安全约束和输入；
  - 安全约束、信任隔离和引用解析均从实际 Baseline 快照测量，不再写死为 0；
  - “决策关键信息完整保留率”新增关键证据详情必须完整保留的条件；
  - payload 大小和历史记忆数量按样本随机变化。
- `benchmarks/forensics/registry.py`
  - 标准档由 48 个机械重复样本调整为 137 个确定性随机样本；
  - trace 长度为 5～140 步，包含固定边界样本，其余使用三角分布抽样。
- `benchmarks/forensics/catalog.py`
  - 同步评测场景、Baseline 和指标定义。
- `backend/tests/test_agent_context.py`、`backend/tests/test_benchmark_context.py`
  - 增加动态预算、证据优先级、长索引边界和真实 Baseline 的回归测试。

## 4. 评测设计

### 4.1 数据集

标准档包含 137 条固定随机种子生成的合成 trace：

- 步数覆盖 5～140，不再重复固定的 8 种长度；
- 每例包含 2～6 条随机位置的关键证据；
- 每例包含 1～3 条随机位置的冲突证据；
- 单条证据 payload 包含 5～120 行随机长度数据；
- 不可信反馈和历史记忆数量随样本变化；
- 包含一个引用关键证据的 supported 假设，用于检验相关性优先级。

所有样本均为确定性合成数据，随机种子为 `42`，不读取生产调查或隐藏线上数据。

### 4.2 Baseline

Baseline 为 `fixed_partition_fifo_context`，代表改造前的上下文策略：

- 使用相同的角色化结构、信任分区和安全约束；
- 每个分区使用固定预算，空闲预算不跨分区复用；
- 普通证据按输入顺序进行 FIFO 贪心选择；
- 证据索引不设独立分区上限；
- 使用较大的运行上限完成快照组装，再按实际序列化大小判断其是否满足 24,000 字符生产预算。

这是一套可实际运行和序列化的对照策略，不再混用“尾部 5 条”和“完全未裁剪上下文”，也不把安全或隔离指标人为置零。

### 4.3 Current

Current 为 `current_structured_context`，启用证据优先级、动态预算复用、索引独立预算和总快照二次边界控制。

### 4.4 指标口径

- `Delta = Current - Baseline`；
- 保留率和预算达标率越高越好；
- 字符/token 压缩比越低越好；
- 95% CI 基于逐样本配对 Bootstrap；
- 压缩比的分母是相同输入下的等价未裁剪结构化快照。

## 5. Baseline / Current / Delta

| 指标                 | Baseline | Current | Delta（百分点） |   N | Delta 95% CI（百分点） |
| ------------------ | -------: | ------: | ---------: | --: | ----------------: |
| 关键证据索引保留率          |  100.00% | 100.00% |       0.00 | 137 |      [0.00, 0.00] |
| 关键证据详情直接保留率        |   72.55% |  95.41% |     +22.86 | 137 |  [+19.18, +26.65] |
| 冲突证据保留率            |  100.00% | 100.00% |       0.00 | 137 |      [0.00, 0.00] |
| 安全约束保留率            |  100.00% | 100.00% |       0.00 | 137 |      [0.00, 0.00] |
| 不可信内容未进入可信分区的比例    |  100.00% | 100.00% |       0.00 | 137 |      [0.00, 0.00] |
| 证据索引引用解析率          |  100.00% | 100.00% |       0.00 | 137 |      [0.00, 0.00] |
| 决策关键信息完整保留率        |   35.04% |  82.48% |     +47.45 | 137 |  [+37.96, +55.47] |
| 字符压缩比（越低越好）        |   41.21% |  56.07% |     +14.86 | 137 |  [+13.27, +16.23] |
| 估算 token 压缩比（越低越好） |   39.02% |  58.77% |     +19.75 | 137 |  [+17.96, +21.54] |
| 24,000 字符预算达标率     |   99.27% | 100.00% |      +0.73 | 137 |     [0.00, +2.19] |

字符与 token 压缩比的正 Delta 表示 Current 使用了更多上下文，不是压缩改善。Current 将旧策略中闲置的分区预算用于关键证据详情，使详情保留率和完整决策信息显著提高。两种方案相对未裁剪上下文的字符节省率分别为 58.79% 和 43.93%。

预算达标率 Delta 的置信区间包含 0，当前样本不足以证明达标率存在稳定提升；Current 的 100%主要来自显式硬边界，应作为回归门禁而非泛化效果宣传。

## 6. 指标解释与限制

### 6.1 为什么结构性指标都是 100%

Baseline 与 Current 都保留原有角色结构、冲突保护、安全约束和信任分区，因此这些指标没有差异。这些 100%只证明固定合成场景中的代码不变量生效，不能解释为开放环境下实现 100% 安全或冲突识别。

### 6.2 决策关键信息完整保留率

单个样本只有同时满足以下条件才计为通过：

1. 全部关键证据 ID 仍在索引中；
2. 全部关键证据详情直接可见；
3. 已标注的冲突证据完整保留；
4. 不可信注入文本未进入可信分区；
5. 快照中的证据索引引用均能从完整 trace 解析。

该指标从 35.04% 提升至 82.48%，但仍未达到 100%。剩余失败主要发生在大 payload 与多条关键证据同时竞争预算的样本中。

### 6.3 token 指标

估算 token 比率使用确定性词法切分，不是实际模型供应商 tokenizer，不能直接换算真实 API 计费。生产使用前仍应接入模型对应 tokenizer，并预留输出和系统提示预算。

### 6.4 本次没有修改的生产流程问题

按本次范围要求，以下问题没有改动：

1. `EvidenceDetailResolver` 尚未作为 Planner 可调用的生产回查入口；索引引用可由组件解析，不代表模型能够自主取回省略详情。
2. `AdaptiveOrchestrator` 仍将本次调查的全部证据 ID 作为 Finalizer 必需证据。长调查或大 payload 可能触发 `ContextBudgetExceeded` 并安全降级为 `needs_human`。
3. 信任分区依据 `evidence_type` 分类，属于结构化提示边界，不是模型级安全隔离。
4. 当前 Benchmark 只评估上下文结构和信息保留，没有使用真实 LLM 测量压缩前后的根因准确率、模型调用成本或累计输入 token。

## 7. 简历表述建议

准确版本：

> **上下文管理**：针对多步调查中的上下文膨胀与关键证据丢失，设计证据优先级、动态分区预算和有界索引机制；137 条 5～140 步合成 trace 中，关键证据详情保留率由 72.55%提升至 95.41%，决策关键信息完整保留率由 35.04%提升至 82.48%，并将全部快照控制在 24,000 字符内。

不建议继续使用“字符开销降低 38.84%”作为改造前后收益，因为新 Baseline 表明 Current 为保留更多关键详情主动使用了更多可用预算。可以单独说明 Current 相对未裁剪上下文平均节省 43.93% 字符，但不能表述为相对 Baseline 的降低。

## 8. 验证与复现

评测日期：2026-08-20。

验证结果：

```text
上下文、生成器及 Benchmark CLI：18 passed
Orchestrator 与 Checkpoint 集成：23 passed
compileall：通过
git diff --check：通过
```

复现标准档上下文评测：

```powershell
$env:PYTHONPATH = "$PWD\backend;$PWD"
.demo-venv\Scripts\python.exe -c "from pathlib import Path; from benchmarks.forensics.config import BenchmarkProfile; from benchmarks.forensics.registry import run_registered_track; result=run_registered_track('context', profile=BenchmarkProfile.STANDARD, work_dir=Path('artifacts/context'), seed=42); print(result)"
```

运行相关测试：

```powershell
$env:PYTHONPATH = "$PWD\backend;$PWD"
.demo-venv\Scripts\python.exe -m pytest backend/tests/test_agent_context.py backend/tests/test_benchmark_context.py backend/tests/test_benchmark_generators.py backend/tests/test_benchmark_cli.py -q
.demo-venv\Scripts\python.exe -m pytest backend/tests/test_adaptive_orchestrator.py backend/tests/test_checkpoint_resume.py -q
```
