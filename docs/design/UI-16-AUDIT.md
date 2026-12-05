# UI-16 Agent 工作台审计：指挥中心、拓扑、运行树、实时 Trace、Change Review

基线：`ec3e786 refactor(ui): 收敛跨工作区面板与状态块`（UI-15 完成，52 个测试文件 / 358 个用例通过）
范围：`desktop/src/app/` 下与多 Agent 执行相关的全部视图与数据层；`services/api/routers/runs.py` 的只读契约。
性质：只读审计。本报告不改代码，先确认优先级与首期范围。

## 结论

这五个主题不是从零开始，而是**四套已经能跑、但表达方式互不一致的执行视图**：

1. **Agent 指挥中心**已有四区布局（任务导航 / 拓扑画布 / Agent 详情 / 执行时间线）与键盘导航，但数据只覆盖根运行：时间线只订阅根 Run 的 `run_events`，子 Agent 的执行事件看不到；根任务列表还会被近期子运行挤出。
2. **协作拓扑**目前有三种互不连通的表达：指挥中心的委派树 SVG、Agent Team 的状态看板 + Replay、协作运行的任务依赖表。没有共享的节点/边语义，也没有依赖图。
3. **运行树**在任务中心是缩进列表，在指挥中心是画布，在任务详情页完全没有血缘入口。同一个 `agent_runs.parent_run_id` 被三处用三种方式解释。
4. **实时 Trace** 已经有一致、健壮的底层（`useRealtimeEvents` + SSE 续传 + 轮询兜底 + 去重），但展示层有四份实现、四套连接文案；指挥中心甚至退回了 5 秒 JSON 轮询。
5. **Change Review** 是五个主题里最成熟的：六个会话页签、共享事件流 Provider、断线续传与终态收敛都已具备；短板集中在执行轨迹页仍是纯文本列表，没有泳道、没有事件层级，与 KPI / Reviewer / Decision Run 三块重复陈述。

因此 UI-16 的重点不是"再做五个新页面"，而是：**把执行事实（run、事件、父子、依赖）统一成一套可复用的拓扑与 Trace 表达，并补上指挥中心缺失的数据范围。**

## 现状资产

| 资产 | 位置 | 能力 | 判断 |
| --- | --- | --- | --- |
| 指挥中心页面 | `desktop/src/app/pages/AgentCommandCenterPage.tsx` | 四区布局、根任务切换、5 秒轮询、连接状态 | 结构成立，数据范围不足 |
| 拓扑画布 | `pages/agent-command-center/AgentTreeCanvas.tsx` | SVG 贝塞尔连线、失败虚线、roving tabIndex、方向键导航 | 可复用为共享拓扑 |
| 分层布局 | `pages/agent-command-center/layout.ts` | 按 `delegation_depth` 分列、`child_sequence` 排序、孤立节点兜底 | 纯函数，可直接复用 |
| 执行时间线 | `pages/agent-command-center/ExecutionTimeline.tsx` | 按 Run 分泳道、全部/错误/工具筛选 | 语义成立，事件范围与文案待补 |
| Agent 详情 | `pages/agent-command-center/AgentInspector.tsx` | 概览 / 事件 / 沙箱 / 结果四页签 | 事件页签只读根事件 |
| 指挥中心数据层 | `pages/agent-command-center/api.ts`、`types.ts` | `/agent/runs`、`/runs/{id}/tree`、`/runs/{id}/events?format=json` | 与后端逐字对应 |
| 实时基础设施 | `app/realtime/realtime.ts`、`useRealtimeEvents.ts`、`run-events.ts` | SSE 打开、游标续传、去重、终态、断线重连 | 质量高，应作为唯一入口 |
| Change Review 事件层 | `app/change-review-events.tsx` | 连接生命周期、sequence 去重、终态停止、4xx 不重试 | 复用 `useRealtimeEvents`，契约清晰 |
| Change Review 导航 | `ChangeReviewWorkbenchNav.tsx` | 会话六页签 + 入口三页签 | 已收敛，无需重做 |
| Change Review 轨迹 | `ChangeReviewTracePage.tsx` | SSE 事件、Reviewer、Finding、Decision Run、KPI | 数据齐全，展示形态弱 |
| 任务中心运行树 | `pages/TasksPage.tsx` | `/control/tasks` 根任务 + 手动展开子任务 | 与 `/agent/runs` 是两套模型 |
| 任务详情 | `pages/RunDetailPage.tsx` | SSE 事件、工具步骤、变更审阅、运行控制 | 仍用旧 `.detail-head` / `.btn` / `tbl` |
| Agent Timeline | `pages/AgentTimelinePage.tsx` | 单运行事件、步骤、工具账本、成本 | 只读视图，连接状态没有视觉化 |
| Agent Team | `pages/TeamsPage.tsx` | 状态看板 + Replay（播放/暂停/倍速/跳转） | 协作回放的最佳现有实现 |
| 协作运行 | `pages/CollaborationsPage.tsx` | 任务依赖 chips、执行对账、评审 | 依赖只有列表，没有拓扑 |

