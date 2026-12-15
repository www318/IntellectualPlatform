# IPX Desktop 2.0 — P2 Agent Command Center

日期：2026-12-15。状态：**进行中，已完成 Run Context Bar 的第一刀（操作分层与信息密度）**。方案见 [IPX Desktop 2.0 — Unified AI Workspace](ipx-desktop-2.0-plan.md)，前置主题与组件契约见 [P1 Design System](ipx-desktop-2.0-p1-design-system.md)。

## 1. 这刀改什么

真实 Chrome 在 1440×900 打开 Agent 指挥中心，改动前 Run Context Bar（`.acc-contextbar`）高 **118px**，标题、运行状态、五个指标与六个操作全部常驻，其中操作和状态被挤成两行；画布工具栏已经有一个「聚焦」，context bar 又重复一个；右栏宽 340px，画布只有 542px 宽，纵向空间被双层 header 占掉 52px。

本轮只处理主执行界面的第一层信息架构：让运行上下文保持一行，主操作与低频布局控制分离，把重复的聚焦还回画布。不改变后端、路由、Run 状态来源、权限或文件写入边界。

改动：

- `desktop/src/app/pages/AgentCommandCenterPage.tsx:91` 增加 `layoutMenuAnchor` 状态；`:458` 的 `header.acc-contextbar[aria-label="当前运行"]` 保留标题、运行状态、指标与三个主操作。移除 context bar 内的「聚焦」按钮（`focusMode` 状态与 AgentTreeCanvas 工具栏那个按钮不变）；把「收起任务导航」「收起 Agent 详情」「重置布局」收进 `面板布局 ▾` 按钮（`:501` `aria-haspopup="dialog"` / `aria-expanded`），点击后打开 `Popover`，菜单项执行原来的 `setNavCollapsed`、`setInspectorCollapsed` 与 `resetLayout`，并关闭菜单。菜单里的状态说明是 `aria-hidden` 的 `<small>`，不改变按钮的可访问名。
- `desktop/src/herdr-19-ipx-refresh.css:559-568`：`.acc-ctx-stats` 占剩余空间并保持单行；`.ctx-stat` 从纵向小卡改成 30px 横向胶囊（label 在上、value 在下原来占 47px）；`.acc-ctx-actions` 三个按钮统一 30px 高。`:683` 仅对 1081–1320px 收窄 gap/padding 并禁止操作组被压到内容以下，避免 1280 下操作再次折行。1024 以下原有 1080 断点的导航/检查器单列堆叠不变。
- `desktop/src/app/pages/AgentCommandCenterPage.test.tsx` 的「四区面板可收起并恢复」补真实菜单路径的断言：打开 context bar 的 `面板布局`，aria-expanded 从 false→true，点收起再恢复 inspector；同时断言 context bar 只有一个（画布上的）`聚焦`，不再重复。Focus 按钮最终在页面只剩 1 个。

设计判断：Command Center 的顶栏首先回答“这是谁的任务、现在到哪一步、值多少”，因此指标排成紧凑的一行；可用的主动作只有打开 Run 与取消运行，其余全局的“收起/重置”不应当和 Run 控制抢同一视觉层级。画布聚焦属于画布，不应该是 Run 级动作。

## 2. 真实浏览器测量

同一登录租户、Vite 1420、API 18000、Chrome 1440×900 / 1280×800 / 1024×768；每张截图前等待真实 runs/tasks 数据加载完成。`theme` 由 app 的 `data-theme` 读取（默认 dark；探针初次加载设置 light，然后切换深色并 reload）。

改动前（1440×900，临时探针，仅作参考）：`.acc-contextbar` 高 **118px**，页面主 body 从 y≈218 开始，画布可见高度≈403px；既有完整原始截图保留为 `command-center-before-1440x900.png`。

