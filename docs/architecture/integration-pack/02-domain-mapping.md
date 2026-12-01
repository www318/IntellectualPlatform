# 02 · 领域映射与边界决策

> v2.0 的八个领域在仓库里并不是八套服务。本文件给出"目标领域 → 现有实现"的映射，
> 并把四个不能含糊的边界钉死。原则：**先复用，后补缺；不新建第二套数据或执行内核。**
>
> 本文是 M1 前的映射。M1 已创建 `projects`、`execution_runs`、`run_events` 等表，
> 对应 API 与写入逻辑的状态见 [06-m1-delivery.md](06-m1-delivery.md)。

## 1. 领域映射总表

| v2.0 领域 | 现有代码 | 现有数据 | 状态 | 本轮动作 |
| --- | --- | --- | --- | --- |
| Platform · Identity | `services/identity-java` | `tenants/users/roles/permissions/refresh_sessions` | ✅ | 复用；不新建 IAM |
| Platform · Authorization | JWT + `require_admin` + RLS | `permissions/role_permissions` + 每表 policy | 🟡 | 补 `project` 级权限与细粒度权限码 |
| Platform · Audit | `services/api/routers/common.py::audit` | `audit_logs` | ✅ | 执行事件另存，不复用审计表当 Trace |
| Platform · Secrets | `services/api/secrets.py` | env / secret ref | 🟡 | Harness 凭证只存引用，不落明文 |
| Workspace · Projects | 无 | 无 `projects` 表 | ⛔ | **P0：新增 projects + project_id** |
| Workspace · Conversations | `agent_conversations` + `agent_messages` | ✅ | 复用；加 project_id |
| Workspace · Tasks | `agent_runs` + `agent_run_steps` | ✅ | 作为 Agent 执行的明细表保留 |
| Workspace · Documents | `documents` / `document_versions` | ✅ | 复用；交付物走 `artifacts` |
| Intelligence · Knowledge | `services/api/routers/knowledge.py`、`packages/document_intelligence` | `knowledge_bases/documents/document_chunks/document_acl` | ✅ | 复用 |
| Intelligence · Retrieval | `services/retrieval_api/pipeline.py` + Qdrant/ES + Rust 内核 | `document_chunks` 派生 | ✅ | 复用；不搬进执行事件 |
| Intelligence · Memory | `services/agent_runtime/memory.py` | `agent_memories` | ✅ | 复用 |
| Intelligence · Graph | `V025` + `entity_aliases` | `entities/entity_relations/document_entities` | 🟡 | 只做一跳扩展，后续再扩 |
| Intelligence · Context / Provenance | `context.py`、`facts`、`fact_evidence` | ✅ | 复用；执行报告引用 fact/document id |
| Intelligence · Decision | 无独立决策表 | 无 | ⛔ | 先落在 `facts` / artifact，不急着建表 |
| AI · Model Gateway | `services/model_gateway` | `model_usage` | 🟡 | 全局 env → 引入 `model_providers/model_profiles` |
| AI · Harness | 无 | 无 | ⛔ | **P1：Harness Registry + Adapter 接口** |
| AI · Agents | `agent_definitions` + `agent_tool_bindings` | 无版本快照 | 🟡 | 补 `agent_versions`；Run 绑定版本 |
| AI · Tools / MCP | `tool_definitions`、`mcp_servers`、`remote_mcp` | ✅ | 复用 |
| AI · Skills | `skill_engine`、`skills.py` | `skill_definitions/skill_versions/skill_candidates` | ✅ | 复用 |
| AI · Orchestration | `agent_runtime/orchestrator.py`、`services/team`、`workflow_engine` | 多张 run 表 | 🟡 | 统一 Run 索引，见 §3 |
| Execution · Scheduler | `agent_schedules` + autonomy worker | ✅ | 复用 |
| Execution · Runtime | `agent_runtime`（进程内） | `agent_runs` | ✅ | 事件先落库，再广播 |
| Execution · Sessions | `agent_conversations` | ✅ | 复用 |
| Execution · Workflow | `workflow_engine` + Temporal | `workflow_*` | ✅ | 保持版本绑定 |
| Execution · Policy | `tool_policy.py`、`approval_gate.py` | 绑定字段 + `tool_approvals` | ✅ | 复用；补执行策略表 |
| Execution · Sandbox | delegation `sandbox_profile`、设备运行时 | 🟡 | 明确"终端不是沙箱"，不要宣传强隔离 |
| Execution · Approvals | `approval_workflow` | `tool_approvals` | ✅ | 复用 |
| Execution · Artifacts | `artifacts.py` + RustFS | `artifacts/artifact_events` | ✅ | 复用 |
| Observability · Events | `outbox_events` + SSE 队列 | 无执行事件表 | ⛔ | **P1：run_events + 游标** |
| Observability · Traces | 无 | 无 | ⛔ | 由 run_events 派生 span，不先上 Jaeger 数据模型 |
| Observability · Timeline | `agent_run_steps` / `workflow_node_runs` | 🟡 | 读模型统一 |
| Observability · Metrics | `services/metrics.py` + `/metrics` | 🟡 | 增 Run/Trace 维度标签 |
| Analytics · Usage | `model_usage` | 🟡 | 加 `run_id`、价格版本 |
| Analytics · Pricing / Cost | 无 | 无 | ⛔ | **P1：pricing_versions + cost 归因** |
| Analytics · Performance | 无聚合表 | ⛔ | 先用 SQL 视图，不建大宽表 |
| Analytics · Benchmark / Evaluation | `evaluation.py` 两个端点，无表 | 🟡 | 先落 `benchmark_*` 三张表 |
| Learning · Replay | 无 | ⛔ | 依赖事件存储，后置 |
| Learning · Experiment | 无 | ⛔ | 后置 |
| Learning · Report | 无 | ⛔ | 后置 |
| Learning · Optimization | `skill_candidates` 学习闭环 | 🟡 | 复用；补报告关联 |

