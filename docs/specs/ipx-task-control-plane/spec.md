# IPX 统一任务控制面与图表 Skill 产品化规格

更新日期：2026-12-02
状态：已实现
来源：`docs/diagram-design-and-ghost-downloader-adoption.md`

## 1. 目标

把研究文档中的建议落成可运行能力，覆盖六个阶段：

1. **Diagram Design 产品化**：固定 IPX 品牌 Profile，输出自包含 HTML/SVG，发布为可版本化 Artifact。
2. **统一任务体验**：以 `execution_runs` + `run_events` 为唯一事实源，新增 `/api/task-control` 产品视图，桌面/手机/CLI 共用 `task_id == run_id` 与 `sequence` 游标。
3. **可恢复控制**：pause/resume/cancel/input/wait 按真实能力返回；不支持的动作明确 409，不伪装成功。
4. **编码审查闭环**：Task 详情聚合子任务、变更快照、验证结果与待审批项。
5. **手机接管**：手机复用同一 Run 身份与能力矩阵，聚焦摘要、追问、审批、取消/恢复。
6. **统一 CLI**：`ipx task list/show/events/wait/cancel` 复用 HTTP API，不另起执行内核。

## 2. 非目标（本轮不做）

- 不新增与 `execution_runs` 并行的任务数据库，不复制 Agent 状态。
- 不为工作流/团队/协作/定时任务新造暂停与恢复内核；这些 kind 只提供只读任务视图。
- 不实现“运行中追加指令”（现有运行时没有该能力），`input` 仅回答 `waiting_input` 追问。
- 不集成 Ghost Downloader 的下载协议或任何 GPL-3.0 源码。
- 不重做桌面信息架构；只在现有任务/运行详情页面接入控制动作。
- 不新增移动端独立应用；手机继续使用同一 SPA 的运行详情接口。

## 3. 已核对现状

- `services/api/routers/tasks.py` 是**项目业务任务**（`/api/tasks`、成员、依赖、分配），不能复用为运行任务 API。
- `services/api/routers/runs.py` 已提供统一执行索引读取：`GET /api/runs`、`/api/runs/{id}`、`/events`（JSON/SSE，`Last-Event-ID`/`after` 续订）、`/changes`。
- `execution_runs`：`id, tenant_id, project_id, kind(agent|workflow|team|collaboration|autonomy), status, subject_id, parent_run_id, trace_id, created_by, created_at, started_at, completed_at, next_sequence, 用量与费用合计, permission_mode`。
- `run_events`：`(tenant_id, run_id, sequence)` 唯一，`event_type + payload` 已覆盖运行生命周期；`execution_events.py` 负责状态映射（`completed -> succeeded`）。
- `agent_runs`：`user_id, status, question, answer, error, permission_mode, resume_owner, resume_lease_expires_at, lease_generation`；`waiting_approval` / `waiting_input` 已存在。
- 审批恢复：`agent.py::internal_resume_agent_run()` 用租约原子抢占 `waiting_approval`，后台调用 `resume_run_in_background()`；`cancel_agent_run()` 已实现协作式取消。
- 追问：`agent_run_questions` + `POST /api/agent/questions/{id}/answer`，回答与恢复在同一事务内防重复。
- 设备归属：`device_requests(tenant_id, device_id, run_id, ...)`，可按设备过滤 Run。
- Artifact：`artifacts.run_id` 已存在；`store.publish()` 已支持 `run_id`，但发布路由未暴露。
- 定时任务：`agent_schedules` 由 `services/autonomy/worker.py` 经 `POST /api/agent/runs` 触发，Run 上没有 `schedule_id`，无法可靠查历史。
- Diagram Skill 已安装于 `skills/diagram-design/`，只有通用视觉规则，没有 IPX 品牌 Profile 与输出安全校验。
- 当前迁移最新为 `V083`，但 `REQUIRED_SCHEMA_VERSION = 81`，`tests/test_schema_version.py` 要求两者一致。

## 4. 设计 A：统一任务控制 API

### 4.1 路由与身份

新增 `services/api/routers/task_control.py`，在 `services/api/routers/__init__.py` 的 `ROUTERS` 中注册（放在 `runs.router` 之后）。