## 五个主题的现状与缺口

### 1. Agent 指挥中心

**数据流**：`/agent/runs?limit=20` → 过滤出根运行 → `/runs/{root}/tree`（含全部后代）→ `/runs/{root}/events?format=json&after=`，每 5 秒轮询。

**成立的部分**

- 四区分责清楚，画布是视觉中心，详情与时间线不抢注意力。
- 画布键盘交互完整：`←` 父运行、`→` 首个子运行、`↑↓` 按视觉位置、`Home/End`、`Enter/Space` 选中。
- `layoutTree` 不丢节点：成环或找不到父的节点也会被排版。

**缺口**

| 级别 | 问题 | 证据 |
| --- | --- | --- |
| P0 | 根任务列表可能漏根：先取最近 20 条运行再过滤 `parent_run_id`，近期子运行多时根运行会被挤出 | `pages/agent-command-center/api.ts:35-38` |
| P0 | 执行时间线只有根运行事件，与"多 Agent 执行时间线"的承诺不符 | `AgentCommandCenterPage.tsx:82-100`；后端按 `run_id` 精确查询 `services/api/routers/runs.py:334-338` |
| P0 | Inspector 的"事件"页签接收的是根事件数组，子 Agent 永远显示"还没有事件" | `AgentCommandCenterPage.tsx:257`、`AgentInspector.tsx:46-48` |
| P1 | 根事件用 5 秒 JSON 轮询，而项目已有 SSE + 断线续传能力 | `AgentCommandCenterPage.tsx:32`、`137-147` |
| P1 | 时间线直接展示原始事件类型（`execution.step.started`），未走既有中文映射 | `ExecutionTimeline.tsx:89`；映射已在 `AgentTimelinePage.tsx:100-135` |
| P1 | "仅错误"筛选靠 `detail` 子串猜测，容易把包含 "failed" 的正常说明算进错误 | `ExecutionTimeline.tsx:42-47` |
| P2 | 画布固定 216×96 节点、无缩放/适配宽度、无图例；大树只能横向滚动 | `AgentTreeCanvas.tsx:21-22`、`enterprise.css:1124-1136` |

### 2. 协作拓扑

**现状**

- 指挥中心画布：节点是 Run，边是 `parent_run_id`，失败边为红虚线。只表达"委派血缘"。
- Agent Team：按状态分列的看板（`board-col`），任务卡可筛选、可跳子运行；Replay 能按事件序列回放。
- 协作运行：任务表用 `depends_on` chips 表达依赖，没有图。

**缺口**

- 三种"关系"没有共同语言：委派（父子）、团队任务（状态列）、协作依赖（depends_on）各自定义视觉。
- 没有依赖图，也没有"某个任务失败导致哪些下游被跳过"的可视化。
- 拓扑页没有图例，用户需要从颜色和虚线自己推断含义。

**建议**：不新增后端，不引入画布依赖。把 `AgentTreeCanvas` 的布局与节点外壳抽成可配置的拓扑层，用同一套状态色和图例表达三种关系；协作依赖图直接用现有 `tasks[].spec.depends_on` 计算坐标。

### 3. 运行树

**现状**