## 2. 四个必须钉死的边界

### A. Model Gateway ≠ Harness Adapter

| | Model Gateway | Harness Adapter |
| --- | --- | --- |
| 连接对象 | OpenAI 兼容模型 / LiteLLM | OpenHands、Codex 等执行框架 |
| 管理对象 | 供应商、模型、密钥引用、价格 | 执行循环、工具协议、工作目录、生命周期 |
| 记账 | prompt/completion tokens、单价 | 步骤、工具调用、检查点 |
| 现状 | ✅ `model_gateway`，但模型是全局 env | ⛔ 不存在 |

**决策**：

- 新增 `model_providers`（endpoint、auth_ref、协议）与 `model_profiles`（provider + model + 参数 + 价格版本）。
- 新增 `harnesses`（类型、版本、能力、默认 model_profile、配置 schema）与 `harness_capabilities`。
- `agent_versions` 引用 `harness_id` 与 `model_profile_id`；执行时把二者快照进 Run。
- Harness Adapter 只暴露统一接口（start / step / cancel / resume / emit），**不得**把供应商
  SDK 泄漏到执行引擎。

### B. Agent Definition ≠ Agent Execution

现状：

- `agent_definitions` 只有 `name/description/status/max_steps`，**没有版本、没有模型/提示词/工具策略**；
- `agent_runs` 有 `agent_id`，但不记录运行时使用的定义快照；
- `agent_tool_bindings` 是"当前绑定"，修改后历史 Run 无法还原当时的工具集。

**决策**：

- 新增 `agent_versions`（不可变快照：prompt、model_profile、harness、tool ids、policy）。
- `agent_runs` 增加 `agent_version_id`（可空，兼容旧数据）与 `definition_snapshot JSONB`。
- Run 创建时一次性写快照；**禁止**执行中读取最新定义。
- 编辑器保存时若内容变化才升版，沿用技能 `_same` 的思路。

### C. Workflow Definition ≠ Workflow Execution

现状已经是正确形状：

- `workflow_definitions` + `workflow_definition_versions`（`definition` + `sha256`）；
- `workflow_runs` 绑定 `version_id` 与 `version`；
- `workflow_node_runs` 记录节点状态、输入输出、尝试次数。

**决策**：

- 保持；新增执行策略时只加版本化字段，不允许 Run 读取 `active_version` 的"最新值"。
- 每次 Run 必须能回答"用了哪一版定义"，这是回放的前提。

### D. Observatory 不负责执行

现状：

- SSE 在 `agent_stream.py` 内用 `asyncio.Queue` 把事件直接推给当前 HTTP 连接；
- 没有事件表、没有 sequence、没有 `Last-Event-ID`；
- 客户端断开后事件消失，无法回放。

**决策**：

- 执行引擎只调用 `emit(event)`；`EventSink` 负责**先写 `run_events` 再广播**。
- 广播层可以是进程内 fan-out、Redis Pub/Sub 或 WebSocket 网关；Observatory 只读事件表。
- 专业工作台关闭、网络断开、用户切换模式，都不影响 Run 继续执行。
- 事件持久化与执行在同一事务边界内（或至少在同一步骤完成前），不能"先推后写"。

## 3. 统一 Run：不要再造第三张 run 表

现状有四类可执行记录：

| 表 | 归属 | 版本绑定 | 事件 | Token 归因 |
| --- | --- | --- | --- | --- |
| `agent_runs` | 单 Agent | ❌ | ❌ | ❌ |
| `workflow_runs` | DAG | ✅ `version_id` | ❌ | ❌ |
| `agent_team_runs` | 多 Agent 团队 | 🟡 | ❌ | ❌ |
| `collaboration_runs` | 协作状态机（DB/Temporal 双模式） | ❌ | ❌ | ❌ |

