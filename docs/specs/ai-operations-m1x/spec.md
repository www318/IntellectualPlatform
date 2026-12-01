# AI Operations M1x 规格：实时运行、收件箱、Team 看板与模型服务

更新日期：2026-11-30
状态：待评审
关联：
- [M1 交付记录](../../architecture/integration-pack/06-m1-delivery.md)
- [AI Operations Contracts v1](../../architecture/contracts/ai-operations-v1.md)
- [Desktop 模式与路由](../../architecture/integration-pack/07-desktop-modes.md)

## 1. 目标

在已落地的 M1 执行底座（`execution_runs` + `run_events` + `/api/runs` SSE）上补齐四项：

1. Desktop 消费 Run 事件流：SSE 连接、断线续读、时间线状态。
2. 「需要你」收件箱：待审批、等待确认、近期失败。
3. Agent Team 看板与 Replay：Team Run 写入统一执行索引与事件，Desktop 提供看板与回放。
4. Run 增加 `permission_mode`；新增 Model Providers 管理 API 与 Desktop 页面。

不在本次范围：OSC 7501、多机执行目标、Computer Use、价格/成本账本（V049 草案）、项目成员 ACL、事件归档。

## 2. 现状与缺口（已核对）

已实现：

- `deployments/postgres/migrations/V047__projects_and_execution_core.sql`：`projects`、`model_providers`、`model_profiles`、`harnesses`、`agent_versions`、`execution_runs`。
- `deployments/postgres/migrations/V048__run_events_and_usage_attribution.sql`：`run_events`、归因列。
- `services/api/execution_events.py`：`append_run_event()`、`ensure_execution_run()`、`mark_execution_status()`，只支持 `kind='agent'`。
- `services/api/routers/runs.py`：Run 列表/详情、JSON 事件分页、SSE 回放与 `Last-Event-ID`。
- `services/api/routers/agent.py::execute_agent_run()`：创建 `agent_runs` + `execution_runs`，事件先落库再推送。
- `desktop/src/views/detail.ts`：已渲染事件列表；`desktop/src/main.ts` 用 2 秒轮询 `api.runEvents()`。

缺口：

- Desktop 没有 SSE 客户端；断线只能靠轮询，且没有「实时/重连中」状态。
- 没有收件箱聚合 API 与页面；待审批只在审批中心出现。
- Team Run 不写 `execution_runs` / `run_events`；`append_run_event()` 的 `RUN_KIND` 固定为 `agent`。
- 没有 `permission_mode` 列/字段/执行语义。
- `model_providers` / `model_profiles` 只有表，没有 API 与页面。
- 新路由会使 OpenAPI 快照与代码不一致。

## 3. 设计决策

### 3.1 permission_mode

枚举与语义：

| 值 | 语义 | 工具过滤 | 审批 |
| --- | --- | --- | --- |
| `default` | 现状 | 按 `max_risk_level` 与 allowlist | HIGH / CRITICAL 或绑定要求审批时挂起 |
| `auto` | 自动执行 | 同上 | 仅 CRITICAL 需人工审批 |
| `read_only` | 只读分析 | 强制 `max_risk_level=LOW`，排除 `requires_approval` 工具 | 不产生审批；非 LOW 工具在执行器层拒绝 |

- 新 Run 使用请求值；恢复（resume）旧 Run 沿用已存值，与 `sandbox_profile` 一致。
- 委派子运行仍强制 `restricted` 沙箱，不因父 Run 的 `auto` 提权。
- DB 默认 `default`，历史数据无需回填。

### 3.2 收件箱

`GET /api/inbox` 聚合三类事项，全部租户隔离：

| kind | 来源 | 规则 |
| --- | --- | --- |
| `approval` | `tool_approvals` | `status='pending'`；管理员看租户内全部，普通用户只看 `approver_user_id=自己` 或 `requested_by=自己` |
| `question` | `execution_runs` | `status='waiting_approval'` 且没有对应 pending approval 的运行；提示「运行等待你的确认」 |
| `failure` | `execution_runs` | `status='failed'` 且 `created_at` 在 7 天内；管理员看租户，普通用户只看自己创建 |

- 排序：`approval` 优先，其次 `question`，最后 `failure`；同类按时间倒序。
- `counts` 始终返回三类总数，不受 `kinds` 过滤影响。
- 不新增表；「提问」没有独立消息表，以暂停中的运行作为待确认事项。