```text
POST /api/task-control/preview
POST /api/task-control/tasks
GET  /api/task-control/tasks
GET  /api/task-control/tasks/{task_id}
GET  /api/task-control/tasks/{task_id}/events
POST /api/task-control/tasks/{task_id}/pause
POST /api/task-control/tasks/{task_id}/resume
POST /api/task-control/tasks/{task_id}/cancel
POST /api/task-control/tasks/{task_id}/input
POST /api/task-control/tasks/{task_id}/wait
```

- `task_id` 就是 `execution_runs.id`，也就是 `agent_runs.id`；不引入第二套 ID。
- 可见性复用 `runs._authorized_run()`：Run 创建者或管理员；列表对非管理员只返回 `created_by = auth.sub`。
- 所有动作写 `audit()`；accepted 的动作再写一条 `run_events` 持久事件。被拒绝的动作不写事件。

### 4.2 状态与能力矩阵

对外状态直接使用 `execution_runs.status`：`queued|running|waiting_approval|waiting_input|succeeded|failed|cancelled|uncertain`。终态为 `succeeded|failed|cancelled`；`uncertain` 需要人工对账，不算终态。

每个任务快照返回：

```json
{
  "actions": {
    "pause":  {"supported": false, "reason": "当前 Harness 不支持运行中暂停"},
    "resume": {"supported": true, "states": ["waiting_approval"]},
    "cancel": {"supported": true, "states": ["queued", "running", "waiting_approval", "waiting_input"]},
    "input":  {"supported": true, "states": ["waiting_input"]},
    "wait":   {"supported": true}
  }
}
```

按 kind 的实际支持：

| kind | list/get/events/wait | preview/create | pause | resume | cancel | input |
| --- | --- | --- | --- | --- | --- | --- |
| `agent` | 是 | 是 | 409 `unsupported_action` | 仅 `waiting_approval` | 是（幂等） | 仅 `waiting_input` |
| `workflow` / `team` / `collaboration` / `autonomy` | 是（只读） | 409 `unsupported_action` | 409 | 409 | 409 | 409 |

不支持的动作统一返回 409：

```json
{"detail": {"code": "unsupported_action", "action": "pause", "kind": "agent",
  "reason": "当前 Harness 不支持运行中暂停，请取消或等待完成", "supported": false}}
```

### 4.3 预览

`POST /api/task-control/preview`

请求（`TaskPreviewRequest`）：

```json
{
  "kind": "agent",
  "question": "梳理 IPX Run 生命周期",
  "agent_id": "可选",
  "knowledge_base_id": "可选",
  "permission_mode": "default|auto|read_only",
  "project_id": "可选",
  "model_profile_id": "可选",
  "allowed_tools": ["可选工具名"],
  "max_risk_level": "LOW|MEDIUM|HIGH|CRITICAL"
}
```

行为：

1. `kind != "agent"` → 409 `unsupported_action`。
2. 校验 Agent 存在且 active；未指定时取默认 `Knowledge Assistant`，不存在则 404。
3. `resolve_harness()` 失败原样转 400（未配置的外部 Harness 不创建 Run）。
4. 校验知识库归属（有 `kb_id` 时）。
5. 查询已存在的 workspace 行（按 tenant/user/agent）；**不创建目录、不写库**。没有则返回 `workspace: {"id": null, "path": null}` 并加 warning。
6. 预算提示：`IPX_RUN_BUDGET_USD`（浮点或 null）+ 本月 `model_usage.cost_usd` 合计 + `IPX_MONTH_BUDGET_USD`。
7. 返回绑定工具（`tool_definitions` + `agent_tool_bindings`）：`name/risk_level/requires_approval`，不探测设备在线状态。

响应：

```json
{
  "kind": "agent",
  "agent": {"id": "...", "name": "..."},
  "harness": {"id": "...", "name": "...", "kind": "native", "protocol": ""},
  "permission_mode": "default",
  "workspace": {"id": null, "path": null, "will_create": true},
  "tools": [{"name": "workspace_read", "risk_level": "LOW", "requires_approval": false}],
  "budget": {"run_limit_usd": null, "month_spend_usd": 0.0, "month_limit_usd": null},
  "estimated_steps": null,
  "warnings": ["运行时会创建 Agent 工作区"],
  "actions": {"...": "同 4.2"}
}
```

