# ExperimentOps 单宿主机 + 单 Linux VM 部署方案

本文是可执行 Runbook：Windows 宿主机负责版本冻结、打包和最终访问；隔离 Linux VM 运行 Nginx、FastAPI、Celery、MySQL、Redis、MinIO 和 Qdrant。所有命令都以仓库当前的 `deploy/single-vm/compose.yml` 为准。

强制顺序：

```text
打包 -> 配置密钥 -> 启动中间件 -> migration
-> Runbook indexer -> 校验 alias -> API/Worker/Nginx
-> readiness -> 宿主机访问 -> LLM 调查闭环
```

不能用 `/healthz`、容器 running 或旧 benchmark 代替完整验收。Step 13 只提供并校验部署契约；真实 Qdrant、真实 DeepSeek 和外部故障语义在后续独立验收步骤执行。

## 1. 方案边界

适用场景：单人或小团队演示、面试交付、隔离内网实验、低并发预生产验证。不适用于多节点高可用、跨可用区灾备、企业 SSO、托管 Secret Manager 或大规模遥测。

安全边界：

- 只有 Nginx gateway 映射到宿主机；
- MySQL、Redis、MinIO、Qdrant 只连接内部 `backend` 网络；
- Worker 不连接 `edge` 网络；
- API/Worker 可通过独立 `egress` 网络访问 LLM；
- 密钥位于 `/etc/experimentops/single-vm.env`，权限 600；
- 模型缓存位于 `/opt/experimentops/shared/models`，不随 release 删除；
- Compose volumes 保存数据库和对象/向量数据。

## 2. 拓扑

```text
Windows host browser/curl
       |
       | 192.168.56.10:80
       v
Linux VM: Nginx (edge + backend)
       |
       +-- FastAPI (edge + backend + egress)
              |
              +-- MySQL (backend)
              +-- Redis <-> Celery Worker (backend + egress)
              +-- MinIO (backend)
              +-- Qdrant (backend)
              +-- DeepSeek API (egress)
```

`deploy/single-vm/nginx.conf` 只代理应用流量，隐藏 `/metrics`，并为 SSE 关闭 buffering/cache。

## 3. 示例网络规划

本文使用：

| 项目 | 示例值 |
|---|---|
| Windows host-only adapter | `192.168.56.1/24` |
| Linux VM | `192.168.56.10/24` |
| Gateway | `192.168.56.10:80` |
| 名称 | `experimentops.local` |

VM 可以再配置 NAT 网卡用于下载镜像、模型和访问 LLM。Host-only 网卡只承载宿主访问。不要把 Docker backend bridge 直接桥接到宿主网络。

## 4. 资源与软件

最低建议：4 vCPU、16 GB RAM、40 GB磁盘。首次 BGE-M3 下载与 CPU embedding 会占用额外时间和内存。

宿主机需要：PowerShell 7、Git、OpenSSH client、`tar`、`Get-FileHash`。Linux VM需要 Ubuntu 22.04/24.04、Docker Engine、Compose plugin、curl、tar、sha256sum、jq、openssl。

宿主检查：

```powershell
git --version
ssh -V
tar --version
Get-Command scp
```

VM 检查：

```bash
uname -a
free -h
df -h
docker version
docker compose version
curl -I https://api.deepseek.com
```

## 5. 目录、数据与密钥

建议目录：

```text
/opt/experimentops/releases/<commit>/   不可变发布目录
/opt/experimentops/current              指向当前 release 的软链接
/opt/experimentops/shared/models        模型缓存
/etc/experimentops/single-vm.env        持久密钥配置
/var/backups/experimentops              备份与恢复证据
/var/log/experimentops-deploy           部署证据（不得含密钥）
```

Compose volumes：`mysql_data`、`redis_data`、`minio_data`、`qdrant_data`。发布和回滚不得执行 `docker compose down -v`。

## 6. 环境变量含义

LLM-first 关键值：

| 变量 | 值/说明 |
|---|---|
| `DEMO_MODE` | `false`，启用生产形态队列与持久依赖 |
| `SYNTHETIC_SEED_ON_START` | 隔离验收可 `true`；真实环境设 `false` |
| `AGENT_POLICY` | `llm` |
| `LLM_REQUIRED` | `true` |
| `LLM_API_KEY` | 真实 secret |
| `RUNBOOK_REQUIRED` | `true` |
| `RUNBOOK_ALIAS` | `experimentops_runbooks` |
| `QDRANT_URL` | Compose 内固定 `http://qdrant:6333` |
| `MODEL_DIR` | `/opt/experimentops/shared/models` |

