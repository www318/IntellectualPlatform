# IPX Architecture Inventory（A01–A07）

> 盘点日期：2026-11-30
> 范围：当前工作树中的 IPX 仓库（Desktop、Python 服务、PostgreSQL 迁移、部署配置）
> 方法：静态代码与迁移审阅，不连接实际数据库；未做运行时探测
> 说明：`desktop/src/views` 的六个管理页正在另一条开发线上收尾，本文按当前快照记录；部分计数为静态扫描结果，运行时以实际注册为准

---

## 0. 结论摘要

1. **IPX 已具备完整度较高的 Workspace / Intelligence 底座**：租户与 RLS、知识库与切块、混合检索、对象存储、Agent/MCP/工具审批、Workflow 版本与 Temporal 执行、Artifacts、设备通道、SSE 流式回答都已落地。
2. **AI Operations 的核心缺口是 Harness、统一 Run/Event/Trace、成本账本、Replay/Benchmark**。这四类能力在当前代码中没有实体或接口，属于真正的 greenfield，而不是“改个名字”。
3. **`projects` 与通用 `tasks` 表不存在**。当前“任务”分散在 `agent_runs`、`workflow_runs`、`collaboration_runs`、`agent_team_runs` 中；这会影响 Workspace / Professional 双工作区的统一上下文。
4. **存在两套身份栈**：Python `auth` 是默认运行路径；`identity-java` 与 Go `gateway` 在 Compose `core` profile 下才启用，且 Java 侧维护着与 `deployments/postgres/migrations` 内容相同的迁移副本。必须在 P0 明确权威身份源。
5. Desktop 是**纯 TypeScript + Vite** 的 Tauri 壳，不是 React；`web/` 才是 React 19。专业工作台若采用 React Flow，需要明确“渐进 React islands”或迁移策略。
6. 已有页面与后端能力可以支撑双工作区重组；不需要重建知识库、Agent、MCP、Workflow、Artifacts。

---

## 1. A01 现有 Rust Workspace

### 1.1 组成

| 位置 | 角色 | 关键事实 |
|---|---|---|
| `desktop/src-tauri` | Tauri 2 桌面壳 | 管理本地运行时、工作区、Git、PTY 终端、窗口与权限 |
| `desktop/runtime`（`ipx-local-runtime`） | 本地设备运行时库 | 设备通道只暴露只读工具：`local_read_file`、`local_list_dir` |
| `desktop/src` | 桌面前端 | 纯 TS + Vite，无 React；13 个导航页面 |
| `services/gateway` | Go 边缘网关 | Compose `core` profile；把身份与知识服务暴露到 8080 |

`desktop/src-tauri` 共注册 32 个 Tauri 命令：

- 运行时：`runtime_status`、`start_runtime`、`stop_runtime`、`run_local_tool`
- 工作区：`default_workspace`、`workspace_open/close/list/read/write/create/search/rename/delete`
- Git：`workspace_git_status/diff/commit/stage/discard/branches/checkout/checkout_preview/stash_list/stash_push/stash_pop/stash_drop/stash_show`
- 终端：`terminal_start/write/resize/stop/stop_all`

### 1.2 安全边界

- 工作区写入只由桌面 UI 显式触发，路径必须位于工作区根内；拒绝绝对路径、`..` 与 NUL。
- 服务端设备通道只有只读工具，写文件、Git、终端均不经过设备通道。
- 终端 PTY 只能开启在当前工作区目录。
- 写操作（文件、Git、Stash、终端启动）有本地审计；审计目录优先应用数据目录，失败回退日志目录。

### 1.3 判断

- 本地 Rust 能力是**桌面可信执行边界**，与 IPX 服务端执行引擎无直接耦合。
- Rust 侧不存在 Harness、Run、Event、Trace、Cost 能力；这些都在 Python 服务域。
- 当前 `cargo test` 在 `desktop/src-tauri` 为 20 项通过，覆盖 Git 状态解析、Stash、切换分支预检、工作区路径校验等。

---

## 2. A02 PostgreSQL Schema

### 2.1 迁移体系

- 唯一权威数据库为 PostgreSQL；连接由 `IPX_DATABASE_URL` 强制为 `postgresql://` / `postgres://`。
- 迁移位于 `deployments/postgres/migrations`，共 **39 个 SQL 文件（V001–V046，存在编号缺口）**，Flyway 风格；应用运行时不建表。
- **重复副本**：`services/identity-java/src/main/resources/db/migration` 保存同一批迁移（抽查 V016 逐字节相同）。长期需要单一迁移源，否则 Java 与 Python 的 schema 版本会漂移。
- 所有租户表启用 RLS，应用使用非 superuser 的 `ipx_app` 角色，保证 `app.tenant_id` 隔离生效。