- 指挥中心：完整的树画布，但没有文本化的树，也没有面包屑。
- 任务中心：`/control/tasks` 的根任务 + 手动展开子任务，缩进 36px，只有一层。
- 任务详情：只有当前 Run，没有父运行/子运行入口。
- 任务列表：`/agent/runs`，与 `/control/tasks` 是两套模型，字段与状态文案不同。

**缺口**

- 同一个血缘在三个页面用三种数据结构表达，用户无法从任务详情回到父任务或查看子任务。
- 任务中心的"运行任务树"没有复用 `layoutTree`，也没有复用 `statusMeta` 之外的状态语义。
- 运行详情仍是旧版页头与原生表格，与 UI-15 已收敛的 `PageHead` / `Panel` / `DataTable` 不一致。

**建议**：先做只读的 `RunTree` 文本树（`/runs/{id}/tree` + `layoutTree` 的深度信息），供任务详情页头与任务中心使用；任务详情补齐父/子运行入口，但不改运行状态机。

### 4. 实时 Trace

**现状**

| 视图 | 数据方式 | 连接状态 | 展示 |
| --- | --- | --- | --- |
| 指挥中心 | JSON 轮询 5s | 未连接 / 实时 / 重连中 / 轮询 | 泳道行，原始类型名 |
| 任务详情 | SSE + JSON 兜底 | 六态完整 | 事件列表（最近 40 条） |
| Agent Timeline | SSE | 只有"实时刷新中"文案 | 事件面板 |
| Change Review 轨迹 | SSE + 断线续传 | 六态完整 | 纯文本 bullet |

**缺口**

- 四份连接文案、四份事件行结构，样式与信息密度不一致。
- 中文事件名映射只存在于 `AgentTimelinePage`，另外三处各自处理。
- 指挥中心没有"跟随/暂停""N 条新事件"，事件多时用户会被自动滚动打断。
- Change Review 轨迹把"实时事件""执行时间线""执行关系"三块内容分别用 bullet 重复表达。

**建议**：把展示层抽成 `TraceFeed`（连接徽标、事件行、筛选、跟随/暂停、空态/错误态），数据层继续使用 `useRealtimeEvents` 与 `openRunEventStream`，不改事件契约。

### 5. Change Review

**现状**

- 已具备：入口三页签、会话六页签、共享事件流 Provider、按 sequence 去重、终态停止、4xx 不重试、KPI 网格、Reviewer / Finding / Decision Run 事实展示。
- 执行轨迹页已经有 SSE 和 KPI，但事件区只是 `#sequence · 标签 · 原始类型 · 时间` 的文本。
- "执行关系"是 `├─` 文本树；"执行时间线"又按 `completedAt` 排序重复一遍 Reviewer。

**缺口**

- 没有按 Reviewer 分泳道的事件视图，无法看出并行与耗时。
- Finding 与 Decision Run 没有直接外键，页面已正确不宣称因果；但视觉上仍容易误读为流程。
- Trace 页与 Session 页共享事件流，但事件行的信息层级没有建立。

**建议**：Trace 页保留 KPI，事件区迁移 `TraceFeed`，Reviewer 区改为泳道 + 角色列，明确"归属关系"和图例；删除重复的文本时间线。不改 `change_reviews` 数据模型与决策状态机。

## 数据契约要点（不改）

- `GET /api/runs/{run_id}/tree`：按 `root_run_id` 返回整棵树，扁平列表，前端自行布局。`services/api/routers/runs.py:271-298`
- `GET /api/runs/{run_id}/children`：直接子运行，按 `child_sequence` 升序。`runs.py:244-268`
- `GET /api/runs/{run_id}/events`：只返回**该 run** 的事件；`format=json` 支持 `after` 增量，SSE 支持 `Last-Event-ID`。`runs.py:301-363`
- `run_events.sequence` 是唯一游标；所有实时视图必须按它去重与续传。
- Change Review 事件流：`GET /api/change-reviews/sessions/{sid}/events`，终态事件与 `timeout` 帧由 `change-review-events.tsx` 统一处理。

**明确约束**：UI-16 不新增写接口、不改 `agent_runs` / `run_events` / `change_reviews` 的字段与状态机。树级事件若需要，优先客户端按 run 聚合，再评估只读参数扩展。