### 3.3 Team 看板与 Replay

- Team Run 使用自身 `id` 作为统一 Run id；`execution_runs.kind='team'`，`subject_id=id`。
- 事件类型：

| 内部事件 | 执行事件 | 负载 |
| --- | --- | --- |
| `team_started` | `execution.team.started` | `team_id`、`task_count`、`max_parallel` |
| `team_task_started` | `execution.team.task.started` | `task_key`、`title`、`agent_id` |
| `team_task_finished` | `execution.team.task.succeeded` / `.failed` | `task_key`、`title`、`status`、`child_run_id`、`error` |
| `team_done` | `execution.team.succeeded` / `.failed` | `status`、`failed`、`summary` |

- 状态映射：`RUNNING→running`、`PENDING→queued`、`completed→succeeded`、`partial→failed`、`failed→failed`、`SUCCEEDED→succeeded`、`FAILED→failed`。
- 看板读取现有 `agent_team_runs` / `agent_team_tasks`，按状态分列；Replay 直接复用 `GET /api/runs/{id}/events`。
- 事件写库失败只记日志，不阻断团队执行。

### 3.4 Desktop 实时链路

- 用 `fetch` + `ReadableStream` 实现 SSE（EventSource 不能带 `Authorization`）。
- 首次 `after=0`；每收到事件更新游标；断线后从最后 `aggregate_version` 重连。
- 退避：1s → 2s → 4s → 8s，上限 8s；连续两次失败降级为现有 2s JSON 轮询。
- 收到终态事件或离开详情页时关闭连接。
- 事件按 `aggregate_version` 去重、升序追加。

### 3.5 Model Providers

- 只管理非敏感配置；`auth_ref` 只存环境变量名，禁止明文密钥。
- 写操作要求管理员；读操作租户内可见。
- 删除 Provider 级联删除 Profile；不做软删除。

## 4. 详细改动

### 4.1 数据库

新增 `deployments/postgres/migrations/V049__run_permission_mode.sql`，并同步到
`services/identity-java/src/main/resources/db/migration/`（用 `scripts/sync_migrations.sh`）：

```sql
ALTER TABLE agent_runs
    ADD COLUMN IF NOT EXISTS permission_mode VARCHAR(16) NOT NULL DEFAULT 'default'
    CHECK (permission_mode IN ('default','auto','read_only'));
ALTER TABLE execution_runs
    ADD COLUMN IF NOT EXISTS permission_mode VARCHAR(16) NOT NULL DEFAULT 'default'
    CHECK (permission_mode IN ('default','auto','read_only'));
```

- `services/api/database.py`：`REQUIRED_SCHEMA_VERSION = 49`。

### 4.2 执行语义

`services/agent_runtime/approval_gate.py`

- `needs_approval(risk_level: str, binding_requires_approval: bool, permission_mode: str = "default") -> bool`
  - 非法模式抛 `ValueError`。
  - `read_only`：返回 `False`（工具已在上游过滤）。
  - `auto`：`risk_level == "CRITICAL"`。
  - `default`：现状 `risk_level in {"HIGH","CRITICAL"} or binding_requires_approval`。

`services/agent_runtime/execution.py`

- `build_step_executor(..., permission_mode: str = "default")`。
- 执行前：`read_only` 且 `row["risk_level"] != "LOW"` → `TransientToolError("tool not allowed in read-only mode", "policy_denied")`。
- 审批调用改为 `needs_approval(row["risk_level"], requires_approval, permission_mode)`。

`services/api/routers/models.py`

- `QueryRequest`、`AgentRunRequest` 增加：
  `permission_mode: Literal["default", "auto", "read_only"] = "default"`。
- 新增 `ModelProviderCreateRequest`、`ModelProviderUpdateRequest`、
  `ModelProfileCreateRequest`、`ModelProfileUpdateRequest`（见 4.4）。

`services/api/routers/agent.py::execute_agent_run()`

- 读取：`mode = existing["permission_mode"] if existing else body.permission_mode`。
- 校验枚举；`read_only` 时把 policy 收紧为 `max_risk_level="LOW"`、`exclude_approval_required=True`。
- 插入 `agent_runs` 时写 `permission_mode`；构建执行器时传入。
- 事件 `run` 的 payload 增加 `permission_mode`。
- `ensure_execution_run(..., permission_mode=mode)`。

