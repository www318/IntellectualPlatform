# 03 · 数据模型与执行事件

> 目标：让同一个 Run 既能被 Workspace 看到"进度和结果"，也能被 Professional 看到
> "步骤、Trace、Token、费用、回放"。前提是**事件先持久化，再广播**。
>
> M1 已按本文实现 `run_events`、sequence 分配、SSE 游标与 `model_usage.run_id`；
> 实际落地范围与未完成项（价格/成本、workflow 索引、fan-out）见
> [06-m1-delivery.md](06-m1-delivery.md)。

## 1. 现有数据模型与 v2.0 的差距

### 1.1 已经正确的部分

- `workflow_definitions` / `workflow_definition_versions` / `workflow_runs(version_id)` /
  `workflow_node_runs`：定义与执行分离、Run 绑定版本。
- `agent_runs` + `agent_run_steps` + `agent_run_checkpoints`：Agent 执行有步骤与检查点。
- `tool_approvals` 指向 `tool_executions`：审批与执行有外键。
- `outbox_events`：事务性发件箱，已有 relay、退避、死信。
- 所有租户表都有 RLS。

### 1.2 结构性缺口

| 缺口 | 后果 | 处理优先级 |
| --- | --- | --- |
| 无 `run_events` | 不能回放、不能断线续订、Trace 没有事实源 | P1 |
| `model_usage` 无 `run_id` | Token/费用无法按 Run 汇总 | P1 |
| 无 `pricing_versions` / `cost_records` | 只能看 Token，不能看钱 | P1 |
| 无 `projects` | Workspace 项目维度缺失 | P0 |
| 无 `harnesses` / `model_profiles` | 无法比较 Harness/模型 | P1 |
| 无 `agent_versions` | Run 无法还原当时的 Agent 配置 | P1 |
| 多张 run 表 | 统一列表/监控需要 UNION，易漏 | P1 |
| `tool_executions` 与 `agent_tool_executions` 双账本 | 统计口径不一致 | P1 |
| 无 benchmark / experiment 表 | 实验与回放只能手工拼 | P2/P3 |

## 2. 数据归属（按 v2.0 领域，但保留单库 public schema）

不做 Schema 拆分，用**表所有权 + 模块边界**代替：

| 领域 | 表（现有 + 新增） | 唯一写入方 |
| --- | --- | --- |
| platform | `tenants` `users` `organizations` `departments` `roles` `permissions` `audit_logs` | Identity |
| workspace | **`projects`（新增）** `agent_conversations` `agent_messages` `artifacts` | API Workspace |
| intelligence | `knowledge_bases` `documents` `document_chunks` `entities` `entity_relations` `facts` `fact_evidence` `agent_memories` | Knowledge/Context |
| ai | **`model_providers`** **`model_profiles`** **`harnesses`** **`agent_versions`** `agent_definitions` `tool_definitions` `mcp_servers` `skill_definitions` | AI Registry |
| orchestration | `workflow_definitions` `workflow_definition_versions` `workflow_node_runs` | Workflow |
| execution | **`execution_runs`** `agent_runs` `workflow_runs` `agent_team_runs` `collaboration_runs` `tool_executions` `tool_approvals` | Execution |
| observability | **`run_events`** `outbox_events` `audit_logs`（只读复用） | Event Writer |
| billing | **`pricing_versions`** **`cost_records`** `model_usage` | Billing |
| analytics | **`benchmark_suites`** **`benchmark_runs`** **`evaluation_results`** | Analytics |

命名建议：新表沿用现有扁平命名，不建 `execution.runs` 这种 Schema 前缀，避免
Java Flyway、Python `search_path` 和 171 个现有端点同时改动。

## 3. 统一 Run 索引

`execution_runs` 的定位是**索引与聚合根**，不是替代明细表：