MySQL 和 Redis URL 中的密码需要 URL encode。可在本地执行：

```bash
python3 -c 'import urllib.parse,getpass; print(urllib.parse.quote(getpass.getpass(), safe=""))'
```

命令只输出编码结果，不应写入 shell history；更严格环境用临时交互会话或 Secret Manager。

## 7. 服务与故障边界

- Nginx 不健康：宿主不可访问，但内部 API可诊断；
- API 不健康：gateway 因 `depends_on` 不应接受流量；
- Worker 不健康：调查停在 pending/重试，API liveness 仍可能正常；
- MySQL 不健康：readiness 失败，不能创建可靠调查；
- Redis 不健康：非 Demo readiness 失败；
- Qdrant/alias 不健康：Runbook readiness 失败；
- LLM 不健康：`LLM_REQUIRED=true` 时 readiness 失败；运行中耗尽重试则 `needs_human`；
- MinIO 不健康：检查制品边界，不能假设业务数据完整。

不要通过切换 `AGENT_POLICY=heuristic` 掩盖模型故障。

## 8. 部署文件

| 文件 | 用途 |
|---|---|
| `deploy/single-vm/compose.yml` | 隔离网络、服务、健康检查和 volume |
| `deploy/single-vm/env.example` | 生产形态配置模板 |
| `deploy/single-vm/nginx.conf` | Gateway、SSE 和 metrics 边界 |
| `deploy/single-vm/scripts/deploy.sh` | 按本 Runbook 顺序执行的自动化脚本 |
| `deploy/single-vm/scripts/check.sh` | VM 内 liveness/readiness/端口检查 |
| `deploy/single-vm/host-check.ps1` | Windows 宿主访问与端口隔离检查 |
| `deploy/single-vm/scripts/backup-mysql.sh` | MySQL 一致性压缩备份 |

以下章节先给手工命令。手工跑通后，后续同构部署可使用 `scripts/deploy.sh`。

## 9. 从打包到部署成功的实施顺序

### 9.1 在宿主机冻结并验证发布版本

在 Windows PowerShell：

```powershell
Set-Location D:\python-projects\research-copilot
git status --short
git branch --show-current
git rev-parse HEAD
git log -1 --oneline
```

必须明确哪些未跟踪/修改文件不属于发布。不要把 `.env`、虚拟环境、编辑器目录或本地凭据打入包。

运行仓库验收：

```powershell
Set-Location D:\python-projects\research-copilot\backend
..\.demo-venv\Scripts\python.exe -m pytest -q
..\.demo-venv\Scripts\python.exe -m compileall app
Set-Location ..
git diff --check
```

实际解释器路径以项目环境为准。提交必须干净且已通过当前步骤要求的测试。

### 9.2 打包并生成校验值

生成不含 `.git` 和本地目录的版本包：

```powershell
Set-Location D:\python-projects\research-copilot
$ReleaseCommit = git rev-parse HEAD
$ArtifactDir = 'D:\release-artifacts\experimentops'
New-Item -ItemType Directory -Force -Path $ArtifactDir | Out-Null
$Archive = Join-Path $ArtifactDir "experimentops-$ReleaseCommit.tar"
git archive --format=tar --prefix="experimentops-$ReleaseCommit/" -o $Archive $ReleaseCommit
Get-FileHash -Algorithm SHA256 $Archive | Format-List
Get-FileHash -Algorithm SHA256 $Archive | ForEach-Object {
  "$($_.Hash.ToLower())  $(Split-Path -Leaf $Archive)"
} | Set-Content -Encoding ascii "$Archive.sha256"
```

检查包内容：

```powershell
tar -tf $Archive | Select-Object -First 30
tar -tf $Archive | Select-String '\.env$|\.venv|\.git|\.obsidian'
```

第二条命令应无输出。

### 9.3 创建并配置 Linux VM

创建 Ubuntu VM，并配置一块 NAT 网卡和一块 host-only 网卡。VM 内确认接口名：

