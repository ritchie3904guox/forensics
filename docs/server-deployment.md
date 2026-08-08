# ExperimentOps Agent Linux 服务器部署指南

本文给出一台 Linux 服务器上的生产形态部署步骤。它使用仓库根目录 `docker-compose.yml`，便于开发/内网验收；需要只发布 Nginx、隔离中间件端口时，使用更严格的 [单 VM 部署方案](single-vm-deployment.md)。

部署的强制顺序是：构建制品 → 配置密钥 → 启动中间件 → migration → Runbook indexer → 校验 alias → API/Worker → readiness → LLM 调查闭环。不要用一次无条件 `docker compose up -d` 跳过索引发布。

## 1. 组件与端口

| 服务 | 作用 | 根 Compose 默认端口 |
|---|---|---|
| `runtime-api` | FastAPI、静态控制台、SSE | 8001 |
| `worker` | Celery Outbox 调查任务 | 不发布 |
| `migrate` | 一次性 Alembic migration | 不发布 |
| `mysql` | 权威业务数据 | 3306 |
| `redis` | Celery broker | 6379 |
| `minio` / `minio-init` | 原始数据与制品桶 | 9000/9001 |
| `qdrant` | Runbook alias 与事故记忆 | 6333/6334 |

根 Compose 会为本地调试发布多个中间件端口。互联网或共享网段部署必须使用防火墙限制它们，或者改用 `deploy/single-vm/compose.yml`，后者只发布 Nginx gateway。

## 2. 前置条件

推荐：

- 64-bit Linux，4 vCPU、16 GB RAM、至少 40 GB可用磁盘；
- Docker Engine 24+ 和 Compose plugin v2；
- Git、curl、tar、sha256sum；
- 能访问容器镜像仓库、BGE-M3 模型源和 LLM API；
- 时间同步和稳定 DNS；
- 有权限配置防火墙、备份目录和密钥文件。

检查命令：

```bash
uname -a
free -h
df -h
docker version
docker compose version
curl -I https://api.deepseek.com
```

## 3. 获取并冻结版本

```bash
sudo mkdir -p /opt/experimentops/releases /opt/experimentops/shared/models
sudo chown -R "$USER":"$USER" /opt/experimentops
cd /opt/experimentops/releases
git clone <repository-url> research-copilot
cd research-copilot
git fetch --all --tags --prune
git checkout codex/experiment-ops-agent
git rev-parse HEAD
git status --short
```

生产发布应固定完整 commit，而不是依赖移动分支名：

```bash
RELEASE_COMMIT=$(git rev-parse HEAD)
printf 'RELEASE_COMMIT=%s\n' "$RELEASE_COMMIT"
```

若从 CI 传输 tar 包，应同时传输 `.sha256` 并在服务器执行 `sha256sum -c`。

## 4. 创建密钥配置

```bash
cp .env.example .env
chmod 600 .env
```

生成随机值：

```bash
openssl rand -hex 32
openssl rand -base64 36
```

编辑 `.env`，至少确认：

```dotenv
ENVIRONMENT=production
DEMO_MODE=false
SYNTHETIC_SEED_ON_START=false
AGENT_POLICY=llm
LLM_REQUIRED=true
LLM_PROVIDER=deepseek
LLM_MODEL=deepseek-chat
LLM_API_BASE=https://api.deepseek.com
LLM_API_KEY=<真实密钥>
JWT_SECRET=<至少32字符随机值>

MYSQL_ROOT_PASSWORD=<随机值>
MYSQL_PASSWORD=<随机值>
DATABASE_URL=mysql+pymysql://experimentops:<URL编码密码>@mysql:3306/experiment_ops
REDIS_URL=redis://redis:6379/0

QDRANT_URL=http://qdrant:6333
RUNBOOK_REQUIRED=true
RUNBOOK_ALIAS=experimentops_runbooks
RUNBOOK_DENSE_MODEL=BAAI/bge-m3
RUNBOOK_DENSE_DIMENSION=1024
MEMORY_COLLECTION=experimentops_memories
```

根 Compose 的 Redis 默认没有密码，适合受控内网开发；生产请改用单 VM Compose 或为 Redis 增加认证。数据库 URL中的特殊字符必须 URL encode。