### 2.2 已存在的领域表

| 领域 | 代表表 |
|---|---|
| 身份/租户 | `tenants`、`users`、`organizations`、`departments`、`roles`、`permissions`、`user_roles`、`role_permissions`、`department_members`、`api_keys`、`audit_logs`、`refresh_sessions`、`login_attempts` |
| 知识/检索 | `knowledge_bases`、`knowledge_base_members`、`documents`、`document_versions`、`document_chunks`、`document_acl`、`ingestion_jobs`、`entities`、`document_entities`、`entity_relations`、`entity_aliases`、`facts`、`fact_evidence`、`context_conventions` |
| Agent/工具 | `agent_definitions`、`agent_tool_bindings`、`agent_runs`、`agent_run_steps`、`agent_run_checkpoints`、`agent_conversations`、`agent_messages`、`agent_tool_executions`、`agent_memories`、`agent_delegations`、`agent_teams`、`agent_team_members`、`agent_team_runs`、`agent_team_tasks`、`agent_schedules` |
| MCP/审批 | `mcp_servers`、`tool_definitions`、`tool_executions`、`tool_approvals` |
| Skills | `skill_definitions`、`skill_versions`、`skill_candidates` |
| Workflow | `workflow_definitions`、`workflow_definition_versions`、`workflow_runs`、`workflow_node_runs` |
| 协作 | `collaboration_runs` |
| 工作区/产物 | `agent_workspaces`、`artifacts`、`artifact_events` |
| 设备 | `devices`、`device_capabilities`、`device_requests` |
| 用量 | `model_usage`（prompt/completion tokens、latency、status） |
| 连接器/集成 | `data_sources`、`data_source_sync_runs`、`data_source_records`、`oauth_connections`、`feishu_*` |
| 事件/出箱 | `outbox_events`、`artifact_events`、`feishu_inbox_events`、`feishu_outbox_events` |

### 2.3 缺失的目标实体

经迁移全文检索，以下**没有** `CREATE TABLE`：

- `projects`、通用 `tasks`
- `harnesses` / `harness_capabilities`
- `model_providers` / `model_profiles` / `pricing_versions`
- `execution_events` / `trace_spans`
- `usage_records` / `cost_records` / `budgets`
- `benchmark_suites` / `benchmark_runs` / `experiments` / `evaluation_results` / replay 快照表

`evaluations` 与 `learning` 目前只有端点，没有独立结果表；Run 级观测依赖 `agent_run_steps`、`tool_executions`、`workflow_node_runs` 等分散记录。

### 2.4 存储分工

| 存储 | 状态 | 使用点 |
|---|---|---|
| PostgreSQL | 已使用 | 全部业务元数据；RLS 租户隔离 |
| Qdrant | 已实现，Compose 默认启用 | `services/api/vector_store.py`，`IPX_VECTOR_BACKEND=qdrant` |
| Elasticsearch | 已实现，Compose 默认关闭 | `services/api/lexical_store.py`，`IPX_LEXICAL_BACKEND=none` |
| RustFS（S3） | 已使用 | `services/api/object_storage.py`；文档原件与 Artifacts |

---

## 3. A03 现有 API

### 3.1 规模与分组

FastAPI 应用通过 `services/api/routers/__init__.py` 的 `ROUTERS` 注册 **22 个 router**；静态扫描到 **173 个路由装饰器**。代表性分组：

| 领域 | 端点数 | 代表端点 |
|---|---:|---|
| agent | 19 | `/api/agents`、`/api/agent/tools`、`/api/agent/runs`、`/api/model-usage` |
| knowledge | 18 | `/api/knowledge-bases`、文档上传/索引、知识查询 |
| auth | 12 | `/api/auth/register|login|refresh|me` |
| workflow | 11 | 定义、发布版本、启动 run、查询 run |
| mcp | 10 | 端点注册、发现、同步工具 |
| skills | 10 | 定义、版本、启停、匹配预览、导入导出 |
| workspace | 10 | Agent 工作区与文件 |
| context | 9 | 上下文事实、约定 |
| data_sources | 9 | 连接器与同步 |
| devices | 7 | 设备注册、配对、授权、请求 |
| collaboration | 7 | 协作运行（数据库或 Temporal 版本） |
| team | 6 | Agent Team |
| oauth / feishu | 6 / 6 | 第三方连接与飞书 |
| autonomy | 6 | 调度与工具策略 |
| artifacts | 5 | 产物版本与下载 |
| learning | 5 | Skill 候选生成/评测/决策 |
| memory | 4 | Agent 记忆 |
| evaluation | 2 | `/api/evaluations/run|compare` |
| delegation / tool_contracts | 2 / 1 | 委派、工具契约 |