`services/api/execution_events.py`

- `append_run_event(tenant_id, run_id, event, *, kind="agent", created_by=None, permission_mode="default")`。
- `ensure_execution_run(..., kind="agent", permission_mode="default")`：写入/更新 `kind` 与 `permission_mode`。
- `map_event(event, run_id, sequence, run_kind="agent")`：payload 的 `run_kind` 使用真实类型。
- `PERSISTED` 增加 `team_started`、`team_task_started`、`team_task_finished`、`team_done`。
- 新增 team 事件映射（见 3.3）；`_STATUS` 增加 `pending`、`partial`、`budget_exceeded`。
- `RUN_KIND` 保留为默认值，不再作为唯一类型。

### 4.3 Run API

`services/api/routers/runs.py`

- `_run_view()` 增加 `permission_mode`。
- `GET /api/runs/{run_id}` 的 Agent 明细增加 `permission_mode`。

### 4.4 收件箱与模型服务 API

新增 `services/api/routers/inbox.py`

- `GET /api/inbox?kinds=approval,question,failure&limit=50`
- 返回：

```json
{
  "generated_at": "ISO8601",
  "counts": {"approval": 0, "question": 0, "failure": 0, "total": 0},
  "items": [
    {
      "id": "approval:<uuid>",
      "kind": "approval",
      "title": "工具执行等待审批",
      "subtitle": "mcp_write · HIGH",
      "status": "pending",
      "severity": "high",
      "run_id": "<uuid|null>",
      "approval_id": "<uuid|null>",
      "created_at": "ISO8601"
    }
  ]
}
```

- 复用 `runs.py` 的 `_is_admin` 判定；`require_admin` 抛出的 `HTTPException` 转成布尔。
- `question` 项按 `execution_runs.run_id` 关联 `agent_runs.question` 与 `agent_id`。
- `failure` 项标题取问题文本截断 80 字，副标题取错误截断 120 字。

新增 `services/api/routers/model_providers.py`

| 方法 | 路径 | 权限 | 说明 |
| --- | --- | --- | --- |
| GET | `/api/model-providers` | 登录 | 列表，含嵌套 profiles |
| POST | `/api/model-providers` | 管理员 | 创建 Provider |
| PATCH | `/api/model-providers/{id}` | 管理员 | 更新名称/地址/凭证引用/状态 |
| DELETE | `/api/model-providers/{id}` | 管理员 | 级联删除 Profile |
| POST | `/api/model-providers/{id}/profiles` | 管理员 | 创建 Profile |
| PATCH | `/api/model-profiles/{id}` | 管理员 | 更新 Profile |
| DELETE | `/api/model-profiles/{id}` | 管理员 | 删除 Profile |

- `auth_ref` 校验：空串或 `^[A-Z][A-Z0-9_]{2,80}$`。
- 响应绝不返回密钥值；只返回 `auth_ref` 名称。
- 唯一冲突返回 409；跨租户 404。

`services/api/routers/__init__.py`

- 注册 `inbox.router`、`model_providers.router`。

### 4.5 Team 事件与看板

`services/agent_runtime/team.py::execute_team_run()`

- 新增参数 `run_id: str | None = None`、`emit: Callable[[dict], None] | None = None`。
- 使用传入的 `run_id`；开始、每个任务开始/结束、最终状态调用 `emit({...})`。
- 事件在 DB 写入成功后发送；异常吞掉（只记录）。
- 子运行创建保持不变（`sandbox_profile="restricted"`）。

`services/api/routers/team.py`

- `POST /api/teams/{team_id}/runs`：先生成 `run_id`，定义 `emit` 调用
  `append_run_event(..., kind="team", created_by=auth["sub"])`，再传给 `execute_team_run`。
- 新增 `GET /api/team-runs/{run_id}/board`：

