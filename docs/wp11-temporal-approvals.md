# WP11 Temporal 审批工作流实施记录

2026-11-28

## 当前实现

`services/approval_workflow/workflow.py` 定义 `ApprovalWorkflow`。它以审批 ID、租户、工具执行 ID、参数 SHA-256 摘要和超时秒数启动，在 Temporal 中等待 `APPROVED` 或 `REJECTED` Signal；不匹配的参数摘要不会改变工作流状态。独立 worker 监听 `ipx-approvals` 队列。

现有 Python 工具审批表增加了参数摘要；创建审批时保存规范化 JSON 的 SHA-256，审批决策前重新计算并比较。参数被修改时返回 409，阻止通过审批后执行被替换的参数。

开发环境运行：

```bash
docker compose --profile workflow up -d --build
```

Temporal UI：`http://localhost:8233`。`services.approval_workflow.client` 提供本地操作 CLI，可用于启动和发送 Signal；它不是对外审批 API，不能代替 Java 权限校验。

## 验收边界

当前只完成可独立启动的持久等待工作流骨架。`/api/mcp` 已有审批记录和参数快照，飞书卡片发送与回调路径也已加入 Python/SQLite 开发链路；待审批工具执行尚未托管给 Temporal。因此 Agent 无法在本版本中经 Temporal 暂停并恢复高风险工具调用；真实服务重启后的恢复效果也尚未验证。后续需把审批快照、Java 授权、Temporal Signal、工具执行 Activity、飞书卡片回调和审计事务接成同一条链路，并在 PostgreSQL 中记录唯一事件 ID 和不可变参数摘要。
