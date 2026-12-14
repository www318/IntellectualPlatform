# IPX Kubernetes 最小部署清单

本目录是 `docs/engineering/remediation-backlog.md` P2-3（k8s 清单）的交付物。原来的 5 个文件引用了
`qdrant`、`rabbitmq`、`redis`、`mcp-server`、`clamav`、`otel` 等不存在的 Service，缺少 PVC、
`ipx-migrations` ConfigMap 和 `ipx-edge-tls` Secret，备份 CronJob 还停留在 `postgres:16`。

**取舍：补齐引用，做成一套自洽、可部署的最小清单集**（而不是删除引用把清单缩成边缘片段）。
补齐范围限定为“核心问答链路在单集群里能跑起来”所必需的对象：

```
                 ┌──────────── edge (nginx:1.27-alpine, LoadBalancer :80/:443) ────────────┐
                 │                                   │
                 ▼                                   ▼
        api (ipx/api:0.1.0, 2..10)  ──►  identity (ipx/identity-java:0.1.0, 2) [Flyway 兜底]
          │        │        │        └──►  mcp-server (ipx/mcp-server:0.1.0, 2)
          │        │        └──► rabbitmq:4.1（应用账号 ipx）
          │        └──► redis:7.4
          ├──► postgres:17（主库；init 建 ipx_app 角色；迁移 Job 先于 API 就绪）
          ├──► qdrant:v1.20.3（IPX_VECTOR_BACKEND=qdrant，集合 ipx_chunks）
          ├──► clamav:1.4.7（IPX_VIRUS_SCAN_MODE=required；仅 amd64 镜像）
          └──► otel-collector:0.111.0（OTLP 4317/4318，debug exporter）
```

> 定位：单集群 / 单节点开发、演示、小规模试点的**最小可用拓扑**，不是生产高可用方案。
> 有状态服务均为单副本 + `Recreate` + `ReadWriteOnce` PVC；compose 中其余 worker、连接器、
> 可选检索/存储后端不在此清单内，见文末“未包含能力与已知限制”。

## 清单结构

`kubectl apply -f deployments/k8s` 是**非递归**的，只会应用本目录顶层 `*.yaml`；`examples/` 只作模板。
`20-migrations-configmap.yaml` 由脚本生成，请勿手工编辑。

| 文件 | 对象 | 说明 |
| --- | --- | --- |
| `00-namespace.yaml` | Namespace `ipx`；ConfigMap `ipx-config` | 非敏感运行时配置（纯环境变量键值；禁止放密钥） |
| `02-api.yaml` | Deployment `api`、Service `api`、HPA `api` | `ipx/api:0.1.0`，2 副本，端口 8000；HPA 2–10、CPU 70%，需要 metrics-server |
| `03-edge.yaml` | ConfigMap `ipx-edge-config`、Deployment `edge`、Service `edge` | `nginx:1.27-alpine`，容器 8080/8443，Service 80/443 LoadBalancer；TLS 终止，HTTP 301→HTTPS |
| `04-jobs.yaml` | PVC `ipx-backups`、Job `ipx-migrate`、CronJob `ipx-backup` | 迁移 Job（`flyway/flyway:10.20-alpine`）；每日 02:00 UTC 逻辑备份（`postgres:17-alpine`） |
| `10-postgres.yaml` | PVC `ipx-postgres-data`、ConfigMap `ipx-postgres-init`、Deployment/Service `postgres` | `postgres:17-alpine`，init 脚本首次启动创建非超级用户 `ipx_app`（受 RLS 约束） |
| `11-redis.yaml` | PVC `ipx-redis-data`、Deployment/Service `redis` | `redis:7.4-alpine`（compose 写 `7-alpine`，这里固定到 7.4 次版本），AOF 持久化 |
| `12-qdrant.yaml` | PVC `ipx-qdrant-data`、Deployment/Service `qdrant` | `qdrant/qdrant:v1.20.3`，6333 HTTP / 6334 gRPC |
| `13-rabbitmq.yaml` | PVC `ipx-rabbitmq-data`、Deployment/Service `rabbitmq` | `rabbitmq:4.1-management-alpine`（compose 写 `4-management-alpine`），AMQP 5672 / 管理 15672；应用账号 `ipx` |
| `14-clamav.yaml` | PVC `ipx-clamav-db`、Deployment/Service `clamav` | `clamav/clamav:1.4.7`，3310；`nodeSelector: kubernetes.io/arch=amd64`（官方镜像无 arm64） |
| `15-otel-collector.yaml` | ConfigMap `ipx-otel-collector-config`、Deployment/Service `otel-collector` | `otel/opentelemetry-collector-contrib:0.111.0`，4317/4318；配置内联自 `deployments/observability/otel-collector.yaml` |
| `16-identity.yaml` | Deployment/Service `identity` | `ipx/identity-java:0.1.0`，2 副本，端口 8081；显式 `DATABASE_*` 环境变量，不 `envFrom`（避免 JVM 进程继承整份密钥） |
| `20-migrations-configmap.yaml` | ConfigMap `ipx-migrations` | **生成文件**：由 `deployments/postgres/migrations/V*.sql` 生成，145 个 key，约 0.5 MiB |
| `17-mcp-server.yaml` | Deployment/Service `mcp-server` | `ipx/mcp-server:0.1.0`，2 副本，端口 8104，`/health` |
| `examples/ipx-secrets.example.yaml` | Secret `ipx-secrets` 模板 | 只作字段清单与占位示例；不在 apply 目录内，禁止直接 apply 真实集群 |

