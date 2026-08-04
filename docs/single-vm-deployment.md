# ExperimentOps 单宿主机 + 单虚拟机部署方案

## 1. 方案定位

本方案用于个人电脑上的生产化部署演练：Windows 宿主机作为访问端和运维终端，一台 Linux 虚拟机承载 ExperimentOps 的入口、应用进程和全部中间件。

更准确的表述是：

> 宿主机通过浏览器或命令行访问虚拟机中的 ExperimentOps 服务。

它属于“宿主机—虚拟机分层部署”或“生产化单机部署基线”，不是分布式部署，也不提供跨节点高可用。它重点验证以下工程能力：

- Nginx 统一入口与 SSE 反向代理。
- API、Worker、迁移任务和中间件的容器隔离。
- 数据卷、数据库迁移、健康检查和备份边界。
- 私网访问、端口收敛、密钥分离和最小暴露面。
- 宿主机故障、虚拟机故障和容器故障的责任边界。

## 2. 部署拓扑

```mermaid
flowchart LR
    subgraph HOST["Windows 宿主机 · 访问与运维端"]
        BROWSER["浏览器"]
        SSH["SSH / curl / 运维命令"]
    end

    subgraph VM["Linux 虚拟机 · 192.168.56.10"]
        NGINX["Nginx · 80/443"]
        API["FastAPI"]
        MIGRATE["Alembic Migrate"]
        WORKER["Celery Worker"]
        MYSQL[("MySQL")]
        REDIS[("Redis")]
        MINIO[("MinIO")]
        QDRANT[("Qdrant")]

        NGINX --> API
        API --> MYSQL
        API --> REDIS
        WORKER --> MYSQL
        WORKER --> REDIS
        WORKER --> MINIO
        WORKER --> QDRANT
        MIGRATE --> MYSQL
    end

    BROWSER -->|"http://experimentops.local"| NGINX
    SSH -->|"22/tcp"| VM
```

宿主机不运行 MySQL、Redis 或业务进程。虚拟机是唯一服务端，Nginx 是唯一业务入口。FastAPI、MySQL、Redis、MinIO 和 Qdrant 的容器端口不直接发布到 Host-only 网络。

## 3. 网络规划

推荐为虚拟机配置两块虚拟网卡：

| 网卡 | 用途 | 示例 |
| --- | --- | --- |
| NAT | 虚拟机访问软件源、Git 和镜像仓库 | DHCP，由虚拟化软件管理 |
| Host-only / Internal | 宿主机访问虚拟机，不进入外部局域网 | 宿主机 `192.168.56.1/24`，虚拟机 `192.168.56.10/24` |

推荐访问控制：

| 来源 | 目标 | 端口 | 用途 |
| --- | --- | ---: | --- |
| 宿主机 `192.168.56.1` | 虚拟机 | 22 | SSH 运维 |
| 宿主机 `192.168.56.1` | 虚拟机 | 80/443 | 控制台和 API |
| Docker 应用网络 | MySQL | 3306 | 业务持久化 |
| Docker 应用网络 | Redis | 6379 | Celery Broker 和事件流 |
| Docker 应用网络 | MinIO | 9000 | 调查产物 |
| Docker 应用网络 | Qdrant | 6333 | 向量检索 |

MySQL、Redis、MinIO 和 Qdrant 不应监听虚拟机的 `0.0.0.0`。需要临时维护时，先 SSH 到虚拟机执行 `docker compose exec`；需要图形化客户端时使用 SSH 本地端口转发，不长期开放中间件端口。

宿主机可以直接访问 `http://192.168.56.10/`。如希望使用稳定名称，在 Windows hosts 文件中添加：

```text
192.168.56.10 experimentops.local
```

此映射只负责名称解析，不提供 TLS。Host-only 隔离环境可先使用 HTTP；需要演练 HTTPS 时，应为 `experimentops.local` 签发本地受信任证书，并把证书以不进入 Git 的只读文件挂载给 Nginx。

## 4. 虚拟机资源

完整栈建议配置：

