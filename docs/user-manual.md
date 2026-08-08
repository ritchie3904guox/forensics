# ExperimentOps Agent 用户手册

本手册面向 Operator、Analyst、Approver 和 API 使用者。它说明如何判断服务可用、发起调查、阅读证据、处理转人工、审批动作、验证恢复和提交反馈。

## 1. 访问前检查

浏览器地址由部署者提供。本地 Docker 通常是 `http://127.0.0.1:8001`，单 VM 通常通过 Nginx 的 `http://experimentops.local` 访问。

先检查：

```bash
curl -fsS http://127.0.0.1:8001/healthz
curl -fsS http://127.0.0.1:8001/readyz
```

`healthz` 表示进程存活；只有 `readyz` 返回 HTTP 200 且状态为 `ready`，才表示数据库、队列、模型和 Runbook 可接收生产形态调查。readiness 失败时不要重复创建调查，应把 JSON 响应交给运维人员。

## 2. 账号与角色

合成数据环境可以生成以下账号，密码均为 `demo123`：

| 角色 | 邮箱 | 能力 |
|---|---|---|
| Operator | `operator@demo.local` | 浏览实验、告警和调查 |
| Analyst | `analyst@demo.local` | 浏览并创建调查、提交反馈 |
| Approver | `approver@demo.local` | Analyst 权限，加上审批和 Demo reset |

这些账号只用于隔离演示。真实部署必须接入正式身份与密钥管理。

## 3. 控制台怎么读

### 3.1 实验总览

总览显示实验名称、主要指标、control/treatment rate 和相对变化。`synthetic` 标签表示数据来自模拟器。页面上的差异是告警上下文，不等于统计显著或根因。

### 3.2 告警列表

告警包含严重级别、状态和检测时间。选择一条告警后，Analyst 可创建调查。重复点击应由同一 `Idempotency-Key` 防重；UI会管理该键，API 客户端必须自行提供。

### 3.3 调查详情

重点字段：

- `status`：持久工作流状态；
- `reasoning_phase`：当前推理阶段；
- `budget_remaining`：剩余观测预算；
- `hypotheses`：活动、支持、冲突或拒绝的假设；
- `evidence`：工具观测、参数、摘要和 payload；
- `model_decisions`：Planner/Finalizer 的结构化决策与 Trace；
- `knowledge_versions`：本次使用的 Runbook 版本；
- `root_cause`、`confidence`、`summary`：通过证据门后的综合；
- `proposed_action`：建议，不代表已执行；
- `action_executed`、`recovery_verified`：审批后执行与验证结果。

阅读结论时至少检查支持证据 ID、冲突证据是否解释、Runbook citation 版本以及动作是否仍待审批。

## 4. 标准 LLM 调查流程

1. Analyst 登录并选择开放告警。
2. 点击“开始调查”。API 返回 202 和 `pending`，任务进入持久 Outbox。
3. Worker 把状态变为 `running`，Planner 根据当前 AgentState 选择一个只读工具。
4. 每次工具观察生成 evidence，更新 hypotheses，扣减预算并推送 SSE。
5. Planner 在预算内继续，步骤数由证据缺口决定，不是固定模板。
6. Finalizer 独立综合并通过证据门。
7. 无需动作时可以 `completed`；需要动作时进入 `awaiting_approval`；依赖或证据不足时进入 `needs_human`。
8. Approver 独立审批，批准后才由执行器动作并验证恢复。
9. Analyst 提交确认根因、评分与备注，供记忆治理使用。

## 5. 状态说明

| 状态 | 含义 | 用户动作 |
|---|---|---|
| `pending` | 已入库，等待 Worker | 短暂等待；长时间停留则联系运维 |
| `running` | 正在规划、取证或综合 | 观察 SSE、预算和假设变化 |
| `awaiting_approval` | 证据门通过，存在动作建议 | Approver 审核证据并决定 |
| `needs_human` | 系统安全停止 | 根据原因补充人工分析，不要视为自动结论 |
| `completed` | 调查或批准后的流程已完成 | 核对恢复并提交反馈 |
| `failed` | 工作流一致性故障 | 保留 trace/investigation ID，交给运维 |

`needs_human` 常见原因包括模型传输失败、模型输出无法修复、Runbook/依赖不可用、预算耗尽、证据不充分或冲突未解决。系统不会在这些情况下自动使用 heuristic 填一个根因。

## 6. 假设、证据和模型决策

假设状态：

- `active`：等待更多观测；
- `supported`：已有支持，但不一定足以终结；
- `conflicted`：存在相反证据，必须显式处理；
- `rejected`：已被证据排除。

证据应包含工具、参数和来源。例如 Runbook citation 说明“如何解释/处置”，日志或统计检验说明“本次事故发生了什么”。只引用 Runbook 不能证明根因。

`model_decisions` 用于审计，不应只读 `reason_summary`。同时检查 `tool_name`、`supporting_evidence_ids`、`conflicting_evidence_ids`、`attempt_count`、`repair_attempted` 和 `error_type`。

## 7. 审批与恢复验证

Approver 应按以下顺序审核：

1. 确认根因有至少所需类型的证据；
2. 确认冲突假设已解释；
3. 确认建议动作与证据和 Runbook 一致；
4. 确认动作范围、影响和回退路径；
5. 使用页面最新 `version` 提交批准或拒绝。

批准不等于恢复。动作完成后分别检查：