### 4.4 创建任务

`POST /api/task-control/tasks`，请求复用 `AgentRunRequest` 字段，并新增可选 `schedule_id`。

实现：在 `task_control.py` 内构造 `AgentRunRequest` 并直接 `await agent.create_agent_run(body, auth, db)`。不通过自调用 HTTP，避免双倍鉴权/事务。返回 201 + `4.5` 的快照。

`kind != "agent"` → 409 `unsupported_action`；其他 kind 用各自现有入口创建。

### 4.5 列表与详情

`GET /api/task-control/tasks`

查询参数：

| 参数 | 约束 | 说明 |
| --- | --- | --- |
| `limit` | 1–200，默认 50 | |
| `kind` | 24 字符内 | `execution_runs.kind` |
| `status` | 24 字符内 | `execution_runs.status` |
| `owner` | `me` 或 user id；默认 `me` | 管理员可传 `all` |
| `device_id` | UUID | `EXISTS device_requests dr WHERE dr.tenant_id=er.tenant_id AND dr.run_id=er.id AND dr.device_id=?` |
| `schedule_id` | UUID | 迁移后 `execution_runs.schedule_id=?` |
| `parent_id` | UUID | 只看直接子任务 |
| `before` | ISO 时间 | 游标分页：`created_at < before` |

响应为快照数组，列表项**不含**完整 `answer`，只含 `answer_preview`（前 240 字符）。

`GET /api/task-control/tasks/{task_id}` 返回：

```json
{
  "id": "...", "kind": "agent", "status": "waiting_approval",
  "created_by": "...", "created_at": "...", "started_at": "...", "completed_at": null,
  "project_id": null, "parent_run_id": null, "trace_id": "...",
  "next_sequence": 12,
  "usage": {"prompt_tokens": 0, "completion_tokens": 0, "cost_usd": 0.0},
  "agent": {"id": "...", "name": "...", "question": "...", "answer": "...", "error": ""},
  "permission_mode": "default",
  "pending_question": {"id": "...", "question": "...", "options": []},
  "pending_approval_id": "...",
  "children": [{"id": "...", "kind": "agent", "status": "running", "created_at": "..."}],
  "artifacts": [{"id": "...", "name": "...", "version": 1, "media_type": "text/html"}],
  "actions": {"...": "见 4.2"}
}
```

- `children`：`execution_runs.parent_run_id = task_id`。
- `artifacts`：`artifacts.run_id = task_id`，只返回元数据，不返回下载 URL。
- Agent 明细来自 `agent_runs`；非 agent kind 只返回索引层与子任务。

### 4.6 事件游标

`GET /api/task-control/tasks/{task_id}/events?after=0&limit=200`

- 复用 `runs._events_page()` 与 `runs._envelope()`，返回 `{task_id, status, events, next_after, terminal, sse_url}`。
- `sse_url = /api/runs/{task_id}/events?after=<next_after>`，桌面/手机需要实时流时继续用现有 SSE；两条路径读同一 `run_events.sequence`。
- `after` 语义与 `/api/runs/{id}/events?format=json` 完全一致，断线重连不会丢事件。

### 4.7 暂停

`POST .../pause`

- 当前所有 kind 都返回 409 `unsupported_action`，`reason` 说明“当前 Harness 不支持运行中暂停，请取消或等待完成”。
- 不修改任何状态。将来某个 Harness 声明 pause 能力时，再按 `harness_capabilities` 放开。

### 4.8 恢复

`POST .../resume`

- 仅 `kind == "agent"`。
- 读取 `agent_runs`，创建者或管理员才可操作。
- `waiting_approval`：原子抢占：

```sql
UPDATE agent_runs
SET status='running', answer='', error='', resume_owner=?, resume_lease_expires_at=?,
    lease_generation=lease_generation+1, updated_at=CURRENT_TIMESTAMP
WHERE id=? AND tenant_id=? AND status='waiting_approval'
RETURNING lease_generation
```