## 可复用与需要新建

**直接复用**

- `layoutTree` / `isFailed` / `isRunning` / `isDone`
- `AgentTreeCanvas` 的节点外壳与键盘模型
- `useRealtimeEvents`、`openRunEventStream`、`runRealtimeLoop`
- `ChangeReviewWorkbenchNav`、`useChangeReviewEventStream`
- `ui/` 的 `PageHead`、`Panel`、`DataTable`、`EmptyState`、`ErrorState`、`LoadingState`、`Tabs`、`StatsRow`、`Insight`、`Button`

**建议新建（均在前端）**

- `pages/agent-command-center/RunTree.tsx`：文本树 + 面包屑，供任务详情与任务中心复用。
- `ui/TraceFeed.tsx`：Trace 展示组件，数据由调用方注入。
- `app/realtime/labels.ts`：事件类型、连接状态、状态色的唯一映射。
- `pages/agent-command-center/TopologyLegend.tsx`（或内联）：委派 / 失败 / 依赖的图例。

**不新建**

- 不引入 react-flow、d3、图表库。
- 不做拖拽编辑、节点合并、自动布局算法。
- 不新建第二套实时事件 Hook。

## 分阶段计划

### Phase 1：指挥中心数据范围与实时性（P0）

1. 根任务发现：`fetchActiveRootRuns` 改为取足够大的窗口（如 100）再过滤根，并按 `updated_at` 稳定排序；不新增后端参数。
2. 事件范围：
   - 根事件改为 SSE（复用 `useRealtimeEvents` + `openRunEventStream`），保留 5 秒树刷新作为状态兜底。
   - Inspector 的"事件"页签对选中 Run 单独订阅 SSE，子 Agent 选中后能看到自己的事件。
   - 顶级时间线文案明确为"根运行编排事件"；子 Agent 事件在 Inspector 内查看，避免一次渲染全树事件。
3. 事件文案与筛选：提取共享 `eventLabel`；"仅错误"按事件类型或 `status === "failed"` 判断，不再匹配 `detail` 子串。
4. 连接状态：复用统一的连接标签与 `aria-live`，重连时保留已收到事件。

**验收**：根任务列表在近期子运行密集时仍能找到根；切换根后游标重置；子 Agent 事件页签有实时增量；断网后恢复不重复、不漏事件。

### Phase 2：协作拓扑与运行树（P1）

1. 抽出只读 `RunTree`：接收 `AgentNode[]`，输出缩进树 + 状态点 + 深度；任务详情页头加入"父运行 / 子运行"入口。
2. 任务中心"运行任务树"迁移 `RunTree`，保留现有 `/control/tasks` 数据，不合并两套模型。
3. 拓扑画布增强：适配宽度、缩放按钮（50%–150%）、图例（委派 / 失败 / 等待）；不做拖拽。
4. 协作依赖：在协作运行详情增加只读依赖图，边来自 `depends_on`；状态色与画布一致。
5. Agent Team 看板保持现状，仅统一状态色与图例，不重写 Replay。

**验收**：任务详情可双向跳转父子运行；大树在 1024px 下可横向滚动且无破版；协作依赖图与任务表数据一致；Replay 行为不变。

### Phase 3：统一实时 Trace（P1）

1. 新增 `TraceFeed`：连接徽标、事件行（sequence / 时间 / 泳道 / 类型 / 详情 / 耗时）、筛选、跟随/暂停、空态/错误态。
2. 接入指挥中心时间线、任务详情"执行事件"、Agent Timeline"执行事件"、Change Review 轨迹。
3. 统一 `eventLabel` / `connectionLabel` / `statusMeta` 的使用，删除页面内重复映射。
4. 跟随策略：仅在用户位于底部时自动滚动；暂停时显示"N 条新事件"。

**验收**：四处的连接状态文案一致；事件类型全部中文；断线重连后序号连续；筛选与空态可键盘操作。

### Phase 4：Change Review 执行轨迹收尾（P1）

