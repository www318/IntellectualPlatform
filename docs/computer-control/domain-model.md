# IPX Computer Control · 领域模型（CC-00）

> 依赖 [architecture.md](architecture.md)。本文定义 CC 的 8 个核心对象、状态机与 10 张新表。
> **所有表必须复用现有 RLS 模式与 `(tenant_id, id)` 复合外键约定**，不新建身份、审批、Run、Skill 或成本表。

## 1. 核心对象与关系

```
COMPUTER_DEVICE ──owns──▶ COMPUTER_SESSION ──captures──▶ COMPUTER_OBSERVATION
                                  │
                                  ├──executes──▶ COMPUTER_ACTION ──requires──▶ COMPUTER_ACTION_APPROVAL
                                  │
                                  └──records──▶ COMPUTER_RECORDING ──contains──▶ COMPUTER_RECORDING_STEP
                                                                                        │
                                                                                   compiles
                                                                                        ▼
COMPUTER_WORKFLOW ──versions──▶ COMPUTER_WORKFLOW_VERSION ──contains──▶ COMPUTER_WORKFLOW_STEP
        │                                                              │
        └──publishes_as──▶ SKILLS（现有 skill_definitions）             └──executed_by──▶ COMPUTER_WORKFLOW_RUN
                                  │
                                  └──linked_to──▶ AGENT_RUNS（现有 agent_runs / execution_runs）
```

**关联现有系统的规则（硬约束）：**

| 关联 | 指向 | 禁止 |
| --- | --- | --- |
| `computer_sessions.run_id` | `execution_runs(id)` | 不新建 run 表 |
| `computer_workflow_runs.run_id` | `execution_runs(id)` | 不新建 run 表 |
| `computer_action_approvals.approval_ref` | `tool_approvals(id)` | 不新建审批表 |
| `computer_workflows` 发布 | `skill_definitions(id)` + `skill_versions` | 不新建 Agent 可见的技能数据源 |
| 成本 | `cost_entries` / `model_usage` | 不新建成本账本 |
| 事件 | `run_events` | 不新建事件表 |

## 2. 现有对象（复用，不修改语义）

### 2.1 `devices`（V046）— 设备登记

CC 直接复用，不新建 `computer_devices`。spec 中的 `computer_devices` 字段（`platform` `status` `owner_id`）已由 `devices` 覆盖：`platform`、`status ∈ {active, revoked}`、`created_by`。

**CC 需要补充的字段（新增迁移，不改 V046）：**

| 字段 | 类型 | 用途 |
| --- | --- | --- |
| `computer_capable` | `BOOLEAN NOT NULL DEFAULT FALSE` | 设备是否通过 CC 能力握手（区分普通本地设备与 CC 设备） |
| `os_version` | `VARCHAR(40) NOT NULL DEFAULT ''` | 平台版本，用于能力判定与问题定位 |
| `permission_snapshot_json` | `JSONB NOT NULL DEFAULT '{}'::jsonb` | 最近一次上报的 OS 权限状态（**仅展示用，不作授权依据**） |
| `permission_reported_at` | `TIMESTAMPTZ` | 权限上报时间；用于判断快照新鲜度 |

### 2.2 `tool_definitions` / `agent_tool_bindings` / `tool_approvals`

CC 的动作工具继续以 `transport='device'` 登记在 `tool_definitions`，风险等级与 `requires_approval` 继续由 `agent_tool_bindings` 控制，审批继续走 `tool_approvals`。**不新增 `computer_action_approvals` 独立审批语义**——该表只做「动作 ↔ 审批」关联（见 §4.9）。

### 2.3 `execution_runs` / `run_events`

CC 运行必须写入 `execution_runs`。**关键约束：`execution_runs.kind` 的 CHECK 目前只允许 `{agent, workflow, team, collaboration, autonomy}`。**

CC 需要 `kind='computer'`。两个选项：

