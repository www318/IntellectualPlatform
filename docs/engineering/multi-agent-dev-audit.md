# 多智能体协同研发系统 · 现状审计

> 审计基准：`main` @ `04e6467`，迁移基线 Schema **V134**（126 个迁移，Baseline v1 冻结于 `d360f73`）。
> 审计方法：逐文件读取实现，不依据文档描述推断。凡标注 EXISTS 的能力均给出文件路径与符号名。
> 审计对象：外部建议「建立 Multi-Agent Software Engineering 系统 / IPX Software Factory」的可行性。

## 1. 结论

**建议的核心前提与 IPX 现状不符。** 多 Agent 协同研发所需的基础设施大部分已经存在且已投产，建议中假定需要新建的多数能力（任务状态机、角色分工、依赖图、委派限制、Agent 审 Agent 代码、Git Worktree、CI 门禁）在仓库中均已实现。

真正缺失的只有四项，且建议中或未识别、或未给出可执行方案：

| 缺口 | 影响 | 建议中是否识别 |
| --- | --- | --- |
| **OpenAPI → TypeScript 类型生成** | 前后端接口不一致的根因 | 提到「建议从 OpenAPI 生成 TS 类型」，但未给出方案 |
| **文件级写入范围约束（`files_scope`）** | 并行开发无强制边界，只能靠约定 | 提出 `files_scope` 字段，但未说明如何与现有权限体系协同 |
| **多 Agent 代码合并** | 无 Integration Agent、无自动冲突解决、无集成分支 | 提出「Integration Agent」，但与项目既有安全约束冲突 |
| **Worktree 与 Agent 绑定** | Agent 不会自动获得隔离工作区 | 提出用 worktree，但未说明与 `agent_team_tasks` 的关联 |

**不建议按建议新建「IPX Software Factory」独立工作区。** 理由见 §5。

## 2. 已存在的能力（禁止重建）

### 2.1 三套独立任务状态机 — `services/team/control_plane/`

