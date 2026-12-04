# 01 · 现状盘点（Architecture Inventory）

> 目的：把 v2.0 讨论建立在仓库事实之上。以下每一项都可在代码或迁移中定位；
> 设计文档里存在但代码里没有的能力，统一标记为 ⛔。
>
> 本文是 **M1 落地前**的基线。M1 已应用 V047/V048（项目、执行索引、事件表、
> 用量归因），当前表/路由数量与实现状态以
> [06-m1-delivery.md](06-m1-delivery.md) 为准。

## 1. 仓库形态

单仓库（monorepo），不是多仓库服务网格：

```text
services/        Python API / Agent / Worker，Java Identity，Go Gateway，MCP
packages/        领域包（connector_hub、document_intelligence、workflow_ir、context_model）
desktop/         Tauri 2 桌面端（原生 TS）+ Rust 本地运行时
web/             管理端 / Web 工作区（React 19）
deployments/     Compose、Dockerfile、nginx、PostgreSQL 迁移（权威 Flyway）
contracts/       AsyncAPI、JSON Schema、身份 OpenAPI
proto/           Protobuf（目前只有 identity）
engines/         C / C++ / Rust 底层检索内核
tests/           74 个 pytest 模块（另有 conftest）
```

## 2. 运行时拓扑

```mermaid
flowchart LR
  WEB[Web · React 19] --> GW[Gateway · Go]
  DESK[Desktop · Tauri + TS] --> API[FastAPI · Python]
  GW --> ID[Identity · Java]
  GW --> API
  API --> PG[(PostgreSQL 17 · RLS)]
  API --> QD[(Qdrant)]
  API --> ES[(Elasticsearch)]
  API --> FS[(RustFS)]
  API --> MQ[(RabbitMQ)]
  API --> TMP[Temporal]
  API --> DG[device-gateway · Python]
  DG -.WebSocket 出站.-> DESK
  API --> MCP[mcp-server · Python]
  OUT[outbox-relay] --> MQ
  MQ --> ING[ingestion-worker]
  TMP --> W1[agent / approval / workflow / team / connector workers]
```

补充事实：

- **PostgreSQL 是唯一业务数据库**，Flyway 维护 `V001–V046`，运行时只连接不建表。
- **Qdrant / Elasticsearch / RustFS / Redis / Temporal** 都是派生索引、对象存储、缓存或流程历史，不存业务权威数据。
- **事件投递**走事务性发件箱：业务事务只写 `outbox_events`，`outbox-relay` 负责投递、退避和死信。
- **设备通道是出站长连接**：设备主动连 `device-gateway`，服务端不反向拨号。

## 3. 服务与模块清单

| 组件 | 语言 / 框架 | 入口 | 职责 | 状态 |
| --- | --- | --- | --- | --- |
| API | Python / FastAPI | `services/api/main.py` | 173 个端点声明，挂载 Web 静态资源 | ✅ |
| Identity | Java / Spring Boot | `services/identity-java` | 租户、用户、组织、角色、登录、JWT | ✅ |
| Gateway | Go | `services/gateway/main.go` | 反向代理 `/api/v1/auth`、`/api/`；限流与 trace 由 API 侧完成 | 🟡 简版代理 |
| Agent Runtime | Python（进程内库） | `services/agent_runtime/orchestrator.py` | 规划、步骤执行、工具调用、检查点 | ✅ |
| Model Gateway | Python（进程内库） | `services/model_gateway/client.py` | OpenAI 兼容供应商链、Fallback、Token 记账 | ✅ 全局 env 配置 |
| MCP Server | Python | `services/mcp_server/main.py` | 对外 MCP 工具面（知识检索等） | ✅ |
| Device Gateway | Python / FastAPI + WS | `services/device_gateway/server.py` | 设备长连接与本地工具转发 | ✅ |
| outbox-relay | Python | `services/outbox_relay/relay.py` | 事务性发件箱投递 | ✅ |
| ingestion-worker | Python | `services/ingestion_worker/worker.py` | 解析、分块、索引、对账 | ✅ |
| connector_hub | Python 包 + worker | `services/connector_hub`、`packages/connector_hub` | 六类数据源连接器、OAuth、同步 | ✅ |
| Feishu connector | Go 入口 + Python worker | `services/feishu-connector`（验签/WS/入队）、`services/feishu_connector`（去重/业务/回写） | 事件、卡片、审批回调 | ✅ 流水线：Go 生产 `ipx.feishu.events`，Python 消费；不是双实现 |
| Workflow | Python + Temporal | `services/workflow_engine` | DAG 编译、节点执行、补偿 | ✅ |
| Agent Team | Python + Temporal | `services/team` | 多 Agent 协作运行 | 🟡 与 collaboration 重叠 |
| Collaboration | Python（DB / Temporal 双模式） | `services/api/routers/collaboration*.py` | 协作 run 状态机 | ⚠️ 两套状态持有者 |
| Approval workflow | Python + Temporal | `services/approval_workflow` | 高风险工具审批与恢复 | ✅ |
| Skill Engine | Python | `services/skill_engine/service.py` | 技能 CRUD、版本、候选 | ✅ |
| Tool Runtime | Python | `services/tool_runtime/runtime.py` | 内置工具执行与契约 | ✅ |
| Retrieval | Python + Rust 内核 | `services/retrieval_api/pipeline.py`、`engines/rust-executor` | 混合检索、融合、重排 | ✅（Rust 经 ctypes） |
| Web | React 19 + Vite | `web/src` | 工作区、管理台、工作流画布 | ✅ |
| Desktop | Tauri 2 + 原生 TS | `desktop/src/main.ts` | 工作台、任务、对话、知识、工作空间、六个管理页 | ✅ |
| 可选组件 | Compose profiles | `deployments/compose/compose.yaml` | Kafka、Debezium、LiteLLM、n8n、Prometheus、OTel、MinerU/Docling | 🟡 默认关闭 |