| 方案 | 做法 | 代价 |
| --- | --- | --- |
| A（推荐） | 新增迁移放宽 CHECK，加入 `'computer'` | 需同时检查 `seed_agent_platform` 与所有写入路径（见 `migration-governance.md` 最后一条教训） |
| B | 复用 `kind='agent'`，用 `subject_id` 区分 | 不改约束，但 Run 列表无法按类型过滤，且 `UNIQUE(tenant_id, kind, subject_id)` 语义变模糊 |

**决策：采用方案 A。** 理由：`execution_runs` 已有 `idx_execution_runs_status` 等按 kind 过滤的索引需求，且 CC 运行需要独立的生命周期与成本归集；复用 `agent` 会让「Agent 问答运行」与「桌面控制运行」在治理视图中无法区分。放宽 CHECK 时必须同步检查 `services/api/execution_events.py` 的 `RUN_KINDS` 集合（当前为 `{agent, workflow, team, collaboration, autonomy}`）。

## 3. 统一状态机

### 3.1 Computer Session

```
CREATED ──▶ CONNECTING ──▶ READY ──▶ RUNNING ──┬──▶ PAUSED ──▶ RUNNING
                                                 ├──▶ WAITING_APPROVAL ──▶ RUNNING
                                                 ├──▶ INTERRUPTED
                                                 ├──▶ COMPLETED
                                                 ├──▶ FAILED
                                                 └──▶ CANCELLED
```

| 状态 | 语义 | 硬约束 |
| --- | --- | --- |
| `CREATED` | 会话已建，设备未确认 | 不允许任何动作 |
| `CONNECTING` | 正在建立设备控制通道 | 不允许任何动作 |
| `READY` | 设备就绪，等待任务 | 只允许只读观察 |
| `RUNNING` | 正在执行 | 允许动作（受策略约束） |
| `PAUSED` | 用户或系统暂停 | 允许恢复；**不允许新动作** |
| `WAITING_APPROVAL` | 等待人工审批 | **不能继续执行**；动作已入队但未投递 |
| `INTERRUPTED` | 设备断线或进程异常 | **不能视为成功**；需重连后重新观察 |
| `COMPLETED` | 任务完成 | **必须通过结果验证**才能进入 |
| `FAILED` | 失败 | 记录失败步骤与原因 |
| `CANCELLED` | 已取消 | **必须停止输入并释放所有资源**（含设备侧输入状态） |

**与现有实现的对齐：** 设备侧 `computer_use.rs::cancel_pending()` 已实现「取消排队项、不影响正在执行的那一条」。`CANCELLED` 必须同时调用它，并在服务端停止派发。

**与 `execution_runs.status` 的映射：**

| Session 状态 | `execution_runs.status` |
| --- | --- |
| `CREATED` / `CONNECTING` / `READY` | `queued` |
| `RUNNING` | `running` |
| `PAUSED` | `running`（另由 `computer_sessions.status` 表达暂停） |
| `WAITING_APPROVAL` | `waiting_approval` |
| `INTERRUPTED` | `running`（不得进入终态） |
| `COMPLETED` | `succeeded` |
| `FAILED` | `failed` |
| `CANCELLED` | `cancelled` |

`INTERRUPTED` **不得**映射为任何终态——这是 spec 明确的「设备断线时不能把正在执行的任务伪装成成功」。

### 3.2 Computer Action

```
PROPOSED ──▶ VALIDATED ──▶ RISK_ASSESSED ──┬──▶ AWAITING_APPROVAL ──▶ APPROVED ──▶ DISPATCHED ──▶ VERIFIED
                                            │                              │
                                            │                              └──▶ REJECTED
                                            ├──▶ DISPATCHED ──▶ VERIFIED
                                            │                     │
                                            │                     └──▶ UNCERTAIN
                                            └──▶ REJECTED
DISPATCHED ──▶ FAILED
```

