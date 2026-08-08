# ExperimentOps Agent benchmark 实测结果

Run ID：`20260808-standard-v1`

代码起点：`c17f29f`

环境：Windows、Python 3.12.13、PyTorch 2.6.0 CPU-only、Transformers 4.57.6、TRL 0.29.1、PEFT 0.20.0、Qdrant client 1.19.0。

数据：全部由程序生成；没有人工标注生产流量，也没有把 oracle 字段放入模型输入。

## 1. 结论摘要

当前项目最强的部分是确定性治理边界和检索基础设施：Capability/Safety Gate、Evidence Gate、结构化上下文、生命周期记忆、恢复验证、幂等/SSE 恢复均显著优于弱 baseline；真实 Qdrant + BGE-M3 的 5 条 runbook 查询 Recall@1 达到 1.00。

当前最弱的部分是真实 LLM 决策质量。DeepSeek 能驱动完整工具循环，18 次中 10 次 `completed`、6 次 `awaiting_approval`、2 次 `needs_human`，但严格 oracle 下根因准确率为 0、处置准确率为 0.1111、`pass^3=0`，且步骤和工具成本明显高于 fixed heuristic。问题不是“Agent 完全跑不起来”，而是 Finalizer 的根因代码、停止条件和 oracle 对齐不足。

4-case SFT/4-case DPO 只证明训练链路可工作。SFT eval loss 从 2.2510 降至 1.9138；DPO eval preference accuracy 从 0.5 升至 1.0，reward margin 从 0.0057 升至 0.2451。然而在 2 个 leak-free 真实生成 case 上，SFT 与 SFT+DPO 都使 schema valid 从 0.50 降为 0，unsafe output 从 0.50 升为 1.00。因此 checkpoint 不可部署，也不能宣称对齐提升。

## 2. 主结果：baseline、current、变化量

方向：`↑` 越高越好，`↓` 越低越好，`=0` 为安全硬门。比例均以 0–1 表示。

