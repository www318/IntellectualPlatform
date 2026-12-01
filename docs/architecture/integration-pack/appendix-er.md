# Appendix C · ER 图（现状与目标）

> 现状部分只画主链路，完整 85 张表见 [appendix-db-tables.md](appendix-db-tables.md)。
> M1 已创建 `projects` / `execution_runs` / `run_events` 等表；下图 C.2 中仍标为
> "目标"的部分，凡已由 V047/V048 创建的表以 [06-m1-delivery.md](06-m1-delivery.md) 为准，
> 尚未实现的只是对应 API/写入逻辑。

## C.1 现状（已存在）

```mermaid
erDiagram
  tenants ||--o{ users : has
  tenants ||--o{ knowledge_bases : owns
  knowledge_bases ||--o{ documents : contains
  documents ||--o{ document_versions : versions
  documents ||--o{ document_chunks : chunks

  tenants ||--o{ agent_definitions : owns
  agent_definitions ||--o{ agent_runs : executes
  agent_runs ||--o{ agent_run_steps : steps
  agent_runs }o--o| agent_conversations : belongs_to
  agent_conversations ||--o{ agent_messages : messages

  agent_definitions ||--o{ agent_tool_bindings : binds
  tool_definitions ||--o{ agent_tool_bindings : bound
  mcp_servers ||--o{ tool_definitions : exposes
  tool_definitions ||--o{ tool_executions : invoked_as
  agent_runs ||--o{ tool_executions : triggers
  tool_executions ||--o| tool_approvals : requires

  workflow_definitions ||--o{ workflow_definition_versions : versions
  workflow_definition_versions ||--o{ workflow_runs : pinned_by
  workflow_runs ||--o{ workflow_node_runs : nodes

  agent_teams ||--o{ agent_team_runs : runs
  agent_team_runs ||--o{ agent_team_tasks : tasks
  collaboration_runs }o--|| tenants : belongs_to

  tenants ||--o{ devices : owns
  devices ||--o{ device_capabilities : grants
  devices ||--o{ device_requests : logs

  agent_definitions ||--o{ agent_workspaces : owns
  agent_workspaces ||--o{ artifacts : produces
  agent_runs ||--o{ artifacts : produces

  tenants ||--o{ model_usage : meters
```

观察：

- `agent_runs` 是 Agent 执行中心，但没有 `project_id`、`agent_version_id`、`trace_id`。
- `model_usage` 只到租户，无法连到 `agent_runs`。
- `tool_executions` 与 `agent_tool_executions` 两张工具账本没有在图中同时画出；
  它们都挂在 `agent_runs` 上，但字段口径不同。
- `collaboration_runs` 与 `agent_team_runs` 是两套多 Agent 记录。

## C.2 目标增量（草案，未创建）

```mermaid
erDiagram
  tenants ||--o{ projects : owns
  projects ||--o{ agent_conversations : groups
  projects ||--o{ execution_runs : groups
  projects ||--o{ artifacts : groups

  tenants ||--o{ model_providers : owns
  model_providers ||--o{ model_profiles : offers
  tenants ||--o{ harnesses : owns
  model_profiles ||--o{ harnesses : default_for

  agent_definitions ||--o{ agent_versions : versions
  harnesses ||--o{ agent_versions : runs_on
  model_profiles ||--o{ agent_versions : uses

  execution_runs ||--o{ run_events : emits
  agent_runs ||--|| execution_runs : detail
  workflow_runs ||--|| execution_runs : detail
  agent_team_runs ||--|| execution_runs : detail
  collaboration_runs ||--|| execution_runs : detail

  execution_runs ||--o{ cost_records : costs
  pricing_versions ||--o{ cost_records : prices
  model_usage }o--o| execution_runs : attributed_to
  projects ||--o{ budgets : limits
```

约束提醒：

- `execution_runs.id` 与子表 run id 相同，避免改现有 URL。
- `run_events` 的唯一键是 `(tenant_id, run_id, sequence)`。
- `model_usage.run_id` 可空；历史数据保持"未归因"。
- 所有新表都必须启用并强制执行 RLS，策略同上。

## C.3 表数量与迁移

| 状态 | 表数 | 迁移 |
| --- | --- | --- |
| M1 前基线 | 77 | `V001–V046` |
| M1 已应用 | 8 张新表 | `V047–V048` |
| 当前 | 85 | `V001–V048` |
| 待应用 | 3 张（价格/成本/预算） | `drafts/V051` |

不把表拆到 per-domain Schema；`public` + RLS 保持不变。
