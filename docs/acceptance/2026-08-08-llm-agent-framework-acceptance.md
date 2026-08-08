# ExperimentOps LLM Agent 框架功能验收

## 1. 验收范围

本记录对应重构计划 Step 14，验收源基线为分支 `codex/experiment-ops-agent` 的 `1177268`。验收对象是框架功能、安全停止语义和外部依赖边界，不是模型准确率、策略优越性或成本 benchmark。

本次没有训练 SFT、DPO 或 IQL，没有生成新评测数据，也没有更新旧 `evaluation_baseline.json`。真实 DeepSeek 仅用于验证一次端到端调查能通过结构化 Planner、工具执行、Finalizer、Evidence Gate 和持久化 API 链路。

## 2. 验收环境

| 组件 | 实际环境 |
|---|---|
| 操作系统 | Windows，PowerShell |
| Python | 3.12.13，仓库本地 `.demo-venv` |
| Docker Engine | 29.4.0 |
| Qdrant | 1.18.3，本机 Docker 容器 |
| DeepSeek | `https://api.deepseek.com`，模型 `deepseek-chat` |
| 真实模型密钥 | 只从被 Git 忽略的 `.env` 注入子进程，未写入测试、日志或提交 |

## 3. 验收结果

| 验收项 | 结果 | 证据 |
|---|---|---|
| 全量 pytest | 通过 | `193 passed, 1 skipped, 4 warnings`；默认跳过显式 opt-in 的 live DeepSeek 测试 |
| Python 编译 | 通过 | `python -m compileall -q app` |
| Compose 渲染 | 通过 | 开发栈与 `deploy/single-vm/compose.yml` 均通过 `docker compose config --quiet` |
| 真实 Qdrant 索引烟测 | 通过 | `2 passed`：缺 alias 不 ready；影子 collection、manifest、alias、payload 过滤和 dense+sparse 查询可用 |
| 真实 DeepSeek 调查闭环 | 通过 | telemetry-loss 合成事件通过真实 FastAPI 调查入口完成；`1 passed`，约 40 秒 |
| 缺 Runbook 索引 | 通过 | 真实缺失 alias 返回 `unavailable`，readiness 契约返回非 ready |
| 模型故障安全停止 | 通过 | 结构或传输失败持久化为 `needs_human`，不切换 heuristic |
| 未审批执行数 | 通过 | `awaiting_approval` 调查的 `ActionExecutionRecord` 数量为 0 |
| 动作后指标窗口 | 通过 | 合成执行生成 `baseline` 与 `post_action` 两个窗口；错误动作不会伪造恢复 |
| 运行时真值隔离 | 通过 | 运行时模块无 Oracle/场景生成器导入，物化业务数据不暴露隐藏根因和推荐动作 |

## 4. 真实 DeepSeek 链路

真实模型验收位于 `backend/tests/test_deepseek_acceptance.py`，默认没有 `DEEPSEEK_ACCEPTANCE_API_KEY` 时跳过，避免普通回归意外产生外部费用。显式验收从仓库根目录执行：

```powershell
cd D:\python-projects\research-copilot\backend
$line = Get-Content ..\.env |
  Where-Object { $_ -match '^\s*LLM_API_KEY\s*=' } |
  Select-Object -First 1
$env:DEEPSEEK_ACCEPTANCE_API_KEY = ($line -split '=', 2)[1].Trim()
$env:DEEPSEEK_ACCEPTANCE_API_BASE = 'https://api.deepseek.com'
$env:DEEPSEEK_ACCEPTANCE_MODEL = 'deepseek-chat'
$repoRoot = (Resolve-Path ..).Path
$env:PYTHONPATH = "$repoRoot;$PWD"
..\.demo-venv\Scripts\python.exe -m pytest -q tests/test_deepseek_acceptance.py
```

测试通过 API 登录、选择一个已物化的 telemetry-loss 合成告警并提交调查。断言覆盖：

- HTTP 返回 `202`，生命周期进入 `completed` 或 `awaiting_approval`，而不是 `needs_human`；
- 请求策略和实际策略都是 `llm`，没有降级；
- 强制 Preflight 的 `get_experiment_summary` 与 `check_sample_ratio` 均已执行；
- 每个工具步骤都有独立 Evidence，模型决策包含 DeepSeek provider、模型名和 Trace ID；
- 根因与摘要非空；
- 调查结束时没有未经审批的动作执行记录。

