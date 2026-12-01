# 04 · 桌面端双工作区：模式、路由与状态

> 结论先说：**在现有 Tauri + 原生 TS Shell 上做双模式**，不要把它和 React 重写绑在一起。
> 现有 `desktop/src/main.ts` 约 3950 行、14 个视图、13 个侧栏入口；模式切换是一个
> 壳层与路由问题，不是框架问题。

## 1. 现状

```text
index.html
└── 标题栏（品牌 / 命令面板 / 用户）
└── #app-body
    ├── 侧栏（PAGES 13 项平铺）
    ├── main
    │   └── section.view[data-panel] × 14
    └── inspector（上下文面板）
```

事实：

- 视图由 `ViewName` 联合类型 + `PANEL` 映射 + `paint()` 切换；**没有路由**，刷新回到工作台。
- `paint()` 对激活的 panel 整体 `innerHTML = panelHtml(...)`；
- 离开 `workspace` 或进入 `workspace` 时会 `disposeWorkspaceEditor()`，Monaco 实例被销毁；
- 终端会话不随视图切换销毁，但退出登录会 `stopAll`；
- 侧栏把六个管理页和日常页混在一起，没有模式分组；
- 命令面板直接列全部页面。

这意味着：**直接把"专业工作台"做成一堆新视图，会让侧栏更长、状态更容易丢**。

## 2. 目标交互

```text
┌──────────────────────────────────────────────────────────────┐
│ IPX      [Workspace ▼]      Project: IPX        ⌘K      User │
├──────────────┬───────────────────────────────────────────────┤
│ 侧栏（随模式）│ 当前工作区                                    │
│              │                                               │
└──────────────┴───────────────────────────────────────────────┘
```

模式下拉：

```text
WORKSPACE            日常 AI 工作
PROFESSIONAL         专业执行与分析
────────────────────────────────
Preferences
```

规则：

1. 切换模式**不结束会话、不取消 Run、不关闭终端、不丢未保存文件**。
2. 每个模式记住自己的最后路由、筛选和滚动位置。
3. Workspace 的 Run 可以在 Professional 打开同一个 id；反之亦然。
4. 没有 Professional 权限的用户看不到入口，但不会因为切换而退出登录。

## 3. 路由设计（hash 路由，适配 Tauri）

Tauri 的 `frontendDist` 是静态文件，没有服务端 history fallback。用 hash 最稳：

```text
#/workspace/overview
#/workspace/chat/:conversationId
#/workspace/projects/:projectId
#/workspace/tasks
#/workspace/tasks/:taskId
#/workspace/agents
#/workspace/knowledge
#/workspace/memory
#/workspace/workflows
#/workspace/documents
#/workspace/approvals
#/workspace/settings
#/workspace/settings/devices

#/professional/harnesses
#/professional/agents
#/professional/models
#/professional/tools
#/professional/skills
#/professional/workflows
#/professional/workspace
#/professional/teams
#/professional/policies
#/professional/live
#/professional/runs
#/professional/runs/:runId
#/professional/traces/:traceId
#/professional/approvals
#/professional/devices
#/professional/analytics/tokens
#/professional/analytics/costs
#/professional/analytics/performance
#/professional/benchmarks
#/professional/replay/:runId
#/professional/reports
```

同一个 Run 的两个视图：

| 路由 | 视图 | 权限 |
| --- | --- | --- |
| `#/workspace/tasks/:taskId` | 进度、结果、生成文件、总 Token/费用 | `execution.read` |
| `#/professional/runs/:runId` | DAG、Agent 时间线、模型/工具调用、Trace、成本 | `execution.read` + `trace.read` |

两者读取同一个 `run_id`；Professional 不复制一份 Run。

## 4. 现有视图 → 目标路由

| 现有 `ViewName` | 目标（Workspace） | 目标（Professional） | 备注 |
| --- | --- | --- | --- |
| `dashboard` | `#/workspace/overview` | — | 保留 |
| `chat` | `#/workspace/chat/:id` | — | 会话可创建 Run |
| `tasks` | `#/workspace/tasks` | `#/professional/runs` | 共用数据，两种呈现 |
| `task-detail` | `#/workspace/tasks/:id` | `#/professional/runs/:id` | **同一 id** |
| `agents` | `#/workspace/agents`（使用） | `#/professional/agents`（配置） | 需要拆分"用"与"配" |
| `knowledge` | `#/workspace/knowledge` | — | Agent 执行时引用 |
| `workspace`（本地文件/Monaco/终端/Git） | — | `#/professional/workspace` | 开发工作台，归专业模式 |
| `more` | — | `#/professional`（模式首页） | 不再作为"更多"入口 |
| `mcp` | — | `#/professional/tools` | 工具与 MCP |
| `skills` | — | `#/professional/skills`（新增路由） | 与 Workflows 同层 |
| `workflows` | `#/workspace/workflows`（使用/发起） | `#/professional/workflows`（编辑/发布） | 同一注册表，两种能力 |
| `devices` | `#/workspace/settings/devices` | `#/professional/devices` | 归属可按产品定 |
| `approvals` | `#/workspace/approvals`（日常处理） | `#/professional/approvals`（审计视图） | 同一队列表 |
| `monitor` | — | `#/professional/analytics/overview` | 专业分析 |

原则：

