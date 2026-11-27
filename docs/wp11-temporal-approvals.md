# WP11 Temporal 审批工作流实施记录

2026-11-28

## 当前实现

`services/approval_workflow/workflow.py` 定义 `ApprovalWorkflow`。它以审批 ID、租户、工具执行 ID、参数 SHA-256 摘要和超时秒数启动，在 Temporal 中等待 `APPROVED` 或 `REJECTED` Signal；不匹配的参数摘要不会改变工作流状态。独立 worker 监听 `ipx-approvals` 队列。Compose 中的 `/api/mcp` 先启动工作流再登记待审批操作，决策 API 发送 Signal；Activity 从持久化参数快照执行工具，并记录结果和审计。重复决策不能再次执行同一条审批。

现有 Python 工具审批表增加了参数摘要；创建审批时保存规范化 JSON 的 SHA-256，审批决策前重新计算并比较。参数被修改时返回 409，阻止通过审批后执行被替换的参数。

开发环境运行：

```bash
docker compose --profile workflow up -d --build
```

Temporal UI：`http://localhost:8233`。`services.approval_workflow.client` 提供本地操作 CLI，可用于启动和发送 Signal；它不是对外审批 API，不能代替 Java 权限校验。

## 验收边界

2026-11-28 本地 Compose 实测：Flyway 已连接 PostgreSQL 并成功迁移；Temporal、API、审批 Worker 启动后，通过 `/api/mcp` 创建 HIGH 风险工具审批，指定另一位租户管理员批准，Temporal Activity 按原始参数快照执行知识检索，工具执行状态变为 `completed`。测试入口为 `python -m services.approval_workflow.smoke`，在 API 容器内执行。另一次测试在 `waiting_approval` 期间重启 `approval-worker`，审批后仍完成执行。真实飞书收发、Java/PostgreSQL 与 Python/SQLite 身份统一仍需单独验收。外部写操作在远端调用结果不确定时不自动重试，必须人工核对，避免重复副作用。
