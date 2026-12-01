# IPX Agent Board & Timeline · M2 技术设计

> 状态：待确认后实施
> 范围：M2 — Agent Board（Needs You / Working / Done）与 Agent Timeline
> 关系：接续 `docs/specs/ipx-workspace-engine/spec.md` 的 M2 章节
> 原则：只读投影现有 Agent Run / Execution / Approval / Cost 数据；不新增后端接口；不改业务数据模型

## 1. 目标与非目标

### 1.1 目标

1. 用三列 Board 直接投影现有运行数据，回答“谁在等我、谁在工作、谁已完成”。
2. 用 Timeline 展示单个 Agent Run 的执行历史、当前活动、耗时、Token 与成本。
3. 作为两个新视图接入 M1 Tab Runtime 与 Control 预设。
4. 卡片与时间线可跳转到现有任务详情、审批中心，不复制审批/取消等写操作。

### 1.2 非目标

- 不新建 Agent 状态机；Agent 状态与 Task 状态继续分离。
- 不新增后端接口、数据库字段或迁移。
- 不做拖拽分屏、Board 列排序、自定义列。
- 不做写操作（审批、取消、重试仍走现有页面）。
- 不改造任务详情页的 SSE 流；Timeline 只读取持久化事件。

## 2. 数据来源与映射

| 数据 | API / 类型 | 用途 |
| --- | --- | --- |
| 运行列表 | `api.agentRuns(50)` → `AgentRunSummary[]` | Board 三列、Timeline 运行选择器 |
| 运行详情 | `api.run(runId)` → `AgentRunDetail` | Timeline 步骤、答案、失败原因 |
| 运行事件 | `api.runEvents(runId, 0, 200)` → `RunEventPage` | Timeline 事件流、Token 汇总、当前活动 |
| 待审批 | `api.toolApprovals()` → `ToolApproval[]` | Needs You 独立审批卡、运行审批提示 |
| 工具执行 | `api.toolExecutions(100)` → `ToolExecution[]` | 审批经 `execution_id` 关联 `run_id`；卡片当前活动 |
| 成本 | `api.costs({ limit: 300 })` → `CostEntry[]` | 按 `agent_run_id` 汇总成本 |

字段约束：

- `AgentRunSummary` 提供 `status`、`agent_name`、`question`、`knowledge_base_name`、`model`、`step_count`、`created_at`、`updated_at`。
- `RunEventItem.payload` 中 `execution.usage.reported` 含 `prompt_tokens`、`completion_tokens`、`model`。
- `CostEntry.agent_run_id` 是本租户内按运行汇总成本的唯一关联键；无记录时显示 `—`。
- `ToolApproval` 无 `run_id`，必须通过 `ToolExecution.id === ToolApproval.execution_id` 间接关联；关联失败时作为“独立审批”展示。

## 3. 视图注册

新增两个单例视图，沿用 M1 的 `ViewName` + `PANEL` + `paint()` 机制。

### 3.1 `desktop/src/router.ts`

- `ViewName` 增加 `"agent-board"`、`"agent-timeline"`。
- `APP_SLUGS` 增加 `"agent-board"`、`"agent-timeline"`（slug 与视图名一致）。
- `routeHash()` 通过 `APP_VIEW_SLUG` 反向映射自动生效，无需额外改动。

### 3.2 `desktop/index.html`

在 `tasks` / `task-detail` 附近增加：

```html
<section class="view" data-panel="agent-board"></section>
<section class="view" data-panel="agent-timeline"></section>
```

### 3.3 `desktop/src/main.ts`

- `PANEL` 增加 `"agent-board": "agent-board"`、`"agent-timeline": "agent-timeline"`。
- 引入 `renderAgentBoard`、`renderAgentTimeline`。
- `panelHtml()` 增加两个 `case`。
- `navigate()` 增加：
  - `if (view === "agent-board") void loadAgentBoard();`
  - `if (view === "agent-timeline") void loadAgentTimeline();`
  - 离开 `agent-board` 时停止 Board 轮询；离开 `agent-timeline` 时停止 Timeline 轮询。