成功后把 `execution_runs.status='running', completed_at=NULL`，提交，`BackgroundTasks` 调度
`agent.resume_run_in_background(tenant, user_id, run_id, owner, generation)`，并写审计与
`append_run_event({"type":"run","status":"running","resumed_by":auth["sub"]})`。返回 202：

```json
{"task_id": "...", "status": "resuming", "accepted": true, "already_resuming": false}
```

- 抢占失败且当前 `running`：返回 200 `{"status":"already_resuming","accepted":true,"already_resuming":true}`（幂等）。
- `waiting_input`：409 `input_required`，带 `pending_question`。
- 终态：409 `not_resumable`，带当前状态。
- 其他状态：409 `invalid_state`。

### 4.9 取消

`POST .../cancel`

- 仅 `kind == "agent"`。
- 已是终态：返回 200 `{"task_id": "...", "status": "<终态>", "unchanged": true}`，不报错（幂等）。
- 否则调用现有 `agent.cancel_agent_run()`，返回 `{"task_id","status":"cancelled","unchanged":false}`。
- 取消会按现有逻辑停用待答问题、待审批与 `waiting_approval` 工具执行，并写 `done/cancelled` 事件。

### 4.10 输入

`POST .../input`，请求 `{"answer": "..."}`，`answer` 非空。

- 仅 `kind == "agent"` 且当前 `agent_runs.status == "waiting_input"`。
- 查该 Run 最新 pending question；没有则 409 `input_required`。
- 直接调用 `agent.answer_agent_question(question_id, AgentQuestionAnswerRequest(answer=...), background_tasks, auth, db)`，复用其事务防重复。
- 传入 `instruction` 字段或非 `waiting_input` 状态 → 409 `unsupported_action`，`reason="当前运行时不支持追加指令"`。
- 重复回答同一问题 → 现有 409 “Question has already been answered” 原样透出。

### 4.11 等待终态

`POST .../wait`，请求 `{"timeout_seconds": 30}`（1–300，默认 30）。

- 每 0.5 秒读一次 `execution_runs.status`；每轮 `db.rollback()` 释放快照，避免长事务。
- 终态返回 200 `{task: <4.5 快照>, terminal: true, timed_out: false}`。
- 超时返回 200 `{task: <快照>, terminal: false, timed_out: true}`。
- 只读动作，支持全部 kind；不写事件。
- 不阻塞事件循环：`await asyncio.sleep(0.5)`。

### 4.12 分页与租户隔离

- 所有 SQL 带 `tenant_id=?`；RLS 继续生效。
- 列表默认按 `created_at DESC`，`before` 游标用于 CLI/手机连续翻页。
- 不返回提示词全文、密钥或工具参数；事件 payload 沿用 `append_run_event` 的裁剪规则。

## 5. 设计 B：定时任务历史

### 5.1 迁移

新增 `deployments/postgres/migrations/V084__task_control_and_schedule_history.sql`：

```sql
ALTER TABLE agent_runs ADD COLUMN IF NOT EXISTS schedule_id UUID;
ALTER TABLE execution_runs ADD COLUMN IF NOT EXISTS schedule_id UUID;
CREATE INDEX IF NOT EXISTS idx_execution_runs_schedule
    ON execution_runs(tenant_id, schedule_id, created_at DESC)
    WHERE schedule_id IS NOT NULL;
```

- `services/api/database.py`：`REQUIRED_SCHEMA_VERSION = 84`（同时修正当前 81 落后于 V083 的问题）。
- 执行 `bash scripts/sync_migrations.sh` 同步 Java 迁移副本。

### 5.2 写入 schedule_id

- `services/api/routers/models.py::AgentRunRequest` 增加 `schedule_id: str | None = None`。
- `services/api/routers/agent.py::create_agent_run()` 透传 `schedule_id`。
- `execute_agent_run()` 增加 `schedule_id: str | None = None`，写入 `agent_runs.schedule_id` 与 `ensure_execution_run(..., schedule_id=...)`。
- `services/api/execution_events.py::ensure_execution_run()` 增加 `schedule_id` 参数并写入列。
- `services/autonomy/worker.py::dispatch()` 请求体增加 `"schedule_id": row["id"]`。

