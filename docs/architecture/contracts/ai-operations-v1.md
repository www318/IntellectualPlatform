# IPX AI Operations Contracts v1（草案）

> 状态：草案，等待评审。
> 日期：2026-11-30
> 关联盘点：[IPX Architecture Inventory](../ipx-architecture-inventory.md)
> 配套文件：
> - [schema-v1.sql](schema-v1.sql)：最小 PostgreSQL DDL 草案（未加入 Flyway）
> - [openapi-v1.yaml](openapi-v1.yaml)：最小 REST/SSE 契约
> - [execution-event-v1.schema.json](execution-event-v1.schema.json)：统一事件信封

---

## 1. 目标与范围

本契约只解决 AI Operations 的**最小公共底座**：

1. **Project**：Workspace 与 Professional 共用的项目上下文。
2. **Run**：统一执行索引，作为事件、用量、成本的唯一锚点。
3. **Harness**：版本化的执行框架注册表，Run 可绑定不可变版本。
4. **Execution Event / Trace**：统一事件信封、断线续读、Trace/Span 查询。
5. **Usage / Cost**：一份 Token 与成本账本，两个工作区共用。

不在 v1：

- Replay、Fork Run、Benchmark、Experiment。
- Agent 版本化（`agent_versions`），但 Run 预留 `agent_id`，后续加 `agent_version_id`。
- Model Provider Registry 的完整 CRUD；v1 只有价格版本与用量。
- WebSocket、多币种、预算告警、事件冷热分层。
- 任何现有执行表的破坏性改造。

---

## 2. 核心决策

| 决策 | 选择 | 理由 |
|---|---|---|
| 统一 Run 的形态 | 新建 `runs` 权威表，不做 UNION 视图 | 事件、用量、成本需要真实外键；视图无法稳定锚定 |
| 存量 Run | 保留原表，增加可空 `run_id` 反向关联 | 避免重写 Agent/Workflow 执行器与历史数据 |
| 新执行是否双写 | 新 Run 一律先写 `runs`，明细表通过 `run_id` 关联 | 从第一天保证统一查询与账本 |
| Project | 新增 `projects`，在对话与产物上增加可空 `project_id` | 不阻塞存量数据，逐步回填 |
| Harness | 两表：`harnesses` + `harness_versions` | 配置变更必须可追溯，Run 绑定版本 |
| 事件 | `execution_events` 追加表 + JSONB payload | 演进快、可按 run/seq 重放与 SSE 续读 |
| Trace | `trace_spans` 作为事件流的查询投影 | 事件是事实源，Span 便于时间线与聚合查询 |
| 成本 | `usage_records` → `model_prices` → `cost_records` | 一条 usage 只产生一条成本，避免两套账 |
| API 前缀 | 延续现有 `/api`，不使用 `/api/v1` | 与 Python API 现状一致；Java Identity 的 `/api/v1` 保持不变 |
| 分页 | `limit` + `before`；事件用 `after_seq` | 与现有 `limit` 风格一致，事件支持续读 |

---

## 3. 实体关系

```text
tenants
  ├─1:N─ projects ─1:N─ runs ─1:N─ execution_events
  │                        ├─1:N─ trace_spans
  │                        ├─1:N─ usage_records ─1:1─ cost_records
  │                        ├─N:1─ harness_versions ─N:1─ harnesses
  │                        ├─N:1─ agent_definitions
  │                        └─N:1─ workflow_definition_versions
  ├─1:N─ agent_conversations (project_id 可空)
  └─1:N─ artifacts           (project_id 可空)

runs.source_table/source_id  → 存量 agent_runs / workflow_runs / collaboration_runs / agent_team_runs
runs.parent_run_id           → Replay/Fork 的预留字段（v1 不启用）
```

关键约束：

- 所有新表带 `tenant_id` 并启用 RLS。
- `runs` 的 `(tenant_id, id)` 唯一，事件/用量/成本用复合外键保证租户一致。
- `project_id`、`harness_version_id` 等可空，但一旦写入必须属于同一租户。
- 项目不物理删除，只 `status=archived`；避免级联清空 Run 与账本。

---

## 4. Schema 摘要

完整 DDL 见 [schema-v1.sql](schema-v1.sql)。表与关键字段：

