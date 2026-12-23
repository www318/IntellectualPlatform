# IPX Desktop 2.0 — P2 Agent Command Center

日期：2026-12-15。状态：**进行中，已完成七十三刀：Run Context Bar 操作分层与信息密度、真实长标题/多 Agent 回退修正、Team Run → 指挥中心深链接修正、画布容器自适应、Task Navigator 根运行过滤、服务端历史任务搜索、Inspector 上下文的真实风险/委派状态、Inspector 执行页签的真实直接子运行，时间线事件行不再把历史快照当作当前运行状态，任务详情的事件行同样不再把历史快照显示成当前状态，并让任务详情中的子运行显示其所属完整 TeamRun 血缘、修复 RunDetail 右列因血缘 nowrap 文本撑宽的横向溢出，让 TeamRun 的 partial 状态按运行语义显示并计入独立摘要，并让任务详情的 partial 状态同样使用运行语义，进一步把共享 `RunStatusChip` 迁移到 Team 看板与 Agent Timeline 的 partial 运行显示，并修复 Agent Board 将 partial 运行排除在已结束列之外、且用通用账本文案显示的问题，并让「恢复上次工作」的卡片按运行语义显示 partial TeamRun 的「部分完成」，并让任务中心把 partial 运行计入摘要、按运行语义显示并支持筛选，并让 Task Navigator 的 Agent 搜索覆盖以委派子运行身份参与的历史 TeamRun，并让 Team 看板的运行中轮询刷新保留用户的回放位置与任务筛选，并让 Agent Timeline 按页脚承诺对运行中的 Run 每 8 秒刷新快照、结束后停止，且完成后不再显示「实时刷新中」，并让 Task Navigator 按 20 条分批展开最近运行与历史搜索结果、显示真实总数，并让 Agent Timeline 的 SSE 断流通过持久化事件快照补齐缺失事件、恢复续传，并让 Command Center 的 Inspector 从运行详情已有的 Files Scope、Worktree 与设备字段展示真实值（无 Team Run / 审计记录时仍可读），并补上拒绝路径，并让 Agent Timeline 切换运行先清掉上一运行的详情再显示新运行的加载状态，并让 Team 看板切换选中的 Team Run 时先清掉上一看板、在请求返回前显示加载占位，并让 Task Navigator 在改搜期间隐藏上一次搜索的结果与总数，并让 Agent Timeline 的终态事件快照恢复继续翻页直到游标取完、不再在 200 条单页处提前结束，并让任务详情（RunDetail）的终态事件快照恢复同样翻完所有页，并让 Agent Timeline 的执行事件支持按关键词与范围筛选、显示匹配/总数并在切换 Run 时清空过滤，并让 Agent Timeline 的当前已加载/已筛选事件支持单步与自动回放、速度切换、暂停与退出，回放不改变运行状态，并抽出共享事件回放控件，让任务详情（RunDetail）的已加载执行事件也可单步/自动播放、切换速度、暂停与退出（切换运行或离开回放即恢复全量，不改变运行状态），并让 RunDetail 换 Run 时不再显示上一运行的 TaskControl 动作，并让 Task Navigator 在首批 100 条展示完后按服务器 offset 继续加载更早的根运行，并让共享 TraceFeed 的执行事件可按需展开原始载荷与收起，并让 Inspector 的运行模型缺少扁平 model 时从真实 definition_snapshot.run_model 显示，并让 Inspector 的结果页显示运行详情已有的 verification_summary，并让任务详情（RunDetail）的基本信息显示真实 Agent、模型、知识库与时间戳，并让 Inspector 的「事件」页签可按需展开单条事件的真实原始载荷、同一时刻只保留一个展开项，并让 Task Navigator 的历史任务搜索在服务端按相关度优先排序、前端保留该顺序，并让 Agent Timeline 与 RunDetail 在事件流失败时给出明确的重新连接入口、重连成功后清除瞬时的恢复错误，并让 TeamsPage 的 Replay 在事件流失败时显示共享错误态与「重新连接」入口、自动重连时保留已加载事件，并让 Agent 指挥中心的根/子运行事件流失败时显示可操作的错误态与「重新连接」入口、聚合子流连接状态并重新订阅根流与已挂载子流，并让 Agent Timeline 的运行头与最近运行列表显示真实元数据、在摘要缺失时回退运行详情与 definition_snapshot、缺值显示「未提供」，并让 Activity、Agent Board 与 Tasks 在名称/模型缺失时显示「未提供」、没有名称时显示真实 ID，不再显示猜测默认值，并让 RunDetail 的基本信息用真实创建/更新时间显示耗时，按已有 `execution.usage.reported` 事件与成本账本显示 Token 与成本、无记录时显示「未提供」而不是 0，并让 Change Review 的手动重新连接保留已收到事件并从最后已收 sequence 续传，并让 Agent Lens 的 Run 上下文快照按真实 `{run_id, snapshots, count}` 包装加载、展示快照列表与六条元数据条目，不再因裸数组假设而让页面崩溃，并让 Inspector 的 Memory 概览与上下文「Memory 快照」行读取同一 Run 最新上下文快照的偏好与记忆分区、显示真实纳入状态与阶段/attempt，无记录或读取失败时如实「未提供」，并让 Inspector 与 RunDetail 共用的运行事件汇总按服务端 next_after 翻完全部分页、累计真实 usage Token 与事件数，空页、缺失或重复游标时停止，不再停在第一页 500 条，并让工作区历史对话重开时按服务端 `next_after` 翻完该 Run 的全部事件，补全过程步骤、最终 usage 与上下文回执，空页或游标不前进时停止，并让工作区聊天在流未终态、改按运行记录轮询时先按 `next_after` 翻完剩余事件页再收尾，审批等待轮询也读取完整事件，空页或游标不前进时停止，并让运行成本账本读取、Agent Timeline 的按运行成本聚合、Agent Board 的运行卡成本与 Inspector/RunDetail 的成本说明统一按 execution_id 归因，不再被 agent_run_id 上的其它执行记录误归因，并让 Token 与成本页的成本明细在合法的 null `execution_id` 上显示「未归属运行」而不再崩溃，并让 Agent Timeline 按 `execution_id` 查询当前 Run 的成本账本，不再被租户最近 200 条账本窗口截断，并让 Agent Board 按每个已加载运行的 `execution_id` 查询成本账本，不再被租户最近 100 条账本窗口截断，并让任务中心在首 100 个运行之后按服务器 `offset` 手动加载更多任务（短页即止，刷新或重新筛选回到第一页），并让活动流在「全部 / 运行」下按服务器 `offset` 手动加载首 50 个运行之后的更多运行（满页继续、短页停止，失败保留已加载运行并可重试），并让 Agent Timeline 的运行选择列表按服务器 `offset` 手动加载首 50 条之后的更早运行（满页继续、短页停止，手动刷新保留已加载窗口，失败保留列表并可重试），并让审计日志按服务器 `offset` 分页加载更早记录（200 条一页，满页继续、短页停止，加载后可过滤最老记录，失败保留并可重试，刷新重置到首 200 条），并让工作区历史对话菜单按服务器 `offset` 加载首 20 条之后的更早对话（每页 20 条，满页继续、短页停止，加载失败保留已加载对话并可重试，每次重新打开重置为最新 20 条），并为既有 `GET /api/agent/conversations` 增加可选 `offset`（默认 0，仍只读当前用户自己的对话），并让 Inspector 概览显示运行详情的知识库、会话与 Agent 版本引用，并让 Inspector 上下文页签显示运行详情已有的工具白名单状态：空名单显示「未限制（空名单）」、非空显示真实名称、缺失或无法解析显示「未提供」，并让任务详情（RunDetail）的基本信息同样显示运行详情已有的工具白名单状态：空名单显示「未限制（空名单）」并注明仍受风险上限与沙箱约束、非空显示真实名称、缺失或无法解析显示「未提供」，并让任务详情（RunDetail）的基本信息显示运行详情已有的 Agent 版本、项目与任务引用，并让运行详情的状态分布显示已有验证摘要（通过、未通过、部分通过、未运行，未知值保留原文，缺失显示未提供），并让任务详情基本信息显示运行详情已有的生效风险天花板、沙箱档位、审批与续跑次数（受限/只读收紧会注明，缺失显示未提供），并让任务详情（RunDetail）的基本信息显示同一运行详情已有的 Worktree、设备与 Files Scope（复用 Inspector 的解析与渲染，缺失、空白或非法 JSON 显示「未提供」，空允许/拒绝路径与权限明确显示），并让任务详情（RunDetail）新增「能力快照」区显示同一运行详情已有的能力模式、Harness、已选技能与按 tools 逐项统计的工具可用性（不采用 summary），缺失、空快照与无法解析各有明确状态，并让任务详情（RunDetail）新增「运行定义」摘要区显示同一运行详情已有的 definition_snapshot 的名称、版本、模型、最大步数、工具名称与描述（空快照、缺失与非法 JSON 有明确状态，不展示 system_prompt 或 policy 明细），并让任务详情（RunDetail）的「运行血缘」区显示同一运行详情已有的委派层级、子运行序号、根/父运行引用与委派步骤，并让任务详情（RunDetail）的基本信息显示同一运行详情已有的续跑租约代次、租约持有者与到期时间（0 为有效值，缺失显示「未提供」），并让指挥中心 Inspector 的「执行」页签显示同一运行详情已有的续跑租约代次、租约持有者与到期时间（0 为有效值，缺失显示「未提供」）**。方案见 [IPX Desktop 2.0 — Unified AI Workspace](ipx-desktop-2.0-plan.md)，前置主题与组件契约见 [P1 Design System](ipx-desktop-2.0-p1-design-system.md)。

## 1. 这刀改什么

真实 Chrome 在 1440×900 打开 Agent 指挥中心，改动前 Run Context Bar（`.acc-contextbar`）高 **118px**，标题、运行状态、五个指标与六个操作全部常驻，其中操作和状态被挤成两行；画布工具栏已经有一个「聚焦」，context bar 又重复一个；右栏宽 340px，画布只有 542px 宽，纵向空间被双层 header 占掉 52px。

本轮只处理主执行界面的第一层信息架构：让运行上下文保持一行，主操作与低频布局控制分离，把重复的聚焦还回画布。不改变后端、路由、Run 状态来源、权限或文件写入边界。

改动：

- `desktop/src/app/pages/AgentCommandCenterPage.tsx:91` 增加 `layoutMenuAnchor` 状态；`:458` 的 `header.acc-contextbar[aria-label="当前运行"]` 保留标题、运行状态、指标与三个主操作。移除 context bar 内的「聚焦」按钮（`focusMode` 状态与 AgentTreeCanvas 工具栏那个按钮不变）；把「收起任务导航」「收起 Agent 详情」「重置布局」收进 `面板布局 ▾` 按钮（`:501` `aria-haspopup="dialog"` / `aria-expanded`），点击后打开 `Popover`，菜单项执行原来的 `setNavCollapsed`、`setInspectorCollapsed` 与 `resetLayout`，并关闭菜单。菜单里的状态说明是 `aria-hidden` 的 `<small>`，不改变按钮的可访问名。
- `desktop/src/herdr-19-ipx-refresh.css:559-568`：`.acc-ctx-stats` 占剩余空间并保持单行且不被压缩（`flex:1 0 auto`）；`.ctx-stat` 从纵向小卡改成 30px 横向胶囊（label 在上、value 在下原来占 47px）；`.acc-ctx-actions` 三个按钮统一 30px 高且保持单行（`flex-wrap:nowrap; flex-shrink:0`）。`:683` 对 ≤1320px 收窄 gap/padding；`:684` 在 ≤1279px 改为整条 context bar 换行，让标题保持可读；1080 以下原有导航/检查器单列堆叠不变。真实长标题场景的回归见 §5。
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
| 1024×768 | light | **98px** | 744px | false | 保留 <=1080 的原有单列与换行，无裁切 |

以 1440×900 light 为例，改后：`contextbar` `{x:308,y:100,w:1132,h:60,bottom:160}`；主 body `nav 236×714`、`main 542×714`、`inspector 340×714` 从 y=160 开始；`canvas 542×461`（y=160…621）、`timeline 542×248`（y=626…874）。相比改前主 body 从 y≈218 开始，**纵向多出 52px 真正可见的画布/时间线空间**；右侧 Inspector 与左侧任务导航的尺寸和拖拽逻辑未变。三个按钮宽度 67 / 66 / 77px（30px 高）；context bar 内按钮字符串只有「打开 Run」「取消运行」「面板布局 ▾」。

## 3. 交互与可访问性验证

在同一真实页面用 DOM 快照和实际 click 验证：

- 点击「面板布局」后出现 `role=dialog` 的 `layout-menu`，它在 `document.body` 的 portal 里（与主题作用域同一 `:root` token）；菜单有「收起任务导航」「收起 Agent 详情」「重置布局」与当前状态说明；trigger 的 `aria-expanded` 为 true。
- 点「收起 Agent 详情」后：菜单立刻 unmount，`.acc-inspector` 不在 DOM，`.acc-body` 有 `inspector-collapsed`，`main` 从 542px 扩到 **889px**（714 高）。再打开菜单点「显示 Agent 详情」后 inspector 回来，状态恢复。
- 按 Escape 菜单关闭，focus 回到「面板布局」trigger。
- 没有 consoleError、没有 pageError。`failedRequests` 6 条 `net::ERR_ABORTED` 来自切换 light/dark 时主动 reload 中断在途请求，不是失败响应；正常 1440 light 首屏测量不受影响（记录在 JSON）。
- 既有测试还覆盖面板偏好持久化（panel-prefs.test 3 项）与上下文/树数据渲染；本次没有新增公开 API 或依赖。

## 4. 回归与证据

- `cd desktop && npm run -s test`：**72 files / 490 tests passed**（`style-guard.test.ts` 15 passed；其中该页测试 7 passed）。
- `npm run -s typecheck`：RC0（日志为空）。
- `npm run -s build`：RC0，built **12.60s**；仍有既存的大 chunk warning（index 1.90MB / editor 4.14MB），非本轮引入。
- 证据在 `build/desktop/qa/desktop-2.0/p2/`：`command-center-before-1440x900.png`、`command-center-after-1440x900.png`、`command-center-after-dark-1440x900.png`、`command-center-after-1280x800.png`、`command-center-after-1024x768.png`、`command-center-layout-menu-1440x900.png`、`command-center-contextbar.json`、`check-command-center-contextbar.cjs`、`vitest-long-title.log`、`typecheck-long-title.log`、`desktop-build-long-title.log`、`check-command-center-contextbar.log`、`style-guard-long-title.log`、`command-center-long-title-*.png`、`command-center-long-title.json`、`check-command-center-long-title.cjs`、`command-center-long-title-before.json`。首刀截图 1440×900 light 的当前 sha256 为 `e0dd91b65c55a631ea24feba340c0c6d47eb18b345aacdf6580c67efd7f47c0b`。
- 复跑：`node build/desktop/qa/desktop-2.0/p2/check-command-center-contextbar.cjs`（需要本地 Vite 1420/API 18000 已启动并使用本机测试租户登录）。

## 5. 第二轮：真实长标题 + 多 Agent 数据的回退修正

首刀交付后继续用真实多 Agent 数据核对，发现 60px 只对短的「汇总今天的变更」标题成立。真实根运行 `fe75ca7a-85fc-4d68-b709-483c1024bade`（Browser QA Fix Loop，2 个 Browser QA Agent）的标题为「第12.1轮 R03：后台运行期间关闭桌面再重开，重连接原 Team Run（只读等待验证）」；在这个数据下首刀 CSS 的 context bar 又回到 **85px**。根因不是标题本身占两行，而是 `.acc-ctx-actions` 继承基础的 `flex-wrap:wrap` 且可收缩：stats 挤到 464px 时操作组从 222px 缩到 211px，第三个「面板布局」被折到第二行（实测按钮 x=1285/1358/1347，第三按钮 y=145）。同时 stats 被压到 453px 而内容需要 488px，存在内部裁切；这解释了为什么短标题的 60px 通过并不足够。

第二轮改动仍只落在 `desktop/src/herdr-19-ipx-refresh.css`：`.acc-ctx-actions` 不换行也不收缩；`.acc-ctx-stats` 改为 `flex:1 0 auto`，拒绝压到内容以下，让标题的既有 ellipsis 承担窄宽度收缩；新增 `@media (max-width:1279px)` 整条 header 换行，避免标题被挤到 105/33px 仍无人可读；≤1320 的 gap/padding 压缩覆盖到 1080 以下，让 1024 少 4px 高度。`style-guard.test.ts` 新增 1 项守护（no-wrap/no-shrink/flex:1 0 auto/1279 断点），共 15 项通过。

真实 Chrome（同一 R03 数据、light、10 个宽度）最终测量（完整数据 `command-center-long-title.json`，检查 flags 全 true：无 stats 裁切、无横向溢出、操作组 1 行、无 console/page error）：

| viewport | context bar 高 | stats 内容 | 标题宽 | 备注 |
|---|---:|---:|---:|---|
| 1440×900 | **60** | 488/488 | 305 | 一行，真实长标题数据 |
| 1366×768 | 60 | 488/488 | 231 | 一行 |
| 1321×800 | 60 | 488/488 | 186 | 一行 |
| 1280×800 | 60 | 488/488 | 185 | 一行，标题省略但可读 |
| 1200×800 | 96 | 658/658 | 340 | 整条换行，标题完整 |
| 1100×800 | 96 | 586/586 | 340 | 整条换行 |
| 1080×800 | 98 | 574/574 | 340 | 整条换行 |
| 1024×768 | 98 | 518/518 | 340 | 整条换行，较首刀 102→98 |
| 900×700 | 136 | 616/616 | 340 | 更窄，换行但无裁切 |
| 640×700 | 136 | 564/564 | 340 | 更窄，换行但无裁切 |

前 4 行和 1280 的 stats 宽/内容宽相等，标题可省略但不会挤掉 stats；≤1279 改为让整条 header 换行，不再出现“标题只剩「第12.1轮 R03：后…」却仍是一行”。修复前截图 `command-center-long-title-before-1440x900.png`（h85）与修复后 `command-center-long-title-1440x900.png`（h60，sha256 `685306050d74de2d6c358b927510b371cd1d9e59511edc4a91818e98e2bca92a`）可直接对照。复跑：`node build/desktop/qa/desktop-2.0/p2/check-command-center-long-title.cjs`（真实登录、选 R03 的第一个 root、遍历十档 viewport）。

同一轮也观察到 Task Navigator 的真实边界：`fetchActiveRootRuns(limit=20)` 只从 `/agent/runs?limit=100` 最新 100 条中截 20 个 root，搜「修复闭环」返回 0 个；更早的 3 节点 fix-loop 不在这个窗口里。它不是本轮 context bar 的修改范围，后续需要服务端搜索/分页后再补，不能把它宣称为已解决。

## 6. 第三轮：Team Run → Agent 指挥中心的深链接

前两刀修完顶栏后，用真实旧 Team Run 核对「打开指挥中心」时发现：`TeamsPage` 的按钮传了 `board.run.supervisor_run_id`，但地址跳转后页面仍然显示最新的一条 Code Explorer run，而不是该 Team Run 的 supervisor。

真实复现（1440×900 Chrome，`deeplink-before.json`）：打开 `#/app/agent-command-center/d424c017-0fcd-4c7d-88f1-4a017dac0a05`，hash 保留了这个 id，页面标题却是「汇总今天的变更 / Agent Run #1abf4b7a · Code Explorer」；截图 `command-center-deeplink-before-1440x900.png`。根因有两层，必须一起修：

1. `desktop/src/router.ts:199` 的 `ID_VIEWS` 漏了 `"agent-command-center"`。`parseRoute` 因而不解析第二段 id，`routeHash` 也不追加 id；`TeamsPage` 的 `navigate("agent-command-center", supervisor_run_id)` 在真实点击中从未把 supervisor id 写进地址。把该 view 加进 `ID_VIEWS` 后，`desktop/src/app/router.test.ts:79` 的 `ID_CASES` 也覆盖了它的往返序列化/解析。
2. `desktop/src/app/pages/AgentCommandCenterPage.tsx:254` 的 `loadRoots` 只拿 `fetchActiveRootRuns(20)`，id 不在最近 20 个 root 时就静默落到 `list[0]`。新增 `resolveLinkedRoot(initialRunId)`（`:77`）：调用 `fetchRunTree(initialRunId)`，若传入的是委派子运行（`root_run_id` 与当前 `tree.root_run_id` 不同），再按 `root_run_id` 取真正的根树，优先返回 `tree.root_run_id` 对应节点。`loadRoots` 在 id 不在最近列表时调用它；加载失败给出「无法打开指定运行：…」而不是展示无关运行，成功则把 linked root 放到 roots 第一位并选中。不会修改 Team Run 数据或权限边界。

真实数据：旧 TeamRun `b97ca877-c6f4-43d5-a541-86dab14adc37`（01:41:42Z）的 supervisor 是 `d424c017-0fcd-4c7d-88f1-4a017dac0a05`，有 3 个节点（Browser QA → Workspace Coder + Browser QA）。该 TeamRun 不在 `/agent/runs` 最新 100 条 root 的 top20 内（19 个 TeamRun 中 13 个如此）。本轮实测：

- **Teams 页面真实点击**（`deeplink-after-teams-navigation.json`）：打开 `#/app/teams/b97ca877…`，点「打开指挥中心」→ `#/app/agent-command-center/d424c017…`，标题是「[修复闭环] 源 QA run c962da24…：B02 验收失败：点击减一后计数未减少。」，副标题「Browser QA Fix Loop · Team Run #b97ca877」，画布 3 个节点，errors 为空；截图 `command-center-deeplink-teams-after-1440x900.png`。
- **直接 root 深链**（`deeplink-after-root.json`）：同一地址正确打开 d424；导航当前项是第一行 d424，随后才是最新 Code Explorer；errors 为空。
- **委派子运行深链**（`deeplink-after-child.json`）：直接打开 Workspace Coder 子运行 `dcab7779…` 时，地址保留 id，页面显示它真正归属的 Team Run 根、当前项 d424、3 个节点，errors 为空。
- 自动化：`AgentCommandCenterPage.test.tsx:184` 新增「深链接指向最近列表之外的 Team Run 时，不会被最新运行替换」，mock latest 列表只有 `root-1`、route id 为 `old-root`，断言当前导航为旧 Team、header 为 `Agent Run #old-root · Browser QA`、画布包含旧子节点；`router.test.ts` 的 ID_CASES 增加该 view。`npx vitest run src/app/router.test.ts src/app/pages/AgentCommandCenterPage.test.tsx` → **17 passed**；全量 Vitest **72 files / 491 tests passed**（`vitest-deeplink.log`），typecheck RC0，build RC0 12.42s（`desktop-build-deeplink.log`，既有大 chunk warning）。

证据在 `build/desktop/qa/desktop-2.0/p2/`：`deeplink-{before,after-root,after-teams-navigation,after-child}.json`、`command-center-deeplink-{before,after,teams-after}-1440x900.png`、`check-command-center-deeplink-{root,teams,child}.cjs`、`vitest-deeplink.log`、`desktop-build-deeplink.log`。复跑脚本需要 Vite 1420/API 18000 与本机测试租户登录（`check-command-center-deeplink-teams.cjs` 还会从真实 team-runs 列表定位该旧 TeamRun）。

## 7. 第四轮：画布随容器尺寸自动适配

在 1440 打开包含 3 个节点的旧 TeamRun（`d424c017…`）后把视口缩到 1280，画布仍停在 **100%**，右侧 Browser QA 节点被 `.acc-canvas-scroll` 视口裁掉。根因是 `AgentTreeCanvas` 只按新任务树 key 在首次获得宽高时做一次 `fit()` 然后 `observer.disconnect()`：窗口或两侧面板改变尺寸后不再 re-fit。用户调过缩放后不应被抢比例，但自动模式应该继续把当前拓扑放进视口。

本轮只改 `desktop/src/app/pages/agent-command-center/AgentTreeCanvas.tsx` 并新增了组件测试（无后端/路由/权限变化）：

- `autoFit` ref 区分自动模式与用户接管：新 root key、点击「适配」或按 `0` 开启跟随；点 ± 缩放、重置、开始拖动画布后关闭跟随（`AgentTreeCanvas.tsx:240,287,302-309,338,364-376,430,458,567`）。容器 ResizeObserver 只在 `autoFit && fittedKey` 时调用同一个 `fit()`；手动缩放后 resize 不再覆盖比例。原有「同一棵树的 5 秒刷新不重置缩放」保持不变。
- 新增 `desktop/src/app/pages/agent-command-center/AgentTreeCanvas.test.tsx` 3 例：容器 600→432 时 100%→80% 并在视口内；手动放大到 90% 后 432→552 的 resize 保持 90%，按「适配」回 100% 并重新跟随（再窄化变 80%）；切换到新 root 后恢复自动适配（之前的手动 90% 被新树 fit 覆盖）。

真实 Chrome（light、旧 TeamRun `d424c017-0fcd-4c7d-88f1-4a017dac0a05` 三节点、layout 宽 504；脚本 `check-command-center-canvas-resize.cjs`，数据 `command-center-canvas-resize.json`，全部 flags true、console/page errors 为空）：

| 步骤 | viewport | zoom | scroll client | 节点全部在视口 |
|---|---:|---:|---:|---|
| 首次打开 | 1440×900 | 100% | 542×389 | true |
| 窄化窗口 | 1280×800 | **80%** | 432×289 | true |
| 手动「放大」 | 1280×800 | 90% | 432×289 | true |
| 手动后继续窄化 | 1100×800 | 90%（保留） | 280×231 | false（可滚动，符合手动缩放意图） |
| 点击「适配」 | 1100×800 | **50%** | 280×231 | true |
| 重新变宽并自动跟随 | 1440×900 | 100% | 542×389 | true |

自动适配验证通过并不意味着 tree 布局在任意宽度下都无遮挡；手动缩放导致的视口外节点仍可通过滚动到达。真实浏览器证据截图：`command-center-canvas-resize-initial-1440x900.png`、`command-center-canvas-resize-after-1440x900.png`。自动化为 `npx vitest run src/app/pages/agent-command-center/AgentTreeCanvas.test.tsx`（3 passed）；全量 Vitest **73 files / 494 tests passed**（`vitest-canvas-resize.log`），typecheck RC0（`typecheck-canvas-resize.log`），build RC0 12.53s（`desktop-build-canvas-resize.log`，既有大 chunk warning）。

## 8. 第五轮：Task Navigator 的 TEAM RUNS 只显示根运行

用真实的多 Agent Team Run 复核 Task Navigator 时发现：`TEAM RUNS` 列表来自 `/agent/runs` 最新 100 条，再由客户端筛选后取前 20。但该接口原先既没有 SELECT、也没有在 `AgentRunListItem` 暴露 `parent_run_id` / `root_run_id`，于是 `fetchActiveRootRuns` 的“只保留 root”条件对所有行都为真。真实租户的 100 条窗口里有 **29 条委派子运行**；旧投影 top20 只有 **15 条根**，混入 5 条 child（`32a6fc80`、`1f4bc283`、`15ac2ff5`、`287ed431`、`f630e4e7`），点中它们会把子运行当成独立 Team Run 显示。

本轮不新增路由，不改租户/用户 scope：

- 服务端 `services/api/routers/agent.py:641` 的 `AgentRunListItem` 增补可空的 `parent_run_id` / `root_run_id`；`list_agent_runs`（`:2529`，SELECT 在 `:2538`）读取 `r.parent_run_id,r.root_run_id` 并回传；生成的 `contracts/openapi/ipx-api-v1.json` 同步这两个 optional 字段。
- 客户端 `desktop/src/app/pages/agent-command-center/api.ts:50` 的 `fetchActiveRootRuns` 只保留 `root_run_id === run_id` 的真根运行；老服务端未返回 lineage 时仅退回既有的 `!root_run_id && !parent_run_id`，不把未知状态误判为 child。`desktop/src/app/pages/agent-command-center/api.test.ts:39` 增加子/根混排的回归；`tests/test_workbench_api.py:109` 增加真实 FastAPI + DB 测试，确认 root 的 `parent_run_id` 为空、`root_run_id` 自指，child 的两个 lineage 字段都指向 root。

真实 Chrome（1440×900、light、本地 Compose API 更新后）对 100 条窗口的计算：**71 条根**（52 条 `root_run_id == id` + 19 条旧数据两个字段都为空）、29 条 child。修改后 Task Navigator 显示 20 项，显示 ID 与按新规则算出的 `expectedRootIds` 完全一致，旧投影会混入的 5 条 child 全部不再出现；点第 10 行多 Agent 根 `fe75ca7a…` 后，header 显示 R03 标题，画布为 2 个 Browser QA 节点。`command-center-task-roots.json` 的 10 个 checks 全为 true，console/page errors 为空；截图 `command-center-task-roots-1440x900.png`，脚本 `check-command-center-task-roots.cjs`，日志 `command-center-task-roots.log`。

自动化：`npx vitest run src/app/pages/agent-command-center/api.test.ts` → **6 passed**（`vitest-root-lineage-targeted.log`）；`pytest -q tests/test_workbench_api.py` → **2 passed**（`pytest-root-lineage.log`）；全量 Vitest **73 files / 495 tests passed**（`vitest-root-lineage.log`），typecheck RC0（`typecheck-root-lineage.log`），build RC0 11.68s（`desktop-build-root-lineage.log`，既有大 chunk warning）。

## 9. 第六轮：Task Navigator 的服务端历史搜索

第五轮修掉子运行混入之后仍有一个明确的入口缺口：搜索框只对当前 top20 根运行做本地 `matchesRun` 过滤，最近 100 条窗口之外的历史 Team Run 不可达。用真实租户旧 root `e9f72c89-7cac-49f5-b8ae-9f2a450aeaea`（updated_at 2026-12-15T01:33:32Z，问题为「[修复闭环] 源 QA run 10358c4b…：B02 验收失败：点击减一后计数未减少。」）复核：该 root 不在初始 20 个 root 中；修复前搜索框没有可发往服务端的历史查询路径。

本轮仍在同一个带登录态的 `/api/agent/runs` 上做增量，不新增端点、不改 tenant/user scope：

- `services/api/routers/agent.py:2530` 的 `list_agent_runs` 新增可选 `q`（≤120 字符，默认空）与 `roots_only`（默认 false）。`q` 对 `r.question`、`r.id::text`、`a.name`（Agent 名称）做不区分大小写匹配，并把 `%`、`_`、`\` 先转义后使用 `ESCAPE '\'`；`roots_only` 只保留 `root_run_id = id` 或旧数据两字段都为空的根。租户/用户 WHERE 条件原样保留。`r.id::text` 的 cast 是必须的：第一次 pytest 真实报 `psycopg.errors.UndefinedFunction: operator does not exist: uuid ~~* text`，补 cast 后通过。OpenAPI `contracts/openapi/ipx-api-v1.json` 已重新导出并新增这两个可选参数。
- `desktop/src/app/pages/agent-command-center/api.ts:50` 的 `fetchActiveRootRuns(limit=20, query="")` 在 query 非空时请求 `/agent/runs?limit=100&q=<encodeURIComponent(q)>&roots_only=true`；无 query 时仍请求原来的 `/agent/runs?limit=100`，继续做 lineage 根过滤与更新时间排序。搜索的会话状态独立于初始最近列表。
- `desktop/src/app/pages/AgentCommandCenterPage.tsx:108` 新增 `searchRoots`、`searching`、`searchError`、`searchNonce` 与 `searchRequestRef`；`:307` 的 `searchText` 驱动 250ms 防抖的 `fetchActiveRootRuns(20, searchText)`，旧响应按 request ref 丢弃。搜索时显示 `正在搜索历史运行…`（`role=status`，容器 `aria-busy`），出错显示「搜索任务失败」并可重试，空结果显示「没有匹配的历史任务」与「清除搜索」；`:641` 的输入标签/placeholder 改为「搜索任务或 Agent（含历史）」，计数和 `TEAM RUNS` 使用可见的搜索结果。清空关键词会取消未完成的搜索并恢复初始最近列表；初始 list error/空态在搜索时不会误显。没有改画布、Inspector、时间线、Run 控制或后端权限逻辑。

真实 Chrome（1440×900、light、本地 Vite + 更新后的 Compose API）：
- 初始 UI 20 个根，第一个 `1abf4b7a`，不包含历史 root `e9f72c89…`；
- 输入完整运行 ID 后观察到 `正在搜索历史运行…`，请求 URL 为 `/api/agent/runs?limit=100&q=e9f72c89-7cac-49f5-b8ae-9f2a450aeaea&roots_only=true`，结果恰为 1 条 `e9f72c89`，`TEAM RUNS 1`，无错误 alert、`aria-busy` 已清；
- 点击结果后该行 `aria-current=true`，上下文切换到 `Browser QA Fix Loop · Team Run #e4bebff8`，画布加载 **3 个节点**；清空搜索后恢复 20 个初始根；
- 所有 13 个 checks 为 true，console errors / page errors 均为空。证据：`check-command-center-history-search.cjs`、`command-center-history-search.json` / `.log`、`command-center-history-search-1440x900.png`、`command-center-history-search-selected-1440x900.png`（截图）。

自动化：`npx vitest run src/app/pages/agent-command-center/api.test.ts src/app/pages/AgentCommandCenterPage.test.tsx` → **16 passed**（API 7 + page 9；`vitest-search-targeted.log`），页面的新回归覆盖“在服务端搜索历史运行，清空后恢复最近列表”；`pytest -q tests/test_workbench_api.py` → **3 passed，11.96s**（`pytest-search.log`），新增用例覆盖 q 搜索、roots_only（含 legacy 根）、`%`/`_` 字面量转义和 121 字符验证失败；相关 5 个后端文件 → **47 passed，27.73s**（`pytest-search-related.log`）。全量 Vitest **73 files / 497 tests passed，5.17s**（`vitest-search.log`），typecheck RC0（`typecheck-search.log`），build RC0 14.04s（`desktop-build-search.log`，只有既有大 chunk warning）。OpenAPI snapshot、doc_facts（V156）与 diff check 在提交前复核。

## 10. 第七轮：Inspector 上下文页签不再用 sandbox 推断权限与委派

第六轮之后继续核对 Inspector（`desktop/src/app/pages/agent-command-center/AgentInspector.tsx`）时发现，「上下文」页签的两个状态并非来自运行事实：

- 风险天花板写死为 `node.sandbox_profile === "restricted" ? "MEDIUM" : "CRITICAL"`；
- 可再委派写死为 `restricted ? "否（工具不可见）" : "是"`。

这与同文件“取不到时显示未提供、不用演示值冒充”的注释相矛盾，且真实的 `GET /api/agent/runs/{id}` 已返回 `max_risk_level`、`sandbox_profile`、`permission_mode` 与 `capability_snapshot_json`，只是前端 `RunDetail` 类型漏了前两者。真实 100 条窗口里有 20 条 `default/standard/MEDIUM` 带能力快照，UI 却把它们显示为 `CRITICAL` / `可再委派 是`（例如 `1abf4b7a…` 的能力快照里 `delegate_to_agent` 为 `unavailable`、`reasons: ["not_bound"]`）；19 条旧 Team Run 根（`restricted`、落库 `max_risk_level=CRITICAL`、无快照）则被显示为 `否（工具不可见）`，同样是凭 sandbox 猜的。

**生效上限的规则**：`services/agent_runtime/tool_policy.py` 的 `DEFAULT_MAX_RISK = "CRITICAL"`，restricted 沙箱把高于 `MEDIUM` 的上限收紧到 `MEDIUM`；`services/agent_runtime/run/setup.py:63-68` 的 `resolve_policy` 最后对 `permission_mode=read_only` 设 `LOW`。Team Run 根在创建时直接写入 `sandbox_profile='restricted'` 而未写 `max_risk_level`，所以记录值为 `CRITICAL`，实际执行前才被 resolve 到 `MEDIUM`。显示既不能用 raw `max_risk_level` 原样冒充，也不能只按 sandbox 猜。

**修正**（仅展示层，没有后端/权限/路由改动）：

- `desktop/src/app/pages/agent-command-center/types.ts:106-107` 给 `RunDetail` 补 `max_risk_level?` 与 `sandbox_profile?`。
- `desktop/src/app/pages/agent-command-center/AgentInspector.tsx:660` 新增 `effectiveRiskCeiling(detail, fallbackSandboxProfile)`：`read_only → LOW`，`restricted` 且记录值高于 `MEDIUM` → `MEDIUM`，否则使用记录的 `max_risk_level`；空值返回 null。`:173-180` 由它计算 `riskCeiling`，上下文 `<dd>`（`:419-434`）在收紧时显示真实值 `MEDIUM` 加 `由restricted 沙箱收紧（记录 CRITICAL）`；缺少记录值显示 `未提供` 而非 CRITICAL。
- `AgentInspector.tsx:684` 新增 `describeDelegateTool(capability)`，只在能力快照里找 `delegate_to_agent`，映射 `available` / `requires_approval` / `unavailable` 与 reasons（`not_bound` → 未绑定等）；把原先的「可再委派」改为「委派工具」（`:438`），显示 snapshot 状态并注明真实委派仍需校验深度、并发与配额。没有快照或条目时显示 `未提供`，不再由 sandbox 推断“是/否”。
- 新 `desktop/src/app/pages/agent-command-center/AgentInspector.test.tsx`（4 例）：(1) `standard/MEDIUM` + snapshot 的 `delegate_to_agent unavailable/not_bound` 必须显示 `MEDIUM`、`快照不可用未绑定` 且没有旧「可再委派」；(2) legacy `restricted/CRITICAL` 无快照显示 `MEDIUM` + 收紧提示、委派 `未提供`；(3) `read_only → LOW`、restricted clamp、HIGH 保持不变和空值；(4) snapshot reasons 映射，且 available 也只写“仍需校验深度与配额”。

**真实 Chrome 证据**（1440×900、light、真实登录；脚本 `build/desktop/qa/desktop-2.0/p2/check-command-center-inspector-policy.cjs` 的 before/after）：

| 检查项 | 修前 | 修后 |
|---|---|---|
| `1abf4b7a…`（standard / 记录 MEDIUM / 带 snapshot）风险天花板 | `CRITICAL` | **`MEDIUM`** |
| 同上「委派工具」 | 旧“可再委派：是” | **快照不可用 · 未绑定** |
| `fe75ca7a…`（restricted / 记录 CRITICAL / 无 snapshot）风险天花板 | `MEDIUM`（猜对但无来源） | **MEDIUM，注明由 restricted 沙箱收紧（记录 CRITICAL）** |
| 同上委派状态 | 旧“可再委派：否（工具不可见）” | **未提供** |
| before checks | 4 false / 2 true | — |
| after checks | — | **6/6 true**，console/page errors 均为 [] |

证据：`command-center-inspector-policy-{before,after}.json/.log`、`command-center-inspector-policy-{before,after}-1440x900.png`、`command-center-inspector-policy-legacy-after-1440x900.png`。自动化：`npx vitest run src/app/pages/agent-command-center/AgentInspector.test.tsx` → **4 passed**（`vitest-inspector-policy-targeted.log`）；全量 Vitest **74 files / 501 tests passed，5.10s**（`vitest-inspector-policy.log`）；typecheck RC0（`typecheck-inspector-policy.log`）；build RC0 **14.27s**（`desktop-build-inspector-policy.log`，仅既有大 chunk warning）。

**边界**：生效上限是前端按当前 runtime 两条明确规则镜像出来的展示结论，后端仍没有返回名为 effective_policy 的字段；如果 runtime 以后增加别的收紧规则，这里需要同步。能力快照是运行启动时的历史状态，并非委派成功的承诺，真实调用仍会校验深度/并发/额度。此轮只修 Inspector 的上下文页签显示，没有运行任何写操作、没有改权限或审批、也没有把 Inspector 其他字段补齐。

## 11. 第八轮：Inspector 的执行页签用真实节点列出直接子运行

第七轮之后继续读 Inspector，发现「执行」页签的「委派子运行」仍不是来自运行树：`teamTask ? "1 个任务绑定" : node.delegation_depth === 0 ? "根运行" : "—"`。它既有二义性，也会在**有子节点的根运行**上显示错误答案：真实 Chrome 打开旧 TeamRun 根 `d424c017-0fcd-4c7d-88f1-4a017dac0a05`（`Browser QA Fix Loop · Team Run #b97ca877`）的「执行」页签时，该字段显示「根运行」，而 `/api/runs/{id}/tree` 实际返回 **2 个直接子节点**：`dcab7779…` Workspace Coder、`a92a4014…` Browser QA，二者的 `parent_run_id` 都等于 d424。`teamTask` 仅是按 `child_run_id` 找到的 Team 任务绑定，不能代表子运行集合；子节点的 `delegation_depth` 也不能说明它是否有孩子。

修正（只读展示与本地选中，不改后端/权限/路由）：

- `desktop/src/app/pages/agent-command-center/AgentInspector.tsx` 的 `Props` 新增 `runs: AgentNode[]` 与 `onSelectRun(runId)`。组件用 `useMemo` 从 `runs.filter(run => run.parent_run_id === node.run_id)` 计算 `childRuns`，按 `child_sequence`、`created_at` 排序，与画布布局顺序一致。
- 执行页签的「委派子运行」现在显示 `<N> 个直接子运行`；每个直接子运行是显示 `Agent 名 · 运行短 ID` 的 `linklike` 按钮，hover title / aria-label 带完整或可读的 ID，点击调用 `onSelectRun(child.run_id)` 在指挥中心内选中该子节点。`0 个直接子运行` 是叶子时的确定答案；不再根据 `delegation_depth` 或 `teamTask` 猜。`teamTask` 仍保留给 Worktree 等已有数据来源。
- `desktop/src/app/pages/AgentCommandCenterPage.tsx:840-853` 把已加载的 `runs` 与 `setSelectedRunId` 传给 Inspector；直接子运行还能沿当前树继续选择。
- `desktop/src/herdr-19-ipx-refresh.css` 增加 `.acc-child-links`（换行、间距）和 `linklike` 的 focus-visible 样式；复用既有品牌 token，不引入新颜色。
- `AgentInspector.test.tsx` 由 4 例增到 6 例：根节点有两个直接子节点时显示 2 个、按钮按 `child_sequence` 排序、点击调用 `onSelectRun`，叶子显示 0 个且没有按钮。页面级测试 9 例仍通过。

**真实 Chrome 证据**（1440×900、light，脚本 `build/desktop/qa/desktop-2.0/p2/check-command-center-inspector-children.cjs` 的 before/after；fixture 为上述 d424 三节点 tree）：

| 检查项 | 修前 | 修后 |
|---|---|---|
| d424 根「委派子运行」 | `根运行` | **`2 个直接子运行`** |
| 直接子运行入口 | 0 个按钮 | **2 个**：`Workspace Coder · dcab7779`、`Browser QA · a92a4014`（title 含完整 id） |
| 点击最后一个子运行 | — | Inspector sub 变为 `运行 a92a4014 · 层级 1`；选中仍然在指挥中心内 |
| 该叶子「委派子运行」 | — | **`0 个直接子运行`**，没有子运行按钮 |
| browser checks | 6 false / 2 true（8 项，仅无 error 为 true） | **8/8 true**；console errors、page errors 均为 `[]` |

证据：`command-center-inspector-children-{before,after}.json`、对应 `.log` 与 `...-{before,after}-1440x900.png`（after 可见根节点列出两个可点直接子运行，before 显示「根运行」）。自动化：`npx vitest run src/app/pages/agent-command-center/AgentInspector.test.tsx src/app/pages/AgentCommandCenterPage.test.tsx` → **15 passed**（`vitest-inspector-children-targeted.log`）；全量 Vitest **74 files / 503 tests passed，5.08s**（`vitest-inspector-children.log`）；typecheck RC0（`typecheck-inspector-children.log`）；build RC0 **13.54s**（`desktop-build-inspector-children.log`，仅既有大 chunk warning）。

边界：`childRuns` 仅列当前已加载运行树里的**直接**子运行，不承诺递归后代数量；点击后复用现有选中状态，不改变路由，也不启动/取消任何运行。空值文案「0 个直接子运行」只表示返回的 tree 中没有以该节点为 `parent_run_id` 的节点，不对历史缺失数据作推断。

## 12. 第九轮：历史事件行不再把快照显示成当前运行状态

第八轮之后，真实 Chrome 打开 `d424c017-0fcd-4c7d-88f1-4a017dac0a05`（Team Run `b97ca877…`，3 个节点全部 `completed`）的时间线时，context bar 显示 `已结束`、`运行中 0`、`完成 3`，但下方 65 条 `.trace-row` 每一条都带一个状态 chip；修前共 **65 个 chip**，出现 `运行中`、`已成功`、`等待审批` 三种历史状态，前 8 条（`route.hinted`、`开始执行`、`步骤开始` 等）全部显示「运行中」。

证据链：

- 同一 tree 的三个 run 终态均为 `completed`，`/api/runs/{id}/tree` 无异常；但 Playwright 拦截 SSE 响应读到，根 `d424…` 的 `GET /api/runs/d424…/events?after=0` 仅返回 `retry: 3000`（13 字节、无 event），两个已完成的子运行 `dcab7779…`（21,911 字节、29 event）和 `a92a4014…`（28,359 字节、36 event）各自返回了完整历史事件。
- 每条事件的 `payload.status` 是**事件发生时的快照**（例如 `execution.route.hinted` 的 `{"run_id":"a92a4014…","status":"running"}`；整个响应里还有 `succeeded`、`waiting_approval`）。`desktop/src/app/pages/agent-command-center/api.ts:101` 把它原样放进 `TimelineEntry.status`，`ExecutionTimeline.tsx:299` 再传给共享 `TraceFeed`，后者（`desktop/src/app/ui/TraceFeed.tsx:130-136, 148-157`）以 `statusMeta` 渲染 chip 并用 `running` 上蓝色数字。浏览器在加载后 65 行全部存在，说明这是历史快照被展示成“当前状态”，不是截图时机或 SSE 丢数据。
- 与此同时 `GET /api/runs/d424…/events?format=json&after=0&limit=200` 返回 `events: []`、`status:"succeeded"`、`terminal:true`；页面实际由 SSE 拿到子运行的事件。根运行没有自身事件，子运行事件通过各自泳道归属；这部分的数据来源未改。

**修正**（只改指挥中心时间线的展示，不改事件存储、SSE 协议、状态机、权限或运行控制）：

- `desktop/src/app/pages/agent-command-center/ExecutionTimeline.tsx:294-301` 不再把 `entry.status` 传给 `TraceFeed` 的每行 `status`；保留 `entry.duration_ms / type / detail / lane` 等真实字段。当前运行状态继续由上方以 `runs[].status` 驱动的泳道条、画布节点、Inspector 顶栏和 Run Context 展示；事件行不再重复显示一个过期快照。错误的 `filter === "errors"` / marker 判断仍使用原始 `entry.status` 和事件 type，没有被移除。
- 未改共享 `TraceFeed` 组件本身（其它页面可独立决定是否展示事件快照）；`RunDetailPage.tsx:976-997` 目前仍把 `payload.status` 传给 TraceFeed，留给后续统一。本轮只关掉 Command Center 的误导性 chip，不改变事件流的去重、排序或 SSE 重连行为。
- `desktop/src/app/pages/AgentCommandCenterPage.test.tsx` 新增「事件行不把事件发生时保存的运行状态当成当前运行状态」：注入 `status:"running"` 的 `execution.step.started` 与 `status:"succeeded"` 的 `execution.run.succeeded` 事件，断言事件流仍有 `.trace-row`，但 `.trace-row .chip` 数量为 0。原有错误筛选测试仍通过。

**真实 Chrome 测量**（1440×900、light，脚本 `build/desktop/qa/desktop-2.0/p2/check-command-center-timeline-status.cjs` 的 before/after，同一 d424 三节点终态数据）：

| 检查项 | 修前 | 修后 |
|---|---|---|
| run 状态 | 3/3 `completed` | 3/3 `completed` |
| context bar | `已结束`、`运行中 0`、`完成 3` | 相同 |
| `.trace-row` 数量 | 65 | **65** |
| 事件行状态 chip | **65**（含 `运行中`、`已成功`、`等待审批`） | **0** |
| 前 8 行 chip | 全部 `运行中` | 无 |
| 浏览器 checks | before 6/6 按 before 契约（期望有 chip） | **6/6 true**：allRunsAreTerminal、timelineHasHistoricalEvents、topStatsShowCompletedCount、staleRunningChipCountMatchesStage、noBrowserConsoleErrors、noBrowserPageErrors |

证据：`check-command-center-timeline-status{,-before,-after}.{json,log}`、`command-center-timeline-status-{before,after}-1440x900.png`（before/after 截图）；脚本运行前将 `ExecutionTimeline.tsx` 恢复到 HEAD 仅用于 before 取样，随后还原修复并确认 `git status` 仍有本切片的两处源码修改。自动化：`npx vitest run src/app/pages/AgentCommandCenterPage.test.tsx` → **1 file / 10 tests passed**（`vitest-timeline-status-targeted.log`）；全量 Vitest **74 files / 504 tests passed，4.91s**（`vitest-timeline-status.log`）；typecheck RC0（`typecheck-timeline-status.log`）；build RC0 **13.52s**（`desktop-build-timeline-status.log`，仅既有大 chunk warning）。

**边界**：此轮只是不让 Command Center 把历史 `payload.status` 快照呈现在事件行；事件本身的持久化状态语义未修，`RunDetailPage` 的同类 TraceFeed 使用未改，时间线的回放/补拉 JSON 为空的现象仍在（真实事件来路是 SSE 子运行流）。未改后端、状态机、权限或 Run 控制。

## 13. 第十轮：任务详情的事件行也移除历史状态快照

第九轮在 Command Center 修掉的同一模式还存在于 `RunDetailPage` 的「执行事件」。真实 Chrome 打开已完成的子运行 `a92a4014-53ef-411f-b8a2-49e054778201`（`GET /api/agent/runs/{id}` 返回 `status:"completed"`，6 个步骤全部完成），`GET /api/runs/{id}/events?format=json&after=0&limit=200` 返回 36 条事件（`status:"succeeded"`、`terminal:true`）；事件 payload 的 status 分布为 `running` 27、`waiting_approval` 2、`succeeded` 7。修复前「执行事件」的 36 条 `.trace-row` 有 **36 个 chip**（`运行中`、`等待审批`、`已成功`），与页面顶栏「已完成」和状态分布「运行状态：已完成」矛盾。原因是 `RunDetailPage.tsx:993` 把 `typeof payload.status === "string" ? payload.status : null` 原样放进了 `TraceFeed`。

**修正**（纯前端事件行展示，不改后端、SSE、状态机、权限或运行控制）：

- 新增 `desktop/src/app/pages/runDetailTrace.ts`，导出 `runDetailTraceEntry(event: RunEventItem): TraceEntry`。这个纯映射保留 `id`（event_id-version）、`sequence`、`timestamp`、`type`、`detail`（tool / step_id / error）与真实 `durationMs`（`latency_ms`），但**不返回 `status`**；事件 payload 的 status 是事件发生时的快照，`TraceFeed` 不再为它渲染当前状态 chip。
- `desktop/src/app/pages/RunDetailPage.tsx` 用 `events.slice(-200).map(runDetailTraceEntry)` 取代内联映射；页面顶栏、状态分布、工具调用与步骤记录仍是当前运行状态的来源。
- 新增 `desktop/src/app/pages/runDetailTrace.test.ts` 两个测试：历史 `payload.status:"running"` 不会变成 `entry.status`；`search_docs · 步骤 step-1 · error…` 的 detail 与 `latency_ms:0` 等数据保留。`RunDetailPage` 所在页面用它构造 TraceFeed 的行。
- 至此当前的四处 `TraceFeed` 调用点（Command Center、任务详情、Agent Timeline、Change Review）都不再把事件 payload.status 显示为行状态。共享 `TraceFeed` 的可选 `status` prop 保留给未来其它语义使用者；本次没有改它，也没有改事件存储/回放去重。

**真实 Chrome 测量**（1440×900、light；脚本 `build/desktop/qa/desktop-2.0/p2/check-run-detail-timeline-status.cjs`，before/after 同一数据）：

| 检查项 | 修前 | 修后 |
|---|---|---|
| 详情 API `status` | `completed` | `completed` |
| 页面事件数 / 行数 | 36 / 36 | 36 / **36** |
| `.trace-row .chip` | **36**（运行中/等待审批/已成功） | **0** |
| 历史 payload status | running 27 / waiting_approval 2 / succeeded 7 | 相同 |
| 浏览器 checks | 6/6（before 契约） | **6/6 true**：detailIsCompleted、historicalEventsAreLoaded、historicalSnapshotHadNonTerminalStatus、staleStatusChipCountMatchesStage、noBrowserConsoleErrors、noBrowserPageErrors |

证据：`check-run-detail-timeline-status{.cjs, -before.log, -after.log}`、`run-detail-timeline-status-{before,after}.json`、`run-detail-timeline-status-{before,after}-1440x900.png`、更清晰的 `run-detail-timeline-panel-{before,after}.png`（元素截图显示修前每行右侧 chip；修后 36 行仍在、无 chip）。

**自动化**：`npx vitest run src/app/pages/runDetailTrace.test.ts src/app/pages/AgentCommandCenterPage.test.tsx` → **2 files / 12 tests passed**（新 helper 2 个 + 原 Command Center 10 个；`vitest-run-detail-status-targeted.log`）；全量 Vitest **75 files / 506 tests passed，4.96s**（`vitest-run-detail-status.log`）；typecheck RC0（`typecheck-run-detail-status.log`）；build RC0 **12.95s**（`desktop-build-run-detail-status.log`，仅既有大 chunk warning）。

**边界**：这次只清除 RunDetail 事件行的历史快照 chip，未修改共享 `TraceFeed`、RunDetail 其它布局/横向排版、路径或 SSE。事件真实取数仍是 RunDetail 的既有 SSE 与恢复流程；状态分布、顶栏、步骤耗时和其它数据覆盖未在本轮重做。

## 14. 第十一轮：任务详情中的子运行展示所属的完整 TeamRun 血缘

第十轮之后遗留的同一条详情页仍有一个信息错误：真实 Chrome 打开已完成的子运行 `a92a4014-53ef-411f-b8a2-49e054778201`，页头是「已完成」，但右侧「运行血缘」只有「1 个运行」，并写「该运行没有父/子运行记录。」——同一个子运行在 Agent Command Center 的画布里属于 `d424c017-0fcd-4c7d-88f1-4a017dac0a05` 的 3 节点 TeamRun（根 Browser QA、Workspace Coder `dcab7779…`、Browser QA `a92a4014…`）。

根因是 `GET /api/runs/{id}/tree` 的语义：它把传入 id 当子树的根，所以用 child id 请求只返回该 child（`count:1`，顶层 `root_run_id` 就是 child id），但该节点行自己的 `root_run_id` 是 `d424…`、`parent_run_id` 也是 `d424…`；用真正的根 id 请求才会返回 `count:3`。Command Center 的深链接入口已经会沿节点 `root_run_id` 升级，但 `RunDetailPage` 的「运行血缘」只请求了一次，于是把「子树根不是自己」误读成「没有父/子记录」。

改动：

- `desktop/src/app/pages/agent-command-center/api.ts` 新增 `fetchRunLineageTree(runId, options?)`：先调 `fetchRunTree(runId)`；在当前 `runs` 中找到 `run_id === runId` 的节点，若 `node.root_run_id` 存在、不是自己且树里还没有这个根节点，再 `fetchRunTree(rootId)` 返回整棵树；根运行和缺少 `root_run_id` 的旧记录保持只请求一次。不新增或改变后端端点/字段/权限。
- `desktop/src/app/pages/RunDetailPage.tsx` 的只读血缘 effect 改用 `fetchRunLineageTree(runId).then(tree => setLineage(tree.runs))`；失败仍按原来的 `null` 处理（显示「不可用」），不打断详情页。
- `desktop/src/app/pages/agent-command-center/api.test.ts` 新增两条回归：child 树只有一行且 `root_run_id=root` 时依次请求 `/runs/child/tree`、`/runs/root/tree` 并返回 2 节点；root 和没有 root_run_id 的 legacy 只发一次请求。目标 API 测试 **9 passed**；全量 **75 test files / 508 tests passed，4.95s**；typecheck RC0；build RC0 **12.98s**（既有大 chunk warning）。

真实 1440×900 Chrome（`check-run-detail-lineage.cjs`，灯色主题）：

| 阶段 | 「运行血缘」计数 | 列表 | 请求的 tree |
|---|---|---|---|
| before（HEAD 前代码） | 1 个运行 | 0 行，文案「该运行没有父/子运行记录。」 | `/runs/a92a…/tree` ×2（开发模式 effect 两次） |
| after | **3 个运行** | **3 行**：`d424c017` → `dcab7779` → `a92a4014`（选中子运行） | `/runs/a92a…/tree`、`/runs/d424…/tree`（各 ×2） |

9 项检查均通过（completed 详情、child tree 只含自己并指向 root、root tree 含 3 个 run、before 空、after 3 行且当前 child 选中、console/page errors 空）。证据：`run-detail-lineage-{before,after}.json`、`run-detail-lineage-panel-{before,after}.png`、`run-detail-lineage-{before,after}-1440x900.png`、`check-run-detail-lineage{.cjs,-before.log,-after.log}`、`vitest-run-lineage*.log`。

## 15. 第十二轮：RunDetail 的 nowrap 血缘文本不再撑宽单列网格

第十一轮之后在真实 1440×900 页面复核 `a92a4014…` 时发现：右列的「运行血缘」「输入」等面板虽然绘制出来，右边界却到 x=1816，超出 1440 视口 376px；`.view[data-panel="task-detail"]` 宽 1132 但 `scrollWidth` 1508，`.detail-grid` 1046/1465，右 `.detail-col` 宽 421 但 `scrollWidth` 840。document 宽仍是 1440，溢出发生在 `.view` 的横向滚动里。1280/1024/768 三档同样：右列面板仍按 840px 渲染，父列只有 360/683/476px。

根因是 `.detail-col` 的 `display:grid` 没有写 `grid-template-columns`，隐式 auto 轨道按 min-content 取宽；而该列中复用 Command Center 运行行的 `.acc-run-question`（`enterprise.css:2416`）设为 `white-space:nowrap; overflow:hidden; text-overflow:ellipsis`，它的 min-content 就是整条题目 840px。于是网格轨道突破列容器，并不是新的数据错误。

改动：

- `desktop/src/style-05-tasks-knowledge.css:173-178` 给 `.detail-col` 增加 `grid-template-columns: minmax(0, 1fr);`，让唯一一列轨道以可用宽度为上限收缩，原有省略号规则才会按列宽生效。未改 DOM、TS、RunDetail 数据请求、权限或后端。`.detail-col` 同时被 PluginDetailPage 使用，新增约束只把原来会溢出父列的隐式轨道限制到列内。
- `desktop/src/app/style-guard.test.ts` 增加一项样式护栏：读取 `.detail-col` 规则块，断言 `grid-template-columns: minmax(0, 1fr)` 存在，防止隐式 auto 轨道回归。

真实 Chrome（`check-run-detail-layout.cjs before|after`，1440/1280/1024/768 × 900，light）：

| viewport | `.view` scrollWidth/clientWidth before → after | 右列内容 scrollWidth/clientWidth before → after | 右列 panel right before → after |
|---|---|---|---|
| 1440 | 1508/1132 → **1132/1132** | 840/421 → **421/421** | 1816 → **1397** |
| 1280 | 1414/972 → **972/972** | 840/360 → **360/360** | 1722 → **1242** |
| 1024 | 871/744 → **744/744** | 840/683 → **683/683** | 1151 → **993** |
| 768 | 856/508 → **508/508** | 840/476 → **476/476** | 1116 → **752** |

after 四档无横向溢出；1440 与 1280 的 lineage question 仍在（297/522、236/522），通过现有 ellipsis 截断，1024/768 单列下题目 559/559、352/522 正常。浏览器 8/8 checks true（lineageRowsAreThree、rightColumnPanelsFitAt1440、rightColumnPanelsFitAt1280、detailViewHasNoHorizontalOverflow、detailGridHasNoHorizontalOverflow、verticalContentStillRendered、noBrowserConsoleErrors、noBrowserPageErrors），console/page errors 空。before checks 里 4 项溢出检查 false，可对照 JSON。

**自动化**：目标 style guard `npx vitest run src/app/style-guard.test.ts` → 16 tests passed（`vitest-run-detail-layout-targeted.log`）；全量 Vitest **75 files / 509 tests passed，5.02s**（`vitest-run-detail-layout.log`）；typecheck RC0（`typecheck-run-detail-layout.log`）；build RC0 **14.10s**（`desktop-build-run-detail-layout.log`，仅既有大 chunk warning）。证据：`check-run-detail-layout.cjs`、`run-detail-layout-{before,after}.json`、`check-run-detail-layout-{before,after}.log`、`run-detail-layout-{before,after}-{1440,1280,1024,768}x900.png`。

**边界**：本轮只改 `.detail-col` 单列网格轨道与 guard；未改整体 `.detail-grid` 两列/单列断点、字号、字重或文本内容，未改 API/SSE/权限；未对 PluginDetailPage 做逐页截图验收，只能确认其复用的 `.detail-col` 规则被同一 track 约束。RunDetail 两处 detail-col 都受益。

## 16. 第十三轮：TeamRun 的 partial 状态按运行语义显示

真实 TeamRun `30071cf1-8da7-4c10-96ae-100582653d1d` 的 supervisor `58f26acc-f585-479a-9b05-dbfbd3cd3a3b` 在 `/api/agent/runs/{id}` 返回 `status: "partial"`，但 `/api/runs/{id}/tree` 的 3 个节点里 root 是 `partial`、两个子运行（`3dbf40fe…`、`7e8b1482…`）都是 `completed`；Team board 的两个任务分别是 `SUCCEEDED` 与 `FAILED`。修前 Command Center 把这个 TeamRun 的根标成账本词汇「存在缺口」，header 统计为「运行中 0 / 完成 2 / 失败 0」（同时 Agents 为 3），画布根节点甚至显示英文 raw `partial`；Task Navigator 与 Inspector 也沿用「存在缺口」。`statusMeta` 的 `partial: 存在缺口` 属于账本完整性/预算语义，不能直接改它的全局含义。

| 位置 | 修前 | 修后 |
|---|---|---|
| context bar 根状态 | 存在缺口 | **部分完成** |
| context bar 摘要 | 运行中 0、完成 2、失败 0 | 运行中 0、完成 2、**部分完成 1**、失败 0 |
| 画布根节点（可见 chip 与 aria-label） | `partial` | **部分完成** |
| Task Navigator 与 Inspector 状态 chip | 存在缺口 | **部分完成** |

改动：

- `desktop/src/ui.ts` 新增 `runStatusMeta(status)`：本页运行语义下 `partial → 部分完成`、`partially_succeeded → 部分成功`、`blocked → 已阻塞`、`replayed → 已复用`，其它状态回退既有 `statusMeta`；原 `statusMeta("partial")` 的账本标签保持不变。
- `desktop/src/app/pages/agent-command-center/types.ts` 的 `AgentRunState` 增加 `"partial"`；`AgentTreeCanvas.tsx` 的 `shortStatus` 增加 `partial: "部分完成"`；`AgentInspector.tsx`、`RunTree.tsx` 与 `AgentCommandCenterPage.tsx` 的根/Navigator/子运行状态都改用 `runStatusMeta`。页面另计 `partialCount`（`partial` / `partially_succeeded` / `partially_completed`），只在大于 0 时于「完成」和「失败」之间显示 `<span className="chip warn">部分完成 N</span>`；其它统计口径不变。
- 新增 `desktop/src/run-status.test.ts` 3 例（含「全局 `statusMeta('partial')` 仍为存在缺口、`runStatusMeta('partial')` 为部分完成」的回归断言），`AgentCommandCenterPage.test.tsx` 新增 partial TeamRun 场景，验证 state chip、`部分完成 1`、画布 aria-label 以及不再出现 raw `partial`/存在缺口。

真实 Chrome（`check-command-center-partial-status.cjs before|after`，1440/1280/1024/768 × 900，light，深链 supervisor id）：修前 root chip `存在缺口`、statChips `['已结束','运行中 0','完成 2','失败 0']`、canvasStates `['partial','已完成','已完成']`、navChip 与 inspectorChip 均为 `存在缺口`；修后分别为 `部分完成`、`['已结束','运行中 0','完成 2','部分完成 1','失败 0']`、`['部分完成','已完成','已完成']`、`部分完成`。after 11/11 checks true；四档 `actionLines=1`、`statsClipped=false`、`horizontalOverflow=false`（contextbar 高 60/60/136/136px），`consoleErrors`/`pageErrors` 都为空。

**自动化**：目标 Vitest 5 files / 26 tests passed，1.73s（`vitest-partial-status-targeted.log`）；全量 Vitest **76 files / 513 tests passed，5.20s**（`vitest-partial-status.log`）；typecheck RC0（`typecheck-partial-status.log`）；build RC0 **13.88s**（`desktop-build-partial-status.log`，仅既有大 chunk warning）。证据：`check-command-center-partial-status.cjs`、`command-center-partial-status-{before,after}.json`、`check-command-center-partial-status-{before,after}.log`、`command-center-partial-status-{before,after}-1440x900.png`。

**边界**：本轮只改 Command Center 及共享的纯展示 helper，未改全局账本 `statusMeta('partial')`、Team 聚合、SSE/API、权限或运行控制。`RunDetailPage` 等其它页面仍用通用 `statusMeta` 显示 partial（会显示账本词汇「存在缺口」），未在本轮迁移；未改 TeamRun 的 `partial` 判定或把 partial 强行算作 failed。

## 17. 第十四轮：RunDetail 的 partial 运行状态也使用运行语义

真实 TeamRun `30071cf1-8da7-4c10-96ae-100582653d1d` 的 supervisor `58f26acc-f585-479a-9b05-dbfbd3cd3a3b` 的 `/api/agent/runs/{id}` 返回 `status: "partial"`，tree 3 节点为 root partial + 两个 completed 子运行。上一轮已把 Command Center 的画布/Tree/Inspector 迁到 `runStatusMeta`，但 RunDetail 自身仍用通用 `statusMeta`：真实 1440×900 页面的页头状态 chip、基本信息 `.more` 与「状态分布」的运行状态 chip 都显示账本词「存在缺口」，与右侧已显示「部分完成」的运行血缘并列。

改动：

- `desktop/src/app/pages/RunDetailPage.tsx` 引入 `runStatusMeta`，新增导出的 `RunStatusChip` 给顶层运行状态使用（页头 chip 与「状态分布」的运行状态），并把基本信息用的 `meta` 改为 `runStatusMeta(detail.status)`。步骤列表仍使用原 `StatusChip`/`statusMeta`，未改变步骤状态的语义或控制逻辑。
- 新增 `desktop/src/app/pages/RunDetailStatus.test.tsx` 2 例：`partial` 必须渲染「部分完成」和 `warn`、不能渲染「存在缺口」；`succeeded` 仍显示「已成功」。

真实 Chrome（`check-run-detail-partial-status.cjs before|after`，1440×900 light，打开 `#/app/tasks/58f26acc…`）：修前 `headerChips=['已结束','存在缺口']`、`basicInfoMeta=存在缺口`、`distributionChips=['存在缺口']`、`ledgerGapCount=3`；修后分别为 `['已结束','部分完成']`、`部分完成`、`['部分完成']`、`ledgerGapCount=0`。修后 10/10 checks true（含 fixture 仍为 partial、tree 3 节点、无英文 `partial`、无横向溢出、console/page errors 为空）；修前 4 项 false（上述三个运行状态位置与 `noLedgerGapLabelOnRunDetail`）。`documentElement.scrollWidth=1440` 与视口一致。

**自动化**：目标 `npx vitest run src/app/pages/RunDetailStatus.test.tsx src/app/pages/runDetailTrace.test.ts src/run-status.test.ts` → 3 files / 7 tests passed（`vitest-run-detail-partial-targeted.log`）；全量 Vitest **77 files / 515 tests passed，5.11s**（`vitest-run-detail-partial.log`）；typecheck RC0（`typecheck-run-detail-partial.log`）；build RC0 **12.56s**（`desktop-build-run-detail-partial.log`，仅既有大 chunk warning）。证据：`check-run-detail-partial-status.cjs`、`run-detail-partial-status-{before,after}.json`、`check-run-detail-partial-status-{before,after}.log`、同名前缀的 1440×900 与 distribution 截图。

**边界**：本轮只改 RunDetail 的顶层运行状态显示（页头、基本信息、状态分布）；步骤 chip、其它页面及控制状态判断未动，未改 API/SSE/权限或运行结果聚合。

## 18. 第十五轮：Team 看板与 Agent Timeline 的 partial 运行使用运行语义

`RunStatusChip` 原先只在 `RunDetailPage` 内导出（第十四轮）；同一真实 TeamRun `30071cf1…` 的 supervisor `58f26acc…` 在 Agent Team 与 Agent Timeline 仍显示账本词。1440×900 light 实测修前 Team 选中运行 `.chip` 为「存在缺口」、看板头为 `partial · 0 tokens · $0.0000 · 今天 09:30`，Agent Timeline 页头为「存在缺口」、当前活动为「已结束 · 存在缺口」；同一页 task chips 仍正常为「已成功/失败」，说明应保留通用 task/step/ledger 文案。

改动：

- 新增共享 `desktop/src/app/ui/RunStatusChip.tsx` 并从 `desktop/src/app/ui/index.ts` 导出：只调用 `runStatusMeta(status)` 输出 `label` 和 `chip <tone>`。`RunDetailPage.tsx` 改用它并删除本地同名导出，`RunDetailStatus.test.tsx` 的 import 同步；其顶层运行状态行为不变。
- `desktop/src/app/pages/TeamsPage.tsx` 的运行列表改用 `<RunStatusChip status={run.status} />`，看板头的运行状态改用 `runStatusMeta(board.run.status).label`（不再显示 raw `partial`），非 completed/non-partial 的 Insight 也使用运行语义 label；`TaskCard` 的 task chip 仍用 `statusMeta`。
- `desktop/src/app/pages/AgentTimelinePage.tsx` 的运行头改用 `<RunStatusChip>`，当前活动改为 `已结束 · ${runStatusMeta(detail.status).label}`；pending step、步骤列表与账本条目的 StatusChip 未动。
- 新增 `TeamsPage.test.tsx` 与 `AgentTimelinePage.test.tsx` 各 1 例：用真实结构 mock 验证 partial TeamRun 的运行 rail/看板头以及 Timeline 的页头/当前活动都显示「部分完成」，且 Team 的 task chips 仍是「已成功/失败」。

真实 Chrome（`check-run-status-surfaces.cjs before|after`，1440×900 light）：

- 修前（仅回退五个 tracked 源文件）：Team `selectedRunChip=存在缺口 (chip warn)`、`boardMore=partial · 0 tokens · $0.0000 · 今天 09:30`、30 条运行 rail 中 8 个「存在缺口」、页面正文含「存在缺口」；Timeline 的 `headerChip=存在缺口`、`currentActivity=已结束 · 存在缺口`。
- 修后：Team `selectedRunChip=部分完成 (chip warn)`、`boardMore=部分完成 · 0 tokens · $0.0000 · 今天 09:30`、8 个 rail 均为「部分完成」、正文不含「存在缺口」或 raw `partial`；Timeline 的 `headerChip=部分完成`、`currentActivity=已结束 · 部分完成`。两个页面 documentWidth 都是 1440，无横向溢出，console/page errors 均为空。
- 14 项 checks 修后全 true；修前 7 项 false（Team rail / 看板头 / 看板头无 raw partial / Team 正文 / Timeline header / Timeline 当前活动 / Timeline 正文），fixture、task chips、overflow 与错误检查保持通过；`taskChips=['已成功','失败']` 修前后一致。导航时浏览器取消了 2 个 `/api/health` 与 2 条 `/api/runs/*/events?after=0` 请求（`ERR_ABORTED`），不是 console/page error。

**自动化**：目标 `npx vitest run src/run-status.test.ts src/app/pages/RunDetailStatus.test.tsx src/app/pages/TeamsPage.test.tsx src/app/pages/AgentTimelinePage.test.tsx` → **4 files / 7 tests passed，503ms**；全量 Vitest 第一次遇到 `src/app/auth.recovery.test.tsx` 的 1 例超时性失败（找不到 verified），单独重跑 2/2 通过后再跑全量 → **79 files / 517 tests passed，4.76s**（`vitest-run-status-surfaces-retry.log`）；typecheck RC0（`typecheck-run-status-surfaces.log`）；build RC0 **12.53s**（`desktop-build-run-status-surfaces.log`，既有大 chunk warning）。证据：`check-run-status-surfaces.cjs`、`run-status-surfaces-{before,after}.json`、`check-run-status-surfaces-{before,after}.log`、四张 `run-status-surfaces-{before,after}-{teams,timeline}-1440x900.png` 及上述日志。

**边界**：本轮只把共享 `RunStatusChip` 迁到 Team 看板与 Agent Timeline 的运行显示；task/step/ledger 的通用 `statusMeta` 保持原样，Agent Board 等其它仍显示运行状态的入口当时未迁移（Agent Board 已在第十六轮补上），未改 `runStatusMeta`/全局 `statusMeta`、后端聚合、SSE、权限或运行控制。

## 19. 第十六轮：Agent Board 的 partial 运行放回已结束列并改用运行语义

真实 `/api/agent/runs?limit=50` 返回 50 条：46 completed、2 failed、2 partial（`58f26acc…`、`2fede021…`，均 Browser QA）。`AgentBoardPage.tsx` 的 `DONE_STATUSES` 只含 completed/succeeded/failed/cancelled/canceled，`partial` 不属于 Needs You / Working / Done 任一组，因此从运行接口拿到的 partial 运行会被看板静默丢掉。同时本地 `StatusChip` 仍用 `statusMeta`，即使展示也会写「存在缺口」；`activityText` 的运行状态兜底和 Agent 目录的 `last_run_status` 也有同一通用映射。两条 partial 按 updated_at 排在第 33/37，正常 Done 的 20 条窗口当前看不到，因此浏览器验收使用**实时 API 返回的受控四行子集**：2 条 recent completed + 2 条 partial（四条都是接口原对象），并把 Browser QA 目录的 last-run 字段设为同一 partial fixture；其他接口保持原样。该受控响应在脚本检查与证据 JSON 中均有记录，不是完整 50 行页面。

改动：
- `AgentBoardPage.tsx`：`DONE_STATUSES` 增加 `partial`，已结束统计与 Done 列包含 partial；移除本地 `StatusChip`，运行卡与选中 Agent 的最近运行列表改用共享 `RunStatusChip`；`activityText` 的运行状态兜底与 Agent 目录 `last_run_status` 改用 `runStatusMeta`。`agentStatusLabel` 的目录状态、审批风险与 `latest.status` 的工具状态继续用原映射。
- `AgentBoardPage.test.tsx` 增加 1 例（共 4 例）：partial 与 completed 同时入列，已结束为 2，运行卡/目录/最近运行都显示「部分完成」，页面没有「存在缺口」。

真实 Chrome（`check-agent-board-partial-status.cjs before|after`，1440×900 light）：修前 `已结束 2`（只有两条 completed）、partial 卡不存在、目录显示「存在缺口」、Browser QA 最近运行两条都是「存在缺口」；修后 `已结束 4`、Done 列出现两张 partial 卡（chip 与 activity 都是「部分完成」）、目录「部分完成 · 今天 09:31」、最近运行两条「部分完成」、正文没有「存在缺口」。12 项 checks 修后全部 true、修前 6 项 false；无横向溢出、console/page errors 为空。证据 `agent-board-partial-{before,after}.json`、对应 log，以及 `agent-board-partial-{before,after}-{1440x900,board,runs-1440x900}.png`。

**自动化**：目标 `npx vitest run src/app/pages/AgentBoardPage.test.tsx` → 1 file / 4 tests passed；全量 **79 files / 518 tests passed，5.09s**；typecheck RC0；build RC0 **12.58s**（既有大 chunk warning）。日志 `vitest-agent-board-partial-targeted.log`、`vitest-agent-board-partial.log`、`typecheck-agent-board-partial.log`、`desktop-build-agent-board-partial.log`。

**边界**：本轮只处理 Agent Board 的 partial 分类与运行结果展示；不改其他运行状态入口、Agent 目录状态语义、task 或工具状态，也不改后端、API、SSE 或权限。浏览器 after 使用裁剪后的真实运行响应（partial 排位 33/37，不在正常 Done top20 窗口内），不能替代完整 50 行页面的验收。

## 20. 第十七轮：恢复上次工作的卡片按运行语义显示 partial TeamRun

真实 partial TeamRun `30071cf1…` 的 `/api/team-runs/{id}/board` 返回 `run.status = "partial"`。把一条由该真实 run 的 `id`、`project_id`、`status` 构造的恢复索引写入 localStorage 后打开「恢复上次工作」：卡片元信息在修前显示「运行状态 · 存在缺口」，属于账本语义。`RecoveryResume.tsx` 的 `stateLabel` 仍用 `statusMeta(String(data.board.run.status ?? "").toLowerCase()).label`；此前已建立的 `runStatusMeta` 未用于这个入口。

改动：
- `RecoveryResume.tsx`：导入 `runStatusMeta` 并用它计算 `stateLabel`。其余不使用 `statusMeta`。`recoveryPhase` 未改：partial 仍是 `needs-decision`，卡片仍要求人工决定，仍显示「需要决定：上次操作可能已经执行」及「暂不恢复 / 查看结果，必要时转人工处理」，不会自动重试。
- `RecoveryResume.test.tsx` 新增「partial TeamRun 在恢复卡片中使用运行结果文案，并继续要求人工决定」：mock `board("partial")` 与既有 deliveries/project，断言「运行状态 · 部分完成」「需要决定：上次操作可能已经执行」，且没有「存在缺口」。

真实 Chrome（`check-recovery-resume-partial.cjs before|after`，1440×900 light）：数据来自实时 `/api/team-runs?limit=30` 中的 8 条 partial 与 `/team-runs/30071cf1…/board`（2 个任务）；只在浏览器 localStorage 写入一条恢复索引（run 真实、status 为 partial），board/deliveries/project/agent 等响应未改；首屏 25 个 API 请求均为 GET，console/page errors 为空，documentWidth=1440。修前 `runState`「运行状态 · 存在缺口」、`dialogHasLedgerGapLabel=true`；修后「运行状态 · 部分完成」，`dialogHasPartialLabel=true`、`dialogHasLedgerGapLabel=false`。两次 `state` 都是「需要决定：上次操作可能已经执行」，按钮仍是「暂不恢复」「查看结果，必要时转人工处理」，facts 的三行（最后完成步骤、待处理动作、运行编号）不变。对话框 520×402 的 before/after 截图已检查；10 项 checks 修后全 true，修前仅两个文案 checks false；2 次 `/api/health` 的 ERR_ABORTED 属导航中断，无 console/page error。

**自动化**：`npx vitest run src/app/RecoveryResume.test.tsx` → 1 file / **11 tests passed**；全量 **79 files / 519 tests passed，5.00s**；typecheck RC0；build RC0 **12.45s**（既有大 chunk warning）。日志 `vitest-recovery-partial-targeted.log`、`vitest-recovery-partial.log`、`typecheck-recovery-partial.log`、`desktop-build-recovery-partial.log`。证据 `check-recovery-resume-partial.cjs`、`recovery-resume-partial-{before,after}.json`、对应 log 与 `-{1440x900,dialog}.png`。

**边界**：本轮只把「恢复上次工作」的运行状态文本迁到 `runStatusMeta`；不改 `recoveryPhase`、存储索引结构、按钮行为、服务端/API/权限；部分完成仍不会自动通过。浏览器只测 1440×900 light；其他入口继续按各自语义词保留。

## 21. 第十八轮：任务中心把 partial 运行计入摘要、显示为部分完成并支持筛选

真实 `/api/agent/runs?limit=100` 当前返回 100 条：75 completed、17 failed、8 partial。任务中心首屏统计只看 running、queued、completed、failed，8 条 partial 完全不计入；运行表的状态列仍用通用 `statusMeta`，翻到第 2 页时两条 partial 行的状态显示「存在缺口」；`FILTERS` 没有「部分完成」，这 8 条也没有可选的筛选入口。partial 分页位置为第 36、40、55、59、63、67、71、74 条，前 20 条不含 partial，所以真实页面证据需要翻到第 2 页。

改动：

- `desktop/src/app/pages/TasksPage.tsx`：`FILTERS` 在「已完成」和「失败」之间加入 `{ key: "partial", label: "部分完成" }`；删除本地 `StatusChip`，运行表、运行任务树和子任务状态统一用共享 `RunStatusChip`（来自 `../ui`，`succeeded`/`failed` 等已有 task 文案不变）。摘要增加 `partial` 计数，并在「已完成」与「失败」之间新增「部分完成」cell；摘要容器加 `task-stat-row` 类。
- `desktop/src/style-05-tasks-knowledge.css`：新增 `.task-stat-row` 为五列 `minmax(0,1fr)`，其他页面的 `.stat-row` 仍四列。≤900px 时它回到两列，偶数 cell 去右边框、第三格起加顶边框，最后一个「部分完成」cell 跨两列；1440/1024/768 下 `statRowScrollWidth == statRowClientWidth`，documentWidth 等于视口宽。
- `desktop/src/app/pages/TasksPage.test.tsx` 新增「partial 任务显示为部分完成，计入统计并可按该状态筛选」：mock 2 条任务（1 partial + 1 completed），断言摘要出现「部分完成 1」、运行表 chip 是「部分完成」且无「存在缺口」，点击「部分完成」tab 只保留 partial 任务。该文件现 3 tests passed。

真实 Chrome（`check-tasks-partial-status.cjs before|after`，1440×900 light，并切 1024/768）：

- 使用实时 `/agent/runs?limit=100` 的 100 条真实运行，不拦截或改写 API 响应；点击任务中心运行表的分页「下一页」记录第 2 页（20 行，含第 36/40 条两条 partial）。
- 修前：摘要为 `运行中 0 / 排队中 0 / 已完成 75 / 失败 17`（partial 整体缺失）；tabs 为 `全部、运行中、排队中、待审批、已完成、失败`；第 2 页 partial 行 chip 为「存在缺口」，页面无「部分完成」。修后：摘要为 `运行中 0 / 排队中 0 / 已完成 75 / 部分完成 8 / 失败 17`；tabs 增加「部分完成」；第 2 页两条 partial 行 chip 变为「部分完成」且无「存在缺口」；点击「部分完成」后共 8 行，8 个 chip 全是「部分完成」、无「存在缺口」。14 项 checks 修后全 true、修前 5 项 false（partial 摘要、筛选 tab、第 2 页运行语义、无账本 gap、筛选视图），其余 fixture、已完成/失败保留计数、三档布局、错误检查保持通过；console/page errors 为空，2 次 `/api/health` ERR_ABORTED 是视口切换导致的中止。

**自动化**：`npx vitest run src/app/pages/TasksPage.test.tsx` → 1 file / 3 tests passed；全量 **79 files / 520 tests passed，4.81s**；typecheck RC0；build RC0 **12.71s**（既有大 chunk warning）。日志 `vitest-tasks-partial-targeted.log`、`vitest-tasks-partial.log`、`typecheck-tasks-partial.log`、`desktop-build-tasks-partial.log`。证据 `check-tasks-partial-status.cjs`、`tasks-partial-{before,after}.json`、对应 log，以及 `tasks-partial-{before,after}-{1440x900,1024x900,768x900,page2-1440x900}.png` 和一张 `tasks-partial-after-filtered-1440x900.png`。

**边界**：本轮只处理任务中心的 partial 运行计数、运行语义状态文案、筛选与摘要响应式布局；其他 running/queued/waiting_approval 过滤和统计逻辑、步骤/工具/task 的通用 `statusMeta` 语义不变，不改 API、SSE、权限、运行控制或后端聚合。`TaskControlSnapshot` 的状态展示随共享 `RunStatusChip` 仍兼容现有 succeeded/failed 文案；本轮未单独验证其未知状态。

## 22. 第十九轮：Task Navigator 的 Agent 搜索覆盖委派子运行

真实 `/api/agent/runs?limit=100&roots_only=true&q=Workspace%20Coder` 修前只返回 15 条，全部是根运行的 `agent_name` 为 Workspace Coder；用同一接口列出的 99 个根中，有 **13 个根由 Browser QA 运行、其 tree 含 Workspace Coder 子运行**（root_run_id 指向该根），因此当前搜索漏掉了它们。代表根是 `d424c017-0fcd-4c7d-88f1-4a017dac0a05`（tree 3 节点：Browser QA → Workspace Coder + Browser QA），其他还包括 `e9f72c89…`、`58f26acc…`、`2fede021…` 等。15 个直接命中 + 13 个委派命中组成 28 个真实匹配根。前端即使收到服务端返回的委派命中，`filteredRoots` 还会用 `matchesRun` 做一次本地筛选；该函数只检查根运行的 run_id、根 agent 名和 question，所以会把它再过滤掉。

改动：

- `services/api/routers/agent.py`：`list_agent_runs` 的 q 条件在根运行的 `r.question`、`r.id::text`、根 `a.name` 之外增加 `EXISTS`：在同 tenant/user 的 `agent_runs` 中，找 `c.id<>r.id` 且 `c.root_run_id=r.id OR c.parent_run_id=r.id` 的子运行，并匹配子运行的 question、id::text 或其 `agent_definitions.name`；所有模式仍走同一 `%escaped%` 参数并保持 `ESCAPE '\'` 的字面量搜索。`roots_only`、tenant/user scope、默认排序和 limit 不变；没有新增端点或放宽权限。
- `desktop/src/app/pages/AgentCommandCenterPage.tsx`：删除搜索时用的 `filteredRoots` 本地 `matchesRun` 二次过滤，TEAM RUNS 的计数和列表直接使用 `visibleRoots`（服务端搜索的已排序 top20）；没有搜索时它仍是 `roots`，`filteredChildren` 仍可筛选当前已加载树。
- `tests/test_workbench_api.py`：在同一搜索测试中新增 `Delegated Specialist` Agent 与 root 的子运行，断言按子 Agent 名称、子 question 与子运行 ID 搜索、`roots_only=true` 时只返回 root；不带 roots_only 时名称为 {root, child}，并继续验证通配符转义和 120 字符限制。
- `desktop/src/app/pages/AgentCommandCenterPage.test.tsx`：新增一个页面回归：搜索 URL 的 mock 返回一个 Browser QA 根，其 question 不含搜索词，要求它仍出现在 Task Navigator。它会在旧前端的本地过滤下失败，修后通过。
- 新增 `build/desktop/qa/desktop-2.0/p2/check-command-center-delegated-search.cjs`：真实登录、读取 99 个根逐棵树计算预期委派命中，1440×900 light 打开 Command Center、在搜索框输入 `Workspace Coder`，不修改 API 响应；记录搜索请求、`.acc-run-item` ID/数量、结果数、点击 root 后节点数与清理后的列表。

真实 Chrome（同一 1440×900 视口）：

- 修前：`/api/agent/runs?limit=100&q=Workspace%20Coder&roots_only=true` 返回 15 个直接 Workspace Coder 根；页面 `TEAM RUNS 15`，结果全是 Workspace Coder，不包含 `d424c017` 或其他委派根。
- 修后：同一查询返回 **28 个唯一根**；前端按 updated_at 取 top20 后 `TEAM RUNS 20`，前五项以 Browser QA 根开头（`d424c017`、`e9f72c89`、`58f26acc`、`2fede021`、`182cc8b8`），包含 13 个委派命中。点击 `d424c017` 后选中该根，context subtitle 为 `Browser QA Fix Loop · Team Run #b97ca877`，画布 3 个节点；清空搜索恢复初始 20 个根。
- after 15/15 checks true；在修改源码前采集的 before 有 6 项 false：`serverSearchIncludesDelegatedRoots`、`serverSearchReturnsTheUnion`、`uiShowsDelegatedRoots`、`uiMatchesExpectedTopTwenty`、`uiCountReflectsSearch`、`selectingDelegatedRootLoadsTree`。两阶段 console/page errors 均为空；after `searchBusySeen` 为 true、`aria-busy` 已清除、无搜索错误、无横向溢出。

**自动化**：目标 `npx vitest run src/app/pages/AgentCommandCenterPage.test.tsx src/app/pages/agent-command-center/api.test.ts` → **2 files / 21 tests passed**；`python3 -m pytest -q tests/test_workbench_api.py -k agent_run_search` → **1 passed**。全量 **79 files / 521 tests passed，5.46s**；`python3 -m pytest -q tests/test_workbench_api.py` → **3 passed，13.27s**；typecheck RC0；build RC0 **12.99s**（既有大 chunk warning）。日志 `vitest-delegated-search-targeted.log`、`pytest-delegated-search-targeted.log`、`vitest-delegated-search.log`、`pytest-delegated-search.log`、`typecheck-delegated-search.log`、`desktop-build-delegated-search.log`。证据 `check-command-center-delegated-search.cjs`、`command-center-delegated-search-{before,after}.json`、对应 `.log` 和 `-1440x900.png`、after 还有 `-selected-1440x900.png`。

**边界**：本轮只扩展 `/api/agent/runs` 的既有 q 语义，让根也因同租户同用户的委派子运行名称/问题/ID 被搜到，并去掉 Task Navigator 搜索的本地二次过滤；没有改 roots_only、权限、运行/控制、SSE 或全局 statusMeta。服务端仍最多取 100 个匹配根，界面仍按 updated_at 取 20 条，无分页/相关度排序；子运行匹配覆盖 `root_run_id` 指向根或直接 `parent_run_id` 的委派节点，不包含早已没有这些 lineage 字段的更老孤儿记录。实时数量和 top20 会随新的运行而变化，本轮按采集时的 99 个根 / 15 直接 + 13 委派 / 28 合并记录。

## 23. 第二十轮：Team 看板轮询刷新不再重置回放位置与任务筛选

运行中的 Team 看板会通过 `TeamsPage.tsx` 的 `boardPoll` effect 每 2500ms 请求一次 `/team-runs/{id}/board`。原来的 board fetch `useEffect` 依赖 `[selectedRunId, reloadKey, boardPoll]`，在每次 fetch 开始时都会 `setReplay({ index: 0, playing: false, ... })` 并 `setTaskFilter(null)`；用户推进到 `#4` 的回放、播放状态或选中的任务会被下一次轮询清掉。实时环境当时只有 completed/partial/failed 的 TeamRun，因此浏览器验证使用一个真实 completed run 的完整快照（6 个真实事件、2 个任务），只在 board 与该 run 的列表响应中把 status 改为 running、completed_at 置空，让页面按原逻辑持续轮询。它的任务、统计、6 个事件和其它 API 均未改；这个受控点用于触发真实轮询，不等同于纯实时 running 数据验收。

改动：

- `desktop/src/app/pages/TeamsPage.tsx:247-252` 将重置 replay/taskFilter 的代码提出为独立 effect，依赖 `[selectedRunId, reloadKey]`；`:306-329` 的 board fetch effect 仍依赖 `[selectedRunId, reloadKey, boardPoll]`，但只刷新 board。切换到另一个 TeamRun 或显式刷新仍会回到回放起点并清空任务筛选；单纯的运行中 board 轮询不再重置用户所在位置。
- `desktop/src/app/pages/TeamsPage.test.tsx` 新增“keeps replay position and task filter when a running board polls”（`vi.useFakeTimers`）：真实响应形状的 running board、3 个带 task_key 的事件；点“下一步”到 `#2`（regression）并高亮任务卡，推进 2600ms 后再断言 board 请求增加、回放仍是 `#2`、高亮仍是 regression。未修的源码在第一次轮询后回落到 `#1`，该用例失败（`expected '#1' to be '#2'`）。

真实 Chrome（`check-team-replay-poll.cjs before|after`，1440×900 light）：真实 completed TeamRun `b97ca877-c6f4-43d5-a541-86dab14adc37` 有 6 条事件，第 4 条是 `execution.team.task.started`（task_key `regression`）。只将 board/list 响应的 run.status 置为 running、completed_at 置空后，修前点击三次“下一步”到 `#4` 并高亮 regression，下一次 board 响应后回到 `#1`、无任务高亮，再点“下一步”得到 `#2`（fix）；修后同一时刻仍为 `#4`、高亮 regression，轮询后点“下一步”得到 `#5`（task.succeeded regression）。两阶段其余数据/处理一致；after 11/11 checks true，before 3 项 false（回放位置、任务筛选、轮询后仍能接着推进），其余 fixture、初始运行中状态、无横向溢出与 console/page error 均通过。两阶段 console/page errors 为空；failedRequests 是导航过程中被中止的 /api/health 与 runs/.../events 请求（net::ERR_ABORTED）。证据 `team-replay-poll-{before,after}.json`、`check-team-replay-poll-{before,after}.log` 和 `team-replay-poll-{before,after}-{initial,stepped,after-poll,after-next}-1440x900.png`。

**自动化**：`npx vitest run src/app/pages/TeamsPage.test.tsx` → **1 file / 2 tests passed**；全量 **79 files / 522 tests passed，5.19s**；typecheck RC0；build RC0 **13.47s**（既有大 chunk warning）。日志 `vitest-team-replay-poll-targeted.log`、`vitest-team-replay-poll.log`、`typecheck-team-replay-poll.log`、`desktop-build-team-replay-poll.log`。新增 `build/desktop/qa/desktop-2.0/p2/check-team-replay-poll.cjs`。

**边界**：本轮只修 Team 看板轮询对回放/任务筛选状态的副作用；不改事件排序/去重、SSE、回放算法或速度、任务状态、API、权限、运行控制。验证用真实终态 TeamRun 的受控 running 状态触发既有轮询，不是实际进行中 TeamRun 的数据；其它 Timeline 的回放/JSON 恢复、Inspector 数据等 P2 余项未完成。

## 24. 第二十一轮：Agent Timeline 的 active Run 每 8 秒刷新，结束后停止

Agent Timeline 的页脚原本写着“只读视图 · 运行中每 8 秒刷新 · 更新于 …”，但 `AgentTimelinePage.tsx` 没有计时器，只会在 `reloadKey` 或 `runId` 改变时读取 `/agent/runs?limit=50`、详情、工具账本与成本。采集时真实 `/api/agent/runs?limit=50` 没有 running/queued/waiting_approval 的运行，因此用真实 completed run `b0bb7221-030c-462e-9aa8-8601913bc191`（4 个真实步骤、21 条真实事件）验证：只在列表与详情响应里把该 run 的 status 先设为 running、6 秒后设回 completed，其余字段、任务、账本、成本和事件不变。修前改回 completed 后页面没有再次读取，chip 与“当前活动”一直停在「运行中」「实时刷新中」；修后约 8.1 秒自动读到已完成并显示「事件流已结束」。另观察到 Agent Run 的 SSE 没有 `done` 事件，`terminal` 一直为 false，完成后若只看它就会继续显示「实时刷新中」。

改动：

- `desktop/src/app/pages/AgentTimelinePage.tsx:37` 新增 `ACTIVE_RUN_REFRESH_MS = 8_000`；`:640-652` 以 `hasActiveRun = runs.some((run) => isActiveRunStatus(run.status))` 决定是否 `setInterval(() => setPollTick((value) => value + 1), ACTIVE_RUN_REFRESH_MS)`，没有 active run 就卸载计时器。`:674` 的列表 effect 与 `:701` 的详情/账本/成本 effect 依赖增加 `pollTick`，但 `useRealtimeEvents` 的 key 不变，所以轮询不会重启 SSE 或重置事件 cursor。
- `desktop/src/app/pages/AgentTimelinePage.tsx:539-541` 的当前活动状态从只看 `terminal` 改为 `active && !terminal ? "实时刷新中" : "事件流已结束"`；`active` 仍由详情或摘要的真实运行状态决定，完成后即显示事件流已结束。
- `desktop/src/app/pages/AgentTimelinePage.test.tsx` 新增「refreshes a running run every eight seconds and shows its new outcome」：fake timer 下初始为运行中、实时刷新中，推进 7999ms 不增加请求，再过 1ms 列表/详情各增加一次并读到已完成、事件流已结束；随后 8000ms 不再请求。另一个用例是「does not start the eight-second refresh for a terminal run」。修前新增用例失败，修后该文件 **1 file / 3 tests passed**。

真实 Chrome（`check-agent-timeline-refresh.cjs before|after`，1440×900 light）：after 初始 list/detail/SSE 计数 2/2/2（Vite 开发 StrictMode 双挂载），6 秒内不轮询；status 改回 completed 后约 **8141ms** 下一次轮询变 3/3/2（SSE 没有重启），状态 chip 变「已完成」，`.agent-current-state` 由「实时刷新中」变「事件流已结束」，`当前活动` 仍是来自真实最新事件的「执行成功」；之后等 9 秒仍 3/3/2，轮询停止。before 同样初始呈现受控运行中，但无论再过多久都停在 2/2/2、`运行中`、`实时刷新中`。after **15/15 checks true**，before 6 项 false（activeRunRefetchObserved、listRefetchObserved、detailRefetchObserved、refreshedFromServerTruth、refreshStateClearsAfterRunEnds、refreshCadenceIsAboutEightSeconds）；两阶段无横向溢出，console/page errors 为空。证据 `agent-timeline-refresh-{before,after}.json`、`check-agent-timeline-refresh-{before,after}.log`，以及 `agent-timeline-refresh-{before,after}-initial-1440x900.png`、`...-after-refresh-1440x900.png`（after 另有 `...-after-stop-1440x900.png`）。

**自动化**：`npx vitest run src/app/pages/AgentTimelinePage.test.tsx` → **1 file / 3 tests passed**；全量 **79 files / 524 tests passed，5.47s**；typecheck RC0；build RC0 **13.95s**（既有大 chunk warning）。日志 `vitest-timeline-refresh-targeted.log`、`vitest-timeline-refresh.log`、`typecheck-timeline-refresh.log`、`desktop-build-timeline-refresh.log`；新增 `build/desktop/qa/desktop-2.0/p2/check-agent-timeline-refresh.cjs`。修前新增测试的失败基线与旧页面浏览器 before 均已单独采集。

**边界**：本轮只补 Agent Timeline 对 active run 的既有 8 秒承诺，并在运行结束后停止轮询、改正当前活动提示；不改 API、SSE、后端、权限、运行控制或回放/JSON 恢复，不重连/重置事件流。浏览器使用真实终态 run 的受控 status 触发轮询（因为采集时没有真实 active run）；其它 P2 余项与 P1 density/逐页验收仍未完成。

## 25. 第二十二轮：Task Navigator 按 20 条分批展开最近运行与历史搜索结果

Task Navigator 每次读取 `/agent/runs?limit=100` 后只把当前结果截成 20 条，界面没有「显示更多」。真实 API 当时 `/agent/runs?limit=100` 的 100 行里只有 71 个根（其余是子运行），而 `/agent/runs?limit=100&roots_only=true` 能直接返回 100 个根；搜索 `Workspace Coder` 的根命中为 28 条，但旧页面在 `.acc-nav-count` 与 `TEAM RUNS` 都只显示 20，剩余 8 条无法看到。根因是 `fetchActiveRootRuns(limit=20, query)` 只对搜索请求加 `roots_only=true`，随后一律 `.slice(0, limit)`；`AgentCommandCenterPage` 也只保留这 20 条。

改动：

- `desktop/src/app/pages/agent-command-center/api.ts:72-79` 的 `fetchActiveRootRuns` 现在无条件请求 `/agent/runs?limit=100${search}&roots_only=true`（有 query 时仍是同一账号范围的 `q` 搜索），继续按本地 root filter 与 `updated_at` 排序后再按传入 `limit` 截断；它仍取服务端最大 100 条窗口，这轮没有新增 API 或分页 offset。
- `desktop/src/app/pages/AgentCommandCenterPage.tsx:66` 新增 `ROOT_PAGE_SIZE = 20`；`:113` 的 `rootLimit` 初始 20，`:266` 的 `loadRoots` 与 `:328` 的搜索 effect 都传 `100` 保留全部已取回的根，`:311` 用 `displayedRoots = visibleRoots.slice(0, rootLimit)` 只渲染第一页，`.acc-nav-count` 与 `TEAM RUNS` 仍显示实际取回的全部根数。`:316` 在搜索文本或搜索重试变化时把 `rootLimit` 重置为 20（清空搜索也恢复最近列表的第一页）。`:718-726` 在还有未显示的根时提供一个共享 `Button`「显示更多（还有 N 条）」，每次点击把 `rootLimit` 加 20。`:693` 的列表改映射 `displayedRoots`，原有选择/当前项行为不变。
- `desktop/src/enterprise.css:1511-1519` 增加 `.acc-nav-more` 间距与 `.acc-nav-more .btn` 的整行居中样式；复用现有按钮变量，不改全局按钮。
- 测试：`desktop/src/app/pages/AgentCommandCenterPage.test.tsx:444` 新增「任务导航先显示 20 条最近运行，并可按需展开其余运行」；`:481` 新增「历史搜索匹配超过 20 条时按批展开，并按完整的 28 条计数」。`desktop/src/app/pages/agent-command-center/api.test.ts:72` 的 URL 期望更新为带 `roots_only=true` 的根运行请求。

真实 Chrome（`check-command-center-task-nav-more.cjs before|after`，1440×900 light）：**没有拦截或改写任何一个 API 响应**。同一时刻读取实时 API，`limit=100` 的混合 feed 100 行里仅 71 个根，roots-only feed 100 个根，`q=Workspace Coder` 为 28 个根。修前：初始列表 20、`.acc-nav-count` 和 `TEAM RUNS` 均为 20、无 more 控件；搜索仍是 20 条且无 more 控件。修后：初始 `.acc-nav-count` / `TEAM RUNS` 均为 100、列表先渲染 20 条、按钮为「显示更多（还有 80 条）」；连续点击 4 次后列表 20→40→60→80→100，按钮消失，最末项与 API 排序一致，当前 active run 未被展开动作改变；搜索后列表重置回 20、计数 28、按钮为「显示更多（还有 8 条）」，点一次后 28 条全部出现且按钮消失；清空搜索后回到第一页 20 条、计数 100、按钮重新出现。after **19/19 checks true**，before 9 项 false（initialCountReflectsAllRoots、initialHasShowMoreWithRemainder、firstClickRevealsSecondPage、repeatedClicksRevealEveryRoot、searchCountReflectsEveryMatch、searchHasShowMoreWithRemainder、searchShowMoreRevealsEveryMatch、clearResetsToFirstPageAndWholeCount、initialListRequestUsesRootsOnly），其余初始 20 条/序列一致、无横向溢出与 console/page error 均通过。证据 `command-center-task-nav-more-{before,after}.json`、`check-command-center-task-nav-more-{before,after}.log`。after 5 张截图是 `command-center-task-nav-more-after-{initial,initial-nav-bottom,expanded-nav-bottom,search-initial,search-expanded-nav-bottom}-1440x900.png`；before 4 张截图是 `command-center-task-nav-more-before-{initial,initial-nav-bottom,expanded-nav-bottom,search-initial}-1440x900.png`（旧界面无展开态）。

**自动化**：`npx vitest run src/app/pages/AgentCommandCenterPage.test.tsx src/app/pages/agent-command-center/api.test.ts` → **2 files / 23 tests passed，2.06s**；全量 **79 files / 526 tests passed，5.62s**；typecheck RC0；build RC0 **12.57s**（既有大 chunk warning）。日志 `vitest-task-nav-more-targeted.log`、`vitest-task-nav-more.log`、`typecheck-task-nav-more.log`、`desktop-build-task-nav-more.log`，新增 `build/desktop/qa/desktop-2.0/p2/check-command-center-task-nav-more.cjs`。

**边界**：只改 Task Navigator 的取数窗口与前端分批展开，不改后端端点、权限、排序/相关度、运行控制或其它页面；服务端仍最多返回 100 条根（把 `limit` 固定为 100），没有 offset/游标，超过 100 的更早匹配仍会截断；这不是无限历史浏览，也不代表 P2 完成。

## 26. 第二十三轮：Agent Timeline 的 SSE 断流通过持久化事件快照恢复

Agent Timeline 的 `useRealtimeEvents` 原本设置 `reconnect: false`，也没有 `recover`。Agent Run 的 SSE 不会发送 `done` 事件（它按持久化 `sequence` 取事件，终态时直接结束流），因此只要 SSE 提前结束——无论读到的帧是否完整——页面都会停在已收到的序号，并把空的或截短的列表当作「事件流已结束」。真实运行 `b0bb7221-030c-462e-9aa8-8601913bc191` 是 completed、4 个步骤、21 条持久化事件；修前让浏览器对该运行只收到前 3 条真实 SSE 帧就正常断流时，页面显示 `3 条`、`#1`–`#3`，`当前活动` 为第三条的 `context.bill`，却同时已经显示「已完成」与「事件流已结束」；真正的 `/api/task-control/tasks/{id}/events?after=3` 可以返回余下 18 条并报告 `terminal: true`。

改动：

- `desktop/src/app/pages/AgentTimelinePage.tsx:14` 导入 `getControlTaskEvents`；`:634-645` 的 realtime 配置删除 `reconnect: false`（回到默认可重试），并新增 `recover(after)`：读取同一条 run 的 TaskControl JSON 事件快照，按 `after + index + 1` 回退序号、用已有 `toItem` 映射，`cursor = page.next_after ?? after`、`terminal = page.terminal`。SSE 正常结束或网络错误后，`runRealtimeLoop` 会先用 JSON 补齐再按 cursor 续传；快照明确报告运行终态时结束订阅，不再把提前 EOF 当成运行结束。8 秒 HTTP 轮询保持上一轮行为，仍不重置 SSE key/cursor。
- `desktop/src/app/pages/AgentTimelinePage.test.tsx` 新增「recovers missed timeline events from the control-task snapshot and can reconnect」：用 `vi.hoisted` 捕获传入 `useRealtimeEvents` 的 source，断言 `reconnect` 没有关闭，`recover(3)` 请求 `/task-control/tasks/supervisor-1/events?after=3`，返回的事件 ID、`aggregate_version` 4/5、`cursor: 5`、`terminal: true` 和事件类型均正确；`../api` 的 mock 同时提供 `getControlTaskEvents`。这补上“流异常后没有补齐”的页面级回归。

真实 Chrome（`check-agent-timeline-recovery.cjs before|after`，1440×900 light）：只拦截 `/api/runs/b0bb…/events`，用从实时 SSE 响应中截出的前三个真实事件块 fulfill，然后正常结束响应，不发终态事件；其余列表、详情、步骤、账本、成本、权限与 JSON 快照接口全部原样。开发模式 StrictMode 产生两次 SSE 请求（两次均为受控截断），一次旧挂载的 `/api/runs/.../events?after=0` 被清理中止，属 `net::ERR_ABORTED`；console/page errors 均为空。

- 修前：`3 条`、3 个 `.trace-row`（`#1`、`#2`、`#3`），`当前活动` 为 `context.bill`，`事件流已结束`，未发出 `?after=3` 的恢复请求。
- 修后：收到 `?after=3` 的 TaskControl JSON 快照后显示 `21 条`、21 个唯一 `.trace-row`（`#1` 到 `#21`），`当前活动` 为真实最新事件 `执行成功`，状态仍为「已完成」且显示「事件流已结束」。after **10/10 checks true**；before 仅 3 项 false：`timelineRecoversAll21Events`、`recoveredSequencesAreCompleteAndUnique`、`recoveryRequestUsesTruncatedCursor`，其余 fixture、3 帧截断、状态、结束提示、无溢出及 console/page errors 检查都通过。证据 `agent-timeline-recovery-{before,after}.json`、`check-agent-timeline-recovery-{before,after}.log` 与 `agent-timeline-recovery-{before,after}-1440x900.png`。

**自动化**：`npx vitest run src/app/pages/AgentTimelinePage.test.tsx` → **1 file / 4 tests passed**；全量 **79 files / 527 tests passed，5.31s**；typecheck RC0；build RC0 **12.69s**（既有大 chunk warning）。日志 `vitest-timeline-recovery-targeted.log`、`vitest-timeline-recovery.log`、`typecheck-timeline-recovery.log`、`desktop-build-timeline-recovery.log`；新增 `build/desktop/qa/desktop-2.0/p2/check-agent-timeline-recovery.cjs`。

**边界**：本轮只补 Agent Timeline 的断流恢复与重连（复用已有 TaskControl 事件 JSON，不改后端、API 契约、权限、运行控制或状态枚举）。浏览器验证的是正常提前 EOF 的截断，不是断网错误/重试成功路径；`getControlTaskEvents` 仍是单页默认 200 条，而快照 `terminal` 只表示运行终态——超过 200 条的恢复仍需多页追完，本轮未改这一点。`realtime` 层的去重/游标和其它页面未改；P2 仍未完成。

## 27. 第二十四轮：Inspector 使用运行详情中已有的 Files Scope、Worktree 与设备

Inspector 的 Worktree / 设备原本只从 TeamBoard 或文件访问审计推导，Files Scope 也只读 `teamBoard.run.files_scope`。但真实 `GET /api/agent/runs/{id}` 已经返回 `files_scope`（JSON 字符串）、`worktree_id` 和 `device_id`。真实 completed root run `c962da24-c1c4-4841-b615-3a5811daeb1b`（Browser QA）有 `allowed_paths: ["**"]`、`denied_paths: ["**/*.bak"]`、Read on / Write on / Delete off，且已有 worktree 与 device；它没有关联 Team Run（`/api/team-runs?limit=1&supervisor_run_id=…` 为 0 条），文件访问审计也为 0 条。修前上下文页的 Worktree、设备、Files Scope 都是「未提供」；同一账号另有 64 个有这三项真实记录的 run。

改动：

- `desktop/src/app/pages/agent-command-center/types.ts:111-127` 在 `RunDetail` 声明既有 `files_scope`（接口返回 JSON 字符串，也容许对象）、`worktree_id`、`device_id`，并抽出 `RunFilesScope` 类型。
- `desktop/src/app/pages/agent-command-center/AgentInspector.tsx:204-212` 解析 `detail.files_scope`：优先 TeamBoard 的 scope，缺失时使用运行记录；Worktree 依次取 Team Task 的 branch、文件审计的唯一 worktree、`detail.worktree_id`，设备依次取审计唯一 device、`detail.device_id`。概览与上下文两处使用同一份结果，缺失 tooltip 也说明运行记录并未提供。`:647-676` 的 `renderScope` 改收 scope 并显示 `denied_paths`（拒绝 **/*.bak）；不改变规则执行或权限判断。
- `desktop/src/app/pages/agent-command-center/AgentInspector.test.tsx:112-136` 新增真实形态的回归：无 Team Run、无 audit，只有 RunDetail 的 JSON scope / worktree_id / device_id，断言三项值、读写删开关与拒绝路径都显示，且不再出现旧的「没有关联 Team Run」提示。

真实 Chrome（`check-command-center-inspector-detail.cjs before|after`，1440×900 light，无 API 拦截/改写）：修前 Worktree、设备、Files Scope 都是「未提供」（三个缺失提示分别指向 Team Run/审计）；修后显示真实 `683e1226-ea1b-47a1-8abd-0681dd48f059`、`5b80b151-c217-4d03-b82d-1147798862b2`，Files Scope 为 `** · Read on · Write on · Delete off` 并显示拒绝 `**/*.bak`。after **11/11 checks true**；before 5 项 false：`uiShowsPersistedWorktree`、`uiShowsPersistedDevice`、`uiShowsRunFilesScope`、`uiShowsDeniedPaths`、`uiDoesNotShowMissingScopePlaceholder`。两边 console/page errors 为空，documentWidth 1440。

**自动化**：`npx vitest run src/app/pages/agent-command-center/AgentInspector.test.tsx` → **1 file / 7 tests passed**；全量 **79 files / 528 tests passed，5.48s**；typecheck RC0；build RC0 **12.49s**（既有大 chunk warning）。日志 `vitest-inspector-detail-targeted.log`、`vitest-inspector-detail-before.log`、`vitest-inspector-detail.log`、`typecheck-inspector-detail.log`、`desktop-build-inspector-detail.log`。证据 JSON/截图 `command-center-inspector-detail-{before,after}.json`、`command-center-inspector-detail-{before,after}-1440x900.png`。

**边界**：只复用现有 RunDetail 字段做前端展示，未新增端点、未改权限/审批/Files Scope 执行语义或运行控制；Team Run/审计仍是优先来源，detail 仅作 fallback；Worktree 在这里显示记录中的 ID（Team Task branch 优先），没有解析 git branch 或新建 worktree。Memory、其它 Inspector 数据覆盖与整页验收仍未完成，P2 不是完成。



## 28. 第二十五轮：Agent Timeline 切换运行先清掉上一运行的详情

`AgentTimelinePage` 原地接收另一个 `runId` 时，旧详情、步骤、错误和「重试运行」按钮曾继续显示在新标题与摘要下。详情请求 effect 只在 `runId` 为空时清 `detail` / `ledger` / `costs`，而 `loading` 又来自列表；路由切换不重新挂载页面。真实数据下，从 failed run `f630e4e7-8fa9-4ad6-8ed1-1ee47a2db3db`（2 步、错误 `no online device with id 5b80b151-c217-4d03-b82d-1147798862b2`）切到 completed run `b0bb7221-030c-462e-9aa8-8601913bc191`（4 步、有答案），只延迟后者的真实详情响应时，标题和列表高亮已经是「汇总今天的变更」/ b0bb7221，状态却仍是「失败」、步骤仍是 2，旧失败原因和「重试运行」按钮也还在，新运行的 21 条事件已出现，新加载框从未出现。旧重试按钮的 `onRetry` 闭包已使用新 `runId`（浏览器没有点击它）。

改动：

- `desktop/src/app/pages/AgentTimelinePage.tsx:1` 引入 `useLayoutEffect`；`:619` 增加独立的 `detailLoading` state；`:692-700` 在绘制前于 `runId` 变化时清空 `detail` / `ledger` / `costs`、清空当前页 `error` 并将 `detailLoading` 置真；`:803-807` 将 `detailLoading` 传给 `DetailPanel`，加载框显示「正在读取运行详情与事件…」。详情 effect 的 `!runId` 分支补 `setDetailLoading(false)`，Promise 链 `.finally` 按 `alive` 清 loading。重置只依赖 `runId`，8 秒 `pollTick` / 手动刷新不触发；列表的 `loading` 仍只用于空列表状态，不用来判定详情加载。
- `desktop/src/app/pages/AgentTimelinePage.test.tsx:153` 新增「does not show the previous run's detail while the next run is loading」：用 deferred detail 从 supervisor-1 的「旧运行的答案」切到 supervisor-2 的「第二条运行」，断言新标题、加载提示、新状态「已完成」、旧答案不再出现，resolve 后只显示新答案。`:217` 再新增「keeps the current run detail visible while a manual refresh is in flight」：点「刷新」后第二次详情未返回时仍保留当前答案且没有加载框，返回后换成新答案。修前 targeted 红测为 1 failed | 4 passed（`vitest-timeline-run-switch-before.log`）。

真实 Chrome（`check-agent-timeline-run-switch.cjs before|after`，1440×900 light）：真实登录，列表从 index 19 的 failed `f630…` 打开，点击 index 0 的 completed `b0bb…`；只给后者的 `/api/agent/runs/b0bb…` 详情响应加本地 gate，随后 `route.continue()` 请求真实 API，不修改响应体。其它列表、详情、SSE、账本、成本与认证全部原样；页面中没有 active run，8 秒轮询不干扰。

- 修前：点击后 B 的标题/高亮出现，但「失败」状态、旧步骤 2、旧总耗时与旧失败原因仍显示，`重试运行` 按钮可见，`正在读取运行详情与事件…` 未出现；after resolve 后详情才换为 B 的 4 步与答案。**13/18 checks true**，5 项 false：`pendingShowsLoadingInsteadOfOldDetail`、`pendingStatusUsesNewRun`、`pendingDoesNotShowOldStepCount`、`pendingHidesOldFailureReason`、`pendingHidesOldRetryAction`。
- 修后：同一等待窗口只有 B 的正确标题、摘要状态「已完成」、加载提示与无旧错误/重试按钮；响应释放后显示 B 的 4 步与完整答案，手动刷新按钮仍可用。**18/18 checks true**。两边 console/page errors 均为空，documentWidth 1440；`failedRequests` 只有路由切换时被 StrictMode 清理中止的 health 与旧 SSE 请求（`net::ERR_ABORTED`），不是页面错误。证据 `agent-timeline-run-switch-{before,after}.json`、`check-agent-timeline-run-switch-{before,after}.log`，每阶段三张 `agent-timeline-run-switch-{stage}-{initial,pending,loaded}-1440x900.png`。

**自动化**：`npx vitest run src/app/pages/AgentTimelinePage.test.tsx` → **1 file / 6 tests passed，835ms**；全量 **79 files / 530 tests passed，5.78s**；typecheck RC0；build RC0 **13.23s**（既有大 chunk warning）。日志 `vitest-timeline-run-switch-targeted.log`、`vitest-timeline-run-switch.log`、`typecheck-timeline-run-switch.log`、`desktop-build-timeline-run-switch.log`；新增 `build/desktop/qa/desktop-2.0/p2/check-agent-timeline-run-switch.cjs`。

**边界**：只修 Agent Timeline 切 run 的旧详情残留与 loading 状态；不新增或修改 API、SSE 协议、事件恢复/去重、权限或运行控制。浏览器只把真实的成功详情的响应延后，验证的是该切换窗口；未覆盖详情请求失败、快速连续切换或其它页面的旧状态残留。TeamsPage 的旧 board、Command Center 搜索切换等 subagent 列出的其他候选没有在本轮修改；P2 仍未完成。

## 29. 第二十六轮：Team 看板切换选中的 Team Run 时不再显示上一看板

`TeamsPage` 在 `selectedRunId` 变化后保留旧 `board`，fetch effect 要等新请求返回才更新，而 `TeamEmpty` 只在 `board` 为空时显示「正在读取看板…」。真实数据下，从左栏已完成的 `b97ca877-c6f4-43d5-a541-86dab14adc37`（2 个任务、已完成 2、失败 0）点击到部分完成的 `30071cf1-8da7-4c10-96ae-100582653d1d`（2 个任务、完成 1、失败 1），只延迟后者的真实 `/api/team-runs/{id}/board` 响应，切换后左栏高亮与 hash 已是新 Team Run，右侧仍完整展示上一看板的 objective（源 QA run `c962…`）、统计和旧任务卡，加载占位从未出现。

改动：

- `desktop/src/app/pages/TeamsPage.tsx:1` 引入 `useLayoutEffect`；`:247-253` 新增仅在 `selectedRunId` 变化时、绘制前执行 `setBoard(null); setError(null);` 的 effect。之后 `board` 为空会走既有 `TeamEmpty` 的「正在读取看板… / 任务与事件会随后出现」，响应返回再渲染新 board。effect 不依赖 `reloadKey` 与 `boardPoll`，手动刷新和运行中的 2.5 秒轮询仍保留当前看板；不改变 fetch、Replay、任务筛选、SSE、API 或权限。
- `desktop/src/app/pages/TeamsPage.test.tsx:182` 新增「clears the previous board while another selected Team Run is loading」：deferred 第二个 Team Run 的 board，点击后断言旧「修复验收问题」消失、无 `.team-board-panel`、显示「正在读取看板…」，释放后显示「第二个任务」。`:241` 新增「keeps the current board visible while a manual refresh is in flight」：点「刷新」后请求第二份 board 未返回时保留当前任务且不显示加载占位。修前 targeted 红测为 **1 failed | 3 passed**（`vitest-team-board-switch-before.log`：`expected <strong></strong> to be null`，旧任务仍存在）。

真实 Chrome（`check-team-board-switch.cjs before|after`，1440×900 light）：真实登录，打开 source board、点击列表 index 8 的 target；`page.route` 只给 target 的真实 board 请求加本地 gate，快照后 `route.continue()` 请求真实 API，不修改任何响应体。其它列表、board、事件、认证全部原样，也没有 active run 触发轮询。

- 修前：点击后 active 行与 URL 已是 target，但 `.team-board-panel` 仍是 source 的「2 任务 / 已完成 2 / 失败 0」与旧 objective；`pendingShowsBoardLoadingPlaceholder`、`pendingDoesNotShowStaleBoard`、`pendingDoesNotShowStaleStats` 三项 false，其余 14 项 true。
- 修后：同一等待窗口 `.team-board-panel` 不存在，`.stat-row` 为空，唯一占位标题是「正在读取看板…」；释放后显示 target 的「2 任务 / 已完成 1 / 失败 1」及 target 任务。**17/17 checks true**。两边 console/page errors 为空，documentWidth 1440；`failedRequests` 只有切页时被 StrictMode 清理中止的 health 与旧 SSE 请求（`net::ERR_ABORTED`）。证据 `team-board-switch-{before,after}.json`、`check-team-board-switch-{before,after}.log`、每阶段 `team-board-switch-{stage}-{initial,pending,loaded}-1440x900.png`。

**自动化**：`npx vitest run src/app/pages/TeamsPage.test.tsx` → **1 file / 4 tests passed，783ms**（`vitest-team-board-switch-targeted.log`）；全量 **79 files / 532 tests passed，5.72s**；typecheck RC0；build RC0 **13.10s**（既有大 chunk warning）。日志 `vitest-team-board-switch.log`、`typecheck-team-board-switch.log`、`desktop-build-team-board-switch.log`。

**边界**：只修 TeamsPage 切换 Team Run 时旧看板残留，并保留手动刷新/轮询；不改 API、SSE、权限或运行控制，未处理 board 404 静默、其它页面旧数据或快速连续切换的响应竞态；P2 仍未完成。

## 30. 第二十七轮：Task Navigator 改搜时不再露出上一次搜索的结果

Task Navigator 的服务端搜索原先只在收到新响应时替换 `searchRoots`。从有结果的 `Code Explorer`（25 个匹配，首屏 20 条）改搜 `Workspace Coder`（28 个匹配）时，effect 只设置 `searching` 与清错误；`visibleRoots` 仍取上一查询的数组，于是 250ms 防抖与新请求在途窗口同时显示「正在搜索历史运行…」、旧的 `TEAM RUNS 25` 和旧 20 条。新查询失败时，ErrorState 下方也仍保留旧结果；第一次搜索因 `searchRoots===null` 不会暴露该问题。

改动：

- `desktop/src/app/pages/AgentCommandCenterPage.tsx:110` 增加 `searchResultText` 记录结果所属的查询。`:311-317` 的 `searchResultReady` 要求 `searchResultText === searchText` 才暴露 `searchRoots`，并让 `searchBusy` 在没有当前查询结果时为真；`:332` 新搜索开始即清 `searchRoots`，成功时写入 `searchResultText`，清空搜索同时清该标记。改搜首帧起旧结果与旧总数不再露出，立即显示搜索中，不会先闪成空态；失败时只显示 ErrorState。未改服务端 q、API、权限、运行控制或 20 条分批展开。
- `desktop/src/app/pages/AgentCommandCenterPage.test.tsx:414` 新增「任务导航改搜时隐藏上一次结果，失败后也不残留旧结果」：第一次搜索成功后改搜 deferred 的第二查询；在途时旧结果不存在，reject 后显示 ErrorState 且旧结果仍不可见。修前 targeted **1 failed | 14 passed**（`vitest-task-nav-stale-search-before.log`，旧「首次检索任务」仍存在）；修后 **1 file / 15 tests passed，3.01s**（`vitest-task-nav-stale-search-targeted.log`）。

真实 Chrome（`check-command-center-search-stale.cjs before|after`，1440×900 light）：真实登录后取两个互不相交的真实查询，`Code Explorer` 25 个根、`Workspace Coder` 28 个根；在第一个查询成功渲染 20 条后改填第二个查询，`page.route` 只在该第二查询的真实请求上加 gate，本地快照后 `route.continue()` 原样透传，不修改响应体。

- 修前：gate 中仍为 `Code Explorer` 的 20 条、计数 25，同时出现 `aria-busy=true` 和「正在搜索历史运行…」；`pendingHidesPreviousRows` 与 `pendingHidesPreviousCount` 为 false，其余 14 项 true。
- 修后：同一窗口 `ids=[]`、`countText=0`、团队标签不存在、`aria-busy=true` 与加载文案；释放后是 `Workspace Coder` 的 20 条、计数 28，加载结束。**16/16 checks true**，console/page errors 为空，documentWidth 1440。
- 证据：`command-center-search-stale-{before,after}.json`、`check-command-center-search-stale-{before,after}.log`，每阶段 `command-center-search-stale-{stage}-{first-results,pending,second-results}-1440x900.png`。

**自动化**：`npx vitest run src/app/pages/AgentCommandCenterPage.test.tsx` → **1 file / 15 tests passed，3.01s**；全量 **79 files / 533 tests passed，5.65s**（`vitest-task-nav-stale-search.log`）；typecheck RC0（`typecheck-task-nav-stale-search.log`，0 bytes）；build RC0 **12.95s**（`desktop-build-task-nav-stale-search.log`，既有大 chunk warning）。

**边界**：只修 Task Navigator 改搜与失败期间旧搜索结果、旧计数的前端可见性；不改服务端搜索、搜索范围、20 条展开、API、权限或运行控制。浏览器验证只覆盖真实第二查询被 gate 的在途状态，失败与重试由自动化单测覆盖；没有新增服务端分页或相关度排序。

## 31. 第二十八轮：Agent Timeline 的终态快照恢复翻完所有页

`TaskControlEventPage.terminal` 在 `services/api/routers/task_control.py` 只表示 run 已终态，不代表一页（默认 200 条，`services/api/routers/runs.py:_events_page`）已经取完了全部事件。旧 `recover` 在 SSE 被截断后只读取一页 JSON；第一页带 `terminal: true` 就返回，`runRealtimeLoop` 随即 settle，后续事件不再补齐。本轮把 recover 改成按 `next_after` 逐页请求，直到拿到空页、cursor 不再前进或 run 非终态；非终态时仍把尾部交给 SSE 从最新 cursor 续传。每页的 fallback 序号使用该页起点 cursor，而不是固定使用初始 after；`getControlTaskEvents` 增加可选 `signal` 并由 recover 传入，取消后不再继续翻页。未改 API 端点或服务端契约、SSE 生成、权限或运行控制。

改动：

- `desktop/src/app/pages/AgentTimelinePage.tsx:637`：recover 内累积 `items`、从 `after` 开始逐页读 `getControlTaskEvents(runId, cursor, signal)`；`:641` 循环用 `next_after` 推进入参和读取之后的 cursor；当 `!terminal`、空页或 `cursor <= pageStart` 时停止。只有终态且非空页才继续翻页；累计的 `cursor`/`terminal` 回传给 realtime loop。
- `desktop/src/app/api.ts:206`：`getControlTaskEvents(taskId, after = 0, signal?: AbortSignal)` 将可选 signal 传给 `client.request`；原调用者不传时行为不变。

**测试**：`desktop/src/app/pages/AgentTimelinePage.test.tsx:318` 新增「walks every page of a terminal control-task snapshot before finishing recovery」：第一页 200 个真实序号形状的事件 `next_after=203`，第二页 2 个 `next_after=205`，第三页空页 `next_after=null`、`terminal:true`；要求实际请求 `after=3/203/205`，累计 202 个 item、序号 4..205、cursor 205。旧 recovery 测试补上 `after=5` 空页（旧代码只会取 `after=3` 即停）。修前 targeted **2 failed | 5 passed**（`vitest-timeline-recovery-pages-before.log`），修后 **1 file / 7 tests passed，995ms**（`vitest-timeline-recovery-pages-targeted.log`）。

真实 Chrome（`check-agent-timeline-recovery-pages.cjs before|after`，1440×900 light）：真实登录后用 completed run `b0bb7221-030c-462e-9aa8-8601913bc191`（4 个真实步骤、21 条真实持久化事件）；把该 run 的实时 SSE 截到前 3 个真实事件块，并用 `page.route` 把真实 `/api/task-control/tasks/{id}/events` 快照每页 5 条地提供（仍保留真实 `terminal:true`、`next_after` 和事件内容）。没有修改运行列表/详情、步骤、账本、成本、认证或其它 API。修后实际恢复请求是 `?after=3,8,13,18,21`，5 页分别返回 5/5/5/3/0 条；最终 **21 条**、序号 #1..#21 完整唯一、`currentActivity=执行成功`、状态已完成、事件流已结束；**14/14 checks true**。修前只请求 `?after=3`，显示 8 条（#1..#8），`currentActivity=planner.selected`，5 项 false：`recoveryFollowsPastTheFirstSnapshotPage`、`recoveryStopsAfterAnEmptyFinalPage`、`servedRecoveryPagesAreFiveRealEventsEach`、`timelineRecoversAll21Events`、`recoveredSequencesAreCompleteAndUnique`（其余 9 项 true）。两个阶段 console/page errors 都为空，宽度 1440 无横向溢出；failedRequests 仅是 StrictMode/导航中断产生的 `/api/health` 与 `/api/runs/.../events?after=0` 的 `net::ERR_ABORTED`（预期）。

**自动化**：全量 `npm run -s test` → **79 files / 534 tests passed，6.01s**（`vitest-timeline-recovery-pages.log`）；`npm run -s typecheck` RC0（`typecheck-timeline-recovery-pages.log`，0 bytes）；`npm run -s build` RC0 **14.41s**（`desktop-build-timeline-recovery-pages.log`，既有大 chunk warning）。

**边界**：只修 Agent Timeline 的终态 JSON 快照多页恢复，并给 TaskControl 快照读取加可选 abort signal；不改服务端契约、SSE、权限、运行控制或其它入口。浏览器用 21 条真实事件按 5 条一页的受控快照验证，不是实际 >200 条运行；RunDetail 的 recover 仍为单页，未一并修改。

## 32. 第二十九轮：RunDetail 的终态快照恢复同样翻完所有页

`RunDetailPage` 的 realtime `recover` 仍是第二十八轮之前的单页写法。SSE 正常结束后它只请求一次 `/api/task-control/tasks/{runId}/events?after=...`，而 `TaskControlEventPage.terminal` 只表示运行已终态，不代表默认 200 条的一页已经取完全部事件；当 `next_after` 前进时旧实现仍直接返回 `terminal: true`，`runRealtimeLoop` 随即 settle，后续的持久化事件不再补齐。第二十八轮修好了 Agent Timeline，RunDetail 这个入口仍保留同样的问题，且此前没有相应测试。

改动：

- `desktop/src/app/pages/RunDetailPage.tsx:249-268`：recover 从单页请求改为与 Agent Timeline 相同的循环：从 cursor=`after` 开始调用 `getControlTaskEvents(runId, cursor, signal)`；每页的 fallback 序号使用该页起点 `pageStart + index + 1`，`cursor` 取 `next_after`；只有 `terminal` 且该页非空且 cursor 继续前进时才翻下一页，直到空页、非终态或 cursor 不再前进。累计的 `items` / `cursor` / `terminal` 都返回给 realtime loop。沿用上一刀已经存在的可选 `AbortSignal` 参数，不改 `api.ts`、后端接口、SSE、权限或运行控制。

**测试**：新增 `desktop/src/app/pages/RunDetailPage.test.tsx:72`「walks every page of a terminal control-task snapshot before finishing recovery」：第一页 200 个事件（aggregate_version 4..203，`next_after=203`、`terminal:true`），第二页 2 个（204、205，`next_after=205`），第三页空页（`next_after=null`）；要求逐页请求 `after=3/203/205`，每次调用 `getControlTaskEvents` 都带同一 signal，累计 202 个 item、序号 4..205、cursor 205、terminal true。旧源码 targeted 失败（`expected 203 to be 205`，`vitest-run-detail-recovery-pages-before.log`）；修后 **1 file / 1 test passed，52ms / 877ms**（`vitest-run-detail-recovery-pages-targeted.log`）。

真实 Chrome（`check-run-detail-recovery-pages.cjs before|after`，1440×900 light）：真实登录后用 completed run `b0bb7221-030c-462e-9aa8-8601913bc191`（4 个真实步骤、21 条真实持久化事件）；把该 run 的实时 SSE 截到前 3 个真实事件块，并用 `page.route` 把真实 `/api/task-control/tasks/{id}/events` 快照按每页 5 条提供（仍保留真实 `terminal:true`、`next_after` 和事件内容）。运行列表/详情、步骤、改动文件、血缘、交付记录、认证与其它 API 都不拦截。修后实际恢复请求是 `?after=3,8,13,18,21`，5 页分别返回 5/5/5/3/0 条；执行事件面板显示 **`21 条 · #21`**、21 行、序号 #1..#21 完整唯一，页头仍是 `汇总今天的变更` 和「已完成」，宽度 1440 无横向溢出，**14/14 checks true**。修前只请求 `?after=3`，显示 `8 条 · #8`（#1..#8），5 项 false：`recoveryFollowsPastTheFirstSnapshotPage`、`recoveryStopsAfterAnEmptyFinalPage`、`servedRecoveryPagesAreFiveRealEventsEach`、`runDetailRecoversAll21Events`、`recoveredSequencesAreCompleteAndUnique`（其余 9 项 true）。两个阶段 console/page errors 都为空；failedRequests 只是 StrictMode/导航中断产生的 `/api/health` 与 `/api/runs/.../events?after=0` 的 `net::ERR_ABORTED`（预期）。证据：`run-detail-recovery-pages-{before,after}.json`、`check-run-detail-recovery-pages-{before,after}.log`、`run-detail-recovery-pages-{before,after}-1440x900.png`。

**自动化**：`npx vitest run src/app/pages/RunDetailPage.test.tsx` → **1 file / 1 test passed**；全量 `npm run -s test` → **80 files / 535 tests passed，5.69s**（`vitest-run-detail-recovery-pages.log`）；`npm run -s typecheck` RC0（`typecheck-run-detail-recovery-pages.log`，0 bytes）；`npm run -s build` RC0 **12.92s**（`desktop-build-run-detail-recovery-pages.log`，既有大 chunk warning）。

**边界**：只修 RunDetail 的终态 JSON 快照多页恢复并复用已存在的可选 abort signal；不改服务端契约、SSE 生成、权限、运行控制或其它入口，本刀未再修改 Agent Timeline 或 `api.ts`。浏览器用 21 条真实事件按 5 条一页的受控快照验证，不是实际 >200 条运行，也未覆盖真实断网/重试成功；P2 仍未完成。

## 33. 第三十轮：Agent Timeline 可按关键词与范围筛选执行事件

Agent Timeline 的「执行事件」此前只有全量列表（当前真实 run 的 21 条尚可扫读，但长运行无法缩小范围）。本轮在既有事件行之上增加纯前端筛选：按关键词搜索，或按「全部事件／错误与失败／步骤与工具」收窄，不改变事件本身、SSE 顺序或当前活动。它补的是 P2 计划中明确列出的「时间线过滤」，不是回放或服务端搜索。

改动：

- `desktop/src/app/pages/AgentTimelinePage.tsx:38-57`：新增 `FAILURE_EVENT_PARTS`、`EventScope = "all" | "errors" | "tools"` 与三个 `EVENT_SCOPE_OPTIONS` 标签。`:144-159` 的 `eventMatchesScope` 用 `event_type` 的片段判断错误（failed/error/cancelled/canceled/blocked/aborted/rejected/timeout/timed_out），`tools` 为 `execution.step.*`、`execution.tool.*` 或带 `payload.tool`；`filterTimelineEvents` 将查询转小写并按空白拆词，全部词都需命中 `#序号 / event_type / eventLabel / eventSummary`，并与范围取交集。
- `desktop/src/app/pages/AgentTimelinePage.tsx:236-303`：`EventsPanel` 增加 `filtered` 空态（「没有匹配的事件」/「换一个关键词或范围，或清除筛选查看全部事件。」），新增 `EventFilterBar`：`role="search"` 的「筛选执行事件」区域、受控 `<input type="search" aria-label="搜索执行事件">`、`<select aria-label="事件范围">`，以及仅在筛选生效时出现的「清除筛选」。`:550-673` 的 `DetailPanel` 以 `filterTimelineEvents` 计算 `filteredEvents`，活跃时执行事件计数为 `filtered / total 条`，否则保持 `total 条`；事件列表只收窄展示，`currentActivity`、token 总量与步骤区仍用全量 `events`。
- `desktop/src/app/pages/AgentTimelinePage.tsx:747-748,833-834,942-956`：在页面状态挂 `eventQuery`、`eventScope`，复用的 `useLayoutEffect(...,[runId])` 在换 run 时清回空/全部；清除按钮也复位两者。轮询或手动刷新不清用户筛选。CSS `desktop/src/herdr-15-agent-board.css:471-522` 增加响应式筛选栏，沿用既有 token 与焦点边界。
- **测试**：`desktop/src/app/pages/AgentTimelinePage.test.tsx:392` 增加「filters timeline events by text and scope, shows matched totals, and clears back to all」（三条合成事件；搜索 BETA → 2 行、加 errors → 1 行、清除 → 3 行、tools → 2 行），`:461` 增加「resets event filters when another run is selected」（换 run 清空搜索与范围并保持事件标题）。旧源码 red baseline **2 failed | 7 passed (9)**，失败为找不到「搜索执行事件」searchbox（`vitest-timeline-event-filter-before.log`）；修后 targeted **1 file / 9 tests passed**，994ms（`vitest-timeline-event-filter-targeted.log`）。
- **真实 Chrome**（`check-agent-timeline-event-filter.cjs before|after`，1440×900 light，**无 API 拦截或响应改写**）：真实登录后使用 completed run `b0bb7221-030c-462e-9aa8-8601913bc191` 的 4 步和 21 条真实持久化事件。修后初始 21 行/`21 条`；搜索 `local_read_file` → `2 / 21 条`（#16,#17），范围 errors → `1 / 21 条`（#17），搜索 `does-not-exist` → `0 / 21 条` 并显示「没有匹配的事件」，清除 → 21 条且搜索为空/范围全部，tools → `8 / 21 条`（#10..#17）。当前活动仍为「执行成功」、状态块仍「已完成」，宽度 1440 无溢出，console/page errors 为空；**17/17 checks true**，日志 `check-agent-timeline-event-filter-after.log`、`agent-timeline-event-filter-after.json`，截图 `agent-timeline-event-filter-after-{initial,query,errors,empty,tools}-1440x900.png`。
- **修前**：同一探针临时 checkout 旧 `AgentTimelinePage.tsx` 与 CSS 后运行，初态无搜索框/范围/清除按钮，仍为 21 行 `21 条`；只有 fixture、初始全量、状态、宽度、无错误等 **8/17 项 true**，9 项 false（包含 `filterControlsArePresent`、三个文本/范围/空态检查、清除、步骤范围与活动不变检查）。日志 `check-agent-timeline-event-filter-before.log`、`agent-timeline-event-filter-before.json`，截图 `agent-timeline-event-filter-before-initial-1440x900.png`。恢复源码/CSS 后重跑 targeted；before 的 console/page errors 也为空。
- **自动化**：全量 `npm run -s test` → **80 files / 537 tests passed，5.76s**（`vitest-timeline-event-filter.log`）；`npm run -s typecheck` RC0（`typecheck-timeline-event-filter.log`，0 bytes）；`npm run -s build` RC0 **12.76s**（`desktop-build-timeline-event-filter.log`，既有大 chunk warning）。

**边界**：只改 Agent Timeline 的前端事件结果可见性，新增的是搜索/筛选控件，不新增或改动 API、服务端 q、SSE 顺序、权限或运行控制；筛选不持久化、不改变统计/当前活动、不实现回放，也不覆盖其它入口。真实 Chrome 用的是真实终态 run 与真实 21 条事件，非 >200 条压力测试；P2 仍未完成。

## 34. 第三十一轮：Agent Timeline 可按已加载事件顺序回放

Agent Timeline 的「执行事件」已可按关键词与范围筛选，但仍只能整表阅读。本轮复用 Team 看板回放的交互习惯，只对**当前已加载、当前筛选后的**事件做按 `aggregate_version` 排序的纯前端回放；不重新执行工具、不改变运行、SSE、统计、步骤或当前活动，也不持久化回放位置。

改动：

- `desktop/src/app/pages/AgentTimelinePage.tsx:58-70`：新增 `EventReplayState`（`active/index/playing/speed`）、速度 `1x/2x/4x` 与 `eventReplayDelay`（`max(200, round(900/speed))` ms）。`:324-404` 新增 `EventReplayBar`：未回放时显示说明与「回放事件」；回放中为 `role="group" aria-label="事件回放"`，显示「回放 i / total」及「上一步」「播放/暂停」「下一步」「1x/2x/4x」「退出回放」。
- `desktop/src/app/pages/AgentTimelinePage.tsx:688-746,832-849`：`DetailPanel` 的本地 `replay` 状态用 `filteredEvents` 的前缀 `slice(0, replayIndex+1)` 展示；启动从 #1 暂停进入，单步或自动播放到末条自动停，播放到末条后再次播放从 #1 开始；`eventFilterActive || replayActive` 走过滤空态；事件计数在回放中显示 `i / filtered 条`。`useLayoutEffect(...,[runId,eventQuery,eventScope])` 在筛选改变或换 Run 时退出回放；回放不改变以全量计算的 `currentActivity`、token 总量和步骤区。`desktop/src/herdr-15-agent-board.css:523-560` 增加响应式回放条与紧凑速度按钮。
- **测试**：`desktop/src/app/pages/AgentTimelinePage.test.tsx:503`「replays events step by step, auto-plays at the selected speed, and exits cleanly」用 fake timers 验证 3 条合成事件：回放初始 1 行 `1 / 3 条`、上一步禁用；下一步 2 行（含失败原因）、4x 播放后到 3 行且按钮变暂停；到末尾暂停/下一步禁用、上一步及退出回放恢复全量。`:579`「leaves replay mode when the filter changes and resets it after selecting another run」验证搜索 beta 后退出回放且展示筛选后的 2 条、清筛后再回放、换到新 Run 时不复用回放状态。旧源码 red **2 failed | 9 passed (11)**（`vitest-timeline-event-replay-before.log`，找不到「回放事件」）；修后 targeted **1 file / 11 tests passed**（`vitest-timeline-event-replay-targeted.log`）。
- **真实 Chrome**（`check-agent-timeline-event-replay.cjs before|after`，1440×900 light，**无 API 拦截或响应改写**）：真实登录、completed run `b0bb7221…` 的 4 步与 21 条真实事件。修后初始 21 行/`21 条`且有「回放事件」；进入回放 `1 / 21 条`（仅 #1，上一步禁用），下一步 `2 / 21 条`（#1,#2），4x 播放推进至 `3 / 21 条`且显示「暂停」，暂停后行数不再变，上一步回 `2 / 21 条`，退出恢复 21 行/`21 条`；搜索 `local_read_file` 后从筛选结果回放为 `1 / 2 条`（#16），再改搜 `does-not-exist` 会退出回放（`0 / 21 条`），清除筛选恢复 21 条。当前活动仍「执行成功」、步骤仍「4 步」、状态仍「已完成」，宽度 1440 无溢出、console/page errors 为空；**21/21 checks true**，日志 `check-agent-timeline-event-replay-after.log`、`agent-timeline-event-replay-after.json`，截图 `agent-timeline-event-replay-after-{initial,start,playing,filtered-replay,cleared}-1440x900.png`。
- **修前**：临时 checkout 旧 `AgentTimelinePage.tsx` 与 CSS（trap 恢复）后，初态无「回放事件」/回放分组但仍是 21 行；只有 fixture、初始全量、无回放控件、活动/步骤不变、状态、宽度、无错误等 **9/21 true**，12 项 false（包含回放按钮、首条前缀、步骤、播放、速度、暂停、退出、筛选回放）。日志 `check-agent-timeline-event-replay-before.log`、`agent-timeline-event-replay-before.json`，截图 `agent-timeline-event-replay-before-initial-1440x900.png`。
- **自动化**：全量 `npm run -s test` → **80 files / 539 tests passed，5.59s**（`vitest-timeline-event-replay.log`）；`npm run -s typecheck` RC0（`typecheck-timeline-event-replay.log`，0 bytes）；`npm run -s build` RC0 **12.92s**（`desktop-build-timeline-event-replay.log`，既有大 chunk warning）。

**边界**：回放只作用于 Agent Timeline 当前已加载（最多事件面板已有的后 200 条）且当前筛选后的事件，是前端展示状态；不会重跑工具/步骤、不改 API、SSE、权限、运行控制、统计或当前活动，不持久化、不支持回放其他 Run 或跨 Run 对比。筛选或换 Run 会退出回放；浏览器只验证真实终态 run 的 21 条，不是长运行或实时流压力。完整/持久化时间线回放、其它时间线和 P2 其余项仍未完成。

## 35. 第三十二轮：RunDetail 复用共享事件回放

第三十一轮只有 Agent Timeline 的执行事件支持回放；任务详情（RunDetail）的「执行事件」仍只能整表阅读。本轮把上一轮的本地回放状态与控件抽到共享 UI，并让 RunDetail 的已加载执行事件使用同一套回放；回放只是页面展示状态，不改运行、API、SSE、权限或运行控制。

改动：

- `desktop/src/app/ui/EventReplayBar.tsx:3-24,87`：新增共享 `EventReplayState`、`EVENT_REPLAY_SPEEDS`（`1x/2x/4x`）、`eventReplayDelay`（`max(200, round(900/speed))` ms）、`useEventReplay(total, resetKey)` 与 `EventReplayBar`。进入回放从 #1 暂停开始，可上一步/下一步、播放/暂停、切换速度、退出回放；播放到末条自动停，末尾再次播放从 #1 开始；`useLayoutEffect([resetKey])` 在换 Run 或筛选键变化时退出并归零。`desktop/src/app/ui/index.ts` 导出这些 API；`desktop/src/app/pages/AgentTimelinePage.tsx:20,683` 改用共享实现，原有筛选与回放行为保持（该页 11 个测试通过）。
- `desktop/src/app/pages/RunDetailPage.tsx:21,272-275,996-1014`：新增 `const eventReplay = useEventReplay(events.length, runId)` 与 `const displayedEvents = replayActive ? events.slice(0, replayIndex + 1) : events`。执行事件面板标题在回放中显示 `i / N 条`，无回放时维持原来的 `N 条 · #last`（无事件仍是「无记录」）；`TraceFeed` 前渲染 `EventReplayBar`，提示为「按当前事件逐步回放；不会改变运行状态。」。`TraceFeed` 的 entries 使用 `displayedEvents`，`GuidanceVerify`、事件/步骤统计和其它面板仍用全部 `events`；无事件时不显示回放，换 Run 时通过 resetKey 退出，退出回放时恢复全部。`desktop/src/herdr-15-agent-board.css` 只给新增 wrapper 补 `.run-detail-event-replay { padding-bottom: 0; }`，其余复用既有 `.agent-event-replay` 样式。
- **测试**：`desktop/src/app/pages/RunDetailPage.test.tsx:132`「replays loaded events step by step, auto-plays at the selected speed, and exits cleanly」用 fake timers 验证 3 条合成事件：回放初始 1 行 `1 / 3 条`、上一步禁用；下一步到 2/3 且含失败原因；4x 播放到 3/3 后按钮变暂停、到末尾暂停/下一步禁用；上一步回 2/3，退出恢复 3 条。`:208`「resets replay state after selecting another run」验证从 run-1 回放到下一步后换到 run-2（question「第二条运行」），回放分组消失、按钮回到「回放事件」并展示新 Run 的 3 条事件。旧源码 red **2 failed | 1 passed (3)**（`vitest-run-detail-event-replay-before.log`，两个新用例找不到「回放事件」）；修后加上 AgentTimelinePage 的 11 个测试为 **2 files / 14 tests passed**（`vitest-run-detail-event-replay-targeted.log`）。
- **真实 Chrome**（`check-run-detail-event-replay.cjs before|after`，1440×900 light，**无 API 拦截或响应改写**）：真实登录、真实 completed `b0bb7221-030c-462e-9aa8-8601913bc191`（4 steps、21 条真实事件）。修复后初始 21 行 / `21 条 · #21`，有「回放事件」与提示、无回放分组；启动后仅 #1、`1 / 21 条` 且上一步禁用；下一步 `2 / 21 条`（#1,#2）；4x 播放后推进到 `3 / 21 条`且显示「暂停」；暂停后 500ms 行数与计数不再变化；上一步回 `2 / 21 条`；退出恢复 21 行 / `21 条 · #21` 且分组消失、仍可再次开始回放。全程步骤仍「4 步」、状态仍「已完成」、宽度 1440 无溢出、console/page errors 为空；**18/18 checks true**，日志 `check-run-detail-event-replay-after.log`、JSON `run-detail-event-replay-after.json`，截图 `run-detail-event-replay-after-{initial,started,playing,exited}-1440x900.png`。
- **修前**：临时 checkout 旧 `RunDetailPage.tsx`、`AgentTimelinePage.tsx`、`ui/index.ts` 与 CSS（trap 恢复）后，初态仍 21 行 / `21 条 · #21` / 4 步 / 已完成，但只有「暂停跟随」按钮、没有回放按钮/分组/提示；**5/18 true**，13 项 false（回放按钮、提示、前1条、暂停/速度/回退/退出、状态保持等），console/page errors 为空。日志 `check-run-detail-event-replay-before.log`、JSON `run-detail-event-replay-before.json`，截图 `run-detail-event-replay-before-initial-1440x900.png`。
- **自动化**：全量 `npm run -s test` → **80 files / 541 tests passed，5.68s**（`vitest-run-detail-event-replay.log`）；`npm run -s typecheck` RC0（`typecheck-run-detail-event-replay.log`，0 bytes）；`npm run -s build` RC0 **12.86s**（`desktop-build-run-detail-event-replay.log`，既有大 chunk warning）。

**边界**：RunDetail 的回放只作用于当前已加载的执行事件（TraceFeed 本身仍显示最后 200 条）的前缀展示，不重新执行工具/步骤、不改 API、SSE、权限、运行控制或统计；不持久化回放位置，不支持跨 Run 对比，不覆盖其它时间线；换 Run 会退出回放。真实 Chrome 用 completed run 的真实 21 条事件，不是长运行/实时流压力测试；完整时间线回放与 P2 其余项仍未完成。

## 36. 第三十三轮：RunDetail 换 Run 时不再显示上一运行的 TaskControl 动作

RunDetail 原先把 `control`（TaskControl 快照）直接用于页头动作和暂停原因。同 view 切 run 时会保留组件 state；detail effect 会清空 detail 并把 loading 置 true，但 `control` 未随 runId 清空，所以 `getControlTask(runId)` 返回前，上一运行的「恢复运行」「取消任务」与暂停/待答提示仍显示在新运行页头。本轮只让渲染使用与当前 runId 匹配的控制快照，不改 API、SSE、权限或运行控制。

改动：

- `desktop/src/app/pages/RunDetailPage.tsx:278,538,564-574,624,629-639`：新增 `const currentControl = control?.id === runId ? control : null;`，注释说明不把旧 TaskControl 的动作落到新运行上。`controlStatus`、`取消任务`/`恢复运行` 条件、`暂停能力` 与 `等待回答` 均改用 `currentControl`；仍保留原 `control` state 与新请求逻辑，`getControlTask` 的 alive guard 未改。未改共享组件、其它页面、`api.ts` 或后端。
- **测试**：`desktop/src/app/pages/RunDetailPage.test.tsx:18-25,77-78,265` 增加 `getControlTask` hoisted mock（默认 reject 并在 afterEach 重置）；新用例 run-1 detail `failed` 且 control `waiting_approval`（有恢复/取消、暂停原因为「当前 Harness 不支持运行中暂停，请取消或等待完成」），rerender 到 run-2 的「第二条运行」且第二份 control 延迟 resolve：pending 时不应有「恢复运行」「取消任务」或旧暂停原因，resolve 为 succeeded 后也无旧动作。旧源码 red **1 failed | 3 passed**（`vitest-run-detail-stale-control-before.log`，`expected <button …(2)></button> to be null` at line 304）；修后本文件 **1 file / 4 tests passed**（`vitest-run-detail-stale-control-targeted.log`，1.22s）。
- **真实 Chrome**（`check-run-detail-stale-control.cjs before|after`，1440×900 light）：真实登录后先用 API 核验 fixture——源运行 `1e2e92c9-260f-4ad8-959b-98d84e6816f9` detail `failed` / control `waiting_approval`（真实带 恢复运行、取消任务），目标运行 `b0bb7221-030c-462e-9aa8-8601913bc191` detail `completed` / control `succeeded`。打开源运行，等 h1 以「请在这个工作树中实现本地计数器」开头且「恢复运行」出现；在同文档内改 hash 到目标（window marker 仍为 `same-document`，不是 reload）；`page.route` 只 gate 住第一个精确 `/api/task-control/tasks/<TARGET>` 请求（到达 1 次、pending 时仍 0 次 continue，之后原样 `route.continue()`，不改响应体）。修后 pending：目标问题「汇总今天的变更」、状态「已完成」、动作只剩「刷新」、暂停能力退回「当前 Harness 不支持运行中暂停」、无 loading placeholder；释放后动作仍无旧恢复/取消，暂停能力恢复为带「请取消或等待完成」的新 control 文案。**14/14 checks true**；console/page errors 都为空、宽度 1440 无溢出。修前临时 checkout 旧 `RunDetailPage.tsx`（trap 恢复）时 pending 仍有「取消任务」「恢复运行」和旧暂停原因，**11/14 true**，3 项 false（`pendingDoesNotKeepPreviousResume`、`pendingDoesNotKeepPreviousCancel`、`pendingDoesNotKeepPreviousPauseReason`）。日志/JSON `check-run-detail-stale-control-{before,after}.{log,json}`，截图 `run-detail-stale-control-{before,after}-{initial,pending,loaded}-1440x900.png`。
- **自动化**：全量 `npm run -s test` → **80 files / 542 tests passed，5.79s**（`vitest-run-detail-stale-control.log`）；`npm run -s typecheck` RC0（`typecheck-run-detail-stale-control.log`，0 bytes）；`npm run -s build` RC0 **12.94s**（`desktop-build-run-detail-stale-control.log`，既有大 chunk warning）。

**边界**：只按 `control.id === runId` 隐藏不匹配的 TaskControl 快照，不改 TaskControl 获取、API、SSE、权限或运行控制；同一 Run 的 detail/control 短暂不一致与真实 `pending_question` 状态未另做验证，也未覆盖其它页面的旧控制状态。浏览器用 source 的 `waiting_approval` 控制快照与 completed 目标的下一条真实 control 请求验证，不是 active 运行压力测试；P2 仍未完成。

## 37. 第三十四轮：Task Navigator 取满首批 100 条后继续按服务器 offset 取更早的根运行

真实登录账号的 `roots_only=true` 最近根运行有 101 条，但页面只取一次最多 100 条；点 4 次「显示更多」把已取回的 100 条本地展开完后，导航停在「100」，第 101 条更早的 `c59af9b2…`「只回复两个字：收到」不可达。这是 `limit=100` 的窗口截断，不是界面 20 条展开的问题。

改动：

- **后端**：`services/api/routers/agent.py` 的 `list_agent_runs` 新增 `offset: int = Query(default=0, ge=0)`；既有 `limit` 仍 `ge=1, le=100`。同创建时间下加 `r.id DESC` 作为次序键，查询使用 `LIMIT ? OFFSET ?`；不改 `q`/`roots_only` 的过滤、tenant/user scope、响应形状或权限。同步 `contracts/openapi/ipx-api-v1.json`（`export_openapi.py --check` up to date）。
- **API helper**：`desktop/src/app/pages/agent-command-center/api.ts` 的 `fetchActiveRootRuns(limit=20, query="", offset=0)` 只在 `offset > 0` 时附加 `&offset=N`；既有调用 URL 完全不变。
- **页面**：`AgentCommandCenterPage.tsx` 新增 `ROOT_SERVER_PAGE_SIZE=100` 和 `appendUniqueRoots`（按 run_id 去重）；根列表与搜索结果各自保存 cursor/hasMore。`loadRoots`/搜索成功后 cursor = 服务端返回长度，满 100 才 hasMore；深链接合并根时去掉 `.slice(0,100)`，避免丢掉正加载窗口的最后一条。点完「显示更多（还有 N 条）」耗尽已取回窗口后，按钮变「加载更多任务」，调用 `loadMoreRoots` 以当前 cursor 为 offset、沿用搜索 q 再取一页，成功后去重追加并把本地展开数加 20；加载中禁用按钮并显示「正在加载更多任务…」，失败以 `role=alert` 提示。「显示更多」的既有 20 条本地展开不变。
- **测试**：`tests/test_workbench_api.py` 新增 105 条根的分页用例（100+5、无重叠、覆盖 105、q 搜索同样分页、offset=200 空、offset=-1 422、首尾顺序）；`desktop/src/app/pages/agent-command-center/api.test.ts` 新增 query+offset URL 用例；`AgentCommandCenterPage.test.tsx` 新增 100 条无查询与 100 条搜索两例。旧源码 red：Vitest **3 failed | 24 passed (27)**、pytest **1 failed, 3 passed**；修后 targeted **2 files / 27 tests passed**、pytest **4 passed**。
- **真实 Chrome**（`check-task-navigator-paging.cjs before|after`，1440×900 light，无 API 拦截/响应改写）：先经真实 API 核验 101 条根分两页（100+1，第二页只有 `c59af9b2…`）。修后初始 20 行 / 导航计数 100；点 4 次「显示更多」后 100 行、导航 100、出现「加载更多任务」；点击后只发一次 `...roots_only=true&offset=100`，行数/计数/唯一短 ID 都变 101，最后一行是「只回复两个字：收到」`#c59af9b2`，按钮消失、无错误。**14/14 checks true**，console/page errors 为空、1440 无横向溢出（failedRequests 只有 StrictMode 的两次 `/api/health` `net::ERR_ABORTED`）。修前临时 checkout 旧前端两文件（trap 恢复）：100 行时没有「加载更多任务」，不请求 offset，仍为 100 行、无第 101 条——**10/14 checks**，4 项 false（`afterLocalWindowOffersServerLoadMore`、`offsetRequestUsesServerPaging`、`secondPageAddsTheOldestRoot`、`loadedRowsAreUnique`）。日志/JSON `check-task-navigator-paging-{before,after}.{log,json}`，截图 `task-navigator-paging-{before,after}-{initial,expanded,after-load-more}-1440x900.png`。
- **服务与验证**：本地 API 镜像不含工作区挂载，需 `docker compose -f deployments/compose/compose.yaml build api` 再 `up -d --no-deps api`；新 API 实测 `limit=100`→100、`offset=100`→1、`offset=200`→0。最终全量 **80 files / 545 tests passed，6.39s**、typecheck RC0、build **14.18s**（既有 >500k chunk warning），`pytest tests/test_workbench_api.py -q` **4 passed**。

**边界**：只给既有根运行列表增加可选 offset、稳定次序与 Task Navigator 的下一页按钮；不新增端点，不改 tenant/user scope、`q`/`roots_only` 语义、SSE、运行控制或权限。没有游标/总数/相关度排序，也没有改 20 条本地展开；未覆盖实时并发新增/删除下的分页一致性、深层反复加载失败恢复或 >100 搜索词的实际 Chrome 数据（搜索分页由组件测试覆盖）。P2 仍未完成。

## 38. 第三十五轮：Agent Timeline 与 RunDetail 的执行事件可按需展开原始载荷

执行事件此前只有一行摘要：`error` 在 RunDetail 被截到 100 字，`payload` 里的工具、路径、run_id 等原始字段都看不到；共享 `TraceFeed` 也没有事件详情交互。Agent Timeline 的 `EventsPanel` 和 RunDetail 的 `runDetailTraceEntry` 虽已拿到完整 `RunEventItem.payload`，却没有传给事件行。本轮只给共享 `TraceFeed` 增加 opt-in 的原始载荷详情，并在这两个入口传入 payload；不改 API、SSE、权限或运行控制。

改动：

- `desktop/src/app/ui/TraceFeed.tsx:29,63,78-82,116-117,151-177`：`TraceEntry` 新增可选 `payload?: unknown`；`TraceFeed` 新增 `expandedId`，若当前展开的事件已不在 entries（被筛选删掉）就自动清空；只有传入 payload 的行才显示 `.trace-event-toggle`（`查看 #N 事件详情`/`收起 #N 事件详情`，`aria-expanded`），展开区域 `.trace-event-detail` 是 `role="region"`、`aria-label="事件 #N 原始载荷"`，显示事件 ID、事件类型、「事件发生时的原始载荷」和 `JSON.stringify(entry.payload, null, 2)` 的 `<pre>`。同一时刻最多展开一行，事件行/计数、筛选、回放及其 `displayedEvents` 均不受影响。
- `desktop/src/app/pages/AgentTimelinePage.tsx:246` 与 `desktop/src/app/pages/runDetailTrace.ts:27`：把 `event.payload` 传给 `TraceEntry.payload`。`desktop/src/enterprise.css:701-761` 新增 `.trace-row.has-detail`、`.trace-event-toggle`、`.trace-event-detail`、`.trace-event-detail-meta`、`.trace-event-detail pre` 样式（详情独占一行，`white-space: pre-wrap` 与 `overflow-wrap: anywhere` 防止长串撑宽）。
- **测试**：`desktop/src/app/pages/AgentTimelinePage.test.tsx:646` 新增「展开事件的原始载荷，并在事件离开筛选结果时收起」：3 条合成事件中点 #2 的 region 含 evt-2、`execution.step.failed`、`"error": "boom"`、`"path": "README.md"`，按钮变「收起 #2 事件详情」且 `aria-expanded` 为 true；再开 #1 只保留 #1；搜索 beta 后 #1 离开结果时自动收起，清除筛选后仍折叠。`desktop/src/app/pages/RunDetailPage.test.tsx:316` 新增「展开单个事件的原始载荷而不改变事件列表」：点 #2 显示 evt-2 与 error，`.trace-row` 仍 3、计数仍 `3 条 · #3`，收起后 region 消失。旧源码 red（`vitest-timeline-event-detail-before.log`）→ **2 failed | 15 passed (17)**，两例都找不到「查看 #2 事件详情」按钮；修后两文件 **17 passed**（`vitest-timeline-event-detail-targeted.log`）。
- **真实 Chrome**（`check-timeline-event-detail.cjs before|after`，1440×900 light，无 API 拦截/响应改写）：真实 completed run `b0bb7221-030c-462e-9aa8-8601913bc191` 21 条事件 / 4 步 / terminal；#16 `execution.step.started`、#17 `execution.step.failed` 都是真实 `local_read_file`，其 `payload.error` 为 `argument 'path' is required`。Agent Timeline 初态 21 行、21 个「详情」入口、无展开；打开 #17 后 region 显示事件 ID、事件类型与完整原始载荷，切到 #16 时只有 #16 一条 region，收起后 0；再开 #17 后搜索 `does-not-exist` → 0 行并自动关闭，清除后 21 行仍折叠。RunDetail 同样 21 行 `21 条 · #21`，点 #17 出相同原始载荷，收起回原样。**after 21/21 checks true，before 9/21（12 项 false）**；两页 console/page errors 均为空，1440 无横向溢出。
- **自动化**：全量 `npm run -s test` → **80 files / 547 tests passed，5.97s**（`vitest-timeline-event-detail.log`）；`npm run -s typecheck` RC0（`typecheck-timeline-event-detail.log`，0 bytes）；`npm run -s build` RC0 **14.95s**（`desktop-build-timeline-event-detail.log`，既有 >500k chunk warning）。

**边界**：只给 `TraceFeed` 增加 opt-in 原始载荷展开/收起，并在 Agent Timeline、RunDetail 传入真实 payload；其它 TraceFeed 调用点（Command Center 的 ExecutionTimeline、ChangeReview）未传 payload，不显示按钮。未做复制按钮、JSON 搜索、原始事件重放或跨页链接，不改 API/SSE/权限/运行控制，不持久化展开状态；P2 仍未完成。

## 39. 第三十六轮：Inspector 的运行模型从真实 definition_snapshot 回退

真实 completed root `b0bb7221-030c-462e-9aa8-8601913bc191` 的 `/api/agent/runs/{id}` 没有扁平 `model` / `model_profile_name`，但持久化的 `definition_snapshot` JSON 带 `run_model: "deepseek-flash"`；Inspector 概览的「运行模型」原本只读扁平字段，因此显示「未提供」。这一轮只补读取已有快照字段的前端回退，不改 API、SSE、权限或运行控制。

改动：

- `desktop/src/app/pages/agent-command-center/types.ts:103`：`RunDetail` 新增可选 `definition_snapshot?: string | Record<string, unknown> | null`。
- `desktop/src/app/pages/agent-command-center/AgentInspector.tsx:187-190,330-331,716-735`：`runModel` 先取 trim 后的 `detail.model`，再取 `detail.model_profile_name`，两者都空才调用 `runModelFromDefinition(detail)`；helper 字符串会 `JSON.parse` 且 catch 失败，拒绝 null/数组/非对象，只接受 trim 后非空的 `run_model` 字符串。无值时仍显示 `<Missing />`，不从其它字段推断模型；扁平字段优先，坏 JSON 仍显示「未提供」。
- **测试**：`desktop/src/app/pages/agent-command-center/AgentInspector.test.tsx:267,284` 新增两例：① `definition_snapshot` 的 `run_model` 显示 `deepseek-flash`，且「运行模型」的 dd 不含 `.acc-missing`；② 扁平 `model:"flash-direct"` 优先于 `snapshot-model`，`{not-json` 与空白 `run_model` 仍显示「未提供」。旧源码 red（`vitest-inspector-run-model-before.log`）→ **1 failed | 8 passed (9)**，`Expected: "deepseek-flash" Received: "未提供"` at test:277；修后 `AgentInspector.test.tsx` **9 passed**（`vitest-inspector-run-model-targeted.log`）。
- **真实 Chrome**（`check-command-center-inspector-run-model.cjs before|after`，1440×900 light，无 API 拦截/响应改写）：真实 completed run `b0bb7221…`，question「汇总今天的变更」，`definition_snapshot` 是序列化 JSON string，`run_model="deepseek-flash"`，无顶层 `model`/`model_profile_name`，capability `harness=native`。**after 11/11 checks true**，Inspector 概览「运行模型 deepseek-flash」，无横向溢出、无 console/page errors；**before 9/11**（仅 `showsPersistedRunModel`、`noModelMissingPlaceholder` false，旧值「未提供」，missing title「运行记录未提供该字段」）。Harness native、1440 无溢出与无错误在修复前后均保持。
- **自动化**：全量 `npm run -s test` → **80 files / 549 tests passed，5.75s**（`vitest-inspector-run-model.log`）；`npm run -s typecheck` RC0（0 bytes，`typecheck-inspector-run-model.log`）；`npm run -s build` RC0 **12.76s**（`desktop-build-inspector-run-model.log`，既有 >500k chunk warning）。

**边界**：只让 Inspector 的「运行模型」回退读取 RunDetail 已有的 `definition_snapshot.run_model`；不改扁平字段优先级、不推断或补造模型，坏 JSON/空值仍显示「未提供」；不改 API/SSE/权限/运行控制，不覆盖 Inspector 其它数据（Memory/Skill 等）、其它页面或整页验收，P2 仍未完成。

## 40. 第三十七轮：Inspector 的结果页显示真实 verification_summary

真实 completed root `b0bb7221-030c-462e-9aa8-8601913bc191` 的 `/api/agent/runs/{id}` 返回 `verification_summary: "not_run"`（`AgentRunRecord.verification_summary`，运行时按步骤验证结果汇总 `not_run / passed / failed / mixed`），但 Inspector 的「结果」页只显示 answer，把这个真实字段漏掉了。本轮只补读取既有字段并显示，不新增 API、SSE、权限或运行控制。

改动：

- `desktop/src/app/pages/agent-command-center/types.ts:109`：`RunDetail` 新增可选 `verification_summary?: string | null`，注释说明它是收尾时按步骤验证结果汇总的 `passed / failed / mixed / not_run`。
- `desktop/src/app/pages/agent-command-center/AgentInspector.tsx:51-56,194,588-597,776-778`：新增 `VERIFICATION_SUMMARY_LABEL`（passed→通过、failed→未通过、mixed→部分通过、not_run→未运行）和 `verificationSummaryLabel`（未知值保留原文）。结果页签在 answer 前加 `dl.acc-kv` 的「验证摘要」行：metrics 加载中显示「…」，有值显示翻译后的摘要，缺字段显示 `<Missing title="运行详情未提供 verification_summary" />`；原有 answer 与 EmptyState 逻辑保留。
- **测试**：`desktop/src/app/pages/agent-command-center/AgentInspector.test.tsx:339,348,352` 新增 `AgentInspector verification summary` 两例：① 四种持久化值都显示对应中文；② 无字段显示「未提供」，未知值 `quorum_lost` 保留原文。旧源码 red（`vitest-inspector-verification-before.log`）→ **2 failed | 9 passed (11)**；修后 `AgentInspector.test.tsx` **11 passed**（`vitest-inspector-verification-targeted.log`）。
- **真实 Chrome**（`check-command-center-inspector-verification.cjs before|after`，1440×900 light，真实 login，**无 API 拦截/响应改写**）：真实 completed run 的 `verification_summary="not_run"`、4 个步骤、answer 651 字符；打开指挥中心深链，点 Inspector「结果」页签。**after 12/12 checks true**：显示「验证摘要 未运行」、字段 title 正确、missing title 为空、answer 仍在、状态「已完成」、当前页签「结果」、1440 无横向溢出、无 console/page errors；**before 9/12**（`verificationSummaryFieldIsPresent`、`showsNotRunVerificationSummary`、`noMissingVerificationPlaceholder` false，字段完全不存在），两阶段只有 `/api/health` 的 `net::ERR_ABORTED`。before 探针 rc=0（仅 after 失败时 exitCode=1）。
- **自动化**：全量 `npm run -s test` → **80 files / 551 tests passed，5.51s**（`vitest-inspector-verification.log`）；`npm run -s typecheck` RC0（0 bytes，`typecheck-inspector-verification.log`）；`npm run -s build` RC0 **12.61s**（`desktop-build-inspector-verification.log`，既有 >500k chunk warning）。`git diff --stat` 3 files changed，+81/−8。

**边界**：只让 Inspector 的「结果」页显示 RunDetail 已有的 `verification_summary` 并翻译四个已知值；未知值保留原文，缺字段仍显示「未提供」，不推断或补造验证结论。不改 API/SSE/权限或运行控制，不覆盖其它 Inspector 字段、其它页面或整页验收；P2 仍未完成。

## 41. 第三十八轮：RunDetail 的基本信息显示真实 Agent、模型、知识库与时间

真实 completed run `b0bb7221-030c-462e-9aa8-8601913bc191` 的 `/api/agent/runs/{id}` 没有扁平 `agent_name` / `model` / `model_profile_name`，但 `definition_snapshot` 有 `name: "Code Explorer"`、`run_model: "deepseek-flash"`，并返回真实 `knowledge_base_id`、`created_at` 与 `updated_at`。RunDetail 的「基本信息」与副标题此前固定显示「自动路由」「平台默认模型」「全部知识库」和 `fmtTime(null)`，把已有事实显示成了占位。本轮只改前端展示，不新增 API、SSE、权限或运行控制。

改动：

- `desktop/src/types.ts:117-139`：共享 `AgentRunDetail` 新增可选 `created_at`、`updated_at`、`definition_snapshot`（JSON 字符串或对象），并把 `knowledge_base_id` 改为 `string | null` 可选。
- 新增 `desktop/src/app/pages/agent-command-center/runDefinition.ts`：把 Inspector 原有的 snapshot 解析提取为 `runModelFromDefinition` / `runNameFromDefinition`，字符串先 `JSON.parse` 并 catch，拒绝 null、数组、非对象，只接受 trim 后的非空字符串；`AgentInspector.tsx` 复用该 helper，不再保留第二份解析。
- `desktop/src/app/pages/RunDetailPage.tsx`：Agent 依次用 snapshot.name → agent_id → 「未提供」；模型依次用扁平 model → model_profile_name → snapshot.run_model → 「未提供」；知识库显示真实 `knowledge_base_id`（无则「未提供」）；开始/更新用 `fmtTime(detail.created_at/updated_at)`。副标题使用真实 Agent、知识库 ID 前 8 位和创建时间；不再出现「自动路由 / 全部知识库 / —」。无值时不推断。
- **测试**：`desktop/src/app/pages/RunDetailPage.test.tsx` 末尾新增 `RunDetailPage basic information` 两例（从基本信息 dl 读取字段；explicit model 优先、model_profile_name 回退、坏 snapshot 不编造）：旧源码 red **2 failed | 5 passed (7)**（收到「平台默认模型」等），修后 targeted RunDetail + Inspector **18 passed**（`vitest-run-detail-basic-info-targeted.log`）。
- **真实 Chrome**（`check-run-detail-basic-info.cjs before|after`，1440×900 light，真实 login，**无 API 拦截/响应改写**）：真实 completed run `b0bb7221…`，真实 snapshot name Code Explorer / run_model deepseek-flash，KB id `179959b5-73b6-4aac-92c7-f43709983ae2`，4 个步骤。**after 14/14**：基本信息 Agent=Code Explorer、模型=deepseek-flash、知识库=完整 ID、开始/更新=「昨天 22:59」；副标题为 `b0bb7221 · Code Explorer · 179959b5 · 昨天 22:59`；无静态占位、运行 ID/步骤数未变、1440 无横向溢出、无 console/page errors；**before 6/14**（旧值「自动路由 / 平台默认模型 / —」）。两阶段无 console/page error；failedRequests 是 StrictMode/页面卸载清理产生的 2×`/api/health` 与 1×`/api/runs/b0bb…/events?after=0` 的 `net::ERR_ABORTED`（预期）。
- **自动化**：全量 `npm run -s test` → **80 files / 553 tests passed，5.96s**（`vitest-run-detail-basic-info.log`）；`npm run -s typecheck` RC0（0 bytes）；`npm run -s build` RC0 **12.76s**（既有 >500k chunk warning）。`git diff --stat` 4 files changed（+96/−23），另有新 helper 文件。

**边界**：只让 RunDetail 的「基本信息」与页头副标题显示真实 run detail 已有的 Agent（definition_snapshot.name 或 agent_id）、模型、知识库 ID 和创建/更新时间；不解析知识库名称、不新增请求，不改扁平模型字段优先语义、不推断默认值。不改 API、SSE、权限或运行控制，不覆盖其它页面字段或整页验收；P2 仍未完成。

## 42. 第三十九轮：Inspector 的事件页签可按需展开单条事件的真实原始载荷

Inspector 的「事件」页签此前只显示事件标签、摘要与耗时。事件记录已经带有真实 `entry.raw`，但无法看到 `execution.step.failed` 的原因或工具调用载荷。本轮复用第三十五轮抽出的 `EventPayloadDetail`，让 Inspector 的每条事件都按需展开真实 payload 并可收起；仅前端显示，不改 API、SSE、权限或运行控制。

改动：

- `desktop/src/app/ui/TraceFeed.tsx`：抽出并导出 `EventPayloadDetail`（props：`eventId`、`sequence?`、`type`、`payload: unknown`），继续使用共享的 `trace-event-detail` region（`aria-label`「事件 #N 原始载荷」）、事件 ID/类型元信息和 `JSON.stringify(payload, null, 2)` 展示；TraceFeed 自身改为使用该组件，原有的展开/收起行为不变。
- `desktop/src/app/ui/index.ts`：导出 `EventPayloadDetail` 与 `EventPayloadDetailProps`。
- `desktop/src/app/pages/agent-command-center/AgentInspector.tsx`：新增 `expandedEventKey`（`${entry.run_id}-${entry.sequence}`），每个事件行在原有摘要后增加「详情/收起」按钮（`aria-expanded`，`aria-label` 为「查看/收起 #N 事件详情」）；展开时显示真实 `entry.raw`。同一时刻只保留一个展开项；`useEffect` 在当前 `nodeEntries` 中找不到该 key 时清空，因此切换 Run、筛选或事件从当前列表消失再回来后不会保留旧展开。
- `desktop/src/enterprise.css`：补充 `.acc-event-detail .trace-event-toggle` 的小间距，并让 `.acc-event-list .trace-event-detail` 占满事件行内容宽度。
- **测试**：`desktop/src/app/pages/agent-command-center/AgentInspector.test.tsx` 末尾新增 `AgentInspector event payload details` 三例：打开一条真实载荷后按钮为「收起」且 `aria-expanded=true`；切到另一条时只剩一个详情；换 Run 后清空展开，旧事件重新出现在列表后仍保持折叠。旧源码 red **3 failed | 11 passed (14)**（找不到「查看 #2 事件详情」按钮），修后 targeted（AgentInspector + AgentTimeline + RunDetail）**3 files / 33 tests passed**（`vitest-inspector-event-detail-before.log`、`vitest-inspector-event-detail-targeted.log`）。
- **真实 Chrome**（`check-inspector-event-detail.cjs before|after`，1440×900 light，真实 login，真实 completed run `b0bb7221…` 的 21 条持久化事件，无 API 拦截/响应改写）：点 Inspector「事件」页签后，**after 14/14 checks true**：初态 21 行、0 详情、21 个详情按钮；点「查看 #17 事件详情」后只有 1 个 region「事件 #17 原始载荷」，含 `b0bb7221-030c-462e-9aa8-8601913bc191-17`、`execution.step.failed`、`"error": "argument 'path' is required"` 与 `"tool": "local_read_file"`；按钮变成「收起 #17 事件详情」；点「查看 #16 事件详情」后只剩 #16；点「收起 #16 事件详情」后 0 个详情、21 行仍在，所有状态 activeTab 仍为「事件」，1440 无横向溢出，console/page errors 为空。**before 8/14**：旧事件页签仍是 21 行、0 个详情按钮，打不开 #17/#16，其余 6 项为预期 false。两阶段无 console/page error，failedRequests 均为 StrictMode/页面卸载清理的 2×`/api/health` 的 `net::ERR_ABORTED`。截图：`inspector-event-detail-after-{initial,opened-17,switched-16,closed}-1440x900.png` 与 `inspector-event-detail-before-initial-1440x900.png`（after 的 opened-17 展开区已滚动到可见位置）。
- **自动化**：恢复源码后全量 `npm run -s test` → **80 files / 556 tests passed，6.15s**（`vitest-inspector-event-detail.log`）；`npm run -s typecheck` RC0（0 bytes，`typecheck-inspector-event-detail.log`）；`npm run -s build` RC0 **12.67s**（`desktop-build-inspector-event-detail.log`，既有 >500k chunk warning）。`git diff --stat`：5 files changed，225 insertions(+)、24 deletions(-)。

**边界**：只给 Inspector 的事件页签增加真实原始载荷的按需展开/收起，并把它共用的详情块从 TraceFeed 复用；不改 API、SSE、权限或运行控制，不持久化展开状态，不做载荷复制/搜索/重放，不覆盖其它页签、其它页面或完整 Inspector 验收；P2 仍未完成。

## 43. 第四十轮：Task Navigator 的历史任务搜索按相关度排序

Task Navigator 的 q 搜索此前只过滤、不排序：`services/api/routers/agent.py` 的 `ORDER BY r.created_at DESC, r.id DESC` 让任意更晚的 partial 命中排在更早的、问题以搜索词开头的任务之前；前端 `fetchActiveRootRuns` 又无条件按 `updated_at` 重排，使服务端顺序也无效。真实账号搜索「验收」有 36 个根，唯一的前缀任务 `daddb3d6…`「验收：本地计数器编程交付记录（B01/B02）」位于旧顺序索引 35，首屏 20 条看不到。本轮只改变既有 q 的结果顺序，不增加端点，不改变匹配范围、tenant/user scope、`roots_only`、权限、SSE 或运行控制。

改动：

- `services/api/routers/agent.py`：q 分支在参数化 `ILIKE` 的同一账号范围上加 `CASE` 排序：exact root id（0）→ root question 或 owning agent name 去空白后 exact（1）/prefix（2）→ question 或 agent name 原文 substring（3）→ root id prefix（4）/contains（5）→ 仅委派子运行命中（6）；同分仍 `r.created_at DESC, r.id DESC`。`prefix_pattern`、`contains_pattern` 均从已转义 keyword 生成，所有模式继续 `ESCAPE '\'` 并绑定参数；无 q 时不加 CASE，顺序与旧行为一致。`ORDER BY {rank_case + ', ' if rank_case else ''}r.created_at DESC, r.id DESC LIMIT ? OFFSET ?`，参数 `(*params, *rank_params, limit, offset)`。
- `desktop/src/app/pages/agent-command-center/api.ts`：注释说明 q 必须保留服务端相关度顺序；`fetchActiveRootRuns` 现在先 map/filter 成 `roots`，`if (text) return roots.slice(0, limit)`，仅在无 query 时按 `updated_at` 降序重排；分页 URL 只在 offset>0 时带 `&offset=`，既有 `q` 与 roots_only 范围不变。
- `contracts/openapi/ipx-api-v1.json`：q 参数说明更新为相关度优先，`python3 scripts/export_openapi.py` 后 415 paths，`--check` up to date。
- **测试**：`tests/test_workbench_api.py` 新增 3 例：exact > prefix（新的先于旧的）> partial（新的先于旧的）；Agent 名 exact 优先于更新问题的命中；直接命中优先于仅子运行命中。`desktop/src/app/pages/agent-command-center/api.test.ts` 新增 1 例：旧前端会把 newer partial 排前，现在必须保留服务端的 `[exact, partial]` 顺序。旧源码 red：pytest **3 failed, 4 passed（15.12s）**；Vitest **1 failed | 10 passed（11）**；修后 targeted pytest **7 passed（14.28s）**、Vitest api **11 passed**。
- **真实 Chrome**（`check-task-navigator-relevance.cjs before|after`，1440×900 light，真实 login，**无 API 拦截/响应改写**）：q=「验收」的真实 API 返回 36 个根，server new order 第一条是 `daddb3d6…`；**after 12/12 checks true**：搜索框为「验收」，`.acc-nav-count` 36、首屏 20 行，首行 title 为「验收：本地计数器编程交付记录（B01/B02）」、短 id `daddb3d6`，第二行 `d424c017`；请求为真实 `/api/agent/runs?limit=100&q=%E9%AA%8C%E6%94%B6&roots_only=true`（无 offset），1440 无横向溢出，console/page errors 为空。**before 9/12**：仅临时 checkout 旧 `api.ts`（服务端相关度两阶段均已生效；旧前端按 updated_at 重排），仍是 36 条/20 行，首行变为 `d424c017`、第二行 `c962da24`，前缀任务不在首 20 行；后 3 项为预期 false。两阶段 failedRequests 均只有 2×`/api/health` 的 `net::ERR_ABORTED`（StrictMode/卸载清理）。截图：`task-navigator-relevance-{after,before}-search-1440x900.png`；JSON: `task-navigator-relevance-{after,before}.json`。
- **自动化**：恢复源码后全量 `npm run -s test` → **80 files / 557 tests passed，5.56s**（`vitest-task-navigator-relevance.log`）；`npm run -s typecheck` RC0（0 bytes）；`npm run -s build` RC0 **12.37s**（既有 >500k chunk warning）。`git diff --stat`：5 files changed，204 insertions(+)、11 deletions(-)（含测试和 OpenAPI）。真 API 已通过 `docker compose -f deployments/compose/compose.yaml build api` + `up -d --no-deps api` 重建生效，q=验收 从旧首位 d424… 变为 daddb3d6… 第一。

**边界**：只重排既有 q 命中的根运行，不增加语义/向量或机器学习相关性，不改变搜索 scope、匹配字段、`roots_only`、`offset` 语义或权限；无 q 的最近任务仍按更新时间，`offset` 沿用同一相关度顺序但未另做并发或超 100 匹配的浏览器验证。P2 仍未完成。

## 44. 第四十一轮：事件流失败时明确提示并可重新连接

RunDetail 与 Agent Timeline 的 SSE 此前失败时没有手动恢复入口：RunDetail 只在页头显示「连接失败」，事件空态只打印错误文字；AgentTimeline 只看 `active && !terminal`，在自动重连尝试期间仍写着「实时刷新中」。另外，`runRealtimeLoop` 的错误回调在自动 `recover` 成功后没有清空先前的错误文案，即使事件已经补齐，页面仍可能保留旧的失败提示。

改动：

- `desktop/src/app/realtime/realtime.ts`：在 `source.recover` 成功后、终态判断前调用 `handlers.onError("")`，自动恢复成功后不再残留瞬时错误；循环、失败重试分类与运行控制没有改变。
- `desktop/src/app/pages/AgentTimelinePage.tsx`：`DetailPanel` 增加 `streamConnection`、`streamError` 与 `onReconnect`，由 AgentTimeline 传入 `runEvents.connection/error/reconnect`。`.agent-current-state` 依次区分「事件流连接失败」「正在重连事件流」「正在连接事件流」「实时刷新中」「事件流已结束」；只有 `failed` 时复用 `ErrorState`，标题为「事件流连接失败」，显示错误原因与「重新连接」按钮。
- `desktop/src/app/pages/RunDetailPage.tsx`：`connection === "failed"` 时在 `.detail-head` 后（`.detail-grid` 前）渲染同一个 `ErrorState`，显示失败原因并调用 `runEvents.reconnect`（「重新连接」）；已有事件时仍保留已加载的行，事件空态的失败文案也改为「事件流连接失败；重新连接后会重新读取执行事件。」。
- **测试**：RunDetail 增加 2 例（事件流失败保留已加载事件、显示 alert 并可重新连接；reconnecting 时页头「重连中」且不误报失败）；AgentTimeline 增加 2 例（failed 显示「事件流连接失败」、错误原因和重连按钮；running 运行在 reconnecting 时显示「正在重连事件流」而非「实时刷新中」）；realtime 增加 1 例（recover snapshot 成功后瞬时错误被清空、终态关闭）。旧源码 red：**4 failed | 29 passed（33）**；修后 targeted **33 passed**。
- **真实 Chrome**（`check-event-stream-recovery.cjs before|after`，1440×900 light，真实 login）：场景一在 RunDetail 对 completed run `b0bb7221…` 的真实 SSE 先拒绝两次（403），点击页面上的「重新连接」后才放行；after 看到「事件流连接失败」+ 失败原因 + 1 个「重新连接」按钮，点击后 1 次真实 SSE 成功，得到 21 行、`21 条 · #21`，页头变回「已结束」且 alert/按钮消失。场景二对真实 running root `467f9a37…`（5 条真实事件）的 SSE 在浏览器网络层全部 abort，而 TaskControl recovery JSON 仍返回 5 条；after 保持 `运行中`、显示 5 条真实事件，但当前状态是「正在重连事件流」、不再宣称「实时刷新中」且不显示失败 alert。**after 14/14 checks true，before 9/14**：旧源码的 RunDetail 没有 alert/重新连接按钮、点击前 allowed=0，AgentTimeline 仍写「实时刷新中」；before 的 5 项 false 为 `runDetailShowsConnectionFailure`、`runDetailOffersReconnectButton`、`runDetailManualReconnectLoadsTheRealStream`、`runDetailAfterReconnectShowsEndedWithoutFailure`、`timelineDoesNotClaimLiveWhileReconnecting`。两阶段 console/page errors：除测试注入的 2 条预期资源错误（403 与 `net::ERR_FAILED`）外，unexpected console errors 与 page errors 均为空；1440 无横向溢出。
- **自动化**：修后全量 `npm run -s test` → **80 files / 562 tests passed**（5.37s）；`npm run -s typecheck` RC0（0 bytes）；`npm run -s build` RC0 **12.76s**（既有 >500k chunk warning）。本刀不改 API/OpenAPI，Docs 与 summary 校验后提交。证据：`event-stream-recovery-after.json`、`event-stream-recovery-before.json`、`event-stream-recovery-run-detail-{after,before}-{failed,recovered}-1440x900.png`、`event-stream-recovery-agent-timeline-{after,before}-1440x900.png`。

**边界**：只给 Agent Timeline 与 RunDetail 的事件流失败状态补明确提示和手动重新连接，并清空自动恢复成功后的错误文案；不改 API、SSE 协议、权限或运行控制，Teams/Command Center/Change Review 的其它入口不纳入。探针的断流是浏览器层 abort 或 403，不是真实外网断开；重连由真实 `reconnect` + 真实 SSE 验证，未覆盖并发、长时间重试、其它页面或完整时间线重放。P2 仍未完成。

## 45. 第四十二轮：TeamsPage 的 Replay 事件流失败时保留回放区并可重新连接

TeamsPage 的 Replay 区此前在事件流失败时会把全部内容替换成一行裸错误（`eventsError` 的 `.muted-box`），没有共享错误态、原因标题或「重新连接」入口，自动重连时也没有可见说明。本轮复用已有的 `ErrorState` 与 `useRealtimeEvents.reconnect`，让失败原因、重试入口和已加载的回放事件都可读。

改动：

- `desktop/src/app/pages/TeamsPage.tsx`：移除 `eventsError`，增加 `eventsReconnecting = runEvents.connection === "reconnecting" || runEvents.connection === "polling"`。`failed` 时在 Replay 的 panel-body 中渲染共享 `ErrorState`（标题「事件流连接失败」、真实失败原因与「重新连接」按钮，按钮调用 `runEvents.reconnect`）；`reconnecting`/`polling` 时显示 `role="status"` 的「正在重连事件流」。已有 `.replay-event` 与回放控制保留，只有 `events.length === 0` 且非失败/重连时才显示原来的「该运行没有事件记录（可能是升级前创建的旧运行）」；`eventsLoading` 仍只覆盖 connecting/live。
- **测试**：`desktop/src/app/pages/TeamsPage.test.tsx` 的 realtime mock 改为可按每个测试设置 connection/error/reconnect。新增 2 例：① failed 时已加载的 2 个 `.replay-event` 仍可见，页面出现唯一 `role="alert"`，含「事件流连接失败」与「事件流 HTTP 403」原因，点击「重新连接」调用 `realtimeReconnect` 一次；② `reconnecting` 与 `polling` 时显示「正在重连事件流」且保留事件、不显示失败态，`closed` 且无事件时回原空记录提示。旧源码 red **2 failed | 4 passed (6)**，修后 targeted **6 passed**。
- **真实 Chrome**（`check-teams-event-stream-recovery.cjs before|after`，1440×900 light，真实 login）：使用真实 completed Team Run `ffd5ba95-bfa4-4bf1-919b-1859c7e34c53`，看板 1 个成功任务，真实 SSE 4 条事件（`execution.team.started`、`execution.team.task.started`、`execution.team.task.succeeded`、`execution.team.succeeded`）。仅门控 `/api/runs/{id}/events`：初始返回 403（detail `probe: team event stream access denied`），点击页面自己的「重新连接」后才把下一次真实 SSE 请求原样放行。after 显示 1 个 `role="alert"`：「事件流连接失败」、真实原因和 1 个「重新连接」按钮，`0 个事件 · #0`、无裸 muted 错误；点击后 `allowedStreams=1`，出现 4 行、`4 个事件 · #1`，首个 `team.started`、末个 `team.succeeded`，alert 和按钮消失。**after 13/13 checks true，before 6/13**：旧页只有 `probe: team event stream access denied` 的裸 `.muted-box`，alert/按钮为 0，未点击（allowed=0），恢复后仍为 0 行；before 的 7 项 false 是 `failedStreamShowsErrorState`、`failedStreamOffersReconnectButton`、`failedStreamDoesNotShowTheRawMutedError`、`manualReconnectLoadsAllFourRealEvents`、`recoveredReplayMatchesTheRealStream`、`recoveredFirstEventIsTheRealTeamStarted`、`recoveredLastEventIsTheRealTeamSucceeded`。两阶段 console errors 只有注入 403 的预期资源错误，unexpected console errors 与 page errors 均为空，1440 无横向溢出。
- **自动化**：修后全量 `npm run -s test` → **80 files / 564 tests passed**（4.79s），`npm run -s typecheck` RC0（0 bytes），`npm run -s build` RC0 **11.57s**（既有 >500k chunk warning）。本刀不改 API/OpenAPI；Docs 与 summary 校验后提交。证据：`teams-event-stream-recovery-{after,before}.json`、`teams-event-stream-recovery-{after,before}-{failed,recovered}-1440x900.png`、`check-teams-event-stream-recovery.cjs`。

**边界**：只给 TeamsPage 的 Replay 事件流失败状态补共享错误态、「重新连接」入口与自动重连提示，并保留已加载事件和控制条；不改 API、SSE 协议、权限或运行控制，Command Center、Change Review 不纳入。真实账号没有 running Team Run，Chrome 验证的是 completed Team Run 的「初始 403 → 点击重连 → 4 条真实事件恢复」；已有事件时断流的保留与 reconnecting/polling 文案由组件测试覆盖，未覆盖真实外网断开、并发重连或长时间重试。P2 仍未完成。

## 46. 第四十三轮：Agent 指挥中心的根与子运行事件流失败时可重新连接

Agent Command Center 的「执行时间线」在事件流失败时只有一条不可操作的 `.acc-timeline-note` 文字，连接标签也只取根流；子运行流失败会合并进错误文字，但页面没有手动重新订阅的入口，根流同样没有。本轮把失败改为可操作错误态，并让一次重新连接覆盖本页已订阅的根流和所有子流。

改动：

- `desktop/src/app/pages/AgentCommandCenterPage.tsx`：根流仍由页面的 `useRealtimeEvents` 驱动。新增 `childReconnectToken` 与 `reconnectStreams`：点击后调用 `stream.reconnect()` 并把 token 加一；`RunEventCollector` 新增 `reconnectToken`，用 `useRef` 记住挂载时的 token，只在之后的 token 变化时调用自己的 `stream.reconnect()`，其原有 `onUpdate(items, connection, error)` 不变。派生 `streamConnection`：根或任一已订阅子流有 `failed` 即为 `failed`；否则根或任一子流处于 `reconnecting`/`polling` 即为 `reconnecting`，其余沿用根流状态。顶栏连接标签和「执行时间线」连接标签都使用该聚合状态；`ExecutionTimeline` 接收 `connection={streamConnection}` 与 `onReconnect={reconnectStreams}`。选中子运行的 Inspector 仍使用 `selectedConnection`/`selectedStreamError`。
- `desktop/src/app/pages/agent-command-center/ExecutionTimeline.tsx`：`Props` 增加 `onReconnect`；错误提示从 `role="status"` 的 `<p>` 改为 `role="alert"` 的 `.acc-timeline-note` `div`，显示「事件连接异常：{error}。已收到的事件仍保留；重新连接会重新读取运行事件。」以及调用 `onReconnect` 的「重新连接」按钮。`error` 为空时不渲染。
- `desktop/src/enterprise.css`：`.acc-timeline-note` 改为可换行的 flex 行，文字 `span` 占满可伸缩空间，按钮 23px 高；未改变其它 `.acc-timeline-*` 布局。
- `desktop/src/app/pages/AgentCommandCenterPage.test.tsx`：加 2 例（17→19）：① 根流先送出一条真实事件再抛出带 status 403 的错误，已有事件仍可见，`role="alert"` 含原因、连接标签为「连接失败」，点击「重新连接」后 alert 消失、事件仍在且根流 `open` 次数从 1 变 2；② 子运行流也先送出一条自有事件再以 403 失败，已收到的事件仍可见、页面有 alert/「连接失败」/「重新连接」按钮，点击后 alert 消失、事件仍在且子流重新打开。旧源码 **2 failed | 17 passed (19)**，修后 targeted **19 passed**；全量 **80 files / 566 tests passed (5.50s)**、typecheck RC0（0 bytes）、build RC0 **12.01s**（仅既有 >500kB chunk warning）。
- **真实 Chrome**（`check-command-center-stream-recovery.cjs before|after`，1440×900 light）：实时运行中的根 `467f9a37-354b-4666-aac0-e5213db4099f`（「请只回复：hello」，Knowledge Assistant）有 5 条真实持久事件（`execution.run.started`、`guidance.trigger`、`execution.context.bill`、`execution.planner.selected`、`execution.context.snapshot`，terminal=false）。只门控 `/api/runs/{id}/events`：在用户点「重新连接」前返回 403（detail `probe: command center event stream access denied`），之后把下一次真实 SSE 原样放行。after 显示顶栏与时间线均「连接失败」、0 条事件、1 个 `role="alert"`（含真实原因与「重新连接」）和 1 个按钮；点击后 `allowedStreams=1`，5 行/`全部 Agent · 5 条`，5 个 `trace-type` 的原始 title 与真实事件顺序一致，连接变「实时」，alert/按钮消失，1440 无横向溢出。**after 14/14 checks true，before 8/14**：旧页只有 `role="status"` 的不可操作文字（alert/按钮为 0，`clickedReconnect=false`，`allowedStreams=0`，仍 0 行）；false 六项是 `failedShowsActionableErrorState`、`failedOffersReconnectButton`、`reconnectWasClicked`、`manualReconnectLoadsAllFiveRealEvents`、`recoveredEventTypesMatchTheRealStream`、`recoveredClearsTheErrorAndReconnectAction`。两阶段 console errors 只有注入 403 的预期资源错误（2×），page errors 与 unexpected console errors 均为空。证据：`command-center-stream-recovery-{after,before}.json`、`command-center-stream-recovery-{after,before}-{failed,recovered}-1440x900.png`、对应 vitest/typecheck/build 日志。

**边界**：只改 Agent Command Center 的执行时间线错误态、连接状态聚合与手动重新连接（根流及已挂载子流），并保留既有事件；不改 API、OpenAPI、SSE 协议、权限或运行控制。Chrome 用真实 running 根流验证「初始 403 → 点重连 → 5 条真实事件恢复」，已收到事件时断流的保留与子流重连由组件测试覆盖；未做浏览器级子流失败、Change Review 入口、真实外网断开、并发重连或长时重试。P2 仍未完成。


## 47. 第四十四轮：Agent Timeline 的运行头与最近运行列表显示真实元数据

Agent Timeline 的运行头原先只从最近运行列表的摘要读取 `agent_name`、`model`、`knowledge_base_name`，缺失就显示「自动路由 / 平台默认模型 / 全部知识库」。从显式链接打开不在最近 50 条列表中的运行（例如 running `467f9a37…`）时 `summary` 为空，但运行详情已经有真实的 `definition_snapshot.name`、`run_model` 与 `created_at`，旧页面却仍显示假默认值。

改动：

- `desktop/src/app/pages/AgentTimelinePage.tsx`：复用 `agent-command-center/runDefinition` 的 `runNameFromDefinition` / `runModelFromDefinition`。运行头的 Agent 依次取详情 definition snapshot name → 列表 summary agent_name → detail/summary agent_id →「未提供」；模型依次取 detail 扁平 model → model_profile_name → definition_snapshot.run_model → summary model → summary model_profile_name →「未提供」；知识库依次取 summary knowledge_base_name → detail knowledge_base_id → summary knowledge_base_id →「未提供」；时间优先 summary.created_at，其次 detail.created_at，有值时才用 fmtTime。最近运行列表的 agent_name 缺失也从「自动路由」改为「未提供」。未改 API、SSE、权限或运行控制。
- `desktop/src/app/pages/AgentTimelinePage.test.tsx`：基础 fixture 的摘要元数据改为真实的 `Knowledge Assistant` / `deepseek-flash` / `UX31 Seed`，不再把旧占位当作 fixture。新增两例：列表摘要缺少元数据时用详情 definition_snapshot 的 Knowledge Assistant / deepseek-flash 与 detail 的 kb-detail-5678，并断言页面不出现旧默认文案；列表与详情都没有元数据时，运行头与最近运行列表只显示「未提供」、不猜默认值。旧源码 **2 failed | 14 passed (16)**，修后 targeted **16 passed**；全量 **80 files / 568 tests passed**（4.81s），typecheck RC0（0 bytes）、build RC0 **11.31s**（仅既有 >500kB chunk warning）。恢复后 targeted 16 passed again。
- **真实 Chrome**（`check-timeline-run-metadata.cjs before|after`，1440×900 light，不拦截 API）：列表 `/api/agent/runs?limit=50` 不含 running `467f9a37-354b-4666-aac0-e5213db4099f`，其详情 status=running、definition_snapshot 为 Knowledge Assistant / deepseek-flash、knowledge_base_id=null。after 运行头显示 `467f9a37 · Knowledge Assistant · deepseek-flash · 未提供 · 12-14 22:42`，5 条真实事件可见，页面没有「自动路由 / 平台默认模型 / 全部知识库」；列表内 completed `b0bb7221…` 仍显示 `Code Explorer · deepseek-flash · UX31 Seed 20261214214551 · 昨天 22:59` 与 21 条事件。after **13/13**，before **8/13**：旧运行头显示 `467f9a37 · 自动路由 · 平台默认模型 · 全部知识库` 且没有创建时间；before 的 false 为 runningHeaderUsesSnapshotAgentName、runningHeaderUsesSnapshotModel、runningHeaderLabelsMissingKnowledgeBaseAsUnavailable、runningHeaderDropsAllOldPlaceholders、runningHeaderIncludesDetailCreatedTime。两阶段 console errors / page errors 均为空，1440 无横向溢出；failedRequests 只有健康检查与 strict-mode 切换运行的 `/api/runs/467…/events?after=0` abort。

**边界**：只让 Agent Timeline 的运行头与最近运行列表显示真实元数据、在摘要缺失时回退运行详情与 definition_snapshot，并把缺值显示为「未提供」而非猜测默认值；不改 API、SSE、权限或运行控制。Chrome 只验证列表外 running 详情回退与列表内 completed 现有元数据不回退，列表行真实缺值由组件测试覆盖，未覆盖其它页面、其它字段或整页验收，P2 仍未完成。


## 48. 第四十五轮：Activity、Agent Board 与 Tasks 在缺少运行元数据时显示「未提供」，名称缺失时回退真实 ID

此前 Activity 的活动摘要、Agent Board 的运行卡与任务中心的运行表把缺失的 Agent、知识库、模型显示成「自动路由 / 全部知识库 / 默认模型」；任务中心的「运行任务树」也把真实没有 `agent` 的 TaskControl 行写成「自动路由」。这些列表没有可用的服务端名称，只能展示真实 ID 或「未提供」。

改动：

- `desktop/src/app/pages/ActivityPage.tsx`：活动摘要的 Agent 依次取 `run.agent_name?.trim()` → `run.agent_id?.trim()` →「未提供」，步数仍来自真实 `step_count`。
- `desktop/src/app/pages/AgentBoardPage.tsx`：运行卡的 Agent 取 `run.agent_name?.trim()` → `run.agent_id?.trim()` →「未提供」；知识库取 `run.knowledge_base_name?.trim()` → `run.knowledge_base_id?.trim()` →「未提供」；模型取 `run.model?.trim()` → `run.model_profile_name?.trim()` →「未提供」。不再出现旧的三个默认占位。
- `desktop/src/app/pages/TasksPage.tsx`：运行表的 Agent 列取 `run.agent_name?.trim()` → `run.agent_id?.trim()` →「未提供」；「运行任务树」的 `.who` 取 `task.agent?.agent_name?.trim()` → `task.agent?.id?.trim()` →「未提供」。不改 API、SSE、权限或运行控制。
- 测试：新增 `desktop/src/app/pages/ActivityPage.test.tsx` 一例，并在 `AgentBoardPage.test.tsx`、`TasksPage.test.tsx` 各新增一例。旧源码 **3 failed | 7 passed (10)**；修后 targeted **10 passed**、恢复后 **10 passed**，全量 **81 files / 571 tests passed**（4.86s），typecheck RC0（0 bytes）、build RC0 **11.43s**（仅既有 >500kB chunk warning）。
- **真实 Chrome**（`check-activity-board-tasks-metadata.cjs before|after`，1440×900 light）：线上没有自然缺少 Agent 的 AgentRun，探针实取 `/api/agent/runs?limit=50` 后只清空一条真实运行 `ff5f8338-d02b-4584-b683-9a48872122cd` 的 nullable 元数据（其余运行、目录与 TaskControl 数据保持真实）；`/api/task-control/tasks?limit=50` 的 50 行原本都没有 `agent`，任务树缺 Agent 是真实数据。after **14/14**：Activity 20 行中首行显示 `未提供 · 11 步`，19 行保留真实 Agent；Agent Board 有 1 张卡为 `未提供 / 未提供 / 未提供`、没有旧默认占位、19 张卡仍有真实值；Tasks 运行表 20 行中只有 1 行「未提供」，任务树 10 行全部「未提供」。before **9/14**，5 个 false 为 activityShowsMissingAgentAsUnavailable、agentBoardShowsMissingAgentKnowledgeBaseAndModelAsUnavailable、agentBoardDropsAllOldPlaceholderMetadata、tasksRunListShowsUnavailableAgent、tasksTreeShowsEveryRealAgentlessTaskAsUnavailable（旧页出现「自动路由 · 11 步」、三个旧默认、任务表 1 行「自动路由」和任务树 10 行「自动路由」）。两阶段 console errors / page errors 均为空，1440 无横向溢出。

**边界**：只改这三个页面的 Agent/知识库/模型显示回退（真实名称 → 真实 ID →「未提供」）与任务树；不改 API、SSE、权限或运行控制。Chrome 用真实列表响应的受控缺值覆盖活动、看板、任务表以及天然缺 Agent 的任务树；没有自然缺 Agent 的 `/api/agent/runs` 数据，未覆盖其它页面、其它字段或整页验收，P2 仍未完成。

## 49. 第四十六轮：RunDetail 从已有事件与成本账本显示耗时、Token 和成本

RunDetail 的「基本信息」此前只有开始/更新时间与步骤数，没有运行耗时、Token 与成本；底部说明还称「Token、成本与生成文件需要运行明细接口提供额外字段，当前先展示已有数据。」实际上，运行详情已有的 created_at 与 updated_at 足以计算耗时，既有的运行事件摘要接口已经返回 `execution.usage.reported` 的 `payload.prompt_tokens` 与 `payload.completion_tokens`，成本账本也可以按 `agent_run_id` 汇总；不需要新增接口，更不应把没有记录显示成 0。

改动：

- `desktop/src/app/pages/RunDetailPage.tsx`：在「基本信息」新增「耗时 / Token / 成本」三行。耗时取 `fmtDuration(detail.created_at, detail.updated_at)`（无值或异常时显示「未提供」）；Token 优先汇总当前已加载事件中 `execution.usage.reported` 的 prompt + completion，否则使用 `/runs/{id}/events?format=json&after=0&limit=500` 的既有摘要；成本取 `/costs?limit=500` 中按 `agent_run_id` 归集的合计并以 4 位小数显示。两个辅助来源在独立的 AbortController effect 中经 `Promise.allSettled` 加载，任一失败不影响运行详情，并明确显示「部分指标不可用：Token、成本」；加载时显示「…」，无数据时显示「未提供」。刷新详情会同时重拉指标，实时事件里新到的 usage 也会追加到 Token；不修改 API、SSE、权限或运行控制。
- `desktop/src/app/pages/RunDetailPage.test.tsx`：为新请求补默认 mock，并新增四个回归测试：两类 usage 合计 2,300、按当前 run 过滤成本后为 $0.0135、9.5s 耗时并带 signal；缺失数据不显示 0；实时事件新增 usage 会追加 Token；辅助来源失败时保留详情并说明哪项不可用。旧源码 **4 failed | 9 passed (13)**，修后 targeted **13 passed**、恢复后 **13 passed**，全量 **81 files / 575 tests passed**（4.70s），typecheck RC0（0 bytes）、build RC0 **11.53s**（仅既有 >500kB chunk warning）。
- **真实 Chrome**（`check-run-detail-metrics.cjs before|after`，1440×900 light）：真实 completed run `b0bb7221-030c-462e-9aa8-8601913bc191` 有 21 条事件但自然没有 usage 事件、成本账本也确实是空的；after 显示「耗时 9.0s / Token 未提供 / 成本 未提供」且其余基本信息不变。受控场景只在 `/api/runs/{id}/events?format=json` 的响应中追加两个 `execution.usage.reported`（1,200+300、800+0），并在 `/api/costs?limit=500` 追加两条属于本 run 的成本行（0.0123、0.0012）及一条其它 run 的行；详情和 SSE 仍取真实接口。after 受控显示 Token **2,300**、成本 **$0.0135**，耗时仍为 9.0s。after **12/12**、before **5/12**（旧页没有三行，说明仍称需要运行明细接口，也没有发出这两个只读请求）；两阶段 console/page errors 均为空，1440 无横向溢出。

**边界**：只改 RunDetail 的指标展示与说明；不改 API/OpenAPI、SSE、权限或运行控制。Chrome 用真实无 usage/无成本记录验证「未提供」与真实耗时；有记录的 Token 与成本由只改两个只读响应的受控探针验证，没有自然账本数据，未覆盖其它页面、其它字段或整页验收，P2 仍未完成。



## 50. 第四十七轮：Change Review 的手动重新连接保留已收到事件并从最后 sequence 续传

Change Review 的「Reviewer 执行轨迹」在事件流失败时已有共享错误态与「重新连接」按钮，并写着「事件按服务端 sequence 去重；断线后从已收到的最大 sequence 续传，不会重复显示。」但手动重连复用了通用 hook 的默认语义：重连会清空已收到的事件、把游标归零，再从 `after=0` 重新读取；重连的那段时间轨迹会先消失。本轮给共享实时层增加可选的续传能力，并只让 Change Review 的共享事件 hook 启用它。

改动：

- `desktop/src/app/realtime/realtime.ts`：`runRealtimeLoop` 增加可选 `resume?: RealtimeResume`（`cursor?: number; seen?: Iterable<RealtimeKey>`），循环的初始游标和已见业务键集合从该起点恢复；不传时行为与从前一致。自动重试仍由原来的 `shouldRetry`/`retryDelayMs` 决定，没有新增网络请求或改变 SSE 协议。
- `desktop/src/app/realtime/useRealtimeEvents.ts`：新增 `RealtimeOptions`，其中 `resumeOnReconnect` 默认 `false`。手动 `reconnect()` 在启用时记下当前 attempt、source key、已收游标与已展示事件的业务键；同 key/同次 attempt 的订阅从该游标及已见键恢复，并保留 `items`；仍会清除错误、重建连接并重新进入连接流程。未启用时继续清空事件、从 0 开始；source key 变化、禁用或初次挂载时清空。清理 effect 仍中断旧请求。
- `desktop/src/app/change-review-events.tsx`：`useChangeReviewEventStream` 传 `{ enabled, resumeOnReconnect: true }`，因此 Reviewer 执行轨迹等 Change Review 入口的手动重连会保留已收到事件，并从最后已收 sequence 续传。
- 测试：新增 `desktop/src/app/realtime/useRealtimeEvents.test.tsx`（opt-in 时手动重连续传并去重、默认语义仍重置）与 `desktop/src/app/change-review-events.stream.test.tsx`（Change Review hook 的重连请求从 after=2 继续、已加载事件不丢失）。旧源码 red **1 failed**（首个 stream 测试期望 `[1,2]` 得到 `[]`），修后 targeted **4 files / 18 tests passed**，恢复后最终 targeted **2 files / 3 tests passed**；全量 **83 files / 578 tests passed**（4.61s），typecheck RC0（0 bytes）、build RC0 **11.66s**（仅既有 >500kB chunk warning）。
- **真实 Chrome**（`check-change-review-stream-resume.cjs before|after`，1440×900 light）：当前租户自然没有 Change Review 会话，因此会话、代理、发现、冲突、成本、决策运行与事件流全部用接口契约形状的受控 fixture（并非真实 Change Review 数据）。事件流先返回 two real-shape frames（`execution.step.started`、`execution.step.succeeded`）后断流；自动请求 `after=2` 收到受控 403 触发错误态；点击「重新连接」后先把续传请求挂起（gate），after 仍显示「实时事件（2）/连接中」和两条已收事件、错误消失，放行后请求 `after=2` 返回重复的 seq 2 与新的 seq 3，最终显示 3 条事件且「已结束」。**after 15/15**（请求顺序 `warm:0,warm:0,denied:2,resume:2`）；**before 13/15**（false 为 `reconnectRequestResumesAfterLastSequence`、`duringResumeKeepsTheTwoReceivedEvents`；旧版重连瞬间「实时事件（0）」且请求 `after=0`，放行后才重新出现 3 行）。两阶段 console 只有两条预期 403 资源错误、page errors 为空、1440 无横向溢出。

**边界**：仅给共享实时层新增默认关闭的 `resumeOnReconnect`，由 Change Review 的共享事件 hook 启用；不改 API/OpenAPI、SSE 协议、权限、运行控制或自动重试语义，其它页面默认的手动重连仍会清空事件并从 0 开始。Chrome 用完全受控的 Change Review 会话与事件流（租户没有该会话），不是真实外网断流验证，也没有覆盖 Change Review 的会话页/其它入口、其它页面或整页验收，P2 仍未完成。

## 51. 第四十八轮：Agent Lens 的 Run 上下文快照按真实响应包装加载并展示元数据条目

Agent Lens 的「Run 上下文快照」此前把 `GET /api/agent/runs/{id}/context-snapshots` 的返回值当裸数组：`const rows = await client.request<Snapshot[]>(...)`，随后 `snapshots.map(...)`。真实接口返回 `{run_id, snapshots, count}`，所以对有快照的 Run 点击「加载快照」时，`snapshots.map is not a function` 会直接让整个应用进入「界面启动失败」；旧组件测试只 mock 了裸数组 `[]`，没有覆盖这个真实契约。

本轮只改这一个响应适配：

- `desktop/src/app/pages/AgentLensPage.tsx`：`loadSnapshots` 接受 `Snapshot[] | SnapshotList`，真实对象取 `payload.snapshots`，旧数组仍兼容；其它形状抛出「上下文快照响应格式无效」，不再把任意对象当空列表。列表行、detail URL、条目渲染与权限边界不变。
- `desktop/src/app/pages/AgentLensPage.test.tsx`：空列表 mock 改为真实 `{run_id, snapshots, count}` 包装；新增一例用真实包装加载一个快照、显示阶段/attempt/Token/预算与条目计数，点击快照后按 detail URL 取回并显示 `content_retained:false` 的六条元数据。旧源码 red **2 failed | 1 passed (3)**（`TypeError: snapshots.map is not a function`）；修后 targeted **3 passed**，恢复后 **3 passed**；全量 **83 files / 579 tests passed**（4.94s），typecheck RC0（0 bytes）、build RC0 **11.76s**（仅有既有 >500kB chunk warning）。
- **真实 Chrome**（`check-agent-lens-snapshot.cjs before|after`，1440×900 light，无拦截、纯真实 API）：真实 completed run `b0bb7221-030c-462e-9aa8-8601913bc191` 的 `/context-snapshots` 返回对象 `count=1`，snapshot `8fff6b28-39d3-46fb-b683-0d4b07566102` 为 `answer_after_tools · #1`、1,014/13,312 tokens、`6 included · 0 omitted`。after 点「加载快照」出现该行；点整行加载详情显示 `deepseek-flash / model_request / chars_per_model`、`context 16384 · output 2048 · included 6 · omitted 0`，六张元数据卡的 kinds 依次为 `convention, retrieval, retrieval, fact, skill, guidance`，每张都写明「正文未保留或已过保留期，仅保留元信息。」，没有伪造正文或 `.cw-content`。**after 15/15**；**before 4/15**（点击后 `TypeError: snapshots.map is not a function`、错误边界「界面启动失败」、无快照行/详情，page/console errors 均记录该错误；列表请求仍 200）。after 的 page/console errors 为空、1440 无横向溢出。仅覆盖有快照 Run 的列表/详情；未新增空态或分页验证，也不把租户记忆当作 per-run 快照；P2 仍未完成。

## 52. 第四十九轮：Inspector 的 Memory 概览与上下文快照读取同一 Run 的最新上下文快照

- 问题：`AgentInspector.tsx` 的概览 Memory 与上下文「Memory 快照」此前都只显示「未提供」，title 仍是「当前 API 尚未按运行返回 Memory 快照」。实际上同一 Run 已有只读的 `/api/agent/runs/{id}/context-snapshots` 列表（真实包装 `{run_id, snapshots, count}`）和 detail（`items` / `content_retained`），第48轮 Agent Lens 已经用它；Inspector 只是没有接入。
- 实现：`desktop/src/app/pages/agent-command-center/types.ts` 增加 `RunContextSnapshot` / `RunContextSnapshotItem` 与 `RunMetrics.contextSnapshots: RunContextSnapshot[] | null`；`api.ts` 新增 `fetchRunContextSnapshots(runId)`，兼容既有数组包装，按 `created_at` 排序后再取最新快照的 detail，空列表返回 `[]`，响应非数组抛出「上下文快照响应格式无效」；`fetchRunMetrics` 将其作为第五个 allSettled 源，失败时汇总为「部分指标不可用：上下文快照」并返回 `null`。`AgentInspector.tsx` 取最新快照中 `kind === "memory"`、`label === "memories"` 或 `label === "preferences"` 的条目，把 `included/partial/omitted/blocked` 显示为「已纳入/部分纳入/已省略/已拦截」，并带 `上下文快照 · phase · #attempt` 小字；加载时显示「…」，失败、无快照、无记忆分区分别用真实原因作为 title 显示「未提供」。概况 Memory 与上下文「Memory 快照」都用同一值；不改 API、SSE、权限、运行控制或样式，不显示正文。
- 测试：`AgentInspector.test.tsx` 增加 2 例（最新快照、旧标记及缺值），`api.test.ts` 增加 2 例（真实包装、排序与 detail、失败降级）；先对旧代码得 **4 failed | 25 passed (29)**；实现后 targeted **29 passed**，恢复后 **29 passed**，全量 **83 files / 583 tests passed**（5.22s），typecheck RC0、build RC0 **11.82s**（仅既有 >500kB warning）。
- **真实 Chrome**（`check-inspector-memory-snapshot.cjs before|after`，1440×900 light，无拦截、纯真实 API）：真实 completed run `b0bb7221-030c-462e-9aa8-8601913bc191` 的最新快照 `8fff6b28…`（answer_after_tools / #1）有 6 条元数据，其中 `label: "preferences", status: "included"`；after 概览与上下文均显示「已纳入」及快照阶段，旧占位和 title 均消失，记录真实 list/detail 请求，14/14；旧版两处都是「未提供」并保留旧 title，且没有发出快照请求，7/14；console/page errors 皆空、1440 无横向溢出。没有改响应或网络拦截；未验证带真实 `kind: "memory"` 的租户数据，也不把 preferences 当正文。P2 仍未完成。

## 53. 第五十轮：共享事件汇总按 next_after 翻页，Inspector 事件数与 RunDetail Token 不再止于 500 条

- 问题：`fetchRunEventSummary` 只读取 `/runs/{id}/events?format=json&after=0&limit=500` 第一页，直接遍历该页并返回 `eventCount: events.length`。运行超过 500 条事件时，AgentInspector「事件」页签的事件数与 RunDetail「基本信息」的 Token 都会少算；后端已有 `next_after` 分页契约，AgentTimeline/RunDetail 自己的终态事件恢复也已在用。
- 实现：`desktop/src/app/pages/agent-command-center/api.ts` 的 `fetchRunEventSummary` 从 `after=0&limit=500` 开始按服务端 `next_after` 循环请求，累计每页的 `execution.usage.reported` prompt + completion 与事件数。无 `next_after` 时用最后一个事件的整数 `sequence` 兜底；空页、缺失/非有限或 `next_after <= after` 的错误游标立即停止，避免无限翻页。仍保持跨页都无 usage 时返回 `null` 而不是 0，并把 AbortSignal 传给每一页。改动只在前端共享汇总函数，不改 API、SSE、权限或运行控制。
- 测试：`src/app/pages/agent-command-center/api.test.ts` 新增 3 例（500 条第一页 + 2 条第二页 + 空终止页的 Token/事件数/请求序列/信号；跨页无 usage 保持 null；不前进的 next_after 只请求一次并保留用量）。旧代码 `2 failed | 14 passed (16)`，修后 targeted 16 passed，恢复后 16 passed；全量 **83 files / 586 tests passed**（5.29s），typecheck RC0，build RC0 **11.70s**（仅既有 >500kB warning）。
- **受控 Chrome 证据**（`check-event-summary-pagination.cjs before|after`，1440×900 light）：真实 run `b0bb7221-030c-462e-9aa8-8601913bc191` 仅 21 条事件、无 usage，RunDetail Token 仍为「未提供」，Inspector 事件数 21。再只替换只读 `/api/runs/{id}/events?format=json&after=*&limit=500` 的分页响应：第 1 页 500 条含 usage 1200+300；第 2 页 2 条含 800+0、next_after=502；after=502 空页；返回的 detail、SSE、成本等仍走真实 API。after 请求 after=0、500、502，RunDetail 显示 `2,300`，Inspector 事件数显示 `502`，15/15；before 只请求 after=0，两个界面分别为 `1,500` 与 `500`，8/15。pageErrors/consoleErrors 空、1440 无横向溢出，截图各在 4 个视角留存（真实/受控 × RunDetail/Inspector）。
- 边界：本轮仅覆盖共享事件汇总的分页读取；不新增或修改服务端契约、SSE、权限或运行控制。真实租户选中的 run 只有 21 条事件，超 500 条的部分由只读响应受控多页载荷验证，不能替代大规模真实运行压力验收；其它事件消费者与整页验收仍未完成，P2 仍未完成。

## 54. 第五十一轮：工作区历史对话重开时按 next_after 翻完 Run 事件，补全过程、最终用量与上下文回执

`desktop/src/app/pages/workspace/useChatPanelHistory.ts` 的 `loadConversation` 之前对每个有 `runId` 的最近历史回合只请求 `/runs/{id}/events?format=json&after=0&limit=500` 的一页，直接把该页 events 交给 process、usage 与上下文回执解析。运行超过 500 条事件时，后面的步骤完成、最终 usage 与 `execution.context.bill` 不会显示：对话里可能停在「执行中」、显示第一页的中间用量，上下文「实际使用」仍为空或旧值。

本轮新增 `desktop/src/app/pages/workspace/chat-history-events.ts` 的 `loadCompleteRunEvents(runId)`：从 `after=0` 起每页仍取 500 条，把所有页的 events 依序合并；当页为空，或 `next_after` 缺失/非有限、或 `next_after<=after` 时停止，防止死循环。`useChatPanelHistory.ts` 的最近 8 个历史 Run 在 `Promise.allSettled` 中改调该 helper，仍按请求 token 与 `turn.runId` 对应当前会话/当前回合，不改变其它数据源和请求态隔离。

新增 `useChatPanelHistory.test.tsx` 3 例（跨页全量回放并合计、next_after 不前进时停在本页、next_after 重复当前游标时不额外请求）。旧实现 2 failed | 1 passed；修后 targeted 3 passed，typecheck 通过，全量 84 files / 589 tests，build 11.92s。Chrome 在 1440×900 light 下读取真实会话 `640d4211…`（run `3f3bfeff…`，真实 24 事件、无 usage），再只对只读 events 响应提供两页受控 JSON（after=0 给 step started 与中间 usage，after=500 给 step succeeded、最终 usage 与 context bill）：after 发起 after=0,500，显示 `final-model`、`1800 + 400 tokens`、已完成步骤与上下文 2048/8192/1800 tokens（20/20）；旧实现只请求 after=0，显示 `first-model`、`1200 + 300 tokens`、执行中步骤且上下文为空（9/20）。页面错误与控制台错误为空，无 1440 横向溢出。

边界：只改历史对话重新打开时的 Run 事件读取，不改 API、SSE、权限、运行控制或其它页面；仍有 `useChatPanelStream` 的轮询在 completed 时可能未翻完事件页、审批轮询只取 200 条的问题未在本轮处理；真实会话不触发 >500 条分页，浏览器用真实列表/详情与受控只读 events 响应验证，未覆盖实时重连、大规模运行或整页验收，P2 仍未完成。

## 55. 第五十二轮：工作区聊天流缺少终态帧时，轮询读完事件分页后收尾，审批等待轮询也读取完整事件

- 问题：`desktop/src/app/pages/workspace/useChatPanelStream.ts` 的 `pollRunCompletion` 每轮按 `after` 取 200 条事件并累计 usage，但详情状态已经 completed/failed/cancelled/waiting_approval/waiting_input 时会立即 finish/return；当次事件页仍有 `next_after` 时不再请求下一页，步骤可能停在「执行中」、用量停在中间值。审批等待轮询原先固定 `after=0&limit=200`，超过 200 条 events 时同样只读第一页。
- 实现：`chat-history-events.ts` 的 `loadCompleteRunEvents(runId, startAfter = 0)` 支持从已读游标续读；`pollRunCompletion` 在详情进入上述终态后、finish/return 前按 `after` 调它读完剩余页，更新同一 token 的 collected、process 与 usage，再走原完成/失败分支；读取失败会被捕获，不阻止状态收尾。审批轮询改用该 helper 读取完整事件，仍只在 `eventsResult.value` 有内容时 patch。没有改 API、SSE、权限、运行控制或消息展示结构。
- 测试：`useChatPanelStream.test.tsx` 新增 2 例（completed 后按 after=0/200 读完再 finish；waiting_approval 轮询按 after=0/500 读完）。旧实现 `2 failed`，修后 targeted 2 passed、恢复后 2 passed；全量 **85 files / 591 tests passed**（4.81s），typecheck RC0，build RC0 **11.60s**（仅既有 >500kB chunk warning）。
- **受控 Chrome 证据**（`check-chat-stream-polling.cjs before|after`，1440×900 light）：先打开真实会话 `640d4211…` 和 run `3f3bfeff…`；受控阶段只拦截工作区提问的 `POST /api/knowledge-bases/{kbId}/agent/stream`（带知识库时使用该路径）以及无知识库路径 `/api/agent/chat/stream`，返回只带 run id、没有终态帧的 SSE；随后该 run 的 detail、events 与 model-calls 也只返回受控响应。第 1 页 `after=0&limit=200` 给 step started + `first-model 1200/300`、`next_after=200`；第 2 页 `after=200&limit=500` 给 step succeeded + `final-model 1800/400`、`next_after=null`。after 请求 after 0/200，显示已完成步骤和 `final-model 1800 + 400 tokens`（16/16）；before 只请求 after=0，显示执行中步骤和 `first-model 1200 + 300 tokens`（9/16）。console/page errors 空，1440 无横向溢出。第一次探针漏掉知识库 stream 路径，在真实对话 `640d4211…` 产生了一次测试问答（run `a9b49f50…`）；已删除该 run 的数据库关联行并把会话恢复为原来的 2 条消息与 `updated_at`，随后同时拦截两条 stream 路径重跑。真实历史对话/会话列表不做改动。
- 边界：只改工作区聊天终态轮询与审批等待轮询的事件分页，自动重试、SSE 解析行为保持原样；不改 API、SSE 协议、权限或运行控制，不覆盖真实断网、延迟多轮审批、所有聊天流入口或整页验收，P2 仍未完成。

## 56. 第五十三轮：成本账本按 execution_id 归集，四页不再把 agent_run_id 误当运行归属

**问题**：运行时写入的成本账本同时记录 `execution_id` 与 `agent_run_id`，但 Agent 运行的模型调用把 `execution_id` 写成 Run ID、`agent_run_id` 写成另一次 Agent 执行的 ID，通常为空；审查者路径还可能把两者分开。`fetchRunCost` 原先读取未过滤的 `/costs?limit=500` 后只保留 `agent_run_id === runId` 的行，Agent Timeline 与 Agent Board 的 `costByRun` 也按 `agent_run_id` 聚合，RunDetail / Inspector 的提示更把这当成了归集依据。于是真实 Agent Run 的成本可能被错误显示为「未提供」，或者把只在该字段上出现的其它执行金额算进来；账本的归属键应是后端已有的 `execution_id`。

**实现**：`fetchRunCost` 请求改为 `/costs?execution_id=${encodeURIComponent(runId)}&limit=500`，收到响应后再按 `String(row.execution_id ?? "") === runId` 复核，兼顾尚未支持筛选的旧服务端；无匹配仍返回 `null`，无记录仍显示「未提供」而不是 0。`desktop/src/app/pages/AgentTimelinePage.tsx` 与 `AgentBoardPage.tsx` 的 `costByRun`、以及按当前 Run 过滤成本的逻辑都改用 `execution_id`。`RunDetailPage.tsx`、`AgentInspector.tsx` 的 title / 提示文案与 `types.ts` 的字段注释同步说明按 `execution_id` 归集。没有新增或修改 API 端点、SSE、权限、租户/用户范围或运行控制。

**测试**：前端测试先按旧实现变红（5 个测试文件、`8 failed | 65 passed (73)`），修复后 targeted `5 files / 73 tests passed`，全量 `85 files / 595 tests passed`，typecheck RC0，build RC0（11.60s）。新增 API 两层断言（查询与响应复核、全为其它 `agent_run_id` 时不误算、空账本仍 `null`），并把 RunDetail / Inspector / Timeline / Board 的测试账本夹具改为真实 `execution_id`，明确断言 `$5.00` 的 `agent_run_id` 诱饵不会被统计。

**Chrome**：1440×900 light，真实登录真实 completed Run `b0bb7221-030c-462e-9aa8-8601913bc191`。当前租户的 `cost_entries` 为 0，所以真实四页仍分别显示「未提供 / 未提供 / — / —」；受控阶段只替换只读 `/api/costs` 响应为三行：本 Run `execution_id` 的 0.0123 与 0.0012、以及 `agent_run_id` 指向该 Run 但 `execution_id` 为别的执行的 $5。修复后 RunDetail / Inspector 显示 `$0.0135`，Timeline 与 Board 目标卡显示 `$0.01`，查询带 `execution_id`；旧实现四页分别显示 `$5.0000 / $5.0000 / $5.00 / $5.00` 且没有该过滤。after 20/20 vs before 9/20，真实阶段与受控阶段无页面错误，无 1440 横向溢出。截图见 `cost-attribution-{after,before}-{real,controlled}-{run-detail,inspector,timeline,board}-1440x900.png`。

**边界**：本刀只改成本账本在四个消费入口的归集键与文案；不改真实 API 的筛选语义、成本写入、币种或权限/运行控制。Timeline 仍只读取 `/costs?limit=200`、Board 仍 `/costs?limit=100`，本轮未改这两个全量账本的窗口上限，也未覆盖其它成本视图、整页验收或 P2 的剩余项；P2 仍未完成。

## 57. 第五十四轮：成本明细的合法空 execution_id 显示「未归属运行」，不再让 Token 与成本页崩溃

**问题**：后端成本账本允许 `execution_id=NULL`：`cost_entries.execution_id` 可空；`services/model_gateway/usage.py` 的 `record_usage` 接受 `run_id: str | None = None`，而 `services/api/routers/code_review.py` 失败与成功的两次记录都不传 `run_id`。只要这种用量有价格、生成了账本条目，`GET /api/costs` 就会返回合法的 `execution_id:null`。前端 `desktop/src/types.ts` 却把 `CostEntry.execution_id` 声明成 `string`，`desktop/src/app/pages/CostsPage.tsx` 成本明细的「运行」列也无条件 `entry.execution_id.slice(0, 12)`。于是读取该行时抛出 `TypeError: Cannot read properties of null (reading 'slice')`，React 渲染失败后落入「界面启动失败」，Token 与成本整页不可用。当前真实租户 `cost_entries` 为 0 行，未自然触发。

**实现**：`desktop/src/types.ts` 把 `CostEntry.execution_id` 对齐为 `string | null`；`CostsPage.tsx` 的「运行」列在 `execution_id` 非空时仍显示前 12 位，为空时显示「未归属运行」。同页有效 `execution_id` 的行、金额列和其它布局不变；没有改 API、后端写入、权限、SSE 或运行控制。

**测试**：新增 `CostsPage.test.tsx` 2 例：同一账本同时有 `execution_id:null` 与有效 ID 的条目时，前者显示「未归属运行」且页面不崩、后者仍显示短 ID `12345678-123`。旧实现 `1 failed | 1 passed (2)` 加 1 个未捕获渲染错误（`TypeError: Cannot read properties of null (reading 'slice')`，`CostsPage.tsx:238`），修后 targeted 2 passed、恢复后 2 passed；typecheck RC0，全量 86 files / 597 tests passed（5.11s），build RC0 11.71s（仅既有 >500kB chunk warning）。

**受控 Chrome 证据**（`check-costs-page-owner.cjs before|after`，1440×900 light，真实 UX31 Admin 登录）：真实阶段 `#/app/costs` 正常，标题 Token 与成本、成本条目 0、成本明细「暂无成本条目」；只把只读 `GET /api/costs?limit=200` 的响应替换为两条合法账本行（`execution_id:null, input_tokens, 1000, $0.0300` 与真实 Run `b0bb7221-030c-462e-9aa8-8601913bc191, output_tokens, 500, $0.0200`），其它 API 保持真实。after 成本条目 2，成本明细分别显示「未归属运行」与 `b0bb7221-030`、金额 `$0.0300` / `$0.0200`，16/16；before 只剩「界面启动失败 / TypeError…reading 'slice'」错误页、无面板无行且 1 个 pageerror + 1 个 console error，5/16。两阶段均为只读 GET、无 1440 横向溢出，after 无页面/控制台错误。截图见 `costs-page-owner-{after,before}-{real,controlled}-1440x900.png`。

**边界**：只改成本明细对空运行归属的显示与对应 TypeScript 类型，不改 API/成本写入/权限/运行控制；真实租户账本仍为 0，空 `execution_id` 的受控行是只读响应构造，不能代替自然数据验证或整页/P2 验收，P2 仍未完成。

## 58. 第五十五轮：Agent Timeline 按 execution_id 读取当前 Run 的成本，不再被租户最近 200 条账本截断

**问题**：Agent Timeline 的成本摘要仍请求 `GET /api/costs?limit=200`，拿租户最近 200 条账本后在浏览器里按 `execution_id` 筛选。这个账本接口没有游标；当当前 Run 的成本行不在这 200 条窗口内时，即使该 Run 真实有成本，摘要也只能显示 `—`。后端 `/api/costs` 已支持 `execution_id` 精确过滤，上一轮的归集字段也已改成 `execution_id`，但 Timeline 的读取仍然依赖全租户的最近一页。

**实现**：`desktop/src/app/pages/AgentTimelinePage.tsx:918` 改为请求 `/costs?execution_id=${encodeURIComponent(runId)}&limit=500`；响应仍保留 `execution_id` 复核、`costByRun` 分组和缺失时 `—` 的语义。其它 Timeline 请求、刷新/SSE、其它成本视图都没有改动，不改 API、成本写入、权限或运行控制。

**测试**：`AgentTimelinePage.test.tsx` 中既有成本相关 mock 从全局 `/costs?limit=200` 改为按 `execution_id` 的 URL；新增一例「当前 Run 不在租户最近账本页时仍按 execution_id 读到自己的成本」：全局最近页只放另一 Run 的 `$5.00`，按 `execution_id` 的响应放当前 Run 的 `$0.0123`，断言页面显示 `$0.01` 且请求不再带上全局窗口 URL。旧实现 **7 failed | 11 passed (18)**（7.26s），修后 targeted **18 passed**（1.01s）、恢复后 **18 passed**（1.12s）；typecheck RC0，全量 **86 files / 598 tests passed**（5.18s），build **11.31s**（仅既有 >500kB chunk warning）。

**受控 Chrome 证据**（`check-timeline-run-cost.cjs before|after`，1440×900 light，真实 b0bb7221 Run，真实账本 0 行）：真实阶段 Timeline 仍显示 `—`；随后只替换只读 `GET /api/costs` 的响应：无 `execution_id` 的旧全局窗口仅返回另一 Run 的 `$5.00`，`execution_id` 等于当前 Run 的响应返回该 Run 的 `$0.0123`。after 请求 `/api/costs?execution_id=${RUN_ID}&limit=500`，受控成本为 `$0.01`（13/13）；before 只请求 `/api/costs?limit=200`，受控成本仍是 `—`（9/13），四个失败检查为「按 execution_id 请求」「不再读取全局最新页」「受控显示当前 Run 成本」「受控不再显示不可用占位」。两阶段 page/console errors 为空，无 1440 横向溢出。截图 `timeline-run-cost-{after,before}-{real,controlled}-1440x900.png`。

**边界**：只改 Agent Timeline 的成本读取，不改 API/成本写入/币种/权限/SSE/运行控制；真实租户账本仍为空，受控行来自只读响应。同一 Run 超过 500 条成本行时仍没有游标，Agent Board 的 `/costs?limit=100`、其它成本视图与整页验收未覆盖，P2 仍未完成。

## 59. 第五十六轮：Agent Board 按每个 Run 的 execution_id 读取成本，不再被租户最近 100 条账本窗口截断

**问题**：Agent Board 加载运行时仍只请求一次 `GET /api/costs?limit=100`，拿到租户最新 100 条成本行后再按 `execution_id` 给卡片分组。账本接口没有游标；当某张卡对应的 Run 的成本行掉出这 100 条窗口时，卡片只能显示 `—`。后端已支持单值 `execution_id` 过滤，成本归集字段此前已改为 `execution_id`，但 Board 的读取仍依赖全局窗口。

**实现**：`desktop/src/app/pages/AgentBoardPage.tsx` 的 `load` 不再请求无过滤的 `/costs?limit=100`。取得 `/agent/runs?limit=50` 的 50 个运行后，用 `Promise.all` 对每个 run 请求 `/costs?execution_id=${encodeURIComponent(run.id)}&limit=500`，再 `flat()` 汇总交给既有 `costByRun`（仍只按 `execution_id` 归集）；卡片显示、20 秒轮询、其它请求与错误处理都不变。不改 API、成本写入、权限、SSE 或运行控制。

**测试**：`AgentBoardPage.test.tsx` 的 `mockBoard` 新增 `costsByExecution` 并按 URL 的 `execution_id` 返回对应响应；既有按 `execution_id` 归因的成本用例改用逐 Run 响应。新增「按每个运行读取 execution_id 成本，不被租户最近 100 条账本窗口截断」：全局窗口响应只有另一 Run 的 `$5.00`，该 Run 的 filtered 响应是 `$0.0123`，期望卡上 `$0.01` 且不再请求 `/costs?limit=100`。旧实现 **2 failed | 5 passed (7)**（1.03s），修后 targeted **7 passed**（862ms）、恢复后 **7 passed**（900ms）；typecheck RC0，全量 **86 files / 599 tests passed**（5.01s），build **11.51s**（仅既有 >500kB chunk warning）。

**受控 Chrome 证据**（`check-agent-board-cost-by-run.cjs before|after`，1440×900 light，真实 UX31 Admin 登录与真实 `/agent/runs?limit=50`，真实 `cost_entries` 为 0、真实 `/costs?limit=100` 空）：选取 Done 前 20 的首张真实卡 `3f3bfeff-39b7-46c0-adc7-d8b941568569`（5 步 · 10.9s）。受控阶段只替换只读 `/api/costs`：无 `execution_id` 的旧窗口响应返回 100 条其它 execution_id 的 `$5.00` 诱饵（不含目标），目标 `execution_id` 响应返回 `$0.0123`。after controlled 卡显示 `$0.01`，13/13；before controlled 仍 `—`，8/13，失败为「显示执行成本」「不再不可用」「按 execution_id 请求目标」「请求全部已加载 Run」「不读取全局窗口」。after 的实际请求集为 50 个已加载 run id 各一条 `execution_id=…&limit=500`（StrictMode 重放 100 次，唯一 50），无 `/costs?limit=100`；before 仅为 2 次 `/costs?limit=100`。两阶段无 page/console errors、无 1440 横向溢出。截图 `agent-board-cost-by-run-{after,before}-{real,controlled}-1440x900.png`。

**边界**：只改 Agent Board `load` 的成本读取，不改 API、成本写入、权限、SSE 或运行控制；真实账本仍为空，受控行为只读响应构造。每个 `execution_id` 仍 cap 500 且无游标，单 Run 超 500 条仍未覆盖；其它成本视图、整页验收与 P2 完成仍未做到。

## 60. 第五十七轮：任务中心按服务器 offset 加载更多任务，不再停在首 100 条

**问题**：任务中心 `load` 只请求 `GET /api/agent/runs?limit=100`，筛选、统计和本地 20 条分页都只使用这一页；真实租户有 133 个运行，第 101 个之后的任务无法在任务中心出现。后端已支持 `offset`，但页面没有入口。

**实现**：`desktop/src/app/pages/TasksPage.tsx` 增加 `RUN_PAGE_SIZE = 100` 与 `nextRunOffset`、`loadingMoreRuns`、`moreRunsError` 状态；`load` 在取满 100 条时设置下一页 offset，短页则清空。表格下方新增「加载更多任务」按钮：按 `offset` 请求 `/agent/runs?limit=100&offset=…`，追加前按 `id` 去重，取满继续、短页停止；失败时保留已加载内容并在按钮旁显示错误。刷新或重新加载回到第一页。仅在既有 `style-05-tasks-knowledge.css` 增加 `.task-load-more`、`.task-load-more-error` 样式；不改 API、权限、SSE 或运行控制。

**测试**：`desktop/src/app/pages/TasksPage.test.tsx` 新增 3 个服务端翻页用例，覆盖 100+33 追加及翻到第 7 页、100+100+5 两次点击停止、加载更多失败后已加载行不丢并可重试。旧实现 **3 failed | 4 passed (7)**（1.15s）；修后 targeted **7 passed**（260ms tests）、恢复后 **7 passed**；typecheck RC0，全量 **86 files / 602 tests passed**（5.11s），build **11.57s**（仅既有 >500kB chunk warning）。

**真实 Chrome 证据**（`check-tasks-load-more.cjs before|after`，1440×900 light，真实 UX31 Admin 登录，无路由拦截）：真实 `/agent/runs?limit=100` 返回 100 条、`offset=100` 返回 33 条、`offset=200` 空页，共 133 个运行。after 初始顶部正常显示「加载更多任务」与 `共 100 条 · 第 1/5 页`、footer `最近 100 条记录`；点击后只新增一个 `/api/agent/runs?limit=100&offset=100` 请求，pager 变 `共 133 条 · 第 1/7 页`、footer 最近 133、统计从 `已完成 79` 增至 `已完成 94`、按钮消失；翻遍 7 页收集 133 个不重复 id，和真实服务器前两页逐项一致（首 3 条 `3f3bfeff…`、末条 `c59af9b2…`）。15/15；before 只有首 100/5，点击无按钮，9/15，失败为「按钮可见」「点击用 offset100」「全量 pager」「全量 footer」「前两页一致」「统计覆盖全部运行」。两阶段无 page/console errors、无 1440 横向溢出。截图 `tasks-load-more-after-{before-click,after-click,last-page}-1440x900.png` 与 `tasks-load-more-before-{before-click,after-click}-1440x900.png`。

**边界**：只加任务中心首屏 `limit=100` 后的手动加载更多；不改 `/agent/runs` API、AgentCommandCenterPage 的任务导航、筛选的服务器语义和其它任务视图。翻很多页是逐个按钮按需加载；刷新或重新筛选仍回到第一页；未覆盖并发/运行数极大/写操作后的列表一致性或整页验收，P2 仍未完成。

## 61. 第五十八轮：活动流按服务器 offset 加载更多运行，不再只聚合首 50 条

**问题**：活动页 `load` 只请求 `GET /api/agent/runs?limit=50` 与 `/inbox`，筛选、计数和本地 20 条分页都只面对前 50 个运行；真实租户已有 134 个运行（探针时），其余运行无法在活动时间线中出现。

**实现**：`desktop/src/app/pages/ActivityPage.tsx` 增加 `RUN_PAGE_SIZE = 50` 与 `nextRunOffset`、`loadingMoreRuns`、`moreRunsError` 状态；`load` 在运行取满 50 条时设置下一页 offset，短页清空。时间线分页下方在「全部 / 运行」筛选且仍有下一页或上次加载失败时，复用既有 `.task-load-more` / `.task-load-more-error` 样式显示「加载更多运行」按钮与错误。点击请求 `GET /agent/runs?limit=50&offset=…`，按 run id 去重追加，满页继续、短页停止；失败保留已加载运行并可重试，刷新或重新加载回到第一页。`/inbox` 的读取与合并保持不变；不改 API、权限、SSE 或运行控制。

**测试**：`desktop/src/app/pages/ActivityPage.test.tsx` 新增 3 个服务端翻页用例，覆盖 50+33 追加并翻到最后一页、50+50+5 两次点击到短页停止、加载更多失败后已加载行不丢并可重试。旧实现 **3 failed | 1 passed (4)**（1.11s）；修后 targeted **4 passed**（151ms tests；总 812ms），恢复后 **4 passed**（161ms；总 945ms）；typecheck RC0，全量 **86 files / 605 tests passed**（5.02s），build **11.87s**（仅既有 >500kB chunk warning）。

**真实 Chrome 证据**（`check-activity-load-more.cjs before|after`，1440×900 light，真实 UX31 Admin 登录，无路由拦截）：真实 `/agent/runs?limit=50` 返回 50 条，`offset=50` 返回 50 条，`offset=100` 返回 34 条，共 134 个运行；`/inbox` 46 项。after「全部」初始 96 项、`共 96 条 · 第 1/5 页` 且「加载更多运行」可见；第一次点击只新增 `/api/agent/runs?limit=50&offset=50`，变 146 项 / 第 1/8 页且按钮仍在；第二次点击新增 `/api/agent/runs?limit=50&offset=100`，变 180 项 / 第 1/9 页，按钮消失。切到「运行」后 134 项 / 第 1/7 页，翻到第 7 页为 14 行，末行是真实最后任务「只回复两个字：收到」。16/16；before 没有按钮、没有 offset 请求，停在 96 项 / 第 1/5 页，6/16，失败为「按钮可见」「点击用 offset50」「点击后前两页全部」「满页后按钮仍在」「点击用 offset100」「短页后停止」「全量计数/分页」「运行筛选全量」「最后一页可达」「新增请求仅为两页 offset」。两阶段无 page/console errors、无 1440 横向溢出。截图 `activity-load-more-after-{before-click,after-first,after-all,last-page}-1440x900.png` 与 `activity-load-more-before-before-click-1440x900.png`。

**边界**：只加活动流首 50 个运行之后的手动加载更多（按钮只在「全部 / 运行」下显示），不改 `/agent/runs` API、`/inbox`、筛选/排序/本地分页或其它页面；`/inbox` 仍无分页。未覆盖并发、运行数极大、写操作后的列表一致性、其它入口或整页验收，P2 仍未完成。

## 62. 第五十九轮：Agent Timeline 的运行选择列表按服务器 offset 加载首 50 条之后的更早运行

**问题**：Agent Timeline 左侧运行选择器只读 `GET /api/agent/runs?limit=50`，不提供加载更早入口；真实租户有 134 个运行，初始只显示前 50 条，位于后两页的运行无法从该列表选择。`/api/agent/runs` 已支持 `limit<=100` 与 `offset`（稳定按 `created_at DESC, id DESC`），本轮无需改 API。

**实现**：`desktop/src/app/pages/AgentTimelinePage.tsx` 以 `TIMELINE_RUN_PAGE_SIZE=50` 记录已加载窗口。首屏请求仍为 `/agent/runs?limit=50`；点击「加载更多运行」后按 `offset=50`、`offset=100` 顺序读取，按 `id` 去重追加，满页继续、短页停止。加载更多失败时保留已加载运行、显示可重试错误。手动刷新与运行中 8 秒轮询使用同一列表 effect，按当前已加载窗口重读首三页，不把列表缩回首 50 条；手动刷新有单测覆盖。`desktop/src/herdr-15-agent-board.css` 与 `desktop/src/herdr-16-tools-review.css` 补按钮、错误文案与窄屏规则。未改 API、SSE、权限或运行控制。

**测试**：`desktop/src/app/pages/AgentTimelinePage.test.tsx` 新增 3 条服务器分页测试（50+50+34 跨页追加与按钮消失、加载更多失败保留并重试、加载后手动刷新保留整个窗口）。旧代码红测 **3 failed | 18 passed (21)，4.28s**（`vitest-timeline-load-more-before.log`）；实现后 targeted **21 passed，1.71s**（`vitest-timeline-load-more-targeted.log`），恢复后复跑 **21 passed，1.77s**（`vitest-timeline-load-more-restored.log`），全量 **86 files / 608 tests passed，5.23s**（`vitest-timeline-load-more.log`），typecheck RC0，build **11.79s**（`desktop-build-timeline-load-more.log`）。

**真实 Chrome 证据**：1440×900 light，UX31 Admin 真实登录，无 route mock。实时 `/agent/runs` 三页为 50/50/34（共 134，去重后 134）。after：初始左栏 50 条且有「加载更多运行」；点一次读取 `offset=50` 到 100 条、按钮仍在；再点读取 `offset=100` 到 134 条、按钮消失，最后一条与实时 API 最后一条「只回复两个字：收到」一致；点「刷新」后仍 134 条并重读三页。首屏、每次追加和刷新只读取 `/api/agent/runs?limit=50`、`offset=50`、`offset=100`。after **17/17**，before **7/17**（旧代码没有按钮、点击无法增加，刷新不会加载全窗口）；两阶段 pageErrors/consoleErrors 为空、无 1440 横向溢出。截图 `timeline-load-more-after-{initial-top,before-click,after-first,after-all,after-refresh}-1440x900.png` 与 `timeline-load-more-before-{initial-top,before-click}-1440x900.png`。

**边界**：只覆盖 Agent Timeline 运行选择列表、手动刷新和共享列表 effect 的已加载窗口保留，不覆盖单 Agent 超过 500 条、其它页面的运行列表、搜索/筛选、完整时间线回放或整页验收，P2 仍未完成。

## 63. 第六十轮：审计日志按服务器 offset 加载更早记录，并在加载后过滤最老记录

**问题**：审计日志页原只请求 `GET /api/audit-logs?limit=200`，本地筛选、计数与分页只能面对最新 200 条；真实租户有约 2000 条审计记录，更早记录无法到达。后端 `list_audit_logs(limit=100, ...)` 只做 `ORDER BY created_at DESC LIMIT ?`，没有 offset。

**实现**：`services/api/routers/auth.py` 的既有 `GET /api/audit-logs` 增加 `offset: int = Query(default=0, ge=0)`，SQL 改为稳定的 `ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?`，保留 `limit` 夹取与管理员权限；不新增端点。`desktop/src/app/pages/AuditPage.tsx` 以 `AUDIT_PAGE_SIZE=200` 首次读最新一页，新增 `nextAuditOffset`、`loadingMoreAudits`、`moreAuditsError`；表格底部「加载更多审计记录」按 `GET /api/audit-logs?limit=200&offset=…` 读取，按 id 去重追加，满页继续、短页停止，加载失败保留已加载记录并可重试；刷新会以 `requestId` 使旧请求失效并回到最近 200 条。加载后的过滤仍覆盖全部已加载记录，因此能命中先前 200 条之外的最老记录。`desktop/src/admin-workspace.css` 补 `.audit-load-more` / `.audit-load-more-error`。同时同步生成契约 `contracts/openapi/ipx-api-v1.json` 与 `contracts/openapi/ipx-api.d.ts`（后者顺带带入 generation 已累计的其它旧偏差）。

**测试**：`desktop/src/app/pages/AuditPage.test.tsx` 增 3 例（200+25 追加并过滤最老记录、200+200+5 两次点击后短页停止、失败保留并重试）；旧实现 **3 failed | 1 passed (4)**（1.24s），修后 4 passed（886ms），恢复后 4 passed（955ms），全量 **86 files / 611 tests passed**（5.23s），typecheck RC0，build **11.44s**。`tests/test_auth_api.py` 的审计用例增加 offset=2 第二页、`offset=100000` 空页、`offset=-1` 422；旧实现 1 failed，修后该用例 passed（11.15s），整文件 9 passed（13.23s）；`validate_contracts.py` 通过。

**真实 Chrome 证据**（`check-audit-load-more.cjs before|after`，1440×900 light，UX31 Admin 真实登录，无路由拦截，全部请求 GET）：真实 `/api/audit-logs` 限 200 每页，管理员每次登录又写入一条 `auth.login`，所以探针每阶段动态取 total——after 为 2001 条、before 为 2002 条。after 初始 `200 / 200 条`、`共 200 条 · 第 1/10 页` 且「加载更多审计记录」可见；每次点击依次读 `offset=200,400,…,2000`（最后一页短页），最后 `2001 / 2001 条`、`共 2001 条 · 第 1/101 页` 且按钮消失；用最老记录的 resource_id 过滤后显示 `1 / 2001 条` 与 `tenant.register`。共 18/18。before 没有按钮，首屏与点击后都停在 `200 / 200 条 · 第 1/10 页`，过滤最老记录为 `0 / 200 条`，9/18；两阶段无 page/console errors、无 1440 横向溢出。截图 `audit-load-more-after-{initial,before-click,after-first,after-all,after-filter}-1440x900.png` 与 `audit-load-more-before-{initial,before-click,after-all,after-filter}-1440x900.png`。

**边界**：只扩展现有管理员只读审计列表的 offset 与手动加载更多，不改其它端点、权限、SSE、运行控制或保留期限；未覆盖超大审计量、并发新增/删除时的分页一致性、导出、告警规则或整页验收，P2 仍未完成。

## 64. 第六十一轮：工作区历史对话按服务器 offset 加载更早对话，不再只显示最新 20 条

**问题**：工作区右侧历史对话菜单的 `fetchHistory` 固定请求 `GET /api/agent/conversations?limit=20`，本地只是把返回的 20 条画出来，没有下一页入口；后端 `list_agent_conversations(limit=20, ...)` 也只有 `ORDER BY c.updated_at DESC LIMIT ?`，不接受 offset。真实租户已有 114 个对话，菜单只能到达最新 20 条，更早对话无法加载。

**实现**：`services/api/routers/agent.py` 的既有只读 `GET /api/agent/conversations` 增加 `offset: int = Query(default=0, ge=0)`，SQL 改为稳定的 `ORDER BY c.updated_at DESC, c.id DESC LIMIT ? OFFSET ?`，保留原有 limit 夹取、当前用户（tenant + user）作用域与响应结构；不新增端点。`desktop/src/app/pages/workspace/useChatPanelHistory.ts` 以 `HISTORY_PAGE_SIZE=20` 首屏只读最新一页，并新增 `historyNextOffset`、`historyLoadingMore`、`historyMoreError`、`loadMoreHistory` 与请求序号；`loadMoreHistory` 按 `/agent/conversations?limit=20&offset=…` 读取一页，按 id 去重追加，满 20 条继续、短页停止，失败保留已加载对话并可重试，过期响应不覆盖新状态；每次打开仍调用 `fetchHistory` 重置为最新一页。`desktop/src/app/pages/workspace/ChatPanelHeader.tsx` 在列表底部渲染「加载更多历史对话」按钮及失败提示；`desktop/src/herdr-05-chat-panel.css` 补 `.ws-chat-history-more` 等样式。同步生成契约 `contracts/openapi/ipx-api-v1.json` 与 `contracts/openapi/ipx-api.d.ts`。

**测试**：`desktop/src/app/pages/workspace/useChatPanelHistory.test.tsx` 增 3 例（20+20+14 追加直到短页停止并去重、加载失败保留列表并可重试、重新打开重置为最新 20 条）；旧实现 **3 failed | 3 passed (6)**（763ms），修后 6 passed（625ms），恢复后 6 passed（815ms）。全量 `npm run -s test` **86 files / 614 tests passed**（5.72s），typecheck RC0，build **11.37s**。`tests/test_workbench_api.py` 新增历史列表 offset 测试（第二页、空页、负 offset 422）；旧实现 1 failed、7 deselected，修后 1 passed；该文件 8 passed（13.03s）；`tests/test_workbench_api.py tests/test_agent_stream.py` 在固定代理环境后 21 passed（22.45s），`validate_contracts.py` 通过。

**真实 Chrome 证据**：`check-conversation-history-paging.cjs before|after`，1440×900 light，UX31 Admin 真实登录，无路由拦截，全部请求 GET，实时 `/api/agent/conversations` 每页 20 条为 20/20/20/20/20/14，共 114 条。after：打开菜单显示 20 条及「加载更多历史对话」，5 次点击依次读取 `offset=20,40,60,80,100`，显示 40→60→80→100→114 条，短页后按钮消失，最后一条与实时 API 最老对话「只回复两个字：收到」一致；关闭再打开回到 20 条并再次出现按钮。after **17/17**，before **8/17**（旧版没有按钮、点击无法加载、停在最新 20 条）；两阶段 pageErrors/unexpectedConsoleErrors 为空，无 1440 横向溢出。截图 `conversation-history-paging-after-{initial,before-click,after-first,after-all,after-reopen}-1440x900.png` 与 `conversation-history-paging-before-{initial,before-click,after-first,after-all,after-reopen}-1440x900.png`。

**边界**：只扩展现有只读工作区历史对话列表的 offset 与手动加载更多，不改其它端点、权限、SSE、运行控制、删除或对话切换逻辑；未覆盖并发新增/删除时的分页一致性、每次重新打开之外保持已加载窗口、极大历史量或整页验收，P2 仍未完成。

## 65. 第六十二轮：Inspector 概览显示运行详情的知识库、会话与 Agent 版本引用

**问题**：指挥中心 Inspector 的概览此前只读取运行详情的部分字段。`GET /api/agent/runs/{id}` 早已返回 `knowledge_base_id`、`conversation_id` 与 `agent_version_id`，同一 Run 的完整详情页也展示了知识库与会话，但 `desktop/src/app/pages/agent-command-center/types.ts` 的 `RunDetail` 没有声明这三个引用，`AgentInspector.tsx` 的概览也没有显示它们；从指挥中心的 Inspector 不能确认这次运行用了哪个知识库、哪段对话和哪个 Agent 版本。

**实现**：`desktop/src/app/pages/agent-command-center/types.ts` 的 `RunDetail` 增加可选 `knowledge_base_id`、`conversation_id` 与 `agent_version_id`。`desktop/src/app/pages/agent-command-center/AgentInspector.tsx` 直接读取已有 `fetchRunMetrics` 返回的 `detail`，在概览「执行时长」之后新增「运行引用」区，显示 `知识库`、`会话`、`Agent 版本`：加载中显示 `…`，有值时以 `<code title="运行详情中的 …">` 显示完整值，空白或缺失时保留 `Missing` 的「未提供」及对应 `knowledge_base_id` / `conversation_id` / `agent_version_id` 标题。不新增请求、不推测或补造 ID，不改 API、SSE、权限、RunDetail 页或运行控制。

**测试**：`desktop/src/app/pages/agent-command-center/AgentInspector.test.tsx` 末尾新增 2 个用例（显示真实知识库/会话/Agent 版本引用；空白、缺失值不编造）；旧实现 **2 failed | 16 passed (18)**（3.07s），修后 18 passed（1.02s），恢复后 18 passed（1.13s）。全量 `npm run -s test` **86 files / 616 tests passed**（5.21s），typecheck RC0，build **11.93s**。

**真实 Chrome 证据**：`check-command-center-inspector-references.cjs before|after`，1440×900 light，UX31 Admin 真实登录，无路由拦截，真实 completed Run `b0bb7221-030c-462e-9aa8-8601913bc191`「汇总今天的变更」的详情持久化了三个引用。after 的 Inspector 概览显示「运行引用」区，知识库 `179959b5-73b6-4aac-92c7-f43709983ae2`、会话 `74f74405-8b5c-4057-af02-c273bcc6d1bf`、Agent 版本 `a01e47f1-8d96-40cb-8e69-7b2d39c79666` 均与真实详情响应一致并带来源标题，**19/19**；before 没有该区与三个字段，**7/19**；两阶段 pageErrors / unexpectedConsoleErrors 为空，无 1440 横向溢出。截图 `command-center-inspector-references-after-overview-1440x900.png` 与 `command-center-inspector-references-before-overview-1440x900.png`。

**边界**：只让 Inspector 概览补读同一运行详情中的三个既有持久化引用，不改 API、SSE、权限、运行控制或其它页签，不新增或推断字段；未覆盖自然旧运行的空值样本、其它 Inspector 数据覆盖或整页验收，P2 仍未完成。

## 66. 第六十三轮：Inspector 上下文页签显示运行详情已有的工具白名单状态

**问题**：`GET /api/agent/runs/{id}` 早已返回持久化的 `allowed_tools`，它通常是 JSON 字符串，也可能是数组；后端 `normalize_policy` 会解析、去空白与去重，`filter_tools` 以空名单表示不按工具名称设置白名单，仍继续受风险上限、审批与沙箱 disallowed 约束。`desktop/src/app/pages/agent-command-center/types.ts` 的 `RunDetail` 没有声明该字段，`AgentInspector.tsx` 的上下文页签也没有展示它；真实租户 134 个运行的该字段都是 `"[]"`，此前既看不出空名单的“不按工具名限制”含义，也看不到非空名单中的真实名称。

**实现**：`desktop/src/app/pages/agent-command-center/types.ts` 的 `RunDetail` 增加可选 `allowed_tools?: string | string[] | null`。`desktop/src/app/pages/agent-command-center/AgentInspector.tsx` 新增 `parseAllowedTools`：空值返回 `null`，字符串只按 JSON 解析，结果不是字符串数组时返回 `null`，否则逐项 trim 并去掉空名称。上下文页签在「权限模式」之后、「风险天花板」之前增加「工具白名单」：加载中显示 `…`；解析失败显示「未提供」并带 `运行详情 allowed_tools 无法解析` 标题；真实空数组显示「未限制（空名单）」，标题说明仍受风险上限与沙箱约束；非空时以 `<code title="运行详情中的 allowed_tools">` 显示真实名称并以「、」连接。未提供时带 `运行详情未提供 allowed_tools` 标题。不新增请求、不推断名单，也不修改 `permission_mode`、风险上限、审批或沙箱逻辑。

**测试**：`desktop/src/app/pages/agent-command-center/AgentInspector.test.tsx` 末尾新增 3 个用例（解析 JSON 名称并渲染真实非空名单；空数组明确显示未按名称限制；非法 JSON 与缺失分别显示「未提供」及对应标题）。旧实现 `3 failed | 18 passed (21)`（4.15s），修后 21 passed（980ms），恢复后 21 passed（1.12s）。全量 `npm run -s test` **86 files / 619 tests passed**（5.03s），typecheck RC0，build **11.81s**。

**真实 Chrome 证据**：`check-command-center-inspector-allowlist.cjs before|after`，1440×900 light、UX31 Admin 真实登录，真实 completed Run `b0bb7221-030c-462e-9aa8-8601913bc191`「汇总今天的变更」的 `allowed_tools` 为 `"[]"`；上下文的「工具白名单」显示「未限制（空名单）」并带解释 title（`insideCode=false`、非 missing）。探针随后仅在浏览器内通过 `page.route` 替换该次 detail 响应，验证真实页面用带来源 title 的 `<code>` 显示 `knowledge_search、local_list_dir`；随后 Node 再读取该 run，确认服务器仍为 `"[]"`。after **16/16**，before **8/16**（before 没有字段），两阶段 pageErrors / unexpectedConsoleErrors 为空，1440 无横向溢出。截图 `command-center-inspector-allowlist-after-context-1440x900.png`、`command-center-inspector-allowlist-after-forced-names-1440x900.png` 与对应 before 图。

**边界**：只让 Inspector 上下文页签读取同一运行详情已有的 `allowed_tools` 并解释空名单，不改变权限、风险上限、审批、沙箱或工具执行语义，不改 API、SSE 或运行控制。真实租户运行的名单均为空数组，非空渲染只在浏览器内受控响应中验证；未覆盖真实非空白名单、并发修订、其它 Inspector 数据覆盖或整页验收，P2 仍未完成。

## 67. 第六十四轮：RunDetail 基本信息显示运行详情已有的工具白名单状态

**问题**：`GET /api/agent/runs/{id}` 的持久化记录已经返回 `allowed_tools`，第六十三轮只在 Agent Command Center 的 Inspector 上下文页签显示它；完整任务详情页 `RunDetailPage` 的基本信息只有 `权限模式`，没有工具白名单状态，`desktop/src/types.ts` 的 `AgentRunDetail` 也没有声明该字段。真实 completed run `b0bb7221-030c-462e-9aa8-8601913bc191` 的 `allowed_tools` 为 `"[]"`，即不按工具名设置白名单（仍受风险上限、审批与沙箱约束），但任务详情页的用户看不到这一点。

**实现**：`desktop/src/types.ts` 的 `AgentRunDetail` 增加可选 `allowed_tools?: string | string[] | null`；把原本在 Inspector 内的解析函数提取为 `desktop/src/app/pages/agent-command-center/allowedTools.ts` 的 `parseAllowedTools`，由 `AgentInspector.tsx` 与 `RunDetailPage.tsx` 共用（空值→未提供；字符串 JSON 解析失败或非字符串数组→无法解析；空数组→不按名称限制；数组里的真实工具名 trim 后保留）。`RunDetailPage.tsx` 在基本信息「权限模式」之后新增「工具白名单」：空数组显示「未限制（空名单）」，`title` 说明仍受风险上限与沙箱约束；非空数组用 `<code title="运行详情中的 allowed_tools">` 显示真实名称（顿号分隔）；缺失或无法解析分别显示「未提供」及对应来源 `title`。没有新增请求，不改 API、SSE、权限、风险上限、审批、沙箱或运行控制。

**测试**：`RunDetailPage.test.tsx` 新增 2 个用例，覆盖非空白名单的 `<code>`/名称/title、空数组的「未限制（空名单）」及风险说明 title、缺失和非法 JSON 的「未提供」及各自 title；旧代码红测 `2 failed | 13 passed (15)`，3.18s。`RunDetailPage.test.tsx` 与 `AgentInspector.test.tsx` targeted **36 passed (36)**，1.09s；恢复实现后重跑 **36 passed (36)**，1.20s；全量 **86 files / 621 tests passed**，4.90s；typecheck RC0；build **11.66s**。

**真实 Chrome 证据**：`check-run-detail-allowlist.cjs` 用真实 UX31 Admin 登录、真实 completed run `b0bb7221-030c-462e-9aa8-8601913bc191`、路由 `#/app/tasks/<id>` 和 1440×900 light 检查 `data-panel="task-detail"` 基本信息。真实 `allowed_tools` 为 `"[]"`，页面显示「未限制（空名单）」及范围说明；仅在浏览器内用 `page.route` 替换 detail 响应的 `allowed_tools` 为 `["knowledge_search","local_list_dir"]` 后，页面显示真实名称的 `<code>` 及来源 `title`，随后重新读取服务器确认原值仍为 `[]`。after **16/16**，before（临时回退生产 UI 改动）**8/16**；documentWidth 1440、无水平溢出、console/page errors 为空。截图见 `run-detail-allowlist-after-basic-info-1440x900.png`、`run-detail-allowlist-after-forced-names-1440x900.png` 及对应 before 截图。

**边界**：第六十四轮只让 RunDetail 基本信息显示同一个运行详情已经持久化的 `allowed_tools`，并与 Inspector 共用解析逻辑；不改 API、数据库、SSE、权限、风险上限、审批或沙箱语义。真实租户的 134 个运行白名单均为空数组，非空渲染只在浏览器内受控 detail 响应中验证；未覆盖真实非空白名单、并发修订、其它 RunDetail 字段、其它页面或整页验收，P2 仍未完成。

## 68. 第六十五轮：RunDetail 基本信息显示运行详情已有的 Agent 版本、项目与任务引用

**问题**：`GET /api/agent/runs/{id}` 的持久化记录已经返回 `agent_version_id`、`project_id`、`task_id`；真实租户 134 条运行详情中分别有 115、88、64 条非空。第六十二轮只把知识库、会话与 Agent 版本引用放进了 Inspector 概览，RunDetail 的基本信息仍只显示知识库和会话，`desktop/src/types.ts` 的 `AgentRunDetail` 也没有声明其余三项。真实 completed run `d7425340-e7cd-403e-89fb-1a57ab55b563` 三项都有值（Agent 版本 `9b805a70-ac9a-4d94-85f6-2b0ae03a1bcd`、项目 `2db2ca1c-7c6e-46c1-a218-524ccbceb359`、任务 `90e60680-3df3-4fce-bca1-0b6566330007`），任务详情页却看不到；`b0bb7221-030c-462e-9aa8-8601913bc191` 只有 Agent 版本，项目与任务为空，需要如实显示「未提供」。

**实现**：`AgentRunDetail` 增加可选 `agent_version_id?: string | null`、`project_id?: string | null`、`task_id?: string | null`；`RunDetailPage.tsx` 对 detail 中三项做 trim 并将空值归 null，在基本信息「工具白名单」之后依次显示 `Agent 版本`、`项目`、`任务`。有值用 `<code title="运行详情中的 …">真实 UUID</code>`，缺失或空白用 `<span title="运行详情未提供 …">未提供</span>`；不新增请求，不改 API、权限或运行控制。

**测试**：`RunDetailPage.test.tsx` 新增两个用例：三项都有值时的显示与来源 title；null、空白、undefined 时均为「未提供」且带缺失来源 title。旧代码红测 `2 failed | 15 passed (17)`，3.26s；targeted 17 passed (17)，1.08s；恢复实现后重跑 17 passed (17)，1.28s；全量 86 files / 623 tests passed，5.60s；typecheck RC0；build 11.71s。

**真实 Chrome 证据**：`check-run-detail-references.cjs` 用真实 UX31 Admin 登录、无 API 响应替换，检查两条真实 completed run 的 `#/app/tasks/<id>` 与 `data-panel="task-detail"` 基本信息；primary `d7425340-e7cd-403e-89fb-1a57ab55b563`（长问题标题在页头保留可见前缀）三项都是实际 detail 值并渲染为 `<code>`；partial `b0bb7221-030c-462e-9aa8-8601913bc191` 的 Agent 版本为真实值，项目与任务显示「未提供」及对应 title。after **25/25**，before（临时回退生产 UI 改动）**8/25**；documentWidth 1440、两条运行都无水平溢出，console/page errors 为空。截图为 `run-detail-references-after-primary-1440x900.png`、`run-detail-references-after-partial-1440x900.png` 及对应 before 截图。

**边界**：第六十五轮只让 RunDetail 基本信息显示同一个运行详情已经持久化的 Agent 版本、项目与任务引用，不改 API、数据库、SSE、权限或运行控制；不展示 `schedule_id`（真实租户均为空）、Worktree、设备、Files Scope 等其它引用，不解析名称，不覆盖并发修订、所有空值组合或整页验收，P2 仍未完成。

## 69. 第六十六轮：RunDetail 状态分布显示运行详情已有的验证摘要

**问题**：`GET /api/agent/runs/{id}` 返回的 `verification_summary` 已在 Agent Inspector 的「结果」页签按已知值本地映射，但 RunDetail 的「状态分布」没有显示它；`AgentRunDetail` 类型也没有声明该字段。真实租户 135 条运行详情中，87 条持久化为 `not_run`、48 条为空，存在可直接显示的自然数据。

**实现**：把 Inspector 的标签映射抽到共享的 `agent-command-center/verificationSummary.ts`（`passed`→通过、`failed`→未通过、`mixed`→部分通过、`not_run`→未运行，未知值原样保留），Inspector 改用同一函数；`AgentRunDetail` 增加 `verification_summary?: string | null`；RunDetail 的「状态分布」在「运行状态」之后显示「验证摘要」，非空值用 `verificationSummaryLabel` 翻译并带 `title="运行详情中的 verification_summary"`，空白或缺失显示「未提供」并带 `title="运行详情未提供 verification_summary"`。只读同一详情响应，不改 API、SSE、权限或运行控制。

**测试**：`RunDetailPage.test.tsx` 新增 2 个用例，覆盖四种已知摘要、未知值原文、空白/缺失「未提供」及来源 title；旧实现红测 2 failed | 17 passed (19)（`vitest-run-detail-verification-before.log`），实现后 targeted 19 passed（`vitest-run-detail-verification-targeted.log`），AgentInspector 共享映射回归 21 passed（`vitest-inspector-verification-shared.log`），全量 86 files / 625 tests passed（`vitest-run-detail-verification.log`），typecheck RC0、build 12.02s，恢复后两文件 40 passed（`vitest-run-detail-verification-restored.log`）。

**真实 Chrome 证据**：新探针 `check-run-detail-verification.cjs` 以真实 UX31 Admin 登录，无 API 替换时读取 `0c311b8f-5d17-481f-9525-f90b04b72a37`（`not_run`，4 steps）显示「未运行」，读取 `fe75ca7a-85fc-4d68-b709-483c1024bade`（`null`）显示「未提供」，两者 title 分别指向来源字段与缺失。仅浏览器 route 对 not_run 详情的响应改写四次：`passed`→通过、`failed`→未通过、`mixed`→部分通过、`quorum_lost`→原文保留，测试结束查 API 仍为 `not_run`。after **23/23**，临时回退生产 UI 后 before **11/23**；documentWidth 1440，无水平溢出、console/page errors 为空。截图为 `run-detail-verification-{after,before}-{not-run,missing,passed,quorum_lost}-1440x900.png`。

**边界**：第六十六轮只让 RunDetail 的「状态分布」显示同一个运行详情已经持久化的 `verification_summary`，并把 Inspector 已有映射抽为共享函数（行为保持不变）；不改 API、数据库、SSE、权限、验证流程或运行控制，不展示其它字段、不推断未知标签含义、不覆盖并发修订、真实通过/失败/部分通过运行样本或整页验收，P2 仍未完成。

## 70. 第六十七轮：RunDetail 基本信息显示真实风险天花板、沙箱档位、审批与续跑次数

**问题**：`GET /api/agent/runs/{id}` 已持久化返回 `max_risk_level`、`sandbox_profile`、`approval_count`、`resume_count`；Inspector 上下文页签已显示这些字段，但完整 RunDetail 的基本信息只显示权限模式与工具白名单，没有显示风险天花板、沙箱档位或审批/续跑次数。真实 135 条运行详情中 `max_risk_level` 为 MEDIUM 60 / CRITICAL 71 / LOW 4，`sandbox_profile` 为 standard 87 / restricted 48，`approval_count` 为 0×77 / 1×55 / 2×3，`resume_count` 为 0×90 / 1×44 / 2×1，且记录的 `max_risk_level` 并不总是生效值：restricted 会把高于 MEDIUM 的记录上限收紧为 MEDIUM，read-only 会把上限收紧为 LOW。

**实现**：把 `AgentInspector.tsx` 中原有的 `effectiveRiskCeiling` 与私有 `RISK_ORDER` 移到共享 `agent-command-center/riskPolicy.ts`（Inspector 改为 import 并保留 re-export，既有调用方和测试不变）；`desktop/src/types.ts` 的 `AgentRunDetail` 补可选 `max_risk_level`、`sandbox_profile`。`RunDetailPage.tsx` 的基本信息在「工具白名单」后增加四项：「风险天花板」显示生效上限，若与记录值不同，明确显示由 restricted 沙箱或只读模式收紧及记录值，title 同时给出「生效上限 / 运行记录 max_risk_level / 收紧原因」；「沙箱档位」显示 `sandbox_profile`；「审批次数」「续跑次数」显示真实整数（0 是有效值）。缺失/空白 `max_risk_level` 或 `sandbox_profile` 显示「未提供」，`approval_count`/`resume_count` 为 null/undefined 时显示「未提供」，有值字段的 title 指向来源字段。不改 API、SSE、权限模式、风险上限、沙箱、审批或运行控制。

**测试**：`RunDetailPage.test.tsx` 新增 3 个用例：restricted + 记录 CRITICAL 生效 MEDIUM、只读 + CRITICAL 生效 LOW、零计数；缺失策略/计数不得编造 0。旧实现红测 **3 failed | 19 passed (22)**（`vitest-run-detail-policy-before.log`）；实现后 targeted **22 passed (22)**（`vitest-run-detail-policy-targeted.log`）；恢复源码后 RunDetail 22 + AgentInspector 21 共 **43 passed**（`vitest-run-detail-policy-restored.log`）；全量 **86 files / 628 tests passed**（`vitest-run-detail-policy.log`），typecheck RC0（`typecheck-run-detail-policy.log`），build **11.54s**（`desktop-build-run-detail-policy.log`）。

**真实 Chrome 证据**：新探针 `check-run-detail-policy.cjs`（1440×900 light，真实 UX31 Admin 登录，无 API 替换）读取三条真实 completed run：`fe75ca7a-85fc-4d68-b709-483c1024bade`（CRITICAL/restricted/default，审批 0、续跑 0）显示生效 `MEDIUM` 并注明「由 restricted 沙箱收紧（记录 CRITICAL）」；`10358c4b-7626-4f99-ba82-58bde05836fd`（CRITICAL/standard/auto，审批 1、续跑 1）显示 `CRITICAL`、`standard`、`1`、`1`；`78b5deb9-3901-4a92-a128-a7d5c9e1b71a`（LOW/standard/read_only，0/0）显示 `LOW`。另以仅浏览器内 route 响应替换（服务端不改）验证 `permission_mode=read_only` 时 CRITICAL 收紧为 LOW 并注明只读模式，以及缺失/空白策略和计数显示「未提供」而非 0。after **33/33**，临时回退生产源码后 before **12/33**；1440 无横向溢出，page errors 与 console errors 为空；结束重读 API 确认两处替换未改服务端。

**边界**：第六十七轮只让完整 RunDetail 的基本信息显示同一运行详情已有的风险上限/沙箱/审批/续跑字段，并让共享风险收紧函数只有一个实现（Inspector 行为不变）；不改 API、数据库、SSE、权限、风险上限、沙箱、审批或运行控制，不展示其它字段、不推断历史记录或整页验收，P2 仍未完成。

## 71. 第六十八轮：RunDetail 基本信息显示已有执行环境（Worktree、设备、Files Scope）

**问题**：`GET /api/agent/runs/{id}` 已返回 `worktree_id`、`device_id`、`files_scope`；Inspector 上下文已显示 Worktree、设备与 Files Scope，但完整 RunDetail 的基本信息没有这三项。真实 135 条运行详情中三项各有 64 条有值；completed run `32a6fc80-b160-467f-83b9-0edb4d5feab4` 三项齐全（worktree `e194aa2a-ca45-4b27-8b5f-469917a4387c`、device `5b80b151-c217-4d03-b82d-1147798862b2`、允许 `**`、拒绝 `**/*.bak`、读写开/删除关），`0c311b8f-5d17-481f-9525-f90b04b72a37` 三项均缺失。

**实现**：把 `AgentInspector.tsx` 的 `parseFilesScope` 与 Files Scope 渲染提取到共享 `agent-command-center/filesScope.tsx`（`parseFilesScope`、`RunFilesScopeValue`），Inspector 的调用点改用共享组件并保持原有文案；`desktop/src/types.ts` 的 `AgentRunDetail` 补 `worktree_id`、`device_id`、`files_scope`。`RunDetailPage.tsx` 的基本信息在「任务」后显示「Worktree」「设备」「Files Scope」：前三者有值时 title 指向来源字段，Files Scope 复用解析（JSON 字符串或已解析对象），显示允许/拒绝路径与 Read/Write/Delete 开关；缺失、空白或非法 JSON 显示「未提供」，非法 JSON 的 title 说明无法解析，空列表显示「无允许路径」「无拒绝路径」。不改 API、SSE、权限、沙箱或运行控制。

**测试**：`RunDetailPage.test.tsx` 新增 3 个用例：真实三项与 JSON 字符串 Files Scope、天然缺失与非法 JSON、已解析对象和空权限不编造 grant。旧实现红测 **3 failed | 22 passed (25)**（`vitest-run-detail-environment-before.log`）；实现后 targeted RunDetail 25 + AgentInspector 21 共 **46 passed**（`vitest-run-detail-environment-targeted.log`）；恢复源码后 **46 passed**（`vitest-run-detail-environment-restored.log`）；全量 **86 files / 631 tests passed**（`vitest-run-detail-environment.log`），typecheck RC0（`typecheck-run-detail-environment.log`），build **11.52s**（`desktop-build-run-detail-environment.log`）。

**真实 Chrome 证据**：新探针 `check-run-detail-environment.cjs`（1440×900 light，真实 UX31 Admin 登录）先读取上述两条真实 completed run，再仅用浏览器内 route 替换正例详情响应为非法 JSON 和已解析 Files Scope 对象（服务端读回未变）。after **28/28**，临时回退三个生产源码后 before **9/28**（字段全部缺失）；正例三项、缺失与非法 JSON 的「未提供」及 title、对象路径/权限文案均通过；1440 无横向溢出，page errors 与 console errors 为空。

**边界**：第六十八轮只让完整 RunDetail 的基本信息显示同一运行详情已有的 Worktree、设备与 Files Scope，并让 Files Scope 的解析/渲染与 Inspector 共用一个实现；不改 API、数据库、SSE、权限、沙箱或运行控制，不覆盖其它字段或整页验收，P2 仍未完成。

## 72. 第六十九轮：RunDetail 显示运行详情已有的能力快照

**问题**：`GET /api/agent/runs/{id}` 返回的 `capability_snapshot_json` 已在 Inspector 的部分页面使用，但完整 RunDetail 没有展示能力快照。真实 135 条运行详情中 116 条快照非空、19 条为空；快照含 mode、harness、skills、tools 与 summary。真实 completed run `a92a4014-53ef-411f-b8a2-49e054778201` 的 mode=auto、harness=native，已选 `desktop-accept-skill` v1，summary 的 available/requires_approval/unavailable 为 9/1/44，但逐项统计 tools 是 8/1/43，不能拿 summary 冒充工具行事实；`fe75ca7a-85fc-4d68-b709-483c1024bade` 的 capability 为 null。

**实现**：新增共享 `agent-command-center/capabilitySnapshot.ts`（`parseCapability` 把 JSON 字符串解析为 `RunCapabilitySnapshot`，`summarizeCapabilityTools` 按 tools 数组逐项计数），Inspector 改用共享解析；`AgentRunDetail` 在 `desktop/src/types.ts` 补可选 `capability_snapshot_json`。`RunDetailPage.tsx` 在基本信息之后、等待回答区块前新增独立的「能力快照」panel：标题右侧显示「N 项工具 · N 项技能」；有快照时显示「能力模式」「Harness」「技能快照」（列出技能名、版本、pinned/内容摘要的 title）和「工具快照」（按 tools 逐项给出 可用/需审批/不可用/未知 计数）；空快照显示无技能、能力模式/Harness 未提供和全 0 计数；缺失或无法解析时显示「未提供」并带原因 title。不改 API、SSE、权限、沙箱或运行控制。

**测试**：`RunDetailPage.test.tsx` 新增 2 个用例：真实结构的能力快照（含与 tools 不一致的 summary、技能、状态、来源 title），以及空快照、缺失字段、非法 JSON 的状态。旧实现红测 **2 failed | 25 passed (27)**（`vitest-run-detail-capability-before.log`）；实现后 targeted RunDetail 27 + AgentInspector 21 共 **48 passed**（`vitest-run-detail-capability-targeted.log`）；恢复源码后 **48 passed**（`vitest-run-detail-capability-restored.log`）；全量 **86 files / 633 tests passed**（`vitest-run-detail-capability.log`），typecheck RC0（`typecheck-run-detail-capability.log`），build **11.58s**（`desktop-build-run-detail-capability.log`）。

**真实 Chrome 证据**：新探针 `check-run-detail-capability.cjs`（1440×900 light，真实 UX31 Admin 登录）读取上述真实 completed run 与天然空值 run，再仅用浏览器内 route 替换正例详情响应为空对象和非法 JSON（服务器读回未改变）。after **34/34**，临时回退三个生产源码后 before **11/34**；真实正例显示能力模式 auto、Harness native、`desktop-accept-skill v1`、标题「52 项工具 · 1 项技能」和实际工具计数「可用 8 · 需审批 1 · 不可用 43 · 未知 0」（不采用 summary 的 9/1/44），空值与非法 JSON 的提示和 title 均正确；1440 无横向溢出，page errors 与 console errors 为空。

**边界**：第六十九轮只让完整 RunDetail 展示同一运行详情已有的 capability_snapshot_json（模式、Harness、技能与按 tools 计数的工具可用性），不改 API、SSE、权限、沙箱或运行控制；不验证实时能力变化、全量技能/工具逐项列表、其它 RunDetail 字段或整页验收，P2 仍未完成。

## 73. 第七十轮：RunDetail 显示运行详情已有的定义快照摘要

**问题**：`GET /api/agent/runs/{id}` 返回的 `definition_snapshot` 在 RunDetail 只用于 `name` / `run_model` 的缺省回退，没有展示其余对理解运行定义有用的字段。真实 135 条运行详情都有 definition_snapshot 且均可解析；其中 116 条含实际定义，19 条是空对象 `{}`（并非没有该字段）。`a92a4014-53ef-411f-b8a2-49e054778201` 的 Browser QA v1 定义含 run_model=deepseek-flash、max_steps=12、9 个工具和 description；`0c311b8f-5d17-481f-9525-f90b04b72a37` 的 Code Explorer v1 是另一真实定义；`fe75ca7a-85fc-4d68-b709-483c1024bade` 是 completed 的 `{}`。

**实现**：扩展 `desktop/src/app/pages/agent-command-center/runDefinition.ts`，新增 `RunDefinitionSummary` 与 `summarizeRunDefinition(source)`，只在解析成功时提取 name、agent_version、run_model、max_steps、tools 名称与 description；保留既有 `runNameFromDefinition` / `runModelFromDefinition` 行为。`RunDetailPage.tsx` 在「能力快照」之后新增「运行定义」panel：显示定义名称、版本（vN）、定义模型、最大步数、定义工具（超过 6 个时显示前 6 个名称）、定义说明；右上摘要为 `Browser QA v1 · 9 项工具`，空对象显示「空快照」且各项「未提供」；缺失与非法 JSON 分别显示「运行详情未提供 definition_snapshot」「运行详情 definition_snapshot 无法解析」。不渲染 system_prompt、policy 或原始快照，不新增请求，不改 API、SSE、权限或运行控制。

**测试**：`RunDetailPage.test.tsx` 新增 2 个用例：持久化定义的名称/版本/模型/最大步数/工具名称/说明与来源 title，以及空对象、`undefined`、非法 JSON 的区别。旧实现红测 **2 failed | 27 passed (29)**（`vitest-run-detail-definition-before.log`）；实现后 targeted **29 passed (29)**（`vitest-run-detail-definition-targeted.log`）；恢复后 29 passed；全量 **86 files / 635 tests passed**（5.13s，`vitest-run-detail-definition.log`）；typecheck RC0（`typecheck-run-detail-definition.log`）；build 11.67s（`desktop-build-run-detail-definition.log`）；`git diff --check` 通过。

**真实 Chrome 证据**：新探针 `check-run-detail-definition.cjs`（1440×900 light，真实 UX31 Admin 登录，不替换自然响应）验证真实 positive `a92a4014-53ef-411f-b8a2-49e054778201` 的 name/version/model/max_steps/tools/description 与 header，以及天然 `{}` 的 `fe75ca7a-85fc-4d68-b709-483c1024bade` 显示「空快照」+ 六项未提供；再用仅浏览器内 route 修改 positive 的 detail 响应为 `definition_snapshot: null` 和 `"{not-json"` 验证「运行详情未提供 definition_snapshot」「运行详情 definition_snapshot 无法解析」，随后从 API 重读并确认服务器快照未变。after **36/36**，before（临时回退 `RunDetailPage.tsx`、`runDefinition.ts` 生产改动）**9/36**；所有状态 1440 width 无横向溢出，pageErrors/consoleErrors 均为 []，failedRequests 为页面导航取消失败的既有请求。4 张 after 与 4 张 before 截图已目检。

**边界**：第七十轮只摘要展示同一运行详情已有的 definition_snapshot 的 name、agent_version、run_model、max_steps、tools 名称与 description，不展示 system_prompt、policy 明细或原始 JSON；不改 API、SSE、权限或运行控制；不覆盖其它字段、实时定义变化或整页验收，P2 仍未完成。

## 74. 第七十一轮：RunDetail 运行血缘显示委派元数据与根/父运行引用

**问题**：`GET /api/agent/runs/{id}` 返回的 `root_run_id`、`parent_run_id`、`delegation_depth`、`child_sequence` 与 `delegation_step_id` 没有在 RunDetail 显示；「运行血缘」只依赖 `/runs/{id}/tree` 的 `RunTree`，它按父子关系画树并显示 Agent、状态、问题摘要与短 run id，不直接列出根/父引用和委派序号。真实 135 条运行详情中 root_run_id 非空 116 条（87 条 root=self、29 条 root≠self），为空 19 条；parent_run_id 非空 29 条；delegation_depth 0 有 106 条、1 有 29 条；child_sequence 全部为 0；delegation_step_id 全部为空。真实 completed run `a92a4014-53ef-411f-b8a2-49e054778201` 的 root=parent=`d424c017-0fcd-4c7d-88f1-4a017dac0a05`、depth=1、child_sequence=0；`0c311b8f-5d17-481f-9525-f90b04b72a37` 的 root=self、parent 为空、depth=0；`fe75ca7a-85fc-4d68-b709-483c1024bade` 的 root_run_id 为空。0 是有效的 depth / child_sequence 值；parent_run_id 为空沿用 Inspector 的「根运行」，缺失的 root_run_id / depth / child_sequence / delegation_step_id 显示「未提供」。

**实现**：`desktop/src/types.ts` 的 `AgentRunDetail` 增加可选 `root_run_id`、`parent_run_id`、`delegation_depth`、`child_sequence`、`delegation_step_id`。`desktop/src/app/pages/RunDetailPage.tsx` 从同一详情读取并规范化这五个字段，在「运行血缘」区的 RunTree（或「没有父/子运行记录」提示）之后新增 `dl.kv.two.detail-block`（`aria-label="委派元数据"`），显示「委派层级」「子运行序号」「根运行」「父运行」「委派步骤」；有值的根/父运行是 `button.linklike`（title 分别为「运行详情中的 root_run_id」「运行详情中的 parent_run_id」，点击 `navigate("task-detail", id)`；根引用等于当前 run 时只读 `<code>`），空 parent 显示「根运行」（title「运行详情中的 parent_run_id 为空」），其余缺失按字段显示「未提供」及对应 title；depth / child_sequence 为 0 时显示「0」。复用已有 run-detail 响应，复用现有 `kv two detail-block` 样式，不改 API、SSE、权限、沙箱或运行控制，不新增请求。

**测试**：`RunDetailPage.test.tsx` 新增 2 个用例：「shows the persisted delegation roots, depth, child sequence and source links」验证 5 个真实来源、来源 title、根/父链接 `navigate("task-detail", id)`；「shows zero delegation values and keeps absent lineage fields unavailable」验证 root=self 只读 code、parent 为空时「根运行」、depth/child_sequence 的 0 有效，以及旧运行缺字段各自「未提供」+来源 title。旧实现红测 **2 failed | 29 passed (31)**（3.58s，`vitest-run-detail-delegation-before.log`）；实现后 targeted **31 passed (31)**（711ms，`vitest-run-detail-delegation-targeted.log`）；恢复后 **31 passed (31)**（659ms，`vitest-run-detail-delegation-restored.log`）；全量 **86 files / 637 tests passed**（5.01s，`vitest-run-detail-delegation.log`）；typecheck RC0（`typecheck-run-detail-delegation.log`）；build **11.38s**（`desktop-build-run-detail-delegation.log`）；`git diff --check` 通过。

**真实 Chrome 证据**：新探针 `check-run-detail-delegation.cjs`（1440×900 light，真实 UX31 Admin 登录，不替换自然响应）读取 above 三条 completed runs；after **37/37**，临时回退 `RunDetailPage.tsx` 与 `types.ts` 后 before **11/37**。真实委派 run 显示「委派层级 1」「子运行序号 0」、根/父两条链接指向 `d424c017...`、委派步骤「未提供」；真实 root-self run 显示只读根 ID、「父运行 根运行」、0/0；真实 legacy run 的根引用显示「未提供」。仅用浏览器内 route 替换委派 run 的详情响应：`child_sequence: 2, delegation_step_id: "delegation-step-from-browser"` 显示真实值，root/parent/depth/sequence/step 全置 null 时相应显示「未提供」/「根运行」；服务器五字段读回未改变。点击根链接后 hash 真实切到根 run 的 task-detail（rootLinkNavigatesToRootDetail true）。五种 after 状态 1440 均无横向溢出，page errors 与 console errors 均为 []，after failedRequests 30 / before 15 都是轮询或导航的 abort，不作为检查失败；5 张 after 截图已目检（`run-detail-delegation-after-{delegated,root,legacy,controlled-step,controlled-missing}-1440x900.png`）。

**边界**：第七十一轮只在 RunDetail「运行血缘」区显示同一运行详情已有的委派层级、子运行序号、根/父运行引用与委派步骤，并把有值的根/父引用做成站内任务详情链接；不改 API、SSE、权限、沙箱或运行控制，不覆盖租约/续跑字段、完整运行树交互或整页验收，P2 仍未完成。

## 75. 第七十二轮：RunDetail 基本信息显示续跑租约代次、持有者与到期时间

**问题**：`GET /api/agent/runs/{id}` 已有 `lease_generation`、`resume_owner`、`resume_lease_expires_at`，但 RunDetail 的基本信息只显示 `resume_count`，没有这三个续跑/接管租约字段。真实 135 条运行详情中 `lease_generation` 0 有 90 条、1 有 44 条、2 有 1 条，且与 `resume_count` 一一相等；`resume_owner` 与 `resume_lease_expires_at` 仅 1 条非空（已取消 run `2e37d851-8410-4b28-9c17-f28285f99ca7`，`resume_owner="resume:139493a9fc1a"`，到期 `2026-12-14T17:27:35.941276Z`）。已完成 run `6151196a-83ac-4845-b122-1a4da8499a7b` 的 `lease_generation=2` 但 owner/到期已被清空；completed run `f4a5dcc8-211c-4539-8c0f-1ccd924886e6` 是 gen0 且无 owner。服务端的 resume 认领、续租与 watchdog 接管会使用 owner + generation；完成后清空 owner/expiry。因此 0 是有效代次，租约缺失不等于没有续跑，也不据此推断运行状态。

**实现**：`desktop/src/types.ts` 的 `AgentRunDetail` 增加可选 `lease_generation`、`resume_owner`、`resume_lease_expires_at`。`desktop/src/app/pages/RunDetailPage.tsx` 从同一详情规范化三值，在基本信息 `dl.kv.two` 的「续跑次数」后新增「租约代次」「租约持有者」「租约到期」：代次按 nullish 显示（0 为有效值），持有者用 `<code>`，到期时间复用现有 `fmtTime` 格式化并保留原始字段的 title；缺字段/空白各自显示「未提供」及对应 title。不新增请求，不改 API、SSE、权限、运行控制或续跑/租约语义。

**测试**：`RunDetailPage.test.tsx` 新增 2 个用例：「shows the persisted resume lease generation, owner and expiry」验证 gen2、owner、fmtTime 到期与各自来源 title；「keeps generation zero and missing lease holder or expiry distinct」验证 gen0 有效、空白 owner/到期「未提供」、字段缺失时的「未提供」及 title。旧实现红测 **2 failed | 31 passed (33)**（3.67s，`vitest-run-detail-resume-lease-before.log`）；实现后 targeted **33 passed (33)**（753ms，`vitest-run-detail-resume-lease-targeted.log`）；恢复后 **33 passed (33)**（687ms，`vitest-run-detail-resume-lease-restored.log`）；全量 **86 files / 639 tests passed**（5.30s，`vitest-run-detail-resume-lease.log`）；typecheck RC0（`typecheck-run-detail-resume-lease.log`）；build **11.51s**（`desktop-build-run-detail-resume-lease.log`）；`git diff --check` 通过。

**真实 Chrome 证据**：新探针 `check-run-detail-resume-lease.cjs`（1440×900 light，真实 UX31 Admin 登录，自然响应不替换）读取真实 cancelled gen1 run（有 owner/到期）、completed gen2 run（owner/到期为空）与 completed gen0 run；after **30/30**，临时回退 `RunDetailPage.tsx` 与 `types.ts` 后 before **11/30**。真实值显示「租约代次 1」「租约持有者 resume:139493a9fc1a」「租约到期 昨天 01:27」；gen2 显示「2」而 owner/到期「未提供」；gen0 显示「0」且 owner/到期「未提供」。仅用浏览器内 route 替换租约详情响应：`lease_generation: 3`、owner `resume:browser-only-holder`、到期 `2026-12-15T02:00:00Z` 显示真实格式/来源 title，三字段全 null 时分别显示「未提供」；服务器三字段读回未改变。五种 after 状态 1440 均无横向溢出，page errors 与 console errors 均为 []；5 张 after 截图已目检（`run-detail-resume-lease-after-{leased,gen2-only,unleased,controlled-values,controlled-missing}-1440x900.png`）。

**边界**：第七十二轮只在 RunDetail 的基本信息显示同一运行详情已有的租约代次、持有者与到期时间；不启动/续租/接管租约，不改 API、SSE、权限、运行控制或续跑语义，Chrome 只验证读取与格式化，未覆盖真实续跑流程、其它字段或整页验收，P2 仍未完成。

## 76. 第七十三轮：Inspector 执行页签显示续跑租约代次、持有者与到期时间

**问题**：Agent Command Center 的 `AgentInspector` 从同一 `GET /api/agent/runs/{id}` 详情（经 metrics）渲染「执行」页签，但此前只显示 `续跑次数` 等字段，没有显示详情里已有的 `lease_generation`、`resume_owner` 与 `resume_lease_expires_at`；RunDetail 已在第七十二轮显示这三项。真实 135 条运行详情中 `lease_generation` 0/1/2 分别有 90/44/1 条，且与 `resume_count` 相等；`resume_owner` 与 `resume_lease_expires_at` 仅 cancelled run `2e37d851-8410-4b28-9c17-f28285f99ca7` 非空（`resume_owner="resume:139493a9fc1a"`，到期 `2026-12-14T17:27:35.941276Z`）；completed run `f4a5dcc8-211c-4539-8c0f-1ccd924886e6` 是 gen0 且 owner/到期为空。0 是有效代次，owner/到期缺失不等于没有续跑，也不据此推断运行状态。

**实现**：`desktop/src/app/pages/agent-command-center/types.ts` 的本页 `RunDetail` 增加可选 `lease_generation`、`resume_owner`、`resume_lease_expires_at`。`desktop/src/app/pages/agent-command-center/AgentInspector.tsx` 从 `metrics.detail` 规范化三值（owner 与到期先 trim；代次以 nullish 判断），在「执行」页签的 `dl.acc-kv` 中「续跑次数」后新增「租约代次」「租约持有者」「租约到期」：代次 0 是有效值，持有者用 `<code>`，到期复用既有 `fmtTime` 并保留原始字段 title；缺失/空白显示「未提供」及对应 `运行详情未提供 ...` title。加载中保留现有 `…` 占位，复用既有 metrics 详情，不新增请求，不改 API、SSE、权限、运行控制或续跑/租约语义。

**测试**：`desktop/src/app/pages/agent-command-center/AgentInspector.test.tsx` 新增 2 个用例：「shows the persisted resume lease in the execution tab」验证 gen2、带首尾空白的 owner、fmtTime 到期与各自来源 title；「keeps generation zero valid and cleared lease fields unavailable」验证 gen0 有效、缺失的 owner/到期「未提供」、缺字段时「未提供」及 title。旧实现红测 **2 failed | 21 passed (23)**（3.26s，`vitest-inspector-resume-lease-before.log`）；实现后 targeted **23 passed (23)**（1.09s，`vitest-inspector-resume-lease-targeted.log`）；恢复后 **23 passed (23)**（1.33s，`vitest-inspector-resume-lease-restored.log`）；全量 **86 files / 641 tests passed**（5.32s，`vitest-inspector-resume-lease.log`）；typecheck RC0（`typecheck-inspector-resume-lease.log`）；build **11.80s**（`desktop-build-inspector-resume-lease.log`）；`git diff --check` 通过。

**真实 Chrome 证据**：新探针 `check-command-center-inspector-resume-lease.cjs`（1440×900 light，真实 UX31 Admin 登录，真实自然响应）用 cancelled gen1 run `2e37d851-8410-4b28-9c17-f28285f99ca7` 与 completed gen0 run `f4a5dcc8-211c-4539-8c0f-1ccd924886e6` 打开指挥中心 Inspector 的「执行」页签；after **28/28**，临时回退 `AgentInspector.tsx` 与 `types.ts` 后 before **9/28**。自然值显示「租约代次 1」「租约持有者 resume:139493a9fc1a」「租约到期 昨天 01:27」；gen0 显示「0」且 owner/到期「未提供」。仅用浏览器内 route 替换 run detail 响应：`lease_generation: 3`、owner `resume:browser-only-holder`、到期 `2026-12-15T02:00:00Z` 显示真实格式与来源 title，三字段全 null 时分别显示「未提供」；随后 Node 读回服务端三字段未改变。四种 after 状态 1440 均无横向溢出，page errors 与 console errors 均为 []；4 张 after 截图已目检（`command-center-inspector-resume-lease-after-{leased,unleased,controlled-values,controlled-missing}-1440x900.png`）。

**边界**：第七十三轮只在指挥中心 Inspector 的「执行」页签显示同一运行详情已有的租约代次、持有者与到期时间；不启动/续租/接管租约，不改 API、SSE、权限、运行控制或续跑语义；Chrome 只验证读取与格式化，未覆盖真实续跑流程、其它 Inspector 数据覆盖或整页验收，P2 仍未完成。

## 77. 边界




当前七十三刀仍只是 P2 的开头，不等同 P2 完成：Agent Command Center 的任务树/Agent Tree/依赖 DAG 展开、节点边交互、Inspector 的数据覆盖、完整时间线回放、多 Run 切换、其它入口的 SSE 重连/去重、长时运行性能、网格拖拽/键盘完整路径仍未在这轮重做；P1 的完整组件 token/density 与逐页验收也仍未完成。本轮没有新增端点，不改变 tenant/user scope 或权限边界；第四十轮只对既有 `/api/agent/runs` 的 q 搜索增加相关度排序，前端在 q 下保留服务端顺序。Task Navigator 已可通过服务端 q 搜索账号历史运行，界面按 20 条分批展开首批最多 100 个根，并可在取满后用可选 offset 继续加载更早的根（同 q 搜索也会翻到下一页）；没有游标/总数接口，公开搜索路径在第四十轮已按相关度排序（同分仍按时间）。旧运行也可凭显式深链（例如 Team Run 的「打开指挥中心」）到达。直接以 child id 进入指挥中心时地址仍保留 child id，画面显示其归属根 TeamRun，当前选中项为根节点。Canvas 自动适配现在覆盖容器尺寸变化（用户手动缩放/重置/拖动优先，点「适配」或按 `0` 恢复跟随），本轮没有新增拖拽节点坐标或自动聚焦。Inspector 已让「风险天花板」「委派工具」「委派子运行」三项来自真实记录或 tree；其余数据覆盖、事件/文件审计和整页验收仍按 `未提供` 或真实记录展示，未新增服务端能力。第十轮之后，Task Navigator/Deep link/Canvas 等前九刀边界保持原样；当前四处 TraceFeed 调用点都不再把事件 payload.status 当作当前事件行状态。第十一轮只让 RunDetail 子运行的血缘解析到其真实根树，不改 API、权限或数据。第十二轮只修 RunDetail/PluginDetail 共享 `.detail-col` 的隐式网格轨道溢出（`grid-template-columns: minmax(0, 1fr)`），未改 DOM、数据、API 或权限。 第十三轮只把 Command Center 的运行状态文案改为 `runStatusMeta` 并增加 partial 摘要，未改全局账本 `statusMeta`、Team 聚合、SSE/API 或权限。第十四轮把 RunDetail 的顶层运行状态（页头、基本信息、状态分布）也迁到 `runStatusMeta`，步骤状态仍用通用 `StatusChip`；其它页面尚未迁移。第十五轮把 `RunStatusChip` 提升为共享 UI 组件，Team 看板（运行列表与看板头）及 Agent Timeline（页头与当前活动）的 partial 运行改用运行语义；第十六轮让 Agent Board 的 partial 回到已结束分组，并把其运行卡、最近运行、活动兜底与 Agent 目录 last-run 标签改用运行语义。Task/step/ledger 与 Agent 目录状态保持各自映射，其他运行状态入口仍未迁移。第十七轮只把「恢复上次工作」的运行状态标签从通用 `statusMeta` 改为 `runStatusMeta`；`recoveryPhase`、按钮、只读请求与人工决定逻辑不变，partial 仍不会被自动视为通过。第十八轮只把任务中心的 partial 运行纳入摘要与筛选并迁到运行语义状态文案，同时为五格摘要补了三档宽度与 ≤900px 两列布局；未改 API、SSE、权限、运行控制或其他状态语义。 第十九轮让 Task Navigator 的 q 在根自身字段之外，也能匹配同租户同用户的委派子运行的 Agent 名称、question 或运行 ID，并去掉前端对服务端搜索结果的本地二次过滤；当时仍受服务端最多 100 个匹配根和界面 20 条限制，无分页/相关度排序，只覆盖 root_run_id 指向根或直接 parent_run_id 的委派节点。第二十轮把 Team 看板回放/任务筛选的重置条件收窄到切换 TeamRun 或显式刷新；运行中 board 轮询只刷新看板，不再把回放到 `#1` 或清空 taskFilter。回放算法、事件排序/SSE、API、权限和运行控制未改；浏览器用真实终态 run 的受控 running 状态触发既有轮询，不是纯实时 active run 验收；Timeline 的完整回放/JSON 恢复仍未完成。 第二十一轮只给 Agent Timeline 运行中的 Run 加 8 秒 HTTP 快照轮询并修正完成后的当前活动文案；轮询复用既有列表/详情/账本/成本读取，不重启 SSE、不改事件 cursor、API、权限或运行控制，终态后停止；验证用真实终态 run 的受控 status，不是实际 active Agent Run 数据；Timeline 的完整回放/JSON 恢复仍未完成。第二十二轮只让 Task Navigator 对已取回的最近根/搜索匹配按 20 条展开并显示真实总数（`roots_only=true` 最大窗口 100），没有新增服务端分页/游标、相关度排序或超过 100 条的更早结果；不改 API 端点、权限、SSE 或运行控制。第二十三轮给 Agent Timeline 的实时事件流启用重连，并在流结束后用既有 TaskControl JSON 快照按 cursor 补齐事件、用快照 terminal 决定是否结束；不新增 API，不改权限、运行控制或其它页面。浏览器用正常提前结束的受控 SSE 截断验证，未覆盖真实断网/重试成功，也未处理快照超过单页 200 条的多页追完。 第二十四轮只让 Inspector 优先用现有 TeamBoard/审计，缺失时回退到 RunDetail 已有 `files_scope` / `worktree_id` / `device_id`，并显示 scope 的拒绝路径；不改权限、Files Scope 执行语义、API、SSE 或运行控制，不新增服务端字段，Worktree 显示的是记录 ID / branch、不新解析工作树。 第二十五轮只修 Agent Timeline 切换 `runId` 时旧详情、错误与重试按钮残留：绘制前清掉旧运行作用域状态，并用独立的 detail loading 提示；8 秒轮询与手动刷新保留当前详情。不改 API、SSE、权限或运行控制。浏览器用延迟真实详情响应验证该中间状态，未覆盖详情失败、快速连续切换或其它页面。 第二十六轮只让 TeamsPage 在 `selectedRunId` 变化时于绘制前清掉旧 board 和旧错误，空 board 期间复用既有「正在读取看板…」占位；手动刷新与 2.5 秒 board 轮询仍保留当前看板。不新增或修改 API、SSE、权限、运行控制或 Replay；浏览器只延迟真实 board 响应验证中间状态，未处理 404 静默、其它页面旧数据或快速连续切换的响应竞态。 第二十七轮让 Task Navigator 的每次非空改搜立刻撤销上一结果的可见性：搜索结果记录所属查询，`visibleRoots` 只接受与当前输入一致的查询；搜索开始时清空旧 `searchRoots`，成功时写入查询标记。不再在 250ms 防抖、在途请求或失败时露出旧 20 条与旧总数。只改前端可见状态与 `searchBusy`，不改服务端 q、搜索 scope、20 条展开、API、权限或运行控制。 第二十八轮：Agent Timeline 的 JSON 恢复在 `terminal` 后继续按 `next_after` 翻页到空页，并把 AbortSignal 传给底层快照读取；不改 API 端点/服务端契约、SSE、权限或运行控制。第二十八轮时 RunDetail 仍单页（第二十九轮已补上）；浏览器用受控 5 条一页的快照验证，不是实际 >200 条运行。 第二十九轮只让 RunDetail 的终态 JSON 快照恢复也按 `next_after` 翻到空页并传递 AbortSignal；不改 API 端点/服务端契约、SSE、权限或运行控制，不覆盖真实断网/重试成功。 第三十轮只让 Agent Timeline 的执行事件按关键词与范围在前端过滤、显示匹配/总数并在切换 Run 时清空筛选；不改 API/SSE/权限或运行控制，筛选不持久化，回放仍待做。 第三十一轮只让 Agent Timeline 的当前已加载、当前筛选后的事件按 `aggregate_version` 做纯前端回放（单步/自动播放、1x/2x/4x、暂停、退出；筛选或换 Run 退出）；不改 API、SSE、权限或运行控制，不持久化回放位置、不重新执行工具、不覆盖其它时间线， 第三十二轮把 Agent Timeline 的已加载事件回放抽为共享 `EventReplayBar`/`useEventReplay`，让 RunDetail 的执行事件也可单步/自动播放、切换速度、暂停、退出；只展示当前已加载事件的前缀，换 Run 会退出并恢复全量，不改 API、SSE、权限或运行控制，不持久化、不重跑工具、不覆盖完整时间线回放。 第三十三轮只让 RunDetail 用与当前 runId 匹配的 TaskControl 快照渲染动作、暂停原因与等待回答；不改 TaskControl 获取、API、SSE、权限或运行控制，不改其它页面，未覆盖真实 pending_question 或 active 运行压力。 第四十轮只让既有 q 搜索按相关度优先排序，并让前端在 q 下保留服务端顺序；不改匹配范围、scope、权限、SSE 或运行控制，不加入语义/向量相关性，未验证并发或超 100 匹配的相关度分页，P2 仍未完成。 第六十六轮只让 RunDetail 的「状态分布」显示同一运行详情已有的 `verification_summary`：已知值用与 Inspector 共用的本地映射，未知值保留原文，缺失显示「未提供」，不改 API、SSE、权限或运行控制；真实 135 条详情中 87 条 `not_run`、48 条为空，Chrome after 23/23 vs before 11/23，通过/失败/部分通过/未知值仅以浏览器内响应替换验证，未覆盖真实这些状态的样本、其它 RunDetail 字段或整页验收，P2 仍未完成。 第七十一轮只让 RunDetail 的「运行血缘」区显示同一运行详情已有的委派层级、子运行序号、根/父运行引用与委派步骤（根/父引用可跳转，0 为有效值，parent 为空显示「根运行」，缺失显示「未提供」）；不改 API、SSE、权限或运行控制，Chrome 以真实 completed delegated/root/legacy run 与仅浏览器内响应替换验证 after 37/37 vs before 11/37，未覆盖租约/续跑字段、完整运行树交互或整页验收，P2 仍未完成。

第三十四轮只给既有根运行列表增加可选 `offset` 与稳定的 `created_at DESC, id DESC` 次序，并让 Task Navigator 在已取回的 100 条本地展开完后按该 offset 请求下一页；不新增端点，不改 tenant/user scope、`q`/`roots_only` 语义或权限，不改 SSE 或运行控制；仍无游标/总数/相关度排序，未验证并发新增或删除下的分页一致性，P2 仍未完成。 第三十五轮只给共享 TraceFeed 增加按需展开原始载荷，并在 Agent Timeline 与 RunDetail 传入真实 payload；不改 API、SSE、权限或运行控制，展开状态不持久化，其它 TraceFeed 调用点不显示详情控件，P2 仍未完成。
 第三十六轮只让 Inspector 的「运行模型」在 run detail 没有扁平 model 时回退读取已有 definition_snapshot.run_model（扁平字段优先，坏 JSON/空值仍显示未提供）；不改 API/SSE/权限或运行控制，不推断或补造模型，不覆盖其它字段、其它页面或完整 Inspector 验收，P2 仍未完成。

第三十七轮只让 Inspector 的「结果」页显示 RunDetail 已有的 verification_summary 并翻译已知值（未知值原文、缺字段「未提供」）；不改 API/SSE/权限或运行控制，不推断或补造验证结论，不覆盖其它字段或整页验收，P2 仍未完成。 第三十八轮只让 RunDetail 的「基本信息」与副标题显示真实 Agent、模型、知识库 ID 和创建/更新时间；不改 API、SSE、权限或运行控制，不解析知识库名称/不推断默认值，不覆盖其它页面、字段或整页验收，P2 仍未完成。 第三十九轮只让 Inspector 的事件页签按需展开/收起单条事件的真实原始载荷（同一时刻仅一个，换 Run 或事件消失即收起、重新出现仍折叠）；不改 API、SSE、权限或运行控制，不持久化、不覆盖其它页签/页面或整页验收，P2 仍未完成。

第四十一轮只让 Agent Timeline 与 RunDetail 在事件流失败时给出明确的失败提示与手动重新连接入口，并让自动快照恢复成功后清空先前的瞬时错误；不改 API、SSE 协议、权限或运行控制，Teams/Command Center/Change Review 入口不变，探针是浏览器层 abort/403 而非真实外网断线，P2 仍未完成。 第四十二轮只让 TeamsPage 的 Replay 事件流失败时显示共享错误态与「重新连接」入口，在自动重连时保留事件并说明正在重连；不改 API、SSE 协议、权限或运行控制，Command Center、Change Review 与真实外网断开未覆盖，P2 仍未完成。

第四十三轮只让 Agent Command Center 的根与子运行事件流失败时显示 alert 与「重新连接」、聚合失败/重连连接状态，并通过共享 token 重新订阅根流与已挂载子流；不改 API/SSE/权限或运行控制，Chrome 仅覆盖真实 running 根流的初始 403→手动重连→5 条真实事件恢复，已收到事件断流和子流重连由组件测试覆盖，未覆盖 Change Review、真实外网断开、浏览器级子流失败或长时间重试，P2 仍未完成。

第四十四轮只让 Agent Timeline 的运行头与最近运行列表显示真实元数据、在摘要缺失时回退运行详情与 `definition_snapshot`，并把缺值显示「未提供」而非猜测默认；不改 API、SSE、权限或运行控制。Chrome 只验证列表外 running 详情回退与列表内 completed 现有元数据不回退，列表行真实缺值由组件测试覆盖，未覆盖其它页面、其它字段或整页验收，P2 仍未完成。

第四十五轮只让 Activity、Agent Board 与 Tasks 的缺失 Agent/知识库/模型显示「未提供」，名称缺失时用已有真实 ID、不猜测默认；不改 API、SSE、权限或运行控制。Chrome 用真实列表响应的受控缺值覆盖三个页面与天然缺 Agent 的任务树，未覆盖其它页面/字段或整页验收，P2 仍未完成。

第四十六轮只让 RunDetail 在「基本信息」显示真实耗时，并按既有 usage 事件摘要与成本账本显示 Token 与成本，缺失时明确「未提供」而非 0；不改 API/SSE/权限或运行控制。Chrome 用真实无 usage/成本记录的 completed run 验证耗时与未提供，并用只追加两个只读响应的受控探针验证汇总；没有自然账本数据，未覆盖其它页面/字段或整页验收，P2 仍未完成。

第四十七轮只给 Change Review 的共享手动重连接上「保留已收到事件、从最后 sequence 续传」：`useRealtimeEvents` 新增默认关闭的 `resumeOnReconnect`，只由 Change Review 的事件 hook 启用，其它页面默认重连仍从 0 开始、自动重试语义不变；不改 API、SSE 协议、权限或运行控制。Chrome 用受控 Change Review 会话与事件流验证 403 错误态→重连挂起期间保留 2 条事件→after=2 续传到 3 条并结束，before 重连会清空事件且从 after=0 开始；未覆盖真实外网断开、其它 Change Review 页面、其它页面或整页验收，P2 仍未完成。

第四十八轮只修 Agent Lens 对既有 Run 上下文快照 API 的响应适配：兼容 `{run_id, snapshots, count}` 包装并展示列表与 `content_retained:false` 的六条元数据；不改 API、SSE、权限或运行控制，不请求或展示正文，未覆盖其它入口或整页验收。Chrome 用真实 API 验证 after 15/15 vs before 4/15（旧版触发「界面启动失败」），P2 仍未完成。

第四十九轮只让 AgentInspector 的 Memory 概览与上下文「Memory 快照」读取同一 Run 的最新上下文快照的偏好与记忆分区，按真实状态、phase 与 attempt 展示，无快照或读取失败时如实「未提供」；不改 API、SSE、权限或运行控制，不展示记忆正文，未改 RunDetail 或其它 Memory 页面，未覆盖完整 Inspector 数据验收，P2 仍未完成。Chrome 用真实 API 验证 after 14/14 vs before 7/14，P2 仍未完成。

第五十轮只让共享的 `fetchRunEventSummary` 沿服务端 `next_after` 翻完全部分页并累计真实 usage Token 与事件数，空页、缺失或重复游标时停止；不改 API、SSE、权限或运行控制，不改其它页面/路由，不覆盖大规模真实运行或整页验收，P2 仍未完成。Chrome 用真实 run 的无 usage 基线和只读 JSON 汇总响应的受控多页载荷验证，after 15/15 vs before 8/15。 第五十一轮只让工作区历史对话重新打开时沿服务端 `next_after` 翻完最近 8 个 Run 的已有事件，补全过程、最终 usage 与上下文回执；不改 API、SSE、权限或运行控制，Chrome 用真实会话与只读 events 受控两页验证 after 20/20 vs before 9/20，未覆盖实时重连、轮询后续页或整页验收，P2 仍未完成。

第五十二轮只让工作区聊天在 SSE 缺少终态帧、改用运行轮询时，在终态收尾前按 `next_after` 读完后续事件页，审批等待轮询也读取完整事件；不改 API、SSE 协议、权限或运行控制。Chrome 在真实会话上用受控 SSE、run detail 与多页 events 验证 after 16/16 vs before 9/16，未覆盖真实断网、延迟多轮审批、所有聊天流入口或整页验收，P2 仍未完成。

第五十三轮只让运行成本账本读取、Agent Timeline 的按运行成本聚合、Agent Board 运行卡成本以及 RunDetail / Inspector 的成本说明按 `execution_id` 归集，不再错误采用 `agent_run_id`；不改 API、SSE、权限或运行控制，Chrome 用零账本的四个真实页面与只读 `/api/costs` 三行受控响应验证 after 20/20 vs before 9/20，未覆盖自然成本数据、两个全量账本窗口之外的历史、其它成本视图或整页验收，P2 仍未完成。

第五十四轮只让成本中心（Token 与成本）的成本明细在合法的空 `execution_id` 上显示「未归属运行」，并让 `CostEntry.execution_id` 与 API 的可空字段一致；不改 API、成本写入、权限、SSE 或运行控制，Chrome 在真实零账本上用只读 `/api/costs` 两条受控行验证 after 16/16 vs before 5/16，未覆盖自然有账本/其它成本视图或整页验收，P2 仍未完成。

第五十五轮只让 Agent Timeline 按服务端 `execution_id` 请求当前 Run 的成本账本（limit 500），不再从租户最近 200 条账本中筛选；不改 API、成本写入、币种、权限、SSE 或运行控制，Chrome 在真实零账本上以只读 `/api/costs` 受控响应验证 after 13/13 vs before 9/13，未覆盖自然账本、单 Run 超 500 条、其它成本视图或整页验收，P2 仍未完成。

第五十六轮只让 Agent Board 在 `load` 中按每个已加载 Run 的 `execution_id` 请求成本账本（limit 500），不再读取租户最近 100 条全局账本窗口；不改 API、成本写入、权限、SSE 或运行控制，Chrome 以真实零账本和只读 `/api/costs` 受控响应（旧窗口 100 条诱饵 + 当前 Run `$0.0123`）验证 after 13/13 vs before 8/13，未覆盖自然账本、单 Run 超 500 条、其它成本视图或整页验收，P2 仍未完成。

第五十七轮只让任务中心在首 100 个运行之后通过只读 `/agent/runs` 的 `offset` 手动加载更多任务；不改 API、权限、SSE 或运行控制，Chrome 以真实 133 条数据验证 after 15/15 vs before 9/15，未覆盖并发/运行数极大/写操作后的列表一致性、其它任务视图或整页验收，P2 仍未完成。

第五十八轮只让活动流在首 50 个运行后按服务器 `offset` 手动加载更多运行（满 50 条继续、短页停止，失败保留并可重试）；不改 API、`/inbox`、权限、SSE 或运行控制，Chrome 以真实 134 个运行 + 46 个 inbox 项验证 after 16/16 vs before 6/16，未覆盖并发/海量运行、其它筛选或整页验收，P2 仍未完成。 第五十九轮只让 Agent Timeline 的运行选择列表按只读 `/agent/runs` 的 `offset` 手动加载首 50 条之后的更早运行（满页继续、短页停止，失败保留并重试，手动刷新保留已加载窗口）；不改 API、SSE、权限或运行控制，Chrome 以真实 134 个运行验证 after 17/17 vs before 7/17，未覆盖单 Agent 超 500 条、其它页面/搜索筛选或整页验收，P2 仍未完成。
 第六十轮只给既有 `GET /api/audit-logs` 增加可选 `offset`，并让审计日志页先展示最近 200 条、按服务器 offset 手动加载更早记录（满页继续、短页停止，加载失败保留记录并可重试，刷新重置为最新 200 条），加载后可过滤到最老记录；仍只读管理员入口，不改其它端点、权限、SSE 或运行控制，Chrome 以真实 2001 条审计记录验证 after 18/18 vs before 9/18，未覆盖超大审计量、并发新增、保留期限或整页验收，P2 仍未完成。

第六十一轮只让工作区历史对话菜单按只读 `/api/agent/conversations` 的 `offset` 加载最新 20 条之后的更早对话（每页 20 条，满页继续、短页停止，失败保留已加载对话并可重试，重新打开重置为最新 20 条）；不为历史列表增加其它能力，不改删除、权限、SSE 或运行控制，Chrome 以真实 114 个对话验证 after 17/17 vs before 8/17，未覆盖并发新增/删除、极大历史量或整页验收，P2 仍未完成。

第六十二轮只让 Inspector 概览显示同一运行详情中已有的知识库、会话与 Agent 版本引用，并在缺失时显示「未提供」；不改 API、SSE、权限或运行控制，Chrome 以真实 completed run 的详情响应验证 after 19/19 vs before 7/19，未覆盖旧运行空值自然样本、其它 Inspector 数据覆盖或整页验收，P2 仍未完成。

第六十三轮只让 Inspector 的上下文页签读取同一运行详情已有的 `allowed_tools`，空数组显示「未限制（空名单）」并注明仍受风险上限与沙箱约束、非空显示真实工具名、缺失或无法解析显示「未提供」；不改 API、SSE、权限、风险上限、审批或沙箱语义，Chrome 以真实 completed run 的 `[]` 和仅浏览器内响应替换验证 after 16/16 vs before 8/16（134 个真实 run 的白名单均为空数组），未覆盖真实非空白名单、其它 Inspector 数据覆盖或整页验收，P2 仍未完成。

第六十四轮只让 RunDetail 的基本信息显示同一运行详情已有的 `allowed_tools`：空数组显示「未限制（空名单）」并注明仍受风险上限与沙箱约束、非空显示真实工具名、缺失或无法解析显示「未提供」，且与 Inspector 共用同一解析逻辑；不改 API、SSE、权限、风险上限、审批或沙箱语义，Chrome 以真实 completed run 的 `[]` 和仅浏览器内响应替换验证 after 16/16 vs before 8/16（134 个真实 run 的白名单均为空数组），未覆盖真实非空白名单、其它 RunDetail 字段或整页验收，P2 仍未完成。

第六十五轮只让 RunDetail 的基本信息显示同一运行详情已有的 Agent 版本、项目与任务引用，并在空值时显示「未提供」；不改 API、数据库、SSE、权限或运行控制，Chrome 以真实 completed run 与天然空值 run 验证 after 25/25 vs before 8/25（134 个运行详情中 115/88/64 条分别有值），未覆盖其它引用字段、并发修订或整页验收，P2 仍未完成。

第六十六轮只让 RunDetail 的「状态分布」显示同一运行详情已有的 `verification_summary`：已知值用与 Inspector 共用的本地映射（未知值保留原文），缺失显示「未提供」；不改 API、SSE、权限或运行控制，Chrome 以真实 `not_run`/空摘要与仅浏览器内响应替换验证 after 23/23 vs before 11/23，未覆盖真实 passed/failed/mixed 样本或整页验收，P2 仍未完成。

第六十七轮只让 RunDetail 的基本信息显示同一运行详情已有的 max_risk_level、sandbox_profile、approval_count、resume_count：风险显示运行时的生效值（restricted/只读收紧会注明），计数 0 是有效值、缺失显示未提供；不改 API、SSE、权限、风险或沙箱语义；Chrome 以真实三条 completed run 与仅浏览器内响应替换验证 after 33/33 vs before 12/33（135 条真实详情中 48 条 restricted、4 条 read_only），未覆盖其它字段或整页验收，P2 仍未完成。
 第六十八轮只让 RunDetail 的基本信息显示同一运行详情已有的 worktree_id、device_id 与 files_scope：复用 Inspector 的共享解析与渲染，缺失、空白或非法 JSON 显示「未提供」，空路径显示「无允许路径」「无拒绝路径」，不改 API、SSE、权限、沙箱或运行控制；Chrome 以真实 completed run 与天然空值 run 验证 after 28/28 vs before 9/28，格式错误与已解析对象仅用浏览器内响应替换验证，未覆盖其它字段或整页验收，P2 仍未完成。

第六十九轮只让 RunDetail 新增「能力快照」区，显示同一运行详情已有的能力模式、Harness、已选技能与按 tools 逐项统计的工具可用性（不采用 summary）；缺失/空/非法快照有明确状态，不改 API、SSE、权限或运行控制，Chrome 以真实 completed run 与天然空值 run 验证 after 34/34 vs before 11/34，空快照与非法 JSON 仅用浏览器内响应替换验证，未覆盖其它字段或整页验收，P2 仍未完成。

第七十轮只让 RunDetail 新增「运行定义」摘要区，读取同一运行详情已有的 definition_snapshot 的 name、agent_version、run_model、max_steps、tools（最多显示前 6 个名称）与 description，空快照、缺失和非法 JSON 有明确状态；不改 API、SSE、权限或运行控制，不展示 system_prompt/策略明细/原始整段 JSON；Chrome 以真实 completed run 与天然 `{}` run 验证 after 36/36 vs before 9/36，缺失与非法 JSON 仅用浏览器内响应替换验证，未覆盖其它字段或整页验收，P2 仍未完成。

第七十二轮只让 RunDetail 的基本信息显示同一运行详情已有的 lease_generation、resume_owner 与 resume_lease_expires_at：代次 0 是有效值，owner 缺失或为空白时显示「未提供」，到期时间用既有 fmtTime 格式并保留来源 title；不改 API、SSE、权限、运行控制或续跑/租约语义，Chrome 以真实 cancelled run（有租约）、completed gen2（owner 已清空）与 completed gen0 run 验证 after 30/30 vs before 11/30，受控值/缺失均只用浏览器内响应替换验证且服务端读回未变，未覆盖真实续跑流程、其它字段或整页验收，P2 仍未完成。

第七十三轮只让指挥中心 Inspector 的「执行」页签显示同一运行详情已有的 lease_generation、resume_owner 与 resume_lease_expires_at：代次 0 是有效值，owner 缺失或为空白时显示「未提供」，到期时间用既有 fmtTime 格式并保留来源 title；不改 API、SSE、权限、运行控制或续跑/租约语义，Chrome 以真实 cancelled gen1 run（有 owner/到期）与 completed gen0 run 验证 after 28/28 vs before 9/28，受控 gen3/owner/到期与全字段 null 只用浏览器内响应替换验证且服务端读回未变，未覆盖真实续跑流程、其它字段或整页验收，P2 仍未完成。
