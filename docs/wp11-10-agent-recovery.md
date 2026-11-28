# WP11.10 Agent 断点恢复与幂等执行：实测记录

更新：2026-11-28

> **状态更新（2026-11-28 晚）**：本文中"Python API/Worker 仍写共享 SQLite""V015 表不是
> 执行路径的业务数据源""Java/PostgreSQL 与 Python/SQLite 尚未统一"均为**历史状态**。
> 当前 Python 服务的 Compose DSN 全部是 PostgreSQL（Flyway 已到 V024），
> `agent_run_checkpoints` / `agent_tool_executions` / `feishu_message_deliveries`
> 已在业务执行路径上。仍成立的是：多轮 Planner 检查点、Saga 补偿、远端副作用的
> 故障注入与 `UNCERTAIN` 人工核对流程尚未完成。

## 已接入的执行路径

- `POST /api/agent/runs` 在配置 `IPX_TEMPORAL_ADDRESS` 时先持久化 `queued` Run，再以固定 Workflow ID 提交到 `ipx-agent-runs`。独立 `agent-worker` 执行 Activity；`GET /api/agent/runs/{run_id}` 可查询结果。Web 使用的 `/api/knowledge-bases/{kb_id}/agent` 目前仍是同步路径。
- Planner 结果以 `planner:0` 检查点写入后才执行工具。恢复时直接反序列化保存的 Plan，不再次调用 Planner。当前 Planner 只有一个计划轮次；不能据此宣称多轮 LangGraph 节点都已断点恢复。
- 每个计划步骤按 `tenant_id + run_id + step_id` 生成稳定 SHA-256 幂等键。调用前写入 `STARTED`，成功后写入 `SUCCEEDED` 和结果；再次执行同一 Run 时复用结果。工具名或参数摘要不一致则拒绝。远端 MCP 请求带 `Idempotency-Key`；远端业务系统必须自行持久化并执行幂等检查。
- 当远端调用结果不明时记录 `UNCERTAIN`，自动重试停止，等待人工核对。它保护了重复副作用，但不保证 Exactly-once，也不能自动补齐不确定的步骤。
- 飞书回复按事件 ID 保存 `STARTED/SENT/UNCERTAIN` 投递记录。已发送的事件不会再次发；不确定结果停止自动重发，供人工核对。
- Flyway V015 创建 PostgreSQL 的 `agent_run_checkpoints`、`agent_tool_executions`、`feishu_message_deliveries` 并启用 RLS。**当前 Python API/Worker 仍写共享 SQLite**；PostgreSQL 表已迁移并非执行路径的业务数据源。统一数据路径仍是后续必要工程。

## 本地验证

- Flyway 在 Compose 的 PostgreSQL 17 上从 V005 执行到 V015，日志显示成功。
- Temporal、API、MCP Server、Agent Worker 联调：排队 Run 完成，产生 1 个 Planner 检查点和 1 条 `SUCCEEDED` 工具记录；已完成 Run 的 Resume 返回缓存结果。脚本：`scripts/smoke_agent_temporal.py`。
- 停止 Agent Worker 时提交新 Run，随后启动 Worker，Temporal 接管排队任务并完成。该测试验证 Worker 停机期间的持久排队；**未模拟远端有副作用调用执行到一半时崩溃**。
- Python 全量测试 126 项通过；新增测试覆盖结果复用、参数不变性、不确定调用停止重试、飞书同事件去重和 MCP 幂等键请求头。七语言 MCP 一致性测试各 14/14 通过。
- 联调发现并修复了 MCP 服务共享卷 UID 不一致导致的 SQLite 只读错误，以及 MCP SDK 自身 Host 白名单遗漏 Compose 服务名导致的 HTTP 421。

## 当前限制与下一步

1. Java/PostgreSQL 与 Python/SQLite 尚未统一；迁移 Python Repository 和 Feishu 身份映射前，不应把 V015 表称为生产执行存储。
2. 远端业务写操作必须验证 `Idempotency-Key` 与业务事务共同提交；仅传递请求头不足以防重复付款、下单或消息发送。
3. 需要故障注入覆盖“远端已执行、响应丢失、Worker 重启”的真实场景，并建立 `UNCERTAIN` 人工核对与重放授权流程。
4. 多轮 Planner 检查点、DAG 节点状态、Saga 补偿和审批后继续同一 Agent Run 尚未完成。

本地运行：

```bash
docker compose -f deployments/compose/compose.yaml --profile core --profile workflow up -d --build
docker compose -f deployments/compose/compose.yaml exec -T api python - < scripts/smoke_agent_temporal.py
```