共 13 个 apply 文件、35 个对象：10 Deployment、10 Service、6 PVC、5 ConfigMap、1 Job、1 CronJob、1 HPA。
`ipx-secrets` 与 `ipx-edge-tls` 两个 Secret 由部署者手工创建，不进入清单。

## 镜像与版本基线

所有镜像都固定 tag（脚本禁止 `latest`），并与 `deployments/compose/compose.yaml` 的当前基线逐项对齐
（清单可比 compose 更具体，如 redis `7.4-alpine` ⊂ `7-alpine`、rabbitmq `4.1-management-alpine` ⊂ `4-management-alpine`）：

| 组件 | k8s 清单 | compose 基线 |
| --- | --- | --- |
| API | `ipx/api:0.1.0`（本仓库构建） | 本地 build |
| Identity | `ipx/identity-java:0.1.0`（本仓库构建） | 本地 build |
| MCP Server | `ipx/mcp-server:0.1.0`（本仓库构建） | 本地 build |
| Edge | `nginx:1.27-alpine` | `nginx:1.27-alpine` |
| PostgreSQL / 迁移 / 备份 | `postgres:17-alpine` / `flyway/flyway:10.20-alpine` / `postgres:17-alpine` | `postgres:17-alpine` / `flyway/flyway:10.20-alpine` |
| Redis | `redis:7.4-alpine` | `redis:7-alpine` |
| Qdrant | `qdrant/qdrant:v1.20.3` | `qdrant/qdrant:v1.20.3` |
| RabbitMQ | `rabbitmq:4.1-management-alpine` | `rabbitmq:4-management-alpine` |
| ClamAV | `clamav/clamav:1.4.7` | compose 未包含 |
| OTel Collector | `otel/opentelemetry-collector-contrib:0.111.0` | `otel/opentelemetry-collector-contrib:0.111.0` |

`ipx/api`、`ipx/identity-java`、`ipx/mcp-server` 的版本号取自 `pyproject.toml`（当前 `0.1.0`）；升级版本时
需同步更新清单、`expected_images()` 校验基线（`scripts/validate_k8s.py`）与 compose 参考。

### 构建并导入第一方镜像

清单使用短镜像名 + `imagePullPolicy: IfNotPresent`，面向 kind / minikube 等可预加载镜像的集群：

