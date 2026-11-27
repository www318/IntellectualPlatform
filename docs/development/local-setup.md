# 本地开发

## 环境

- Python 3.11+
- pip
- Docker Desktop（只有需要启动基础设施容器时才需要）

## 启动 API 与 Web

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
make run
```

访问 http://localhost:8000，API 文档在 http://localhost:8000/docs。默认数据库在 `data/ipx.db`。

生产或共享环境启动前，设置 `IPX_SECRET_KEY` 为随机密钥，并按 `.env.example` 调整端口、上传大小和数据库 URL。首版只支持 SQLite 数据库 URL。

## 启动基础设施

```bash
make infra-up
```

PostgreSQL、Redis、Qdrant、MinIO、RabbitMQ 默认启动。Elasticsearch 使用可选 Compose profile：

```bash
docker compose -f deployments/compose/compose.yaml --profile search up -d
```

核心基础设施和数据库迁移启动：

```bash
cp .env.example .env
docker compose --profile core up -d
docker compose ps
```

Compose 中 `db-migrate` 使用 Flyway 自动执行 `deployments/postgres/migrations`。Gateway 本地开发：

```bash
cd services/gateway
GOCACHE=/tmp/ipx-go-cache go test ./...
IPX_IDENTITY_URL=http://localhost:8081 IPX_KNOWLEDGE_URL=http://localhost:8000 go run .
```

Gateway 监听 `:8080`，存活检查为 `/health/live`。目前是路由代理，JWT 校验需在 WP02 身份服务集成后完成。

## 基线检查

```bash
./scripts/doctor.sh
python3 -m pip install -r requirements-dev.txt
python3 scripts/validate_contracts.py
pytest -q
```

doctor 将 Docker daemon 不可达报告为阻塞状态；启动 Docker Desktop 后再执行 Compose 命令。本地 `.env` 不提交到 Git。

Compose 同时启动 IPX API/Web，访问 http://localhost:8000。开发数据保存在 `ipx-data` 卷中。默认 Compose 密钥仅供本机体验，部署前必须设置 `IPX_SECRET_KEY`。

## Git

仓库采用主分支 `main`。建议功能分支使用 `feature/<scope>`，修复分支使用 `fix/<scope>`，提交信息使用简明动词描述，例如 `feat: add knowledge base API`。