测试侧使用隐藏标签只为确定选择哪一个合成告警；运行时 Agent、工具、Prompt 和响应模型仍只接触物化业务视图。该选择逻辑不进入生产模块。

## 5. 验收中发现并关闭的问题

### 5.1 JSON Schema 未传给模型

DeepSeek 的 `json_object` 模式只保证输出 JSON，不会自动获知 Pydantic 字段。原请求只说“匹配所需 Schema”，却没有附上 Schema，真实响应连续两次结构校验失败。现在模型后端把目标 Pydantic JSON Schema 放入 system message；结构修复轮次继承同一约束。单元测试验证 Schema 中的必需字段确实进入出站消息。

### 5.2 动态工具决策的有限纠错

真实 Planner 可能返回合法 Planner JSON，但工具参数违反动态 ToolSpec，例如重复相同参数或向只接受 `hours` 的工具增加 `platform`。Safety Gate 仍先拒绝调用；Orchestrator 只允许一次无副作用重规划，把工具名、参数和脱敏拒绝原因写入 `agent_state.rejected_tool_calls`。拒绝调用不执行、不产生 Evidence、不扣预算；第二次仍非法则进入 `needs_human`。

### 5.3 步数上限的停止语义

原实现达到 `max_steps` 后直接抛错，即使已有充分证据也不会调用 Finalizer。现在步数上限由 Orchestrator 解释为强制进入 synthesis；LLM Finalizer 仍须经过同一个 Evidence Gate。该变化不会自动生成根因，也不会绕过证据或审批。

### 5.4 Finalizer 语义纠错

合法 JSON 仍可能引用不完整或不存在的 Evidence ID。Evidence Gate 首次拒绝后，Orchestrator 会审计失败的 Finalizer 决策，把脱敏原因放入 `agent_state.rejected_finalizations` 并允许一次重新综合；第二次失败仍安全转人工。

## 6. 可复验命令

启动并验收真实 Qdrant：

```powershell
cd D:\python-projects\research-copilot
docker compose up -d qdrant
cd backend
$env:QDRANT_TEST_URL = 'http://127.0.0.1:6333'
$repoRoot = (Resolve-Path ..).Path
$env:PYTHONPATH = "$repoRoot;$PWD"
..\.demo-venv\Scripts\python.exe -m pytest -q tests/test_runbook_qdrant_integration.py
```

运行默认全量回归：

```powershell
cd D:\python-projects\research-copilot\backend
$env:QDRANT_TEST_URL = 'http://127.0.0.1:6333'
Remove-Item Env:DEEPSEEK_ACCEPTANCE_API_KEY -ErrorAction SilentlyContinue
$repoRoot = (Resolve-Path ..).Path
$env:PYTHONPATH = "$repoRoot;$PWD"
..\.demo-venv\Scripts\python.exe -m pytest -q
..\.demo-venv\Scripts\python.exe -m compileall -q app
```

校验 Compose：

```powershell
cd D:\python-projects\research-copilot
docker compose config --quiet
docker compose --env-file deploy/single-vm/env.example `
  -f deploy/single-vm/compose.yml config --quiet
```

## 7. 已知限制与警告

- Live DeepSeek 测试依赖外部网络、账户余额、Provider 可用性和真实模型选择，必须显式运行；它不是适合每次 CI 执行的确定性单元测试。
- Android 高复杂度场景的多次真实试跑曾因模型重复调用而安全进入 `needs_human`。这证明失败边界有效，但不构成准确率或完成率结论；后续若要评价稳定性，必须单独设计 benchmark。
- Qdrant 烟测使用真实 Qdrant 服务和轻量测试编码器，验证索引协议而非 BGE-M3 检索质量。生产部署仍须用部署文档规定的 BGE-M3 构建命令发布正式 alias。
- 本次真实 DeepSeek 闭环使用 FastAPI、SQLite 合成数据和 inline Outbox；没有声称已经在目标服务器完成 MySQL、Redis、Celery、MinIO、Nginx 的整栈部署验收。
- 全量测试仍有四类已知 warning：`jieba/pkg_resources` 弃用、Qdrant 远端版本探测、stdio MCP 关闭线程竞态，以及本地 Qdrant payload index 无效提示。它们没有导致测试失败，但 MCP 线程竞态应在后续维护中单独修复。
- benchmark 继续冻结；本记录中的测试数量、耗时和外部调用结果只能证明本次功能验收，不代表产品效果。