```bash
docker build -f deployments/docker/api.Dockerfile           -t ipx/api:0.1.0          .
docker build -f deployments/docker/identity-java.Dockerfile -t ipx/identity-java:0.1.0 .
docker build -f deployments/docker/mcp-server.Dockerfile    -t ipx/mcp-server:0.1.0    .

# kind（单节点直接 load；多节点会分发到所有节点）
kind load docker-image ipx/api:0.1.0 ipx/identity-java:0.1.0 ipx/mcp-server:0.1.0
# 或 minikube
minikube image load ipx/api:0.1.0 ipx/identity-java:0.1.0 ipx/mcp-server:0.1.0
```

使用远程私有仓库时，需要把三个 `image:` 改成 `registry.example.com/...` 并自行添加 `imagePullSecrets`；
校验脚本的 `expected_images()` 固定了默认短名，改动后需同步更新校验基线。本目录未内置仓库凭据。

## 前置条件

- Kubernetes **≥ 1.27**（`CronJob.spec.timeZone` 已 GA；HPA 使用 `autoscaling/v2`）。
- 一个可用的默认 `StorageClass`（能动态供给 `ReadWriteOnce` 卷）；若没有默认 StorageClass，需给 6 个 PVC
  显式加 `storageClassName`。PostgreSQL 20Gi、Qdrant 10Gi、Redis 1Gi、RabbitMQ 2Gi、ClamAV 2Gi、备份 30Gi。
- 至少一个 `linux/amd64` 节点（ClamAV 官方镜像仅 amd64；见“ClamAV 与 arm64”）。
- 本机 `kubectl`（建议 ≥ 1.27）与 `docker`（构建/导入镜像；仅静态校验时不需要 docker）。
- 可选：`metrics-server`（HPA 才能拿到 CPU 指标；未安装时 HPA 不扩容但不阻塞部署）；
  `kubeconform` 或 docker（可选 schema 校验）；`make`（封装校验命令）。

## 部署步骤

以下命令假定在仓库根目录执行，且 `kubectl` 上下文已指向目标集群。

### 1. 命名空间与 Secret

先创建命名空间，再创建 `ipx-secrets`（字段说明与占位见 `examples/ipx-secrets.example.yaml`）。
Secret 必须先于工作负载存在，否则 Pod 会因 `CreateContainerConfigError` 卡住。

```bash
kubectl apply --server-side -f deployments/k8s/00-namespace.yaml

# 密码用 hex：URL 中无需转义，且 IPX_DATABASE_URL / RABBITMQ_URL 内嵌密码必须分别等于
# IPX_DB_APP_PASSWORD / RABBITMQ_PASSWORD（scripts/validate_k8s.py 也会校验模板一致性）。
DB_APP_PW="$(openssl rand -hex 24)"
RABBIT_PW="$(openssl rand -hex 24)"
POSTGRES_PW="$(openssl rand -hex 24)"
kubectl -n ipx create secret generic ipx-secrets \
  --from-literal=IPX_JWT_SECRET="$(openssl rand -base64 48)" \
  --from-literal=IPX_SECRET_KEY="$(openssl rand -base64 48)" \
  --from-literal=IPX_INTERNAL_HMAC_SECRET="$(openssl rand -base64 48)" \
  --from-literal=POSTGRES_PASSWORD="$POSTGRES_PW" \
  --from-literal=IPX_DB_APP_PASSWORD="$DB_APP_PW" \
  --from-literal=IPX_DATABASE_URL="postgresql://ipx_app:${DB_APP_PW}@postgres.ipx.svc.cluster.local:5432/ipx" \
  --from-literal=RABBITMQ_PASSWORD="$RABBIT_PW" \
  --from-literal=RABBITMQ_URL="amqp://ipx:${RABBIT_PW}@rabbitmq.ipx.svc.cluster.local:5672/" \
  --from-literal=IPX_CHAT_BASE_URL="https://api.deepseek.com/v1" \
  --from-literal=IPX_CHAT_API_KEY="<你的模型 API Key>" \
  --from-literal=IPX_CHAT_MODEL="deepseek-flash"

# Edge 强制 TLS（80 端口 301 到 HTTPS）；先创建证书 Secret 再 apply 03-edge.yaml。
# 生产用真实证书；自签只建议本地试用：
openssl req -x509 -newkey rsa:2048 -nodes -days 30 -subj "/CN=ipx.local" \
  -keyout /tmp/ipx-edge.key -out /tmp/ipx-edge.crt
kubectl -n ipx create secret tls ipx-edge-tls \
  --cert=/tmp/ipx-edge.crt --key=/tmp/ipx-edge.key
```