| 状态 | 语义 | 对应现有机制 |
| --- | --- | --- |
| `PROPOSED` | 模型或工作流提出动作 | — |
| `VALIDATED` | 通过 Schema 与会话校验 | `tool_definitions.input_schema_json` |
| `RISK_ASSESSED` | 风险分类完成 | `tool_policy.RISK_ORDER` / `SANDBOX_MAX_RISK` |
| `AWAITING_APPROVAL` | 已创建 `tool_approvals` 记录 | `approval_gate.needs_approval` |
| `APPROVED` | 审批通过且参数摘要一致 | `tool_approvals.arguments_sha256` + `approval_gate.snapshot_digest` |
| `REJECTED` | 审批拒绝或策略拒绝 | `tool_approvals.status='rejected'` |
| `DISPATCHED` | 已投递到设备 | `device_requests.status='pending'` → `'ok'` |
| `VERIFIED` | 重新观察后确认预期结果 | 需新建（现有回执只到 `dispatched_unverified`） |
| `UNCERTAIN` | 可能已投递，结果未知 | `agent_tool_executions.status='UNCERTAIN'`；**禁止自动重放** |
| `FAILED` | 明确失败（未产生副作用） | `device_requests.status='failed'` |

**关键约束（沿用现有实现）：** 设备侧 `receipt()` 固定返回 `status: "dispatched_unverified"`，即「已投递、未核验」。因此 `DISPATCHED` 之后**必须**重新观察才能进入 `VERIFIED`；直接进入 `VERIFIED` 属于伪造结果。

### 3.3 Recording / Workflow / Workflow Run

各自独立状态机，**不共用一个巨大枚举**。

**Recording：** `STARTED` → `PAUSED` ⇄ `STARTED` → `STOPPED` → `COMPILED` | `DISCARDED`

**Workflow：** `DRAFT` → `VALIDATED` → `PUBLISHED` → `ARCHIVED`

**Workflow Version：** 不可变。`DRAFT` → `PUBLISHED`；已发布版本不可修改，只能新建版本。

**Workflow Run：** `QUEUED` → `RUNNING` ⇄ `WAITING_APPROVAL` / `PAUSED` → `SUCCEEDED` | `FAILED` | `CANCELLED` | `INTERRUPTED`

## 4. 新增表设计（10 张）

**统一约定（每张表都必须满足）：**

- `id UUID PRIMARY KEY DEFAULT gen_random_uuid()`
- `tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE`
- `UNIQUE(tenant_id, id)`（供复合外键引用）
- 复合外键一律 `FOREIGN KEY(tenant_id, x_id) REFERENCES x(tenant_id, id)`
- 启用 `ENABLE` + `FORCE ROW LEVEL SECURITY`，策略为 `tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid`
- `GRANT SELECT, INSERT, UPDATE, DELETE ON ... TO ipx_app`
- 时间戳 `TIMESTAMPTZ NOT NULL DEFAULT now()`

### 4.1 `computer_sessions`

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | UUID | PK |
| `tenant_id` | UUID | 租户 |
| `device_id` | UUID | `FOREIGN KEY(tenant_id, device_id) REFERENCES devices(tenant_id, id)` |
| `run_id` | UUID | `execution_runs(id)`；可空（本地模式无服务端 run） |
| `status` | VARCHAR(24) | §3.1 状态机 |
| `mode` | VARCHAR(16) | `CHECK (mode IN ('local','remote','recorded'))` |
| `policy_json` | JSONB | 会话策略：应用白名单、允许动作、风险上限、步骤预算、时间预算、成本预算 |
| `controller` | VARCHAR(24) | `CHECK (controller IN ('agent','user','none'))` — 当前输入控制者 |
| `lease_owner` | VARCHAR(160) | 租约持有者（run_id 或 user_id），用于「单一输入控制者」 |
| `lease_expires_at` | TIMESTAMPTZ | 租约到期；到期自动回收 |
| `created_by` | UUID | `users(tenant_id, id)` |
| `started_at` / `ended_at` | TIMESTAMPTZ | — |
| `error` | VARCHAR(1000) | — |