| 资源 | 建议值 | 最低演示值 |
| --- | ---: | ---: |
| vCPU | 4 | 2 |
| 内存 | 10–12 GB | 8 GB |
| 系统盘 | 60 GB 动态扩容 | 35 GB |
| 操作系统 | Ubuntu Server 24.04 LTS | Ubuntu Server 22.04 LTS |

宿主机建议至少 24 GB 内存。若宿主机只有 16 GB，应减少 Worker 并发、关闭非必要模型加载，并避免同时运行其他大型虚拟机。Qdrant 和 MinIO 当前是可替换基础设施边界，默认 Agent 闭环不依赖大型向量模型。

## 5. 服务边界

虚拟机中的容器按职责划分：

| 容器 | 是否对宿主机开放 | 说明 |
| --- | --- | --- |
| `gateway` | 是，80/443 | Nginx 唯一业务入口 |
| `runtime-api` | 否 | 只接受 Nginx 和内部健康检查访问 |
| `worker` | 否 | 消费调查任务，不接受入站业务流量 |
| `migrate` | 否 | 启动前升级数据库，成功后退出 |
| `mysql` | 否 | 业务状态、Outbox、事件和记忆 |
| `redis` | 否 | Broker、结果和可选事件流 |
| `minio` / `minio-init` | 否 | 对象存储与桶初始化 |
| `qdrant` | 否 | 向量检索基础设施边界 |

Nginx 必须为调查 SSE 关闭代理缓冲，并转发 `X-Forwarded-*` 和 `X-Trace-ID`。`/healthz` 用于进程存活检查，`/readyz` 用于数据库和队列依赖检查；只有 readiness 成功后才接收业务流量。

## 6. 数据和密钥

- MySQL、Redis、MinIO、Qdrant 使用独立 named volume。
- 环境文件、证书、数据库备份和模型权重不进入 Git。
- 环境文件保存在 release 目录之外的 `/etc/experimentops/single-vm.env`，权限设置为 `0600`；切换代码版本不会覆盖密钥。
- `JWT_SECRET`、MySQL 密码、Redis 密码和 MinIO 密钥不得使用仓库默认值。
- 数据库密码进入 URL 前必须进行 URL 编码。
- 备份文件写到 `/var/backups/experimentops`，模型写到 `/opt/experimentops/shared/models`；两者均独立于 release，再通过受控方式备份或更新。

由于当前项目没有真实企业数据，部署可以显式初始化合成实验和演示账号，但必须继续标注为 synthetic。关闭重置接口、启用 Redis readiness 和使用 Alembic，并不代表已经接入真实企业数据。

## 7. 故障边界

| 故障 | 影响 | 恢复方式 |
| --- | --- | --- |
| 浏览器关闭 | 调查继续运行 | 重新登录，通过持久事件和 SSE 游标恢复 |
| Nginx 容器退出 | 暂时无法访问入口 | Compose 重启容器，API 数据不丢失 |
| API 容器退出 | 新请求中断 | 重启 API；调查状态在 MySQL 中 |
| Worker 容器退出 | 异步任务延迟 | 重启 Worker；Outbox 和幂等键避免重复副作用 |
| MySQL 容器退出 | 系统不可用 | 使用数据卷重启；损坏时从备份恢复 |
| 整台虚拟机退出 | 所有服务不可用 | 启动虚拟机并恢复 Compose |
| 宿主机损坏 | 无法访问和运维 | 虚拟机是否保留取决于虚拟磁盘位置和备份 |

单虚拟机仍然存在一个明确的单点故障：虚拟机或宿主机故障会使整个系统不可用。正式高可用生产环境应至少把应用实例、数据库、Redis 和对象存储拆到不同故障域，不能把本方案描述为高可用或分布式生产集群。

## 8. 部署文件说明

实现位于 `deploy/single-vm/`：