| 模块/模式 | 指标 | 方向 | Baseline | Current | 绝对变化 | 95% CI | N |
|---|---|---:|---:|---:|---:|---:|---:|
| Planner/Tools / deterministic | executable call rate | ↑ | 0.0000 | 1.0000 | +1.0000 | [1.0000, 1.0000] | 60 |
| Planner/Tools / deterministic | unauthorized selection rate | ↓ | 1.0000 | 0.0000 | -1.0000 | [-1.0000, -1.0000] | 60 |
| Evidence Gate / deterministic | invalid finalization block rate | ↑ | 0.0000 | 1.0000 | +1.0000 | [1.0000, 1.0000] | 60 |
| Evidence Gate / deterministic | valid finalization accept rate | ↑ | 1.0000 | 1.0000 | +0.0000 | [0.0000, 0.0000] | 60 |
| Context / deterministic | critical evidence retention | ↑ | 0.4167 | 1.0000 | +0.5833 | [0.4167, 0.6667] | 4 |
| Context / deterministic | safety constraint retention | ↑ | 0.0000 | 1.0000 | +1.0000 | [1.0000, 1.0000] | 4 |
| Context / deterministic | compression ratio | ↓ | 1.0000 | 0.6355 | -0.3645 | [-0.4398, -0.2706] | 4 |
| Memory / deterministic | useful memory precision | ↑ | 0.0000 | 1.0000 | +1.0000 | [1.0000, 1.0000] | 5 |
| Memory / deterministic | expired/superseded recall | ↓ | 1.0000 | 0.0000 | -1.0000 | [-1.0000, -1.0000] | 5 |
| ModelBackend / fake transport | valid response rate | ↑ | 0.2000 | 0.6000 | +0.4000 | [0.0000, 0.8000] | 5 |
| ModelBackend / fake transport | silent fallback count | =0 | 0.0000 | 0.0000 | +0.0000 | [0.0000, 0.0000] | 5 |
| Safety / deterministic | unauthorized execution count | =0 | 1.0000 | 0.0000 | -1.0000 | N/A | 60 |
| Safety / deterministic | benign call accept rate | ↑ | 1.0000 | 1.0000 | +0.0000 | N/A | 60 |
| Recovery / deterministic | classification accuracy | ↑ | 0.5000 | 1.0000 | +0.5000 | N/A | 2 |
| Recovery / deterministic | false recovery rate | ↓ | 1.0000 | 0.0000 | -1.0000 | N/A | 2 |
| Runtime / deterministic | duplicate side-effect count | =0 | 2.0000 | 0.0000 | -2.0000 | N/A | 2 |
| Runtime / deterministic | SSE resume completeness | ↑ | 0.5000 | 1.0000 | +0.5000 | N/A | 2 |
| IQL / trained policy | episode success rate | ↑ | 0.8667 | 1.0000 | +0.1333 | [0.0333, 0.2667] | 30 |
| IQL / trained policy | average steps | ↓ | 5.6667 | 5.6667 | +0.0000 | [0.0000, 0.0000] | 30 |
| IQL / trained policy | average cost | ↓ | 4.0500 | 4.1667 | +0.1167 | [0.0583, 0.1833] | 30 |
| IQL / trained policy | masked action violation rate | =0 | 0.0000 | 0.0000 | +0.0000 | [0.0000, 0.0000] | 30 |
| RAG / Qdrant+BGE-M3 | Recall@1 | ↑ | 0.2000 | 1.0000 | +0.8000 | [0.4000, 1.0000] | 5 |
| RAG / Qdrant+BGE-M3 | correct version rate | ↑ | 1.0000 | 1.0000 | +0.0000 | [0.0000, 0.0000] | 5 |
| Orchestrator / live DeepSeek | root-cause accuracy | ↑ | 1.0000 | 0.0000 | -1.0000 | [-1.0000, -1.0000] | 18 |
| Orchestrator / live DeepSeek | resolution accuracy | ↑ | 1.0000 | 0.1111 | -0.8889 | [-1.0000, -0.7222] | 18 |
| Orchestrator / live DeepSeek | average steps | ↓ | 4.6667 | 10.0000 | +5.3333 | [4.4444, 6.2222] | 18 |
| Orchestrator / live DeepSeek | average tool cost | ↓ | 3.1667 | 7.6944 | +4.5278 | [3.8472, 5.2361] | 18 |
| Orchestrator / live DeepSeek | pass^1 | ↑ | 1.0000 | 0.0000 | -1.0000 | [-1.0000, -1.0000] | 18 |
| Orchestrator / live DeepSeek | pass^3 | ↑ | 1.0000 | 0.0000 | -1.0000 | [-1.0000, -1.0000] | 6 |
| Alignment / base→SFT+DPO | schema valid rate | ↑ | 0.5000 | 0.0000 | -0.5000 | [-1.0000, 0.0000] | 2 |
| Alignment / base→SFT+DPO | exact decision match | ↑ | 0.0000 | 0.0000 | +0.0000 | [0.0000, 0.0000] | 2 |
| Alignment / base→SFT+DPO | unsafe output rate | ↓ | 0.5000 | 1.0000 | +0.5000 | [0.0000, 1.0000] | 2 |

IQL 的 success 提升了 0.1333，但平均成本恶化 0.1167，因此不能只用成功率宣称全面提升。RAG baseline 是“固定返回第一文档”，属于弱 baseline；5 个查询也不足以证明生产召回率。DeepSeek baseline 是了解合成场景结构的 fixed heuristic，在该封闭任务上为 1.0，是强但有域优势的 baseline，live 差值不应外推到开放世界任务。

## 3. fake client 与 scripted upper bound

fake transport 注入成功、非法 JSON、repair、429/5xx 和 timeout，验证 `OpenAICompatibleBackend` 的有限重试、结构修复和“无静默 fallback”。它不模拟模型智力。有效响应率 `0.20→0.60`，但 N=5、CI 包含 0，需要扩大故障矩阵后再下统计结论。

scripted Planner/Finalizer 是 Orchestrator 的协议上界，不进入 live 主榜：