索引：`idx_computer_sessions_tenant_status (tenant_id, status, created_at DESC)`；`idx_computer_sessions_device (tenant_id, device_id, status)`；**唯一部分索引** `UNIQUE (tenant_id, device_id) WHERE status IN ('CONNECTING','READY','RUNNING','PAUSED','WAITING_APPROVAL')` — 从数据库层保证「同一设备默认只能有一个主动输入控制者」。

### 4.2 `computer_observations`

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | UUID | PK |
| `tenant_id` | UUID | — |
| `session_id` | UUID | `computer_sessions(tenant_id, id) ON DELETE CASCADE` |
| `sequence` | BIGINT | `CHECK (sequence >= 1)`；`UNIQUE(tenant_id, session_id, sequence)` |
| `snapshot_id` | VARCHAR(64) | 设备侧快照标识（现有格式 `{pid}:{generation}`） |
| `snapshot_generation` | BIGINT | 快照代次 |
| `snapshot_ttl_ms` | INTEGER | 快照有效期（现有实现 120000） |
| `display_id` | VARCHAR(64) | 显示器标识 |
| `active_window_json` | JSONB | 活动窗口信息 |
| `screenshot_artifact_id` | UUID | `artifacts(tenant_id, id)`；**截图不入库** |
| `element_count` | INTEGER | 元素数量 |
| `elements_ref` | TEXT | 元素树引用（大对象走对象存储） |
| `coordinate_space` | VARCHAR(24) | `CHECK (coordinate_space IN ('physical','logical','screenshot'))` |
| `captured_at` | TIMESTAMPTZ | 采集时间 |
| `expires_at` | TIMESTAMPTZ | 观察过期时间 |

**约束：** 截图必须存 `artifacts`（`object_key`）或独立对象存储路径，**禁止**把图像 base64 塞进 JSONB（`MAX_FRAME_BYTES = 2_000_000` 与 `IPX_TOOL_MAX_RESULT_BYTES = 262144` 双重限制）。

### 4.3 `computer_actions`

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | UUID | PK |
| `tenant_id` | UUID | — |
| `session_id` | UUID | `computer_sessions(tenant_id, id) ON DELETE CASCADE` |
| `observation_id` | UUID | 依据的观察；`computer_observations(tenant_id, id)` |
| `sequence` | BIGINT | `UNIQUE(tenant_id, session_id, sequence)` |
| `action_type` | VARCHAR(32) | 见 [action-schema.md](action-schema.md) |
| `arguments_json` | JSONB | 动作参数（**已脱敏**） |
| `arguments_sha256` | CHAR(64) | 参数摘要；审批一致性校验用 |
| `target_json` | JSONB | 目标描述（语义定位优先，坐标兜底） |
| `risk_level` | VARCHAR(16) | `CHECK (risk_level IN ('LOW','MEDIUM','HIGH','CRITICAL'))` |
| `status` | VARCHAR(24) | §3.2 状态机 |
| `tool_execution_id` | UUID | `tool_executions(tenant_id, id)`；关联现有工具执行记录 |
| `device_request_id` | UUID | `device_requests(tenant_id, id)`；关联设备下发审计 |
| `result_json` | JSONB | 设备回执 |
| `verification_json` | JSONB | 验证结果 |
| `error` | VARCHAR(1000) | — |
| `dispatched_at` / `completed_at` | TIMESTAMPTZ | — |

### 4.4 `computer_recordings`

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | UUID | PK |
| `tenant_id` | UUID | — |
| `session_id` | UUID | `computer_sessions(tenant_id, id)`；可空 |
| `device_id` | UUID | `devices(tenant_id, id)` |
| `status` | VARCHAR(24) | §3.3 |
| `started_at` / `stopped_at` | TIMESTAMPTZ | — |
| `duration_ms` | INTEGER | — |
| `step_count` | INTEGER | — |
| `artifact_id` | UUID | Recording Artifact（`artifacts`） |
| `created_by` | UUID | `users(tenant_id, id)` |

