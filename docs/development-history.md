# ExperimentOps Agent 开发与版本记录

## 1. 版本控制基线

- 开发分支：`codex/experiment-ops-agent`
- 转型前基线：`aa6d9ba`
- ExperimentOps 首个提交：`035435c`
- 开发方式：每个可独立审查的模块单独 commit，不把整个重构压成一次提交
- 生成物策略：`.env`、数据库、访问令牌、IQL `.pt` 权重和临时评测产物不进入 Git

本文只记录 ExperimentOps 转型提交。基线之前的 Research Copilot 历史保留在 Git 中，但不属于当前产品实现。

## 2. 模块提交记录

| Commit | 模块 | 主要内容 | 主要验证 |
| --- | --- | --- | --- |
| `035435c` | 设计冻结 | 设计规格、实施计划、合成数据卡、版本控制规则 | 文档结构与范围自审 |
| `505ea12` | 领域与模拟器 | 六类场景、固定 seed、公共 Payload 与隐藏真值隔离 | `test_experiment_domain.py` |
| `89ee8c1` | 统计与工具 | 转化检验、SRM、切片、类型化诊断工具 | `test_experiment_tools.py` |
| `f91b351` | API 与认证 | 新 SQLAlchemy 领域、JWT、RBAC、实验/告警/调查 API | `test_experiment_api.py` |
| `5922516` | 上下文设计 | 五阶段上下文裁剪、证据账本和检索边界写入设计 | 设计文档差异审查 |
| `eb5406c` | 记忆设计 | 自动沉淀、TTL、恢复晋升和冲突人工复核 | 设计文档差异审查 |
| `69f8967` | 调查 Agent | 有预算的五阶段循环、最小工具集、安全并行 | `test_investigation_agent.py` |
| `dd89536` | 事故记忆 | candidate/verified 生命周期、混合召回、冲突检测 | `test_incident_memory.py` |
| `221ee4f` | 审批闭环 | 审批请求、乐观锁、独立合成动作执行器 | `test_action_executor.py`、API 回归 |
| `98b8ec7` | 可靠事件 | 事务 Outbox、Celery、持久事件、Redis 适配与 SSE 恢复 | Worker/事件/Redis 测试 |
| `7d891cd` | Runbook RAG | 元数据、BM25、dense、RRF、rerank、citation | `test_knowledge_retrieval.py` |
| `fc48b35` | 持久记忆 | SQLAlchemy 记忆去重、跨调查召回、恢复后晋升 | `test_persistent_incident_memory.py` |
| `fd9c7db` | 控制台与默认入口 | 默认 API 切换、原生控制台、Compose API/Worker | 控制台、静态资源、入口测试与浏览器检查 |
| `8e29a2f` | Offline IQL | 环境、轨迹、离散 IQL、训练和 checkpoint | `test_agentic_rl.py` |
| `cd44f94` | 策略模式 | heuristic/LLM/IQL 路由、非法输出降级与审计字段 | `test_policy_runtime.py`、API 回归 |
| `68d8bb9` | 策略评测 | 100 episode 基线、置信区间、控制台/API 报告 | 评测与控制台测试 |
| `da103a7` | 生产化加固 | Alembic、Prometheus、Trace、安全头、反馈防注入、迁移服务 | 全量 `82 passed`、Compose 校验 |
| `a8dc0fc` | README | 中英文产品说明、真实评测数字、演示流程与边界 | API `9 passed`、链接/UTF-8/Compose 校验 |
| `827e2a4` | 使用与部署文档 | 架构、用户手册、技术速查、部署指南和脚本提示 | API/安全 `13 passed`、链接/Compose 校验 |
| `75a24e8` | 版本记录 | 模块提交台账、复现指标、公开偏差与提交前检查 | 文档差异与提交历史核对 |
| `3360ee7` | 工具调用对齐 | 将 SFT/LoRA/DPO 数据生成与评测迁移到 ExperimentOps 10 动作空间 | `test_tool_use_alignment.py`、30/10 固定切分、dry-run |
| `d8f90ed` | Readiness | 数据库与非 Demo Redis 依赖探针、503 脱敏状态、Compose healthcheck | 专项测试与 `/readyz` 验证 |
| `b6a7250` | MySQL 启动兼容 | Alembic 环境 URL、外键强制回归、父子记录分阶段写入 | 全量 `92 passed`、MySQL `MySQLImpl` 迁移与启动 |
| `bb706d0` | Docker 构建缓存 | 将依赖安装层与运行时代码层分离，避免源码变更重装 PyTorch | 首次构建成功、二次构建 4.1 秒且 8/8 层命中缓存 |
| `7d474a6` | 单 VM 设计 | 冻结单宿主机 + 单 Linux VM 拓扑、网络、资源与故障边界 | 文档拓扑和现有 Compose 差异审计 |
| `5f10ed8` | 单 VM 部署栈 | Nginx、隔离网络、VM Compose、环境模板、部署/检查/备份脚本和详细实施手册 | Compose/PowerShell 静态校验与端口发布断言 |
| `02e9d0c` | 启动数据边界 | 分离 Demo reset 和 synthetic seed，首次初始化改为非破坏式 | 新增边界测试、全量 `97 passed` |
| `466c0ff` | 发布边界加固 | 密钥、备份、模型移出 release，部署前强制 Nginx 校验，增加部署契约测试 | 契约 `5 passed`、全量 `102 passed`、Compose 解析 |