- `refreshCurrentView()` 增加两个分支。
- `tabMeta()` 增加两个分支：
  - Board：`tone = 有待审批/等待运行 ? "waiting" : 有运行中 ? "running" : "idle"`，标题 `Agent Board`。
  - Timeline：标题优先 `Run <短 id>`，`tone` 取选中运行状态。
- `TAB_FALLBACK_LABELS` 增加 `"agent-board": "Agent Board"`、`"agent-timeline": "Agent Timeline"`。

### 3.4 导航与预设

- `desktop/src/modes.ts`：在 `EXTENSION_GROUPS` 的 “Agent” 分组增加：
  - `{ view: "agent-board", label: "Agent Board", icon: ICONS.board }`
  - `{ view: "agent-timeline", label: "Agent Timeline", icon: ICONS.timeline }`
  - `ICONS` 增加 `board`（三列）与 `timeline`（折线 + 节点）两个图标。
- `desktop/src/workspace/layout/presets.ts`：Control 预设改为
  `tabs: ["agent-board", "agent-timeline", "tasks"]`，其余偏好不变。
- M1 Schema 不升级：`isViewName()` 自动接受新视图；旧导出文件导入到新版本时保留，新导出文件导入旧版本时按既有规则丢弃未知面板并提示。

## 4. 状态切片

在 `main.ts` 的 `state` 中新增两个只读切片：

```ts
board: {
  runs: [] as AgentRunSummary[],
  approvals: [] as ToolApproval[],
  executions: [] as ToolExecution[],
  costs: [] as CostEntry[],
  loading: false,
  error: null as string | null,
  updatedAt: null as number | null,
  timer: null as number | null,
},
timeline: {
  runs: [] as AgentRunSummary[],
  runId: null as string | null,
  detail: null as AgentRunDetail | null,
  events: [] as RunEventItem[],
  eventsTerminal: false,
  costs: [] as CostEntry[],
  loading: false,
  error: null as string | null,
  updatedAt: null as number | null,
  timer: null as number | null,
},
```

`timeline.runId` 同步到 `localStorage["ipx.desktop.agentTimeline.runId"]`，仅作为 UI 选择记忆，不进入布局 Schema。

## 5. 加载与刷新

### 5.1 `loadAgentBoard(verbose = false)`

并行请求：

```ts
Promise.allSettled([
  api.agentRuns(50),
  api.toolApprovals(),
  api.toolExecutions(100),
  api.costs({ limit: 300 }),
])
```

- 成功项写回；失败项记录首个错误，页面顶部显示 `admin-error` 风格提示。
- `loading` 仅在首屏（无数据）时为 true，轮询静默更新。
- 完成后 `paint()`（仅 `state.view === "agent-board"`）。
- 启动 10 秒轮询；`document.hidden` 时跳过请求；离开视图时清除。
- `verbose` 用于手动刷新失败 toast。

### 5.2 `loadAgentTimeline(runId?, options = { quiet?: boolean })`

1. 取运行列表：`api.agentRuns(50)`。
2. 选定运行：入参 > 当前选中 > 列表首条。
3. 并行请求选中运行：
   - `api.run(runId)`
   - `api.runEvents(runId, 0, 200)`
   - `api.costs({ limit: 300 })`（仅首屏或手动刷新，轮询不重复拉取）
4. 写回 `timeline.*`，`paint()`。
5. 若状态为 `queued` / `running` / `waiting_approval` / `waiting_input`，启动 8 秒轮询；进入终态或离开视图时停止。
6. 运行详情失败：保留事件与列表，显示错误条；运行不存在时回退到列表首条。

## 6. Agent Board

### 6.1 分组规则

| 列 | 条件 |
| --- | --- |
| Needs You | `status ∈ {waiting_approval, waiting_input, paused}` 的运行；外加无法关联到运行、`status === "pending"` 的审批 |
| Working | `status ∈ {queued, running, in_progress}` |
| Done | `status ∈ {completed, succeeded, failed, cancelled, canceled}`，按 `updated_at` 倒序，最多 20 张 |

排序：

- Needs You：有待审批的运行优先，其次 `updated_at` 倒序。
- Working：`updated_at` 倒序。
- Done：`updated_at` 倒序。

### 6.2 卡片内容

运行卡：