### 3.2 认证、租户与契约

- 认证：JWT + `tenant_slug`，`current_user` 注入；管理端点额外 `require_admin`。
- 租户隔离：应用层校验 + PostgreSQL RLS 双保险。
- 流式：`POST /api/knowledge-bases/{kb_id}/agent/stream`（SSE：run/plan/step/answer/delta/done）。
- 契约：依赖 FastAPI 自动 OpenAPI，仓库中**没有**提交 `openapi.json/yaml` 快照。
- 设备网关是独立的 Python WebSocket 服务（`services/device_gateway`），不在 FastAPI router 中。

### 3.3 缺口

- 无 Harness API；无通用 Run/Trace/Event API。
- 无成本与预算 API；仅 `/api/model-usage` 用量报表。
- 无 Replay、Benchmark、Experiment API。
- 无 Project API；对话创建强依赖 `knowledge_base_id`。

---

## 4. A04 Agent / MCP / Workflow

### 4.1 Agent

已存在：

- 定义与目录：`agent_definitions`、工具绑定、内置工具列表。
- 运行：`agent_runs`、`agent_run_steps`、`checkpoints`、`agent_messages`、`agent_conversations`。
- 团队与委派：`agent_teams`、`agent_team_runs`、`agent_team_tasks`、`agent_delegations`。
- 自治：`agent_schedules`、工具策略。
- 前端：`desktop/src/views/agents.ts` 展示目录、工具、运行记录。

缺口：

- **没有 `agent_versions`**。Agent 只有定义，没有不可变版本；Workflow 与 Skill 已有版本表，Agent 缺失会破坏“执行绑定明确版本”的原则。
- 没有 Harness 绑定、模型档案、成本归属字段。

### 4.2 MCP / Tools

- 真实实现：`mcp_servers`、`tool_definitions`、`agent_tool_bindings`、`tool_executions`、`tool_approvals`。
- 客户端：`services/agent_runtime/mcp_client.py`（初始化、tools/call、progress token、流式内容）。
- 服务端：`services/mcp_server`；知识检索在 Compose 中走 MCP 路径。
- 工具执行通道：内置、MCP、设备（Device）。
- 审批：工具执行前挂起，审批记录持久化，支持 Feishu 审批回流。

### 4.3 Workflow

- 定义与版本：`workflow_definitions` / `workflow_definition_versions`（发布后不可变，Run 绑定 `version_id`）。
- 执行：Temporal worker（`services/workflow_engine`）；`workflow_runs`、`workflow_node_runs`。
- 节点类型有限：`DATA_SET`、`DATA_COPY`、`DATA_MERGE`、`DATA_SUM`、`AGENT_QUERY`；支持条件、重试、超时、最多 100 节点。
- 这意味着当前是“数据处理 + Agent 查询”的 DAG，不是任意多 Agent 协作图。

### 4.4 Harness

- 代码、表、API 均不存在；`harness` 只出现在 `docs/project.md` 与验收脚本的文本中。
- 结论：Harness Registry、Adapter、能力声明、版本与执行绑定全部需要新建。

### 4.5 Run / Event / Trace / Token

| 能力 | 现状 |
|---|---|
| Run | 分散在 `agent_runs`、`workflow_runs`、`collaboration_runs`、`agent_team_runs`；无统一 Run 视图/表 |
| Event | `outbox_events` + `outbox_relay`（事务出箱）；无统一事件信封与 Schema Registry |
| Trace | 仅有 `audit_logs.trace_id` 列、run steps、tool executions；无 span/trace 表 |
| Token | `model_usage` 有 prompt/completion tokens 与延迟；无价格版本与成本 |
| Replay/Benchmark | 不存在 |

---

## 5. A05 知识库与记忆

### 5.1 已实现

- 知识库、成员、文档、版本、切块、ACL、上传与索引任务。
- 混合检索：向量（Qdrant）+ 词法（Elasticsearch，默认关闭）+ RRF 融合。
- 文档智能：`document_ir`、页面、版本比较工具。
- 知识图谱：实体、文档实体、实体关系、别名。
- 组织记忆雏形：`facts`、`fact_evidence`、`agent_memories`、`context_conventions`。
- 连接器：`data_sources`、同步运行、记录。
- 上下文引擎：`services/context_engine`。

