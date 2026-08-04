# ExperimentOps Agent 部署指南

本文描述 Docker Compose 演示与面试部署。它展示了 API、Worker、数据库、缓存、对象存储和向量库的生产化边界，但默认账号、默认口令、合成数据和模拟动作不应直接用于正式生产。

如果目标是让 Windows 宿主机只负责浏览器访问和运维、由一台 Linux 虚拟机运行完整服务，请使用[单宿主机 + 单虚拟机部署方案](single-vm-deployment.md)。该方案属于生产化单机部署基线，不宣称分布式或高可用。

## 1. 服务组成

| 服务 | 作用 | 默认宿主端口 |
| --- | --- | ---: |
| `runtime-api` | FastAPI、控制台、SSE、Prometheus | 8001 |
| `migrate` | 启动前执行 Alembic upgrade | 无 |
| `worker` | Celery 调查任务消费者 | 无 |
| `mysql` | 业务状态、Outbox、事件、记忆 | 3306 |
| `redis` | Celery Broker 与可选事件流 | 6379 |
| `minio` / `minio-init` | 预留调查产物对象存储 | 9000 / 9001 |
| `qdrant` | 预留企业向量检索边界 | 6333 / 6334 |

只有控制台/API 端口需要提供给业务用户。MySQL、Redis、MinIO 和 Qdrant 不应直接暴露到公网。

## 2. 环境要求

- Linux 服务器，推荐 Ubuntu 22.04 或更新版本
- Git、Docker Engine、Docker Compose plugin
- 至少 4 CPU、8 GB 内存和 20 GB 可用磁盘用于完整演示栈
- 允许拉取 Docker 基础镜像

Ubuntu 可使用仓库脚本安装 Docker：

```bash
bash scripts/install_server_environment.sh
```

脚本将当前用户加入 `docker` 组后，需要退出并重新登录。非 Ubuntu 系统请使用对应平台的 Docker 官方安装方式。

## 3. 获取代码与配置

```bash
git clone <repository-url> experimentops-agent
cd experimentops-agent
cp .env.example .env
chmod 600 .env
```

至少修改以下配置：

```dotenv
JWT_SECRET=<at-least-32-random-characters>
MYSQL_ROOT_PASSWORD=<strong-root-password>
MYSQL_PASSWORD=<strong-application-password>
DATABASE_URL=mysql+pymysql://experimentops:<url-encoded-password>@mysql:3306/experiment_ops
MINIO_ROOT_USER=<non-default-user>
MINIO_ROOT_PASSWORD=<strong-minio-password>
```

数据库密码若包含 `@`、`:`、`/` 等字符，`DATABASE_URL` 中必须进行 URL 编码。`.env` 已被 Git 忽略，禁止提交真实密钥。

默认 `AGENT_POLICY=heuristic`，不需要 DeepSeek Key。只有主动启用 LLM 模式时才设置：

```dotenv
AGENT_POLICY=llm
LLM_API_KEY=<deepseek-key>
LLM_API_BASE=https://api.deepseek.com
LLM_MODEL=deepseek-chat
```

IQL 模式需要把 checkpoint 安全地放在宿主机并增加只读卷挂载，再设置容器内的 `IQL_CHECKPOINT`。生成的 `.pt` 文件不应提交到 Git。

## 4. 配置校验与启动

直接使用 Compose：

```bash
docker compose config --quiet
docker compose up -d --build
docker compose ps
```

也可以使用辅助脚本：

```bash
bash scripts/deploy_server.sh
```

启动顺序为：MySQL 健康 → `migrate` 执行成功 → API/Worker 启动。查看迁移与服务日志：

```bash
docker compose logs migrate
docker compose logs --tail=200 runtime-api
docker compose logs --tail=200 worker
```

## 5. 健康与烟雾检查

```bash
curl -fsS http://127.0.0.1:8001/healthz
curl -fsS http://127.0.0.1:8001/readyz
curl -fsS http://127.0.0.1:8001/metrics | head
```