### 4.5 `computer_recording_steps`

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | UUID | PK |
| `tenant_id` | UUID | — |
| `recording_id` | UUID | `computer_recordings(tenant_id, id) ON DELETE CASCADE` |
| `sequence` | BIGINT | `UNIQUE(tenant_id, recording_id, sequence)` |
| `timestamp_ms` | BIGINT | 相对录制起点 |
| `event_type` | VARCHAR(32) | `mouse_move` `mouse_click` `mouse_drag` `key_press` `text_input` `scroll` `window_change` `ax_change` `screenshot` |
| `active_app` | VARCHAR(200) | — |
| `target_element_json` | JSONB | 目标控件（已脱敏） |
| `screenshot_artifact_id` | UUID | `artifacts(tenant_id, id)` |
| `sanitized_payload` | JSONB | **脱敏后**负载；密码/令牌/剪贴板内容不得落库 |
| `redaction_flags` | JSONB | 记录哪些字段被脱敏及原因（不含原值） |

### 4.6 `computer_workflows`

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | UUID | PK |
| `tenant_id` | UUID | — |
| `name` | VARCHAR(160) | `UNIQUE(tenant_id, name)` |
| `description` | VARCHAR(1000) | — |
| `status` | VARCHAR(24) | `DRAFT` `VALIDATED` `PUBLISHED` `ARCHIVED` |
| `active_version` | INTEGER | — |
| `skill_id` | UUID | `skill_definitions(tenant_id, id)`；发布后关联 |
| `created_by` | UUID | `users(tenant_id, id)` |

### 4.7 `computer_workflow_versions`

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | UUID | PK |
| `tenant_id` | UUID | — |
| `workflow_id` | UUID | `computer_workflows(tenant_id, id) ON DELETE CASCADE` |
| `version` | INTEGER | `UNIQUE(tenant_id, workflow_id, version)` |
| `dsl` | JSONB | Workflow DSL（见 [workflow-dsl.md](workflow-dsl.md)） |
| `dsl_sha256` | CHAR(64) | 内容摘要；**已发布版本不可变** |
| `source_recording_id` | UUID | `computer_recordings(tenant_id, id)`；编译来源 |
| `status` | VARCHAR(24) | `DRAFT` `PUBLISHED` |
| `created_by` | UUID | — |

### 4.8 `computer_workflow_runs`

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | UUID | PK |
| `tenant_id` | UUID | — |
| `workflow_version_id` | UUID | `computer_workflow_versions(tenant_id, id)` |
| `session_id` | UUID | `computer_sessions(tenant_id, id)` |
| `run_id` | UUID | `execution_runs(id)` |
| `status` | VARCHAR(24) | §3.3 |
| `inputs_json` | JSONB | 输入参数 |
| `current_step_id` | VARCHAR(128) | 断点恢复用 |
| `result_json` | JSONB | — |
| `error` | VARCHAR(1000) | — |

**注意：** spec 列出的是 `computer_workflow_steps` 表。本设计**不新建该表**——步骤定义已在 `dsl` JSONB 内，步骤执行状态由 `run_events`（`execution.step.*`）与 `computer_actions` 承载，另建步骤表会形成双写与状态漂移。

### 4.9 `computer_action_approvals`

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | UUID | PK |
| `tenant_id` | UUID | — |
| `action_id` | UUID | `computer_actions(tenant_id, id) ON DELETE CASCADE`；`UNIQUE(tenant_id, action_id)` |
| `approval_ref` | UUID | `tool_approvals(id)` — **现有审批记录，不新建审批语义** |
| `arguments_sha256` | CHAR(64) | 审批时的参数摘要 |
| `status` | VARCHAR(24) | `pending` `approved` `rejected` `expired` |

**硬约束：** 审批通过后若 `computer_actions.arguments_sha256` 与本表 `arguments_sha256` 不一致，动作必须被拒绝（对应 spec 攻击场景 7「审批通过后，原始 Action 参数发生变化」）。

### 4.10 表清单汇总