### 5.2 部分实现

- **组织记忆 vs Agent 记忆尚未统一**：`agent_memories` 偏 Agent 个人记忆；`facts` 偏组织事实；缺少统一的写入策略、生命周期与检索 API 语义。
- **决策中心/溯源**：`fact_evidence`、`artifact_events`、`audit_logs` 提供了部分证据链，但没有 Decision 实体、决策记录与可追溯的执行关联。
- **知识图谱**：有表与关系，尚无独立的图查询/可视化产品面。

### 5.3 缺口

- 统一的记忆治理（谁写入、何时过期、如何脱敏、如何被 Agent 检索）。
- 决策中心（Decision）、Provenance 的领域模型与 API。
- 语义检索执行报告/Replay 的能力（目标架构要求，当前无对应存储）。

---

## 6. A06 Tenant / Project / User

| 实体 | 现状 | 说明 |
|---|---|---|
| Tenant | 已实现 | `tenants` + 全表 `tenant_id` + RLS |
| User | 已实现 | 密码登录、refresh session、角色、部门、API Key |
| Organization / Department | 已实现 | 组织树与成员关系 |
| Project | **缺失** | 无表、无 API、无前端项目上下文 |
| Task（通用） | **缺失** | 任务语义分散在多种 run 表 |
| Conversation | 已实现但受限 | `agent_conversations.knowledge_base_id NOT NULL`，普通对话必须先选知识库 |

### 6.1 身份双栈

| 路径 | 状态 | 组件 |
|---|---|---|
| 默认 | 启用 | Python `services/api/routers/auth.py` + JWT |
| 可选 | Compose `core` profile | `identity-java`（8081）+ Go `gateway`（8080），并维护迁移副本 |

风险：

- 两套迁移源可能漂移；Java 服务与 Python API 的用户/会话模型需要明确主从。
- 若 Professional 工作台引入更细权限（harness.manage、trace.read、cost.read），当前只有 `permissions` 表与少量 code，缺少系统化权限清单。

### 6.2 Project 缺失的影响

- Workspace 模式无法形成“项目 → 对话/任务/工作流/产物”的统一上下文。
- Run 无法自然归属项目，专业工作台的项目级筛选、成本归集、回放与对比都缺根节点。
- 建议新增 `projects` 作为 Workspace 领域根，并给 `agent_runs`、`workflow_runs`、`collaboration_runs`、`artifacts` 增加可空 `project_id`，先兼容存量。

---

## 7. A07 模块依赖与改造清单

### 7.1 依赖关系（当前）

```text
Desktop (Tauri + 纯 TS)
  ├─ 本地命令：workspace / git / terminal / local runtime（Rust，审计，路径边界）
  ├─ HTTP：Python FastAPI（localhost:18000）
  └─ 设备通道：local runtime ↔ device-gateway（WebSocket，只读工具）

Python FastAPI
  ├─ Postgres（RLS，Flyway）
  ├─ Qdrant（向量）/ Elasticsearch（词法，可选）/ RustFS（对象）
  ├─ agent_runtime ── model_gateway（OpenAI 兼容，SSE）
  │                └─ mcp_server（MCP 工具、知识检索）
  ├─ workflow_engine ── Temporal（DAG 执行）
  ├─ tool_runtime / approval_workflow / device_gateway
  ├─ eventbus / outbox_relay（事务出箱）
  ├─ context_engine / retrieval_api / ingestion_worker
  └─ skill_engine / evaluation_service / learning

可选 core profile：identity-java（8081）+ gateway（Go，8080）
```

### 7.2 可复用（不要重建）

- 租户、用户、角色、部门、RLS、审计。
- 知识库、切块、混合检索、文档 ACL、知识图谱、事实与证据。
- Agent 定义/运行/步骤、工具绑定、MCP 注册与调用、工具审批。
- Workflow 版本化与 Temporal 执行、节点运行记录。
- Agent Workspace、Artifacts 版本与下载审计。
- 设备注册、配对、授权与本地只读工具通道。
- SSE 流式回答与引用。

### 7.3 需改造

