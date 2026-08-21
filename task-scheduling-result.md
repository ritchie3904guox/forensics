# 任务编排评测改造与结果

Run ID：`20260820-task-scheduling-observable-policy-v1`

- 执行日期：2026-08-20
- 代码基线：`e5d8a3f`（执行时工作区包含未提交修改）
- Python：3.12.13
- 场景随机种子：`8000..8215`
- 调度随机种子：`20260820`
- Bootstrap：10,000 次场景级配对重采样

## 1. 结论

本次评测修正了原 Orchestrator scripted fixture 的三个主要问题：Planner 读取隐藏根因、每类根因固定一条工具路径、把同一场景的重复运行当作独立样本。

改造后，Baseline 与 Current 使用相同的生产 `AdaptiveInvestigationOrchestrator`、预检、工具注册表、Safety Gate、Evidence Gate 和证据归因逻辑，仅替换任务调度策略。Planner 与 Finalizer 都不读取 `hidden_root_cause`；隐藏真值仅在运行结束后计算准确率。Current 的每次重复使用不同但可复现的探查顺序，并根据已获得的可见证据提前停止或补充取证。

在 216 个合成场景、每个场景 5 次重复的配对评测中，两种策略的根因和处置准确率均为 100.00%。在质量不下降的前提下，Current 相对 Baseline：

- 平均实际工具调用由 5.33 降至 4.07，下降 1.26 次（23.66%）。
- 强制预检后的平均自适应调用由 3.33 降至 2.07，下降 1.26 次（37.86%）。
- 平均工具成本由 3.83 降至 2.72，下降 1.11 个预算单位（28.99%）。
- 平均无关调用由 2.33 降至 1.07，下降 1.26 次（54.09%）。
- 相同工具、相同参数的重复提议由 0.67 次/episode 降至 0；两种策略的重复实际执行次数都为 0，说明 Safety Gate 阻止了 Baseline 的重复提议进入执行。
- 在 144 个需要自适应调查的异常场景中，多次运行的工具路径两两完全一致率由 100.00% 降至 7.43%，不再是每次都走同一条固定路径。

这些结果证明的是受控、不可见真值的调度策略模拟，不是实际 LLM Planner 的线上收益。当前结果可以用于说明编排规则和评测设计，不应表述为“真实大模型工具调用下降 23.66%”。

## 2. 原评测的问题

原 `scripted_protocol_upper_bound` 由 `scripted_planner_for_scenario` 直接读取 `scenario.hidden_root_cause`，再按根因返回预设工具序列。六类根因的 Current 步数固定为 `2/2/4/4/3/3`，因此场景均衡时平均值必然为 3.00；同一场景重复 5 次也不会产生新路径。

原统计还存在以下口径问题：

1. `average_steps = len(result.steps)` 只统计成功执行并写入证据账本的调用，不包含 Planner 提出的重复调用、被 Gate 拒绝的调用和重规划。
2. 1,080 个 episode 来自 `216 × 5`，但置信区间没有按场景聚类，重复运行被当作完全独立观察。
3. 只比较平均步骤，缺少任务成功率、根因准确率和处置准确率约束；调用更少也可能来自提前失败。
4. Baseline 和 Current 同时改变了推理策略与路径知识，Delta 无法单独归因到任务调度。

## 3. 本次改动

### 3.1 新增独立任务调度轨道

新增 `benchmarks/forensics/tracks/task_scheduling.py`，并注册为 `task_scheduling` benchmark track。

该轨道让 Baseline 和 Current 共用：

- `AdaptiveInvestigationOrchestrator`
- 两项强制预检：`get_experiment_summary`、`check_sample_ratio`
- 同一生产工具注册表及工具成本
- `SafetyGate` 重复、权限、参数和预算校验
- `EvidenceGate` 引用与最低证据校验
- 同一个只基于可见证据的 Finalizer

唯一自变量是 Planner 的任务调度策略。

### 3.2 Baseline：静态清单且不使用调用历史

Baseline 名称为 `static_checklist_without_history`。

当预检不能直接结束调查时，它按照固定清单依次调用业务事件、平台分群、Android 发布、渠道分群和用户反馈，并模拟一次同工具同参数的重复提议。重复提议会被生产 Safety Gate 拒绝，之后继续完成清单。

该 Baseline 用于表示“静态全量检查且没有历史去重”的受控失败模式。它不是对任意真实模型重复调用率的估计。

### 3.3 Current：只根据可见证据自适应调度

Current 名称为 `observable_adaptive_scheduler`。

它只能读取 Planner context 中的公开状态、工具历史和证据：

- 预检发现正常波动或 SRM 时直接进入归因。
- 业务事件已暴露 telemetry 或 inventory 信号时停止继续探查。
- 发现 channel 信号后只补渠道分群证据。
- 发现 Android 发布或平台异常后补齐另一类交叉证据。
- 没有充分证据时，从尚未调用的只读探查工具中继续选择。

