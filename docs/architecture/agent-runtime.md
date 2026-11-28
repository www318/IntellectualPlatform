# Agent Runtime 当前实现

更新日期：2026-11-29
状态：与当前代码一致；本文取代早期 WP08 中「SQLite 测试适配、只有确定性单工具」
的描述。

## 1. 组成

| 模块 | 职责 |
|---|---|
| `services/api/routers/agent.py` | Agent 运行/会话/工具绑定的 HTTP 入口 |
| `services/agent_runtime/planner.py` | LLM 规划器 + 确定性规划器回退 |
| `services/agent_runtime/orchestrator.py` | 计划执行、跨步骤取值、参数校验、审批门控 |
| `services/agent_runtime/execution.py` | 内置/远端工具执行、幂等与结果回填 |
| `services/agent_runtime/mcp_gateway.py` | 远端 MCP 端点注册、探活、熔断、工具同步 |
| `services/agent_runtime/remote_mcp.py` | Streamable HTTP JSON-RPC 客户端 |
| `services/mcp_server` | 独立 MCP Server（knowledge_search 等） |
| `services/approval_workflow` | Temporal 审批 Workflow、Activity、Agent Worker |

## 2. 请求生命周期

```text
POST /api/knowledge-bases/{id}/agent
  → JWT 验签，校验知识库属于当前租户
  → 创建/复用 conversation；插入 agent_run + user message
  → Planner
       配置 IPX_CHAT_* 且 IPX_PLANNER_MODE != deterministic → LLM 规划
       否则 / 解析失败 → 确定性规划
  → 按步骤执行：
       只读内置工具 → knowledge_search
       远端 MCP → initialize / tools/list 校验 / tools/call
       高风险工具 → 暂停，等待 Temporal 审批 Signal
  → 每一步写 agent_run_steps（参数、结果、状态、错误）
  → 写 assistant message + citations + 终态
  → 返回 run_id、conversation_id、plan、answer、citations
```

## 3. 持久化

PostgreSQL（V017 起）保存：

- `agent_conversations`：租户、用户、知识库、标题；
- `agent_runs`：问题、状态、答案、创建者；
- `agent_run_steps`：有序工具调用、参数、结果、状态；
- `agent_messages`：user/assistant/tool 消息与引用，按会话内单调序号排序；
- `tool_executions` / `tool_approvals`：工具审计与审批快照；
- `agent_tool_bindings`：Agent ↔ 工具绑定，含 `requires_approval`。

全部表启用 RLS，查询必须带租户上下文；不再有 SQLite 业务路径。

## 4. 工具安全

- 工具必须在 `tool_definitions` 注册并绑定到 Agent，未注册工具不会执行。
- 输入按 JSON Schema 校验（类型、required、enum、pattern、数值边界、
  `additionalProperties`）。
- 跨步骤参数取值支持 `{{step.field}}` 与 `{step.field}`，只从已完成的
  结构化结果中回填；模型幻觉参数在计划阶段丢弃。
- 高风险工具（`risk_level` + `requires_approval`）在执行前暂停，审批快照
  包含工具、参数摘要、租户/用户/Agent；参数被篡改时拒绝执行。
- 远端 MCP 调用使用签名上下文（HMAC 覆盖 tenant/user/agent/approval），
  服务端拒绝参数冒充 Agent。

## 5. 可靠性

- 每一步有幂等键 `(tenant, run, step)`；Activity 重投不会重复产生外部副作用。
- Temporal `ipx-agent-runs` 队列承载长运行；Worker 重启后可从检查点恢复。
- 审批使用 `wait_condition` + Signal，超时返回 `EXPIRED`。
- 远端工具连续失败触发熔断（Redis 共享状态）；失败步骤按策略重试或标记失败。
- 运行记录持久化，API 可查询 run、steps、conversation 历史。

## 6. 当前边界

- 规划器是「单轮计划 + 逐步执行」，不是任意循环的 LangGraph 图。
- 记忆是会话消息与运行历史；没有长期语义记忆/向量记忆。
- 审批后的外部写操作依赖远端工具自身幂等，平台只保证调用级幂等。
- 飞书多轮会话已接入，但真实飞书应用联调仍需要凭据与公网回调。