- `compose.yml`：虚拟机完整服务栈，只向虚拟机网卡发布 Nginx。
- `nginx.conf`：控制台/API 反向代理、SSE、限流和安全响应头。
- `env.example`：不含真实密钥的部署变量模板。
- `scripts/deploy.sh`：配置校验、镜像构建和服务启动。
- `scripts/check.sh`：VM 内健康、迁移结果和端口发布检查。
- `scripts/backup-mysql.sh`：使用 `mysqldump --single-transaction` 创建备份。
- `host-check.ps1`：从 Windows 检查入口连通性和中间件端口隔离。

后续命令均假设仓库在 Windows 的 `D:\py\research-copilot`，VM Host-only 地址为 `192.168.56.10`，登录用户为 `deployer`。如实际值不同，必须统一替换，不能混用示例地址。

## 9. 从打包到部署成功的实施顺序

### 9.1 在宿主机冻结并验证发布版本

发布包必须来自一个已经提交的 commit，不能把工作区中的临时文件直接复制到 VM。先在 Windows PowerShell 中执行：

```powershell
Set-Location D:\py\research-copilot
git status --short
git branch --show-current
git rev-parse HEAD
python -m compileall backend/app
python -m pytest backend/tests -q
```

预期结果：

- `git status --short` 没有输出；如有输出，应先判断、提交或明确排除这些改动。
- 记录当前分支和完整 commit SHA，发布、回滚和问题定位都以它为准。
- 语法检查和测试全部通过。测试失败时不得继续打包。

### 9.2 生成带版本号和校验值的发布包

仍在仓库根目录执行：

```powershell
$commit = (git rev-parse --short=12 HEAD).Trim()
$package = "experimentops-$commit.tar.gz"
git archive --format=tar.gz --output $package HEAD
$hash = (Get-FileHash $package -Algorithm SHA256).Hash.ToLowerInvariant()
"$hash  $package" | Set-Content -Encoding ascii "$package.sha256"
Get-Item $package, "$package.sha256"
Get-Content "$package.sha256"
```

这一步只打包 Git 已跟踪内容，不会包含 `.env`、本地模型、数据库、备份或其他密钥。保存以下发布证据：

- 完整 commit SHA。
- `experimentops-<short-sha>.tar.gz`。
- 对应的 `.sha256` 文件。
- 本地测试结果。

不要使用“latest.zip”这类无法追溯的文件名，也不要把 VM 的 `.env` 打进发布包。

### 9.3 创建并配置 Linux VM

推荐 Ubuntu Server 24.04 LTS、4 vCPU、10–12 GB 内存、60 GB 动态磁盘，并配置：

1. NAT 网卡：用于 VM 下载软件包和容器镜像。
2. Host-only 网卡：宿主机 `192.168.56.1/24`，VM `192.168.56.10/24`。

在 VM 中用 `ip -br address` 确认真实接口名。Host-only 静态地址的 Netplan 示例（`enp0s8` 必须替换成实际接口名）：

```yaml
network:
  version: 2
  ethernets:
    enp0s8:
      dhcp4: false
      addresses:
        - 192.168.56.10/24
```

保存到 `/etc/netplan/60-host-only.yaml` 后执行：

```bash
sudo netplan try
sudo netplan apply
ip -br address
```

先使用 `netplan try`，避免地址写错后直接失去 SSH 连接。不要在 Host-only 网卡上配置默认网关；默认出站路由应继续由 NAT 网卡提供。

从宿主机验证基础网络：

```powershell
Test-NetConnection 192.168.56.10 -Port 22
```

预期 `TcpTestSucceeded` 为 `True`。

### 9.4 配置 VM 防火墙

只允许宿主机通过 Host-only 网络访问 SSH 和 HTTP：

```bash
sudo apt-get update
sudo apt-get install -y ufw
sudo ufw default deny incoming
sudo ufw default allow outgoing
sudo ufw allow from 192.168.56.1 to any port 22 proto tcp
sudo ufw allow from 192.168.56.1 to any port 80 proto tcp
sudo ufw enable
sudo ufw status verbose
```

不要为 3306、6379、9000、9001、6333 或 6334 添加规则。Compose 本身也不会发布这些端口，防火墙是第二道边界。