- **Workspace 只保留"使用"动作**：发起、查看、处理审批；不出现 Trace/Harness/成本明细。
- **Professional 才出现"配置/分析"动作**：Harness、模型、编排、Trace、成本、回放。
- 同一个资源（Run、Workflow、Agent、Approval）只有一个注册表和一套 API。

## 5. 侧栏信息架构

```text
WORKSPACE
  Overview
  AI Chat
  Projects
  Tasks
  My Agents
  Knowledge
  Memory
  Workflows
  Documents
  Approvals
  Settings

PROFESSIONAL
  Configuration
    Harness Center
    Agent Registry
    Model Providers
    Tools & MCP
    Skills
  Orchestration
    Workflow Studio
    Agent Collaboration
    Execution Policies
  Execution
    Live Observatory
    Runs
    Trace Explorer
    Approval Center
  Analytics
    Token & Cost
    Performance
    Benchmark & Experiments
    Replay Studio
    Learning Reports
```

侧栏一次只渲染一个模式的分组，模式切换通过 `data-mode` 与路由前缀完成，不重建整页。

## 6. 状态保持：必须改的生命周期

现状 `paint()`：

```ts
if (lastPaintedPanel === "workspace" || panel === "workspace") disposeWorkspaceEditor();
```

问题：切到 Professional 也会销毁 Monaco，未保存缓冲区可能丢。

改造：

1. **模式切换不销毁编辑器**：只切换 `.active`，保留 `#panel-workspace` 的 DOM 与 Monaco 实例。
2. 只有真正离开"工作空间视图"或打开另一个文件时才 `disposeWorkspaceEditor()`。
3. 模式内路由切换仍可重建当前视图；编辑器/终端/浏览器作为持久面板保留。
4. 未保存文件在切换前写入 `state.workspace.dirtyBuffers`（按路径），重新挂载时恢复。
5. 终端 PTY 已独立于 DOM，保持现状；模式切换不 `stopAll`。
6. 每个模式的路由、筛选、滚动位置写入 `localStorage`（`ipx.desktop.mode`、`ipx.desktop.route.workspace`、`ipx.desktop.route.professional`）。

## 7. 权限与路由守卫

新增权限码（与 v2.0 文档一致，落到 Java/Python 的 `permissions` 表）：

```text
workflow.read / workflow.write
harness.read / harness.manage
agent.read / agent.write
execution.read / execution.create / execution.cancel
trace.read / trace.read_raw / trace.export
usage.read / cost.read
benchmark.run / replay.run
approval.resolve
```

守卫规则：

- 无 `professional.access`（或角色不足）→ 下拉只显示 Workspace，直接输入 hash 也被重定向。
- `execution.read` 只给摘要；`trace.read` 才给步骤/事件；`trace.read_raw` 才给原始模型输入。
- 项目级权限：Run 列表默认按 `project_id` 过滤；跨项目查看需要 `project.admin`。
- 前端守卫只是体验，后端每个端点必须再次校验（不能只靠隐藏入口）。

## 8. 与 React 的关系（明确决策）

| 选项 | 成本 | 风险 | 建议 |
| --- | --- | --- | --- |
| A. 保持原生 TS，先做双模式 + hash 路由 | 小（壳层 + 路由 + 导航） | 低 | **本轮采用** |
| B. 迁移到 React + React Router + React Flow + ECharts | 大（重写 7000 行视图与交互） | 高（Monaco/xterm/Tauri 生命周期重做） | 单独立项，不在双模式里做 |
| C. 只在新 Professional 页面引入 React 子应用 | 中 | 中（两套渲染与状态） | 不推荐，除非有明确收益 |

理由：

- v2.0 的"双工作区"是信息架构与状态管理问题，不需要框架解决。
- 现有工作流画布在 Web 是自研实现（div 节点 + SVG 连线，`WorkflowCanvas.tsx`）；
  Desktop 目前没有画布。把"专业工作台"与
  "React Flow 迁移"绑定，会让 P3 被 P4 阻塞。
- 如果后续确实需要复杂图形编辑（DAG 拖拽、Trace 火焰图），先在 Professional
  内部评估独立子应用或 WebView 复用 Web 画布，再决定是否整体迁移。

## 9. 实施步骤（可直接排期）

| # | 任务 | 文件 | 验收 |
| --- | --- | --- | --- |
| D01 | hash 路由解析 + 模式前缀 | 新增 `desktop/src/router.ts` | 刷新保持当前路由 |
| D02 | 模式定义与侧栏分组 | 新增 `desktop/src/modes.ts`；改 `main.ts`、`index.html` | 两种侧栏可切换 |
| D03 | 模式下拉与快捷键 | `index.html`、`main.ts` | 切换不丢会话/终端 |
| D04 | 视图映射与重定向 | `main.ts` 的 `ViewName`/`PANEL` | 旧视图仍可访问 |
| D05 | 共享 Run 详情 | `views/detail.ts` 增加专业模式参数 | 同一 id 两种视图 |
| D06 | 权限守卫与错误页 | `main.ts` + API 403 | 无权限不白屏 |
| D07 | 编辑器状态保持 | `main.ts` 的 `paint()` 生命周期 | 切换后未保存内容仍在 |
| D08 | 命令面板分组 | `main.ts` palette | 按模式过滤 |
