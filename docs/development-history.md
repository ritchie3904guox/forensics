# ExperimentOps Agent 开发与版本记录

本文记录架构演进和可追溯提交，不把旧 benchmark 当作当前效果声明。当前分支的规范基线日期为 2026-08-08。

## 1. 当前基线

当前系统已从“固定流程/可选模型”的原型重构为 LLM-first、证据驱动、带权限边界的调查 Agent：

- 生产默认 `AGENT_POLICY=llm`、`LLM_REQUIRED=true`；
- 失败语义是 readiness 失败或 `needs_human`，不是 heuristic 自动回退；
- Runbook 在运行前离线构建并通过 Qdrant alias 原子发布；
- Planner 自适应选择八个只读工具，Finalizer 独立通过证据门；
- 调查、证据、假设、模型决策、Outbox、SSE、审批和恢复验证均持久化；
- 对齐与 IQL 复用运行时 Schema，但训练、Oracle、奖励和评测与生产代码隔离。

规范文件：

- `docs/superpowers/specs/2026-08-08-experimentops-llm-first-agent-design.md`
- `docs/architecture-decisions/2026-08-08-llm-first-agent-boundaries.md`
- `docs/superpowers/plans/2026-08-08-experimentops-agent-framework-refactor.md`

## 2. 2026-08-08 LLM-first 重构提交

| Step | Commit | 变更目的 |
|---|---|---|
| 2 | `c254f6e` | 引入调查状态、假设与证据模型 |
| 3 | `f1079ec` | 建立最小只读工具注册表与 Schema 边界 |
| 4 | `2cfceb8` | 建立离线 Runbook indexer、影子 collection 和 alias 发布 |
| 5 | `cf485a2` | 加入可审计的模型后端、重试和结构化错误 |
| 6 | `44558b5` | 建立动态上下文与预算压缩 |
| 7 | `e460dd7` | 实现自适应 Planner/工具/假设循环 |
| 8 | `071f371` | 引入独立 Finalizer 与证据门 |
| 9 | `78963bc` | 完成调查账本、事件与审计持久化 |
| 10 | `2e5abef` | 接入生产 API、Celery Outbox、SSE 和 readiness |
| 11 | `9fb63b0` | 让 SFT/DPO 对齐运行时 Schema 与安全拒绝类型 |
| 12 | `9528ccba406cb2e61fc65dea675ffc6b77c99d98` | 将 IQL 对齐受治理状态/动作，并隔离离线环境 |
| 13 | `1717bad` | 更新生产 LLM Agent 的 README、学习、用户、数据与部署文档 |
| 13 补充 | `1177268` | 完成整体架构、数据链路、模块机制与结构化数据的完整学习指南 |

Step 14 以 `1177268` 为源基线完成框架功能验收。默认全量回归为 `193 passed, 1 skipped`，真实 Qdrant 专项为 `2 passed`，显式 opt-in 的真实 DeepSeek telemetry-loss 调查为 `1 passed`；compileall 和开发/单 VM Compose 渲染也通过。验收只证明功能与安全边界，不生成策略效果结论。环境、命令、问题修复和限制见 `docs/acceptance/2026-08-08-llm-agent-framework-acceptance.md`。

## 3. 架构演进说明

### 3.1 从固定动作序列到自适应循环

早期原型以预设调查步骤演示统计、分群和知识检索。当前 Planner 每轮根据 AgentState、证据缺口、动作历史和剩余预算选择下一工具，步骤数量和顺序不固定。

### 3.2 从模型可选到模型为主路径

旧说明把模型当作可选增强，并允许失败后使用 heuristic。当前生产边界要求模型就绪；响应不合法或外部调用失败时保留审计错误并安全停止。

### 3.3 从进程内知识到离线发布

旧知识索引可在本地进程构造，不能表达生产版本与切换语义。当前 Runbook 有 catalog、版本、manifest、影子 collection、完整校验和 alias 原子切换；运行时只读。

### 3.4 从单请求执行到持久异步工作流

当前 API 先提交调查与 Outbox，非 Demo Worker 再处理任务。SSE 读取持久事件并可断线续传；服务重启不依赖内存中的调查对象。

### 3.5 从混合 RL 代码到离线边界

生产 `agentic_rl.py` 不再包含 Oracle、奖励和训练循环。离线实验在 `experiments/agentic_rl/` 中，动作空间只含八个只读工具；IQL 运行时最终转人工，不拥有根因和动作权限。

## 4. 历史结果的兼容性

仓库早期开发记录曾使用不同的策略路由、固定动作空间、状态特征和评测协议。由于当前 Planner/Finalizer、工具注册表、证据门和 IQL checkpoint Schema 已改变，这些结果不能直接与当前系统比较。

任何后续 benchmark 必须至少记录：源 commit、数据生成配置与 split、模型/提供商、Runbook manifest、工具注册表版本、AgentState/Schema 版本、预算、随机 seed、失败语义和统计区间。在这些条件冻结前，不发布新的数值或“优于”结论。

## 5. 已建立的验证层级

1. **单元测试：** Schema、状态编码、工具 mask、证据门、重试与错误分类；
2. **契约测试：** Compose、Nginx、文档顺序、Runbook manifest 和 checkpoint 兼容性；
3. **集成测试：** Outbox、Worker、持久事件、SSE 重连、恢复和真值隔离；
4. **外部验收：** 真实 Qdrant 索引/alias、真实模型调用与故障语义；
5. **部署验收：** readiness、宿主访问、端到端 LLM 调查、审批与恢复。

前三级可在可控测试环境完成；后两级需要明确的外部服务、网络和凭据。

## 6. 部署演进

单 VM 方案保留以下安全边界：只发布 Nginx；MySQL、Redis、MinIO 和 Qdrant 不映射到宿主网络；Worker 不加入 edge 网络；密钥放在 `/etc/experimentops/single-vm.env`；模型目录和数据 volume 独立于版本发布目录。

2026-08-08 起，部署顺序明确为：

```text
打包 -> 配置密钥 -> 启动中间件 -> migration
-> Runbook indexer -> 校验 alias -> API/Worker/Nginx
-> readiness -> 宿主机访问 -> LLM 调查闭环
```

Runbook 构建不能由 API 隐式执行，readiness 不能被 liveness 替代。

## 7. 提交前检查

```bash
cd backend
python -m pytest -q
python -m compileall app
cd ..
git diff --check
git status --short
```

涉及部署时还应运行 Compose 渲染和 Nginx 配置测试；涉及真实依赖时按 Step 14 或对应变更计划显式验收。只暂存本步骤文件，避免把本地密钥、虚拟环境、编辑器目录或无关修改带入提交。