幂等策略：`ipx_claim_due_agent_schedules()` 在认领时推进 `next_run_at` 并 `SKIP LOCKED`，同一计划不会被两个 worker 同时认领；本轮不新增第二套幂等键。崩溃发生在认领后、派发前会丢一次触发，但不重复执行。

### 5.3 历史查询

`GET /api/autonomy/schedules/{schedule_id}/runs?limit=50&before=<iso>`

- 校验计划属于当前租户且当前用户可见（创建者或管理员）。
- 返回 `execution_runs` 快照：`id/status/created_at/started_at/completed_at/error/cost_usd`，`error` 取自 `agent_runs.error`。
- 按 `created_at DESC`，支持 `before` 游标。

## 6. 设计 C：CLI

新增包：

- `cli/__init__.py`
- `cli/ipx.py`

`pyproject.toml` 增加：

```toml
[project.scripts]
ipx = "cli.ipx:main"
```

配置：

- `--api`，默认 `IPX_API_URL`，再默认 `http://127.0.0.1:8000`
- `--token`，默认 `IPX_API_TOKEN`
- `--json` 输出原始 JSON
- 仅用标准库 `urllib.request`，不新增依赖

命令：

```text
ipx task list [--status S] [--kind K] [--limit N] [--json]
ipx task show <task_id> [--json]
ipx task events <task_id> [--after N] [--limit N] [--json]
ipx task wait <task_id> [--timeout SECONDS] [--interval SECONDS] [--json]
ipx task cancel <task_id> [--json]
```

- `wait` 循环调用 `/wait`（单次 30 秒），直到 `terminal` 或总超时；退出码：0 终态、3 超时、1 请求/鉴权错误。
- 人类可读输出：`id\tstatus\tkind\tcreated_at\tanswer_preview`。
- 409/404/422 时打印 `detail.reason` 或 `detail`，退出码 1。

## 7. 设计 D：Diagram Skill 产品化

### 7.1 品牌 Profile

新增 `skills/diagram-design/assets/ipx-brand.json`：

```json
{
  "version": 1,
  "font": {"sans": "Inter, 'PingFang SC', 'Noto Sans CJK SC', sans-serif",
           "mono": "'JetBrains Mono', 'SFMono-Regular', Consolas, monospace"},
  "palette": {
    "background": "#f7f7f5", "surface": "#ffffff", "text": "#1f2328",
    "muted": "#6b7280", "border": "#d0d7de", "accent": "#2563eb",
    "success": "#1a7f37", "warning": "#9a6700", "danger": "#cf222e", "info": "#0969da"
  },
  "semantic": {
    "client": "#0969da", "api": "#2563eb", "worker": "#8250df",
    "storage": "#1a7f37", "external": "#6b7280",
    "risk": "#cf222e", "approval": "#9a6700"
  },
  "node": {"radius": 8, "stroke": 1.5, "padding": 12},
  "limits": {"max_nodes": 9, "max_connectors": 12}
}
```

`skills/diagram-design/SKILL.md` 增加“IPX brand profile”小节：生成前读取该 JSON；只使用语义色；架构图按 client/api/worker/storage/external 分色；风险与审批使用 risk/approval；超出 `max_nodes/max_connectors` 时拆分为总览+细节。

### 7.2 输出安全校验

新增 `scripts/validate_diagram_html.py`（标准库 `html.parser`）：

- 上限 2 MiB。
- 错误：`<script>`、`<iframe>`、`<object>`、`<embed>`、`<base>`、`<form>`、`meta http-equiv=refresh`、任意 `on*` 事件属性、任意外部 `src`、`href/xlink:href` 为 `http(s):`、`//:` 或 `javascript:`、CSS `url(http|https|//)`。
- 警告：缺少 `<svg>`、缺少 `<title>`/`<desc>`、节点数超过品牌上限（粗计 `<rect>`+`<circle>`）。
- 输出：默认人类可读；`--json` 输出 `{path, errors, warnings}`；有 error 退出 1。

`SKILL.md` 明确：生成后运行该脚本，校验通过才发布 Artifact；未实际渲染不声称已目视检查。

### 7.3 Artifact 关联

`services/api/routers/artifacts.py`：