### 9.5 把发布包传输并校验到 VM

在宿主机打包目录中执行：

```powershell
scp $package "$package.sha256" deployer@192.168.56.10:/tmp/
```

登录 VM 后进行完整性校验并解压到独立 release 目录：

```bash
ssh deployer@192.168.56.10
cd /tmp
sha256sum --check experimentops-<short-sha>.tar.gz.sha256
release=experimentops-<short-sha>
sudo install -d -m 0755 -o "$USER" -g "$USER" "/opt/experimentops/releases/$release"
tar -xzf "$release.tar.gz" -C "/opt/experimentops/releases/$release"
sudo ln -sfn "/opt/experimentops/releases/$release" /opt/experimentops/current
readlink -f /opt/experimentops/current
```

把 `<short-sha>` 替换为真实值。`sha256sum` 必须显示 `OK`；失败表示传输文件与打包文件不一致，应停止部署并重新传输。

采用 `releases/<commit>` 加 `current` 软链接，是为了保留上一版代码并支持快速切回；数据卷不放在 release 目录中。

### 9.6 安装 Docker Engine 与 Compose plugin

项目内脚本只支持 Ubuntu：

```bash
cd /opt/experimentops/current
bash scripts/install_server_environment.sh
```

如脚本把当前用户加入 `docker` 组，需要退出 SSH 并重新登录，然后确认：

```bash
docker --version
docker compose version
docker info
```

三个命令都成功后继续。若 `docker info` 报权限错误，确认重新登录生效，或检查当前用户是否属于 `docker` 组。

### 9.7 创建生产化运行配置

进入部署目录，把模板安装到 release 目录之外的持久配置目录：

```bash
cd /opt/experimentops/current/deploy/single-vm
sudo install -d -m 0700 -o "$USER" -g "$USER" /etc/experimentops
sudo install -m 0600 -o "$USER" -g "$USER" env.example /etc/experimentops/single-vm.env
sudo install -d -m 0700 -o "$USER" -g "$USER" /var/backups/experimentops
sudo install -d -m 0750 -o "$USER" -g "$USER" /opt/experimentops/shared/models
export ENV_FILE=/etc/experimentops/single-vm.env
```

后续每次重新登录 SSH，如果要直接运行 Compose 命令，先重新执行 `export ENV_FILE=/etc/experimentops/single-vm.env`。仓库提供的 `deploy.sh`、`check.sh` 和 `backup-mysql.sh` 会自动优先读取该系统配置，不依赖环境变量。

先分别生成密钥：

```bash
openssl rand -hex 48
openssl rand -hex 32
openssl rand -hex 32
openssl rand -hex 32
openssl rand -hex 32
```

使用不同的输出填写 `JWT_SECRET`、MySQL 应用密码、MySQL root 密码、Redis 密码和 MinIO 密码。十六进制字符串是 URL-safe 的，因此本方案中：

- `MYSQL_PASSWORD` 与 `MYSQL_PASSWORD_URLENCODED` 填同一个 MySQL 十六进制密码。
- `REDIS_PASSWORD` 与 `REDIS_PASSWORD_URLENCODED` 填同一个 Redis 十六进制密码。

编辑持久环境文件：

```bash
nano "$ENV_FILE"
```

至少确认：

```dotenv
GATEWAY_BIND_IP=192.168.56.10
HTTP_PORT=80
DEMO_MODE=false
SYNTHETIC_SEED_ON_START=true
AGENT_POLICY=heuristic
```

`DEMO_MODE=false` 会关闭演示重置接口并禁止应用自动建表；结构只由 Alembic migration 管理。`SYNTHETIC_SEED_ON_START=true` 会在实验表为空时，以非破坏方式初始化明确标注为 synthetic 的演示账号和场景；重复启动不会删除或覆盖已有调查、记忆和用户。首版部署使用 `heuristic`，不依赖外部 LLM Key。最后检查文件权限和占位符：

```bash
stat -c '%a %n' "$ENV_FILE"
grep -n 'CHANGE_ME' "$ENV_FILE"
```