检查没有占位符或空 LLM key：

```bash
grep -n 'CHANGE_ME\|replace-with' .env && exit 1 || true
test -n "$(sed -n 's/^LLM_API_KEY=//p' .env)"
docker compose --env-file .env config --quiet
```

不要把 `docker compose config` 的完整输出写入共享日志，因为展开结果可能包含密钥。

## 5. 构建镜像

```bash
docker compose --env-file .env build --pull runtime-api worker migrate
docker image ls | grep experimentops
```

首次构建会安装 CPU PyTorch 和后端依赖。保留构建日志和源 commit，便于回滚。

## 6. 只启动中间件

```bash
docker compose --env-file .env up -d mysql redis minio minio-init qdrant
docker compose --env-file .env ps
docker compose --env-file .env logs --tail=100 mysql redis minio qdrant
```

等待 MySQL 和 Redis healthy：

```bash
until docker compose --env-file .env ps mysql | grep -q healthy; do sleep 2; done
until docker compose --env-file .env ps redis | grep -q healthy; do sleep 2; done
```

## 7. 执行 migration

```bash
docker compose --env-file .env run --rm migrate
docker compose --env-file .env ps -a migrate
docker compose --env-file .env logs migrate
```

命令必须以 0 退出。不要通过 API 自动建表来替代生产 migration。

## 8. 离线构建 Runbook 索引

运行一次性 indexer；它会下载/加载 BGE-M3、创建影子 collection、校验并原子切换 alias：

```bash
docker compose --env-file .env run --rm runtime-api \
  python -m app.commands.index_runbooks \
  --source /app/runbooks \
  --qdrant-url http://qdrant:6333 \
  --alias experimentops_runbooks
```

标准输出是 JSON，包含 `changed`、`collection_name`、`manifest_hash`、`document_count` 和 `chunk_count`。保存它：

```bash
mkdir -p deployment-evidence
docker compose --env-file .env run --rm runtime-api \
  python -m app.commands.index_runbooks \
  --source /app/runbooks \
  --qdrant-url http://qdrant:6333 \
  --alias experimentops_runbooks \
  | tee deployment-evidence/runbook-index.json
```

第二次运行相同内容应是幂等的；不要手工删除当前 alias 指向的 collection。

## 9. 校验 Runbook alias

通过 Compose 网络请求 alias 作为 collection；HTTP 200 证明 alias 可解析：

```bash
docker compose --env-file .env run --rm --no-deps runtime-api python -c \
  "import json,urllib.request; u='http://qdrant:6333/collections/experimentops_runbooks'; print(json.dumps(json.load(urllib.request.urlopen(u)), indent=2))"
```

同时列出全部 alias，确认名称与目标：

```bash
docker compose --env-file .env run --rm --no-deps runtime-api python -c \
  "import json,urllib.request; print(json.dumps(json.load(urllib.request.urlopen('http://qdrant:6333/aliases')), indent=2))"
```

如果 alias 不存在，不要启动对外服务；检查 indexer 输出、Qdrant 日志、模型下载和磁盘空间。

## 10. 启动 API 和 Worker

```bash
docker compose --env-file .env up -d runtime-api worker
docker compose --env-file .env ps
docker compose --env-file .env logs --tail=200 runtime-api worker
```

模型 readiness 会进行真实提供商探测。API key 无效、网络不可达或 alias 无效都会使 `runtime-api` unhealthy，这是预期的拒绝流量行为。

## 11. 健康与 readiness

```bash
curl -fsS http://127.0.0.1:8001/healthz
curl -fsS http://127.0.0.1:8001/readyz | tee deployment-evidence/readyz.json
```

若 `/readyz` 返回 503，保留响应和日志：

```bash
curl -sS -i http://127.0.0.1:8001/readyz
docker compose --env-file .env logs --since=10m runtime-api worker
```

不要把 liveness 200 当作部署完成。

## 12. LLM 调查闭环烟雾测试

只有配置了 synthetic seed 或已有真实告警时才能创建调查。隔离验收环境可临时使用 `SYNTHETIC_SEED_ON_START=true`，验收后恢复生产配置。