```text
execution_runs (id, tenant_id, project_id, kind, status, subject_id,
                parent_run_id, trace_id, created_by, timestamps,
                next_sequence, total_prompt_tokens, total_completion_tokens, total_cost_usd)
   ├── agent_runs          (kind='agent')
   ├── workflow_runs       (kind='workflow')
   ├── agent_team_runs     (kind='team')
   └── collaboration_runs  (kind='collaboration')
```

规则：

1. `execution_runs.id = 子表 run id`，现有 URL 不变。
2. `subject_id` 目前与 `id` 相同；保留它是为了将来允许独立 UUID。
3. `next_sequence` 用原子自增分配事件序号，避免 `MAX(sequence)` 并发竞争。
4. Token/Cost 汇总列是**读优化**，事实仍来自 `model_usage` / `cost_records`。
5. 旧四张表继续保留；先双写，两个发布周期后再决定是否合并。

## 4. 执行事件存储

### 4.1 表

```sql
-- V047 草案
CREATE TABLE run_events (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  run_id UUID NOT NULL,
  sequence BIGINT NOT NULL,
  event_type VARCHAR(64) NOT NULL,
  payload JSONB NOT NULL DEFAULT '{}'::jsonb,
  trace_id VARCHAR(64) NOT NULL DEFAULT '',
  span_id VARCHAR(64) NOT NULL DEFAULT '',
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE(tenant_id, run_id, sequence),
  FOREIGN KEY(tenant_id, run_id) REFERENCES execution_runs(tenant_id, id) ON DELETE CASCADE
);
CREATE INDEX idx_run_events_run_seq ON run_events(tenant_id, run_id, sequence);
CREATE INDEX idx_run_events_trace ON run_events(tenant_id, trace_id) WHERE trace_id <> '';

ALTER TABLE run_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE run_events FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON run_events
  USING (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid)
  WITH CHECK (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid);
```

`(tenant_id, run_id, sequence)` 是幂等键；重复写入用 `ON CONFLICT DO NOTHING`。
事件类型与 payload 见 `contracts/json-schema/execution-run-event.v1.schema.json`，
对应 Protobuf 草案 `proto/ipx/v1/execution.proto`。

### 4.2 写入与广播顺序

```mermaid
sequenceDiagram
  participant W as Workspace
  participant E as Execution Engine
  participant DB as PostgreSQL
  participant F as Event Fan-out
  participant P as Professional

  W->>E: 创建任务
  E->>DB: BEGIN; execution_runs + 子表 run
  E->>DB: UPDATE next_sequence; INSERT run_events(seq=1, run.queued)
  E->>DB: COMMIT
  E-->>F: 提交后发布 seq=1
  F-->>W: SSE id=1
  E->>DB: BEGIN; step 状态 + run_events(seq=2)
  E->>DB: COMMIT
  E-->>F: 发布 seq=2
  F-->>P: SSE id=2
  P->>DB: 断线重连 GET /events?after=2
  DB-->>P: seq>=3 的回放
```

三条硬规则：

1. **先落库，后广播。** 不能先 `queue.put()` 再异步写库；进程崩溃会留下"看见过但查不到"的事件。
2. **一份事件只写一次。** 广播层不做二次持久化，避免双写不一致。
3. **广播失败不回滚业务。** 客户端靠 `after=sequence` 补拉；事件表是事实源。

### 4.3 读接口

| 接口 | 作用 | 说明 |
| --- | --- | --- |
| `GET /api/runs/{run_id}` | Run 摘要 + 配置快照 | 权限 `execution.read` |
| `GET /api/runs/{run_id}/events?after=<seq>` | SSE 回放 + 实时 | 标准 `Last-Event-ID` 也接受；`after` 优先 |
| `GET /api/runs/{run_id}/events?format=json&after=<seq>&limit=200` | 分页查询 | Trace Explorer / 回放 |
| `POST /api/runs/{run_id}/cancel` | 取消 | 权限 `execution.cancel`，写 `run.cancelled` |
| `POST /api/runs/{run_id}/fork` | 以同一配置快照开新 Run | P3，先不做 |

SSE 帧格式：