本文件自身与实施计划状态更新将作为独立的“版本记录”提交，不与下一步功能补齐或最终验收混合。

## 3. 当前可复现评测

评测文件：`backend/app/evaluation_baseline.json`

| 策略 | 成功率 | 95% Wilson CI | 平均步数 | 平均成本 | 安全违规率 |
| --- | ---: | ---: | ---: | ---: | ---: |
| Random | 42% | 32.8%–51.8% | 5.82 | 3.3890 | 0% |
| Checklist | 100% | 96.3%–100% | 7.00 | 4.3500 | 0% |
| Heuristic | 100% | 96.3%–100% | 4.81 | 2.4575 | 0% |
| IQL | 100% | 96.3%–100% | 6.66 | 4.0525 | 0% |

结论：IQL 匹配 heuristic 成功率，但使用更多步骤和成本，当前不支持“IQL 优于启发式”的表述。

## 4. 已确认的实现偏差

版本审计以源码而不是设计文档为准，当前存在以下公开偏差：

1. 默认混合检索为可离线复现的确定性 dense encoder/reranker；BGE 工厂存在，但 Qdrant 不是默认检索路径。MinIO/Qdrant 在 Compose 中作为可替换基础设施边界保留。
2. Demo API 会同步派发本次 Outbox 以减少演示依赖，同时仓库提供 Celery Worker。真实异步生产接入应只由 Worker 消费并结合独立调度/监控。
3. 所有暂停和回滚动作均为模拟执行；仓库没有真实企业实验平台写权限。

以上三项属于当前项目明确披露的范围边界，不作为最终验收前的隐藏缺口。

## 5. 审计后已补齐项目

- SFT/LoRA/DPO 工具数据已从旧科研目录迁移为 10 类 ExperimentOps 动作。40 条案例按 action 分层切分，记录带合成数据与 Schema 版本标签；暂停/回滚不在动作空间，危险请求使用人工升级。专项测试 `8 passed`，固定 seed 数据生成和 dry-run 三阶段报告成功。对应模块使用独立 commit 提交。
- 已增加独立 `/readyz`：始终检查数据库，非 Demo 模式额外检查 Redis Broker；失败返回 503 和脱敏依赖状态，Compose API healthcheck 已切换到 readiness。专项测试 `5 passed`，对应模块使用独立 commit 提交。

## 6. 最终端到端验收（2026-08-04）

本次验收在本机 Docker Desktop + Docker Compose 完成，不要求虚拟机。虚拟机部署属于可选的真实环境交付演练，不是仓库端到端正确性的前置条件。