- `publish_artifact()` 与 `publish_artifact_version()` 增加 `run_id: str = Form(default="")`。
- 非空时调用 `runs._authorized_run(db, auth, run_id)` 校验可见性，再传给 `store.publish(..., run_id=...)`。
- `GET /api/artifacts` 增加 `run_id` 查询参数；`services/artifacts/store.py::list_artifacts()` 增加同名可选参数并在 SQL 中过滤。
- 不改变现有类型校验与大小上限。

## 8. 设计 E：桌面与手机

### 8.1 API 客户端

`desktop/src/app/api.ts` 增加：

- `TaskControlSnapshot`、`TaskControlEventPage`、`TaskActionCapability` 类型
- `listControlTasks(params)`、`getControlTask(id)`、`getControlTaskEvents(id, after)`、`cancelControlTask(id)`、`resumeControlTask(id)`、`answerControlTask(id, answer)`、`waitControlTask(id)`

所有请求走现有 `api` 封装与 Bearer Token。

### 8.2 运行详情页（桌面与手机共用）

`desktop/src/app/pages/RunDetailPage.tsx`：

- 加载 Run 时同时请求 `/api/task-control/tasks/{id}`，用返回的 `actions` 决定按钮：
  - `cancel.supported && 非终态` → “取消任务”
  - `resume.supported && status == waiting_approval` → “恢复运行”
  - `pending_question` → “回答追问”输入框
  - pause 永远不显示可点击按钮；在状态区显示 `actions.pause.reason`
- 操作成功后重新拉取快照与事件；失败展示 `detail.reason`。
- 事件区沿用 `next_sequence`；断线后用 `after=next_sequence` 继续拉取。

### 8.3 任务列表树

`desktop/src/app/pages/TasksPage.tsx`：

- 在现有项目任务区之外新增“运行任务”区块，数据来自 `listControlTasks`。
- 顶层只显示 `parent_run_id == null`；点击展开按 `parent_id` 拉取子任务，缩进显示 `kind/status/answer_preview`。
- 每行提供“查看详情”（跳 RunDetailPage）与“取消”（调用 `cancelControlTask`，成功后刷新）。
- 不改变现有项目任务的增删改逻辑。

### 8.4 手机

- 不新增页面；`/phone` 继续复用同一 SPA 与 `RunDetailPage`。
- 手机展示摘要、待答问题、审批入口、取消/恢复；不提供逐行编辑与完整 Diff（跳桌面）。
- 断线后按同一 `task_id + sequence` 恢复，不重复创建任务。

## 9. 文件清单

后端：

- 新增 `services/api/routers/task_control.py`
- 修改 `services/api/routers/__init__.py`（注册路由）
- 修改 `services/api/routers/models.py`（`AgentRunRequest.schedule_id`、任务控制请求模型）
- 修改 `services/api/routers/agent.py`（`schedule_id` 透传、`execute_agent_run` 写入）
- 修改 `services/api/execution_events.py`（`ensure_execution_run(schedule_id=...)`）
- 修改 `services/api/routers/autonomy.py`（计划历史查询）
- 修改 `services/autonomy/worker.py`（派发携带 `schedule_id`）
- 修改 `services/api/routers/artifacts.py`、`services/artifacts/store.py`（`run_id` 关联与过滤）
- 新增 `deployments/postgres/migrations/V084__task_control_and_schedule_history.sql`
- 修改 `services/api/database.py`（`REQUIRED_SCHEMA_VERSION = 84`）
- 同步 `services/identity-java/src/main/resources/db/migration/`

CLI 与图表：

- 新增 `cli/__init__.py`、`cli/ipx.py`
- 修改 `pyproject.toml`（`[project.scripts]`）
- 新增 `skills/diagram-design/assets/ipx-brand.json`
- 修改 `skills/diagram-design/SKILL.md`
- 新增 `scripts/validate_diagram_html.py`

桌面：

- 修改 `desktop/src/app/api.ts`
- 修改 `desktop/src/app/pages/RunDetailPage.tsx`
- 修改 `desktop/src/app/pages/TasksPage.tsx`

测试与契约：