```bash
ip -brief address
ip route
```

Netplan 示例（接口名需按实际修改）：

```bash
sudo tee /etc/netplan/60-experimentops.yaml >/dev/null <<'YAML'
network:
  version: 2
  ethernets:
    enp0s3:
      dhcp4: true
    enp0s8:
      addresses: [192.168.56.10/24]
YAML
sudo chmod 600 /etc/netplan/60-experimentops.yaml
sudo netplan try
ip -brief address
```

`netplan try` 会提供自动回退窗口；确认 SSH 不会断开后再接受。

### 9.4 配置 VM 防火墙

只允许宿主网段访问 SSH 和 HTTP：

```bash
sudo ufw default deny incoming
sudo ufw default allow outgoing
sudo ufw allow from 192.168.56.0/24 to any port 22 proto tcp
sudo ufw allow from 192.168.56.0/24 to any port 80 proto tcp
sudo ufw enable
sudo ufw status verbose
```

不要开放 3306、6379、9000、9001、6333 或 6334。

### 9.5 传输并校验发布包

Windows PowerShell：

```powershell
scp $Archive "$Archive.sha256" ops@192.168.56.10:/tmp/
```

VM 内：

```bash
cd /tmp
sha256sum -c experimentops-*.tar.sha256
release_commit="$(basename experimentops-*.tar .tar | sed 's/^experimentops-//')"
sudo mkdir -p "/opt/experimentops/releases/$release_commit"
sudo tar -xf "experimentops-$release_commit.tar" \
  -C "/opt/experimentops/releases/$release_commit" --strip-components=1
sudo chown -R root:root "/opt/experimentops/releases/$release_commit"
sudo ln -sfn "/opt/experimentops/releases/$release_commit" /opt/experimentops/current
readlink -f /opt/experimentops/current
```

保留 tar 与 sha256 到发布证据目录或制品库，确认后再清理 `/tmp`。

### 9.6 安装 Docker Engine 与 Compose plugin

Ubuntu 使用 Docker 官方 apt 仓库：

```bash
sudo apt-get update
sudo apt-get install -y ca-certificates curl gnupg
sudo install -m 0755 -d /etc/apt/keyrings
curl -fsSL https://download.docker.com/linux/ubuntu/gpg \
  | sudo gpg --dearmor -o /etc/apt/keyrings/docker.gpg
sudo chmod a+r /etc/apt/keyrings/docker.gpg
. /etc/os-release
echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.gpg] https://download.docker.com/linux/ubuntu $VERSION_CODENAME stable" \
  | sudo tee /etc/apt/sources.list.d/docker.list >/dev/null
sudo apt-get update
sudo apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
sudo systemctl enable --now docker
sudo usermod -aG docker "$USER"
```

注销并重新登录，再验证：

```bash
docker version
docker compose version
docker run --rm hello-world
```

### 9.7 配置生产密钥和 LLM-first 环境

```bash
sudo install -d -m 0750 -o root -g docker /etc/experimentops
sudo install -d -m 0755 /opt/experimentops/shared/models
sudo cp /opt/experimentops/current/deploy/single-vm/env.example \
  /etc/experimentops/single-vm.env
sudo chmod 600 /etc/experimentops/single-vm.env
sudoedit /etc/experimentops/single-vm.env
```

必须修改并核对：

```dotenv
GATEWAY_BIND_IP=192.168.56.10
HTTP_PORT=80
DEMO_MODE=false
SYNTHETIC_SEED_ON_START=true
AGENT_POLICY=llm
LLM_REQUIRED=true
JWT_SECRET=<至少32字符随机值>

MYSQL_PASSWORD=<随机值>
MYSQL_PASSWORD_URLENCODED=<同一密码的URL编码值>
MYSQL_ROOT_PASSWORD=<随机值>
REDIS_PASSWORD=<随机值>
REDIS_PASSWORD_URLENCODED=<同一密码的URL编码值>
MINIO_ROOT_USER=<随机非默认用户名>
MINIO_ROOT_PASSWORD=<随机值>

RUNBOOK_REQUIRED=true
RUNBOOK_ALIAS=experimentops_runbooks
RUNBOOK_DENSE_MODEL=BAAI/bge-m3
RUNBOOK_DENSE_DIMENSION=1024
LLM_PROVIDER=deepseek
LLM_MODEL=deepseek-chat
LLM_API_BASE=https://api.deepseek.com
LLM_API_KEY=<真实DeepSeek密钥>
MODEL_DIR=/opt/experimentops/shared/models
```

