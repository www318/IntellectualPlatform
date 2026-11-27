# WP11.3 飞书审批卡片实施状态

2026-11-28

## 当前可用代码路径

1. Python MCP API 对需要审批的工具调用要求 `params.approver_user_id`，并验证审批人是同租户的另一位管理员；审批快照固定租户、发起人、Agent、工具和参数。
2. Python Feishu worker 每五秒扫描尚未投递的待审批记录，通过 `feishu_user_mappings` 找到指定审批人的 Open ID，发送脱敏交互卡片，并在 `feishu_approval_cards` 保存飞书消息 ID。卡片展示工具、风险等级、过期时间和脱敏后的参数。
3. Go Connector 增加 `/webhook/card-actions`，按现有飞书签名/解密规则验证回调，持久写入 RabbitMQ 后快速回复。
4. Worker 从可信回调的 `event.operator.open_id` 识别点击者，确认他与审批记录指定的管理员一致，再向已有审批决策 API 提交同意或拒绝。审批 API 进一步检查管理员身份、租户、参数快照与 Agent 工具授权。批准操作在远端调用前原子占用审批状态，避免重复点击并发执行两次。

## 尚未解决的集成问题

- 此路径依赖 Python API 的 SQLite 身份与工具目录。Java `feishu_user_bindings` 和 PostgreSQL Inbox/Outbox 仍未成为消息/审批的事实来源；Java/PostgreSQL 与 Python/SQLite 的双路径问题依旧存在。
- Temporal `ApprovalWorkflow` 仍是独立 Worker，没有接入审批创建、Signal 和工具执行 Activity。批准后由 API 直接调用工具，不能宣称故障后自动恢复。
- 未有真实飞书应用、HTTPS 回调、RabbitMQ 和 Docker 多容器联调。卡片 JSON、签名、授权与发送逻辑已经通过本地测试，但线上事件结构需以真实飞书回调再次验收。
- 动态 MCP Server 注册、发现、Schema 与 Agent 绑定已有基础接口；版本升级管理、密钥保险库、多语言服务联调和完整失败重试仍待完成。

配置飞书卡片回调：`https://你的域名/webhook/card-actions`。需要将这个地址经 HTTPS 反向代理转发到 Go Connector 的 8085 端口。