```json
{
  "run": {
    "id": "...", "team_id": "...", "team_name": "...", "objective": "...",
    "status": "completed", "error": "", "created_at": "...", "completed_at": "..."
  },
  "columns": {
    "pending": [], "running": [], "succeeded": [], "failed": []
  },
  "stats": {"total": 0, "pending": 0, "running": 0, "succeeded": 0, "failed": 0},
  "tasks": [
    {
      "id": "...", "task_key": "T1", "title": "...", "instruction": "...",
      "agent_id": "...", "agent_name": "...", "status": "SUCCEEDED",
      "depends_on": [], "child_run_id": "...", "result_summary": "...",
      "error": "", "started_at": null, "completed_at": null
    }
  ]
}
```

- 列映射：`PENDING→pending`、`RUNNING→running`、`SUCCEEDED→succeeded`、
  `FAILED/budget_exceeded→failed`；未知状态归入 `pending` 并在 `status` 保留原值。
- `agent_name` 通过 `agent_definitions.name` 左连接。
- 权限：Run 创建者或管理员；其他 403/404。

### 4.6 Desktop

`desktop/src/types.ts`

- 新增 `PermissionMode = "default" | "auto" | "read_only"`。
- `InboxKind`、`InboxItem`、`InboxResponse`、`ModelProvider`、`ModelProfile`、
  `TeamSummary`、`TeamRunSummary`、`TeamTask`、`TeamBoard`。
- `RunEventItem` 不变。

`desktop/src/api.ts`

- 新增 `streamRunEvents(runId, after, handlers, signal)`：fetch SSE、解析 `id/event/data`、
  401 时复用 `renewSession()` 重试一次、注释帧忽略。
- `api` 增加：
  - `inbox(kinds?)`
  - `modelProviders()` / `createModelProvider()` / `updateModelProvider()` /
    `deleteModelProvider()` / `createModelProfile()` / `updateModelProfile()` /
    `deleteModelProfile()`
  - `teams()` / `teamRuns()` / `teamBoard(runId)`
- `api.ask()` 与聊天流请求体支持 `permission_mode`。

`desktop/src/router.ts`

- `ViewName` 增加 `"inbox" | "teams" | "models"`。
- 路由 slug：workspace `inbox`；professional `inbox`、`teams`、`models`。
- `ADMIN_VIEWS` 增加 `teams`、`models`。

`desktop/src/modes.ts`

- Workspace「工作区」增加「需要你」(inbox)。
- Professional「执行」增加「Agent Team」(teams)；「配置」增加「模型服务」(models)。
- `NavItem` 增加 `badge?: "inbox"`，导航渲染时显示待办数量。

`desktop/src/main.ts`

- 事件状态改为 SSE：`connectRunEvents()` / `stopRunEvents()`；
  保存 `lastSequence`、`connection: "connecting" | "live" | "reconnecting" | "closed"`；
  失败两次后降级为 `refreshRunEvents()` 轮询。
- 新增 `state.inbox`：`{ items, counts, loading, error, loadedAt }`；登录后每 30 秒刷新；
  审批动作调用 `api.decideApproval` 后刷新。
- 新增 `state.teams`：`{ teams, runs, selectedRunId, board, loading, error }`。
- 新增 `state.models`：`{ providers, loading, error, editing }`。
- 新增 `state.chat.permissionMode`，持久化键 `ipx.desktop.chat.permission`。
- 面板分发增加 `inbox`、`teams`、`models`。
- 导航渲染函数按 `badge === "inbox"` 输出 `<span class="nav-badge">N</span>`。
- 事件委托增加收件箱批准/拒绝、Team 选择/回放控制、模型服务增删改。

新增 `desktop/src/views/inbox.ts`

- 顶部统计三张卡：待审批 / 待确认 / 近期失败。
- 过滤标签；列表项按 kind 显示图标、标题、副标题、时间、严重度。
- `approval` 行内「批准」「拒绝」按钮；`question`/`failure` 行「查看运行」。
- 空态文案：「没有需要你处理的事项」。

新增 `desktop/src/views/teams.ts`

- 左侧 Team Run 列表（名称、目标、状态、任务数、时间）。
- 右侧看板四列：待执行 / 执行中 / 已完成 / 失败；任务卡显示 `task_key`、标题、
  Agent、耗时、错误摘要。
- 底部 Replay：事件序列、播放/暂停、上一步/下一步、速度（1x/2x/4x）；
  播放时高亮当前事件的 `task_key`。
- 空态：无 Team 或无运行。

新增 `desktop/src/views/models.ts`