| 表 | 作用 | 关键字段 |
|---|---|---|
| `projects` | 项目根 | `tenant_id`、`name`、`slug`、`status`、`owner_user_id` |
| `harnesses` | Harness 身份 | `name`、`status`、`current_version` |
| `harness_versions` | 不可变版本 | `version`、`adapter`、`capabilities`、`config`、`status` |
| `runs` | 统一执行索引 | `kind`、`status`、`project_id`、`harness_version_id`、`trace_id`、`parent_run_id` |
| `execution_events` | 追加事件 | `run_id`、`seq`、`event_type`、`trace_id`、`span_id`、`payload` |
| `trace_spans` | Trace 投影 | `trace_id`、`span_id`、`parent_span_id`、`kind`、`duration_ms` |
| `usage_records` | 用量 | `provider`、`model`、`prompt_tokens`、`completion_tokens`、`occurred_at` |
| `model_prices` | 价格版本 | `provider`、`model`、`currency`、`effective_from`、`effective_to` |
| `cost_records` | 成本账本 | `usage_id`（唯一）、`price_id`、`total_cost` |

存量集成：

```sql
ALTER TABLE agent_runs         ADD COLUMN run_id UUID;
ALTER TABLE workflow_runs      ADD COLUMN run_id UUID;
ALTER TABLE collaboration_runs ADD COLUMN run_id UUID;
ALTER TABLE agent_team_runs    ADD COLUMN run_id UUID;

ALTER TABLE agent_conversations ADD COLUMN project_id UUID;
ALTER TABLE artifacts           ADD COLUMN project_id UUID;
```

这些列在 v1 不加强制外键；回填与清理后再以 `NOT VALID` → `VALIDATE` 的方式补约束，避免锁表。

---

## 5. Run 生命周期

```text
queued → running → succeeded
                 ├→ failed
                 ├→ waiting_approval → running
                 └→ cancelled
```

- `kind`：`agent` / `workflow` / `collaboration` / `team` / `harness`。
- 新执行创建时必须且只能绑定 `agent_id`、`workflow_version_id`、`harness_version_id` 之一。
- `trace_id` 在 Run 创建时生成，整条执行链复用。
- `runs.result` 只存摘要；大产物进入 Artifacts，用 `artifact.created` 事件关联。
- `parent_run_id` 为 Replay/Fork 预留，v1 不写入。

---

## 6. 事件模型

事件信封由 [execution-event-v1.schema.json](execution-event-v1.schema.json) 定义。核心字段：

- `schema_version`：固定 `1.0`，破坏性变更才升级。
- `event_id`、`run_id`、`seq`：`seq` 在单个 run 内单调递增。
- `type`：v1 事件类型：
  - `run.started` / `run.status_changed` / `run.completed` / `run.failed` / `run.cancelled`
  - `span.started` / `span.finished`
  - `model.call.started` / `model.call.finished`
  - `tool.call.started` / `tool.call.finished`
  - `approval.requested` / `approval.resolved`
  - `artifact.created`
- `trace_id` / `span_id` / `parent_span_id`：与 W3C Trace Context 兼容的字符串。
- `actor`：user / agent / tool / system。
- `payload`：类型相关业务数据；`attributes` 放通用维度（model、provider、node_id）。

写入与读取：

1. 执行器为每个事件分配 `seq`，先写 `execution_events`，再推送 SSE。
2. `UNIQUE(run_id, seq)` 负责去重；重复投递返回已有事件。
3. `trace_spans` 由消费者根据 `span.*` 事件做 upsert，作为查询投影。
4. SSE 使用 `id=<seq>`、`event=<type>`、`data=<信封 JSON>`；支持 `Last-Event-ID`。
5. 事件保留策略在 v1 不实现，建议生产环境先按 90 天热数据评估。

---

## 7. API 契约

完整定义见 [openapi-v1.yaml](openapi-v1.yaml)。

| 方法 | 路径 | 作用 | 权限 |
|---|---|---|---|
| GET/POST | `/api/projects` | 列出/创建项目 | `project.read` / `project.write` |
| GET/PATCH | `/api/projects/{project_id}` | 详情/更新/归档 | `project.read` / `project.write` |
| GET | `/api/runs` | 统一执行列表 | `run.read` |
| POST | `/api/runs` | 创建并启动执行 | `run.create` |
| GET | `/api/runs/{run_id}` | Run 详情 | `run.read` |
| POST | `/api/runs/{run_id}/cancel` | 取消执行 | `run.cancel` |
| GET | `/api/runs/{run_id}/events` | 分页读取事件 | `run.read` |
| GET | `/api/runs/{run_id}/events/stream` | SSE 订阅 | `run.read` |
| GET | `/api/runs/{run_id}/trace` | Trace Spans | `trace.read` |
| GET/POST | `/api/harnesses` | 列出/创建 Harness | `harness.read` / `harness.manage` |
| GET/POST | `/api/harnesses/{id}/versions` | 列出/发布版本 | `harness.read` / `harness.manage` |
| GET | `/api/analytics/usage` | Token 聚合 | `cost.read` |
| GET | `/api/analytics/cost` | 成本聚合 | `cost.read` |

约定：

