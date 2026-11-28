# WP10 飞书集成实施记录

更新：2026-11-28

> **状态更新（2026-11-28 晚）**：下文"当前集成边界"一节记录的
> "Python worker 仍使用 SQLite `feishu_user_mappings`""PostgreSQL Inbox/Outbox 尚未接入"
> 已被后续迁移取代：Python 服务的 DSN 已切到 PostgreSQL（`/api/health/ready` 返回
> `backend: postgresql`，Flyway V024），映射表、Inbox/Outbox 与 `feishu_conversations`
> 都在 PostgreSQL 上。**仍未完成的是真实飞书应用联调**（应用凭据、公网 HTTPS 回调、
> 卡片交互真实点击），其余描述作为历史记录保留。

## 已落地

- Go `feishu-connector` 验证 Webhook、解密事件，持久发布 RabbitMQ 并等待 publisher confirm。
- Python worker 对事件去重、按飞书用户和群聊知识库绑定限制访问、创建 Agent 调用，并使用飞书 Reply Message API 回复原始 `message_id`。失败进入延迟重试和 DLQ。
- Java Identity 增加 `/api/v1/feishu/bindings` 的 GET/POST/DELETE 管理接口，要求 `agent:manage`，校验租户内有效用户，记录审计。
- Flyway `V005` 增加 `feishu_user_bindings`、`feishu_inbox_events`、`feishu_outbox_events` 及租户 RLS。版本号 V005 接续本仓库现有 V004。

## 当前集成边界

Java 绑定表目前由 Identity 服务管理；现有 Python Agent API/worker 仍使用 SQLite 中的 `feishu_user_mappings`。两套存储尚未合并，不能将 Java 绑定接口视为已接通真实事件处理。PostgreSQL Inbox/Outbox 表也尚未接入 Go/Python 事件路径。当前 Agent 运行是一步只读知识检索，没有 LangGraph 规划与企业写操作。完成这些桥接前不能声称帖文所述的 Java → PostgreSQL → Agent 全链路已经验收。

## 启动与验证

根目录 `.env.example` 包含飞书应用 ID、Secret、Verification Token、Encrypt Key，以及内部 HMAC 密钥。从仓库根目录执行 `docker compose --env-file .env --profile core -f deployments/compose/compose.yaml up -d --build`，确保根目录 `.env` 被 Compose 读取；Go webhook 监听 `:8085/webhooks/feishu/events`，需要 HTTPS 反向代理作为飞书公网回调。Java Identity 默认监听 `:8081`。接入前先创建租户用户、知识库，并配置当前 Python API 的 Feishu 用户映射及群聊绑定。

本机 Maven 编译、Go 测试、Python 测试和 Compose 配置解析可独立执行；真实飞书、RabbitMQ、PostgreSQL 联调取决于 Docker daemon 和应用凭据。