> 说明：`agent_runtime`、`model_gateway`、`skill_engine`、`tool_runtime` 是 API / Worker
> 进程内的库，不是独立部署单元。把它们当成"服务"会误判边界。

## 4. API 面

- 路由文件：23 个业务 router（另有 `__init__.py`、`common.py`、`models.py`）。
- 端点声明：**173**；OpenAPI 快照中 **132 paths / 171 operations**（部分端点不在 schema 中）。
- 双前缀别名：`/v1/workflows...` 与 `/api/v1/workflows...` 指向同一处理函数。
- 执行相关端点（现状）：
  - `POST /api/agent/runs`、`GET /api/agent/runs/{id}`、`POST /api/agent/runs/{id}/resume`
  - `POST /api/knowledge-bases/{kb_id}/agent/stream`（唯一 SSE 端点）
  - `POST/GET /api/v1/workflows`、`.../{id}/versions`、`.../{id}/runs`、`GET .../runs/{run_id}`
  - `GET /api/tool-approvals`、`POST /api/tool-approvals/{id}/decision`
  - `GET /api/model-usage`
- 没有的端点：统一 run 查询、run 事件流（带游标）、trace、cost、harness、projects。
- 完整明细见 [appendix-api-routes.md](appendix-api-routes.md)；OpenAPI 快照见
  `contracts/openapi/ipx-api-v1.json`。

## 5. 数据库面

- 39 个迁移文件（`V001–V046`，其中 `V006–V012` 不存在，Flyway 允许跳号）。
- **77 张表**，全部在 `public` schema，靠 `tenant_id + RLS` 隔离，没有 per-domain schema。
- 迁移在两处重复：`deployments/postgres/migrations` 与
  `services/identity-java/src/main/resources/db/migration`。当前 diff 一致，由
  `scripts/sync_migrations.sh` 从前者同步；但 CI 尚未强制校验，手改 Java 副本仍可能漂移。
- 关键表族：

| 族 | 表 |
| --- | --- |
| 身份/组织 | `tenants` `users` `organizations` `departments` `roles` `permissions` `user_roles` `role_permissions` `api_keys` `refresh_sessions` `audit_logs` |
| 知识 | `knowledge_bases` `documents` `document_versions` `document_chunks` `document_acl` `ingestion_jobs` `entities` `entity_relations` `facts` `fact_evidence` |
| Agent | `agent_definitions` `agent_runs` `agent_run_steps` `agent_tool_bindings` `agent_run_checkpoints` `agent_conversations` `agent_messages` `agent_memories` |
| 工具/MCP | `mcp_servers` `tool_definitions` `tool_executions` `agent_tool_executions` `tool_approvals` |
| 工作流 | `workflow_definitions` `workflow_definition_versions` `workflow_runs` `workflow_node_runs` |
| 协作 | `collaboration_runs` `agent_teams` `agent_team_members` `agent_team_runs` `agent_team_tasks` |
| 用量 | `model_usage`（只有 purpose/model/tokens/latency/status，**没有 run_id**） |
| 工作区/交付物 | `agent_workspaces` `artifacts` `artifact_events` |
| 设备 | `devices` `device_capabilities` `device_requests` |
| 事件 | `outbox_events` `feishu_outbox_events`（事务性发件箱，不是执行事件存储） |

完整清单见 [appendix-db-tables.md](appendix-db-tables.md)。

### 关键缺口（数据库）