1. Trace 页事件区迁移 `TraceFeed`，保留 KPI。
2. Reviewer 区改为按角色分泳道，展示并行、耗时、token、成本与 Finding 归属。
3. 删除重复的"执行时间线"文本块；"执行关系"明确标注"归属，不代表执行先后"。
4. 补测试：事件去重、终态停止、4xx 不重试、筛选与空态。

**验收**：Trace 页不再重复三段文本；Reviewer 并行关系可读；Decision Run 跳转保持；事件流与 Session 页共享一条连接。

### Phase 5：验收

- `cd desktop && npm run typecheck && npm test -- --run && npm run build`
- 1024px / 1440px、明暗主题截图；控制台无 error；关键路径键盘可达。
- 复用 `.screenshots/ui15-audit.mjs` 的 mock 方式，新增指挥中心、任务详情、Trace 场景。
- 独立提交，不推送（除非用户明确要求）。

## Phase 1 实施结果（已完成）

### 修改文件

| 文件 | 变更 |
| --- | --- |
| `pages/agent-command-center/api.ts` | 根运行改为取 100 条窗口再过滤、按更新时间排序；`fetchRunEvents` 返回 `terminal`；新增 `openTimelineStream` / `timelineKey` / `recoverTimeline` |
| `pages/AgentCommandCenterPage.tsx` | 根事件改为 SSE + 快照补齐；删除 5 秒事件轮询；任务树仍按 5 秒刷新；连接状态统一走 `CONNECTION_META` |
| `pages/agent-command-center/AgentInspector.tsx` | 选中子运行时单独订阅该 Run 的 SSE；与根事件合并去重；事件页签显示连接状态与错误 |
| `pages/agent-command-center/ExecutionTimeline.tsx` | 事件类型中文化；错误筛选按事件类型与状态判断；文案明确为根运行编排事件 |
| `app/event-labels.ts` | 新增共享事件中文映射，`AgentTimelinePage` 改为复用 |
| `app/realtime/labels.ts` | 新增 7 态实时连接文案与色调 |
| `pages/AgentTimelinePage.tsx` | 删除本地事件映射，改用共享 `eventLabel` |
| `enterprise.css` | 新增 `.acc-inspector-note` 行内说明样式 |
| `AgentCommandCenterPage.test.tsx` | 增加 `client.stream` mock 与子运行事件响应 |
| `agent-command-center/api.test.ts` | 覆盖 100 条窗口过滤与 `terminal` 返回 |

### 行为变化

- 根任务列表不再被子运行挤出：先取最大窗口，再过滤根并按更新时间截断。
- 根运行事件从 5 秒轮询改为 SSE，断线后按 `sequence` 补拉；运行结束后停止重连。
- 子 Agent 的事件页签不再复用根事件数组，而是单独订阅自己的事件流。
- 时间线事件全部显示中文标签，原始事件名保留在 `title` 中。
- 连接状态从 4 态扩展为 7 态：未连接、连接中、实时、重连中、轮询、已结束、连接失败。

### 验收

| 项 | 结果 |
| --- | --- |
| Desktop TypeScript | `tsc --noEmit` 通过 |
| Desktop 单元测试 | 52 个文件、358 个用例全部通过 |
| Desktop Build | `vite build` 通过；仅有既有 chunk 体积提示 |
| 根任务发现 | 30 条子运行混入时，根任务列表仍只显示 1 个根 |
| 拓扑画布 | 4 个节点、失败边为红虚线 |
| 根时间线 | 5 条事件，全部中文，标注"根运行" |
| 子 Agent 事件 | 选中"数据助手"后显示 3 条独立事件与连接状态 |
| 1024px | 无横向溢出 |
| 明暗截图 | 4 张，位于 `.screenshots/ui16-after/`（本地产物，不入库） |
| 控制台 | 截图脚本无 `pageerror` 与 console error |

### 本轮未做

- 全树事件聚合；首期只做"根事件 + 选中 Run 事件"。
- 时间线跟随/暂停与"N 条新事件"。
- 画布缩放、适配宽度与图例。
- 任务详情父子运行入口与 `RunTree`。
- Change Review 执行轨迹重构。

## Phase 2 实施结果（已完成）

### 修改文件