```text
id: 42
event: execution.step.succeeded
data: {"event_id":"...","event_type":"execution.step.succeeded","aggregate_id":"<run_id>","aggregate_version":42,"payload":{...}}

```

`id:` 必须是 `sequence`，浏览器断线后自动带 `Last-Event-ID`。**现有
`POST /api/knowledge-bases/{kb_id}/agent/stream` 不满足这一点**：它是 POST，没有
`id:` 行，也没有事件表；只能作为兼容入口，内部转发到新的事件流。

## 5. 对现有 SSE 的改造清单

| 现状 | 改造 |
| --- | --- |
| `agent_stream.py` 用 `asyncio.Queue` 直接推 | 改为 `EventSink`：先写 `run_events`，再推本地订阅者 |
| 没有 `id:` 行 | 写 `id: <sequence>` |
| 没有 `Last-Event-ID` | 支持 `after` / `Last-Event-ID`，从 DB 回放 |
| POST SSE | 新增 GET 流；旧 POST 入口保留一个版本周期 |
| 客户端断开 → 运行继续，但事件丢失 | 事件已落库，重连补拉 |
| 无事件权限 | `execution.read` + 项目/租户校验；敏感 payload 脱敏 |
| 事件无 span | payload 增加 `trace_id/span_id/parent_span_id`，由执行器生成 |

## 6. Token、费用与回放

### 6.1 归因字段

```sql
ALTER TABLE model_usage
  ADD COLUMN IF NOT EXISTS run_id UUID,
  ADD COLUMN IF NOT EXISTS agent_execution_id UUID,
  ADD COLUMN IF NOT EXISTS step_id VARCHAR(64),
  ADD COLUMN IF NOT EXISTS provider VARCHAR(80) NOT NULL DEFAULT '',
  ADD COLUMN IF NOT EXISTS price_version_id UUID,
  ADD COLUMN IF NOT EXISTS cost_usd NUMERIC(18, 8) NOT NULL DEFAULT 0;
```

- 新调用必须写 `run_id`；历史数据保持 `NULL`，报表标注"未归因"。
- 价格按 `pricing_versions`（provider + model + 生效时间）计算，不把单价写死在代码里。
- `cost_records` 保存每次计费的快照（token 数、单价、金额、币种），用于对账。
- `execution_runs.total_*` 由触发器或后台聚合更新，允许短暂滞后；页面显示"近实时"。

### 6.2 回放

- 回放只读 `run_events` + `agent_run_steps` + `artifacts`，不重新调用模型。
- 事件按 `sequence` 排序；缺失序号视为数据损坏，必须显式提示，不能静默跳过。
- Fork 生成新 `run_id`，复制配置快照，事件从 `seq=1` 重新开始；父 Run 不变。
- 回放快照（大对象/日志）放 RustFS，`payload` 只存引用。

## 7. 保留、归档与合规

- 热数据保留 90 天；之后按租户策略归档到 RustFS，`run_events` 保留索引行或删除明细。
- 事件 payload **禁止**包含：密钥、完整提示词、原始文档全文、用户敏感字段。
- 需要查看原始模型输入时走独立权限 `trace.read_raw` + 脱敏审批，不回退到"人人可见"。
- `run_events` 不替代 `audit_logs`：审计记录"谁改了什么配置"，事件记录"执行发生了什么"。

## 8. 迁移顺序（数据侧）

1. `V047`：`projects`、`execution_runs`（含 `next_sequence`）、`agent_versions`、
   `model_providers`、`model_profiles`、`harnesses`。
2. `V048`：`run_events`、`project_id` 回填列、`model_usage` 归因字段。
3. `V051`：`pricing_versions`、`cost_records`、`budgets`；`benchmark_*` 放到 P3 单独编号。
4. 每个迁移都带 RLS、索引和回填说明；禁止在同一个迁移里删除旧列。
5. 迁移文件只保留一份权威源，Java 资源目录由脚本同步（见 05 文档 P0-1）。