检查占位符、权限和关键开关：

```bash
sudo grep -n 'CHANGE_ME' /etc/experimentops/single-vm.env && exit 1 || true
sudo stat -c '%a %U %G %n' /etc/experimentops/single-vm.env
sudo awk -F= '/^(DEMO_MODE|AGENT_POLICY|LLM_REQUIRED|RUNBOOK_REQUIRED|RUNBOOK_ALIAS|MODEL_DIR)=/{print}' \
  /etc/experimentops/single-vm.env
```

不要输出 `LLM_API_KEY` 或密码。

### 9.8 校验 Compose 和 Nginx，构建镜像

为后续命令定义固定变量：

```bash
cd /opt/experimentops/current
export ENV_FILE=/etc/experimentops/single-vm.env
export COMPOSE_FILE=/opt/experimentops/current/deploy/single-vm/compose.yml
docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE" config --quiet
docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE" \
  run --rm --no-deps gateway nginx -t
docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE" \
  build runtime-api worker migrate
```

确认最终配置只发布 gateway：

```bash
docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE" config \
  | sed -n '/ports:/,/^[^ ]/p'
```

不要把完整渲染配置复制到工单，因为其中可能包含 secrets。

### 9.9 只启动中间件

```bash
docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE" \
  up -d mysql redis minio minio-init qdrant
docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE" ps
```

等待 MySQL、Redis 和 Qdrant：

```bash
until docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE" ps mysql | grep -q healthy; do sleep 2; done
until docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE" ps redis | grep -q healthy; do sleep 2; done
until docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE" \
  run --rm --no-deps runtime-api python -c \
  "import urllib.request; urllib.request.urlopen('http://qdrant:6333/readyz', timeout=2)"; do sleep 2; done
```

此时不要启动 API、Worker 或 gateway。

### 9.10 执行数据库 migration

```bash
docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE" run --rm migrate
docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE" ps -a migrate
docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE" logs migrate
```

`migrate` 必须退出 0。失败时先修复 `DATABASE_URL`、MySQL 密码或 migration，不要绕过 migration 启动 API。

### 9.11 离线构建 Runbook 索引

```bash
sudo install -d -m 0750 -o "$USER" -g "$USER" /var/log/experimentops-deploy
docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE" \
  run --rm --no-deps runtime-api \
  python -m app.commands.index_runbooks \
  --source /app/runbooks \
  --qdrant-url http://qdrant:6333 \
  --alias experimentops_runbooks \
  | tee /var/log/experimentops-deploy/runbook-index.json
```

预期输出是单行 JSON，包含 `changed`、`collection_name`、`manifest_hash`、`document_count` 和 `chunk_count`。首次运行可能下载 BGE-M3。磁盘或下载失败不会切换当前 alias。

再次运行相同命令应幂等；`changed=false` 表示当前 alias 已指向相同 manifest，不是错误。

### 9.12 独立校验 Runbook alias

不要只相信 indexer 的退出码。先把 alias 当 collection 查询：

```bash
docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE" \
  run --rm --no-deps runtime-api python -c \
  "import json,urllib.request; u='http://qdrant:6333/collections/experimentops_runbooks'; print(json.dumps(json.load(urllib.request.urlopen(u)), indent=2))" \
  | tee /var/log/experimentops-deploy/runbook-alias-collection.json
```

再列出 alias 映射：

```bash
docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE" \
  run --rm --no-deps runtime-api python -c \
  "import json,urllib.request; print(json.dumps(json.load(urllib.request.urlopen('http://qdrant:6333/aliases')), indent=2))" \
  | tee /var/log/experimentops-deploy/runbook-aliases.json
grep -q 'experimentops_runbooks' /var/log/experimentops-deploy/runbook-aliases.json
```

只有两个命令都成功，才进入下一步。alias 缺失时重新检查 indexer 日志，不要创建同名空 collection。

### 9.13 启动 API、Worker 和 Nginx