`IPX_ENV=prod` + `IPX_STRICT_SECRETS=true` 时，API / identity 会拒绝开发默认值和短于 32 字符的
`IPX_JWT_SECRET`、`IPX_SECRET_KEY`、`IPX_INTERNAL_HMAC_SECRET`。请勿提交真实 Secret 值
（`ipx-secrets.example.yaml` 里都是占位串，生产应接 External Secrets / Sealed Secrets / Vault）。

### 2. 先起 PostgreSQL，再执行迁移 Job

迁移 Job 是一次性 Job，`ttlSecondsAfterFinished: 86400`，`backoffLimit: 3`；重复 apply 已完成的同名 Job
**不会**重新运行。为了让迁移只在主库就绪后执行，按下面顺序：

```bash
kubectl apply --server-side -f deployments/k8s/10-postgres.yaml
kubectl -n ipx rollout status deployment/postgres --timeout=300s

kubectl apply --server-side -f deployments/k8s/04-jobs.yaml   # 同时创建 ipx-backups PVC 与备份 CronJob
kubectl -n ipx wait --for=condition=complete job/ipx-migrate --timeout=600s
kubectl -n ipx logs job/ipx-migrate --tail=20                 # 应看到 Flyway 成功应用迁移
```

迁移源文件在 `deployments/postgres/migrations/V*.sql`，以 ConfigMap `ipx-migrations` 挂到
`/flyway/sql`；`ipx-migrate` 以 `flyway/flyway:10.20-alpine` 执行 `migrate`。
`identity` 也内嵌同一套迁移并保留 Flyway 启动兜底（数据库级 advisory lock 防并发）；正常情况下由
Job 先完成迁移。

### 3. 应用其余清单

```bash
kubectl apply --server-side -f deployments/k8s
kubectl -n ipx rollout status deployment/api --timeout=300s
kubectl -n ipx rollout status deployment/identity --timeout=300s
kubectl -n ipx rollout status deployment/mcp-server --timeout=300s
kubectl -n ipx rollout status deployment/edge --timeout=300s
```

**为什么必须 `--server-side`**：`ipx-migrations` ConfigMap 约 0.5 MiB，超过客户端 apply 的
`kubectl.kubernetes.io/last-applied-configuration` 注解上限（256 KiB）；不用 `--server-side` 会在
`20-migrations-configmap.yaml` 上直接报 `Too long: must have at most 262144 bytes`。
Server-side apply 不写该注解，但仍受对象 1 MiB 上限约束（生成器已检查）。

首次全部 apply 时其余 Pod 会并行启动：`api` 的 readiness `/api/health/ready` 会等数据库 schema 达到
`REQUIRED_SCHEMA_VERSION`，迁移未完成前保持未就绪、不接流量；`identity` 也可自行完成迁移。
上面的顺序只是让迁移先于其余组件、便于排障。

### 4. 验证部署