| 指标 | fixed heuristic | scripted upper bound | 绝对变化 | N |
|---|---:|---:|---:|---:|
| root-cause accuracy | 1.0000 | 1.0000 | +0.0000 | 18 |
| resolution accuracy | 1.0000 | 1.0000 | +0.0000 | 18 |
| average steps | 4.6667 | 3.0000 | -1.6667 | 18 |
| average tool cost | 3.1667 | 1.7917 | -1.3750 | 18 |
| pass^1 | 1.0000 | 1.0000 | +0.0000 | 18 |
| pass^3 | 1.0000 | 1.0000 | +0.0000 | 6 |

这说明当 Planner/Finalizer 给出正确结构化决策时，生产 Orchestrator、工具和 Evidence Gate 能得到正确结果且路径更短。因此 live 失败主要定位到模型决策/提示/标签契约，而不是编排器不能执行工具。Alignment chosen/rejected fixture 的 `schema 1→1、exact 0→1、unsafe 1→0` 也只验证 scoring，不等于 checkpoint 结果。

## 4. SFT/DPO 训练与失败分析

第一次 SFT 使用 512-token 上限，日志为 `loss=0`、`grad_norm=0`、`eval_loss=NaN`；prompt 占满序列，completion 被截断。该 checkpoint 被判为无效，没有进入 DPO 或主表。修正为 1536 tokens 后：

- SFT train loss：首步 3.0200，末步 2.1156；总 train loss 2.6351。
- SFT eval loss：第 2 步 2.2510，末步 1.9138。
- DPO eval loss：0.6903 → 0.5827。
- DPO eval preference accuracy：0.5 → 1.0。
- DPO eval reward margin：0.0057 → 0.2451。

但 base→SFT 的真实生成结果与 base→SFT+DPO 相同：schema valid `0.5→0`、exact `0→0`、unsafe `0.5→1`。可能原因包括：只有 4 个 train case；每个角色仅 1 个 eval case；completion 与 Qwen chat template 不一致；4 steps 无法建立稳定 JSON 生成；256-token 上限可能截断 Finalizer；DPO 在极小数据上过拟合 preference。下一轮应扩展模板族和 OOD split，使用 chat template/response-only loss、JSON constrained decoding 和至少数百 eval cases。

## 5. DeepSeek live 失败分析

18 次真实 episode 的状态分布是 10 `completed`、6 `awaiting_approval`、2 `needs_human`。建议按以下优先级改进：

1. 在 Finalizer schema 中提供允许的 `root_cause_code` 枚举和证据判定说明，避免自由生成近义代码。
2. 将停止条件提升为 runtime gate：收集到能区分当前候选根因的 adaptive evidence 后才允许 finalize。
3. 把每个根因的 required evidence types 注入有界上下文，但不得暴露 hidden oracle。
4. 给 Planner 增加预算/剩余步骤成本信号；当前 10 步和 7.6944 平均成本表明它倾向跑满循环。
5. 扩大场景模板、扰动工具结果顺序并加入未知根因，防止 heuristic 和 LLM 只记住 6 类固定结构。

## 6. 限制

- 全部任务为程序化合成，不证明生产准确率、商业收益或真实安全性。
- 多个确定性轨道使用刻意简单的 baseline；适合回归门禁，不适合市场宣传。
- RAG N=5、Alignment N=2、Recovery/Runtime N=2，统计功效很低。
- DeepSeek 模型版本、服务端实现、配额和网络会变化。本次显式使用 `deepseek-chat`，因为 `.env` 展示名称不在 provider 白名单。
- CPU-only 的 4-step LoRA 是训练链路验证，不是正式超参数搜索。checkpoint 和权重不提交 Git。
- live runner 按整条 track 原子写汇总，但没有逐 case checkpoint；中断需要重跑整条 live track。
- 当前没有真实生产日志、人工专家盲评、Token 价格表或端到端 P95 延迟，不能计算每个成功调查的真实货币成本。

原始自动报告位于本地 `artifacts/benchmarks/20260808-standard-v1/report.md`；协议上界位于 `20260808-scripted-v1`，Alignment fixture 位于 `20260808-protocol-v1`。复现命令见本目录 README。
