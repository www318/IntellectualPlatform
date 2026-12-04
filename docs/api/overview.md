# API 概览

所有 `/api` 业务路由除注册、登录、配对码兑换和健康检查外均需 `Authorization: Bearer <access_token>`。

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/health` | 存活状态（不触库） |
| GET | `/api/health/ready` | 就绪状态：探测数据库与 schema，失败返回 503 |
| GET | `/api/model-usage` | 租户 LLM 用量报表（管理员，按用途/模型聚合 Token 与延迟） |
| POST | `/api/auth/register` | 创建租户和首位用户 |
| POST | `/api/auth/login` | 登录并获取 24 小时令牌 |
| POST | `/api/auth/pairing-codes` | 已登录端签发一次性手机扫码配对码（120 秒有效） |
| POST | `/api/auth/pairing-codes/redeem` | 手机凭配对码兑换令牌；匿名、单次使用 |
| GET | `/api/auth/me` | 当前用户 |
| POST | `/api/v1/auth/register` | Java Identity 注册企业管理员并返回 Access/Refresh Token |
| POST | `/api/v1/auth/login` | 按企业 slug、邮箱、密码登录 |
| POST | `/api/v1/auth/pairing-codes` | 已登录用户签发一次性手机配对码 |
| POST | `/api/v1/auth/pairing-codes/redeem` | 凭配对码换取完整会话（单次使用） |
| POST | `/api/v1/auth/refresh` | 轮换 Refresh Token；检测重放并撤销整个会话族 |
| POST | `/api/v1/auth/logout` | 撤销 Refresh Token |
| GET | `/api/v1/auth/me` | 以 JWT 租户上下文读取当前用户、角色和权限 |
| GET/POST | `/api/v1/organizations` | 按当前租户列出/创建组织；创建需 `identity:write` |
| POST | `/api/v1/organizations/{orgId}/departments` | 创建部门及可选父部门 |
| GET | `/api/v1/organizations/{orgId}/departments/tree` | PostgreSQL Recursive CTE 查询部门树 |
| PUT | `/api/v1/organizations/departments/{departmentId}/members` | 按企业邮箱设置 owner/manager/member 角色 |
| DELETE | `/api/v1/organizations/departments/{departmentId}/members/{userId}` | 移除部门成员 |
| GET/POST | `/api/v1/knowledge-bases` | 列出当前用户可访问知识库/创建知识库 |
| PUT | `/api/v1/knowledge-bases/{kbId}/members` | 设置知识库成员 viewer/editor/admin 权限 |
| POST | `/api/v1/knowledge-bases/{kbId}/documents` | 登记对象元数据、版本、摄取任务和事务 Outbox 事件 |
| GET/POST | `/api/organizations` | 查询/创建当前租户组织（创建需管理员） |
| GET | `/api/audit-logs` | 查询租户审计记录（管理员） |
| GET/POST | `/api/knowledge-bases` | 列出/创建当前租户知识库 |
| DELETE | `/api/knowledge-bases/{id}` | 删除知识库及文档 |
| GET/POST | `/api/knowledge-bases/{id}/documents` | 列出/上传文档 |
| POST | `/api/knowledge-bases/{id}/uploads/presign` | 创建租户隔离的预签名 RustFS PUT 上传 |
| POST | `/api/documents/{id}/complete` | 校验对象长度与 SHA-256，解析并完成摄取 |
| GET | `/api/documents/{id}/download-url` | 创建 15 分钟有效的预签名下载链接 |
| DELETE | `/api/documents/{id}` | 删除文档 |
| POST | `/api/knowledge-bases/{id}/query` | BM25 + 字符重合度检索，返回答案及引用片段 |
| GET | `/api/agent/tools` | 列出当前可用的显式注册工具 |
| POST | `/api/knowledge-bases/{id}/agent` | 运行带计划和工具调用轨迹的知识 Agent |
| POST | `/api/knowledge-bases/{id}/agent/stream` | 同上，但以 SSE 边跑边推：`run → plan → step_started → step_finished → delta… → answer → done`，失败为 `error`。`delta` 携带答案片段（`text`），`answer` 携带完整答案与引用 |
| POST | `/api/agent/runs` | 启动 Agent Run，可延续用户自己的会话 |
| GET | `/api/agent/runs/{runId}` | 查询持久化运行状态与步骤检查点 |
| GET | `/api/agent/conversations/{conversationId}` | 读取当前用户会话记忆与消息引用 |
| DELETE | `/api/agent/conversations/{conversationId}` | 删除当前用户的一条历史对话，级联清理消息与其运行记录 |
| POST | `/api/mcp` | MCP Streamable HTTP JSON-RPC 初始化、工具列表和工具调用 |
| GET/POST | `/api/tool-registry` | 列出租户内工具目录/注册工具（管理员） |
| GET/POST | `/api/agents` | 列出租户 Agent/创建 Agent（管理员） |
| PUT | `/api/agents/{agentId}/tools/{toolId}` | 绑定或更新 Agent 工具授权 |
| GET/POST | `/api/mcp/servers` | 列出或通过 MCP `initialize`/`tools/list` 注册远端 Server（管理员） |
| POST | `/api/mcp/servers/{serverId}/sync` | 重新发现远端工具 |
| GET | `/api/tool-executions` | 查询当前租户工具执行审计（管理员） |
| GET | `/api/tool-approvals` | 查询审批记录（管理员） |
| POST | `/api/tool-approvals/{approvalId}/decision` | 批准/拒绝；必须由不同于请求人的租户管理员处理 |
| GET/POST | `/api/devices` | 列出/注册本地设备（管理员）；注册同时授权能力并返回设备令牌 |
| PATCH/DELETE | `/api/devices/{id}` | 改名、改平台/工作区/状态；删除即软吊销并断开在线连接 |
| DELETE | `/api/devices/{id}/purge` | 永久删除已吊销设备，级联移除能力授权与调用审计 |
| PUT | `/api/devices/{id}/capabilities` | 用完整集合覆盖本地工具授权（需重新握手） |
| POST | `/api/devices/{id}/token` | 重新配对，取回确定性派生的设备令牌 |
| GET | `/api/devices/{id}/requests` | 设备调用明细：下发审计（参数、状态、错误、耗时），支持 `status`/`limit` |
| GET/POST/DELETE | `/api/feishu/user-mappings` | 管理 Feishu `open_id` 与 IPX 用户、默认知识库映射（管理员） |
| GET/POST/DELETE | `/api/feishu/chat-bindings` | 管理群聊 `chat_id` 与同租户知识库绑定（管理员） |

独立官方 Python MCP SDK 服务监听容器端口 `8104`，MCP endpoint 为 `/mcp`，健康检查 `/health`。该服务使用 Streamable HTTP；内部 IPX 调用需在原始 HTTP body 上计算 HMAC 并携带 tenant/user ID、时间戳及单次 nonce。外部 MCP Client 尚未获得公开接入凭据/API 网关配置。

Feishu Go Connector 的 webhook 路径为 `/webhooks/feishu/events`（默认本机 `:8085`）；接收事件后发布到 RabbitMQ，Python worker 使用用户映射和群聊白名单决定是否调用 Agent。公网上线前需要为 webhook 配置 HTTPS 和飞书应用凭据。所有服务共享同一个 PostgreSQL，可多副本部署。
高风险 MCP `tools/call` 必须在 `params.approver_user_id` 指定同租户的另一位管理员。飞书卡片回调由 Go Connector 的 `/webhook/card-actions` 接收；卡片路径通过数据库 SECURITY DEFINER 函数读取 Java 维护的用户映射，投递使用 outbox。

上传支持可提取文本的 PDF、TXT、Markdown，默认上限 20 MB。扫描件 OCR、Office 文档、异步处理及向量 Embedding 检索尚未实现。问答返回 `mode: extractive`，表示其内容来自检索片段摘录。BM25 是词项检索；字符重合只是中文无分词下的轻量补偿，不等同语义向量检索。

同名文件再次上传会创建新版本并保留旧版本；响应包含 `version` 和 SHA-256 内容校验和。文档当前同步解析，状态为 `indexed`。审计接口仅限租户管理员。

RustFS 直传步骤：先以原文件 SHA-256 调用 presign，浏览器按返回的 `headers` 执行 PUT，再调用 complete。对象键包含 tenant、knowledge base 和 document UUID；服务端重新读取对象验证真实 SHA-256。老的 multipart API 仍保留用于兼容，且同样将原始对象存入 RustFS。

Agent Run 当前使用同步的一步只读知识检索策略，但每次运行、工具参数/结果、状态、用户消息、回答和引用均持久化。会话和运行查询同时按 tenant 与 user 过滤。MCP HTTP endpoint 使用 JSON 响应（不提供 SSE/GET 推送），要求 Bearer Token，校验请求 Origin；当前仅开放只读 `knowledge_search` 工具，并在工具执行时再次验证知识库属于当前租户。