| 文件 | 变更 |
| --- | --- |
| `pages/agent-command-center/RunTree.tsx` | 新增运行血缘文本树：按 `parent_run_id` / `child_sequence` 展开，孤立与成环节点不丢失 |
| `pages/agent-command-center/RunTree.test.ts` | 覆盖排序、深度、孤立节点与成环 |
| `pages/RunDetailPage.tsx` | 只读拉取 `/runs/{id}/tree`，右栏新增"运行血缘"面板；点击节点跳转对应运行详情 |
| `pages/agent-command-center/AgentTreeCanvas.tsx` | 新增 50%–150% 缩放、适配宽度、拓扑图例；工具条与图例独立成行，不覆盖节点 |
| `pages/collaboration-graph.ts` | 新增依赖图纯布局：按依赖最长路径分列，左到右层级，成环/缺失依赖兜底 |
| `pages/collaboration-graph.test.ts` | 覆盖分层、并列任务、未知依赖与成环 |
| `pages/CollaborationGraph.tsx` | 新增只读依赖图：节点状态色与 Agent 拓扑一致，失败边为红虚线 |
| `pages/CollaborationsPage.tsx` | 任务表下新增"任务依赖"面板，数据仅来自 `tasks[].spec.depends_on` |
| `enterprise.css` | 新增运行树、依赖图、画布工具条与图例样式；画布改为工具条 / 滚动区 / 图例三段布局 |

### 行为变化

- 任务详情页可以看到整条运行血缘，并直接打开父运行或子运行。
- 指挥中心画布支持缩小、放大、适配；图例明确委派、失败、等待与状态色含义。
- 协作运行详情新增只读依赖图，横向表达"前置任务 → 后续任务"，不推断后端没有的因果。
- 依赖图与 Agent 拓扑共用状态语义：完成、执行中、等待、失败。

### 本轮未做

- 任务中心 `/control/tasks` 的懒加载运行树没有迁移到 `RunTree`：它按需拉取子任务，与 `agent_runs` 的整树模型不同；为避免重写稳定交互，本轮保留原实现。
- Agent Team 看板与 Replay 未改动，只在协作图中沿用同一套状态色。
- 不做拖拽编排、节点合并或自动布局编辑。

### 验收

| 项 | 结果 |
| --- | --- |
| Desktop TypeScript | `tsc --noEmit` 通过 |
| Desktop 单元测试 | 54 个文件、365 个用例全部通过 |
| Desktop Build | `vite build` 通过；仅有既有 chunk 体积提示 |
| 运行血缘 | 任务详情显示 4 个运行，选中项高亮，点击可跳转 |
| 画布缩放 | 100% → 110% → 适配 90%，节点数保持 4 |
| 画布图例 | 6 项图例、3 个缩放按钮，工具条与图例不覆盖节点 |
| 协作依赖图 | 3 个任务、2 条依赖，横向分层，失败/执行中/等待状态色正确 |
| 1024px | 指挥中心、任务详情、协作运行均无横向溢出 |
| 明暗截图 | 4 张，位于 `.screenshots/ui16-phase2/`（本地产物，不入库） |
| 控制台 | 截图脚本无 `pageerror` 与 console error |

## Phase 3 实施结果（已完成）

### 修改文件

| 文件 | 变更 |
| --- | --- |
| `ui/TraceFeed.tsx` | 新增共享事件流：序号、时间、泳道、状态点、类型、详情、耗时、状态；支持自动跟随、暂停与"N 条新事件" |
| `ui/index.ts` | 导出 `TraceFeed` 与 `TraceEntry` |
| `pages/agent-command-center/ExecutionTimeline.tsx` | 行结构迁移 `TraceFeed`，保留筛选与空态动作 |
| `pages/RunDetailPage.tsx` | "执行事件"迁移 `TraceFeed`；删除本地 `CONNECTION_LABEL` 与 `eventTitle`，连接态改用共享 `CONNECTION_META` |
| `pages/AgentTimelinePage.tsx` | `EventsPanel` 迁移 `TraceFeed`；删除本地 `eventTone` 与自定义事件行 |
| `ChangeReviewTracePage.tsx` | 实时事件迁移 `TraceFeed`；连接徽标改用共享文案；新增事件详情摘要 |
| `change-review-events.tsx` | `connectionLabel` 改为复用 `CONNECTION_META`，`error` 统一映射为"连接失败" |
| `change-review-events.test.ts` | 更新连接文案断言 |
| `enterprise.css` | 新增 `.trace-*` 行、工具条与状态点样式 |