1. **统一 Run 抽象**：为 Agent / Workflow / Collaboration / Team Run 提供统一查询视图或 `runs` 汇总表，保留各自明细表。
2. **Agent 版本化**：新增 `agent_versions`，Run 绑定版本。
3. **项目域**：新增 `projects`，Run、Artifact、Conversation 关联 `project_id`。
4. **事件与 Trace**：定义统一事件信封（run_id、span_id、parent_span_id、type、payload、seq），在 Outbox 之上建立 Event Store 与 Trace 查询。
5. **成本账本**：在 `model_usage` 基础上增加价格版本、成本记录、预算，并统一 Token 归属到 Run。
6. **身份收敛**：明确 Python auth 或 Java identity 为唯一权威；删除重复迁移副本。
7. **Desktop IA**：把现有 13 页重组为 Workspace / Professional 两套导航；六个管理页迁入 Professional。
8. **Desktop 流式**：当前桌面仅 REST，需补 SSE 读取；否则专业观测与实时任务体验受限。

### 7.4 缺失（需要新建）

- Harness Registry / Adapter / 能力声明 / 执行绑定。
- Model Provider / Model Profile / 价格注册表。
- Project、通用 Task。
- Execution Event Store、Trace/Span、Timeline 查询。
- Cost / Budget / 统一 Usage Ledger。
- Replay、Fork Run、Benchmark、Experiment、Learning Report。
- Professional 工作台页面：Harness Center、Trace Explorer、Execution History、Token/Cost、Replay、Benchmark。
- 细粒度权限：`harness.manage`、`workflow.write`、`trace.read`、`cost.read`、`replay.run` 等。

---

## 8. 对标目标架构的差距矩阵

| 目标领域 | 现状 | 结论 |
|---|---|---|
| Platform / Identity | 租户、用户、角色、RLS 已具备；存在双身份栈 | 可复用，需收敛身份源 |
| Workspace / Projects / Tasks | 文件工作区、对话、Run 已有；Project/Task 缺失 | 需新增项目域 |
| Intelligence / Knowledge | 知识库、检索、图谱、事实、记忆、连接器齐全 | 可复用，补记忆治理与决策 |
| AI / Model Gateway | 模型网关与流式已实现；无 Provider Registry/价格 | 部分可复用，需扩展 |
| AI / Harness | 不存在 | 新建 |
| AI / Agents | 定义、运行、团队、委派、Skills 已有；无版本 | 需补版本化 |
| AI / MCP & Tools | 完整（注册、调用、审批、设备通道） | 可复用 |
| Orchestration / Workflow | 版本化 + Temporal + 有限节点 | 可复用，扩展节点与协作图 |
| Execution / Runtime | Agent、Workflow、Collaboration 多执行体 | 需统一 Run 视图 |
| Observability / Trace | 分散步骤记录 + Outbox；无 trace/event store | 新建 |
| Billing / Cost | 仅 token 用量 | 新建账本 |
| Analytics / Replay / Benchmark | 仅少量 evaluation/learning 端点 | 新建 |
| Desktop 双工作区 | 单壳 13 页，管理页已并入“更多” | 重组导航，不重写 |

---

## 9. 建议的下一步（Integration Pack 顺序）

1. **P0 决策**：身份权威源；Project 是否作为一等实体；统一 Run 用汇总视图还是新表；桌面是否采用渐进 React islands。
2. **契约先行**：定义 `projects`、`runs`、`execution_events`、`trace_spans`、`usage_records`、`cost_records` 的最小 Schema 与 API，不先做页面。
3. **Harness 最小闭环**：Harness Registry + 一个内置 Adapter（先接现有 Agent Runtime），Run 记录 `harness_id/version`。
4. **事件与 Trace**：在现有 Outbox 上增加事件信封与消费端，先覆盖 Agent Run 与 Workflow Run。
5. **成本**：价格版本 + 从 `model_usage` 聚合成本，归属 Run/Project。
6. **Desktop IA**：先做模式切换与导航重组，复用现有页面；六个管理页进入 Professional。
7. **专业页面**：Trace Explorer → Execution History → Token/Cost → Replay/Benchmark，按依赖顺序推进。

---

## 10. 盘点方法与未验证项

- 事实来源：迁移 SQL、FastAPI router 注册、Tauri handler、服务目录与关键入口文件、Compose 配置、`docs/progress.md`。
- 未验证：实际数据库中的表是否存在漂移；RLS 策略是否全部生效；Temporal 集群运行状态；Qdrant/ES 索引实际数据；Java identity 与 Python auth 的线上主从关系。
- 计数说明：API 端点数为静态装饰器计数（173），未扣除条件注册；迁移为 39 个文件，编号存在缺口。
- 并行开发提示：`desktop/src/views` 的管理页仍在收尾，页面级结论以报告撰写时的快照为准。