| viewport | theme | context bar 高 | context bar 宽 | horizontalOverflow | 结果 |
|---|---:|---:|---:|---:|---|
| 1440×900 | light | **60px** | 1132px | false | 单行，全部 primary actions 可见 |
| 1440×900 | dark | **60px** | 1132px | false | 与 light 对齐 |
| 1280×800 | light | **60px** | 972px | false | 同一行，三个操作不再折行 |
| 1024×768 | light | **102px** | 744px | false | 保留 <=1080 的原有单列与换行，无裁切 |

以 1440×900 light 为例，改后：`contextbar` `{x:308,y:100,w:1132,h:60,bottom:160}`；主 body `nav 236×714`、`main 542×714`、`inspector 340×714` 从 y=160 开始；`canvas 542×461`（y=160…621）、`timeline 542×248`（y=626…874）。相比改前主 body 从 y≈218 开始，**纵向多出 52px 真正可见的画布/时间线空间**；右侧 Inspector 与左侧任务导航的尺寸和拖拽逻辑未变。三个按钮宽度 67 / 66 / 77px（30px 高）；context bar 内按钮字符串只有「打开 Run」「取消运行」「面板布局 ▾」。

## 3. 交互与可访问性验证

在同一真实页面用 DOM 快照和实际 click 验证：

- 点击「面板布局」后出现 `role=dialog` 的 `layout-menu`，它在 `document.body` 的 portal 里（与主题作用域同一 `:root` token）；菜单有「收起任务导航」「收起 Agent 详情」「重置布局」与当前状态说明；trigger 的 `aria-expanded` 为 true。
- 点「收起 Agent 详情」后：菜单立刻 unmount，`.acc-inspector` 不在 DOM，`.acc-body` 有 `inspector-collapsed`，`main` 从 542px 扩到 **889px**（714 高）。再打开菜单点「显示 Agent 详情」后 inspector 回来，状态恢复。
- 按 Escape 菜单关闭，focus 回到「面板布局」trigger。
- 没有 consoleError、没有 pageError。`failedRequests` 6 条 `net::ERR_ABORTED` 来自切换 light/dark 时主动 reload 中断在途请求，不是失败响应；正常 1440 light 首屏测量不受影响（记录在 JSON）。
- 既有测试还覆盖面板偏好持久化（panel-prefs.test 3 项）与上下文/树数据渲染；本次没有新增公开 API 或依赖。

## 4. 回归与证据

- `cd desktop && npm run -s test`：**72 files / 489 tests passed**，5.19s（其中该页测试 7 passed）。
- `npm run -s typecheck`：RC0（日志为空）。
- `npm run -s build`：RC0，built **14.08s**；仍有既存的大 chunk warning（index 1.90MB / editor 4.14MB），非本轮引入。
- 证据在 `build/desktop/qa/desktop-2.0/p2/`：`command-center-before-1440x900.png`、`command-center-after-1440x900.png`、`command-center-after-dark-1440x900.png`、`command-center-after-1280x800.png`、`command-center-after-1024x768.png`、`command-center-layout-menu-1440x900.png`、`command-center-contextbar.json`、`check-command-center-contextbar.cjs`、`vitest.log`、`typecheck.log`、`desktop-build.log`、`check-command-center-contextbar.log`。截图 1440×900 light 的 sha256 为 `c9d319f189b2b6cd59b7942b667302da5b2d026edf945460214676600572b839`。
- 复跑：`node build/desktop/qa/desktop-2.0/p2/check-command-center-contextbar.cjs`（需要本地 Vite 1420/API 18000 已启动并使用本机测试租户登录）。

## 5. 边界

这只是 P2 的第一刀，不等同 P2 完成：Agent Command Center 的任务树/Agent Tree/依赖 DAG 展开、节点边交互、Inspector 的数据覆盖、时间线过滤与回放、多 Run 切换、事件 SSE 去重/重连、长时运行性能、网格拖拽/键盘完整路径仍未在这轮重做；P1 的完整组件 token/density 与逐页验收也仍未完成。无新后端接口，无权限边界变化。