| 缺口 | 影响 |
| --- | --- |
| 没有 `projects` / `project_id` | Workspace 的"选择项目"无法实现；Run 无法按项目归档 |
| 没有 `harnesses` / `model_providers` / `model_profiles` | 专业工作台无法配置、比较 Harness；模型仍是全局 env |
| 没有 `agent_versions` | Agent 修改不可追溯，Run 无法绑定定义版本 |
| 没有执行事件表 / trace / span | Trace Explorer、Live Observatory、Replay 没有数据源 |
| `model_usage` 无 `run_id` / 无价格版本 | 无法按 Run 汇总 Token 与费用 |
| `tool_executions` 与 `agent_tool_executions` 双账本 | 工具调用统计会出现两个口径 |
| 没有 pricing / cost / budget 表 | Token & Cost 页只能展示 Token，不能展示费用 |

## 6. 契约面

| 契约 | 状态 | 说明 |
| --- | --- | --- |
| `contracts/asyncapi/ipx-events.v1.yaml` | ✅ | 领域事件 topic + EventEnvelope |
| `contracts/json-schema/event-envelope.v1.json` | ✅ | `tenant_id + event_type + aggregate_id + aggregate_version` 幂等 |
| `contracts/events/document.*.schema.json` | ✅ | 文档流水线事件（自有 `id/type/data` 形状） |
| `contracts/json-schema/workflow-ir.v1.json` | ✅ | 工作流定义 |
| `contracts/json-schema/mcp-server-manifest.v1.json` | ✅ | MCP 清单 |
| `contracts/json-schema/skill-manifest.v1.json` | ✅ | 技能清单 |
| `contracts/openapi/identity-v1.yaml` | ✅ | 身份 API |
| 全量 OpenAPI | 🟡 本包新增快照 | 之前只有身份部分，API 全量从未落盘 |
| 执行事件 Schema / Proto | 🟡 本包新增草案 | 运行时尚未产生或持久化这些事件 |

> 注意：文档流水线事件使用 `id/type/occurred_at/data`，与 EventEnvelope 的
> `event_id/event_type/payload` 并不统一。本包不强行改老事件，但新执行事件必须用
> EventEnvelope，后续再收敛旧 Schema。

## 7. 前端现状

| 端 | 技术 | 结构 | 与 v2.0 的差距 |
| --- | --- | --- | --- |
| Web | React 19 + Vite，28 个 tsx | `App.tsx` 单页工作区 + `AdminWorkspace` 管理台；工作流画布是自研 SVG，不是 React Flow | 与"专业工作台"重合但信息架构不同 |
| Desktop | Tauri 2 + 原生 TS，无 React | `main.ts` 约 3950 行；14 个视图；Monaco / xterm 按需加载 | 没有模式切换、没有路由前缀、侧栏是 13 项平铺 |
| Desktop 运行时 | Rust | `desktop/runtime` | 只读设备工具通道，本地工具执行可用 |

**重要事实**：v2.0 文档建议 `React + React Router + React Flow + ECharts`，
当前 Desktop 一个都没有（Web 也不是 React Flow）。因此"双工作区"与"前端框架迁移"
必须拆成两个任务；把两者绑定会让模式切换被数周的重写阻塞。

## 8. 测试与质量基线

- 74 个 pytest 模块，覆盖身份、ACL、摄取、检索、Agent、审批、工作流、设备、桌面运行时。
- `docs/progress.md` 记录最近一次全量：**670 passed, 2 skipped**（2026-11-30）。
- Web / Desktop 有 TypeScript 类型检查与 Vite 构建；Desktop 无 UI 自动化测试。
- 契约测试：`tests/test_contracts.py` 校验 JSON Schema / AsyncAPI 基本结构。

## 9. 与既有架构文档的偏差（需纠正）

| 既有表述 | 实际 |
| --- | --- |
| `docs/engineering-baseline.md` 写 "Retrieval · Rust 服务（gRPC）" | 实际是 Python 检索流水线；Rust 内核经 `services/api/native.py` ctypes 调用，没有 Rust gRPC 服务 |
| 写 "Gateway 做限流、trace 传播" | Go 网关只有反向代理与路径校验；限流/计量在 FastAPI ASGI 中间件 |
| `docs/architecture/overview.md` 写 "按业务边界演进为服务" | 部分模块仍是进程内库（agent/model/skill/tool） |
| v2.0 文档写 "Rust Backend 统一管理" | 现状执行内核是 Python；没有 Rust 业务后端 |
| v2.0 文档写 "PostgreSQL 按领域分 Schema" | 现状单 `public` + RLS；拆分需要同时改 Java/Python 连接与 Flyway |
| v2.0 文档写 "React + React Flow" | Desktop 是原生 TS；Web 是 React 但画布自研 |

这些偏差不是错误，而是"目标 vs 现状"。本包的任务清单以此为准。