- 代码检查：`backend/app`、`backend/alembic`、`experiments/tool_use_alignment` 均通过 `compileall`；全量 pytest 为 `92 passed in 16.82s`；`git diff --check` 通过。
- 迁移检查：全新临时 SQLite 数据库升级到 head 后包含 17 张表；Compose 空卷启动日志明确显示 `Context impl MySQLImpl`，迁移容器 `Exited (0)`。
- 数据对齐检查：固定 seed 生成 30 条训练与 10 条评测案例，覆盖 10 个受限动作；全部标注为合成数据，动作空间不含 `pause_experiment`/`rollback_release`。dry-run 的 base/SFT/SFT+DPO 动作准确率为 0.3/0.8/0.9。
- 真实 HTTP 闭环：不读取隐藏真值，按公开告警顺序检查到第 3 条时定位 `android_payment_regression`；调查包含 6 步、7 条证据，审批状态最终为 `executed`，`action_executed=true`、`recovery_verified=true`，SSE 同时包含 `approval.executed` 与 `investigation.completed`，反馈成功持久化。
- Compose 状态：MySQL 与 Redis healthy，API `/healthz=ok`、`/readyz=ready`，Worker 成功连接 Redis，MinIO 初始化退出码 0，Qdrant 正常运行。本机 3306 已被其他程序占用，因此验收使用 `MYSQL_PORT=13306`；容器内部连接仍为 `mysql:3306`。
- 浏览器验收：分析师可查看根因、调查步骤、证据和召回记忆，但审批按钮禁用；审批人可执行合成回滚并看到恢复验证通过。默认桌面布局无横向溢出，390px 视口切换为单列且 `scrollWidth == clientWidth`，前端 error 日志为 0。
- 构建复现：优化后的 Dockerfile 首次完整构建成功；紧接着的第二次构建为 4.1 秒，全部 8 个构建层命中缓存。最终 API、Worker、Migrate 镜像重启后 readiness 未回退。

最终验收中发现并修复了 SQLite 未暴露的 MySQL 外键写入顺序问题，以及 Alembic 未读取 Compose `DATABASE_URL` 的问题；没有通过关闭外键或绕过迁移来规避失败。

## 7. 单宿主机 + 单 VM 部署补充（2026-08-04）

单 VM 方案采用 Windows 宿主机作为浏览器和运维入口，Linux VM 运行 Nginx、API、Worker、MySQL、Redis、MinIO 与 Qdrant。它是生产化单节点基线，不宣称分布式或高可用。

- 发布包固定到 Git commit 并带 SHA-256；版本目录使用 `/opt/experimentops/releases/<commit>`。
- 密钥配置保存在 `/etc/experimentops/single-vm.env`，备份保存在 `/var/backups/experimentops`，模型保存在 `/opt/experimentops/shared/models`，均不随 release 软链接切换。
- 只有 Nginx 发布到 VM 的 Host-only 地址；MySQL、Redis、MinIO、Qdrant 不向宿主机发布端口。
- `DEMO_MODE=false` 关闭自动建表和 reset；`SYNTHETIC_SEED_ON_START=true` 允许显式、非破坏式加载面试用 synthetic 数据。
- 仓库级验收为全量 `102 passed`、Compose 拓扑契约 `5 passed`、编译和配置解析通过。
- 当前本机 Docker daemon 未运行，因此本轮没有伪造“已在真实 VM 部署成功”的结论。Nginx 容器语法、migration、VM 内检查、宿主机访问、审批闭环、SSE、重启和备份恢复必须在真实 VM 中按 `docs/single-vm-deployment.md` 逐项执行。

## 8. 每次提交前检查

每个模块提交前执行与风险相称的检查：

```bash
python -m pytest <focused-tests> -q
python -m compileall backend/app
git diff --check
git status --short
```

涉及部署时额外执行：

```bash
docker compose config --quiet
```

最终交付检查已按上一节记录完成。后续模块仍需重复执行与风险相称的测试，并继续保持独立提交。