**决策：增加 `execution_runs` 作为统一索引，不重命名现有表。**

```sql
-- V047 草案，字段以最终评审为准
CREATE TABLE execution_runs (
  id UUID PRIMARY KEY,                 -- 与子类型 run id 相同，保留现有 URL
  tenant_id UUID NOT NULL REFERENCES tenants(id),
  project_id UUID REFERENCES projects(id),
  kind VARCHAR(24) NOT NULL CHECK (kind IN ('agent','workflow','team','collaboration','autonomy')),
  status VARCHAR(24) NOT NULL,
  subject_id UUID NOT NULL,            -- 对应 agent_runs.id / workflow_runs.id ...
  parent_run_id UUID REFERENCES execution_runs(id),
  trace_id VARCHAR(64) NOT NULL DEFAULT '',
  created_by UUID,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  started_at TIMESTAMPTZ,
  completed_at TIMESTAMPTZ,
  next_sequence BIGINT NOT NULL DEFAULT 0,
  total_prompt_tokens BIGINT NOT NULL DEFAULT 0,
  total_completion_tokens BIGINT NOT NULL DEFAULT 0,
  total_cost_usd NUMERIC(18, 8) NOT NULL DEFAULT 0,
  UNIQUE(tenant_id, id),
  UNIQUE(tenant_id, kind, subject_id)
);
```

迁移顺序：

1. 建表 + 回填四类历史 Run（`id = 子表 id`，`subject_id = 子表 id`）。
2. 新 Run 创建时先写 `execution_runs`，再写子表；子表保留为明细。
3. 读取侧先接 `v_execution_runs`（`execution_runs` 与旧表 `UNION ALL` 的兼容视图），
   再逐步切到 `execution_runs`。
4. 旧表不删除；至少保留两个发布周期。

这样 `/workspace/tasks/:taskId` 与 `/professional/runs/:runId` 可以指向同一个 id，
而不需要改现有 API。

## 4. 工具调用账本收敛

现状：

- `tool_executions`（V013）有 `run_id`、审批外键、RLS，是 Java/管理台口径；
- `agent_tool_executions`（V015）是 Python 幂等执行账本，有自己的 `result_json`；
- 两者都叫"工具执行"，统计会出现两个数字。

**决策**：

- 以 `tool_executions` 为唯一对外账本；`agent_tool_executions` 降级为"幂等/重试明细"。
- 给 `tool_executions` 补 `step_id`、`idempotency_key`（若缺）、`harness_id`（可空）。
- 新写入在同一事务写两张表，或只写主表并用唯一键去重；先双写，后合并读路径。
- `tool_approvals.execution_id` 已经指向 `tool_executions`，不要改指向。

## 5. 共享与独立的最终判定

| 系统 | 判定 | 落地 |
| --- | --- | --- |
| 身份 / Tenant | 必须共享 | Java Identity 唯一 |
| Project | 必须共享（当前缺失） | 新增 `projects`，所有 Run/Document/Artifact 挂 project_id |
| Knowledge / Memory | 必须共享 | 现有知识/事实表 |
| Model Gateway | 必须共享 | 统一出口 + 统一记账 |
| Agent Registry | 必须共享 | `agent_definitions` + `agent_versions` |
| Workflow Registry | 必须共享 | `workflow_definitions` + versions |
| Execution Runtime | 必须共享 | Python 执行内核 |
| Event Store | 必须共享（当前缺失） | `run_events` |
| Token / Cost Ledger | 必须共享（当前不完整） | `model_usage` + `pricing_versions` + `cost_records` |
| Workspace UI | 独立 | Desktop 视图层 |
| Professional UI | 独立 | 同一 Shell 的另一组视图 |
| Analytics Views | 独立 | 读模型 / 查询层 |

**独立只发生在展示层，不发生在数据库和服务边界。**

## 6. 明确不做的三件事

1. **不新建 Control Lab 数据库 / Agent 服务 / 执行引擎。**
2. **不把 `public` 拆成八个 Schema 作为第一步。** 先补表和唯一归属；Schema 拆分是
   一次跨 Java/Python/迁移工具的独立工程，收益远小于风险。
3. **不把 Python 执行内核改写成 Rust。** 现有 Rust 角色是检索内核；迁移语言不会解决
   Harness、事件或成本归因的问题。

## 7. 需要产品/技术负责人拍板的两项

| 议题 | 选项 | 建议 |
| --- | --- | --- |
| `collaboration_runs` 与 `agent_team_runs` 谁保留为多 Agent 主模型 | A. 团队表为主，协作表降级；B. 两张都保留，只做统一索引 | 先 B（低风险），两个发布周期后再收敛 |
| Harness MVP 范围 | A. 只接内置 Agent Loop；B. 同时接 Codex/OpenHands | 先 A，把 Adapter 接口和事件契约定稳，再接外部 |