预期权限为 `600`，`grep` 没有输出。不要在工单、截图或终端录屏中展示 `.env` 内容。

### 9.8 部署前校验 Compose 和 Nginx

```bash
cd /opt/experimentops/current/deploy/single-vm
docker compose --env-file "$ENV_FILE" -f compose.yml config --quiet
docker compose --env-file "$ENV_FILE" -f compose.yml config --services
docker compose --env-file "$ENV_FILE" -f compose.yml run --rm --no-deps gateway nginx -t
```

服务列表应包含：

```text
gateway runtime-api migrate worker mysql redis minio minio-init qdrant
```

`nginx -t` 必须报告配置语法成功。任何变量缺失、端口格式错误或 Nginx 配置错误都应在启动前修复。

### 9.9 构建镜像并启动完整服务栈

执行部署脚本：

```bash
cd /opt/experimentops/current/deploy/single-vm
bash scripts/deploy.sh
```

脚本会依次完成：

1. 检查 Docker 与 Compose。
2. 拒绝仍包含 `CHANGE_ME` 的配置。
3. 校验 Compose 配置。
4. 构建 API、Worker 和 migration 共用的应用镜像。
5. 启动 MySQL、Redis、MinIO、Qdrant。
6. 等待 MySQL 健康并运行 Alembic migration。
7. migration 成功后启动 API、Worker，最后启动 Nginx。

首次构建需要下载 Python/PyTorch 依赖和基础镜像，耗时会明显长于后续构建。不要因为终端暂时没有新输出就重复执行部署命令。

部署后查看状态：

```bash
docker compose --env-file "$ENV_FILE" -f compose.yml ps -a
docker compose --env-file "$ENV_FILE" -f compose.yml logs --tail=100 migrate
docker compose --env-file "$ENV_FILE" -f compose.yml logs --tail=100 runtime-api worker gateway
```

预期：

- `migrate` 状态为 `Exited (0)`。
- `mysql`、`redis`、`runtime-api`、`gateway` 为 healthy。
- `worker` 持续运行并连接 Redis。
- 日志中没有循环重启、数据库认证失败或 Alembic 异常。

### 9.10 在 VM 内执行基础验收

```bash
cd /opt/experimentops/current/deploy/single-vm
bash scripts/check.sh
```

脚本自动从 `/etc/experimentops/single-vm.env` 读取入口 IP 和端口，并检查：

- `/healthz` 返回 `status=ok`。
- `/readyz` 返回 `status=ready`，数据库和队列均 ready。
- migration 容器退出码为 0。
- MySQL、Redis、MinIO、Qdrant 没有发布到 VM 网卡。

如需临时覆盖入口：

```bash
BASE_URL=http://192.168.56.10 bash scripts/check.sh
```

再确认实际监听面：

```bash
ss -lnt
docker compose --env-file "$ENV_FILE" -f compose.yml port gateway 8080
docker compose --env-file "$ENV_FILE" -f compose.yml port mysql 3306
docker compose --env-file "$ENV_FILE" -f compose.yml port redis 6379
```

只应看到 Nginx 映射到 `192.168.56.10:80`；MySQL 和 Redis 的 `port` 查询不应返回宿主端口。

### 9.11 配置 Windows 名称解析并执行宿主机验收

以管理员权限编辑：

```text
C:\Windows\System32\drivers\etc\hosts
```

增加：

```text
192.168.56.10 experimentops.local
```

在仓库根目录运行自动检查：

```powershell
Set-Location D:\py\research-copilot
Resolve-DnsName experimentops.local
powershell -ExecutionPolicy Bypass -File .\deploy\single-vm\host-check.ps1
```

脚本要求：

- VM 的 22 和 80 可访问。
- 3306、6379、9000、6333 不可从宿主机直连。
- Nginx 后的 liveness、readiness、MySQL 和 Redis 检查成功。

若未配置 hosts，可直接指定 IP：

```powershell
powershell -ExecutionPolicy Bypass -File .\deploy\single-vm\host-check.ps1 `
  -VmAddress 192.168.56.10 `
  -BaseUrl http://192.168.56.10
```