- 标题：`question`（最多两行，CSS line-clamp）。
- 状态：`statusChip(run.status)`。
- 元信息：`agent_name || "自动路由"`、`knowledge_base_name || "全部知识库"`、`model || "默认模型"`。
- 指标：`step_count` 步、耗时（`created_at → updated_at`，运行中显示至今）、成本（按 `agent_run_id` 汇总）。
- 当前活动：
  - 有待审批：`等待审批：<tool_name>`（来自关联审批）。
  - 否则取该运行最新一条 `ToolExecution`：`执行中：<tool_name>` 或 `最近：<tool_name> · <status>`。
  - 无执行记录：显示最近事件类别或 `等待 Agent 开始执行`。
- 操作：主按钮进入 Timeline；次按钮“详情”进入任务详情；审批提示进入审批中心。

独立审批卡：

- 标题：`审批：<tool_name>`。
- 元信息：`riskChip(risk_level)`、`requested_email || requested_by`、`created_at`、过期时间。
- 操作：进入审批中心。

### 6.3 布局

- 头部：标题、一句说明、统计（Needs You / Working / Done 数量）、刷新按钮、“任务列表”按钮。
- 主体：`agent-board` 三列网格；列头显示名称与数量；列内卡片纵向排列。
- 宽度不足 1100px 时改为单列堆叠。
- 空列使用 `emptyState()`；首屏无数据时显示加载态；请求失败显示错误条但保留已有卡片。

### 6.4 交互

| 属性 | 行为 |
| --- | --- |
| `data-board-run="<runId>"` | `navigate("agent-timeline")` 并选中该运行 |
| `data-board-detail="<runId>"` | `openTask(runId)` |
| `data-board-approval` | `navigate("approvals")` |
| `data-refresh` | 走现有 `refreshCurrentView()` |

事件处理插入 `main.ts` 全局 click 委托，位于 `[data-run-id]` 分支之前，避免卡片误触发任务详情。

## 7. Agent Timeline

### 7.1 布局

两栏：

- 左栏：最近 50 条运行列表，显示状态点、`question` 截断、Agent、`fmtTime(updated_at)`；当前选中高亮；点击切换运行。
- 右栏：选中运行详情。

右栏结构：

1. 头部：问题标题、`statusChip`、Agent / 模型 / 知识库、刷新按钮、“任务详情”按钮。
2. 指标行：
   - 总耗时：`created_at → updated_at`（运行中为至今）。
   - 步骤数：`detail.steps.length`。
   - Token：汇总全部 `execution.usage.reported` 的 `prompt_tokens + completion_tokens`。
   - 成本：按 `agent_run_id` 汇总 `CostEntry.amount`，附币种。
3. 当前活动：最新未完成步骤（`running` / `waiting`）优先；否则最新事件类型；否则“已结束”。
4. 执行时间线：按 `aggregate_version` 升序渲染最多 200 条事件，每行显示 `HH:mm:ss`、友好事件名、摘要（工具、步骤、耗时、错误、Token/模型、答案长度）。
5. 步骤表：工具、状态、耗时、错误摘要。
6. 失败原因：`detail.error` 存在时显示。
7. 答案摘要：有 `detail.answer` 时显示前 600 字并提供“任务详情”入口。

### 7.2 事件友好名

复用移动端既有映射（`mobile/src/lib/format.ts`）并落到桌面端本地常量：

`execution.run.started/succeeded/failed/waiting_approval/waiting_input/cancelled`、
`execution.step.*`、`execution.tool.*`、`execution.plan.created`、
`execution.usage.reported`、`execution.answer.ready`、`execution.question.*`、
`execution.message.created`、`execution.harness.started`、`execution.team.*`。
未知类型回退为去掉 `execution.` 前缀的原字符串。

### 7.3 交互

| 属性 | 行为 |
| --- | --- |
| `data-timeline-run="<runId>"` | 选中并加载该运行 |
| `data-timeline-detail` | `openTask(当前 runId)` |
| `data-refresh` | 重新加载当前运行（含成本） |
| 空列表 | `emptyState("还没有运行记录", ...)`，提示先去任务中心发起任务 |

## 8. 样式