```bash
kubectl -n ipx get pods,svc,pvc,hpa,job,cronjob
kubectl -n ipx get pods -o wide   # clamav 应落在 amd64 节点；其余不应长期 Pending

# API 就绪/存活（ClusterIP，直接 port-forward）
kubectl -n ipx port-forward svc/api 8000:8000 &
curl -sS http://127.0.0.1:8000/api/health/ready
curl -sS http://127.0.0.1:8000/api/health

# Edge（LoadBalancer 在 kind/minikube 上可能一直 <pending>，用 port-forward 验证）
kubectl -n ipx port-forward svc/edge 8443:443 &
curl -ksS https://127.0.0.1:8443/nginx-health    # 期望 ok

# 备份可手动触发一次验证（不影响 02:00 UTC 的定时计划）
kubectl -n ipx create job --from=cronjob/ipx-backup ipx-backup-manual
kubectl -n ipx logs job/ipx-backup-manual
```

`kubectl -n ipx get pods` 中 `ipx-migrate-*` 为 `Completed` 属正常；`ipx-backup` 是 CronJob，平时无 Pod。
如需查看 RabbitMQ 管理界面：`kubectl -n ipx port-forward svc/rabbitmq 15672:15672`（未暴露 Ingress）。

## 配置、迁移与升级

### 配置变更

`ipx-config` 通过 `envFrom` 注入 api / mcp-server；**改 ConfigMap 不会热更新已运行的 Pod**，需要显式滚动：

```bash
kubectl apply --server-side -f deployments/k8s
kubectl -n ipx rollout restart deployment/api deployment/mcp-server
# otel-collector 的配置以文件挂载（subPath），同样需要重启：
kubectl -n ipx rollout restart deployment/otel-collector
```

改 `ipx-edge-config` 的 nginx 配置后 `kubectl -n ipx rollout restart deployment/edge`。
`ipx-postgres-init` 只在空数据目录首次初始化时执行；已有 `ipx-postgres-data` 卷上不会重跑。

### 密钥轮换

- `POSTGRES_PASSWORD`：既是超级用户 `ipx` 的密码，也是备份 CronJob 的 `PGPASSWORD`。首次初始化后改
  Secret 不会改数据库里的密码，需要先 `ALTER ROLE ipx PASSWORD '...'`（在 postgres 容器内 `psql`），再改
  Secret 并重启依赖它的组件（备份 CronJob 下次运行时读取最新 Secret）。
- `IPX_DB_APP_PASSWORD`：用于 `ipx_app` 登录，也内嵌在 `IPX_DATABASE_URL` 里。轮换时先
  `ALTER ROLE ipx_app PASSWORD '...'`，再同时更新 `IPX_DB_APP_PASSWORD` 与 `IPX_DATABASE_URL`，然后
  `kubectl -n ipx rollout restart deployment/api deployment/identity deployment/mcp-server`（及任何使用它的
  Job）。密码含 `@ : / # ?` 等字符时必须 URL 编码；推荐 hex。
- `RABBITMQ_PASSWORD` 与 `RABBITMQ_URL` 同理，必须一致；RabbitMQ 用户密码需在管理界面/`rabbitmqctl` 同步。
- 建议轮换时用新 Secret 名或 External Secrets 原子替换，避免两个字段短暂不一致。

### 迁移与升级

修改 `deployments/postgres/migrations/V*.sql` 后：

1. 若新增/修改迁移文件，同时保持双目录一致（`deployments/identity-java/...` 的副本由仓库既有迁移完整性
   脚本管理），并重新生成 ConfigMap：`python3 scripts/sync_k8s_migrations.py`。
2. `make k8s-validate` 通过（会检查 ConfigMap 与迁移文件、identity 副本、compose 基线的漂移）。
3. 应用新清单并重跑迁移 Job（先删后建；同名已完成 Job 不会自动重跑）：

```bash
kubectl apply --server-side -f deployments/k8s
kubectl -n ipx delete job ipx-migrate --ignore-not-found
kubectl apply --server-side -f deployments/k8s/04-jobs.yaml
kubectl -n ipx wait --for=condition=complete job/ipx-migrate --timeout=600s
kubectl -n ipx rollout restart deployment/api deployment/identity deployment/mcp-server deployment/edge
```