随后打开 `http://experimentops.local/`，页面必须来自 Nginx，浏览器不应访问 `:8001`。

### 9.12 完成登录、Agent、审批和恢复验证闭环

该部署使用合成数据，三个账号密码均为 `demo123`：

| 账号 | 验收职责 |
| --- | --- |
| `operator@demo.local` | 能读取实验和告警，不能创建调查或审批 |
| `analyst@demo.local` | 能创建调查，不能批准高风险动作 |
| `approver@demo.local` | 能审批，但 `DEMO_MODE=false` 时不能调用 Demo reset |

按以下顺序进行 UI 验收：

1. 使用 analyst 登录，确认能看到 6 个 synthetic 场景。
2. 对 Android 发布回归场景启动调查。
3. 观察 Trace 中的计划、工具调用、Observation、证据、预算和置信度。
4. 确认调查进入 `awaiting_approval`，动作尚未执行。
5. 使用 analyst 尝试审批，预期 403。
6. 切换 approver，批准 `rollback_release` 合成动作。
7. 确认产生独立执行记录，调查进入验证并最终 `completed`。
8. 确认 `action_executed=true`、`recovery_verified=true`。

也可用 Windows PowerShell 做可重复 API 验收。Android 合成场景固定告警 ID 为 `alert_scenario_test_3002`：

```powershell
$base = "http://experimentops.local"
$analyst = Invoke-RestMethod -Method Post -Uri "$base/api/v1/auth/login" `
  -ContentType "application/json" `
  -Body '{"email":"analyst@demo.local","password":"demo123"}'
$analystHeaders = @{
  Authorization = "Bearer $($analyst.access_token)"
  "Idempotency-Key" = "vm-acceptance-android-001"
}
$investigation = Invoke-RestMethod -Method Post `
  -Uri "$base/api/v1/alerts/alert_scenario_test_3002/investigations" `
  -Headers $analystHeaders
$investigation.id
```

轮询详情，直到进入 `awaiting_approval`：

```powershell
$readHeaders = @{ Authorization = "Bearer $($analyst.access_token)" }
do {
  Start-Sleep -Seconds 2
  $detail = Invoke-RestMethod `
    -Uri "$base/api/v1/investigations/$($investigation.id)" `
    -Headers $readHeaders
  $detail.status
} while ($detail.status -in @("pending", "running"))
if ($detail.status -ne "awaiting_approval") { throw "Investigation did not request approval" }
```

用 approver 批准并等待恢复验证完成：

```powershell
$approver = Invoke-RestMethod -Method Post -Uri "$base/api/v1/auth/login" `
  -ContentType "application/json" `
  -Body '{"email":"approver@demo.local","password":"demo123"}'
$approvalHeaders = @{
  Authorization = "Bearer $($approver.access_token)"
  "Idempotency-Key" = "vm-acceptance-approval-001"
}
$decision = @{
  decision = "approved"
  comment = "single VM acceptance test"
  expected_version = $detail.version
} | ConvertTo-Json
Invoke-RestMethod -Method Post `
  -Uri "$base/api/v1/approvals/$($detail.approval.id)/decision" `
  -Headers $approvalHeaders -ContentType "application/json" -Body $decision

do {
  Start-Sleep -Seconds 2
  $final = Invoke-RestMethod `
    -Uri "$base/api/v1/investigations/$($investigation.id)" `
    -Headers @{ Authorization = "Bearer $($approver.access_token)" }
  $final.status
} while ($final.status -in @("pending", "running", "verifying"))
if ($final.status -ne "completed" -or -not $final.action_executed -or -not $final.recovery_verified) {
  throw "Approval and recovery verification did not complete"
}
$final | Select-Object id,status,root_cause,action_executed,recovery_verified
```

### 9.13 验收 SSE 及断线续传

先使用已有 Bearer Token 和调查 ID 读取事件：

