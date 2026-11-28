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

裸机运行访问 http://localhost:8000，API 文档在 http://localhost:8000/docs。业务库是 PostgreSQL
（`IPX_DATABASE_URL`），裸机启动前必须先跑 Flyway 迁移；SQLite 只作为单元测试后端。

生产或共享环境启动前，设置 `IPX_SECRET_KEY` 为随机密钥，并按 `.env.example` 调整端口、上传大小和数据库 URL。

## Web 工作区（React + TypeScript）

前端源码在 `web/`（Vite + React 19 + TypeScript），构建产物直接输出到 `services/api/static/`，
由 API 继续托管 `/` 与 `/static/*`，不需要额外的静态服务器。

```bash
make web          # npm install + 生产构建（写入 services/api/static）
make web-dev      # 开发服务器 http://localhost:5173，/api 代理到 18000
IPX_API_ORIGIN=http://localhost:8000 npm run dev   # 裸机 make run 时改代理目标
```

- 修改 `web/src/**` 后必须重新 `make web`，Compose 里的 `api` 镜像才带上新产物；
  若只在浏览器里调试，用 `make web-dev` 热更新即可。
- `web/src/styles.css` 与旧版页面共用同一套设计变量，改样式时不要引入第二套 token。
- 类型与接口契约放在 `web/src/types.ts`，新增或修改 API 字段时同步更新。

## 入口与 API 多副本

Compose 里 API **不再绑定宿主端口**，唯一入口是 `edge`（nginx）：`http://localhost:18000`。
这样 API 才能横向扩容：

```bash
make scale-api N=3     # 启动 3 个副本并让 nginx 重新解析服务名
curl -sD - -o /dev/null http://localhost:18000/api/health | grep -i x-ipx-upstream
```

nginx 会按副本轮询、失败时重试下一个副本（`proxy_next_upstream`），并将结果写在
`X-IPX-Upstream` 响应头里便于核对。`nginx -s reload` 只重读配置与 DNS，不断开连接。

## 启动基础设施

```bash
make infra-up
```

PostgreSQL、Redis、Qdrant、RustFS、RabbitMQ 默认启动。Elasticsearch 使用可选 Compose profile：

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

Compose 同时启动 IPX API/Web，访问 http://localhost:8000。`outbox-relay` 负责投递
`outbox_events`／`feishu_outbox_events`，可用 `--scale outbox-relay=2` 验证多副本安全；
`IPX_PLANNER_MODE` 控制 Agent 规划器（`auto` 需配置 `IPX_CHAT_*`）；`IPX_OTEL_ENABLED`
默认关闭，开启后按 `IPX_OTEL_ENDPOINT` 导出 OTLP 追踪。RustFS S3 API 为 http://localhost:9000，控制台为 http://localhost:9001；文档对象保存在 `rustfs-data` named volume。独立 probe 容器轮询 `/health`，API 等待 probe 健康后启动。首次上传签名请求会自动创建 `IPX_S3_BUCKET`；RustFS CORS listener 使用 `IPX_S3_CORS_ORIGINS` 环境变量配置。浏览器直传签名 URL 使用 `IPX_S3_PUBLIC_ENDPOINT`；API 容器访问 RustFS 使用 Compose 内部地址 `http://rustfs:9000`。远程访问时需将 public endpoint 和 CORS origin 改为浏览器可达的域名。

开发环境默认 RustFS 密钥仅供本机体验。部署前必须设置强随机 `RUSTFS_ACCESS_KEY`、`RUSTFS_SECRET_KEY`，启用 TLS，并设置 `IPX_SECRET_KEY`。健康检查：`curl --fail http://localhost:9000/health`。上传使用预签名 PUT（15 分钟有效），完成接口检查对象长度、SHA-256 元数据和真实 SHA-256 后解析；下载 URL 同样 15 分钟有效。解析由 `ingestion-worker` 异步完成：`complete` 只做校验并把事件投递到 RabbitMQ（`ipx.document.events`，失败进 `ipx.document.retry`，超限进 `ipx.document.dlq`）；病毒扫描目前只是策略占位，未接入真实扫描器。

## MCP 与飞书开发联调

