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
- `.env`、证书、数据库备份和模型权重不进入 Git。
- 虚拟机上的环境文件权限设置为 `0600`。
- `JWT_SECRET`、MySQL 密码、Redis 密码和 MinIO 密钥不得使用仓库默认值。
- 数据库密码进入 URL 前必须进行 URL 编码。
- 备份文件写到虚拟机独立目录，再通过受控方式复制到宿主机；不要把备份放进源码目录。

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

## 8. 实施顺序

1. 创建 Linux 虚拟机并配置 NAT + Host-only 网络。
2. 在虚拟机安装 Docker Engine 和 Compose plugin。
3. 获取固定 commit 的代码，创建权限为 `0600` 的部署环境文件。
4. 校验虚拟机部署配置并构建应用镜像。
5. 启动 MySQL/Redis/MinIO/Qdrant，执行 Alembic migration。
6. 启动 API、Worker 和 Nginx。
7. 从宿主机检查 `/healthz`、`/readyz`、登录、调查、审批、SSE 和恢复验证。
8. 执行数据库备份与容器重启恢复演练。

具体 Compose、Nginx、环境模板和验收命令由 `deploy/single-vm/` 提供，并在实现后由本文件链接。

## 9. 验收标准

- 宿主机只能直接访问 SSH 和 Nginx 入口。
- 从宿主机不能直接连接虚拟机的 3306、6379、9000、6333。
- `migrate` 使用 MySQL 并以状态码 0 退出。
- API 和 Worker 不使用 SQLite。
- `/healthz` 返回 200，`/readyz` 同时确认数据库和 Redis。
- 分析师不能审批；审批人批准后才能执行合成动作并验证恢复。
- SSE 经 Nginx 后仍能返回有序事件，并支持 `Last-Event-ID`。
- 重启 API/Worker 不产生重复步骤或重复动作。
- 普通停止不删除 named volume；备份和恢复命令经过演练。
