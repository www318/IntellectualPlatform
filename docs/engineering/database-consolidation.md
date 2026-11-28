# IPX 业务数据库统一：本地实施记录

更新：2026-11-28

## 已完成并实测

- Docker Compose 中的 API、MCP Server、飞书 Worker、摄取 Worker、审批 Worker、Agent Worker、工作流 Worker 默认使用同一个 PostgreSQL 业务库；Temporal 自身的持久化库仍独立。
- 现有 PostgreSQL 数据卷缺少 `ipx_app` 登录角色，已建立非超级用户且禁止绕过 RLS。Flyway 已实际应用至 V020。V020 明确授予业务表权限，并以受限的 `ipx_feishu_poll_chats()` 函数支持飞书 Worker 在尚未知道租户时发现已绑定会话。
- 修复 SQLite 导入脚本误读目标库、JSON 类型转换和缺失 `created_by` 的问题；导入前已创建 `/app/data/ipx.db.pre-postgres.bak`。正式租户、用户、知识库、PDF、17 个文档片段、飞书映射与绑定已导入；13 个 smoke 测试租户未导入。为已有 PDF 补建了 `document_versions` 记录。
- PostgreSQL 版 API 实测：登录、用户资料、文档列表、知识库查询、Agent 执行均返回成功。飞书 Worker 在切换后持续从已绑定聊天读取消息，接口返回 HTTP 200。
- 非超级用户连接下 `row_security_active('documents')` 为 true；另一租户看不到该文档。相关本地 Python 回归测试 21 项通过。

## 启动与检查

```sh
docker compose --env-file .env --profile core --profile workflow \
  -f deployments/compose/compose.yaml up -d --build
docker compose --env-file .env --profile core \
  -f deployments/compose/compose.yaml ps
```

PostgreSQL 模式下登录 API 必须同时提供 `tenant_slug`、邮箱和密码。当前飞书测试租户的 slug 为 `ipx-feishu-demo-04967fb0`。不可让运行服务使用 PostgreSQL 超级用户。

## 仍需验证与限制

- 已验证飞书 Worker 能读到会话历史，但切换之后尚未由真人再发送一条新消息验证实际回复。
- 当前导入只处理非 smoke 租户，并对同名但不同 UUID 的租户冲突直接停止；其他环境应先 dry-run。旧 SQLite 卷和备份均保留，没有删除。
- 工作流、审批、高风险远端工具及异步摄取尚未在 PostgreSQL 模式做完整端到端验收。
- Compose 默认将 `POSTGRES_PASSWORD` 拼入 DSN；如密码含 `@`、`:`、`/` 等 URL 保留字符，应在 `.env` 中显式设置经过 URL 编码的 `IPX_DATABASE_URL`。
- 文档中的历史阶段记录仍有 SQLite 时代状态；以本页的实际切换记录和当前 Compose 配置为准。