`/healthz` 是不访问依赖的 liveness；`/readyz` 检查数据库，且在非 Demo 模式检查 Redis Broker。只有 `/readyz` 返回 200 时才应接收流量。Compose 的 API healthcheck 使用 `/readyz`。随后访问 `http://SERVER_IP:8001/`，使用 Demo 账号登录并完成一次调查。

若服务器有防火墙或云安全组，仅向可信网段开放反向代理的 80/443。推荐由 Nginx、Caddy 或云负载均衡终止 TLS，再反向代理至 8001。

SSE 反向代理需要关闭响应缓冲并提高读取超时。例如 Nginx location 至少配置：

```nginx
proxy_http_version 1.1;
proxy_buffering off;
proxy_read_timeout 300s;
proxy_set_header X-Forwarded-Proto $scheme;
proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
```

## 6. 数据与持久化

Compose 使用以下 named volumes：

- `mysql_data`
- `redis_data`
- `minio_data`
- `qdrant_data`

模型目录 `./models` 以宿主机目录挂载。默认确定性检索不会下载 BGE；只有显式使用 BGE 适配器时才需要准备模型文件与更多磁盘。

不要执行 `docker compose down -v`，除非明确希望删除全部持久化数据。普通停止使用：

```bash
docker compose down
```

## 7. Demo 与非 Demo 模式

`DEMO_MODE=true` 允许本地自动建表，并开放审批人破坏性重置接口。`SYNTHETIC_SEED_ON_START=true` 则只负责在实验表为空时，以非破坏方式写入确定性合成账号和场景；它不会在重复启动时清空已有调查、记忆或用户。

`SYNTHETIC_SEED_ON_START` 未显式配置时默认跟随 `DEMO_MODE`。生产化演练可以使用 `DEMO_MODE=false`、`SYNTHETIC_SEED_ON_START=true`：重置接口关闭，数据库结构仍必须由成功的 `migrate` 创建，但面试所需 synthetic 数据可显式初始化。关闭 Demo 并不等同于已经接入真实企业数据。

## 8. 更新与回滚

更新前记录当前 commit 并确认工作区干净：

```bash
git status --short
git rev-parse HEAD
git pull --ff-only
docker compose up -d --build
```

Alembic 会在新 API 启动前升级数据库。升级后检查：

```bash
docker compose ps
docker compose logs migrate
curl -fsS http://127.0.0.1:8001/healthz
curl -fsS http://127.0.0.1:8001/readyz
```

如需回滚应用，切换到已验证 commit 后重新构建。数据库 downgrade 可能丢失数据，不应在未备份和未审查迁移脚本时自动执行。

## 9. 备份建议

正式共享演示前至少备份 MySQL：

```bash
docker compose exec -T mysql sh -c \
  'exec mysqldump -uroot -p"$MYSQL_ROOT_PASSWORD" experiment_ops' > experiment_ops.sql
```

恢复操作会覆盖数据库，应在隔离环境验证后执行。MinIO/Qdrant 若开始存放真实产物，也需要分别配置桶复制、快照和保留策略。

## 10. 可观测性

采集 `/metrics` 并重点关注：

- HTTP 请求量、状态码和耗时
- 调查创建数量
- 策略降级数量与请求策略
- 审批批准/拒绝数量

应用日志为结构化 JSON，可按 `trace_id` 关联 API、调查事件和错误响应。日志不记录 Authorization Header，但生产环境仍需设置集中日志访问控制与保留期限。

## 11. 正式生产前必须补齐

- 使用 Secret Manager，不把密钥长期放在普通 `.env`
- 外部 IdP/SSO、账号生命周期与细粒度组织权限
- TLS、WAF、限流、审计日志归档和告警
- MySQL 高可用、自动备份、恢复演练与 Redis 持久化策略
- ClickHouse/数据仓库和真实实验平台 Gateway
- 数据脱敏、租户隔离、保留与删除策略
- Runbook 审核、变更流程和线上动作适配器的双重保护

默认 Compose 是可复现工程演示，不是经过安全认证的生产发行版。