### 行为变化

- 四处执行视图使用同一套事件行：时间、序号、泳道、状态点、中文类型、详情、耗时。
- 长事件流提供"自动跟随 / 暂停跟随"；暂停后显示新增事件数，继续跟随时回到最新位置。
- 指挥中心保留泳道点击跳转；任务详情、Agent Timeline、Change Review 按各自数据展示序号或状态。
- Change Review 保留"审查启动"等领域文案，其余事件回落到共享 `eventLabel`。
- 连接状态文案统一；Change Review 的 `error` 显示为"连接失败"。

### 本轮未做

- `.acc-lane-*` 与 `.agent-event*` 历史 CSS 在 Phase 4 后续清理中删除。
- 未对 Agent Timeline 与 Change Review 做逐页截图；两页由 `ChangeReviewWorkbenches` 等 30 个相关用例与类型检查覆盖。
- 不做事件级虚拟滚动；单视图最多渲染 200 条。

### 验收

| 项 | 结果 |
| --- | --- |
| Desktop TypeScript | `tsc --noEmit` 通过 |
| Desktop 单元测试 | 54 个文件、365 个用例全部通过 |
| Desktop Build | `vite build` 通过；仅有既有 chunk 体积提示 |
| 指挥中心 | 5 条事件、1 个跟随工具条；泳道、耗时、状态点正常 |
| 任务详情 | 5 条事件，序号 #1–#5、中文类型、详情与失败状态正常 |
| 1024px | 指挥中心、任务详情、协作运行无横向溢出 |
| 截图 | 指挥中心与任务详情 Trace 截图位于 `.screenshots/ui16-phase3/`（本地产物，不入库） |
| 控制台 | 截图脚本无 `pageerror` 与 console error |

## Phase 4 实施结果（已完成）

### 修改文件

| 文件 | 变更 |
| --- | --- |
| `ChangeReviewTracePage.tsx` | Reviewer 列表改为并行泳道；删除重复的"Reviewer 产出的 Finding"与"执行时间线"面板；Finding 归属进入泳道 |
| `ChangeReviewWorkbenches.test.tsx` | 断言泳道、耗时、token、Finding 归属，并确认重复面板已移除 |
| `enterprise.css` | 新增 `.cr-lane*`、`.cr-finding-chip` 泳道样式 |
| `docs/design/UI-16-AUDIT.md` | 本报告 |

### 行为变化

- 每个 Reviewer 一行泳道：角色、状态、耗时、token、成本、完成时间、Finding 归属。
- 耗时条按 `latency_ms` 相对长度展示；后端没有绝对开始时间，因此不伪造并行时间轴。
- 删除重复的 Reviewer 列表、Finding 列表与文本时间线，保留"执行关系"作为归属说明。
- "执行关系"继续明确写出"连线仅表达归属，不代表执行先后"。

### 本轮未做

- 不新增后端字段；没有 `startedAt` 就不画绝对甘特图。
- 不改变 Decision Run 跳转与事件流逻辑。
- 不引入图表库或虚拟滚动。

### 验收

| 项 | 结果 |
| --- | --- |
| Desktop TypeScript | `tsc --noEmit` 通过 |
| Desktop 单元测试 | 54 个文件、365 个用例全部通过 |
| Desktop Build | `vite build` 通过；仅有既有 chunk 体积提示 |
| Reviewer 泳道 | 3 条泳道、3 条耗时条、2 个 Finding chip |
| 重复面板 | "执行时间线"与"Reviewer 产出的 Finding"均不再渲染 |
| 1024px | 无横向溢出 |
| 截图 | `.screenshots/ui16-phase4/`（本地产物，不入库） |
| 控制台 | 截图脚本无 `pageerror` 与 console error |

## 附加清理：执行事件历史样式（已完成）

