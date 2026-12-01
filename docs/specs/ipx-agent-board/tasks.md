# IPX Agent Board & Timeline · M2 任务清单

> 对应规格：`docs/specs/ipx-agent-board/spec.md`
> 执行顺序：视图注册 → 纯函数 → Board → Timeline → 集成 → 验证
> 约束：只读；不新增后端接口；不改业务数据模型

## [x] 任务 1：注册两个新视图

**文件**

- `desktop/src/router.ts`
- `desktop/index.html`
- `desktop/src/main.ts`
- `desktop/src/modes.ts`
- `desktop/src/workspace/layout/presets.ts`

**改动**

1. `ViewName` 增加 `"agent-board"`、`"agent-timeline"`；`APP_SLUGS` 增加同名映射。
2. `index.html` 在 `task-detail` 后增加两个 `<section class="view" data-panel="...">`。
3. `main.ts`：
   - `PANEL` 增加两项；
   - `panelHtml()` 增加两个 case（先接占位渲染，任务 3/4 再实现）；
   - `TAB_FALLBACK_LABELS` 增加两项；
   - `tabMeta()` 增加两个分支；
   - `navigate()` 增加两个 loader 调用与离开视图时停止轮询；
   - `refreshCurrentView()` 增加两个分支。
4. `modes.ts`：`ICONS` 增加 `board`、`timeline`；`EXTENSION_GROUPS` 的 “Agent” 分组加入两个导航项。
5. `presets.ts`：Control 预设改为 `["agent-board", "agent-timeline", "tasks"]`。

**验收**

- 深链 `#/app/agent-board`、`#/app/agent-timeline` 能进入对应视图。
- 扩展中心可看到两个入口；布局菜单 Control 包含两个 Tab。
- `npm run typecheck` 通过。

## [x] 任务 2：实现纯函数模块

**文件**

- 新建 `desktop/src/views/agent-shared.ts`

**改动**

实现并导出：

- 状态集合：`AGENT_NEEDS_STATUSES`、`AGENT_WORKING_STATUSES`、`AGENT_DONE_STATUSES`。
- `groupRuns(runs, approvals, executions)`：返回 `{ needs, working, done }`；`needs` 含等待运行与独立审批的混合结构，卡片渲染在任务 3 中区分。
- `pendingApprovalsByRun(approvals, executions)`：`execution_id → run_id` 关联。
- `latestExecutionByRun(executions)`：每个运行最新 `ToolExecution`。
- `costByRun(costs)`：按 `agent_run_id` 汇总金额与币种。
- `usageTotals(events)`：汇总 `execution.usage.reported` 的 prompt/completion。
- `formatAmount(amount, currency)`、`formatRunDuration(start, end)`。
- `eventLabel(type)`、`eventSummary(event)`：事件友好名与摘要。

**验收**

- 纯函数不依赖 DOM / localStorage。
- 分组边界：`waiting_approval` 进 Needs You；`queued`/`running` 进 Working；`completed`/`failed`/`cancelled` 进 Done。
- 关联失败的 pending 审批仍出现在 Needs You。

## [x] 任务 3：实现 Agent Board 视图

**文件**

- 新建 `desktop/src/views/agent-board.ts`
- `desktop/src/main.ts`
- `desktop/src/herdr.css`

**改动**

1. `renderAgentBoard(input)`：头部统计 + 三列 + 卡片 + 空态/加载/错误。
2. `main.ts`：
   - `state.board` 切片；
   - `loadAgentBoard(verbose)`：`agentRuns(50)`、`toolApprovals()`、`toolExecutions(100)`、`costs({limit:300})`；
   - `startBoardPolling()` / `stopBoardPolling()`（10 秒，页面隐藏跳过）；
   - 手动刷新复用 `refreshCurrentView()`；
   - click 委托增加 `data-board-run`、`data-board-detail`、`data-board-approval`。
3. `herdr.css`：`.agent-board`、`.agent-card*`、`.agent-col*`、审批提示条与 1100px 响应式。

**验收**

- Three 列计数与卡片内容符合规格 6.2。
- 卡片主点击 → Timeline；详情 → 任务详情；审批提示 → 审批中心。
- 无数据、请求失败、审批无法关联 run 时不出现空白或异常。
- 运行中 Board 10 秒静默刷新；离开视图停止。

## [x] 任务 4：实现 Agent Timeline 视图

**文件**

- 新建 `desktop/src/views/agent-timeline.ts`
- `desktop/src/main.ts`
- `desktop/src/herdr.css`

**改动**

1. `renderAgentTimeline(input)`：运行列表、头部、指标、当前活动、事件时间线、步骤表、失败原因、答案摘要。
2. `main.ts`：
   - `state.timeline` 切片；
   - `loadAgentTimeline(runId?, options)`：运行列表 + `api.run` + `api.runEvents` + `api.costs`；
   - 选中运行写入 `localStorage["ipx.desktop.agentTimeline.runId"]`；
   - `startTimelinePolling()` / `stopTimelinePolling()`（8 秒，仅活动状态）；
   - click 委托增加 `data-timeline-run`、`data-timeline-detail`。
3. `herdr.css`：`.agent-timeline` 两栏、运行列表、指标、事件节点、响应式。

**验收**

- 运行切换后详情、事件、指标同步更新。
- Token 汇总与成本展示正确；无数据时显示 `—`。
- 运行中 8 秒刷新，进入终态后停止；离开视图停止。
- 事件按 `aggregate_version` 升序，失败/等待事件有视觉区分。

## [x] 任务 5：集成与边界收口

**文件**

- `desktop/src/main.ts`
- `desktop/src/router.ts`
- `desktop/src/workspace/layout/schema.ts`（仅在需要时补注释，不改版本）

**改动**

1. 登录/退出、页面隐藏时清理两个轮询计时器。
2. 布局导入导出回归：新视图可保存、导入后恢复；旧布局不含新视图时不受影响。
3. 命令面板导航自动包含两个新视图（依赖 `navItems()`）。
4. 检查新增代码不调用任何写接口。

**验收**

- 切换账号后 Board/Timeline 不残留上一账号数据（跟随现有登录重置逻辑）。
- 导出 → 重置 → 导入后 Tab 与激活状态正确。
- 全仓检索 `agent-board|agent-timeline` 的注册点完整：`router.ts`、`PANEL`、`index.html`、`panelHtml`、`navigate`、`refreshCurrentView`、`tabMeta`、`modes.ts`、`presets.ts`。

## [x] 任务 6：验证

**命令**

```bash
cd desktop && npm run typecheck
cd desktop && npx vite build --logLevel warn
```

**手工冒烟**

1. 布局菜单切到 Control：出现 Agent Board / Agent Timeline。
2. Board：
   - 等待审批的运行出现在 Needs You；
   - 运行中出现在 Working；
   - 已完成/失败出现在 Done；
   - 卡片跳转正确。
3. Timeline：
   - 选中运行显示指标、当前活动、事件、步骤；
   - 运行中 8 秒刷新，完成后停止；
   - 刷新与“任务详情”按钮可用。
4. 空态：无运行、无审批、无成本时不报错。
5. 只读：全程不产生审批/取消/创建请求。

## 完成标准

- 两个视图在 Control 预设和扩展中心可用。
- Board 三列与 Timeline 单运行视图均符合规格第 6、7 节。
- typecheck 与 vite build 通过。
- 无后端改动、无业务数据写入。