Compose 的 `core` profile 会启动 API、官方 MCP SDK 服务、RabbitMQ、Go Feishu webhook 和 Python Feishu worker。先复制 `.env.example` 到 `.env`，至少设置随机 `IPX_SECRET_KEY`、`IPX_INTERNAL_HMAC_SECRET` 与唯一的 RabbitMQ 密码。MCP 服务容器内监听 `8104` 的 `/mcp`，健康检查在 `/health`；浏览器来源通过 `IPX_MCP_ALLOWED_ORIGINS` 限制，Host 由 `IPX_MCP_ALLOWED_HOSTS` 限制。直接运行 MCP Python 单测需要先安装项目依赖：

```bash
python3 -m pip install -r requirements.txt
python3 -m pytest tests/test_agent_runtime.py tests/test_feishu_connector.py -q
```

Agent 配置了 `IPX_MCP_SERVER_URL=http://mcp-server:8104/mcp` 后使用内部 HMAC MCP 客户端；当前只通过 `knowledge_search` 做只读检索。MCP 工具绑定与审批管理接口见 [API 概览](../api/overview.md)。

飞书接入步骤：

1. 在 `.env` 配置 `FEISHU_VERIFICATION_TOKEN`、`FEISHU_ENCRYPT_KEY`、`FEISHU_APP_ID`、`FEISHU_APP_SECRET`；本地不需要把真实密钥提交到 Git。
2. 从仓库根目录启动 `docker compose --env-file .env --profile core -f deployments/compose/compose.yaml up -d`。必须显式传入根目录 `.env`，因为 Compose 文件位于 `deployments/compose`。Go webhook 为 `http://localhost:8085/webhooks/feishu/events`；飞书要求可从公网访问的 HTTPS 回调地址，开发时需自行提供 HTTPS tunnel 或反向代理。
3. 飞书应用订阅 `im.message.receive_v1` 事件，并启用机器人收发消息权限。服务只接受文本消息，收到事件先签名校验/解密，再写 RabbitMQ 持久队列。
4. 使用管理员访问令牌调用 `POST /api/feishu/user-mappings`，将飞书 `open_id` 映射到 IPX 用户与默认知识库。群聊另需 `POST /api/feishu/chat-bindings` 将 `chat_id` 显式绑定到同租户知识库；未映射用户或未绑定群聊不会触发 Agent。
5. 查看 `docker compose logs -f feishu-connector feishu-worker`。处理失败会延迟重试，超过 `FEISHU_MAX_RETRIES` 后进入 `ipx.feishu.dlq`。

本地开发没有公网域名时，在根目录 `.env` 设置 `FEISHU_EVENT_MODE=websocket`，并在飞书开放平台“事件与回调 → 事件配置”把订阅方式改为“使用长连接接收事件”。Connector 使用飞书官方 Go SDK 建立 WebSocket，消息仍写入相同 RabbitMQ 队列；HTTP Webhook 健康检查和路由会继续保留。保存长连接订阅方式前必须先启动 Connector，并确认日志出现 WebSocket 已连接信息。

高风险 MCP `tools/call` 需在 `params.approver_user_id` 指定同租户的另一位管理员。要通过飞书审批，该管理员还需有启用的 `open_id` 映射。将飞书卡片回调 URL 配置为 `https://你的域名/webhook/card-actions`，与消息 webhook 一起转发到 Go Connector 的 8085 端口。worker 每五秒检查待投递审批卡片；卡片发出后，点击者的 Open ID 会与指定审批人重新核对。令牌只由 Java Identity 签发：Python `/api/auth/*` 是薄代理，飞书 worker 通过内部 HMAC 换票端点 `/api/v1/internal/tokens` 获取用户票。

飞书实现已支持文本问答、文字回复和审批卡片（卡片点击者会与指定审批人重新核对，结果写入 `feishu_approval_cards`）；富媒体消息、群组自动同步和长任务状态卡片尚未实现。本地与测试都连 PostgreSQL（`IPX_DATABASE_URL`），pytest 通过 `IPX_TEST_DATABASE_URL`（默认 `postgresql://ipx:...@127.0.0.1:55432/ipx_test`）自动建库并执行迁移；实际飞书 HTTP 调用必须使用你自己的应用配置和公网 HTTPS 回调完成验收。

## Git

仓库采用主分支 `main`。建议功能分支使用 `feature/<scope>`，修复分支使用 `fix/<scope>`，提交信息使用简明动词描述，例如 `feat: add knowledge base API`。