不要依赖“先滚动 API 再迁移”：API readiness 会卡住，但 identity 的 Flyway 兜底可能先动 schema。
升级第一方镜像时同步更新 `02-api.yaml`、`16-identity.yaml`、`17-mcp-server.yaml` 的 tag，
`scripts/validate_k8s.py` 的版本基线取自 `pyproject.toml`，并重新构建/加载镜像（`imagePullPolicy: IfNotPresent`
不会自动拉取同名同 tag 的新镜像）。

### 备份与恢复

- `ipx-backup` CronJob 每日 02:00 UTC 运行（`concurrencyPolicy: Forbid`，`startingDeadlineSeconds: 3600`），
  以超级用户 `ipx` 对 `ipx` 库执行 `pg_dump -Fc --no-owner`，写入 `ipx-backups` PVC 的
  `/backups/ipx-<UTC时间戳>.dump` 与同名 `.sha256`；先写 `.partial`，经 `pg_restore --list` 校验后原子改名；
  保留 14 天。备份镜像固定 `postgres:17-alpine`，与主库大版本一致。
- **只备份 PostgreSQL 逻辑数据**；不备份 Qdrant 向量、Redis、RabbitMQ、ClamAV 病毒库与工作区文件，
  也不做异地复制/对象存储上传；PVC 随集群/节点丢失即丢失。
- 恢复未自动化：需停写（缩容 api / identity / mcp-server，暂停备份），用临时 `postgres:17-alpine` Pod 挂载
  `ipx-backups` PVC，以超级用户 `ipx` 执行 `pg_restore -Fc --no-owner --clean --if-exists -d ipx /backups/ipx-<时间戳>.dump`
  （或恢复到新库后切换），再恢复副本。`ipx-backups` 为 `ReadWriteOnce`，恢复 Pod 需与备份 Pod 调度到同一节点。

## 静态校验

```bash
make k8s-validate
```

目标依次执行（不需要 docker/kubectl/kubeconform，只要有 Python 3 + PyYAML）：

1. `python3 scripts/sync_k8s_migrations.py --check`：`20-migrations-configmap.yaml` 与
   `deployments/postgres/migrations/V*.sql` 逐 key 一致，否则失败（改迁移后忘了重新生成会在这里被拦住）。