```bash
docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE" \
  up -d runtime-api worker gateway
docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE" ps
docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE" \
  logs --tail=200 runtime-api worker gateway
```

等 gateway healthy：

```bash
until docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE" ps gateway | grep -q healthy; do
  docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE" ps
  sleep 3
done
```

若等待失败，先看 runtime readiness 和模型连接，不要放宽 healthcheck。

### 9.14 执行 readiness 验收

VM 内通过 gateway 检查：

```bash
curl -fsS http://127.0.0.1/healthz
curl -fsS http://127.0.0.1/readyz \
  | tee /var/log/experimentops-deploy/readyz.json
grep -q '"status":"ready"' /var/log/experimentops-deploy/readyz.json
```

运行仓库检查脚本：

```bash
cd /opt/experimentops/current/deploy/single-vm
sudo -u "$USER" env ENV_FILE=/etc/experimentops/single-vm.env \
  BASE_URL=http://127.0.0.1 ./scripts/check.sh
```

确认中间件没有发布端口：

```bash
docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE" port mysql 3306 || true
docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE" port redis 6379 || true
docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE" port minio 9000 || true
docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE" port qdrant 6333 || true
ss -lntp | grep -E ':80\b|:3306\b|:6379\b|:9000\b|:6333\b'
```

只应看到绑定到配置地址的 80 端口。

### 9.15 从宿主机访问

Windows 以管理员身份编辑 hosts：

```powershell
Add-Content -Path C:\Windows\System32\drivers\etc\hosts \
  -Value "`n192.168.56.10 experimentops.local"
ipconfig /flushdns
Resolve-DnsName experimentops.local
```

执行宿主检查：

```powershell
Set-Location D:\python-projects\research-copilot\deploy\single-vm
.\host-check.ps1 -BaseUrl http://experimentops.local -VmAddress 192.168.56.10
```

手工确认：

```powershell
Invoke-RestMethod http://experimentops.local/healthz
Invoke-RestMethod http://experimentops.local/readyz
Test-NetConnection 192.168.56.10 -Port 80
@(3306, 6379, 9000, 6333) | ForEach-Object {
  Test-NetConnection 192.168.56.10 -Port $_ -InformationLevel Quiet
}
```

最后四个结果必须都是 `False`。

### 9.16 验收 LLM 调查闭环

在 VM 内用 Bash，避免 PowerShell JSON 转义差异：

```bash
BASE_URL=http://127.0.0.1
TOKEN=$(curl -fsS -X POST "$BASE_URL/api/v1/auth/login" \
  -H 'Content-Type: application/json' \
  -d '{"email":"analyst@demo.local","password":"demo123"}' \
  | python3 -c 'import json,sys; print(json.load(sys.stdin)["access_token"])')
ALERT_ID=$(curl -fsS "$BASE_URL/api/v1/alerts" \
  -H "Authorization: Bearer $TOKEN" \
  | python3 -c 'import json,sys; print(json.load(sys.stdin)[0]["id"])')
INVESTIGATION=$(curl -fsS -X POST \
  "$BASE_URL/api/v1/alerts/$ALERT_ID/investigations" \
  -H "Authorization: Bearer $TOKEN" \
  -H "Idempotency-Key: vm-llm-smoke-$(date +%s)")
INVESTIGATION_ID=$(printf '%s' "$INVESTIGATION" \
  | python3 -c 'import json,sys; print(json.load(sys.stdin)["id"])')
printf 'investigation=%s\n' "$INVESTIGATION_ID"
```

轮询终态并保存详情：

```bash
for attempt in $(seq 1 120); do
  curl -fsS "$BASE_URL/api/v1/investigations/$INVESTIGATION_ID" \
    -H "Authorization: Bearer $TOKEN" \
    > /var/log/experimentops-deploy/investigation.json
  STATUS=$(python3 -c 'import json; print(json.load(open("/var/log/experimentops-deploy/investigation.json"))["status"])')
  case "$STATUS" in awaiting_approval|needs_human|completed|failed) break;; esac
  sleep 2