- 所有字段 `snake_case`；时间 ISO 8601 UTC。
- 列表响应 `{ items: [...] }`；Run 列表带 `next_before`，事件带 `next_seq`。
- 错误统一 `{ detail, code? }`。
- `POST /api/runs` 支持 `Idempotency-Key`，重复键返回同一 Run。
- SSE 首次连接可用 `after_seq`，重连优先 `Last-Event-ID`。
- 不提供物理删除项目的 API；归档用 `PATCH status=archived`。
- `slug` 可省略，由服务端按 `name` 生成；同一租户内唯一，冲突返回 409。
- 创建 Harness 时在同一事务内写入 `version=1`，`current_version` 才有意义。
- DDL 依赖 PostgreSQL 15+ 的复合外键 `ON DELETE SET NULL (column)` 语法；当前 Compose 为 PostgreSQL 17。

---

## 8. 成本与用量

```text
model_gateway / agent_runtime
        │ 写入
        ▼
usage_records ──(provider, model, occurred_at)──► model_prices
        │                                              │
        └──────────────► cost_records ◄────────────────┘
```

- `usage_records` 记录事实：token、延迟、状态、来源。
- `model_prices` 按 `effective_from` 版本化；改价不回溯已生成成本。
- `cost_records.usage_id` 唯一：同一笔用量只允许一条成本。
- `project_id` 在 usage 与 cost 上冗余，支持项目级聚合，不依赖 join 链。
- 价格维护权限归属 `cost.read` 之外的独立管理权限，待 P1 再定。

---

## 9. 兼容与回填（Phase 2）

本契约**不执行**历史回填。评审通过后按以下顺序：

1. 以 `V047__ai_operations_core.sql` 应用 DDL。
2. 为 `agent_runs`、`workflow_runs` 回填 `runs`：
   - `agent_runs.question → runs.input.question`
   - `agent_runs.answer → runs.result.answer`
   - `status/created_at/updated_at` 直接映射；存量大写状态（如 `RUNNING`）统一映射为契约中的小写值
   - `kind='agent'`，`source_table='agent_runs'`，`source_id=agent_runs.id`
3. 回写 `agent_runs.run_id`；Workflow 同理。
4. `collaboration_runs` 与 `agent_team_runs` 的字段映射单独评审后再回填。
5. 回填完成后，以 `NOT VALID` 外键 + 后台 `VALIDATE CONSTRAINT` 补约束。
6. 新执行器从第一天写 `runs`；旧执行器在过渡期双写或由适配层补写。

回填必须在可重复执行的脚本中完成（`ON CONFLICT` + `WHERE run_id IS NULL`），并先在 staging 验证行数与抽样。

---

## 10. 迁移与上线步骤

1. **契约评审**：确认本文件、DDL、OpenAPI、事件 Schema。
2. **身份源决策**：确认 Python `auth` 还是 Java Identity 为权威；契约本身不依赖，但权限种子需要唯一角色源。
3. **DDL 评审**：重点检查复合外键、RLS、索引与锁表风险。
4. **staging 应用**：重命名为 `V047`，跑 Flyway，验证 RLS 与回滚方案。
5. **回填**：按 Phase 2 执行，核对 Run 总数与抽样字段。
6. **API 实现**：先只读（projects/runs/events/trace/analytics），再开放 `POST /api/runs`。
7. **Desktop**：先接 Run 列表与 SSE；Professional 的 Trace/Analytics 页面后续接入。
8. **观测**：为事件写入延迟、SSE 断线率、成本归集缺口建指标。

---

## 11. 待确认问题

1. **身份权威源**：Python 与 Java 双栈必须二选一；否则新权限表会出现两套角色来源。
2. **事件保留**：90 天热数据是否足够？是否需要按月分区？
3. **成本币种**：v1 默认 USD；租户级币种还是全局币种？
4. **Harness 适配器清单**：v1 先接内置 Agent Runtime，还是同时接 OpenHands/Codex？
5. **Agent 版本化**：是否在 v1.1 立即补 `agent_versions`，还是先允许 Run 只绑定 `agent_id`？
6. **Run 双写**：旧执行器过渡期由执行器双写，还是由 API 适配层补写？

---

## 12. 评审清单

- [ ] `runs` 作为权威表、存量表加 `run_id` 的方向确认。
- [ ] `projects` 作为 Workspace 领域根确认。
- [ ] Harness 两表版本化模型确认。
- [ ] 事件信封字段与事件类型确认。
- [ ] `usage_records` → `cost_records` 单账本确认。
- [ ] 权限代码与系统角色授权范围确认。
- [ ] 回填范围只含 agent/workflow，collaboration/team 延后确认。
- [ ] 确认本契约不包含 Replay/Benchmark/Experiment。