- `action_executed=true`：执行器完成动作；
- `recovery_verified=true`：后续观测满足恢复谓词。

拒绝不会由模型再次自动批准。HTTP 409 表示页面版本已过期，需要刷新后重新评估。

## 8. 反馈与事故记忆

调查结束后，Analyst 可提交确认根因、1–5 评分和备注。反馈用于记忆候选，但不会让一条未经验证的调查自动成为可信记忆。

记忆进入可召回状态还要满足人工确认、证据多样性和恢复验证。召回记忆只是历史先验；当前事故仍须重新取证。

## 9. API 完整示例

以下使用 Bash、`curl` 和 `python` 解析 JSON。先设置服务地址：

```bash
BASE_URL=http://127.0.0.1:8001
```

登录 Analyst：

```bash
TOKEN=$(curl -fsS -X POST "$BASE_URL/api/v1/auth/login" \
  -H 'Content-Type: application/json' \
  -d '{"email":"analyst@demo.local","password":"demo123"}' \
  | python -c 'import json,sys; print(json.load(sys.stdin)["access_token"])')
```

列出告警并取第一条 ID：

```bash
curl -fsS "$BASE_URL/api/v1/alerts" -H "Authorization: Bearer $TOKEN"
ALERT_ID=$(curl -fsS "$BASE_URL/api/v1/alerts" \
  -H "Authorization: Bearer $TOKEN" \
  | python -c 'import json,sys; print(json.load(sys.stdin)[0]["id"])')
```

创建调查：

```bash
INVESTIGATION=$(curl -fsS -X POST \
  "$BASE_URL/api/v1/alerts/$ALERT_ID/investigations" \
  -H "Authorization: Bearer $TOKEN" \
  -H "Idempotency-Key: manual-investigation-001")
printf '%s\n' "$INVESTIGATION"
INVESTIGATION_ID=$(printf '%s' "$INVESTIGATION" \
  | python -c 'import json,sys; print(json.load(sys.stdin)["id"])')
```

订阅 SSE；断线后把最后收到的数字 ID替换到 `Last-Event-ID`：

```bash
curl -N "$BASE_URL/api/v1/investigations/$INVESTIGATION_ID/events" \
  -H "Authorization: Bearer $TOKEN"
curl -N "$BASE_URL/api/v1/investigations/$INVESTIGATION_ID/events" \
  -H "Authorization: Bearer $TOKEN" \
  -H 'Last-Event-ID: 12'
```

查询最终详情：

```bash
curl -fsS "$BASE_URL/api/v1/investigations/$INVESTIGATION_ID" \
  -H "Authorization: Bearer $TOKEN"
```

若状态为 `awaiting_approval`，从详情取 `approval.id` 和 `version`，再用 Approver 登录：

```bash
APPROVER_TOKEN=$(curl -fsS -X POST "$BASE_URL/api/v1/auth/login" \
  -H 'Content-Type: application/json' \
  -d '{"email":"approver@demo.local","password":"demo123"}' \
  | python -c 'import json,sys; print(json.load(sys.stdin)["access_token"])')

curl -fsS -X POST "$BASE_URL/api/v1/approvals/$APPROVAL_ID/decision" \
  -H "Authorization: Bearer $APPROVER_TOKEN" \
  -H 'Content-Type: application/json' \
  -H 'Idempotency-Key: approval-decision-001' \
  -d "{\"decision\":\"approved\",\"comment\":\"Evidence reviewed\",\"expected_version\":$VERSION}"
```

提交反馈：

```bash
curl -fsS -X POST \
  "$BASE_URL/api/v1/investigations/$INVESTIGATION_ID/feedback" \
  -H "Authorization: Bearer $TOKEN" \
  -H 'Content-Type: application/json' \
  -H 'Idempotency-Key: investigation-feedback-001' \
  -d '{"confirmed_root_cause":"android_payment_regression","rating":5,"comment":"Validated after recovery."}'
```

## 10. Demo reset

只有 `DEMO_MODE=true` 且角色为 Approver 时，`POST /api/v1/demo/reset` 才存在。它会重建合成演示数据，不适合共享或生产环境。执行前确认没有需要保留的演示调查。

## 11. 常见问题

### 页面打开但不能开始调查

检查 `/readyz`。数据库、Redis、模型或 `experimentops_runbooks` alias 任一必需依赖不可用都会阻止正常服务。

### 调查停在 pending

检查 Worker 是否运行、Redis 是否就绪、Outbox 是否积压：

```bash
docker compose ps
docker compose logs --tail=200 worker redis
```

### 调查进入 needs_human

这是安全状态。查看 `needs_human_reason` 和最后的 `model_decisions`；根据错误决定修复依赖、补充人工证据或重新发起新调查。不要修改数据库把它强制标成 completed。

### Runbook 检索不可用

确认 Qdrant alias 存在，必要时由运维重新运行离线 indexer。API 运行时不会自动修复索引。

### SSE 重连看不到旧事件

使用最后成功收到的数字事件 ID作为 `Last-Event-ID`，不要传 investigation ID。代理必须关闭 SSE buffering。

### 审批返回 409

另一位用户或 Worker 已更新调查。重新 GET 详情，复核新的证据与 `version` 后再决定。

### 评测页面代表当前模型效果吗

`/api/v1/evaluations` 是持久化的合成评测记录，不是当前在线模型实时评分。没有兼容性说明时，不应跨 Agent/工具/状态 Schema 比较旧结果。