```bash
BASE_URL=http://127.0.0.1:8001
TOKEN=$(curl -fsS -X POST "$BASE_URL/api/v1/auth/login" \
  -H 'Content-Type: application/json' \
  -d '{"email":"analyst@demo.local","password":"demo123"}' \
  | python3 -c 'import json,sys; print(json.load(sys.stdin)["access_token"])')
ALERT_ID=$(curl -fsS "$BASE_URL/api/v1/alerts" -H "Authorization: Bearer $TOKEN" \
  | python3 -c 'import json,sys; print(json.load(sys.stdin)[0]["id"])')
curl -fsS -X POST "$BASE_URL/api/v1/alerts/$ALERT_ID/investigations" \
  -H "Authorization: Bearer $TOKEN" \
  -H "Idempotency-Key: deploy-smoke-$(date +%s)"
```

确认详情中的 `policy=llm`、`policy_used=llm`、`degraded=false`，并出现 `model_decisions`、工具证据和假设。合法终点是 `completed`、`awaiting_approval` 或有明确原因的 `needs_human`；不得出现 silent heuristic fallback。

## 13. 防火墙与反向代理

若继续使用根 Compose，至少只允许可信来源访问 8001，并阻止外部访问 3306、6379、9000、9001、6333 和 6334。更推荐使用单 VM Compose 的 Nginx edge。

Nginx 的 SSE location 必须包含：

```nginx
proxy_buffering off;
proxy_cache off;
proxy_read_timeout 300s;
```

TLS 应在 Nginx 或上游受管负载均衡器终止。不要直接把 Uvicorn 暴露到互联网。

## 14. 日志、指标和告警

```bash
docker compose --env-file .env logs -f runtime-api worker
curl -fsS http://127.0.0.1:8001/metrics
```

建议告警：readiness 连续失败、Outbox 积压、Worker 重试增长、模型错误率、`needs_human` 原因异常集中、Qdrant 容量、MySQL 磁盘和备份失败。指标标签不得包含 API key、Prompt 全文或用户敏感数据。

## 15. 备份与恢复

至少备份 MySQL 和 Qdrant volume；MinIO 按保留策略备份。Runbook collection 可由版本化源重建，但事故记忆不可只依赖重建。

```bash
mkdir -p /var/backups/experimentops
docker compose --env-file .env exec -T mysql \
  mysqldump -uroot -p"$(sed -n 's/^MYSQL_ROOT_PASSWORD=//p' .env)" \
  --single-transaction experiment_ops \
  | gzip -9 > /var/backups/experimentops/mysql-$(date +%F-%H%M%S).sql.gz
gzip -t /var/backups/experimentops/mysql-*.sql.gz
```

在隔离环境定期执行恢复演练。仅有备份文件不等于可恢复。

## 16. 更新与回滚

更新前备份并记录当前 commit、镜像 ID、migration revision 和 Runbook manifest。新版本仍按完整顺序部署，不要只重启 API：

```bash
git fetch --all --tags --prune
git checkout <new-commit>
docker compose --env-file .env build runtime-api worker migrate
docker compose --env-file .env run --rm migrate
docker compose --env-file .env run --rm runtime-api \
  python -m app.commands.index_runbooks --qdrant-url http://qdrant:6333
docker compose --env-file .env up -d runtime-api worker
curl -fsS http://127.0.0.1:8001/readyz
```

应用回滚前检查 migration 是否向后兼容。Runbook indexer 的 alias 切换是原子的；需要知识回滚时应重新发布旧版本源，而不是删除当前 collection。

## 17. 停止与故障处理

安全停止应用但保留数据：

```bash
docker compose --env-file .env stop runtime-api worker
```

停止全部容器但保留 volumes：

```bash
docker compose --env-file .env down
```

不要执行 `down -v`，除非明确要删除所有持久数据并已有可验证备份。

排查顺序：readiness JSON → API/Worker 日志 → Redis/Outbox → 模型连通性 → Qdrant alias → MySQL migration。修复依赖后让调查按幂等工作流恢复，不要直接编辑状态表。