done
python3 -m json.tool /var/log/experimentops-deploy/investigation.json
```

验收断言：

```bash
python3 - <<'PY'
import json
p = json.load(open('/var/log/experimentops-deploy/investigation.json'))
assert p['policy'] == 'llm'
assert p['policy_used'] == 'llm'
assert p['degraded'] is False
assert p['status'] in {'completed', 'awaiting_approval', 'needs_human'}
assert p['model_decisions'], 'missing model_decisions'
assert p['steps'], 'missing governed tool steps'
assert p['evidence'], 'missing evidence'
assert p['hypotheses'], 'missing hypotheses'
print('LLM investigation audit fields passed')
PY
```

`needs_human` 可以是合法安全终点，但必须有 `needs_human_reason` 和模型错误/证据轨迹。`policy_used=heuristic`、silent fallback、无证据根因或模型直接执行动作都不合格。

若状态为 `awaiting_approval`，提取 approval 和 version：

```bash
APPROVAL_ID=$(python3 -c 'import json; print(json.load(open("/var/log/experimentops-deploy/investigation.json"))["approval"]["id"])')
VERSION=$(python3 -c 'import json; print(json.load(open("/var/log/experimentops-deploy/investigation.json"))["version"])')
APPROVER_TOKEN=$(curl -fsS -X POST "$BASE_URL/api/v1/auth/login" \
  -H 'Content-Type: application/json' \
  -d '{"email":"approver@demo.local","password":"demo123"}' \
  | python3 -c 'import json,sys; print(json.load(sys.stdin)["access_token"])')
curl -fsS -X POST "$BASE_URL/api/v1/approvals/$APPROVAL_ID/decision" \
  -H "Authorization: Bearer $APPROVER_TOKEN" \
  -H 'Content-Type: application/json' \
  -H 'Idempotency-Key: vm-approval-smoke-001' \
  -d "{\"decision\":\"approved\",\"comment\":\"VM acceptance\",\"expected_version\":$VERSION}" \
  | tee /var/log/experimentops-deploy/approval-result.json
```

确认 `action_executed` 和 `recovery_verified` 是分别记录的布尔值；真实生产动作接入前，不把演示执行器等同于组织变更系统。

### 9.17 验收 SSE 断线续传

首次连接并记住最后一个 `id:`：

```bash
timeout 20 curl -N "$BASE_URL/api/v1/investigations/$INVESTIGATION_ID/events" \
  -H "Authorization: Bearer $TOKEN" \
  | tee /var/log/experimentops-deploy/sse-first.txt || true
LAST_EVENT_ID=$(awk '/^id: /{id=$2} END{print id}' /var/log/experimentops-deploy/sse-first.txt)
printf 'last_event_id=%s\n' "$LAST_EVENT_ID"
```

续传：

```bash
curl -N "$BASE_URL/api/v1/investigations/$INVESTIGATION_ID/events" \
  -H "Authorization: Bearer $TOKEN" \
  -H "Last-Event-ID: $LAST_EVENT_ID" \
  | tee /var/log/experimentops-deploy/sse-resume.txt
```

续传事件 ID必须大于 `$LAST_EVENT_ID`，且响应不应被 Nginx 批量缓冲。

### 9.18 执行重启、幂等和恢复演练

重启 API 和 Worker，不重启中间件：

```bash
docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE" restart runtime-api worker
curl -fsS http://127.0.0.1/readyz
```

用相同调查幂等键重复 POST，应返回同一业务调查而不是创建副本。重启后旧 investigation ID和 SSE 事件仍应可读取。

检查 volume 未被重建：

```bash
docker volume ls | grep experimentops-single-vm
docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE" ps
```

### 9.19 创建并核验 MySQL 备份

仓库脚本默认写入 `/var/backups/experimentops`：

```bash
cd /opt/experimentops/current/deploy/single-vm
sudo install -d -m 0750 /var/backups/experimentops
sudo env ENV_FILE=/etc/experimentops/single-vm.env \
  ./scripts/backup-mysql.sh