[states.py](file:///Volumes/Samsung%20SSD%20860%20EVO%20500G%20Media/IntellectualPlatform/services/team/control_plane/states.py) 明确注释「Three independent state machines. Do NOT mix them」。

| 状态机 | 状态 | 终态 |
| --- | --- | --- |
| `TeamRunState` | `CREATED` `QUEUED` `RUNNING` `PAUSING` `PAUSED` `RESUMING` `WAITING_APPROVAL` `SUCCEEDED` `FAILED` `CANCELLED` | 后 3 个 |
| `TeamTaskState` | `PENDING` `ASSIGNED` `RUNNING` `WAITING_APPROVAL` `SUCCEEDED` `FAILED` `CANCELLED` | 后 3 个 |
| `AgentRunState` | `queued` `running` `completed` `failed` `cancelled` | 后 3 个 |

配套动作枚举：`TeamRunAction`(11 个) / `TeamTaskAction`(7 个) / `AgentRunAction`(4 个)。

**与建议的冲突：** 建议提出 8 态任务状态机（`BACKLOG`→`READY`→`ASSIGNED`→`IN_PROGRESS`→`REVIEW`→`INTEGRATION`→`TESTING`→`DONE`）。新建第三套状态机会违反项目已确立的「多路径实现会累积隐性维护负担」教训。现有 `TeamTaskState` 已覆盖 `PENDING`/`ASSIGNED`/`RUNNING`/`WAITING_APPROVAL`/终态，缺的只有 `REVIEW`/`INTEGRATION`/`TESTING` 语义。

### 2.2 状态迁移与不变量 — `transitions.py` / `invariants.py`

| 不变量 | 校验 |
| --- | --- |
| Team Run 必须绑定版本 | `team_version_id` 缺失 → `InvariantViolation` |
| Team Run 必须有配置快照 | `config_snapshot` 缺失 → 违反 |
| Team Run 必须有策略快照 | `policy_snapshot` 缺失 → 违反 |
| 终态必须有 `completed_at` | 终态缺时间戳 → 违反 |
| 非 `CREATED` 必须有 `started_at` | — |
| `PAUSED`/`RESUMING` 必须已启动 | — |
| Team Task 必须有 `team_run_id` | — |
| `ASSIGNED`+ 必须有 `agent_id` 与 `agent_version_id` | 版本钉住 |
| `attempt_number >= 1` | — |
| 团队成员不得重复 | `check_no_duplicate_members` |
| 版本一致性 | `check_version_consistency` |

### 2.3 委派限制 — `services/agent_runtime/delegation_policy.py` / `delegation_limits.py`

| 参数 | 默认值 |
| --- | --- |
| `DEFAULT_MAX_DEPTH` | 1（硬上限 `MAX_DELEGATION_DEPTH`） |
| `DEFAULT_MAX_CHILDREN` | 8 |
| `DEFAULT_MAX_TOTAL_RUNS` | 20 |
| `DEFAULT_MAX_CONCURRENT_CHILDREN` | 4 |
| `DEFAULT_MAX_EXECUTION_SECONDS` | 600 |

`delegation_limits.py` 的关键设计（文件注释明确）：**在调用方事务内、对已加锁的行计数**，因为「事务外计数是猜测」。并发槽位是 slot 制——子运行从创建到终态一直占槽，不是「查 `status='running'` 再插入」（后者是 read-then-write 竞态）。

### 2.4 Agent 团队策略与版本 — V112 `agent_team_*`

| 表 | 关键字段 |
| --- | --- |
| `agent_team_versions` | `version_number` `config_snapshot` `config_hash`；`UNIQUE(tenant_id, team_id, version_number)` |
| `agent_team_version_members` | `agent_id` `agent_version_id` `role` `execution_order` `config_override`；`UNIQUE(team_version_id, agent_id)` |
| `agent_team_policies` | `max_children`(10) `max_concurrent_children`(4) `max_total_runs`(20) `max_depth`(3) `max_token_budget`(500000) `max_cost_budget_usd`(50.0) `max_execution_seconds`(3600) `allowed_agents` `denied_agents` `allowed_tools` `denied_tools` `max_risk_level`(MEDIUM) `require_approval`(TRUE) |
| `agent_team_approvals` | `approval_type` `status ∈ {pending, approved, rejected, expired, cancelled}` `request_fingerprint` `expires_at` |
| `agent_team_events` | append-only；`UNIQUE(tenant_id, team_run_id, sequence)` |
| `agent_team_runs`（扩展） | `team_version_id` `config_snapshot` `policy_snapshot` `checkpoint_data` `pause_reason` `resumed_at` |
| `agent_team_tasks`（扩展） | `agent_version_id` `attempt_number` `previous_attempt_id` `operation_key` |

基础表 V042：`agent_teams`（`supervisor_agent_id` `max_parallel`(3) `max_tasks`(6)）、`agent_team_members`（`role` `ordinal`）、`agent_team_runs`、`agent_team_tasks`（`task_key` `instruction` `depends_on` JSONB `child_run_id` `result_summary`）。

**`agent_team_tasks.depends_on` + `team.py::task_levels()` 已实现 DAG 依赖分层。**

### 2.5 团队执行 — `services/agent_runtime/team.py`

| 项 | 值 |
| --- | --- |
| `MAX_TASKS_CEILING` | 12 |
| `MAX_PARALLEL_CEILING` | 4 |
| 子任务沙箱 | 固定 `restricted` |
| 子任务输入 | 只拿依赖任务的**摘要**，不是全文 |
| 计划校验 | `normalise_tasks()`：去重、必填字段、依赖解析、`depends_on` 规范化、DAG 分层 |

`execute_team_run()` 创建 `agent_team_runs`、supervisor run、子任务记录，按依赖摘要驱动子 Agent 执行。

### 2.6 Agent 审 Agent 代码 — `services/change_review/`（22 张表）

**这是建议中「一个 AI 写的代码，另一个 AI 如何审核」的完整实现。**

流水线：digest → session → 4 角色并行审查 → findings → 去重 → 冲突仲裁 → 决策 → 验证 → 人工复核。

| 角色 | 审查文件后缀 |
| --- | --- |
| `code` | `.py .rs .ts .tsx .js .jsx .go .java .sql .sh` |
| `security` | 上述 + `.yaml .yml .json` |
| `test` | `.py .rs .ts .tsx .js .jsx .go .java`（且路径含 test/spec） |
| `architecture` | `.py .rs .ts .tsx .js .jsx .go .java .sql` |

`schemas.py` 定义：`ROLES = {supervisor, code, security, test, architecture, reviewer}`、`SEVERITIES = {CRITICAL, HIGH, MEDIUM, LOW, INFO}`、`VERIFICATIONS = {UNVERIFIED, EVIDENCE_VALID, EVIDENCE_INVALID, CONFIRMED, REJECTED}`、`CATEGORIES` 含 `SECURITY` `PERFORMANCE` `ARCHITECTURE` `TEST_COVERAGE` `MAINTAINABILITY`。

`RawFinding` 继承 `Finding`，注释明确「Agent 原始输出；不可被后续验证或裁决覆盖」——这是审计不可篡改性设计。

**22 张表：** `change_review_sessions` `change_review_agents` `change_review_findings` `change_review_feedback` `change_review_finding_versions` `change_review_decision_runs` `change_review_decisions` `change_review_decision_evidence` `change_review_human_decisions` `change_review_conflict_groups` `change_review_conflict_members` `change_review_conflict_resolutions` `change_review_conflict_resolution_members` `change_review_conflict_arbitrations` `change_review_validation_runs` `change_review_validation_checks` `change_review_reviewer_executions` `change_review_review_assignments` `change_review_human_decision_history` `change_review_review_idempotency` `change_review_review_audit` `change_reviews`（另有 `change_digests`）。

**30+ API**（`routers/change_review_sessions.py`）：sessions CRUD、start、decision-runs、execute、agents、findings、finding versions、decisions、validations、conflicts、arbitrations、report、review-report、costs、human-decisions、human-reviews。

另有 `POST /api/code-reviews`（`routers/code_review.py`）：`MAX_FILES=1000` `MAX_GROUPS=8` `MAX_DIFF_CHARS=8000`，含 `_dedupe` 与 `_fit_budget`。

**架构边界（V098 注释）：** 所有模型调用复用 `model_usage` / `cost_entries`，所有执行复用 `execution_runs` / `run_events`。Change Review 未新建成本或事件系统。

### 2.7 任务 ↔ Agent 指派 — V055 `tasks` / `task_dependencies` / `task_assignments`

| 表 | 关键字段 |
| --- | --- |
| `tasks` | `project_id` `parent_task_id` `status ∈ {open, in_progress, blocked, done, cancelled}` `priority ∈ {low, medium, high, critical}` `assigned_user_id` `due_at` |
| `task_dependencies` | `dependency_type ∈ {blocked_by, related_to, duplicates}`；`UNIQUE(tenant_id, task_id, depends_on_task_id)`；环由应用层校验 |
| `task_assignments` | `agent_id` `agent_version_id` **`assignment_type ∈ {executor, reviewer, approver}`**；`UNIQUE(tenant_id, task_id, agent_id, assignment_type)` |

`execution_runs.task_id` 已存在（可空，历史 Run 保持 NULL），并有 `idx_execution_runs_task` 部分索引。

**`task_assignments.assignment_type` 已支持 executor / reviewer / approver 三种角色**——这是建议中「一个 AI 写、另一个 AI 审」的数据层基础。

### 2.8 Git Worktree — `desktop/src-tauri/src/workspace/git_local.rs`

| 函数 | 作用 |
| --- | --- |
| `git_worktree_list()` | `git worktree list --porcelain` |
| `git_worktree_create(workspace, path, branch)` | `git worktree add -b <branch> <path>`；分支已存在则拒绝 |
| `git_worktree_remove(workspace, path, force)` | 拒绝移除主 worktree；UI 不提供 `--force` |
| `checked_worktree_path()` | **安全校验** |

`checked_worktree_path()` 的约束（注释明确「比『任意绝对路径』更强的限制：一个被恶意编辑的按钮参数无法把 checkout 写到用户主目录之外」）：

1. 非空、不含 `\0`
2. 必须绝对路径
3. 禁止含 `..`（`Component::ParentDir`）
4. `canonicalize` 后的父目录必须在**仓库父目录内**
5. 目标不得等于或落在仓库自身内

检查点使用 `refs/ipx/checkpoints/{id}` 引用。

**缺失：** worktree 与 `agent_team_tasks` / `tasks` 无关联字段；Agent 不会自动获得隔离工作区。

### 2.9 CI 质量门禁 — `.github/workflows/ci.yml`（11 个 job）

| Job | 关键步骤 |
| --- | --- |
| `contracts-and-python` | `uv lock --check`、`generate_proto.sh`、`validate_contracts.py`、`export_openapi.py --check`、`check_migration_integrity.py`、`compileall`、`pytest -q`、`check_migration_integrity.py --database-url`（对照 `flyway_schema_history`） |
| `gateway` | `go test ./...`（services/gateway） |
| `feishu-connector` | `go test ./...` |
| `mcp-examples` | 跨语言 MCP 一致性（Python/Node/Go/Rust/Java + `make build-mcp-examples`） |
| `native` | C core + C++ search + `build_native.sh` + `test_native_engines.py` |
| `rust` | `cargo test --locked`（engines/rust-executor） |
| `java` | `sync_migrations.sh` + `mvn -B test` |
| `compose-config` | compose 与 prod overlay `config --quiet` + `bootstrap_secrets.sh` |
| `web` | `npm ci` + `npm run build` |
| `desktop` | `npm ci` + `npm run build` |
| `desktop-tauri` | `cargo check --locked --all-targets` |

**迁移完整性在跑测试前后各执行一次**（测试前查文件/版本/双目录/常量/Git，测试后查结构与历史一致）。

### 2.10 团队协作工作流与 API

| 项 | 位置 |
| --- | --- |
| Temporal 协作工作流 | `services/team/workflow.py`：信号驱动 pending commands、定时 persist 快照、超时/stalled task 检测 |
| 审计落盘 | `activities.py::persist_collaboration_snapshot()` — 同一事务内 upsert 快照 + temporal lifecycle + audit events |
| 团队 API | `/api/teams` `POST /api/teams` `DELETE /api/teams/{id}` `POST /api/teams/{id}/runs` `/api/team-runs` `/api/team-runs/{id}` `/api/team-runs/{id}/board` |
| 任务 API | `/api/tasks` CRUD + `/{id}/dependencies` + `/{id}/assignments` |
| Agent 任务控制 | `/api/task-control/preview` `tasks` `tasks/{id}` `tasks/{id}/events` `pause` `resume` `cancel` `input` `wait` |
| 失败策略 / 对账 | `control_plane/failure_policy.py`、`reconciliation.py`、`policy_engine.py`、`lifecycle_controller.py`、`versioning.py` |

## 3. 真实缺口

### 3.1 OpenAPI → TypeScript 类型生成（完全缺失）

**现状：** 仓库无 `openapi-typescript`、`openapi-generator`、`swagger-typescript`（已全库搜索确认）。`contracts/openapi/ipx-api-v1.json` 仅用于 CI 校验（`export_openapi.py --check`），`desktop/src` 与 `web/src` 的 API 类型为**手写**。

**影响：** 这是「前后端接口不一致」的根因。建议中「不能让前端自己定义一份，后端再定义另一份」的问题在 IPX 真实存在——现有 CI 只能保证 OpenAPI 快照与 FastAPI 路由一致，**无法保证前端手写类型与 OpenAPI 一致**。

**建议方向：** 引入 `openapi-typescript` 从 `contracts/openapi/ipx-api-v1.json` 生成类型，接入 CI 校验（生成结果与提交文件一致）。收益最大、风险最低。

### 3.2 文件级写入范围约束（`files_scope`）

**现状：** 全库搜索 `files_scope` / `file_scope` / `allowed_paths` / `path_allowlist` — **无任何实现**（唯一命中是无关的 `test_browser_integration.py`）。

现有权限体系的粒度：

| 层 | 字段 | 粒度 |
| --- | --- | --- |
| 工具级 | `agent_team_policies.allowed_tools` / `denied_tools` | 工具名 |
| 风险级 | `max_risk_level`、`tool_policy.SANDBOX_MAX_RISK` | 风险等级 |
| 设备级 | `device_capabilities(device_id, tool_name, granted, scope)` | 工具名 + scope 字符串 |
| 工作区级 | `Workspace::resolve`（Rust） | 路径前缀 |

**缺失：** 没有「这个 Agent 只能改这些文件」的强制边界。`device_capabilities.scope` 是自由文本（V046 注释：「额外约束，例如只允许某个子目录」），无强制语义。

**建议方向：** 给 `tasks` / `agent_team_tasks` 加 `files_scope`（glob 数组），在工具执行层（`execution.py` 的 device 分支或 `tool_policy`）强制校验，并加跨 Agent 文件重叠检测。**必须与现有 `allowed_tools` / `max_risk_level` 协同，不另建权限体系。**

### 3.3 多 Agent 代码合并

**现状：** 无 Integration Agent、无自动冲突解决、无集成分支概念。Change Review 只**审查** diff，不**合并**。

**与项目约束的冲突：**
- 「IPX Desktop 布局生成功能仅允许修改受控的 UI 配置，不得允许 Agent 任意执行前端代码」
- 「IPX Desktop Task 与 Git Worktree 联动不得作为安全沙箱，外部进程的网络、文件系统和凭证仍需独立限制」

自动合并需要先解决授权模型，不能直接实现。

### 3.4 Worktree 与 Agent 绑定

**现状：** `git_worktree_*` 是桌面端手动功能（用户在 UI 操作），与 `agent_team_tasks` / `tasks` 无关联字段。Agent 不会自动获得隔离工作区。

**建议方向：** 给 `agent_team_tasks` 加 `worktree_path` + `branch`，创建任务时自动 `git_worktree_create`，并复用 `checked_worktree_path()` 的安全校验。

### 3.5 Agent 实时监控界面

**现状：** `/api/team-runs/{id}/board` 提供团队看板数据，但无「哪个 Agent 正在改哪些文件」的视图（因为 `files_scope` 不存在）。

### 3.6 统一知识中心

**现状：** `docs/engineering/` 只有 2 个文件（`database-consolidation.md`、`e2e-smoke.md`）。建议列的 10 份文档中 8 份不存在。

**但内容已散落在：**
- `docs/architecture/`（`overview.md`、`agent-runtime.md`、`agent-team-control-plane-audit.md`、`agent-team-observability-audit.md`、`agent-team-production.md`、`migration-governance.md`、`database-migration-registry.md`、`open-source-absorption.md`、`ipx-architecture-inventory.md`）
- `docs/architecture/contracts/`（`ai-operations-v1.md`、`openapi-v1.yaml`、`schema-v1.sql`、`execution-event-v1.schema.json`）
- `contracts/`（`openapi/ipx-api-v1.json`、`json-schema/*.json`、`asyncapi/ipx-events.v1.yaml`）

**建议：** 不新建 10 份文档（会与现有文档重复），而是补一份索引指向现有位置。

## 4. 建议与项目既有约束的冲突

| 建议 | 冲突 |
| --- | --- |
| 引入 OpenHands / SWE-agent / LangGraph / CrewAI | 项目硬约束：「IPX 不得将 MinerU、RAGFlow、Dify、LiteLLM 等开源项目整体部署集成，避免被单一开源项目绑定」。只能借鉴设计 |
| Agent 自动合并代码 | 「不得允许 Agent 任意执行前端代码」；「Task 与 Git Worktree 联动不得作为安全沙箱」 |
| 新建 8 态任务状态机 | 现有已有 `TeamTaskState`(7 态) + `tasks.status`(5 态)；新建第三套违反「多路径实现会累积隐性维护负担」教训 |
| 新建 `docs/engineering/` 10 份文档 | 8 份内容已存在于 `docs/architecture/` 与 `contracts/`；新建会形成双份真相 |
| 新建「IPX Software Factory」独立工作区 | 导航架构已固定为五大专业工作台，34 个视图唯一归属；新增工作区需重新划分归属 |
| 用 Linear 管理 Agent 任务 | 现有 `tasks` / `task_dependencies` / `task_assignments` 已在 PostgreSQL 中；引入外部工具会形成第二套任务真相 |

## 5. 为什么不建议新建 Software Factory 工作区

1. **能力已存在。** §2 列出的 10 类能力全部已投产。新建工作区会把已有能力重新包装一遍。
2. **会形成双份真相。** 任务状态、Agent 角色、代码审查、Git 操作都已有权威实现；新建模块必须决定是复用还是另建，后者违反项目已确立的收敛原则。
3. **导航架构已冻结。** 项目约束明确「IPX 导航架构固定为五大专业工作台，所有 34 个视图唯一归属对应工作台，不得出现重复归属或未归类的页面」。
4. **建议中的「实时监控界面」依赖缺失的 `files_scope`。** 先补数据层，再谈界面。
5. **项目约束明确「IPX UI 必须严格匹配现有功能实现状态，不得为尚未实现的模块包装成可用产品能力，需明确标注 Implemented/Partial/Planned」。** 在 `files_scope` 与合并能力缺失时新建工作区，会产生大量 Planned 占位页面。

## 6. 建议的增量优先级（仅供决策，本次不实施）

| 优先级 | 增量 | 理由 | 依赖 |
| --- | --- | --- | --- |
| P0 | OpenAPI → TypeScript 类型生成 + CI 校验 | 消除前后端接口不一致根因；无架构风险 | 无 |
| P1 | `files_scope` + worktree 绑定 + 重叠检测 | 让并行开发有强制边界而非约定 | 需与 `tool_policy` / `device_capabilities` 协同设计 |
| P2 | Change Review 接入 Agent 产出的 PR | 复用 22 张表与 30+ API | 依赖 P1 的 `files_scope` |
| P3 | 团队看板增加「文件占用」视图 | 依赖 P1 | P1 |
| — | 自动合并 / Integration Agent | 与既有安全约束冲突，需先解决授权模型 | 需独立设计 |

## 7. 审计方法与局限

- 所有 EXISTS 判定均基于实际文件读取与符号确认，非文档推断。
- 未审计：`services/harness_kernel/` 插件装配细节、`services/a2a/`（Agent-to-Agent 协议）、`services/autonomy/`。这些可能包含额外的多 Agent 能力。
- 未审计：`web/src` 与 `mobile/` 的前端实现。
- 未运行任何测试或构建；本报告为静态代码审计。
- 迁移基线 V134 已冻结；任何新增迁移必须从 V135 起并先在 `docs/architecture/database-migration-registry.md` 登记。