2. `python3 scripts/validate_k8s.py`（`--verbose` 可打印每项检查）：
   - 严格 YAML：拒绝重复 key（PyYAML 默认会静默覆盖）、非字符串 key、多文档意外内容；
     校验 apiVersion/kind/namespace/命名/kind 必填字段；apply 目录禁止明文 Secret。
   - 对象完整性：必需的对象集合、10 个 Deployment/Service、6 个 PVC、5 个 ConfigMap、Job、CronJob、HPA 齐全。
   - 镜像：逐个核对固定的 `repository:tag`（第一方版本对齐 `pyproject.toml`，其余对齐 compose 基线）；
     禁止 `latest` / 无 tag / 无数字版本；`imagePullPolicy` 必须显式 `IfNotPresent` 或 `Never`。
   - 引用一致性：`envFrom` / `valueFrom` 的 ConfigMap/Secret 必须存在；`secretKeyRef` 只能引 `ipx-secrets`
     中模板声明过的 key（`ipx-edge-tls` 仅允许被 edge 以卷挂载）；ConfigMap/Secret/PVC/emptyDir 卷与
     `subPath` key、`mountPath` 必须对得上；Service 的 selector 必须匹配 Pod 标签、`targetPort`
     名称/数字必须能解析到容器端口；所有 ConfigMap 值、环境变量、command/args 中出现的
     `*.ipx.svc.cluster.local[:port]` 必须在 Service 清单里真实存在且端口声明过；不允许裸 compose 主机名。
   - 配置与 Secret 契约：`ipx-config` 必需键与结构性取值（`IPX_ENV=prod`、`IPX_STRICT_SECRETS=true`、
     qdrant / redis / identity / mcp-server / otel / clamav 地址端口等）、禁止敏感键（PASSWORD/API_KEY/
     TOKEN/JWT/DATABASE_URL/RABBITMQ_URL/*_SECRET）、占位符检查；`ipx-secrets` 模板的必需 key、占位值、
     `IPX_DATABASE_URL`/`RABBITMQ_URL` 与密码字段一致性、无死 key；`ipx-secrets` 不允许被 `envFrom`
     注入 identity（identity 只精确引用所需 key）。
   - 安全与稳定性基线：`allowPrivilegeEscalation: false`、`seccompProfile: RuntimeDefault`、资源
     requests/limits 且 limit ≥ request、非 root 容器须 `runAsNonRoot` + `runAsUser > 0` + drop ALL；
     root 允许名单仅 `qdrant`、`clamav`、Job `ipx-migrate`；api/edge/identity/mcp-server/otel 必须
     `readOnlyRootFilesystem: true`；Deployment 必须有 readiness + liveness 探针（startup 可选）；
     HPA 使用 `autoscaling/v2` 且目标/指标合法；Job/CronJob 契约（迁移参数、挂载、备份定时/时区/并发策略、
     保留 14 天、`set -euo pipefail`、`pg_restore --list` 校验、镜像 `postgres:17-alpine`、超级用户
     `ipx` 等）。
   - 防漂移：`ipx-postgres-init` 内联脚本 == `deployments/postgres/init/01-create-app-role.sh`；
     identity 的迁移副本逐字节一致；otel 配置 == `deployments/observability/otel-collector.yaml`；
     `ipx-migrations` 与迁移文件一致且数据 < 1 MiB。
3. 如果本机存在 `kubeconform`，追加 `kubeconform -strict -summary deployments/k8s`（可选，不强制依赖；
   没装会打印 `skipped optional Kubernetes schema validation`，不影响通过）。也可以用固定版本容器手动跑：

```bash
docker run --rm -v "$PWD/deployments/k8s:/manifests:ro" ghcr.io/yannh/kubeconform:v0.6.7 \
  -strict -summary /manifests
# 交付时结果：35 resources found in 13 files - Valid: 35, Invalid: 0, Errors: 0, Skipped: 0
```

静态校验通过不等于已在目标集群实测；CI 只跑静态部分（见交付报告中的 CI 片段）。校验脚本是只读的，
不连接集群、不 apply、不生成文件。

## 未包含能力与已知限制

**功能范围（有意省略的 compose 服务）**

- 仅部署核心同步链路。compose 中的各类 worker / 连接器 / 可选后端（`gateway` Go 网关、`workers` 各队列消费者、
  `outbox-relay`、`feishu-*`、`approval`、`plugin`、`agent`、`autonomy`、`workflow`、`collaboration`、
  `connector`、`reconcile`、`experience`、`knowledge-graph` 等 worker、`browser-runtime`、`device-gateway`、
  对象存储/MinIO/RustFS、Elasticsearch、Temporal、SearXNG、Kafka/Debezium 等）不在清单内。
- 因此 `ipx-config` 中 `IPX_INGESTION_MODE=async` 只把任务写入 RabbitMQ，**没有消费者消费**；若需要完整
  异步入库，需另补对应 worker Deployment/StatefulSet 并配置相同镜像与队列；只想验证同步链路时，把
  `00-namespace.yaml` 的 `IPX_INGESTION_MODE` 改为 `sync`（并重跑 `make k8s-validate` 与滚动 API）。
- `IPX_VECTOR_BACKEND=qdrant`：向量检索仅走 Qdrant；没有 Elasticsearch 词法/混合检索后端。
- `IPX_EMBEDDING_PROVIDER=hash` 是本地确定性 embedding（1024 维，用于离线/演示）；切真实 embedding 服务需在
  `ipx-config` 设 `IPX_EMBEDDING_BASE_URL`/`IPX_EMBEDDING_MODEL`、在 Secret 补 `IPX_EMBEDDING_API_KEY`，维度变化时
  需重建 Qdrant collection（`ipx_chunks`），不是改个环境变量就完成。
- 没有 `browser-runtime`、`device-gateway`、对象存储，相关功能不可用或退回单机受限模式；没有 gateway 服务
  （edge 直接反代 api，MCP 通过 api 访问）。

**存储与可用性**

- PostgreSQL / Redis / Qdrant / RabbitMQ / ClamAV 全部单副本 + `Recreate` + `ReadWriteOnce` PVC：
  节点故障期间对应服务不可用，滚动更新有短暂中断；不是高可用/多可用区方案，也不支持多副本读写。
- API / identity / mcp-server 的工作区：`api` 与 `mcp-server` 均挂 `emptyDir`（每个 Pod 独立、随 Pod 重建丢失，
  多副本/两服务间不共享）。需要跨副本或跨 API/MCP 共享时，应改为 RWX PVC（NFS/EFS 等）并相应调整挂载；
  本目录未内置共享存储假设。
- 仅 PostgreSQL 有逻辑备份（`ipx-backups` RWO PVC，本集群内，保留 14 天，无异地复制、无加密、无恢复演练
  自动化）；Qdrant/Redis/RabbitMQ/ClamAV/工作区不在备份范围。
- 备份 CronJob 和恢复用 Pod 都是 RWO：多节点集群若调度到不同节点会挂载失败，需要节点亲和或 RWX 存储。

**安全与运维边界**

- 无 `NetworkPolicy`（Redis 无密码、RabbitMQ 管理端口 15672、Postgres 等均在同一命名空间内可互访；
  不要直接暴露到不可信网络）、无 `Ingress`/`ServiceMonitor`/`PodDisruptionBudget`、未设置
  `pod-security.kubernetes.io/*` 命名空间标签；Secret 以普通 K8s Secret 存储（etcd 静态加密、RBAC 与
  External Secrets 需由集群侧补齐）。
- Edge 的 `LoadBalancer` Service 依赖云厂商/集群的 LB 实现；kind/minikube 上通常 `<pending>`，用
  `port-forward` 或自行加 NodePort/Ingress。TLS 证书需手工提供并自行续期。
- `clamav/clamav:1.4.7` 官方只有 amd64；`nodeSelector` 固定到 amd64 节点。只有 arm64 节点时默认清单不可调度
  （需自行构建镜像并调整清单/校验期望，或去掉 ClamAV 并改 `IPX_VIRUS_SCAN_MODE=auto`、清空 `IPX_CLAMAV_HOST`，
  同时更新校验脚本的固定期望）；`IPX_VIRUS_SCAN_MODE=required` 下 ClamAV 未就绪/首启下载病毒库期间，上传会被
  拒绝，这是有意的 fail-closed。首次启动病毒库下载可能需要数分钟，startupProbe 给到 10 分钟。
- `IPX_STRICT_SECRETS=true` 下密钥校验严格；轮换见上文，改 PostgreSQL 密码/角色后需手动同步数据库侧。
- HPA 只有 `api`（2–10，CPU 70%），需要 `metrics-server`；无自定义队列指标；其他 Deployment 固定 2 副本
  （有状态服务 1 副本）。未内置 `PodDisruptionBudget`，节点排水期间可能短暂不可用。
- 首次部署前必须先手工建好两个 Secret；不提供 cert-manager、External Secrets、Sealed Secrets 集成。
- 校验脚本固定了镜像短名与默认 amd64/ClamAV 拓扑；改私有仓库前缀、arm64 去 ClamAV、增加 worker 时需同步
  更新 `scripts/validate_k8s.py` 的期望基线。`examples/ipx-secrets.example.yaml` 不参与校验与 apply。
- 本目录未在真实集群上做端到端 apply 验证（交付环境无可用集群）；已做的是严格 YAML 解析、kubeconform
  v0.6.7 schema 校验（35/35 有效）、16 项负向 mutation 自测与 Qdrant 镜像实机 `--cap-drop ALL` 冒烟。
  上生产前请在目标集群做一次完整部署、备份恢复与滚动升级演练。