| 文件 | 变更 |
| --- | --- |
| `enterprise.css` | 删除 `.acc-lane-list`、`.acc-lane-row`、`.acc-lane-time/agent/type/detail/ms` 及 760px 媒体查询中的对应规则 |
| `herdr.css` | 删除 `.agent-event*` 共 11 组规则 |

全仓已无 `acc-lane-` / `agent-event` 引用。清理后 TypeScript、54 个测试文件 / 365 个用例与 Vite Build 全部通过。

## 风险与明确不做

**风险**

- 树级事件聚合会增加请求数。首期不做全树事件，改为"根事件 + 选中 Run 事件"，把成本控制在可解释范围。
- 画布缩放与滚动叠加时容易出现坐标偏移，需要固定画布内容坐标系，仅对容器做 `transform`。
- 统一 Trace 展示会触碰四个页面，必须先提取组件再逐页替换，避免一次性重写。
- Change Review 的 Finding 与 Decision Run 没有直接外键，任何"因果箭头"都是伪造，必须保持归属语义。

**明确不做**

- 不改组织/成员、委派、团队运行、审批、成本账本、Change Review 的 API、状态机与数据结构。
- 不新增写接口，不把未实现的 Fork / 异步子 Agent 展示为已实现。
- 不引入画布、图表或 UI 组件依赖。
- 不做拖拽编排、节点合并、自动布局编辑。
- 不建立像素级视觉回归基线（本轮仍用脚本截图）。

---

## Phase 6 — UI-19 之后复核（UI-16 范围）

复核基线：`main` @ `15b538a`（UI-16 Phase 1–4、UI-17/18/19 均已合入）。
复核范围：Agent 指挥中心、拓扑画布、运行树、Trace 时间线、Change Review 轨迹。
本轮只修复复核中可证实的问题，不新增能力。

### 发现与修复

| 问题 | 证据 | 修复 |
| --- | --- | --- |
| 已完成子 Agent 的事件从未进入「全部 Agent」时间线 | `streamRunIds` 只订阅 `isRunning` 的子运行；Backend 完成后其事件完全缺失 | 改为订阅全部子运行（选中优先，仍受 `MAX_CHILD_STREAMS = 8` 限制） |
| 子 Agent 完成瞬间，已收到的历史事件会从时间线消失 | 合并时只遍历当前 `streamRunIds`，完成的子运行被排除 | 新增 `mergeTimelineEntries`，合并所有已收到事件且属于当前树的子流 |
| 快速切换根运行时，较慢的旧树响应会覆盖新树 | `loadTree` 无请求序号，响应乱序时 `setRuns` 直接回写 | 增加请求序号守卫；切换时立即清空旧树、旧子流与选中 |
| 画布初始适配依赖首帧尺寸，节点缩放比例不稳定（同场景 50%/70% 波动） | 首次 `fit()` 在 Inspector/导航完成布局前执行 | 用 `ResizeObserver` 等画布有可用尺寸后再适配；jsdom 环境退回即时适配 |

### 验证

- `npm run typecheck` 通过；
- 全量单测 55 个文件 / 382 个用例通过（新增 2 个时间线合并用例）；
- `npm run build` 通过；
- 浏览器验收（`.screenshots/ui17-command-center/`，固定夹具）：
  - 「全部 Agent」时间线由 8 条增至 13 条，Reviewer（失败）与 Backend（成功）均可见；
  - 初始画布稳定为 70%，节点文字可读；
  - 1440/1280/1024 明暗场景无横向/纵向溢出，无 console error；
  - 「当前 Agent」范围仍从 13 条收敛到 3 条，选中不丢失。

### 仍然受限

- 单个根最多订阅 8 个子运行；更大的树仍只合并前 8 个子流，其余需在 Inspector 选中后单独加载；
- Tauri 实机像素级验收、真实多 Agent 运行验证仍为 **BLOCKED**（与 UI-17 第 7 节一致）；
- 任务中心 `运行任务树` 仍使用 `TaskControlSnapshot` 的轻量父子列表，未迁移到 `RunTree`
  （两者数据模型不同，迁移会改变任务中心的数据源，需要单独立项）。