文件：`desktop/src/herdr.css`（M1 布局样式所在文件）。

新增类：

- `.agent-board`：`display:grid; grid-template-columns:repeat(3,minmax(0,1fr)); gap:16px;`
- `.agent-col`、`.agent-col-head`、`.agent-col-count`、`.agent-col-body`。
- `.agent-card`、`.agent-card-main`、`.agent-card-title`、`.agent-card-meta`、`.agent-card-stats`、`.agent-card-activity`、`.agent-card-actions`。
- `.agent-approval-note`（Needs You 提示条）。
- `.agent-timeline`：`grid-template-columns:280px minmax(0,1fr);`
- `.agent-run-list`、`.agent-run-item`（含 `.active`）。
- `.agent-metrics`、`.agent-metric`。
- `.agent-event-list`、`.agent-event`、`.agent-event-time`、`.agent-event-dot`（`.failed` / `.waiting` / `.done`）。
- 响应式：`@media (max-width: 1100px)` Board 单列、Timeline 运行列表折叠为顶部横向滚动。

颜色只使用 `tokens.css` 中的 `--ipx-*` 变量；卡片背景 `--ipx-surface`、边框 `--ipx-line`、弱化文字 `--ipx-muted`、品牌色 `--ipx-brand`。

## 9. 边界与错误处理

- 无审批/无成本/无事件：显示 `—` 或对应空态，不报错。
- 审批关联失败：降级为独立审批卡，不阻塞 Board。
- 运行列表为空：Board 三列均为空态；Timeline 显示全局空态。
- 轮询请求失败：保留旧数据，头部错误条更新；不弹 toast（手动刷新才 toast）。
- 离开视图、窗口隐藏、退出登录时清除轮询计时器。
- 不执行任何 POST/PUT/DELETE；不修改 Agent / Task / Approval 数据。
- 布局导入仍复用 `normalizeLayout()`：未知面板丢弃并提示，新视图无需 Schema 迁移。

## 10. 代码组织

```
desktop/src/views/
  agent-shared.ts      # 分组/成本/活动/时间格式纯函数（Board 与 Timeline 共用）
  agent-board.ts       # renderAgentBoard()
  agent-timeline.ts    # renderAgentTimeline()
```

`agent-shared.ts` 只导出纯函数，便于临时 esbuild 冒烟验证，不依赖 DOM：

- `AGENT_NEEDS_STATUSES`、`AGENT_WORKING_STATUSES`、`AGENT_DONE_STATUSES`
- `groupRuns(runs, approvals, executions)` → `{ needs, working, done }`
- `costByRun(costs)` → `Map<string, { amount: number; currency: string }>`
- `pendingApprovalsByRun(approvals, executions)` → `Map<string, ToolApproval[]>`
- `latestExecutionByRun(executions)` → `Map<string, ToolExecution>`
- `usageTotals(events)` → `{ prompt: number; completion: number; total: number }`
- `formatAmount(amount, currency)`、`formatRunDuration(start, end)`、`eventLabel(type)`、`eventSummary(event)`

## 11. 验证

1. `cd desktop && npm run typecheck`
2. `cd desktop && npx vite build --logLevel warn`
3. 手工冒烟：
   - 布局菜单切到 Control，确认出现 Agent Board / Agent Timeline 两个 Tab。
   - Board 三列分组与计数正确；点击卡片进入 Timeline，点击“详情”进入任务详情，点击审批提示进入审批中心。
   - Timeline 运行切换、指标、事件、步骤、失败原因正常；运行中 8 秒刷新，完成后停止。
   - 空账号/无运行/无审批时不报错。
   - 导出布局 → 重置 → 导入，两个新 Tab 恢复。
4. 只读检查：新增代码不包含 `api.` 写方法调用（审批、取消、重试、创建）。

## 12. 审批点

实施前需确认：

1. 新增视图名 `agent-board` / `agent-timeline` 与 Control 预设 `["agent-board","agent-timeline","tasks"]`。
2. Board 仅按上述状态分组，不引入新的 Agent 状态。
3. Timeline 轮询间隔 8 秒、Board 10 秒，离开视图即停止。
4. 所有操作只跳转现有页面，不在 Board/Timeline 内执行写操作。