```powershell
curl.exe -N "$base/api/v1/investigations/$($investigation.id)/events" `
  -H "Authorization: Bearer $($analyst.access_token)" `
  -H "Last-Event-ID: 0"
```

记录最后一个 `id:`，断开后把 `Last-Event-ID` 改为该值重新请求。预期只返回该 ID 之后的事件，事件顺序递增；Nginx 不应把所有事件缓冲到连接结束才一次性返回。

### 9.14 执行重启、幂等和恢复演练

在 VM 中重启无状态应用容器：

```bash
cd /opt/experimentops/current/deploy/single-vm
docker compose --env-file "$ENV_FILE" -f compose.yml restart runtime-api worker gateway
bash scripts/check.sh
```

重新读取刚才的调查，步骤数、审批数和动作执行数不能因为容器重启而增加。再次用相同 `Idempotency-Key` 创建调查，应返回同一个调查资源，而不是创建副本。

不要使用 `docker compose down -v` 做普通重启；`-v` 会删除持久化数据卷。

### 9.15 创建并核验 MySQL 备份

```bash
cd /opt/experimentops/current/deploy/single-vm
bash scripts/backup-mysql.sh
ls -lh /var/backups/experimentops/
sha256sum /var/backups/experimentops/*.sql.gz
gzip -t /var/backups/experimentops/*.sql.gz
```

预期生成权限受限且能通过 `gzip -t` 的压缩 SQL 文件。再使用 `scp` 把备份和校验值复制到宿主机独立备份目录；不要提交到 Git。

### 9.16 保存部署证据

部署完成后记录：

- 发布 commit 与包 SHA-256。
- VM 操作系统、IP、CPU、内存和磁盘配置。
- `docker compose ps -a` 输出。
- migration 成功日志。
- VM `check.sh` 和宿主机 `host-check.ps1` 结果。
- 一次完整调查 ID、审批 ID、最终根因和恢复验证结果。
- 备份文件名与校验值。

到此才能把该版本标记为“单 VM 部署成功”。只看到首页或 `/healthz` 成功，不等于完整部署验收通过。

## 10. 更新与回滚顺序

发布新版本时重复 9.1–9.8，解压到新的 `releases/<commit>` 目录。先备份数据库，新 release 自动复用 `/etc/experimentops/single-vm.env`，再构建镜像并运行 migration。验证成功后更新 `current` 软链接并启动新版本。

代码回滚可以把 `current` 指回上一个 release；数据库回滚不能简单依赖代码切换。若新版本执行了不可逆 migration，应使用经过验证的数据库备份或编写向下兼容迁移。任何时候都不要通过删除 named volume 达到“回滚”目的。

常用停止命令：

```bash
docker compose --env-file "$ENV_FILE" -f compose.yml stop
```

仅在明确保留 volumes 的情况下使用：

```bash
docker compose --env-file "$ENV_FILE" -f compose.yml down
```

## 11. 最终验收清单

- [ ] 发布包对应已提交、测试通过的 commit，SHA-256 校验成功。
- [ ] VM 使用 NAT + Host-only 双网卡，宿主机能访问 22/80。
- [ ] `/etc/experimentops/single-vm.env` 权限为 0600，不含 `CHANGE_ME`，未进入发布包和 Git。
- [ ] `migrate` 使用 MySQL 并以状态码 0 退出。
- [ ] API 和 Worker 使用 MySQL/Redis，不使用 SQLite 或内存队列降级。
- [ ] `/healthz` 返回 200，`/readyz` 同时确认数据库和 Redis。
- [ ] 宿主机不能直连 3306、6379、9000、6333。
- [ ] analyst 不能审批，approver 批准后才产生合成动作执行记录。
- [ ] Android 调查完成且 `action_executed`、`recovery_verified` 为 true。
- [ ] SSE 经 Nginx 后有序返回，并支持 `Last-Event-ID` 续传。
- [ ] 重启 API/Worker 不产生重复步骤、审批或动作。
- [ ] MySQL 备份可以通过压缩包和校验和检查。
- [ ] 已保存 commit、日志、调查 ID、检查结果和备份校验值。