每个重复 episode 使用不同但固定种子可复现的初始探查顺序，因此相同场景可以产生不同路径；停止与补证仍由返回的可见证据决定。

### 3.4 真值隔离

Planner 和 Finalizer 均不接收也不读取：

- `hidden_root_cause`
- `scenario_type`
- `recommended_action`

这些字段只在 episode 完成后用于离线打分和判断最小相关工具集合。评测详情中显式记录 `truth_visible_to_planner=false`。

### 3.5 指标口径拆分

本次分别统计：

- Planner 提议数及其中的同工具同参数重复提议；
- Safety Gate 拒绝数；
- 实际执行并写入 Evidence Ledger 的工具调用数；
- 强制预检后的自适应调用数；
- 同工具同参数的重复实际执行数；
- 相对离线最小证据路径的无关调用数；
- 工具成本；
- 根因、处置和二者同时正确的任务成功率；
- 同一异常场景多次运行的路径完全一致率。

因此，“重复提议被拦截”和“调度器主动避免重复”不再混为一个指标。

### 3.6 场景级统计

每个系统共执行 1,080 个 episode，但统计单位是 216 个场景：先在每个场景内部聚合 5 次重复，再对 216 对场景均值进行配对 bootstrap。表中常规指标 `N=216`，而路径一致率只计算需要自适应调查的四类异常场景，因此 `N=144`。

## 4. 评测配置

| 项目 | 配置 |
|---|---|
| 场景 | 216 个不同种子的合成场景 |
| 根因类型 | 6 类，每类 36 个场景 |
| 重复次数 | 每个场景、每个系统各 5 次 |
| Episode | Baseline 1,080；Current 1,080；合计 2,160 |
| Baseline | `static_checklist_without_history` |
| Current | `observable_adaptive_scheduler` |
| 运行组件 | 生产 Orchestrator、工具、Safety Gate、Evidence Gate |
| 推理组件 | 确定性可观察策略模拟，不调用真实 LLM |
| 配对单位 | 相同场景、相同重复索引 |
| 置信区间 | 场景级配对 bootstrap，10,000 次 |

两种策略的终态分布相同：

| 终态 | Baseline | Current |
|---|---:|---:|
| `completed` | 720 | 720 |
| `awaiting_approval` | 360 | 360 |

`awaiting_approval` 对应需要回滚发布或暂停实验的高风险建议，属于本轨道预期的成功终态。

## 5. Baseline / Current / Delta

Delta 定义为 `Current - Baseline`。调用、成本、重复和路径一致率越低越好；准确率越高越好。95% CI 均为 Delta 的置信区间。

| 指标 | Baseline | Current | Delta | 相对变化 | 95% CI | N |
|---|---:|---:|---:|---:|---:|---:|
| 任务成功率 | 100.00% | 100.00% | 0.00 pp | 0.00% | [0.00, 0.00] pp | 216 |
| 根因准确率 | 100.00% | 100.00% | 0.00 pp | 0.00% | [0.00, 0.00] pp | 216 |
| 处置准确率 | 100.00% | 100.00% | 0.00 pp | 0.00% | [0.00, 0.00] pp | 216 |
| 平均实际工具调用 | 5.33 | 4.07 | -1.26 | -23.66% | [-1.39, -1.12] | 216 |
| 平均自适应工具调用 | 3.33 | 2.07 | -1.26 | -37.86% | [-1.39, -1.13] | 216 |
| 平均工具成本 | 3.83 | 2.72 | -1.11 | -28.99% | [-1.23, -0.99] | 216 |
| 平均无关工具调用 | 2.33 | 1.07 | -1.26 | -54.09% | [-1.40, -1.13] | 216 |
| 平均重复提议 | 0.67 | 0.00 | -0.67 | -100.00% | [-0.73, -0.60] | 216 |
| 平均被拒工具提议 | 0.67 | 0.00 | -0.67 | -100.00% | [-0.73, -0.60] | 216 |
| 平均重复实际执行 | 0.00 | 0.00 | 0.00 | — | [0.00, 0.00] | 216 |
| 异常场景重复路径完全一致率 | 100.00% | 7.43% | -92.57 pp | -92.57% | [-94.38, -90.56] pp | 144 |

辅助诊断：Baseline 在全部 episode 中产生 2 种全局执行路径，Current 产生 109 种。路径种类不是越多越好，因此只作为“当前评测已摆脱单一固定路径”的诊断证据，不作为核心性能指标。

## 6. 结果解释

### 6.1 调用减少不是以失败换来的

Baseline 和 Current 的任务成功率、根因准确率和处置准确率完全一致，终态分布也一致。因此本次调用与成本下降不是通过提前失败、错误停止或绕过高风险审批获得的。

### 6.2 重复提议与重复执行已经分开

Baseline 平均产生 0.67 次重复提议，这些提议全部被 Safety Gate 拒绝，所以重复实际执行仍为 0。Current 在生成下一步调用前读取工具历史，重复提议和被拒调用均为 0。

