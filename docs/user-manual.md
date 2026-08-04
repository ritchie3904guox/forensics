# ExperimentOps Agent 用户手册

本手册描述默认合成数据演示。所有指标、事件、反馈和处置动作均为模拟内容，不代表真实企业数据，也不会操作真实实验平台。

## 1. 启动与访问

```bash
cp .env.example .env
docker compose up -d --build
docker compose ps
```

访问：

- 控制台：`http://127.0.0.1:8001/`
- API 文档：`http://127.0.0.1:8001/docs`
- 健康检查：`http://127.0.0.1:8001/healthz`
- 就绪检查：`http://127.0.0.1:8001/readyz`

首次启动时，`migrate` 服务先创建数据库结构，然后 API 写入固定 seed 的六类合成场景。

## 2. 演示账号与权限

三个账号的默认密码均为 `demo123`。

| 账号 | 角色 | 能做什么 |
| --- | --- | --- |
| `operator@demo.local` | 运营 | 查看实验、告警、调查过程和评测 |
| `analyst@demo.local` | 分析师 | 运营权限，加上创建调查和提交复盘反馈 |
| `approver@demo.local` | 审批人 | 分析师权限，加上批准/拒绝动作和重置 Demo |

如果使用 operator 创建调查或审批，API 会返回 403；未登录访问业务接口返回 401。

## 3. 控制台区域

### 实验总览

查看实验名称、运行状态、对照组和实验组漏斗、支付转化率以及关联告警。六个实验分别对应正常波动、SRM、Android 支付回归、渠道结构变化、埋点丢失和库存耗尽。

### 告警与调查

选择告警后可以查看异常摘要并创建调查。创建请求具有幂等键，重复点击不会生成重复调查。调查面板展示：

- 当前状态与策略模式
- 根因、置信度和建议动作
- 每个阶段的工具、参数、Observation 和成本
- 证据类型与结构化 Payload
- 策略降级原因
- 审批和动作执行记录

### 策略评测

查看随机、检查表、启发式和 IQL 在未见合成测试 episode 上的成功率、置信区间、平均步数、平均成本和安全违规率。当前 IQL 没有优于启发式策略，控制台不会展示虚假提升结论。

## 4. 标准调查流程

1. 使用分析师账号登录。
2. 在实验总览中选择一个告警。
3. 点击创建调查。
4. 查看 Agent 依次执行指标初筛、SRM、分群和事件关联。
5. 检查每个结论是否有至少两类独立证据。
6. 低风险场景直接完成；Android 回归或库存耗尽进入待审批。

默认 heuristic 模式无需 LLM Key。若配置 `AGENT_POLICY=llm` 或 `iql`，控制台会同时显示请求策略、实际策略和降级状态。

## 5. 调查状态说明

| 状态 | 含义 | 用户操作 |
| --- | --- | --- |
| `pending` | 已创建，等待可靠投递 | 等待 Worker 或 Demo 派发 |
| `running` | Agent 正在收集证据 | 查看 Trace，不执行高风险操作 |
| `awaiting_approval` | 已提出暂停或回滚申请 | 由 approver 批准或拒绝 |
| `verifying` | 动作已执行，正在检查恢复 | 等待 recovery Observation |
| `completed` | 调查闭环完成或已安全升级 | 复盘并提交反馈 |
| `failed` | 工具或验证出现不可恢复错误 | 使用 Trace ID 排查日志 |

## 6. 审批与恢复验证

只有 approver 可以处理审批：

1. 打开 `awaiting_approval` 调查。
2. 阅读根因、置信度、证据和拟执行动作。
3. 选择批准或拒绝，并提交当前调查版本。
4. 批准后由独立执行器模拟 `rollback_release` 或 `pause_variant`。
5. 系统进入 `verifying`，写入恢复证据后才变为 `completed`。

拒绝不会执行动作，执行次数保持为 0。过期版本或重复冲突决策返回 409，防止两个审批人覆盖彼此结果。

## 7. 复盘反馈与记忆

分析师或审批人可以提交确认根因、评分和评论。评论始终作为不可信业务数据保存，即使内容看起来像 Prompt 或工具命令，也不会被执行。

系统自动沉淀记忆：

- 指标、分流、发布等客观证据可直接保存为 verified fact。
- 尚未验证的诊断使用 candidate 状态并带过期时间。
- 恢复验证成功后，满足证据与置信度条件的根因自动晋升。
- 只有相互冲突的 verified fact 需要人工复核。

## 8. 重置演示数据

`DEMO_MODE=true` 时，审批人可执行重置。重置会删除当前合成调查、审批、事件、记忆和反馈，然后用相同 test seed 重新生成六个实验，便于重复面试演示。

重置会覆盖 Demo 业务数据，应先确认没有需要保留的演示记录。`DEMO_MODE=false` 时该接口返回 404。

## 9. 推荐的五分钟演示路径

1. 分析师登录，先展示 Android 支付回归告警。
2. 创建调查，解释 Agent 为什么先检查显著性和 SRM，再做平台切片。
3. 展示 Android 异常、发布时间和反馈三类证据，以及剩余预算。
4. 切换审批人，批准模拟回滚。
5. 展示独立动作记录、恢复验证和已验证事故记忆。
6. 打开策略评测，诚实说明 IQL 当前与 heuristic 成功率相同但成本更高。
7. 若有时间，再用正常波动场景说明 Agent 不会滥用高风险动作。

## 10. API 调用示例

登录：

```bash
curl -X POST http://127.0.0.1:8001/api/v1/auth/login \
  -H "Content-Type: application/json" \
  -d '{"email":"analyst@demo.local","password":"demo123"}'
```

将响应中的 `access_token` 作为 Bearer Token，然后查询告警：

```bash
curl http://127.0.0.1:8001/api/v1/alerts \
  -H "Authorization: Bearer <access_token>"
```

创建调查：

```bash
curl -X POST http://127.0.0.1:8001/api/v1/alerts/<alert_id>/investigations \
  -H "Authorization: Bearer <access_token>" \
  -H "Idempotency-Key: demo-investigation-001"
```

恢复 SSE：

```bash
curl -N http://127.0.0.1:8001/api/v1/investigations/<investigation_id>/events \
  -H "Authorization: Bearer <access_token>" \
  -H "Last-Event-ID: 0"
```

## 11. 常见问题

### 登录失败

确认 Demo 已初始化、账号拼写正确且密码为 `demo123`。若 `.env` 中使用旧数据库，审批人可重置 Demo，或检查迁移服务日志。

### 调查显示策略降级

- LLM：检查 `LLM_API_KEY`、网络、模型名和 JSON 输出。
- IQL：检查 `IQL_CHECKPOINT` 文件是否存在且与当前状态/动作维度兼容。

降级后 heuristic 会继续完成调查，Trace 中会保存原因。

### SSE 重连后看不到旧事件

确保 `Last-Event-ID` 使用客户端最后成功处理的数字事件 ID，而不是 Investigation ID。

### 无法重置 Demo

重置要求 approver 角色且 `DEMO_MODE=true`。

### 页面可用但调查不推进

依次检查：

```bash
docker compose ps
docker compose logs --tail=200 runtime-api
docker compose logs --tail=200 worker
docker compose logs --tail=200 migrate
```

`/healthz` 正常但 `/readyz` 返回 503 时，说明进程仍存活，但数据库或非 Demo 环境的 Redis Broker 尚不可用，应优先检查依赖服务而不是重启浏览器。