- Provider 卡片：名称、kind、base_url、auth_ref、状态、Profile 数。
- 内联创建表单：名称、kind、base_url、auth_ref。
- Profile 表格：名称、model、context_window、enabled；内联新增/编辑/删除。
- 管理员提示：非管理员隐藏写操作按钮。

`desktop/src/views/chat.ts`

- 新增权限模式下拉框，三种标签：
  - 标准（高风险需审批）
  - 自动（仅 CRITICAL 需审批）
  - 只读（仅低风险工具）

`desktop/src/views/detail.ts`

- 「基本信息」增加权限模式。
- 事件面板标题旁显示连接状态：实时 / 重连中 / 已结束 / 降级轮询。

`desktop/src/style.css`

- `.nav-badge`、`.inbox-*`、`.board-*`、`.replay-*`、`.model-provider-*`。

### 4.7 契约与文档

- 重新生成 `contracts/openapi/ipx-api-v1.json`（`python3 scripts/export_openapi.py`）。
- 在 `docs/architecture/integration-pack/06-m1-delivery.md` 增加「M1x 增量」小节：
  新 API、`permission_mode` 语义、Team 事件类型、Desktop 页面。
- 不修改 `docs/architecture/contracts/schema-v1.sql` 草案；以实际迁移为准。

## 5. 安全与兼容

- 所有新查询带 `tenant_id`；跨租户统一 404。
- 收件箱只读，审批动作仍走现有 `/api/tool-approvals/{id}/decision` 的角色校验，
  不新增绕行路径。
- `permission_mode` 只放宽审批，不放宽工具 allowlist、风险上限与租户边界；
  `read_only` 只会收紧。
- Team 事件不存提示词、文档全文或密钥；错误截断 1000 字。
- 迁移只加列，带默认值，可回滚为保留列；代码对缺列不做兜底（靠版本号拦截）。
- Desktop SSE 解析按块缓冲，避免 TCP 分片导致丢帧。

## 6. 验证

后端：

```bash
python3 -m pytest tests/test_permission_mode.py tests/test_inbox.py \
  tests/test_model_providers.py tests/test_team_board.py tests/test_run_events.py -q
python3 -m pytest tests/ -q
python3 scripts/validate_contracts.py
python3 scripts/export_openapi.py --check
bash scripts/sync_migrations.sh
```

Desktop：

```bash
cd desktop
npm run typecheck
npm run build
```

手工验收：

1. 聊天选择「只读」发起运行，Run 详情显示 `read_only`，高风险工具不产生审批。
2. 详情页连接事件流后关闭网络 5 秒，恢复后事件无缺口、无重复。
3. 制造一条失败运行与一条待审批，收件箱计数与列表正确，批准后审批项消失。
4. 运行一次 Team，看板四列与任务状态一致；Replay 可从 #1 播到终态。
5. 管理员创建 Provider/Profile，普通用户只读；删除 Provider 后 Profile 消失。

## 7. 风险与回退

| 风险 | 处理 |
| --- | --- |
| V049 未应用导致 API 启动失败 | `initialize` 已按 `REQUIRED_SCHEMA_VERSION` 拒绝旧库；部署时先跑 Flyway |
| Team 事件写库放大 DB 压力 | 单任务 2 条事件，事件写入失败不影响执行；后续可采样 |
| SSE 连接被代理缓冲 | 响应头已带 `X-Accel-Buffering: no`；Desktop 失败后降级轮询 |
| `read_only` 无 LOW 工具 | 返回 403 并提示切换权限模式，不静默空跑 |
| 收件箱误显示他人审批 | 普通用户仅匹配 `approver_user_id` 或 `requested_by`；管理员才放宽 |

## 8. 评审清单

- [ ] 同意 `permission_mode` 三值与 `auto` 仍保留 CRITICAL 人工审批。
- [ ] 同意收件箱「提问」以暂停运行定义，不新增消息表。
- [ ] 同意 Team Run 复用 `execution_runs`/`run_events`，不新建事件表。
- [ ] 同意 Team 事件类型命名 `execution.team.*`。
- [ ] 同意 Model Providers 写操作仅管理员、`auth_ref` 只存环境变量名。
- [ ] 同意 Desktop 先 SSE、失败两次后降级轮询。
- [ ] 同意本次不含价格/成本页面与项目成员 ACL。