- 新增 `tests/test_task_control.py`
- 新增 `tests/test_diagram_html_validation.py`
- 重新生成 `contracts/openapi/ipx-api-v1.json`
- 更新 `docs/progress.md`

## 10. 测试与验证

后端：

```bash
python3 -m pytest tests/test_task_control.py tests/test_autonomy.py tests/test_agent_questions.py \
  tests/test_artifacts.py tests/test_run_events.py tests/test_schema_version.py -q
python3 -m pytest tests/test_diagram_html_validation.py -q   # IPX_UNIT_ONLY=1 可无数据库运行
python3 scripts/export_openapi.py --check
```

`tests/test_task_control.py` 覆盖：

1. 列表/详情只返回本人任务，管理员可见全部，其他租户不可见（404）。
2. `device_id` 过滤：插入 `device_requests` 后只命中对应 Run。
3. 事件游标：先取 `after=0`，再用 `next_after` 续订，不重复、不丢失。
4. `pause` 返回 409 `unsupported_action`，状态不变。
5. `cancel` 对运行中任务生效；重复取消返回 200 `unchanged=true`。
6. `resume` 对 `waiting_approval` 抢占成功并调度后台任务；第二次返回 `already_resuming`。
7. `input` 回答 `waiting_input` 问题；重复回答 409；非等待状态 409 `unsupported_action`。
8. `wait` 对已终态立即返回；对运行中任务超时返回 `timed_out=true`。
9. `preview` 不创建 Run/Workspace；外部 Harness 未配置返回 400。
10. `kind=workflow` 的只读视图正常，动作全部 409。

`tests/test_diagram_html_validation.py` 覆盖：合法自包含 HTML 通过；`<script>`、外部 `src`、`onclick`、`javascript:`、CSS 外部 `url()` 被拒；缺 `<title>` 仅警告。

定时任务：

- 扩展 `tests/test_autonomy.py`：派发请求体含 `schedule_id`；`GET /api/autonomy/schedules/{id}/runs` 返回独立历史记录且租户隔离。

桌面：

```bash
cd desktop && npm run typecheck && npm run build
```

CLI 手工验证：

```bash
IPX_API_URL=http://127.0.0.1:8000 IPX_API_TOKEN=... ipx task list
ipx task show <id>
ipx task wait <id> --timeout 60
ipx task cancel <id>
```

图表：

```bash
python3 scripts/validate_diagram_html.py <generated>.html
```

## 11. 兼容性与回滚

- 新路由只读现有表；不改 `/api/runs`、`/api/agent/runs` 契约。
- 新迁移只加可空列与部分索引；旧代码忽略 `schedule_id`。
- CLI 与图表脚本为新增文件，不改变现有入口。
- Artifact 的 `run_id` 为可选表单字段，旧客户端不传时行为不变。
- 回滚代码时 V084 可保留；`REQUIRED_SCHEMA_VERSION` 需同步回退到实际迁移版本。

## 12. 验收标准

1. 桌面、手机与 CLI 通过同一 `task_id` 看到同一状态与同一事件序列。
2. pause 在任何情况下都不会返回“已暂停”；未支持时返回 409 且原因可读。
3. resume 只对 `waiting_approval` 生效且只能抢占一次；cancel 可重复调用不报错。
4. 定时任务每次触发产生独立 Run，可按计划查询历史，租户隔离。
5. `preview` 展示 Agent、Harness、权限、工作区、预算与工具审批属性，且不产生副作用。
6. Diagram Skill 生成的 HTML 通过安全校验后可发布为带 `run_id` 的 Artifact。
7. 后端目标测试、OpenAPI 检查、桌面 typecheck/build 全部通过。

## 13. 需要的批准

请确认：

- 统一任务 API 使用 `/api/task-control/tasks`，避免与现有 `/api/tasks` 项目任务冲突。
- 只有 `agent` kind 支持 create/resume/cancel/input；workflow/team/collaboration/autonomy 只读。
- pause 当前一律 409 unsupported，不提供“伪暂停”。
- 定时任务通过新增 `schedule_id` 列实现历史查询；沿用认领即幂等，不新增第二套幂等键。
- Diagram Skill 品牌 Profile + 校验脚本 + Artifact `run_id` 关联纳入本轮。