| 表 | 状态 |
| --- | --- |
| `computer_sessions` | 新建 |
| `computer_observations` | 新建 |
| `computer_actions` | 新建 |
| `computer_recordings` | 新建 |
| `computer_recording_steps` | 新建 |
| `computer_workflows` | 新建 |
| `computer_workflow_versions` | 新建 |
| `computer_workflow_runs` | 新建 |
| `computer_action_approvals` | 新建 |
| `computer_workflow_steps` | **不新建**（步骤定义在 DSL 内，执行状态走 `run_events` + `computer_actions`） |

即：**9 张新表 + 1 处 `devices` 字段扩展 + 1 处 `execution_runs.kind` CHECK 放宽**。

## 5. 存储策略（沿用现有系统）

| 数据 | 存储 | 依据 |
| --- | --- | --- |
| 元数据、状态、索引、版本、审计 | PostgreSQL | 现有约定 |
| 截图、录制片段、Workflow Artifact | 对象存储 + `artifacts` 表 `object_key` | `artifacts`(V044) + `services/artifacts/store.py` |
| 执行事件、断点续传 | `run_events` | V048 + `execution_events.append_run_event` |
| 技能定义 | `skill_definitions` / `skill_versions` | V032 / V033 |
| 模型与执行成本 | `cost_entries` / `model_usage` | V056 |
| 设备下发审计 | `device_requests` | V046 |

**禁止：** 把大量截图塞进 PostgreSQL JSONB；把图像 base64 放进 `invoke`/`result` 帧（`MAX_FRAME_BYTES = 2_000_000`）。

## 6. 迁移要求

| 项 | 要求 |
| --- | --- |
| 版本 | 磁盘最大 V134 → CC 首个迁移为 **V135**，写前先在 `docs/architecture/database-migration-registry.md` 登记 |
| 双目录 | `deployments/postgres/migrations` 与 `services/identity-java/src/main/resources/db/migration` 文件名与字节必须一致 |
| 版本常量 | `services/api/database.py` 的 `REQUIRED_SCHEMA_VERSION` 必须等于磁盘最大版本 |
| 校验 | `python scripts/check_migration_integrity.py`；`tests/test_contracts.py::test_flyway_migrations_are_ordered_and_synced` |
| RLS | 每张新表 `ENABLE` + `FORCE ROW LEVEL SECURITY` + `tenant_isolation` 策略 + `GRANT ... TO ipx_app` |
| 复合外键 | 一律 `(tenant_id, x_id)` 形式 |
| 跨租户测试 | 每张表必须有跨租户读写拒绝测试 |
| Clean Clone | 先在隔离 PostgreSQL 实例完成 Clean Clone 验证，通过后再部署开发库 |
| 禁止 | 修改已应用迁移；执行 Flyway repair；自行抢占版本号 |

**放宽 `execution_runs.kind` CHECK 时的额外检查（源自 `migration-governance.md` 的真实教训）：** 必须同时检查 `services/api/execution_events.py` 的 `RUN_KINDS`、所有 `INSERT INTO execution_runs` 路径、以及种子数据（`seed_agent_platform`），避免出现「约束已放宽但写入路径仍用旧值」或反向的「约束收窄但种子仍写旧值」。

## 7. 脱敏与保留

| 数据 | 规则 |
| --- | --- |
| 密码输入框内容 | **永不落库**；`sanitized_payload` 只记录「发生了输入」与字段角色 |
| 令牌、密钥、剪贴板内容 | 不落库、不进事件、不进日志 |
| 屏幕全文 | 不进普通日志；截图走对象存储并受 ACL 保护 |
| 模型完整提示词 | 不进 `run_events.payload`（沿用现有 `attributes` 字段约定：「不得放入密钥、原始文档全文或模型完整提示词」） |
| 观察结果 | 短期运行数据，按 `expires_at` 过期 |
| 执行经验 | 可归纳的经验记录，需与观察结果区分 |
| Skill | 经验证、版本化、授权的可执行能力 |

**硬约束：** 一次成功点击不得直接晋升为永久可信技能。