这分别验证了两层能力：

1. Safety Gate 可以保证错误提议不产生重复执行和重复成本。
2. History-aware 调度可以在进入 Gate 前避免无效提议和重规划。

### 6.3 路径不再由根因标签硬编码

Current 在异常场景上的重复路径完全一致率为 7.43%，而不是原 scripted fixture 的 100%。不过路径变化来自带固定种子的策略模拟，不等价于真实模型采样多样性。

## 7. 验证记录

针对性与 CLI 集成测试：

```text
4 passed, 2 warnings in 61.19s
```

覆盖内容：

- Planner 真值隔离标记；
- Baseline/Current 质量持平；
- Current 实际调用数下降；
- 重复提议被统计且没有重复执行；
- 置信区间样本量按场景而不是 episode 计算；
- 多次重复产生不同执行路径；
- 新轨道可由 benchmark CLI 注册、运行并生成报告。

同时执行：

```powershell
.\.demo-venv\Scripts\python.exe -m compileall -q backend/app benchmarks/forensics
```

语法检查通过。本次没有运行整个仓库的全部测试套件。

## 8. 复现方法

在项目根目录运行：

```powershell
$env:PYTHONPATH="$PWD;$PWD\backend"
@'
from app.experiment_domain import ScenarioType
from app.simulator import generate_scenario
from benchmarks.forensics.tracks.task_scheduling import run_task_scheduling_track

kinds = list(ScenarioType)
scenarios = [
    generate_scenario(kinds[index % len(kinds)], seed=8000 + index, split="test")
    for index in range(216)
]
result = run_task_scheduling_track(
    scenarios=scenarios,
    repeats=5,
    seed=20260820,
    bootstrap_samples=10_000,
)
for metric in result.comparisons:
    print(metric)
print(result.details)
'@ | .\.demo-venv\Scripts\python.exe -
```

也可以通过统一 CLI 运行按 profile 配置的版本：

```powershell
$env:PYTHONPATH="$PWD;$PWD\backend"
.\.demo-venv\Scripts\python.exe -m benchmarks.forensics.cli run `
  --profile standard `
  --track task_scheduling `
  --run-id task-scheduling-standard
```

## 9. 变更文件

- `benchmarks/forensics/tracks/task_scheduling.py`：新增真值隔离的 Baseline/Current 调度器、配对运行、指标拆分、路径诊断和场景级 bootstrap。
- `backend/tests/test_benchmark_task_scheduling.py`：新增质量守恒、重复提议、重复执行、聚类样本量和路径变化测试。
- `benchmarks/forensics/registry.py`：注册 `task_scheduling` 轨道。
- `benchmarks/forensics/catalog.py`：补充轨道与指标解释。
- `backend/tests/test_benchmark_cli.py`：轨道数断言改为读取注册表，避免新增轨道后硬编码失效。

## 10. 局限与下一步

1. **仍是合成数据。** 216 个场景虽然使用不同种子，但仍来自 6 类生成模板，不代表 216 种真实事故结构。
2. **不是实际 LLM。** Current 是确定性、可复现的可观察策略模拟，验证的是调度机制和评测口径，不证明某个线上模型能达到相同收益。
3. **Baseline 是受控消融。** 它有意表示静态全量清单和缺少历史去重的失败模式；`重复提议下降 100%` 不能外推为相对任意 Agent 的生产收益。
4. **路径多样性不是目标本身。** 7.43% 只说明重复运行不再完全相同；随机绕路也会增加多样性，所以必须与成功率、调用数和无关调用数联合解释。
5. **最小相关工具集合由离线规则定义。** “无关调用”适合此封闭场景，但真实事故可能需要探索当前 oracle 未列出的工具。
6. **准确率 100% 是封闭任务结果。** 共享 Finalizer 面向这 6 类结构化信号编写，只用于控制调度对比中的结论质量，不代表开放世界归因准确率。

下一轮若要形成可直接用于简历的模型效果数字，应接入真实 Planner/Finalizer，并增加：

- 未见事故模板、缺失信号、冲突证据和干扰事件；
- 相同模型、相同 Prompt 下“完整工具目录 vs 动态裁剪”的严格消融；
- 多个模型采样种子和温度设置；
- 人工复核的根因、必要证据和可接受工具路径；
- 失败约束下的效率指标，例如仅在成功 episode 上比较调用数，并同时报告全量失败率；
- 以真实场景为聚类单位的置信区间。

## 11. 简历表述建议

当前结果可以谨慎写成：

> 设计预检—自适应取证—证据归因三阶段调查编排，并按调查状态、调用历史和预算动态裁剪工具集；在 216 个合成场景的真值隔离配对评测中，保持根因与处置准确率不变，将平均实际工具调用由 5.33 降至 4.07（23.66%），重复提议降至 0。

面试时需要主动说明：该数字来自可观察策略模拟和受控消融，不是真实 LLM 线上 A/B 结果。
