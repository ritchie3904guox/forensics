# 调查治理持久化评测与结果

## 结论

本轮将原有内存级 Checkpoint 测试改造成持久化组件集成评测。每个用例均通过生产 `ExperimentStore`、`OutboxDispatcher` 和 `InvestigationService` 执行：调查先提交阶段级 Checkpoint，再注入故障；随后销毁并重建 Store 与 Service 实例，由处于 `pending` 状态的 Outbox 重新触发调查。

评测覆盖 4 类异常场景与 3 个故障阶段，共 12 个用例：

- Android 支付回归
- 渠道结构变化
- 遥测丢失
- 库存耗尽
- `planner_decided`
- `tool_completed`
- `finalizer_decided`

Current 保留已提交的 Checkpoint 并恢复；Baseline 删除 Checkpoint 及对应 Checkpoint 事件后，由同一持久化链路从头执行。不中断运行作为最终结果参照。

## 核心结果

| 指标 | 从头执行 | Checkpoint 恢复 | 变化 |
|---|---:|---:|---:|
| 已完成工具平均重放数 | 2.67 | 0 | -100.00% |
| 平均重复预算扣减 | 1.50 | 0 | -100.00% |
| 重启后平均规划与归纳调用 | 3.00 | 1.33 | -55.56% |
| 已完成工作复用率 | 0% | 100% | +100 pp |
| 故障后成功完成率 | 100% | 100% | 0 pp |
| 与不中断运行的最终结果一致率 | 100% | 100% | 0 pp |
| Outbox 重试恢复率 | 100% | 100% | 0 pp |
| 审计轨迹完整率 | 100% | 100% | 0 pp |
| 审计序列准确率 | 100% | 100% | 0 pp |
| 审计终态一致率 | 100% | 100% | 0 pp |

## 指标如何计算

- 工具重放直接观测故障前与重启后的生产 `execute_tool` 调用，并按工具名与参数匹配，不再由 fixture 指定。
- 重复预算扣减按实际重放工具返回的成本累计。
- 规划与归纳调用由确定性 Planner/Finalizer double 的真实调用计数得到。
- Outbox 重试恢复要求故障后记录回到 `pending` 且 `attempts=1`，重启成功后进入 `published` 且 `attempts=2`。
- 审计轨迹完整率将最终 Checkpoint 中的步骤、证据、模型决策和上下文，与结构化审计表及工具/模型事件逐项核对。
- 审计序列准确率要求步骤、模型决策、上下文和 Checkpoint 版本连续，并与最终运行快照一致。
- 审计终态一致率比较最终 Checkpoint、调查主记录和终止事件中的状态、根因、处置与摘要。

## 适合简历的表述

> 在覆盖4类异常、3个阶段的12个持久化故障恢复用例中，Outbox重试恢复率、Checkpoint工作复用率及审计轨迹完整率、序列准确率和终态一致率均达100%；已完成工具零重放、重复预算扣减为0，重启后平均规划与归纳调用由3.00次降至1.33次（下降55.56%）。

## 口径与局限

1. 当前是 SQLite 持久化组件集成评测，覆盖生产 Store、OutboxDispatcher 与 InvestigationService，但不是 MySQL、Celery Worker 和 Redis Broker 的容器级故障演练。
2. Planner/Finalizer 是确定性 double，因此 55.56% 表示编排层调用复用收益，不代表真实大模型线上成本下降。
3. 故障发生在 Checkpoint 已提交后的阶段边界；尚未覆盖工具已产生外部副作用、但 `tool_completed` Checkpoint 尚未提交的窗口。
4. 审计指标验证结构化账本与最终运行快照的一致性，未覆盖恶意篡改检测、长期归档和跨版本事件迁移。

因此，当前数字可以用于说明持久化恢复机制和审计账本的一致性；不能表述为真实 MySQL/Celery/Redis 集群或线上 LLM 的生产压测结果。

## 验证记录

相关持久化、Outbox、Checkpoint、审计事件和 Celery 配置测试：

```text
22 passed, 1 warning in 19.63s
```

语法检查：

```text
python -m compileall -q backend/app benchmarks/forensics
compileall passed
```
