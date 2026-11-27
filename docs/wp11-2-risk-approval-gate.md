# WP11.2 工具风险与审批门禁

2026-11-28

## 当前代码

- SQLite 工具目录加入 `risk_level`（LOW、MEDIUM、HIGH、CRITICAL）。新发现的远端 MCP 工具默认 HIGH，内置只读 `knowledge_search` 为 LOW；旧数据库的远端工具升级为 HIGH。
- `/api/mcp` 执行前按工具风险与 Agent 绑定计算审批要求。HIGH/CRITICAL 即使绑定未勾选审批，仍只生成 `waiting_approval` 执行记录，不调用远端 MCP。
- 审批快照 SHA-256 覆盖 tenant、请求人、Agent、工具 ID 和规范化参数。管理员决策时再次核对，修改任一字段会返回 409。
- 独立官方 MCP SDK 服务再次查询绑定和风险，拒绝高风险工具直接调用。当前该服务仅暴露只读工具；将其风险改为 HIGH 后也会拒绝调用。
- 审批决策使用 `status='pending'` 条件更新；批准操作先提交占用状态，再调用可能产生副作用的远端工具。重复审批回调返回 409，避免同一次操作并发派发两次。远端调用结果不确定时保持失败/运行状态供人工核对，不自动重试写操作。

## 尚未形成的闭环

现有审批管理 API 可批准并执行远端工具，但尚未由 Temporal Signal/Activity 驱动。独立 MCP SDK 服务目前对高风险调用一律拒绝，尚无一次性审批凭证兑换和消费；没有 LangGraph Tool Node、飞书审批卡片、Java 审批 API 或 PostgreSQL 工具注册表。因此不能声称 WP11.2 已实现 Temporal 恢复执行与 MCP 高风险工具二次授权通过的完整链路。下一步需将审批结果持久化为一次性 grant，绑定快照摘要和执行 ID，并由执行 Activity 消费，处理超时、服务重启及重复 Signal。