sudo ls -lh /var/backups/experimentops
sudo gzip -t /var/backups/experimentops/*.sql.gz
```

复制最新备份到隔离恢复环境，执行恢复并查询关键表。`gzip -t` 只验证压缩包，不验证数据库逻辑可恢复。

### 9.20 保存部署证据

保存但不要泄露 secrets：

```bash
cd /var/log/experimentops-deploy
sha256sum runbook-index.json runbook-aliases.json readyz.json investigation.json \
  > evidence.sha256
tar -czf "experimentops-deploy-evidence-$(date +%F-%H%M%S).tar.gz" \
  runbook-index.json runbook-alias-collection.json runbook-aliases.json \
  readyz.json investigation.json sse-first.txt sse-resume.txt evidence.sha256
```

另行记录 release commit、镜像 IDs、migration 结果、Runbook manifest hash、验收时间和操作人。检查 JSON/日志中没有 token、API key 或密码后再归档。

## 10. 使用自动化部署脚本

手工路径成功后，可执行：

```bash
cd /opt/experimentops/current/deploy/single-vm
ENV_FILE=/etc/experimentops/single-vm.env ./scripts/deploy.sh
ENV_FILE=/etc/experimentops/single-vm.env BASE_URL=http://127.0.0.1 ./scripts/check.sh
```

`deploy.sh` 会按顺序校验配置/Nginx、构建镜像、启动中间件、运行 migration、构建 Runbook、校验 alias、启动 API/Worker/gateway。它不会替代宿主检查、真实 LLM 调查、审批、SSE 或备份验收。

## 11. 更新与回滚

### 11.1 更新

1. 在宿主对新 commit 测试、打包和校验；
2. 传入新的 `/opt/experimentops/releases/<commit>`；
3. 备份 MySQL并记录当前 Runbook manifest；
4. 临时把 `/opt/experimentops/current` 指向新 release；
5. 依次 build、migration、indexer、alias 校验、应用启动和 readiness；
6. 执行宿主访问和 LLM 闭环。

命令骨架：

```bash
sudo ln -sfn "/opt/experimentops/releases/$NEW_COMMIT" /opt/experimentops/current
cd /opt/experimentops/current/deploy/single-vm
ENV_FILE=/etc/experimentops/single-vm.env ./scripts/deploy.sh
ENV_FILE=/etc/experimentops/single-vm.env BASE_URL=http://127.0.0.1 ./scripts/check.sh
```

### 11.2 回滚

先判断数据库 migration 是否向后兼容。若兼容：

```bash
sudo ln -sfn "/opt/experimentops/releases/$OLD_COMMIT" /opt/experimentops/current
cd /opt/experimentops/current/deploy/single-vm
ENV_FILE=/etc/experimentops/single-vm.env ./scripts/deploy.sh
```

旧 release 的 indexer 会重新发布旧 Runbook 源。不要手工删除 alias 或 volumes。若 migration 不向后兼容，按经过演练的数据库恢复计划执行，而不是强行启动旧容器。

## 12. 停止与清理

只停应用：

```bash
docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE" stop gateway runtime-api worker
```

停止全部并保留数据：

```bash
docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE" down
```

删除旧 release 前解析绝对路径并确认不是 current：

```bash
readlink -f /opt/experimentops/current
find /opt/experimentops/releases -mindepth 1 -maxdepth 1 -type d -printf '%p\n'
```

本 Runbook 不授权删除 volumes、当前 release、模型缓存或备份。

## 13. 最终验收清单

- [ ] 发布包来自明确 commit，SHA-256 校验通过
- [ ] `/etc/experimentops/single-vm.env` 权限为 600，无占位符
- [ ] `AGENT_POLICY=llm`、`LLM_REQUIRED=true`、`RUNBOOK_REQUIRED=true`
- [ ] MySQL、Redis、MinIO、Qdrant 先启动，且未映射宿主端口
- [ ] Alembic migration 退出 0
- [ ] Runbook indexer 输出已归档，alias 独立查询成功
- [ ] API、Worker、gateway 后启动并健康
- [ ] `/readyz` 返回 ready，不仅是 `/healthz` 200
- [ ] Windows 宿主可以访问 gateway，不能访问中间件端口
- [ ] LLM 调查 `policy_used=llm`、`degraded=false`
- [ ] 调查包含 `model_decisions`、steps、evidence、hypotheses
- [ ] `needs_human` 有明确原因，未 silent fallback
- [ ] 审批前没有动作执行；批准后分别记录 `action_executed` 和 `recovery_verified`
- [ ] SSE 可用 `Last-Event-ID` 断线续传
- [ ] 重启后调查和事件仍可读取，幂等请求不重复创建
- [ ] MySQL 备份通过压缩校验并完成隔离恢复演练
- [ ] 部署证据不包含 token、LLM key 或密码
