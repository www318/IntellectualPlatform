# IPX 开发进度

更新日期：2026-12-15

## IPX Desktop 2.0 — Unified AI Workspace（2026-12-15 启动）

方向与验收口径见 [IPX Desktop 2.0 方案](desktop/ipx-desktop-2.0-plan.md)。这是产品级重构项目，不是零散 CSS 修补；按 P0 PR #2 工程验收 → P1 Design System → P2 Agent Command Center → P3 Development/Knowledge → P4 Enterprise/Automation → P5 Release 推进，保留现有业务路由、权限、Files Scope、Worktree 与审批安全边界。

- **P0 工程验收（进行中）**：[P0 基线](desktop/ipx-desktop-2.0-p0-baseline.md)、[59-view 源生成页面清单](desktop/ipx-desktop-2.0-page-inventory.md)、[P0 依赖/CSS/权限深审计](desktop/ipx-desktop-2.0-p0-deep-audit.md)。PR #2 分支 `codex/ipx-desktop-visual-refresh` @ `b32d3f8` 上本地 `npm run build`、`npm test`（72 files / 487 passed）、`cargo check --all-targets`、`cargo test`（200 passed）、`npm run tauri -- build --bundles app` 与原生 IPX 启动 smoke 通过；herdr-19 CSS PostCSS 解析通过，53 个可达状态的 250 个 selector 全部可注册、invalid 0（147 静态匹配，103 仅在 hover/dialog/Tauri 等状态），4 个外部 token 均有定义。GitHub Actions run 22298804347 的 **13 个 job 因账户计费注解在开始步骤前失败（steps 为空，main 同样失败）**，尚无 CI 绿灯；这是需要仓库 owner 处理的外部 blocker，不计作代码通过。发现 `modes.ts:83` 注释写 56 view、实际 59；`availability` 仍只有 available/planned 二值且 `MorePage.tsx:48-49` 二选一显示“规划中/可用”。本轮未修改运行时/CSS/业务页面，也未宣称 P1 或 2.0 完成。
- **P0 深审计（2026-12-15）**：新增只读可复验脚本 `desktop/scripts/audit-desktop-2.0.mjs` 与 `scripts/audit_desktop_permissions.py`，JSON 证据在 `build/desktop/qa/desktop-2.0/p0/{code-health,api-permissions}.json`。依赖图：212 个本地模块 / 63,050 行 / 859 条 import / 0 环；59 view→59 primary pages，58/59 直接、59/59 传递可达 UI Kit，54/59 可达文件名含 api 的模块（5 个为启发式未命中）；117 个 pages 文件 41,219 行，57 个含 raw `<button>` 共 382 个。CSS：42 文件 24,769 行，3,939 rules / 13,780 decls，303 个 exact selector 键重复（713 处），17 个 `!important`（9 文件），149 个 custom prop 中 51 个重复定义；`@layer` 0。权限静态分类：504 个 handler（497 唯一 path+method）中 220 个 admin guard、275 个普通 user、1 device、3 internal HMAC、5 个登录/身份 public；OpenAPI 无 tags/security 元数据，不能从 spec 推权限。P0 本地审计产物现已齐；Actions 仍为唯一退出 blocker，P1 尚未开始。
- **P1 Design System（2026-12-15，进行中）**：先修主题域而不是只改某个按钮。`desktop/src/herdr-19-ipx-refresh.css` 把 Aurora Blue 的 light/dark palette 从 `.window`、`.login-screen` 提升到 `:root`/`:root[data-theme]`，删除重复的 login token 块，并保留 `.window` 的 canvas 背景；`Dialog`/`Drawer`/`Popover` 通过 `createPortal(..., document.body)` 现在继承同一主题。真实 Chrome 计算值：修复前 27 个比较桌面 token 中 `:root` 与 `.window` 仅 light 6 个 / dark 5 个一致，修复后两边均 27/27。对真实 computed token 做 90 对 WCAG 对比度检查（正文 4.5:1、non-text 边框 3:1；半透明 soft 先与 surface 合成）：修复前 70/90 通过、20 失败，修复后 **90/90 通过**；调整了 muted/muted-2、light brand 系三档、line-strong、dark `--ipx-on-brand: #061c33`。新增只读脚本 `scripts/audit_design_contrast.py`、报告 `docs/desktop/ipx-desktop-2.0-p1-design-system.md` 与证据 `build/desktop/qa/desktop-2.0/p1/`；desktop typecheck、Vitest **72 files / 487 passed**、build 通过（12.83s，既有大 chunk 警告）。第二轮删除 `style-01`/`style-15` 旧 root palette，把 typography/metrics/focus/selected/rail/sidebar 归到 `herdr-19` 最终层（focus ring 改为实心新 brand 环），token 多处定义 51→47，CSS 24,769→24,611 行；对比度仍 90/90，Vitest 487，build 15.22s 通过。第三轮退休 legacy alias：36 个旧名逐项映射到 canonical token，758 处引用替换（20 个文件 + base 29 处），删除 `style-01-base.css` 的 45 个别名定义和整个旧 `:root` 块，radius/shadow 按等值映射到 `--ipx-radius-md`/`--ipx-radius-lg`/`--ipx-shadow-xs`/`--ipx-shadow-overlay`；style guard 新增旧别名禁用测试（487→488），真实 computed token 93 项与 1440×900 截图在 light/dark 同迁移前完全一致，对比度仍 90/90，typecheck/build 通过，custom prop 定义 149→104。第四轮组件级第一刀：Playwright 实测 `herdr-19` 基础 `.btn { min-height:32px }` 把 `style-02` 的 `.btn.sm {height:28px}` 实际撑成 32px（68 处 `btn sm` 受影响，`.ui-btn-icon.btn.sm` 28×32 非方形）；改为 `.btn.sm` 同时设置 height/min-height 为 `--ipx-control-h-xs`，`btn.sm.ui-btn-icon` 恢复 padding 0，`.btn.lg` 补 min-height token，`.send` 用 `--ipx-on-brand`。真实 computed：light/dark 均 default 32px、sm 28px、sm icon 28×28、lg 38px、wide 34px、input 34px；18 个 enabled 组件文字对比全过（min 5.00）。`style-guard.test.ts` +1 guard（总 489），typecheck、Vitest **72 files / 489 passed**（4.68s）、build 13.46s 通过。**边界**：legacy palette 与 alias 已退休；仍待收敛 47 个多重定义 custom property、hard-coded 旧颜色字面量、完整组件状态/密度 token、逐页七项验收、P2–P5 与正式 Release；未改 backend/权限边界。
- **P2 Agent Command Center（2026-12-15，进行中）**：[P2 记录](desktop/ipx-desktop-2.0-p2-command-center.md)。两刀都只改 Run Context Bar 的信息架构与真实回退。第一刀在真实 1440×900 Chrome 中把 `.acc-contextbar` 从 **118px 降到 60px**（1280×800 也 118→60），body y≈218→160，画布可见高度≈403→**461px**；移除 context bar 里重复的「聚焦」（全页保留 1 个），六个常驻操作收为「打开 Run / 取消运行 / 面板布局 ▾」，把收起导航、收起 Agent 详情、重置布局放进 `Popover`（Escape 关闭并归还焦点）；真实点击收起后 main 宽 542→**889**，可恢复。**第二轮用真实多 Agent 数据发现 60px 只对短标题成立**：root `fe75ca7a…` 的长标题让 context bar 回退到 **85px**（操作组 222→211，第三按钮换行；stats 被压到 453 而内容需 488），遂把 `.acc-ctx-actions` 设为 no-wrap/no-shrink、`.acc-ctx-stats` 设为 `flex:1 0 auto`，并在 ≤1279 让整条 header 换行、≤1320 的间距压缩覆盖到 1024。使用同一 R03 数据遍历 10 档宽度：1440/1366/1321/1280 为 **60px 一行**，1200/1100 为 96px，1080/1024 为 98px，900/640 为 136px；无 stats 裁切、无横向溢出、无 console/page error。新增 style guard 1 项（`style-guard.test.ts` **15 passed**），Vitest **72 files / 490 passed**，typecheck RC0，build RC0（12.60s，既有大 chunk warning）。证据在 `build/desktop/qa/desktop-2.0/p2/`（`command-center-long-title*.json/png`、`check-command-center-long-title.cjs`、`vitest-long-title.log` 等）。**第三轮修 Team Run → 指挥中心深链接**：真实打开旧 TeamRun 的「打开指挥中心」发现永远回到最新 Code Explorer（root `d424c017…` 被静默替换）。根因两层：`desktop/src/router.ts` 的 `ID_VIEWS` 漏 `agent-command-center`，导致 `routeHash`/`parseRoute` 丢 supervisor id；`AgentCommandCenterPage.loadRoots` 在 id 不在最近列表 top20 时回退 `list[0]`。修 `ID_VIEWS`、新增 `resolveLinkedRoot`（`fetchRunTree`，child→root_run_id 二次取根）并在 `loadRoots` 用 linked root 替换选中，失败不再展示无关 run。真实 Chrome：Teams 按钮→hash/d424/3 节点/正确标题，subtitle `Browser QA Fix Loop · Team Run #b97ca877`；直 root 与 child 深链同样到 d424，errors 空。新增回归测试（page 8/router 9，共 17 passed），全量 **72 files / 491 passed**，typecheck RC0，build 12.42s（既有 chunk warning）。证据 `deeplink-{before,after-root,after-teams-navigation,after-child}.json`、`command-center-deeplink-*.png`、`vitest-deeplink.log`。边界：Task Navigator 搜索仍只有最新 100/20 窗口、无服务端搜索分页；旧运行仅凭显式深链可达。**第四轮画布容器自适应**：真实从 1440 缩到 1280 时，3 节点 TeamRun 的 zoom 仍 100%，右侧节点被画布视口裁掉；根因是 `AgentTreeCanvas` 只在新 root 首次有宽高时 fit 一次后 disconnect observer。新增 `autoFit` follow mode 与持久 ResizeObserver：跟随态下容器尺寸变化会重新 fit；手动 ±缩放/重置/拖动关闭跟随，点「适配」或按 `0` 才重新开启；新 root 自动恢复跟随。真实 Chrome 旧 TeamRun `d424c017…`：1440 初始 100%（scroll 542×389），1280 **80%**（432×289）节点全在视口；手动放到 90% 后 1280→1100 仍 90%（允许滚动，不抢比例），点适配→**50%** 全在视口，回 1440→100%。新增 `AgentTreeCanvas.test.tsx` 3 例，全量 **73 files / 494 passed**，typecheck RC0，build RC0 12.53s（既有大 chunk warning）。证据 `command-center-canvas-resize.json`、`check-command-center-canvas-resize.cjs`、`vitest-canvas-resize.log` 等。**第五轮修 Task Navigator 的「TEAM RUNS」**：`/api/agent/runs` 原先不返回 lineage，前端用 `!parent_run_id` 时全部保留；真实 100 条窗口中 29 条 child，旧投影 top20 只有 15 根、混入 5 条子运行。`AgentRunListItem`/SELECT 增补 nullable `parent_run_id`/`root_run_id` 并同步 OpenAPI；`fetchActiveRootRuns` 改为 `root_run_id===run_id`（老服务端仅退回两字段均空）。真实 Chrome 1440×900：100 条 = 71 root（52 自指 + 19 legacy 空）+ 29 child；新 top20 与 expectedRootIds 全等，旧 5 child 全不再出现；点多 Agent root `fe75ca7a…` 显示 2 个节点，10/10 checks，console/page error 空。新增 API Vitest 6 passed、后端 pytest 2 passed；全量 **73 files / 495 passed**、typecheck、build 11.68s 通过；证据 `command-center-task-roots.json` 等。**第六轮 Task Navigator 服务端历史搜索**：真实旧 root `e9f72c89…` 不在初始 top20，输入完整运行 ID 后请求 `/api/agent/runs?limit=100&q=…&roots_only=true`，结果 1 条、`TEAM RUNS 1`，点击后 3 节点 TeamRun；清空恢复 20 根。`list_agent_runs` 新增可选 q（≤120，对 question/id::text/agent 名称搜索并转义 `%`/`_`）与 roots_only（含 legacy 根），沿用同租户+用户 scope；OpenAPI 同步。UI 250ms 防抖，含搜索中/无结果/失败重试与旧响应丢弃。目标 Vitest 16 passed、pytest 3 passed、相关后端 47 passed；全量 **73 files / 497 passed**、typecheck、build 14.04s 通过；13/13 浏览器 checks，无 console/page error；证据 `command-center-history-search.json` 等。**第七轮 Inspector 上下文的真实状态**：真实 100 条运行里 `standard/MEDIUM` 带能力快照的根（`1abf4b7a…`）被旧 UI 错误显示为风险天花板 `CRITICAL` / `可再委派 是`，旧 Team Run 根（`restricted/CRITICAL` 无快照）显示 `否（工具不可见）` 也是 sandbox 猜测。改为用 `RunDetail.max_risk_level`、`permission_mode`、`sandbox_profile` 镜像 runtime 规则得出**生效**上限（`read_only→LOW`、restricted 将 >MEDIUM 收紧到 MEDIUM），并在收紧时注明“由 restricted 沙箱收紧（记录 CRITICAL）”；「可再委派」改成「委派工具」，读取 `capability_snapshot_json` 里 `delegate_to_agent` 的真实状态/reasons（如 `快照不可用 · 未绑定`），无快照显示 `未提供`；并注明真实委派仍校验深度/并发/配额。新增 `AgentInspector.test.tsx` 4 例；真实 Chrome 修前 4 个 checks 失败、修后 **6/6 true**（`1abf4b7a` 风险 `MEDIUM`/委派 `快照不可用 未绑定`，`fe75ca7a` 风险 `MEDIUM` + 收紧提示/委派 `未提供`），console/page error 空；全量 Vitest **74 files / 501 passed**、typecheck、build 14.27s 通过；未改后端/权限。**第八轮 Inspector 委派子运行**：真实多 Agent 根 `d424c017…`（Team Run `b97ca877…`，tree 3 节点）有 2 个直接子节点，执行页签旧值却显示「根运行」；原代码用 `teamTask` 或 `delegation_depth` 猜。`AgentInspector.tsx` 新增 `runs`/`onSelectRun` props，按 `parent_run_id === node.run_id` 从真实 tree 算直接子节点并按 `child_sequence` 排序；展示 `2 个直接子运行` 与可点按钮（Workspace Coder · dcab7779、Browser QA · a92a4014），点击在指挥中心内选中 `a92a4014`，叶子显示 `0 个直接子运行`；`AgentCommandCenterPage.tsx` 传 `runs` 与 `setSelectedRunId`，样式复用 `linklike` 并加换行 gap 与 focus-visible。真实 Chrome 1440×900 light before→after：`根运行`→`2 个直接子运行`，0→2 个按钮，点击后 Inspector sub `运行 a92a4014 · 层级 1`，叶子 0 个；8/8 checks true、console/page errors 空。Inspector 单测 4→6，全量 Vitest **74 files / 503 passed**（5.08s）、typecheck RC0、build 13.54s（既有 chunk warning）。**边界**：仅列当前已加载 tree 的直接子运行，不递归后代；**第九轮 Timeline 事件行状态**：真实终态 TeamRun `d424c017…` 的 context bar 显示「运行中 0、完成 3」，但 65 个历史 `.trace-row` 全部带来自事件 `payload.status` 快照的 chip（含「运行中」「已成功」「等待审批」），前 8 行全是「运行中」；SSE 只从两个 completed 子运行回放事件，根无 event。`ExecutionTimeline.tsx` 不再把历史 `entry.status` 转成 TraceFeed 当前状态 chip，当前状态仍由泳道/画布/Inspector 的 run 真值呈现，错误筛选仍用原始 status；新增 page 回归断言 0 个 `.trace-row .chip`。真实 Chrome before→after：65→0 个 chip、65 行与「完成 3」不变，6/6 checks、console/page errors 空；目标 Vitest 10 passed、全量 **74 files / 504 passed**（4.91s）、typecheck RC0、build 13.52s（既有 chunk warning）。证据 `command-center-timeline-status*.{json,log,png}`、`check-command-center-timeline-status.cjs`、`vitest-timeline-status*.log`。`RunDetailPage` 同类 TraceFeed 快照状态当时未改（第十轮已补），后端/SSE/权限未变。 **第十轮 RunDetail 事件状态**：真实已完成子运行 `a92a4014…` 详情 API `completed`、6 步完成，事件 JSON 36 条（payload status：running27/waiting_approval2/succeeded7），但修前 RunDetail「执行事件」36 行带 36 个 chip（运行中/等待审批/已成功），与顶栏和状态分布矛盾。新增纯映射 `runDetailTrace.ts` 的 `runDetailTraceEntry()`，保留 id/sequence/timestamp/type/detail/durationMs、**不返回 status**；`RunDetailPage.tsx` 改为 `events.slice(-200).map(runDetailTraceEntry)`，新增 2 tests。真实 Chrome before→after：36→36 行、36→0 chip，6/6 checks、console/page errors 空；目标 12 passed、全量 **75 files / 506 passed**（4.96s）、typecheck RC0、build 12.95s。证据 `run-detail-timeline-*`、`check-run-detail-timeline-status*`、`vitest-run-detail-status*`。现四处 TraceFeed 调用点都不再把 payload.status 当行状态；未改后端/SSE/权限。 **第十一轮 RunDetail 子运行血缘**：新增 `fetchRunLineageTree`，child 的 `/runs/{id}/tree` 只返回自己（count1，但节点 root_run_id=d424）时再取根树。真实 Chrome：运行血缘「1 个运行/没有父/子记录」→「3 个运行」，3 行 d424→dcab7779→a92a4014 且 child 选中；before/after 共 9 checks、console/page 错误空。目标 API 9 passed；全量 **75 files / 508 passed**（4.95s）、typecheck RC0、build 12.98s。证据 `run-detail-lineage*`、`check-run-detail-lineage*`、`vitest-run-lineage*`；未改后端/API/权限。 **第十二轮 RunDetail 右列横向溢出**：1440×900 真实 `a92a4014…` 详情页 `.view[data-panel="task-detail"]` scrollWidth 1508 / clientWidth 1132，`.detail-grid` 1465/1046，右 `.detail-col` 840/421，右列 panel 宽 840、right 1816（viewport 1440）；1280/1024/768 同样横向溢出。根因是 `.detail-col { display:grid }` 没有显式单列轨道，隐式 auto track 按 nowrap 的 `.acc-run-question` min-content 840px 撑开。`style-05-tasks-knowledge.css:173-178` 增加 `grid-template-columns:minmax(0,1fr)`，style-guard 加断言（16 passed）；真实 Chrome before→after：四档 view scrollWidth/clientWidth 全部回到相等（1440 1508/1132→1132/1132、1280 1414/972→972/972、1024 871/744→744/744、768 856/508→508/508），右列 panel 840→421 / 360 / 683 / 476，before 4 项溢出 checks false、after 8/8 true、console/page error 空；全量 **75 files / 509 passed**（5.02s）、typecheck RC0、build 14.10s。证据 `run-detail-layout*`、`check-run-detail-layout*`、`vitest-run-detail-layout*`；未改数据/API/权限。 **第十三轮 TeamRun partial 状态**：真实 TeamRun `30071cf1-8da7-4c10-96ae-100582653d1d` 的 supervisor `58f26acc-f585-479a-9b05-dbfbd3cd3a3b` 为 `partial`（tree 3 节点：root partial、两 child completed，board 一 SUCCEEDED 一 FAILED）。修前 Command Center 把根标成账本词「存在缺口」、摘要只有「运行中 0 / 完成 2 / 失败 0」而 Agents 为 3、画布显示 raw `partial`。新增 `runStatusMeta`（不改全局账本 `statusMeta("partial")`），Command Center 根/Navigator/Inspector/树行改用「部分完成」，canvas `shortStatus` 补 partial，并条件显示「部分完成 N」摘要；`AgentRunState` 加 partial，新增 `run-status.test.ts` 3 例与 page partial 回归。真实 Chrome 1440/1280/1024/768×900 before→after：root chip 存在缺口→部分完成、stat chips 加入 `部分完成 1`、canvasStates `partial`→`部分完成`、nav/inspector 存在缺口→部分完成；after 11/11 checks，四档无换行/裁切/横向溢出，console/page error 空。目标 Vitest 5 files / 26 passed；全量 **76 files / 513 passed**（5.20s）、typecheck RC0、build 13.88s（既有大 chunk warning）。证据 `command-center-partial-status*`、`check-command-center-partial-status.cjs`、`vitest-partial-status*`。边界：当时 RunDetail 等页面仍用通用 statusMeta（第十四轮已迁移 RunDetail 顶层状态），未改 API/Team 聚合/SSE/权限。 **第十四轮 RunDetail partial 状态**：真实 TeamRun `30071cf1…` 的 supervisor `58f26acc…`（`/api/agent/runs` 返回 partial，tree 3 节点 root partial + 两 child completed）在 RunDetail 页头、基本信息 `.more`、状态分布的运行状态三处仍显示账本词「存在缺口」（右侧血缘已用「部分完成」）。`RunDetailPage.tsx` 新增导出的 `RunStatusChip`（用 `runStatusMeta`）并替换顶层两处 chip，基本信息 `meta` 改用 `runStatusMeta(detail.status)`；步骤 `StatusChip` 保持不变。新增 `RunDetailStatus.test.tsx` 2 例。真实 Chrome 1440×900 before→after：headerChips `[已结束,存在缺口]`→`[已结束,部分完成]`、basicInfoMeta 与 distributionChips 均存在缺口→部分完成、页面「存在缺口」计数 3→0；after 10/10 checks，documentWidth 1440、console/page errors 空；before 4 项 false。目标 Vitest 3 files / 7 passed；全量 **77 files / 515 passed**（5.11s）、typecheck RC0、build 12.56s（既有大 chunk warning）。证据 `run-detail-partial-status*`、`check-run-detail-partial-status.cjs`、`vitest-run-detail-partial*`。边界：仅 RunDetail 顶层运行状态；步骤状态、其它页面、API/SSE/权限未改。

**第十五轮 Team 与 Timeline partial 状态**：真实 TeamRun `30071cf1…` 的 supervisor `58f26acc…` 在 Agent Team 选中 rail 与看板头仍显示「存在缺口」/raw `partial`，Agent Timeline 页头与当前活动也是「存在缺口」。新增共享 `desktop/src/app/ui/RunStatusChip.tsx`（`runStatusMeta`），`RunDetailPage` 改用它并删本地导出；`TeamsPage.tsx` 的运行 rail/看板头/Insight 与 `AgentTimelinePage.tsx` 的页头/当前活动迁到运行语义，Task/step/ledger 的 `statusMeta` 保留。新增 `TeamsPage.test.tsx`、`AgentTimelinePage.test.tsx` 各 1 例；目标 Vitest 4 files / 7 passed（503ms），全量首次遇到 auth recovery 1 例超时（单独重跑 2/2 通过），再跑全量 **79 files / 517 passed**（4.76s），typecheck RC0、build 12.53s。真实 Chrome 1440×900 before→after：`selectedRunChip` 存在缺口→部分完成、`boardMore` `partial · …`→`部分完成 · …`、rail 8 个存在缺口→8 个部分完成、Timeline 页头存在缺口→部分完成、当前活动 `已结束 · 存在缺口`→`已结束 · 部分完成`；14 项 checks 修后全 true、修前 7 项 false，task chips 始终为 [已成功,失败]，documentWidth 1440、console/page errors 空。边界：只迁移 Team 看板与 Timeline 的运行显示，Generic task/step/ledger 映射、API/SSE/权限均未动；当时未迁移的 Agent Board 已在第十六轮补上，其余入口仍未迁移。

**第十六轮 Agent Board partial 运行**：真实 `/api/agent/runs?limit=50` 50 条中 46 completed、2 failed、2 partial（Browser QA）。`AgentBoardPage.tsx` 的 `DONE_STATUSES` 不含 partial，它不属于 Needs You/Working/Done 任一分组而被静默丢掉；本地 `StatusChip`、`activityText` 兜底和目录 `last_run_status` 也走通用 `statusMeta`，会显示账本词「存在缺口」。改 `DONE_STATUSES` 增加 partial，运行卡与最近运行改用共享 `RunStatusChip`，`activityText` 兜底与目录 last-run 改用 `runStatusMeta`，其他 task/tool/目录状态保持。新增 1 例（共 4）。真实 partial 按 updated_at 排第 33/37，浏览器用实时 API 四条真实记录的受控子集（2 completed + 2 partial，并把 Browser QA 目录 last-run 设为 partial）：before `已结束 2`、无 partial 卡、目录与最近运行「存在缺口」；after `已结束 4`、两张 partial 卡均「部分完成」、目录与最近运行「部分完成」、无「存在缺口」；12 项 checks 修后全 true、before 6 项 false，无 console/page error、documentWidth 1440。目标 4 passed，全量 **79 files / 518 passed**（5.09s），typecheck RC0、build 12.58s。边界：只改 Agent Board 的 partial 分类与运行显示，未改其他入口、后端/API/SSE/权限；浏览器 after 使用裁剪后的真实响应，不能替代完整 50 行页面验收。

**第十七轮 Recovery 恢复卡片的 partial 状态**：真实 partial TeamRun `30071cf1…` 的 board `run.status=partial`，以一条由该真实 run 构造的 localStorage 恢复索引打开「恢复上次工作」后，修前 `RecoveryResume.tsx` 的 `stateLabel` 走通用 `statusMeta` 显示「运行状态 · 存在缺口」；改为 `runStatusMeta` 后显示「部分完成」。`recoveryPhase` 与按钮未变，partial 仍为 needs-decision，显示「需要决定：上次操作可能已经执行」和「暂不恢复 / 查看结果，必要时转人工处理」，不自动重试。真实 Chrome 1440×900：修前 runState 存在缺口、dialogHasLedgerGapLabel true；修后 runState 部分完成、dialogHasPartialLabel true、无存在缺口；10 项 checks 修后全 true、修前 2 项 false，25 个 API 请求均 GET、console/page errors 空，documentWidth 1440，对话框 520×402。新增 1 例（RecoveryResume 共 11 tests passed）；全量 **79 files / 519 passed**（5.00s）、typecheck RC0、build 12.45s。边界：仅改恢复卡片运行状态标签，不改 phase/索引/按钮/API/权限或其它状态语义，未测其它视口。

**第十八轮 任务中心 partial 运行**：实时 `/api/agent/runs?limit=100` 当前 100 条 = 75 completed、17 failed、8 partial（partial 位置 36/40/55/59/63/67/71/74）。Task Center 首屏摘要原本只统计 running/queued/completed/failed，漏掉 8 条 partial；运行表状态列用通用 `statusMeta`，第 2 页两条 partial 显示「存在缺口」；也没有「部分完成」筛选 tab。`TasksPage.tsx` 增加 partial 计数与筛选 tab、删除本地 `StatusChip` 改用共享 `RunStatusChip`（运行表与运行任务树/子任务）；`.task-stat-row` 为五列摘要，≤900px 两列且最后一格跨列。新增 1 例（TasksPage 3 passed）；全量 **79 files / 520 passed**（4.81s），typecheck RC0、build 12.71s。真实 Chrome 1440×900（并切 1024/768，实时 API 未拦截）：修前摘要「运行中 0 / 排队中 0 / 已完成 75 / 失败 17」、无「部分完成」tab，第 2 页两条 partial chip 为「存在缺口」；修后摘要增「部分完成 8」，第 2 页为「部分完成」且无「存在缺口」，点击「部分完成」筛出 8 行全部「部分完成」。14 项 checks 修后全 true、修前 5 项 false，三档无横向溢出，console/page errors 为空；2 次 `/api/health` ERR_ABORTED 属视口切换。边界：只处理任务中心 partial 计数、显示、筛选与摘要响应式；其他过滤/统计、task/step/tool 的通用 statusMeta、API/SSE/权限/运行控制未改。
**第十九轮 Task Navigator 的委派 Agent 搜索**：真实 `/api/agent/runs?limit=100&roots_only=true&q=Workspace%20Coder` 修前只有 15 个根自身 Agent 为 Workspace Coder 的 TeamRun；遍历 99 个根发现 13 个由 Browser QA 运行、含 Workspace Coder 子运行的根（如 `d424c017…`，3 节点 TeamRun）被漏掉。`services/api/routers/agent.py` 的 q 加同 tenant/user 的 `EXISTS` 子查询，匹配 root_run_id 指向该根或直接 parent_run_id 的子运行 question/id/agent 名；`AgentCommandCenterPage.tsx` 删除 `filteredRoots` 二次本地 matchesRun 过滤，TEAM RUNS 计数与列表直接用服务端返回的 visibleRoots。真实 Chrome 1440×900 light（不拦截 API）：修前 API 15/页面 TEAM RUNS 15，修后 API 28（15 直接 + 13 委派）、页面 top20 含 13 个 Browser QA 委派根，点 d424c017 得到 3 节点与 Browser QA Fix Loop，清空恢复 20 根；after 15/15 checks，before 6 项 false，console/page error 空。目标 Vitest 2 files / 21 passed，pytest 定向 1 passed；全量 Vitest **79 files / 521 passed**（5.46s）、`tests/test_workbench_api.py` 3 passed，typecheck RC0、build 12.99s。边界：只扩展已有 q 的搜索语义与前端搜索投影，仍最多 100 匹配根/显示 20 条、无分页或相关度；不改 roots_only、权限、SSE、运行控制或全局 statusMeta。


**第二十轮 Team 看板运行中轮询保留回放与筛选**：运行中的 Team 看板每 2500ms 轮询 board，而 `TeamsPage.tsx` 的 board fetch effect 依赖 `[selectedRunId, reloadKey, boardPoll]`，每次请求都会把 `replay.index` 重置为 0、停止播放并 `setTaskFilter(null)`。将重置动作拆到独立 effect（依赖 `[selectedRunId, reloadKey]`），board 轮询只刷新数据；新增 fake-timer 回归（running board、3 个事件，点“下一步”到 `#2` regression，2600ms 轮询后仍为 `#2` 且高亮仍在；修前失败）。真实 Chrome 1440×900 light 以真实 completed TeamRun `b97ca877…`（6 events、2 tasks）只在 board/list 响应把 status 改成 running、completed_at 置空以保留真实轮询（其余任务、统计、事件和其它 API 未改）：修前步进至 `#4` 并高亮 regression，轮询后回落 `#1`、无高亮、下一步到 `#2` fix；修后轮询后仍 `#4`、高亮 regression，下一步 `#5`。after 11/11 checks true，before 3 项 false（`replayPositionSurvivesPoll`、`taskFilterSurvivesPoll`、`replayStillAdvancesAfterPoll`），console/page errors 均空；2 次 `/api/health` 与 2 次 events 请求 ERR_ABORTED 属导航中断。目标 `TeamsPage.test.tsx` 2 tests passed；全量 **79 files / 522 passed**（5.19s），typecheck RC0、build 13.47s；日志 `vitest-team-replay-poll*.log`、`typecheck-team-replay-poll.log`、`desktop-build-team-replay-poll.log`，证据 `check-team-replay-poll.cjs`、`team-replay-poll-{before,after}.json` 与 `-{initial,stepped,after-poll,after-next}-1440x900.png`。边界：仅修轮询对回放/筛选的副作用，未改 SSE、回放算法、事件排序、API、权限或运行控制；用受控 running 状态验证，不是纯实时 active TeamRun 验收。

**第二十一轮 Agent Timeline 运行中每 8 秒刷新**：AgentTimeline 页脚原本写“运行中每 8 秒刷新”，但页面只有首次读取、没有计时器；在真实 completed run `b0bb7221…`（4 steps、21 events）的列表/详情响应中只把 status 先设为 running、6 秒后设回 completed（其余字段与 API 不改）验证，修前状态一直停在运行中，修后约 8141ms 自动读到已完成。`AgentTimelinePage.tsx` 增加 `ACTIVE_RUN_REFRESH_MS = 8_000`，仅当 `runs.some(isActiveRunStatus)` 时以 `setInterval` 递增 pollTick，列表及 detail/ledger/cost effect 依赖 pollTick（不改变 SSE key/cursor）；当前活动提示改为 `active && !terminal ? "实时刷新中" : "事件流已结束"`，因为 Agent Run SSE 无 done 事件、terminal 不更新。新增 2 个 fake-timer 用例（运行中 8 秒后读取新结果并停止；终态不启动轮询），目标 3 passed；全量 **79 files / 524 passed**（5.47s），typecheck RC0、build 13.95s。真实 Chrome 1440×900 light：after 初始 `运行中`/`实时刷新中`，轮询后 `已完成`/`事件流已结束`，list/detail/SSE 计数 2/2/2→3/3/2，轮询间隔 8141ms，之后不再请求；before 始终 2/2/2、停在运行中；after 15/15 checks，before 6 项 false，无横向溢出、console/page errors 空。边界：只补页脚的 8 秒 active-run 刷新及状态文案，不改 API/SSE/权限/运行控制，验证用真实终态 run 的受控 status。

**第二十二轮 Task Navigator 按 20 条分批展开**：Task Navigator 最近列表与搜索结果原来取回后一律截成 20 条且没有更多入口。`fetchActiveRootRuns` 现在无条件请求 `roots_only=true` 的最大 100 条窗口，`AgentCommandCenterPage` 用 `rootLimit=20` 只渲染前 20 条、`显示更多（还有 N 条）` 每次加 20；`.acc-nav-count`/`TEAM RUNS` 显示已取回的全部根数，搜索文本变化或清空时重置到 20。真实 Chrome 1440×900 light、不改 API 响应：all-root 100 条、q=Workspace Coder 28 条；after 初始 100/20 条、4 次展开 20→40→60→80→100，搜索 28/20 条再展开至 28，清空回 100/20 条且 active 不变，19/19 checks true；before 9 项 false（计数只 20、无 more、无 roots_only 请求等）。目标 2 files / 23 tests，全量 **79 files / 526 passed**（5.62s），typecheck RC0、build 12.57s。边界：只改取数窗口与前端分批展开，无新增端点/服务端 offset、无相关度排序，服务端仍最多 100 个根，超过 100 的更早结果仍截断；不代表 P2 完成。


**第二十三轮 Agent Timeline 断流 JSON 恢复**：Agent Timeline 的 `useRealtimeEvents` 原为 `reconnect: false` 且没有 `recover`；Agent Run SSE 没有 `done` 事件，真实 completed run `b0bb7221…` 有 21 条持久化事件，但只有前 3 条 SSE 帧就断流时页面显示 `3 条`（`#1`–`#3`、`context.bill`）且没有后续恢复。`AgentTimelinePage.tsx` 导入 `getControlTaskEvents`，在 realtime 配置中删除 `reconnect:false`（默认可重试），增加 `recover(after)`：用 TaskControl JSON 快照按 `after+index+1`/`toItem` 补齐，`cursor=page.next_after ?? after`、`terminal=page.terminal`；8 秒 HTTP 轮询与 SSE cursor 互不重置。测试用 `vi.hoisted` 捕获 source，补 1 例（该文件 4 passed）。真实 Chrome 1440×900 light 只拦截 SSE、用前 3 个真实事件块后正常结束：修前 `3 条`、3 行、`#1`–`#3`、无恢复请求；修后 `21 条`、21 个唯一序号 `#1`–`#21`、当前活动为 `执行成功`，收到 `?after=3` 的 JSON 恢复请求；after 10/10 checks 全真、before 3 项假、console/page errors 为空。全量 **79 files / 527 passed**（5.31s），typecheck RC0、build 12.69s。边界：只用正常提前 EOF 的受控截断验证，不含真实断网/重试；快照仍单页 200 条，terminal 仅表示运行终态，未实现多页追完；未改后端/API/权限/运行控制/其它页面。

**第二十四轮 Inspector 使用运行详情已有的环境字段**：Inspector 的 Worktree/设备只从 TeamBoard 或文件访问审计推导，Files Scope 只读 TeamBoard。真实 completed root `c962da24-c1c4-4841-b615-3a5811daeb1b` 的 `/api/agent/runs/{id}` 已含 `files_scope`（allowed `**`、denied `**/*.bak`、Read/Write on、Delete off）、`worktree_id`、`device_id`，却无关联 TeamRun（`/api/team-runs?limit=1&supervisor_run_id=…` = 0）且 audit 为 0 条；另一账号内 64 个 run 也带这三字段。`AgentInspector.tsx` 解析 RunDetail scope，优先 TeamBoard、缺失时用 detail scope；Worktree 依次取 TeamTask branch / audit / detail.worktree_id，设备取 audit / detail.device_id；`renderScope` 补显示 denied_paths。`RunDetail` 类型新增三字段，测试补 1 例（AgentInspector 7 passed）。真实 Chrome 无 API 拦截，1440×900 light：before 三项全「未提供」；after 显示 worktree `683e1226…`、device `5b80b151…`、Files Scope `** · Read on · Write on · Delete off` + 拒绝 `**/*.bak`，11/11 checks 真、before 5 false，console/page error 为空。全量 **79 files / 528 passed**（5.48s），typecheck RC0、build 12.49s。边界：只复用现有 RunDetail 字段做前端展示，不新增端点/不改权限、Files Scope 语义、审批或运行控制；Worktree 显示记录 ID / Team Task branch，不解析新分支；Memory 等其它 Inspector 数据与整页验收仍未完成。


**第二十五轮 Agent Timeline 切 Run 不再沿用上一运行详情**：`AgentTimelinePage` 原地换 `runId` 时旧 detail/ledger/costs 不清，`loading` 又来自列表，真实 completed run 的详情被延迟显示时，新标题「汇总今天的变更」（b0bb7221）下仍显示旧 failed run `f630e4e7…` 的「失败」、旧步骤 2、旧失败原因 `no online device…` 与「重试运行」按钮（`onRetry` 已绑新 runId），新 21 条事件已出现且加载框未出现。改用 `useLayoutEffect` 在 `runId` 变化绘制前清 `detail`/`ledger`/`costs`/`error`，新增独立 `detailLoading` 并在 detail Promise `.finally` 清掉；重置只依赖 `runId`，8 秒 poll / 手动刷新仍保留详情。新增 deferred-run 和 manual-refresh 两例（AgentTimelinePage 6 passed）；修前红测 1 failed | 4 passed。真实 Chrome 只延迟 B 的详情响应随后续到真实 API：after 18/18 真，before 13/18 真（5 项为 loading、状态、旧步骤、旧错误、旧重试按钮）；console/page errors 为空。全量 **79 files / 530 passed**（5.78s），typecheck RC0、build 13.23s。边界：只修 AgentTimeline 切 run 的旧详情残留，不改 API/SSE/权限/运行控制，未覆盖 detail 失败或快速连续切换；其它候选未改，P2 仍未完成。

**第二十六轮 Team 看板切换运行不再显示上一看板**：`TeamsPage` 的 `selectedRunId` 变化后保留旧 board，`TeamEmpty` 只在 board 为空时显示「正在读取看板…」。真实 source `b97ca877…`（已完成，2 任务 / 完成 2 / 失败 0）点击到 target `30071cf1…`（部分完成，完成 1 / 失败 1），只延迟 target 的真实 `/board` 响应，切换后列表高亮与 hash 已是 target，右侧仍是 source 的 objective、统计与旧任务卡，加载框没出现。`useLayoutEffect` 仅在 `selectedRunId` 变化时、绘制前 `setBoard(null); setError(null);`；不依赖 `reloadKey` / `boardPoll`，手动刷新和 2.5 秒轮询仍保留当前看板。新增两例：切换后旧任务消失、`.team-board-panel` 不存在并显示加载占位，释放后显示新任务；手动刷新请求期间保留当前任务且无加载占位。修前 targeted 1 failed | 3 passed；修后 TeamsPage 4 passed。真实 Chrome 只给 target board 请求加本地 gate，不发改响应体：after 17/17 真，before 14/17 真（3 项 false：加载占位、旧 board 应为空、旧统计应为空）；console/page errors 为空。全量 **79 files / 532 passed**（5.72s），typecheck RC0、build 13.10s。边界：只修 TeamsPage 切换 TeamRun 的旧看板残留并保留手动刷新/轮询，不改 API/SSE/权限/运行控制，未处理 404 静默、其它页面旧数据或快速连续切换竞态；P2 仍未完成。

**第二十七轮 Task Navigator 改搜不再露出上一搜索结果**：`visibleRoots` 在 query 改变后仍取上一查询的 `searchRoots`，从真实 `Code Explorer`（25）改搜 `Workspace Coder`（28）时，250ms 防抖与在途窗口同时显示「正在搜索历史运行…」、旧 20 条与旧计数 25；失败后旧结果也会留在 ErrorState 下。`AgentCommandCenterPage` 新增 `searchResultText`：只有结果所属查询等于当前 query 才暴露；`searchBusy` 在结果不属于当前查询时为真；新搜索开始清 `searchRoots`，成功时写入查询标记，清空时一并清。新增 deferred 改搜测试（成功、失败都不留旧结果），AgentCommandCenterPage 15 passed；修前 1 failed | 14 passed。真实 Chrome 只 gate 第二查询的真实响应、不改响应体：修后 16/16 checks true（在途 `ids=[]`、count 0、aria-busy 与加载文案），修前 14/16（在途仍是旧 20 条与旧计数）；console/page errors 为空。全量 **79 files / 533 passed**（5.65s），typecheck RC0、build 12.95s。边界：只改 Task Navigator 旧结果可见性，不改服务端搜索、API、权限或运行控制；失败→重试仅由单测覆盖，P2 仍未完成。

**第二十八轮 Agent Timeline 的终态快照恢复翻完所有页**：`TaskControlEventPage.terminal` 只表示 run 已终态，不代表默认 200 条的一页已经取完。旧 recover 第一页带 terminal 就返回，截断 SSE 之后的快照只恢复到 8 条。改为按 `next_after` 逐页读取，空页、cursor 不前进或非终态才停；fallback 序号用页起点 cursor，并把 AbortSignal 传到底层快照请求。新增 200+2+空页的 202 条多页测试，7 passed；修前 2 failed | 5 passed。真实 Chrome 用 completed run 的 21 条真实事件、SSE 截到 3 条、真实快照按 5 条一页受控提供：修后请求 after=3/8/13/18/21，得到 #1..#21 全部 21 条，14/14 checks true；修前只请求 after=3、只有 8 条，5 项 false；console/page errors 为空。全量 **79 files / 534 passed**（6.01s），typecheck RC0、build 14.41s。边界：只修 Agent Timeline 的终态多页恢复并给快照读取加可选 signal，不改服务端契约、SSE、权限或运行控制；RunDetail 仍单页，浏览器是受控分页而非实际 >200 条运行，P2 仍未完成。

**第二十九轮 RunDetail 的终态快照恢复同样翻完所有页**：`RunDetailPage` 的 recover 仍是单页写法，而 `TaskControlEventPage.terminal` 只表示运行已终态，不代表默认 200 条的一页已取完；旧实现第一页就返回，`runRealtimeLoop` 在终态 settle，SSE 被截断后的其余持久化事件不再补齐。改为与 Agent Timeline 相同的循环：从 `after` 的 cursor 开始逐页调用 `getControlTaskEvents(runId, cursor, signal)`，fallback 序号用该页起点 `pageStart + index + 1`，`cursor` 取 `next_after`；只有终态、非空页且 cursor 前进时才继续，直到空页、非终态或 cursor 不再前进。复用上一刀已有的可选 AbortSignal，不改 `api.ts`、后端、SSE、权限或运行控制。新增 `RunDetailPage.test.tsx`（此前没有该测试）：第一页 200 条（4..203）、第二页 2 条（204/205）、空页，断言请求 after=3/203/205 且均带 signal、累计 202 项、cursor 205；旧源码红测 `expected 203 to be 205`，修后 1 passed。真实 Chrome 用 completed run `b0bb7221…` 的 21 条真实事件、SSE 截到 3 条、真实快照按 5 条一页受控提供：修后请求 after=3/8/13/18/21，5 页返回 5/5/5/3/0，共 21 行 `#1..#21`、`21 条 · #21`、仍「已完成」，14/14 checks true；修前只请求 after=3、只有 8 条 `#1..#8`，5 项 false；console/page errors 为空。全量 **80 files / 535 passed**（5.69s），typecheck RC0、build 12.92s。边界：只修 RunDetail 的终态多页恢复并复用可选 signal，不改 API 端点/服务端契约、SSE、权限或运行控制；浏览器用受控分页而非实际 >200 条运行，未覆盖真实断网/重试成功，P2 仍未完成。

**边界**：只是 P2 前面的七十三刀，Task Navigator 已可服务端 q 搜索账号历史运行，界面按 20 条分批展开首批 100 个根，并可在取满后按可选 offset 继续加载更早的根；服务端没有游标/总数接口，搜索已按相关度排序（同分仍按时间），DAG/节点交互、Inspector 数据覆盖、完整时间线回放、多 Run 切换、SSE 去重/重连、性能、P1 组件/density/逐页验收与 P3–P5 均未完成，不是 P2 完成或 2.0 交付；本轮不新增端点，不改租户/用户 scope 或权限边界；第二十一轮只给 Agent Timeline 的 active Run 补 8 秒 HTTP 刷新并改正结束提示，终态停止、不重启 SSE、不改 API/权限。第二十三轮已补 Agent Timeline 的断流 JSON 快照恢复；第二十四轮让 Inspector 在 TeamBoard/审计缺失时回退到 RunDetail 的环境字段；其它入口的多页追完（RunDetail 已在第二十九轮补上）、其它 Inspector 数据与整页验收仍未完成。 第二十五轮只修 Agent Timeline 切换 run 的旧详情/错误/重试按钮残留，用独立 detail loading 与绘制前清理；不改 API/SSE/权限，未覆盖 detail 失败、快速连续切换或其它页面。 第二十六轮只让 TeamsPage 切换 TeamRun 时在绘制前清掉旧 board 与旧错误，并沿用「正在读取看板…」占位；手动刷新/轮询仍保留当前 board，不改 API/SSE/权限/运行控制，未处理 404 静默、其它页面旧数据或快速连续切换竞态。 第二十七轮：Task Navigator 改搜时以查询标记隔离结果，非空新查询开始时清旧 `searchRoots`，在途/失败都不露出旧 20 条与旧总数；不改服务端 q、搜索范围、20 条展开、API、权限或运行控制。 第二十八轮：只让 Agent Timeline 的终态 JSON 快照恢复继续翻页到空页并传递 AbortSignal；不改 API 端点/服务端契约、SSE、权限或运行控制；RunDetail 仍单页（第二十九轮已补上）。 第三十轮只让 Agent Timeline 的执行事件按关键词与范围在前端过滤，不改 API/SSE/权限或运行控制，筛选不持久化。第三十一轮只让 Agent Timeline 的当前已加载、当前筛选后的事件按 aggregate_version 做纯前端回放（单步/自动播放、1x/2x/4x、暂停、退出；筛选或换 Run 退出）；不改 API/SSE/权限或运行控制，不持久化回放位置、不重新执行工具、不覆盖其它时间线，完整时间线回放与 P2 仍未完成。 第三十二轮把同一事件回放抽成共享 `EventReplayBar`/`useEventReplay`，并接到 RunDetail 的已加载执行事件上；不改 API、SSE、权限或运行控制，不持久化，不覆盖其它时间线，完整时间线回放与 P2 仍未完成。 第三十三轮只让 RunDetail 的渲染用与当前 runId 匹配的 TaskControl 快照，避免换 Run 期间显示上一运行的恢复/取消动作或暂停/待答提示；不改 TaskControl 获取、API、SSE、权限或运行控制，不改其它页面，未覆盖真实 pending_question 或 active 运行压力。 第三十五轮只给共享 TraceFeed 增加按需展开原始载荷，并让 Agent Timeline 与 RunDetail 传入真实 payload；不改 API/SSE/权限/运行控制，展开状态不持久化，其它 TraceFeed 调用点不显示详情控件，P2 仍未完成。 第三十六轮只让 Inspector 的「运行模型」回退读取 definition_snapshot.run_model，扁平字段优先、坏 JSON/空值仍显示「未提供」；不改 API/SSE/权限或运行控制，不推断或补造模型，不覆盖其它字段与整页验收，P2 仍未完成。 第三十七轮只让 Inspector 的结果页显示已有 verification_summary 并翻译四种已知值，未知值保留原文、缺字段仍「未提供」；不改 API/SSE/权限或运行控制，不推断验证结论，不覆盖其它字段与整页验收，P2 仍未完成。 第三十八轮只让 RunDetail 的「基本信息」与副标题显示真实 Agent（definition_snapshot.name 或 agent_id）、模型、知识库 ID 与创建/更新时间；不改 API、SSE、权限或运行控制，不解析知识库名称/不推断默认值，不覆盖其它页面、字段或整页验收，P2 仍未完成。 第三十九轮只让 Inspector 的事件页签可按需展开/收起单条事件的真实原始载荷；不改 API、SSE、权限或运行控制，不持久化、不覆盖其它页签/页面或整页验收，P2 仍未完成。 第四十一轮只让 Agent Timeline 与 RunDetail 在事件流失败时显示失败原因和「重新连接」入口，并让自动快照恢复成功后清空瞬时错误；不改 API/SSE 协议/权限/运行控制，未覆盖 Teams/Command Center/Change Review 或真实外网断开，P2 仍未完成。 第四十二轮只让 TeamsPage 的 Replay 在事件流失败时显示共享错误态与「重新连接」入口、在自动重连时保留已加载事件并给出提示；不改 API/SSE/权限或运行控制，未覆盖 Command Center、Change Review 或真实外网断开，P2 仍未完成。 第四十三轮只让 Agent Command Center 的根/子运行事件流失败时显示可操作错误态与「重新连接」入口、聚合子流的失败/重连状态并重新订阅根流和已挂载子流；不改 API/SSE/权限或运行控制，Chrome 用真实 running 根流的初始 403→手动重连→5 条事件恢复验证，已加载事件断流与子流重连由组件测试覆盖，未覆盖 Change Review、真实外网断开、浏览器级子流失败或长时间重试，P2 仍未完成。 第四十四轮只让 Agent Timeline 的运行头与最近运行列表显示真实元数据、摘要缺失时回退运行详情与 definition_snapshot，并把缺值显示「未提供」而非猜测默认；不改 API、SSE、权限或运行控制，Chrome 覆盖 running 详情回退与 completed 摘要不回退，未覆盖列表行缺值及其它页面/整页验收，P2 仍未完成。 第四十五轮只让 Activity、Agent Board 与 Tasks 的缺失 Agent/知识库/模型显示「未提供」，名称缺失时使用已有真实 ID，不再猜测默认；不改 API、SSE、权限或运行控制，Chrome 用真实列表响应的受控缺值覆盖三页及天然缺 Agent 的任务树，未覆盖其它页面/字段或整页验收，P2 仍未完成。 第四十六轮只让 RunDetail 从已有运行事件与成本账本显示真实耗时、Token 与成本，缺记录时显示「未提供」而非 0；不改 API、SSE、权限或运行控制，Chrome 只对两个只读响应追加受控数据，未覆盖自然账本数据、其它页面或整页验收，P2 仍未完成。 第四十七轮只让 Change Review 的共享事件 hook 手动重连时保留已收到事件、从最后已收 sequence 续传并继续按业务键去重（opt-in 的 `resumeOnReconnect`，其他页面默认重置、自动重试与 API/SSE/权限/运行控制不变）；Chrome 用完全受控的 Change Review 会话与事件流验证 after 15/15 vs before 13/15，未覆盖真实外网断开、其它 Change Review 页面或整页验收，P2 仍未完成。 第四十八轮只修 Agent Lens 的 Run 上下文快照响应适配，兼容真实对象包装并展示列表与 `content_retained:false` 的六条元数据；不改 API、SSE、权限或运行控制，未改其它入口或整页验收，Chrome after 15/15 vs before 4/15（旧版界面崩溃），P2 仍未完成。 第四十九轮只让 AgentInspector 的 Memory 概览与上下文「Memory 快照」读取同一 Run 最新上下文快照的偏好与记忆分区并展示真实状态/阶段/attempt；不改 API、SSE、权限或运行控制，不展示正文，未改 RunDetail/其它 Memory 页面或完整 Inspector 验收，Chrome after 14/14 vs before 7/14，P2 仍未完成。 第五十轮只让共享的 `fetchRunEventSummary` 沿服务端 `next_after` 翻完全部分页并累计 usage Token 与事件数，空页、缺失或重复游标时停止；不改 API、SSE、权限或运行控制，Chrome 真实基线+只读响应受控多页载荷 after 15/15 vs before 8/15，P2 仍未完成。 第五十一轮只让工作区历史对话重开时沿服务端 `next_after` 翻完最近 8 个 Run 的已有事件，补全过程、最终 usage 与上下文回执；不改 API、SSE、权限或运行控制，Chrome 用真实会话与只读 events 受控两页验证 after 20/20 vs before 9/20，未覆盖实时重连、轮询后续页或整页验收，P2 仍未完成。 第五十三轮只让运行成本账本读取、Agent Timeline/Agent Board 的按运行成本聚合与 RunDetail / Inspector 的成本说明按 execution_id 归集；不改 API、SSE、权限或运行控制，Chrome 用零账本与只读 /api/costs 响应的受控数据验证 after 20/20 vs before 9/20，未覆盖自然成本数据、Timeline/Board 全量成本窗口、其它成本视图或整页验收，P2 仍未完成。 第五十四轮只让成本明细在合法 null execution_id 上显示「未归属运行」，不改 API、成本写入、权限或运行控制，Chrome 用真实零账本与只读 /api/costs 两条受控行验证 after 16/16 vs before 5/16，未覆盖自然空归属账本、其它成本视图或整页验收，P2 仍未完成。 第五十五轮只让 Agent Timeline 按 execution_id 请求当前 Run 的成本账本（limit 500），不再从租户最近 200 条账本窗口筛选；不改 API、成本写入、权限、SSE 或运行控制，Chrome 用真实零账本与只读受控响应验证 after 13/13 vs before 9/13，未覆盖自然账本、单 Run 超 500 条、其它成本视图或整页验收，P2 仍未完成。 第五十六轮只让 Agent Board 在 `load` 中按每个已加载 Run 的 `execution_id` 请求成本账本（limit 500），不再读取租户最近 100 条全局账本窗口；不改 API、成本写入、权限、SSE 或运行控制，Chrome 以真实零账本和只读 `/api/costs` 受控响应（旧窗口 100 条诱饵 + 当前 Run `$0.0123`）验证 after 13/13 vs before 8/13，未覆盖自然账本、单 Run 超 500 条、其它成本视图或整页验收，P2 仍未完成。 第五十八轮只让活动流在首 50 个运行后用只读 `/agent/runs` 的 `offset` 手动加载更多运行（满 50 条继续、短页停止，失败保留并可重试）；不改 API、`/inbox`、权限、SSE 或运行控制，Chrome 用真实 134 个运行 + 46 个 inbox 项验证 after 16/16 vs before 6/16，未覆盖 `/inbox` 分页、并发/海量运行或整页验收，P2 仍未完成。 第五十九轮只让 Agent Timeline 的运行选择列表按只读 `/agent/runs` 的 `offset` 手动加载首 50 条之后的更早运行（满页继续、短页停止，失败保留并重试，手动刷新保留已加载窗口）；不改 API、SSE、权限或运行控制，Chrome 以真实 134 个运行验证 after 17/17 vs before 7/17，未覆盖单 Agent 超 500 条、其它页面/搜索筛选或整页验收，P2 仍未完成。 第六十轮只给既有 `GET /api/audit-logs` 增加可选 `offset`，并让审计日志页先展示最近 200 条、按服务器 offset 手动加载更早记录（满页继续、短页停止，加载失败保留记录并可重试，刷新重置为最新 200 条），加载后可过滤到最老记录；仍只读管理员入口，不改其它端点、权限、SSE 或运行控制，Chrome 以真实 2001 条审计记录验证 after 18/18 vs before 9/18，未覆盖超大审计量、并发新增、保留期限或整页验收，P2 仍未完成。 第六十一轮只让工作区历史对话菜单按只读 `/api/agent/conversations` 的 `offset` 加载最新 20 条之后的更早对话（每页 20 条，满页继续、短页停止，失败保留已加载对话并可重试，重新打开重置为最新 20 条）；不改其它端点、权限、SSE、运行控制或删除/切换逻辑，Chrome 以真实 114 个对话验证 after 17/17 vs before 8/17，未覆盖并发新增/删除、极大历史量或整页验收，P2 仍未完成。 第六十二轮只让 Inspector 概览显示同一运行详情中已有的知识库、会话与 Agent 版本引用，并在缺失时显示「未提供」；不改 API、SSE、权限或运行控制，Chrome 以真实 completed run 的详情响应验证 after 19/19 vs before 7/19，未覆盖旧运行空值自然样本、其它 Inspector 数据覆盖或整页验收，P2 仍未完成。 第六十三轮只让 Inspector 的上下文页签读取同一运行详情已有的 `allowed_tools`，空数组显示「未限制（空名单）」、非空显示真实工具名、缺失或无法解析显示「未提供」；不改 API、SSE、权限、风险上限、审批或沙箱语义，Chrome 以真实 completed run 的 `[]` 和仅浏览器内响应替换验证 after 16/16 vs before 8/16（134 个真实 run 的白名单均为空数组），未覆盖真实非空白名单、其它 Inspector 数据覆盖或整页验收，P2 仍未完成。第六十四轮只让 RunDetail 的基本信息显示同一运行详情已有的 `allowed_tools`：空数组显示「未限制（空名单）」并注明仍受风险上限与沙箱约束、非空显示真实工具名、缺失或无法解析显示「未提供」，且与 Inspector 共用同一解析逻辑；不改 API、SSE、权限、风险上限、审批或沙箱语义，Chrome 以真实 completed run 的 `[]` 和仅浏览器内响应替换验证 after 16/16 vs before 8/16（134 个真实 run 的白名单均为空数组），未覆盖真实非空白名单、其它 RunDetail 字段或整页验收，P2 仍未完成。 第六十五轮只让 RunDetail 的基本信息显示同一运行详情已有的 Agent 版本、项目与任务引用，并在空值时显示「未提供」；不改 API、数据库、SSE、权限或运行控制，Chrome 以真实 completed run 与天然空值 run 验证 after 25/25 vs before 8/25（134 个运行详情中 115/88/64 条分别有值），未覆盖其它引用字段、并发修订或整页验收，P2 仍未完成。 第六十六轮只让 RunDetail 的「状态分布」显示同一运行详情已有的 `verification_summary`：已知值用与 Inspector 共用的本地映射，未知值保留原文，缺失显示「未提供」，不改 API、SSE、权限或运行控制；真实 135 条详情中 87 条 `not_run`、48 条为空，Chrome after 23/23 vs before 11/23，通过/失败/部分通过/未知值仅以浏览器内响应替换验证，未覆盖真实这些状态的样本、其它 RunDetail 字段或整页验收，P2 仍未完成。 第六十七轮只让 RunDetail 的基本信息显示同一运行详情已有的运行风险上限、沙箱档位、审批次数与续跑次数（风险显示生效值，受限/只读收紧会注明，缺失显示未提供），并把共享风险收紧函数抽到 `riskPolicy.ts`（Inspector 行为不变）；不改 API、SSE、权限、风险或沙箱语义；Chrome 以真实三条 completed run 与仅浏览器内响应替换验证 after 33/33 vs before 12/33，未覆盖其它字段或整页验收，P2 仍未完成。 第六十八轮只让 RunDetail 的基本信息显示同一运行详情已有的 worktree_id、device_id 与 files_scope：复用 Inspector 的共享解析与渲染，缺失、空白或非法 JSON 显示「未提供」，空路径显示「无允许路径」「无拒绝路径」，不改 API、SSE、权限、沙箱或运行控制；Chrome 以真实 completed run 与天然空值 run 验证 after 28/28 vs before 9/28，格式错误与已解析对象仅用浏览器内响应替换验证，未覆盖其它字段或整页验收，P2 仍未完成。 第七十轮只让 RunDetail 新增「运行定义」摘要区，读取同一运行详情已有的 definition_snapshot 的 name、agent_version、run_model、max_steps、tools（最多显示前 6 个名称）与 description，空快照、缺失和非法 JSON 有明确状态；不改 API、SSE、权限或运行控制，不展示 system_prompt/策略明细/原始整段 JSON；Chrome 以真实 completed run 与天然 `{}` run 验证 after 36/36 vs before 9/36，缺失与非法 JSON 仅用浏览器内响应替换验证，未覆盖其它字段或整页验收，P2 仍未完成。

**第四十轮 Task Navigator 的历史任务搜索按相关度排序**：真实账号 q=「验收」有 36 个根，唯一前缀任务 `daddb3d6…`「验收：本地计数器编程交付记录（B01/B02）」本来在旧顺序索引 35，首屏 20 条看不到；后端旧 `ORDER BY created_at` 让后发的 partial 命中排在前面，前端 `fetchActiveRootRuns` 又无条件按 updated_at 重排。`services/api/routers/agent.py` 的 q 查询现在在参数化 `ILIKE` 的同一账号范围内增加 `CASE` 排序档位（exact root id → root question/owning agent name exact → prefix → substring → root id prefix → root id contains → 子运行命中），同档按时间、id 降序；无 q 顺序、匹配范围、tenant/user scope、`roots_only`、权限和 SSE 不变；OpenAPI 说明同步。`desktop/src/app/pages/agent-command-center/api.ts` 在有 q 时直接保留服务端顺序，无 query 才按 updated_at 重排。新增 3 个 pytest 相关度测试（exact/prefix、Agent 名 exact、direct vs delegated child）和 1 个 Vitest 保序测试；旧源码 red：pytest 3 failed / 4 passed、Vitest 1 failed / 10 passed；修后 pytest 7 passed、Vitest api 11 passed。真实 Chrome 无 API 拦截/改写：after 12/12，搜索「验收」计数 36、20 行、首行是 daddb3d6 的「验收：本地计数器编程交付记录（B01/B02）」、第二行 d424c017，无 offset 请求、无 1440 横向溢出、console/page errors 空；before 9/12（只临时 checkout 旧前端 api.ts，服务端相关度两阶段已生效，旧前端重排后首行 d424c017、第二行 c962da24、前缀不在首屏）。全量 **80 files / 557 passed**（5.56s），typecheck RC0、build 12.37s，真 API 容器已重建验证。边界：只重排既有 q 的根运行；不新增语义/向量/机器学习相关性，不改 scope/匹配字段/roots_only/offset 语义/权限，无 query 不变；同分按时间/id；未验证并发新增或超 100 匹配的相关度分页，P2 仍未完成。

**第三十轮 Agent Timeline 可按关键词与范围筛选执行事件**：执行事件此前只能全量扫读，本轮在既有事件行上方新增纯前端筛选栏：`AgentTimelinePage` 的 `filterTimelineEvents` 将查询转小写按空白拆词、要求每词命中 `#序号`/事件类型/事件标签/事件摘要，并与 `all|errors|tools` 范围取交集（errors 按 failed/error/cancelled/canceled/blocked/aborted/rejected/timeout/timed_out 的事件类型片段；tools 为 execution.step.*、execution.tool.* 或带 payload.tool）。`EventsPanel` 增加筛选空态，`DetailPanel` 活跃时显示 `filtered / total 条`，搜索框/范围/清除筛选为受控控件；`useLayoutEffect([runId])` 在切换 Run 时清空查询与范围，轮询/手动刷新保留筛选。只缩窄执行事件展示，currentActivity、token 总量、步骤和状态仍用全量；不改 API、SSE 顺序、权限或运行控制。新增两例：文本 BETA→2、errors→1、清除→3、tools→2，以及换 Run 清空筛选；旧代码 red 2 failed | 7 passed，修后 9 passed。真实 Chrome 用 completed run `b0bb7221…` 的 21 条真实事件：搜索 `local_read_file`→`2 / 21 条`(#16,#17)，errors→`1 / 21 条`(#17)，无命中→`0 / 21 条`并显示「没有匹配的事件」，清除→21 条、tools→`8 / 21 条`(#10..#17)，当前活动仍「执行成功」、状态「已完成」、宽度 1440 无溢出、console/page errors 为空；修后 17/17 checks true，修前无筛选控件 8/17（9 false）。全量 **80 files / 537 passed**（5.76s），typecheck RC0、build 12.76s。边界：只做前端事件筛选，不持久化筛选、不做回放、不覆盖其它入口，未覆盖 >200 条压力；P2 仍未完成。

**第三十一轮 Agent Timeline 的已加载事件可按顺序回放**：执行事件筛选之后仍缺回放；本轮在事件面板加入纯前端事件回放。`DetailPanel` 以 `filteredEvents` 为源（按 aggregate_version 排序），`EventReplayState {active,index,playing,speed}` 只展示前缀 `slice(0, replayIndex + 1)`，默认与退出时恢复完整筛选结果。`EventReplayBar` 提供 回放事件、上一步、播放/暂停、下一步、1x/2x/4x、退出回放（`role=group aria-label=事件回放`）；`900/speed` 最小 200ms 的 interval 自动推进，到末条停，末尾再播从 #1 开始；回放中计数 `i / filtered 条`。`useLayoutEffect([runId,eventQuery,eventScope])` 在任何筛选变化或换 Run 时退出并归零，轮询/SSE 新事件不重置当前回放；回放不改变 current activity、统计、步骤、API/SSE 或运行状态。新增两例（fake timer 回放-单步-4x 播放-暂停-上一步-退出；筛选/换 Run 清回放），旧代码 red 2 failed | 9 passed，修后 11 passed。真实 Chrome 21 条真实事件：从 1/21 单步到 2/21、4x 自动到 3/21 后暂停、上一步、退出回 21 条；筛选 local_read_file 后 1/2 条（#16），改搜 does-not-exist 时退出、清除恢复 21 条；当前活动/步骤/状态保持不变，21/21 checks true，修前 9/21；console/page errors 为空。全量 80 files / 539 passed（5.59s），typecheck RC0、build 12.92s。边界：只回放当前已加载/筛选后的事件，不持久化、不重跑工具/运行、不覆盖其它时间线；P2 仍未完成。

**第三十二轮 RunDetail 的执行事件也可采用共享回放**：第三十一轮只有 Agent Timeline 支持事件回放，RunDetail 的执行事件仍是整表。把 `EventReplayState`、`EVENT_REPLAY_SPEEDS`、`eventReplayDelay`、`useEventReplay`、`EventReplayBar` 从 Agent Timeline 抽到 `desktop/src/app/ui/EventReplayBar.tsx`，从 `ui/index.ts` 导出；AgentTimeline 改用共享实现且原有 11 个测试通过。RunDetail 以 `useEventReplay(events.length, runId)` 驱动前缀 `displayedEvents`，回放时计数 `i / N 条`，`TraceFeed` 改用 `displayedEvents`，全程事件与步骤统计仍用全量 events；无事件时不显示回放，换 Run 会退出。提示改为「按当前事件逐步回放；不会改变运行状态。」（`EventReplayBar` 可传 `hint`）。新增两例 RunDetail 回放测试（3 条合成事件的单步/4x/暂停/上一步/退出；换到 run-2 时重置）与既有 RunDetail 多页 recover 测试共 3 个，目标两文件 14 passed。旧源码 red 2 failed | 1 passed。真实 Chrome 用 completed run `b0bb7221…` 的 21 条真实事件：初始 21 行 `21 条 · #21`，回放第 1 条 `1 / 21 条`，下一步 2/21，4x 播放到 3/21 后暂停（500ms 不再推进），上一步 2/21，退出 21 条；4 步与「已完成」保持，console/page errors 为空；修后 18/18 checks true，修前 5/18（13 false）；无 API 拦截/改写。全量 80 files / 541 passed（5.68s），typecheck RC0、build 12.86s（既有大 chunk warning）。边界：只是 RunDetail 当前已加载事件的前缀展示，不持久化、不重跑工具/运行、不改 API/SSE/权限/运行控制，不覆盖完整时间线回放或其它入口；P2 仍未完成。

**第三十三轮 RunDetail 换运行不再显示上一运行的 TaskControl 动作**：RunDetail 的 detail effect 会清空旧详情并置 loading，但 `control`（TaskControl 快照）未随 runId 清空；同 view 切 run 时在 `getControlTask(newId)` 返回前，页头仍显示上一运行的「恢复运行」「取消任务」、旧暂停原因和 pending question。新增 `const currentControl = control?.id === runId ? control : null;`，`controlStatus`、两个控制按钮、暂停能力与等待回答改读它；不改 API、SSE、权限、运行控制或 control fetch。`RunDetailPage.test.tsx` 新增延迟第二 control 的回归（run-1 `failed` 的 waiting_approval 控制 → run-2「第二条运行」）：旧源码 red 1 failed | 3 passed（找到旧「恢复运行」按钮），修后 4 passed。真实 Chrome 用源 `1e2e92c9…`（failed detail / waiting_approval 控制，有恢复/取消）同文档 hash 切到目标 `b0bb7221…`（completed / succeeded）；只 gate 第一个目标 TaskControl 请求，pending 时修后只剩「刷新」、无旧动作、暂停文案退回 fallback，释放后为新 control；修后 14/14，修前 11/14（仍显示旧恢复/取消/暂停原因）console/page errors 为空。全量 **80 files / 542 passed**（5.79s），typecheck RC0、build 12.94s。边界：只让渲染忽略 id 不匹配的旧快照，不改 control 获取、API、SSE、权限、运行控制或其它页面；未验证真实 pending_question/active 运行，P2 仍未完成。

**第三十四轮 Task Navigator 取满首批 100 条后按服务器 offset 继续翻页**：真实账号有 101 个根运行，旧页面只请求一次 `roots_only=true&limit=100`，本地 4 次「显示更多」把 100 条展完后就没有更多入口，第 101 条 `c59af9b2…`「只回复两个字：收到」不可达。`services/api/routers/agent.py` 的 `list_agent_runs` 新增可选 `offset`（ge=0），排序补 `r.id DESC` 以稳定同时间顺序并 `LIMIT ? OFFSET ?`；OpenAPI 同步。`agent-command-center/api.ts` 的 `fetchActiveRootRuns(limit, query, offset)` 只在 offset>0 时加 `&offset=N`；`AgentCommandCenterPage.tsx` 新增 `ROOT_SERVER_PAGE_SIZE=100`、`appendUniqueRoots`、根/搜索各自的 cursor+hasMore、`loadMoreRoots` 和「加载更多任务」按钮（加载中/失败提示，成功后去重追加并继续本地展开）。旧源码 red：Vitest 3 failed / 24 passed、pytest 1 failed / 3 passed；修后 targeted 27 passed、pytest 4 passed。真实 Chrome 无拦截：初始 20 行/100，展开 100 后出现「加载更多任务」，点一次真实 `offset=100` → 101 行/101 唯一、底部出现 `只回复两个字：收到 #c59af9b2`，按钮消失；after **14/14**，before **10/14**（无按钮/无 offset/无第101条）。全量 **80 files / 545 passed**（6.39s），typecheck RC0、build 14.18s，pytest 4 passed。边界：给既有根运行列表加 offset，不改端点/ tenant scope/q/roots_only 语义/SSE/权限；无游标或总数、无相关度排序，未验证并发增删下的分页一致性；Chrome 搜索分页未取 >100 搜索词数据，由组件测试覆盖；P2 仍未完成。

**第三十五轮 Agent Timeline 与 RunDetail 的执行事件可按需展开原始载荷**：共享 `TraceFeed` 原先只能看单行摘要，完整 `event.payload` 没透出（RunDetail 的 error 还被截到 100 字）。本轮给 `TraceEntry` 新增可选 `payload`，`TraceFeed` 新增 `expandedId` 与 opt-in 的「详情」/「收起」按钮（`aria-expanded`），展开 `role="region"`、`aria-label="事件 #N 原始载荷"` 的 `.trace-event-detail` 用 `JSON.stringify(payload,null,2)` 显示原始 JSON；最多展开一行，展开事件被筛选删掉时 effect 自动清空。`AgentTimelinePage` 的 EventsPanel 与 `runDetailTrace.ts` 都传 `event.payload`，其它 TraceFeed 调用点无 payload 不显示控件。新增 Agent Timeline 与 RunDetail 各一例（展开后含真实 error/tool、切换只留一条、过滤自动关闭、清除仍折叠、收起），旧源码 red 2 failed | 15 passed，修后两文件 17 passed。真实 Chrome 用 completed run `b0bb7221…` 的 21 条事件：初态 21 行无展开，打开 #17 显示 `argument 'path' is required` / local_read_file / 完整事件 ID，切 #16 只保留 #16，过滤 `does-not-exist` 自动收起、清除后保持折叠；RunDetail 也可展开 #17 且行数/计数不变；after 21/21 checks true，before 9/21；无 console/page errors、1440 无横向溢出。全量 80 files / 547 tests（5.97s），typecheck RC0、build 14.95s。边界：纯前端 opt-in 原始载荷查看，不改 API/SSE/权限/运行控制，不持久化，不提供复制或跨页搜索；其它 TraceFeed 调用点不显示入口，P2 仍未完成。
**第三十六轮 Inspector 的运行模型读取真实 definition_snapshot**：真实 completed run `b0bb7221…` 的 run detail 没有扁平 `model`/`model_profile_name`，但 `definition_snapshot` 的 JSON 字符串中有 `run_model: "deepseek-flash"`，Inspector 的「运行模型」原本只读扁平字段因此显示「未提供」。`types.ts` 增加可选的 `definition_snapshot` 类型；`AgentInspector.tsx` 的 `runModel` 依次取 `detail.model`、`detail.model_profile_name`，都空时才调用 `runModelFromDefinition(detail)`：字符串先 JSON.parse 并 catch 失败，拒绝 null/数组/非对象，只接受 trim 后非空的 `run_model`，无值仍 `<Missing />`，不推断或补造。新增两例（真实快照回退、扁平字段优先 + 坏 JSON/空白仍「未提供」）；旧源码 red 1 failed | 8 passed（Expected "deepseek-flash" / Received "未提供"），修后 AgentInspector 9 passed。真实 Chrome 无 API 拦截：after 11/11，Inspector「运行模型 deepseek-flash」、Harness native；before 9/11（「未提供」及 missing title），均无 1440 横向溢出或 console/page error。全量 80 files / 549 passed（5.75s），typecheck RC0、build 12.76s。边界：只补 Inspector 的运行模型回退，不改 API/SSE/权限/运行控制，不覆盖其它 Inspector 数据与整页验收；P2 仍未完成。

**第三十七轮 Inspector 的结果页显示真实 verification_summary**：真实 completed root `b0bb7221…` 的 `/api/agent/runs/{id}` 返回 `verification_summary: "not_run"`（运行记录字段，由运行时按步骤验证结果汇总），但 Inspector 的「结果」页只有 answer，没有显示它。`types.ts:109` 给 `RunDetail` 增加可选 `verification_summary?: string | null`；`AgentInspector.tsx:51-56,194,588-597,776-778` 新增 `VERIFICATION_SUMMARY_LABEL`（passed→通过、failed→未通过、mixed→部分通过、not_run→未运行）与保留未知原文的 `verificationSummaryLabel`，在结果页签的 answer 前显示「验证摘要」行：加载中「…」，有值显示翻译，缺字段显示 `<Missing title="运行详情未提供 verification_summary" />`。新增两例：四种值分别显示，缺字段「未提供」/未知 `quorum_lost` 保持原文；旧源码 red 2 failed | 9 passed，修后 AgentInspector 11 passed。真实 Chrome 无 API 拦截，after 12/12：字段为「未运行」，answer 651 字仍在、状态「已完成」、无 1440 横向溢出、无 console/page errors；before 9/12（字段不存在）。全量 80 files / 551 passed（5.51s），typecheck RC0，build 12.61s。边界：只补 Inspector 结果页读取并展示已有字段，四个已知值的翻译，未知值原文；不改 API/SSE/权限/运行控制，不推断或补造结论，不覆盖其它 Inspector 字段与整页验收，P2 仍未完成。

**第三十八轮 RunDetail 的基本信息显示真实 Agent、模型、知识库与时间**：真实 completed run `b0bb7221…` 的 `/api/agent/runs/{id}` 没有扁平 `agent_name`/`model`/`model_profile_name`，但 `definition_snapshot` 有 `name:"Code Explorer"` 与 `run_model:"deepseek-flash"`，并返回真实 `knowledge_base_id`、`created_at`、`updated_at`；RunDetail 的「基本信息」和副标题此前固定写着「自动路由」「平台默认模型」「全部知识库」「fmtTime(null)」。共享 `AgentRunDetail` 增加可选的 created_at/updated_at/definition_snapshot，并把 knowledge_base_id 允许 null；新增 `desktop/src/app/pages/agent-command-center/runDefinition.ts` 抽出 Inspector 的 snapshot 解析（坏 JSON/非对象/空值返回 null），`runModelFromDefinition`/`runNameFromDefinition` 供 Inspector 与 RunDetail 共用。RunDetail 的 Agent 用 snapshot.name → agent_id → 「未提供」，模型用扁平字段 → snapshot.run_model → 「未提供」，知识库显示真实 ID，开始/更新用 fmtTime 对应时间，副标题改为真实 Agent/知识库前 8 位/创建时间。新增两例基本信息的回归测试：旧源码 red 2 failed | 5 passed，修后 targeted 18 passed；真实 Chrome 无 API 拦截/改写，after 14/14（副标题 `b0bb7221 · Code Explorer · 179959b5 · 昨天 22:59`，Agent=Code Explorer、模型=deepseek-flash、知识库=完整 ID、开始/更新不为 —，无 1440 横向溢出/console/page errors），before 6/14（仍是旧占位）。全量 80 files / 553 passed（5.96s），typecheck RC0，build 12.76s。边界：只让 RunDetail 的基本信息和副标题展示既有字段，不改 API/SSE/权限/运行控制，不解析知识库名称、不推断默认值，不覆盖其它页面字段或整页验收；P2 仍未完成。

**第三十九轮 Inspector 的事件页签可按需展开单条事件的真实原始载荷**：Inspector 的「事件」页签此前只有事件标签、摘要和耗时，无法查看事件记录里已有的 `raw.payload`。复用第三十五轮的共享 `EventPayloadDetail`（从 `TraceFeed.tsx` 导出、`ui/index.ts` 导出，仍使用「事件 #N 原始载荷」region、事件 ID/类型元信息和缩进 JSON），在 `AgentInspector.tsx` 为新每条事件增加「详情/收起」按钮（`aria-expanded`，`aria-label`「查看/收起 #N 事件详情」）。展开状态 key 为 `${entry.run_id}-${entry.sequence}`，同一时刻只保留一项；`useEffect` 在当前 `nodeEntries` 找不到该 key 时清空，因此切换 Run、列表变化后返回不会保留展开。补充 CSS 让小间距和详情占满事件行内容宽度。新增 `AgentInspector event payload details` 三例（打开/收起和 aria-expanded、切到另一条只留一个、换 Run 清空且返回仍折叠）：旧源码 red **3 failed | 11 passed (14)**，修后 targeted（AgentInspector/AgentTimeline/RunDetail）**33 passed**。真实 Chrome 无 API 拦截/改写，在 completed run `b0bb7221…` 的 21 条真实事件上 after **14/14**：初态 21 行、21 个详情按钮、0 展开；#17 展开后含真 `execution.step.failed`、`"error": "argument 'path' is required"`、`"tool": "local_read_file"`，按钮变为「收起 #17 事件详情」；切 #16 只留 #16；收起后 0 详情、仍 21 行；1440 无横向溢出，console/page errors 为空。before **8/14**（旧页签 21 行、0 个详情按钮，#17/#16 打不开）；两阶段 failedRequests 仅为 2×`/api/health` 的 `net::ERR_ABORTED`。全量 **80 files / 556 passed**（6.15s），typecheck RC0，build 12.67s。边界：只做 Inspector 事件页签的按需展开，不改 API/SSE/权限/运行控制，不持久化，不覆盖其它页签或整页验收；P2 仍未完成。

**第四十一轮 Agent Timeline 与 RunDetail 的事件流失败后明确提示并可重新连接**：此前 RunDetail 的 SSE 失败只在页头显示「连接失败」，空事件区仅显示错误文字；AgentTimeline 在 `active && !terminal` 时始终写「实时刷新中」，即使 `connection` 为 reconnecting；`runRealtimeLoop` 的 error 回调在自动 recover 成功后也不清空错误。`realtime.ts` 在 recover 成功后调用 `handlers.onError("")`。AgentTimeline 的 DetailPanel 增加 `streamConnection/streamError/onReconnect` 并区分「事件流连接失败」「正在重连事件流」「正在连接事件流」「实时刷新中」「事件流已结束」；failed 时显示共享 `ErrorState` 的「事件流连接失败」、原因和「重新连接」按钮。RunDetail 在详情头后对 failed 显示同一个 ErrorState；已有事件仍保留，事件空态也有失败说明。新增 5 个测试（RunDetail×2、AgentTimeline×2、realtime×1）；旧源码 red 4 failed | 29 passed（33），修后 targeted 33 passed。真实 Chrome：RunDetail completed run 的真实 SSE 先返回 403、点击真实「重新连接」后放行 → 21 条、`21 条 · #21`、页头变「已结束」；运行中 run `467f9a37…` 的 SSE 在浏览器层 abort 后仍恢复 5 条真实事件、保持「运行中」，但状态是「正在重连事件流」而非「实时刷新中」。after **14/14** checks true，before **9/14**（旧 RunDetail 无 alert/按钮，旧 AgentTimeline 仍显示实时刷新中）；console/page errors 仅有注入的网络资源错误且被归为预期，1440 无横向溢出。全量 **80 files / 562 passed**（5.37s），typecheck RC0、build 12.76s。边界：只改这两个页面的事件流失败提示、手动重新连接和恢复后的错误清理，不改 API/SSE 协议/权限/运行控制，未覆盖 Teams/Command Center/Change Review 入口、真实外网断开或长时间重试，P2 仍未完成。

**第四十二轮 TeamsPage 的 Replay 事件流失败时保留已加载事件并可重新连接**：TeamsPage 此前在事件流失败时用裸 `.muted-box` 字符串替换 Replay 的全部内容，没有错误态、原因标题或「重新连接」入口，自动重连时也没有说明。`desktop/src/app/pages/TeamsPage.tsx` 现在 failed 时显示共享 `ErrorState`（标题「事件流连接失败」、真实原因、「重新连接」按钮调用 `runEvents.reconnect`），`reconnecting`/`polling` 时显示 `role="status"` 的「正在重连事件流」；已有事件和回放控制仍保留，只有没有事件且非失败/重连时才显示原空态。`desktop/src/app/pages/TeamsPage.test.tsx` 新增 2 例（failed 时 2 个 `.replay-event` 仍在且点击「重新连接」调用一次；自动重连/轮询保留 1 条事件且不误报失败，closed 且无事件才回原空态），旧源码 red **2 failed | 4 passed (6)**，修后 targeted **6 passed**。真实 Chrome 用 completed Team Run `ffd5ba95…`（1 个成功任务、4 条真实事件：team.started / team.task.started / team.task.succeeded / team.succeeded），仅把 `/api/runs/{id}/events` 先 403，点击真实「重新连接」后原样放行：after 显示错误态、真实原因和 1 个按钮，点击后 4 行、`4 个事件 · #1`、alert/按钮消失；before 只有裸 `probe: team event stream access denied`、无按钮、不会重连（`allowedStreams=0`）。after **13/13** vs before **6/13**；无横向溢出，console/page errors 只有注入 403 的资源错误且归为预期。全量 **80 files / 564 tests passed**（4.79s），typecheck RC0、build 11.57s。边界：没有 running Team Run，Chrome 覆盖 completed 的「初始 403→手动重连→真实 4 事件恢复」，已加载事件断流时的保留由组件测试覆盖；只改 TeamsPage，不改 API/SSE/权限或运行控制，未覆盖 Command Center/Change Review/真实外网断开，P2 仍未完成。


**第四十三轮 Agent 指挥中心的根与子运行事件流失败后可重新连接**：此前 Command Center 的事件流失败只有一条不可操作的 `role="status"` 文字，连接状态只看根流；子运行流失败虽合并进错误文字，但页面没有手动重新订阅入口。现在 `AgentCommandCenterPage.tsx` 聚合根/已订阅子流状态（任一 `failed` 即 `failed`；否则根或子流 `reconnecting`/`polling` 即 `reconnecting`）并共用「重新连接」：调用根流 `stream.reconnect()`，并递增 `childReconnectToken` 让每个已挂载 `RunEventCollector` 只重订自己的流。`ExecutionTimeline.tsx` 的 `onReconnect` 把提示改成 `role="alert"`，保留已收到的事件，按钮文案「重新连接」。`AgentCommandCenterPage.test.tsx` 新增 2 例（根流和子流先送出一条事件再以 403 失败，alert/连接失败/重连后事件仍在且流重新打开），旧源码 red **2 failed | 17 passed (19)**，修后 targeted **19 passed**。真实 Chrome 用 running 根 `467f9a37…`（5 条真实持久事件、terminal=false），仅门控 `/api/runs/{id}/events`：初始 403→指向不可操作的旧提示，点击「重新连接」后放行下一次真实 SSE。after **14/14**，before **8/14**；after 点击前顶栏/时间线均「连接失败」、0 条、1 个 alert + 1 个按钮，点击后 `全部 Agent · 5 条`、5 个原始事件类型一致、状态变「实时」、alert/按钮消失；before clickedReconnect=false、allowedStreams=0、仍 0 行。console/page errors 只有注入 403 的预期资源错误，1440 无横向溢出。全量 **80 files / 566 tests passed**（5.50s），typecheck RC0（0 bytes）、build RC0 **12.01s**。边界：只改 Agent Command Center 执行时间线的错误态、连接状态聚合和手动重连（根流与已挂载子流），不改 API/OpenAPI/SSE 协议/权限或运行控制；Chrome 验证真实 running 根流的「初始 403→手动重连→5 条真实事件恢复」，已收到事件时断流的保留和子流重连由组件测试覆盖，未覆盖浏览器级子流失败、Change Review、真实外网断开或长时间重试；P2 仍未完成。

**第四十四轮 Agent Timeline 的运行头与最近运行列表显示真实元数据**：此前运行头只看最近运行列表摘要，摘要缺失（例如不在最近 50 条列表中的 running `467f9a37…`）就显示「自动路由 / 平台默认模型 / 全部知识库」，即使详情 `definition_snapshot` 已有 Knowledge Assistant / deepseek-flash 与创建时间。现在 `AgentTimelinePage.tsx` 复用 `runNameFromDefinition` / `runModelFromDefinition`：Agent 依次取详情快照 name → summary agent_name → detail/summary agent_id → 未提供；模型依次取 detail 扁平 model → model_profile_name → 快照 run_model → summary model → summary model_profile_name → 未提供；知识库依次取 summary knowledge_base_name → detail/summary knowledge_base_id → 未提供；时间优先 summary.created_at、其次 detail.created_at；最近运行列表的缺失 Agent 也由「自动路由」改为「未提供」。测试新增 2 例（旧源码 red **2 failed | 14 passed (16)**，修后 targeted **16 passed**：摘要缺失时用详情快照，列表与详情都缺时只显示「未提供」）；全量 **80 files / 568 tests passed**（4.81s），typecheck RC0（0 bytes）、build RC0 **11.31s**。真实 Chrome 不拦截 API：running 467f9a37…（列表外，详情快照真实；无知识库 ID）的运行头显示 `Knowledge Assistant · deepseek-flash · 未提供 · 12-14 22:42`，无旧占位文案、5 条事件可见；列表内 completed b0bb7221… 仍显示真实摘要与 21 条事件，after **13/13** vs before **8/13**（before 旧头 `自动路由 / 平台默认模型 / 全部知识库` 且无时间），console/page errors 为空、1440 无横向溢出。边界：只改 Agent Timeline 运行头与最近运行列表，不改 API/SSE/权限或运行控制；Chrome 未覆盖列表行缺值，其它页面/字段/整页验收仍未完成，P2 仍未完成。

**第四十五轮 Activity、Agent Board 与 Tasks 的缺失运行元数据改显示「未提供」**：此前活动摘要、看板运行卡和任务中心运行表把缺失的 Agent、知识库、模型显示成「自动路由 / 全部知识库 / 默认模型」，任务树也把真实缺 Agent 的 TaskControl 行写「自动路由」。现在 `desktop/src/app/pages/ActivityPage.tsx` 和 `TasksPage.tsx` 的 Agent 字段按 `agent_name → agent_id → 未提供`；`AgentBoardPage.tsx` 的 Agent 同样回退、知识库按 `knowledge_base_name → knowledge_base_id → 未提供`、模型按 `model → model_profile_name → 未提供`；任务树按 `task.agent?.agent_name → task.agent?.id → 未提供`。新增 `ActivityPage.test.tsx` 并给 AgentBoardPage/TasksPage 各补一例：red **3 failed | 7 passed (10)**，targeted 10 passed、恢复后 10 passed，全量 **81 files / 571 tests passed**（4.86s），typecheck RC0（0 bytes）、build RC0 11.43s。真实 Chrome 只把一条真实运行响应的 nullable 元数据清空（其他数据真实，TaskControl 50 行本来就无 agent）：after **14/14** vs before **9/14**，Activity 显示「未提供 · 11 步」、看板一张卡三项「未提供」、任务表 1 行「未提供」、任务树 10 行「未提供」；两阶段 console/page errors 为空、1440 无横向溢出。边界：不改 API、SSE、权限或运行控制，Chrome 的缺 Agent 来自受控清空而非自然数据，未覆盖其它页面/字段或整页验收，P2 仍未完成。


**第四十六轮 RunDetail 从已有事件与成本账本显示耗时、Token 和成本**：此前 RunDetail「基本信息」没有耗时、Token、成本，底部说明称「Token、成本与生成文件需要运行明细接口提供额外字段，当前先展示已有数据。」实际上详情已有 `created_at` / `updated_at`，既有事件摘要接口也返回 `execution.usage.reported` 的 prompt + completion，成本账本可按 `agent_run_id` 汇总。现在 `desktop/src/app/pages/RunDetailPage.tsx` 用 `fmtDuration(created_at, updated_at)` 显示耗时；Token 优先汇总当前已加载事件中的 usage，缺失时回退 `/runs/{id}/events?format=json&after=0&limit=500` 摘要；成本取 `/costs?limit=500` 按当前 run 过滤后的合计，保留 4 位小数；两个辅助来源用独立 AbortController 与 `Promise.allSettled` 加载，失败只提示「部分指标不可用：Token、成本」，加载中显示「…」，无数据时明确「未提供」而不按 0 计算，刷新详情会重拉指标，实时事件中的新 usage 也会追加 Token。新增 4 个组件测试：旧源码 red **4 failed | 9 passed (13)**，修后 targeted **13 passed**、恢复后 **13 passed**，全量 **81 files / 575 tests passed**（4.70s），typecheck RC0（0 bytes）、build RC0 **11.53s**。真实 Chrome 的 completed run `b0bb7221-030c-462e-9aa8-8601913bc191` 有 21 条事件但自然 0 usage、0 成本行：after 显示「耗时 9.0s / Token 未提供 / 成本 未提供」；仅追加两个 usage 事件（1,200+300、800+0）与成本行的只读受控响应后显示 Token **2,300**、成本 **$0.0135**。after **12/12** vs before **5/12**，两阶段 console/page errors 均为空、1440 无横向溢出。边界：只改 RunDetail 的指标展示与说明，不改 API、SSE、权限或运行控制；有记录的 Token/成本来自受控响应，没有自然账本数据，未覆盖其它页面或整页验收，P2 仍未完成。


**第四十七轮 Change Review 的手动重新连接保留事件并从最后 sequence 续传**：`useChangeReviewEventStream` 在事件流失败后已有「重新连接」按钮和「事件按服务端 sequence 去重；断线后从已收到的最大 sequence 续传」的承诺，但通用 hook 手动重连会清空 `items`、游标归零并从 `after=0` 重读。现在 `desktop/src/app/realtime/realtime.ts` 的 `runRealtimeLoop` 接受可选 `resume`（cursor/seen），`useRealtimeEvents` 新增默认关闭的 `resumeOnReconnect`：启用后 `reconnect()` 记下 attempt/source key/游标/已展示事件的业务键，重连订阅从该点恢复并保留事件，仍清错误并重建连接；初次挂载、换 key 或禁用仍清空，未启用时维持原语义。`desktop/src/app/change-review-events.tsx` 只在 Change Review 的共享事件 hook 启用。新增 `useRealtimeEvents.test.tsx`（2 例）与 `change-review-events.stream.test.tsx`（1 例）：旧源码 red **1 failed**（期望 `[1,2]` 实际 `[]`），修后 targeted 18 passed、恢复后 3 passed，全量 **83 files / 578 tests passed**（4.61s），typecheck RC0（0 bytes；先发现新 `ReconnectCheckpoint<T>` 未用 T 的 TS6133 并去除）、build RC0 **11.66s**。真实租户无 Change Review 会话，Chrome 1440×900 用契约形状的受控会话与事件流：先交付 2 条真实形状步骤事件后断流→after=2 受控 403 显示「事件流中断/重新连接」→点击后挂起续传请求，页面仍「实时事件（2）/连接中」且两条事件保留、错误消失→放行后请求 `after=2`（重复 seq 2 + 新 seq 3 terminal）得到 3 条且「已结束」；after **15/15** vs before **13/15**（before 重连瞬间清空为 0 条并请求 after=0，放行后回 3 条），两阶段 console 仅预期 403 资源错误、page errors 空、无横向溢出。边界：只给 Change Review 共享事件 hook 开 resume；其它页面手动重连语义、自动重试、API、SSE、权限与运行控制未改；非真实外网断开，未覆盖其它 Change Review 页面或整页验收，P2 仍未完成。


**第四十八轮 Agent Lens 的 Run 上下文快照按真实包装加载并展示元数据**：此前 `AgentLensPage.tsx` 把 `GET /api/agent/runs/{id}/context-snapshots` 的返回值当裸数组并直接 `setSnapshots(rows)`；真实接口返回 `{run_id, snapshots, count}`，所以点「加载快照」时 `snapshots.map is not a function`，整个应用进入「界面启动失败」。现在兼容真实包装和旧裸数组，若仍不是数组则抛出「上下文快照响应格式无效」而不是当作空快照；页面只显示 API 返回的 phase/attempt/Token/条目与 detail 元数据，`content_retained:false` 时每项明确说明无正文，不伪造内容。补充组件测试把空列表改为真实包装，加一例真实包装列表→detail 流程。旧源码 red **2 failed | 1 passed (3)**，修后 targeted **3 passed**、恢复后 **3 passed**，全量 **83 files / 579 tests passed**（4.94s），typecheck RC0（0 bytes）、build RC0 **11.76s**。真实 Chrome 只读 API、无拦截：run `b0bb7221…` 有1张 `answer_after_tools · #1` 快照、1014/13312 tokens、6 included/0 omitted；after 列表与详情显示 model_request / chars_per_model、context 16384/output 2048、6 种 kind 且6项都为「正文未保留或已过保留期，仅保留元信息。」；after **15/15** vs before **4/15**（旧版界面崩溃，pageerror `TypeError: snapshots.map is not a function`），after 无 console/page errors、1440 无横向溢出。边界：只修已有 Run 上下文快照的响应适配，不改 API、SSE、权限或运行控制，不新增/不展示记忆正文，未覆盖其它入口或整页验收，P2 仍未完成。

**第四十九轮 Inspector 的 Memory 概览与上下文快照读取同一 Run 最新上下文快照**：此前 `AgentInspector.tsx` 的概况 Memory 与上下文「Memory 快照」只显示「未提供」，title 仍是「当前 API 尚未按运行返回 Memory 快照」；其实同一 Run 已有只读 `/api/agent/runs/{id}/context-snapshots`（列表真实包装 `{run_id, snapshots, count}`，detail 提供 `items` / `content_retained`），第48轮 Agent Lens 已经用它。现在 `types.ts` 增加 `RunContextSnapshot` / `RunContextSnapshotItem`，`api.ts` 新增 `fetchRunContextSnapshots`（兼容数组与包装、按 `created_at` 排序后取最新快照的 detail、失败记入「部分指标不可用：上下文快照」），`fetchRunMetrics` 将它作为第五个 allSettled 源。Inspector 从最新快照找 `kind: "memory"` / `label: "memories"` / `label: "preferences"` 的条目，显示 `included/partial/omitted/blocked` → 「已纳入/部分纳入/已省略/已拦截」的 status 与 `上下文快照 · phase · #attempt` 小字；加载为「…」，失败、空快照、无记忆分区各自用真实的 title 显示「未提供」，概览与上下文共用同一值。测试新增 4 例；先对旧代码 4 failed | 25 passed，修后 targeted 29 passed，恢复后 29 passed，全量 **83 files / 583 tests**（5.22s），typecheck RC0、build **11.82s**。真实 Chrome（1440×900 light，无拦截）：真实 completed run `b0bb7221-030c-462e-9aa8-8601913bc191` 的快照 `8fff6b28…`（answer_after_tools / #1）6 条元数据里 `label: "preferences", status: "included"`；after 概览与上下文均显示「已纳入」及快照小字，旧占位/title 消失，14/14；旧版两处仍是「未提供」+ 旧 title、没有快照请求，7/14；console/page errors 空、1440 无横向溢出。边界：只读既有 API，不改后端、SSE、权限或运行控制，不展示记忆正文，不把 preferences 当正文；未验证真实 `kind: "memory"` 租户数据，未改其它 Memory 页面或完整 Inspector 验收，P2 仍未完成。


**第五十轮 共享事件汇总按 next_after 翻页，Inspector 事件数与 RunDetail Token 不再止于 500 条**：此前 `desktop/src/app/pages/agent-command-center/api.ts` 的 `fetchRunEventSummary` 只读 `/runs/{id}/events?format=json&after=0&limit=500` 第一页，直接返回本页遍历结果，运行超过 500 条事件时 Inspector「事件」页签的事件数与 RunDetail 的 Token 都少算。现在按服务端 `next_after` 循环翻页，累计所有页的 `execution.usage.reported` prompt+completion 与事件数；无 next_after 用最后一事件 sequence 兜底，空页、缺失/非有限或 next_after<=after 时停止防死循环，继续把 AbortSignal 传到每页，跨页都无 usage 时仍返回 null 而非 0。只在共享前端汇总函数修；`api.test.ts` 新增 3 例，旧代码 2 failed | 14 passed，修后 targeted 16 passed、恢复后 16 passed，全量 83 files / 586 tests（5.29s），typecheck RC0、build 11.70s。受控 Chrome（1440×900 light）用真实 run `b0bb7221…`：真实 21 条事件、无 usage 时 Token 未提供、事件数 21；只把只读 JSON summaries 换成 500+2+空三页（usage 1200+300，800+0，next_after 500/502）后，after 请求 after=0,500,502，RunDetail 显示 2,300、Inspector 事件数 502（15/15）；旧版只请求 after=0，显示 1,500 与 500（8/15），page/console errors 空、无横向溢出。边界：只读既有 API，不改服务端、SSE、权限或运行控制；真实租户该 run 不到 500 条，分页由只读响应受控多页载荷验证，未覆盖其它事件消费者、大规模真实运行或整页验收，P2 仍未完成。

**第五十一轮 工作区历史对话按 next_after 翻完 Run 事件，补全过程、最终用量与上下文回执**：`desktop/src/app/pages/workspace/useChatPanelHistory.ts` 的 `loadConversation` 此前对最近 8 个有 runId 的历史回合各只读 `/runs/{id}/events?format=json&after=0&limit=500` 一页，超过 500 条事件的运行会丢掉后续步骤完成、最终 usage 与 context.bill。本轮新增 `desktop/src/app/pages/workspace/chat-history-events.ts` 的 `loadCompleteRunEvents(runId)`，从 after=0 按服务端 next_after 逐页取完并合并 events，空页或 next_after 缺失/非有限/不递增时停止；hook 改调该 helper，仍保留最近 8 个 Run 范围、request token 与 turn.runId 隔离及其它数据源。`useChatPanelHistory.test.tsx` 新增 3 例，旧实现 2 failed | 1 passed，修后 targeted 3 passed、typecheck RC0、全量 84 files / 589 tests（5.15s）、build 11.92s、恢复后 3 passed。Chrome（1440×900 light）用真实会话 `640d4211…`（run `3f3bfeff…`、24 条事件、无 usage）及只读 events 两页受控载荷（after=0 给 step started 与 1200+300 usage；after=500 给 step succeeded、final-model 1800+400 usage 与 context bill 2048/8192）验证：after 请求 0、500，显示 final-model 1800+400 tokens、完成步骤、上下文 2048/8192/1800 tokens（20/20）；旧版只请求 0，显示 first-model 1200+300、执行中步骤、上下文为空（9/20）；page/console error 空、无横向溢出。边界：只改历史对话重开时的事件读取，不改 API、SSE、权限或运行控制；`useChatPanelStream.pollRunCompletion` 在 completed 时可能未翻完事件页、审批轮询 after=0 只取 200 条的问题仍在，真实租户未触发 >500 条分页，未覆盖实时重连、大规模运行或整页验收，P2 仍未完成。

**第五十二轮 工作区聊天终态轮询按 next_after 读完事件页，审批等待轮询也读完整事件**：`useChatPanelStream.ts` 的 `pollRunCompletion` 在详情状态已 terminal 时原先会立即结束，即使当页 events 仍有 `next_after` 也不再读下一页；审批等待轮询固定 `after=0&limit=200`。现在 `chat-history-events.ts` 的 `loadCompleteRunEvents(runId, startAfter=0)` 支持续读，complete poll 在 finish/return 前把剩余页合并后重新算 process/usage，审批轮询改用它读完全部分页；不改 API、SSE、权限或运行控制。`useChatPanelStream.test.tsx` 新增 2 例，旧实现 2 failed，修后 targeted 2 passed、恢复后 2 passed，全量 85 files / 591 tests，typecheck RC0，build 11.60s。真实 Chrome 1440×900 light 在真实 workspace 会话上，用受控 SSE 只带 run id 无终态帧、再受控 detail/events/model-calls 触发轮询：after 请求 after=0,200 显示 completed 步骤与 final-model 1800+400 tokens（16/16），before 只请求 after=0 显示执行中步骤与 first-model 1200+300 tokens（9/16）；页面/控制台错误空、无横向溢出。探针首次漏拦带知识库会话的 `/api/knowledge-bases/{kbId}/agent/stream`，产生了一次真实测试问答；已删除该 run 的关联行并恢复会话为 2 条消息/原更新时间，修正为同时拦两条 stream 路径后重跑。边界：只覆盖此轮询事件分页；不改 API/SSE 协议/权限/运行控制，未覆盖真实断网、延迟多轮审批、所有聊天流入口或整页验收，P2 仍未完成。
**第五十三轮 成本账本按 execution_id 归集，Timeline/Agent Board 运行卡不再取 agent_run_id**：`fetchRunCost` 改为 GET `/costs?execution_id=${runId}&limit=500`，收到响应后再按 `execution_id` 复核，无匹配仍返回 `null`；`AgentTimelinePage.tsx` 与 `AgentBoardPage.tsx` 的 `costByRun` 以及按当前 Run 过滤成本的逻辑改按 `execution_id`，RunDetail / Inspector 的成本说明和 `types.ts` 注释也改为 `execution_id`。不改 API、SSE、权限或运行控制；Timeline 仍只读 `/costs?limit=200`、Board 仍只读 `/costs?limit=100`，未改全量成本窗口、其它成本视图或整页验收。`api.test.ts` 新增两层断言（查询与复核、无记录仍 null），RunDetail/Inspector/Timeline/Board 测试夹具改真实 execution_id 并断言不取 $5 的 agent_run_id 诱饵；旧实现 5 文件 8 failed / 65 passed，修后 targeted 5 文件 73 tests、全量 85 files / 595 tests，typecheck RC0，build 11.60s。Chrome 1440×900 light 在真实 Run b0bb7221 上用真实零账本与只读 `/api/costs` 三行受控响应：after RunDetail/Inspector `$0.0135`、Timeline/Board `$0.01`、after 20/20；before 显示 `$5.0000/$5.0000/$5.00/$5.00`、9/20；四页真实阶段仍「未提供/未提供/—/—」，无 page error、无 1440 横向溢出。
**第五十四轮 成本明细的合法空 execution_id 显示「未归属运行」，Token 与成本页不再崩溃**：`cost_entries.execution_id` 可空，`record_usage` 的 `run_id` 也允许 None（`code_review.py` 的失败/成功记录不传 run_id），而 `desktop/src/types.ts` 把 `CostEntry.execution_id` 当成必填 string，`CostsPage.tsx` 的明细列还无条件 `.slice(0,12)`；一条合法的 NULL 归属账本就会让整页落入「界面启动失败」。现在类型对齐为 `string | null`，明细在 null 时显示「未归属运行」，有效 ID 仍显示前 12 位；不改 API、成本写入、权限、SSE 或运行控制。新增 `CostsPage.test.tsx` 2 例（null 行与有效行同页），旧实现 1 failed | 1 passed (2) 加 1 个渲染错误，修后 targeted 2 passed、恢复后 2 passed；typecheck RC0，全量 86 files / 597 tests（5.11s），build 11.71s。Chrome 1440×900 light 真实登录、真实零账本基线后，只把只读 `/api/costs?limit=200` 换成一条 NULL 归属 + 一条真实 run 的合法行：after 成本条目 2、显示「未归属运行」/`b0bb7221-030` 与 `$0.0300`/`$0.0200`（16/16）；before 仅有「界面启动失败」错误屏（5/16）。两阶段成本请求均为 GET、无 1440 横向溢出。边界：只修正成本明细的渲染与类型，未覆盖自然空归属账本、其它成本视图或整页验收，P2 仍未完成。

**第五十五轮 Agent Timeline 按 execution_id 读取当前 Run 的成本，不再被租户最近 200 条账本窗口截断**：`AgentTimelinePage.tsx:918` 原先请求 `/costs?limit=200` 后在浏览器按 execution_id 筛选，租户最近窗口之外的老 Run 有真实成本也只显示 `—`；本轮改为 `GET /costs?execution_id=${runId}&limit=500`，响应后复核 execution_id 的逻辑保留。不改 API、成本写入、权限、SSE 或运行控制。`AgentTimelinePage.test.tsx` 原有成本 mock 改按 execution_id，新增「当前 Run 不在最近账本页仍读到自己的成本」一例（最近页只有其他 Run 的 $5，filtered 响应给 $0.0123）：旧实现 7 failed | 11 passed (18)，修后 targeted 18 passed、恢复后 18 passed，typecheck RC0，全量 86 files / 598 tests（5.18s），build 11.31s。Chrome 1440×900 light 用真实 b0bb7221 Run、零账本与只读 `/api/costs` 受控响应：after 请求 execution_id URL 并显示 $0.01（13/13），before 只请求 limit=200、成本为 —（9/13），无 page/console error、无 1440 横向溢出。边界：未覆盖自然账本、单 Run 超 500 条、Agent Board 仍 limit=100 或整页验收，P2 仍未完成。

**第五十六轮 Agent Board 按每个已加载 Run 的 execution_id 查询成本，不再被租户最近 100 条账本窗口截断**：`desktop/src/app/pages/AgentBoardPage.tsx:351-366` 的 `load` 原先调用一次 `GET /api/costs?limit=100`，再按 execution_id 给卡片分组；账本没有游标，窗口外的 Run 即使有成本也只显示 `—`。本轮在取得 `/agent/runs?limit=50` 后，对每个 run `Promise.all` 请求 `GET /costs?execution_id=${encodeURIComponent(run.id)}&limit=500`，`flat()` 后交给既有 `costByRun`；20 秒轮询、错误处理、卡片显示、其它请求不变，不改 API、成本写入、权限、SSE 或运行控制。`AgentBoardPage.test.tsx` 的 mock 增加 `costsByExecution` 按 execution_id 响应，既有成本归因用例改为逐 Run 响应，新增「租户最近 100 条账本窗口不含当前 Run」的回归：旧实现 2 failed | 5 passed (7)（1.03s），targeted 7 passed（862ms）、恢复后 7 passed（900ms），typecheck RC0，全量 86 files / 599 tests（5.01s），build 11.51s。Chrome 1440×900 light 用真实零账本、真实 50 个 run 及只读 `/api/costs` 受控响应（旧全局窗口 100 条其它 execution_id 的 $5 诱饵，目标 execution_id 的 $0.0123）：after 50 个已加载 run 各按 execution_id 请求、目标卡显示 $0.01（13/13）；before 只请求 `/costs?limit=100`、目标卡仍 —（8/13），无 page/console error、无 1440 横向溢出。边界：真实账本仍为 0，受控数据为只读响应构造；单 Run 超 500 条仍没有游标，其它成本视图和整页验收未覆盖，P2 仍未完成。

**第五十七轮 任务中心按服务器 offset 加载更多任务，不再停在首 100 条**：`desktop/src/app/pages/TasksPage.tsx` 的 `load` 原先只读 `/agent/runs?limit=100`，本地筛选/统计/20 条分页均只面对首批 100 条；真实租户已有 133 个运行。新增 `RUN_PAGE_SIZE=100`、`nextRunOffset`、`loadingMoreRuns`、`moreRunsError`，`load` 满页才给下一页 offset；表格底部「加载更多任务」按 `/agent/runs?limit=100&offset=…` 请求，按 run id 去重追加，短页清空，失败保留已加载行并显示错误，刷新回到第一页；`style-05-tasks-knowledge.css` 新增 `.task-load-more` 与 `.task-load-more-error`。`TasksPage.test.tsx` 增 3 例（100+33 追加并翻完 7 页、100+100+5 两次点击停止、失败后重试恢复），旧实现 3 failed | 4 passed (7)（1.15s），修后/恢复后 targeted 7 passed，全量 86 files / 602 tests passed（5.11s），typecheck RC0，build 11.57s。真实 Chrome 无拦截（`check-tasks-load-more.cjs`，1440×900 light）：服务器 100/33/0 共 133，after 初始「加载更多任务」+ 100/5 + footer100，点击只发一次 `offset=100` 后 pager 133/7、footer133、统计已完成79→94、按钮消失，翻完 7 页 133 个不重复 run 与服务器前两页一致，15/15；before 只有 100/5、点击无按钮，9/15。无 page/console error、无 1440 横向溢出。边界：只改任务中心手动加载后续页，不改 API/权限/SSE/运行控制，不覆盖并发、超大运行数、写操作后的列表一致性、其它任务视图或整页验收，P2 仍未完成。

**第五十八轮 活动流按服务器 offset 加载更多运行，不再只聚合首 50 条**：`desktop/src/app/pages/ActivityPage.tsx` 的 `load` 原先只读 `/agent/runs?limit=50` 与 `/inbox`，后 84 个运行永不进入活动时间线。本轮新增 `RUN_PAGE_SIZE=50`、`nextRunOffset`、`loadingMoreRuns`、`moreRunsError`，满页设置下一页 offset；在「全部 / 运行」下复用 `.task-load-more` 显示「加载更多运行」，点击 `GET /agent/runs?limit=50&offset=…` 并按 id 去重追加，短页停止、失败保留并可重试、刷新回第一页。真实 Chrome 用 134 个运行 + 46 个 inbox 项验证初始 96 项→146→180，after 16/16 vs before 6/16。`ActivityPage.test.tsx` 新增 3 例，旧实现 3 failed | 1 passed (4)，修后 4 passed；全量 86 files / 605 tests，build 11.87s。不改 API、`/inbox`、权限、SSE 或运行控制，未覆盖 `/inbox` 分页、并发/海量运行或整页验收，P2 仍未完成。



**第五十九轮 Agent Timeline 的运行选择列表按服务器 offset 加载首 50 条之后的更早运行**：`desktop/src/app/pages/AgentTimelinePage.tsx` 首屏仍读 `/agent/runs?limit=50`，点击「加载更多运行」按 offset=50、offset=100 顺序取页并按 id 去重追加（满页继续、短页停止，失败保留并重试）；手动刷新按已加载窗口重读三页而不再缩回 50。修改 `AgentTimelinePage.test.tsx` 新增3例，旧代码红测 3 failed | 18 passed (21)，targeted 21 passed (1.71s)，恢复后21 passed，全量86 files / 608 tests passed (5.23s)，build 11.79s；真实 Chrome 验证 50→100→134、按钮消失、手动刷新仍134，after 17/17 vs before 7/17，无横向溢出、无 console/page error。未覆盖单 Agent 超500条、搜索/筛选、其它页面或整页验收，P2 仍未完成。

**第六十轮 审计日志按服务器 offset 加载更早记录，并在加载后过滤最老记录**：`services/api/routers/auth.py` 的 `GET /api/audit-logs` 增加可选 `offset`（`Query(default=0, ge=0)`），SQL 改稳定 `created_at DESC, id DESC LIMIT ? OFFSET ?`；`desktop/src/app/pages/AuditPage.tsx` 以每页 200 条首屏加载，新增 `nextAuditOffset`、`loadingMoreAudits`、`moreAuditsError` 与「加载更多审计记录」按钮，按 offset 去重追加、短页停止、失败保留并可重试、刷新重置；加载后过滤可命中先前 200 条之外的最老记录。`admin-workspace.css` 补按钮/错误样式；OpenAPI JSON 与生成的 `ipx-api.d.ts` 同步。`AuditPage.test.tsx` 增 3 例，旧实现 3 failed | 1 passed (4)，修后 4 passed，恢复后 4 passed，全量 86 files / 611 tests passed，typecheck RC0，build 11.44s；`tests/test_auth_api.py` 的审计用例新增 offset 分页/空页/负值 422，修后整文件 9 passed，契约校验通过。真实 Chrome（无拦截、1440×900 light、真实 UX31 Admin）：管理员每次登录新增一条 `auth.login`，探针两阶段动态取 total（after 2001、before 2002）；after 由 `200 / 200 条` 经 10 次加载到 `2001 / 2001 条`（每页 200，最后短页）并隐藏按钮，按最老 resource_id 过滤得 `1 / 2001 条` 与 `tenant.register`，18/18；before 没有按钮、停在 200 条、过滤为 0 条，9/18。未覆盖超大审计量、并发一致性、导出/告警规则或整页验收，不改其它端点、权限、SSE 或运行控制，P2 仍未完成。

**第六十一轮 工作区历史对话按服务器 offset 加载更早对话，不再只显示最新 20 条**：`services/api/routers/agent.py` 的既有只读 `GET /api/agent/conversations` 增加可选 `offset`（`Query(default=0, ge=0)`），SQL 改为 `ORDER BY c.updated_at DESC, c.id DESC LIMIT ? OFFSET ?`，保留 tenant/user 作用域与 limit；不新增端点。`useChatPanelHistory.ts` 以 `HISTORY_PAGE_SIZE=20` 首屏只读最新一页，新增 `historyNextOffset`、`historyLoadingMore`、`historyMoreError`、`loadMoreHistory` 与请求序号，按 offset 去重追加、满页继续、短页停止、失败保留并可重试，打开时重置；`ChatPanelHeader.tsx` 补「加载更多历史对话」与失败提示，`herdr-05-chat-panel.css` 补样式；OpenAPI JSON 与生成的 `ipx-api.d.ts` 同步。`useChatPanelHistory.test.tsx` 增 3 例，旧实现 3 failed | 3 passed (6)，修后 6 passed（625ms），恢复后 6 passed（815ms），全量 86 files / 614 tests passed（5.72s），typecheck RC0，build 11.37s；`tests/test_workbench_api.py` 增 offset/空页/负值 422，修后该文件 8 passed、两文件固定代理环境 21 passed。真实 Chrome（无拦截、1440×900 light、真实 UX31 Admin）：实时 `/api/agent/conversations` 114 条（20/20/20/20/20/14）；after 打开 20 条，5 次点击 `offset=20,40,60,80,100` 到 114 条，短页后按钮消失，最后一条与 API 最老对话「只回复两个字：收到」一致，重开回 20 条，17/17；before 无按钮、停在最新 20 条，8/17。未覆盖并发新增/删除、极大历史量或整页验收，不改其它端点、权限、SSE、运行控制或删除/切换逻辑，P2 仍未完成。

**第六十二轮 Inspector 概览显示运行详情中的知识库、会话与 Agent 版本引用**：`GET /api/agent/runs/{id}` 早已返回 `knowledge_base_id`、`conversation_id` 与 `agent_version_id`，但指挥中心的 `RunDetail` 类型没有声明这三项引用，`AgentInspector` 概览也没有展示；完整详情页只展示其中知识库与会话。`desktop/src/app/pages/agent-command-center/types.ts` 补可选字段；`desktop/src/app/pages/agent-command-center/AgentInspector.tsx` 在概览新增「运行引用」区，加载中显示 `…`，有值时以带来源 title 的 `<code>` 显示完整值，空白或缺失显示「未提供」及字段名。`AgentInspector.test.tsx` 增 2 例，旧实现 2 failed | 16 passed (18)，修后 18 passed，恢复后 18 passed，全量 86 files / 616 tests passed，typecheck RC0，build 11.93s。真实 Chrome（1440×900 light、真实登录、无拦截、completed run `b0bb7221…`）：after 显示知识库/会话/Agent 版本三个真实 UUID，19/19；before 无该区与字段，7/19；无 page/console error 或 1440 横向溢出。未覆盖旧运行空值自然样本、其它 Inspector 数据覆盖或整页验收，不改 API/SSE/权限/运行控制，P2 仍未完成。

**第六十三轮 Inspector 上下文页签显示运行详情已有的工具白名单状态**：`GET /api/agent/runs/{id}` 早已返回 `allowed_tools`（通常是 JSON 字符串），后端 `normalize_policy` 解析、`filter_tools` 以空名单表示不按工具名称限制，但仍受风险上限、审批和沙箱 disallowed 约束；`RunDetail` 类型没有声明、Inspector 上下文页签也没有展示，真实租户 134 个运行的该值均为 `"[]"`。`types.ts` 补可选字段；`AgentInspector.tsx` 新增 `parseAllowedTools`，上下文在「权限模式」与「风险天花板」之间显示「工具白名单」：加载中 `…`、真实空数组显示「未限制（空名单）」并带解释 title、非空以带来源 title 的 `<code>` 显示「、」连接的名称、缺失或非法值为「未提供」。新增 3 个 Vitest 用例，旧实现 3 failed | 18 passed (21)，修后 21 passed，恢复后 21 passed；全量 86 files / 619 tests passed、typecheck RC0、build 11.81s。真实 Chrome 探针 `check-command-center-inspector-allowlist.cjs` 验证真实 run 的空名单 after 16/16 vs before 8/16；非空名称由浏览器内受控 detail 响应验证并再次读取服务器确认未被改动。不改 API、SSE、权限或运行控制；未覆盖真实非空白名单、并发修订、其它 Inspector 数据覆盖或整页验收，P2 仍未完成。


**第六十四轮 RunDetail 基本信息显示运行详情已有的工具白名单状态**：`desktop/src/types.ts` 的 `AgentRunDetail` 增加可选 `allowed_tools`；把解析函数提取到 `desktop/src/app/pages/agent-command-center/allowedTools.ts` 并由 `AgentInspector` 与 `RunDetailPage` 共用。`RunDetailPage` 在基本信息「权限模式」后显示「工具白名单」：空数组为「未限制（空名单）」（title 说明仍受风险上限与沙箱约束），非空显示真实工具名称的 `<code title="运行详情中的 allowed_tools">`，缺失或无法解析显示「未提供」。`RunDetailPage.test.tsx` 新增 2 个用例；旧代码红测 2 failed | 13 passed (15)；targeted 与恢复后均 36 passed (36)，全量 86 files / 621 tests、typecheck RC0、build 11.66s。真实 Chrome 探针 `check-run-detail-allowlist.cjs` 用真实 completed run 的 `[]` 与仅供浏览器内的 detail 响应替换验证 after 16/16 vs before 8/16；不改 API、SSE、权限、风险上限、审批或沙箱语义，未覆盖真实非空白名单、并发修订、其它 RunDetail 字段或整页验收，P2 仍未完成。


**第六十五轮 RunDetail 基本信息显示运行详情已有的 Agent 版本、项目与任务引用**：`GET /api/agent/runs/{id}` 已返回 `agent_version_id`、`project_id`、`task_id`；真实租户 134 条运行详情中分别 115/88/64 条非空，Inspector 概览已有这三项，但 `RunDetail` 类型没有声明，RunDetail 基本信息也未显示。`types.ts` 给 `AgentRunDetail` 补三项可选字段；`RunDetailPage.tsx` 对 detail 值 trim 并在基本信息「工具白名单」后增加「Agent 版本」「项目」「任务」：有值用带来源 title 的 `<code>` 显示 UUID，缺失/空白用「未提供」及对应 title。`RunDetailPage.test.tsx` 新增 2 个用例，旧代码红测 2 failed | 15 passed (17)，targeted 与恢复后均 17 passed (17)；全量 86 files / 623 tests passed、typecheck RC0、build 11.71s。真实 Chrome 探针 `check-run-detail-references.cjs` 以无响应替换的真实 API 验证两条 completed run：三项齐全的 `d7425340…` 与只有 Agent 版本、项目/任务为空的 `b0bb7221…`，after 25/25 vs before 8/25；不改 API、SSE、权限或运行控制，未覆盖其它引用字段、并发修订或整页验收，P2 仍未完成。

**第六十六轮 RunDetail 状态分布显示运行详情已有的验证摘要**：`GET /api/agent/runs/{id}` 返回的 `verification_summary` 已在 Inspector 结果页签本地映射，但 RunDetail「状态分布」没有显示它，`AgentRunDetail` 类型也未声明；真实 135 条运行详情中 87 条为 `not_run`、48 条为空。把 Inspector 的 `passed`→通过、`failed`→未通过、`mixed`→部分通过、`not_run`→未运行（未知值原文保留）抽到共享 `verificationSummary.ts`，Inspector 改用该函数；类型补可选字段，RunDetail 在运行状态之后显示「验证摘要」，非空值翻译并带来源 title，缺失/空白显示「未提供」。`RunDetailPage.test.tsx` 新增 2 个用例，旧代码红测 2 failed | 17 passed (19)，targeted 19 passed、AgentInspector 21 passed、全量 86 files / 625 tests passed，typecheck、build 12.02s 通过；真实 Chrome 探针 `check-run-detail-verification.cjs` 用真实 `not_run`（`0c311b8f…`）与 `null`（`fe75ca7a…`）验证「未运行」「未提供」，再仅替换浏览器详情响应验证 passed/failed/mixed/未知值且服务器未变，after 23/23 vs before 11/23；不改 API、SSE、权限或运行控制，未覆盖真实那些状态的样本、其它字段或整页验收，P2 仍未完成。

**第六十七轮 RunDetail 基本信息显示真实风险天花板、沙箱档位、审批与续跑次数**：`GET /api/agent/runs/{id}` 返回的 `max_risk_level`、`sandbox_profile`、`approval_count`、`resume_count` 已出现在 Inspector 上下文页签，但 RunDetail 基本信息没有显示。真实 135 条运行详情中记录的风险等级为 MEDIUM 60 / CRITICAL 71 / LOW 4，沙箱为 standard 87 / restricted 48，审批计数 0×77 / 1×55 / 2×3，续跑计数 0×90 / 1×44 / 2×1；受限沙箱会把高于 MEDIUM 的记录上限收紧为 MEDIUM，只读模式收紧为 LOW。把 Inspector 的 `effectiveRiskCeiling` 与 `RISK_ORDER` 移到共享 `riskPolicy.ts`（Inspector 改 import 并 re-export），`AgentRunDetail` 补 `max_risk_level`/`sandbox_profile`；RunDetail 基本信息在「工具白名单」后显示「风险天花板」（显示生效上限，收紧时注明原因与记录值，title 给出两者）、「沙箱档位」、审批次数、续跑次数；缺失显示「未提供」，计数 0 是合法值。新增 3 个测试，旧实现红测 3 failed | 19 passed (22)，targeted 22 passed，RunDetail+Inspector 43 passed，全量 86 files / 628 tests，typecheck RC0、build 11.54s。真实 Chrome 探针 `check-run-detail-policy.cjs` 以无 API 替换读取三条 completed run（restricted/CRITICAL、standard/CRITICAL/auto、read-only/LOW），并以浏览器内 route 覆盖验证只读收紧和缺失字段，服务端读回未变；after 33/33 vs before 12/33，无横向溢出、无 page/console 错误。

**第六十八轮 RunDetail 基本信息显示已有执行环境（Worktree、设备、Files Scope）**：`GET /api/agent/runs/{id}` 已返回的 `worktree_id`、`device_id`、`files_scope` 已在 Inspector 显示，但完整 RunDetail 的基本信息没有；真实 135 条运行详情中三项各有 64 条有值。把 Inspector 的 `parseFilesScope` 与 Files Scope 文案渲染提取到共享 `filesScope.tsx`，`AgentRunDetail` 补三个可选字段；RunDetail 基本信息在「任务」后显示 Worktree、设备、Files Scope（Files Scope 保留允许/拒绝路径与权限开关，缺失/空白/非法 JSON 显示未提供，空列表显示无允许/拒绝路径）。新增 3 个测试，旧实现红测 3 failed | 22 passed (25)，targeted 与恢复后均 46 passed，全量 86 files / 631 tests，typecheck RC0、build 11.52s。真实 Chrome 探针以两条 completed run 与仅浏览器内响应替换验证格式错误和已解析对象，服务端读回未变；after 28/28 vs before 9/28，无横向溢出、无 page/console 错误。

**第六十九轮 RunDetail 显示运行详情已有的能力快照**：`GET /api/agent/runs/{id}` 已返回 `capability_snapshot_json`，真实 135 条运行详情中 116 条非空、19 条为空，快照含 mode、harness、skills、tools 与 summary；真实 completed run `a92a4014-53ef-411f-b8a2-49e054778201` 中 summary 的 9/1/44 与按 tools 逐项统计的 8/1/43 不一致。新增共享 `capabilitySnapshot.ts`，Inspector 改用共享 `parseCapability`，`AgentRunDetail` 补可选字段；RunDetail 在基本信息之后新增「能力快照」区：能力模式、Harness、技能（名称、版本、pinned/title）与按 tools 逐项统计的可用/需审批/不可用/未知计数，空快照显示无技能与全 0，缺失/非法 JSON 显示「未提供」及原因。`RunDetailPage.test.tsx` 新增 2 个用例，旧实现红测 2 failed | 25 passed (27)，targeted 与恢复后均 48 passed，全量 86 files / 633 tests，typecheck RC0、build 11.58s；真实 Chrome 探针 `check-run-detail-capability.cjs` 验证真实有值与空值 run，并仅用浏览器内响应替换验证空快照/非法 JSON 且服务端读回未变，after 34/34 vs before 11/34，无横向溢出、无 page/console 错误。

**第七十轮 RunDetail 显示运行详情已有的定义快照摘要**：`GET /api/agent/runs/{id}` 的 `definition_snapshot` 之前只在 RunDetail/Inspector 中回退名称和模型，未展示其余概要；真实 135 条详情全部存在且可解析，116 条含实际定义、19 条为 `{}`。扩展 `agent-command-center/runDefinition.ts` 的 `summarizeRunDefinition`，在 RunDetail 能力快照后新增「运行定义」区，显示 name、agent_version（vN）、run_model、max_steps、tools 前 6 个名称（含总数）和 description；空对象显示「空快照」与各项「未提供」，缺失/非法 JSON 分别给出原因；不渲染 system_prompt/policy/原始 JSON，不改 API、SSE、权限或运行控制。`RunDetailPage.test.tsx` 新增 2 个用例，红测 2 failed | 27 passed (29)，targeted 与恢复后 29 passed，全量 86 files / 635 tests，typecheck RC0、build 11.67s；真实 Chrome 探针 `check-run-detail-definition.cjs` 用真实 completed run 与天然 `{}` run，并仅以浏览器内响应替换验证缺失/非法 JSON，after 36/36 vs before 9/36，无横向溢出、无 page/console 错误，服务器快照读回未变。

**第七十一轮 RunDetail 运行血缘显示委派元数据与根/父运行引用**：`GET /api/agent/runs/{id}` 已有 root_run_id、parent_run_id、delegation_depth、child_sequence、delegation_step_id，但 RunDetail 只显示 RunTree，不直接列出这些委派元数据；真实 135 条运行详情中 root_run_id 非空 116 条（87 条 root=self、29 条 root≠self），parent_run_id 非空 29 条，delegation_depth 0 有 106 条、1 有 29 条，child_sequence 全部为 0，delegation_step_id 全部为空。扩展 RunDetail 的 AgentRunDetail 类型和在「运行血缘」区新增委派元数据列表，显示委派层级、子运行序号、根运行、父运行、委派步骤；有值的根/父引用是站内链接（根等于当前 run 时只读 code），parent 为空显示「根运行」，0 为有效值，缺失显示「未提供」及来源 title。`RunDetailPage.test.tsx` 新增 2 个用例，旧实现红测 2 failed | 29 passed (31)，targeted 与恢复后 31 passed，全量 86 files / 637 tests，typecheck RC0、build 11.38s；真实 Chrome 探针 `check-run-detail-delegation.cjs` 用真实 completed delegated/root/legacy run，并仅以浏览器内响应替换验证 child_sequence=2/delegation_step_id 及全字段为空的显示，after 37/37 vs before 11/37，点击根链接真实切换 hash，1440 无横向溢出、无 page/console 错误，服务器五字段读回未变，P2 仍未完成。

**第七十二轮 RunDetail 基本信息显示续跑租约代次、持有者与到期时间**：`GET /api/agent/runs/{id}` 已有 `lease_generation`、`resume_owner`、`resume_lease_expires_at`，但 RunDetail 只显示 `resume_count`。真实 135 条运行详情中代次 0/1/2 分别 90/44/1 条且与 resume_count 相等，owner/到期仅 1 条非空（cancelled `2e37d851-8410-4b28-9c17-f28285f99ca7`）；completed gen2 run `6151196a-83ac-4845-b122-1a4da8499a7b` 的 owner/到期已清空，completed gen0 run `f4a5dcc8-211c-4539-8c0f-1ccd924886e6` 无租约。扩展 `AgentRunDetail` 类型，并在 RunDetail 基本信息「续跑次数」后显示「租约代次」「租约持有者」「租约到期」：0 为有效值，owner 用 code，到期复用 fmtTime，缺失/空白分别显示「未提供」及来源 title；不改 API、SSE、权限、运行控制或续跑/租约语义。`RunDetailPage.test.tsx` 新增 2 个用例，旧实现红测 2 failed | 31 passed (33)，targeted 与恢复后 33 passed，全量 86 files / 639 tests，typecheck RC0、build 11.51s；真实 Chrome 探针 `check-run-detail-resume-lease.cjs` 用真实 cancelled gen1、completed gen2 与 completed gen0 run，并仅以浏览器内响应替换验证 gen3/owner/到期与全字段空值、服务端读回未变，after 30/30 vs before 11/30，无横向溢出、无 page/console 错误，P2 仍未完成。

**第七十三轮 Inspector 执行页签显示续跑租约代次、持有者与到期时间**：`AgentInspector` 的执行页签此前显示 `续跑次数`，却没有显示同一 `GET /api/agent/runs/{id}` 详情已有的 `lease_generation`、`resume_owner`、`resume_lease_expires_at`（RunDetail 已在第七十二轮显示）。真实 135 条详情的代次 0/1/2 分别 90/44/1 条且等于 resume_count；owner/到期仅 cancelled `2e37d851-8410-4b28-9c17-f28285f99ca7` 有值，completed gen0 `f4a5dcc8-211c-4539-8c0f-1ccd924886e6` 无租约。扩展本页 RunDetail 类型，在 AgentInspector 执行页签「续跑次数」后新增「租约代次」「租约持有者」「租约到期」：0 有效、owner 用 code、到期用 fmtTime，缺失/空白各自「未提供」和来源 title。旧实现红测 2 failed | 21 passed (23)，实现后 targeted / 恢复后 23 passed，全量 86 files / 641 tests，typecheck RC0，build 11.80s；真实 Chrome 探针 `check-command-center-inspector-resume-lease.cjs` 以 cancelled gen1 run 与 completed gen0 run 验证 after 28/28 vs before 9/28，仅浏览器内响应替换 gen3/owner/到期及全 null、服务端读回未变，无横向溢出或 page/console 错误，P2 仍未完成。

## Pegasus 优化 P0：模型调用控制与桌面可靠性（2026-12-14～15）

依据 [Pegasus 优化方案](desktop/pegasus-optimization-plan.md) 与 [P0 验收记录](desktop/pegasus-optimization-acceptance.md)。本轮 P0（M01–M04、U01–U03）已做到可复验；P1/P2 已补齐 B03 冲突回滚、B01/B02 干净项目样例（样例级）、R01 项目/交付/构建摘要重启关联样例（样例级）与交付尝试记录；第 6 轮又打通真实 Workspace Coder 写入 worktree → 真实 BrowserTask → 正式交付 attempt 的链路（样例级）并修复 4 个规划/审批/租约根因；第 7 轮又把真实 Workspace Coder 接入 B02 缺陷→修复链（4 次 attempt，首次修复规格失败、第二次 1 行补丁通过），并修正验收脚本的 1×1 视口缺陷；第 8 轮修复 Worktree 绑定 run 对 Browser QA 的 browser_* device 工具误拦截（§15）；第 9 轮用产品 `POST /api/teams/{id}/fix-loops` 走通 **Browser QA→Coder→Regression QA** 真实闭环（§16）：真实 qa-verdict 驱动 Coder 审批写入、真实 Chrome BrowserTask 7/7 回归并产出 PASS verdict，team run `dc7c4afb…` completed；修复审批后 replan、规划 observation digest、Chrome 任务等待/语义 ref、审批设备固定、worktree 子 run 工具可见性等根因。第 10 轮又把产品 fix-loop 的交付记录做成自动行为（§17）：team run completed 后自动写 `run_delivery_attempts`（attempt `bb8873ec…` passed）与基于已落盘文件 manifest 的构建摘要，Team Run UI 直接展示；B02 已有产品级闭环证据，自动交付记录缺口解除，仍未做到全自动“一句需求→交付”。第 11 轮固定上一轮交付的写前/写后摘要回放基线 `3251c3b`（B03 备份与隔离回放，见验收 §18）；第 12 轮新增产品内置只读恢复索引/卡片，真实 Vite 前端+API 在 900×600 两次 page close→new page、以及真实原生 Tauri debug 进程两次关闭主窗（ps 确认退出）→冷启 中恢复同一交付且零写入/零模型调用（验收 §19），R01 只读范围通过；第 12.1 轮 R02–R03 通过（§20）；第 12.2 轮 R04–R07 机制验证通过，并补 R04/R05 真实独立子进程、R07 真实 Tauri/WKWebView 表单提交 + 12s eval 超时 + 退出冷启证据（§21）；第 12.3 轮补充 R08 审批中断、R09 旧租约/并发写回保护、R10 V156 `operation_id` 交付幂等（后端组件 + 真实 Compose HTTP 响应体丢弃验证，§22）；随后第 12.3.1/12.4–12.7 与第 13–14 轮补充 R08 收尾、R11–R12 浏览器样例、R10 并发与本机部署、本地单页打包/计数器 QA（§23–§28）；正式签名 release 原生、计划 §07 每项独立测试项目全矩阵、真实主机断网与真实双窗口租约竞争及模型/写入自动重试仍未执行。

- **调用授权（V154）**：新增 `model_call_authorizations` / `model_call_requests`（RLS + `ipx_app` GRANT），`model_usage.authorization_id`；`services/model_gateway/call_control.py` 按 run 建授权（默认 max 16、TTL 3600s、允许 answer/planner/memory/tool），`claim_model_request()` 用短事务 `SELECT … FOR UPDATE` 原子扣减额度、登记 request_key，拒绝也留 `denied` 行。`OpenAIChatClient.complete/stream` 每次 attempt（含重试、备用 provider、后台记忆）先 claim；超时记 `unknown` 不退额度，`ModelCallDenied` 穿透 planner/direct_answer/synthesis 不被吞掉，不允许 fallback 时 `FallbackChatClient` 不切换。run 起始事件带 `model_authorization_id`、`model_call_limit`、允许用途、allow_fallback；新增 `GET /api/runs/{run_id}/model-calls` 汇总授权/请求/按用途用量，未知花费返回 `unknown_cost` 与 `cost_usd: null`。
- **请求契约**：`QueryRequest` / `AgentRunRequest` / `HarnessRunRequest` 加 `call_limits`（1..100，用途白名单、fallback、TTL）和 `memory_extraction`；`direct_answer` / `finalize` 在关闭时跳过自动记忆提取。`contracts/openapi/ipx-api-v1.json` 重新导出（414 paths / 505 operations），架构文档版本号同步 V154。
- **桌面调用控制 UI**：发送前可选本轮上限（1/4/8/16/32，默认 16）与“后台提取记忆（会额外调用模型）”开关，明确提示关闭只影响新的提取且不自动备用；普通会话会传 `memory_extraction` 与 `call_limits`。回复下显示“模型调用 N / M 次”、已用尽/记忆跳过原因、按用途/模型的 tokens 行、“费用未知”；`ChatTurn` 完成后拉 `/api/runs/{id}/model-calls`，历史加载也恢复。模型选择不再静默从失效 profile 切 Auto：显示“模型已失效/模型已停用”、给出“使用 Auto”动作并可重选；模型目录会重新拉取，停用模型服务端拒绝且 mock 网关外发为 0。`ModelsPage` 新增“检查配置”（不发推理请求）与“真实测试（1 次）”（service 单次 `complete`、不重试、不记忆），结束显示“已调用 1 次，记忆提取已跳过”；后端为 `POST /api/model-profiles/{id}/test-connection`（`mode=config|inference`）。
- **断流与刷新一致性**：流必须以 `[DONE]` 或非空 `finish_reason` 结束，否则抛 `model gateway stream ended before completion` 并 fail run（不再把半截回答当 completed）；`GET /api/agent/conversations/{id}` 增加 `runs`（状态/错误/答案），前端重新打开历史时把失败 run 恢复为失败气泡（刷新后不丢失失败态、不重发）。
- **桌面可靠性**：900×600 两主题实测 U01（Skills 筛选/任务 6 个筛选 tab 全可达、无横向溢出）；U02 在真实 Monaco 用专用工作区文件逐字节验证 ⌘A/⌘V/⌘S/⌘Z/⇧⌘Z 与工具栏全选/撤销/重做、搜索框 ⌘A 作用域；U03 在 `chat-stream.ts` 加终态守卫，完成后迟到的 planner/step_started 事件不再改回“正在规划”，`ProcessTimeline` 在无步骤的完成消息上不再显示“正在规划步骤”。
- **验证**：`npm run typecheck` 通过；desktop vitest **64 files / 448 passed**；`npm run tauri build` 成功（`Pegasus.app` 26.84 MiB、dmg 11.11 MiB，00:09）。后端全量 **2414 passed / 13 skipped / 1 failed / 84 errors**：84 errors 是未构建 MCP 七语言示例（既有环境问题），唯一 failure `test_db_pool.py::test_returned_connection_is_reused` 在基线 f530338 worktree 同样复现（非本轮回归，已记入 `docs/quality/known-test-failures.md`）。调用控制定向（含 M01/M03/M04 与 stream）均通过；UI 证据见 `build/desktop/qa/` 与 `/tmp` 日志。
- **B03 冲突回滚（补充）**：`desktop/runtime/src/tools.rs` 在本地写入后保存备份 sidecar（after_sha256/after_text），`revert_file_checked` 发现 Agent 写入后又被手工修改就返回 `status=conflict` + before/agent/current，不覆盖文件；`RunDetailPage` 的“撤销/全部撤销”现在真的先调设备 `revert_local_file`，冲突时显示三方差异且不提交 rejected 结论（修掉原先只记审阅结论、不改磁盘的缺口）。`desktop/runtime` 90 passed、`desktop/src-tauri` 194 passed、desktop vitest 448 passed；浏览器 UI `B03_UI_OK true`。**仍未执行** B01/B02 的产品级计数器与自动修复闭环、R01 的完整项目/产物/构建摘要追溯；真实 DeepSeek 供应商未做 M01–M04 验收；B03 未在 B02 自动修复进程内复验。
- **B01/B02 浏览器执行层子集（补充，机制级）**：新增 `desktop/e2e-macos/scenarios/counter.mjs` 与夹具 `/counter`（`?broken=minus`），在真实 Tauri debug 构建 + WKWebView 中经 BrowserTask 契约跑 14 步计数器：B01 completed 14/14，数值 0→1→2→1→0，重新加载仍为 0；B02 缺陷版第 11 步 verify 连续 3 次失败并 failed（error「连续失败达到 3 次，任务中止」，页面停在 2），修复版同一计划全量重跑 completed 14/14。`node run.mjs counter` 15/15 断言通过。**这只是执行层机制验证**：夹具预置、无自动修复/attempt 编号/构建摘要，产品级 B01/B02 仍阻塞。
- **R01 重启恢复子集（补充，机制级）**：新增 `desktop/e2e-macos/restart.mjs`（两个真实 Harness 顺序启动，不用 `simulate_interrupt`）：创建仅含 3 个 `wait` 的 BrowserTask，在第 1 步 running（attempts=1）时 SIGTERM 退出应用，再用同一 app data 冷启动。任务 `bt_1797266310797_24` 从 running 续跑到 completed 3/3，第 1 步 attempts=2，历史 23 条任务记录保留且没有复制，恢复期间新夹具请求为 0，标签 URL 记录恢复；10/10 断言通过。证据 `build/desktop/qa/p1/r01-restart.json` 记 debug 二进制 sha256 `c60b7d00…5e201dfb`、运行 sourceCommit `761155d`、worktree 空。这是 R01 的早期机制子集；第 5 轮追加的项目归属/构建摘要关联见本段下方（§12）。**仍未覆盖**：在途 click/fill 的 uncertain 分支、审批恢复或真实 DeepSeek 自动交付。
- **编程交付尝试记录（第 4 轮新增，V155）**：新增 V155 表 `run_delivery_attempts`（双迁移目录、RLS/GRANT）与 `GET/POST /api/runs/{run_id}/deliveries`：按 attempt_no 追加不可变记录，保留 goal/summary、plan、build 版本+sha256、changes、checks（期望/实际/证据）、unresolved、evidence，由服务端计算 digest 并审计；重复 attempt_no 返回 409，parent 必须属于同 run。`RunDetailPage` 新增“编程交付记录”面板（`RunDeliveries.tsx`）：最新 attempt 展开、旧 attempt 折叠，失败轮次不被通过轮覆盖并显示“修复自尝试 N（未通过）”。真栈 V154→V155 迁移成功并重建 api；ux31 run `7373b976…` 用 API 写入 failed attempt 1 与 parent 指向它的 passed attempt 2，浏览器级 UI 读到 2 张卡及全部检查/未通过项（`build/desktop/qa/p1-delivery-records.png`）。测试：新 API 测试 2 passed；desktop 65 files / 453 passed；OpenAPI 415 paths / 507 operations，文档数字 V155。**仍是记录层**：不由执行器自动写入，无自动修复编排/构建自动采集，不是 B01/B02/R01 的完整通过证据。
- **B01/B02 干净项目样例（第 5 轮新增，样例级通过）**：`desktop/e2e-macos/scenarios/delivery.mjs`（`node run.mjs delivery`）在临时目录写计数器项目源码（`server.mjs`、`public/index.html`）并由 `node server.mjs` 监听随机端口；同一 14 步计划经真实 Tauri/WKWebView BrowserTask 执行。B01 completed 14/14、页面 0→1→2→1→0 且重新加载仍为 0（build `counter-delivery.b01`，task `bt_1797267381032_29`）；随后对同一 HTML 把减号处理器的 `if (false) return;` 改为 `if (true) return;` 并重启，B02 首轮在第 11 步 verify 3 次失败并 failed（task `bt_1797267383927_54`，页面停在 2），再对同一文件改回后重启，全量重跑 completed 14/14（task `bt_1797267385963_72`，build `counter-delivery.b02-fixed`）。三次尝试通过正式 `POST /api/runs/{run}/deliveries` 写入 run `4aa4ef63-607c-4a39-b8fe-049fdeb7e328`，attempt 2 失败、attempt 3 parent 指向 attempt 2；详情页 `#/app/tasks/4aa4ef63…` 显示 3 张卡（第三张默认展开），可见失败检查的期望/实际、未通过项与修复关联（`build/desktop/qa/p1/delivery-sample-records.png`）。18/18 断言通过。**仍是验收脚本充当编排器的样例**：缺陷与补丁写死，非产品内置自动编程/自动诊断；B03 未串入。
- **R01 项目/交付关联样例（第 5 轮追加，样例级通过）**：项目归属 run `78b5deb9-3901-4a92-a128-a7d5c9e1b71a`（`project_id=61bdcc31-7b88-4561-aa00-6b21dcc8d5a6`，`桌面验收项目`）重跑 `delivery.mjs`：18/18 断言通过，B01 task `bt_1797267688081_35`，B02 缺陷版 `bt_1797267691530_60` failed、修复版 `bt_1797267694123_78` completed 14/14；3 次 attempt `fa736e2c-…` passed → `1aaeca54-…` failed → `247f47b0-…` passed（parent=attempt 2），三次 evidence 路径已按新目录动态生成（`delivery.mjs` 的 `evidencePath()`）。`restart.mjs` 增加可选 API 对照：真实 debug 应用建 task `bt_1797267771198_37`（3 个 wait）后在第 1 步 running/attempts=1 时 SIGTERM 退出，冷启动后任务/36→37 条历史无复制地恢复并续跑到 completed 3/3（第 1 步 attempts=2），恢复期间 fixture 新请求 0；重启前后 project/run/3 次 attempts 的 id/digest/build sha 完全一致，UI 打开 run 仍显示 3 张交付卡（尝试 2 未通过含检查/未通过项）。**13/13 断言通过**（3 条观察项）；证据 `build/desktop/qa/p1/delivery-sample-r01/`、`build/desktop/qa/p1/r01-project/`（`r01-restart.json`、`ipx-r01-project.log`、`delivery-sample-records.png`）。**仍是样例级**：项目/记录是服务端持久化数据、由验收脚本前后读取比对；构建摘要由脚本写入，不是产品自动编排/自动恢复 UI。
- **真实 Workspace Coder 写入 + 真实 BrowserTask（第 6 轮新增，样例级通过）**：修复 4 个真实运行缺陷后，`POST /api/agent/chat`（project `2db2ca1c…`、task `90e60680…`、worktree `3b1e65b1-84ce-489f-b0f3-c3ab2e992712`、branch `ipx/counter-agent-8`、device `717ab3a0…`）经审批（approval `80b77da6…`）由 Workspace Coder 把完整计数器 HTML 写入 worktree08 的 `public/index.html`（2353 bytes，sha256 `ee1983bd…00f4cfe`；diff 100 insertions/12 deletions）；run `d7425340-e7cd-403e-89fb-1a57ab55b563` steps 5/5 completed，主 workspace clean。随后新增 `scenarios/agent-counter.mjs`（已注册 `agent-counter`，`IPX_AGENT_WORKTREE` 启项目自己的 `server.mjs`）用真实 Tauri debug/WKWebView BrowserTask `bt_1797269763965_40` 跑 14 步，**7/7 断言通过**，任务 completed 14/14、页面 0→1→2→1→0、reload 0；正式 attempt 1 `115b1d96-a6e1-49b6-9b87-d608fd79ec06` passed（digest `db973db9…`，7 checks，build `workspace-agent-counter-08`，manifest sha256 `9913494c…`），详情页 UI `ok:true` 1 张卡。修复：`planner.py` 无条件过滤缺/空/占位写参数并传播依赖（含 deterministic fallback）；`model_gateway/planner.py` `IPX_PLANNER_MAX_TOKENS` 默认 700、Compose api/agent-worker 设 2000（此前 700 截断导致 invalid_plan 回退）；`approval_workflow/activities.py` 的 `_approved_device_context` 把 run 的 worktree `execution_context` 传给获批设备调用（此前写进默认 workspace，污染文件已还原、run 已 cancel）；`run/bundle.py` 在 capability_snapshot UPDATE 后立即 commit，消除 `RunLease.renew` 短连接自锁（曾致 API 挂起）。最终测试 35 passed（17.78s）+ 相关回归 62 passed（24.88s）；证据 `build/desktop/qa/p6/agent-counter/`。**仍是验收操作/脚本串联**：没有产品内置自动编排；B02 的缺陷→自动诊断→修复→全量回归还只在第 5 轮脚本样例中（§11）、未跑在这条真实 Coder 链路上；R01 未重跑；构建摘要仍由脚本计算写入；不能宣布目标完成。
- **真实 Workspace Coder B02 修复链（第 7 轮新增，样例级通过）**：在 §13 的真实 worktree08 2353-byte 通过稿上复制 worktree09 并注入 1 行减号缺陷（`count = count - 1;` → `count = count; // B02 注入缺陷…`，2405 bytes sha256 `43febbcb…`）。真实 Tauri BrowserTask `bt_1797270829759_51` failed：10/14、1 failed，第 11 步 verify 3 次「页面内容不包含『计数：1』」，页面停在 `计数：2`，error「连续失败达到 3 次，任务中止」。真实 Workspace Coder run `f506437d-2f1a-4a7f-93a5-ffae7b119561`（worktree13，5/5 completed，local_write_file 2975 bytes）第一次修复算术恢复但整页重写（110+/85-）并丢失 `计数：` 前缀，真实 BrowserTask `bt_1797270834329_52` failed 于第 2 步 verify（1/14，缺 `计数：0`）；该失败轮保留。第二次真实 Coder run `def91e44-0067-4bbf-8c93-d235825612c7`（worktree15，5/5 completed）用 local_apply_patch 只改第 106 行 `valueEl.textContent = String(count);` → `String.fromCharCode(0x8ba1, 0x6570, 0xff1a) + String(count);`，2975→3021 bytes sha256 `48cba395…`；真实 BrowserTask `bt_1797270842631_53` completed 14/14、页面 0→1→2→1→0、reload 0。run `d7425340-…` 的正式交付记录已追加为 attempt 1 passed → 2 failed → 3 failed → 4 passed：attempt 2 `a32403f0…`、attempt 3 `65a8fe0f…`、attempt 4 `be1277eb…`，parent 链 1→2→3 且 GET 回读一致（`build/desktop/qa/p7/delivery-attempts.json`）。
  本轮修复的规划/代币问题：`services/agent_runtime/planner.py` 的 `_has_concrete_write_arguments` 增加递归 `unresolved_placeholder`，拒绝 edits/content 嵌套占位（run `82510d5f-…`/`4c44969d-…` 的派生说明被拒；run `c82c1f4c-…` old/new 整页相同的空补丁被拒）；新增 2 个 planner 测试。run `8b29a007-…` 带 observation 的 replan 被 2000 token 截断、空步骤后 `/api/agent/chat` 409，`deployments/compose/compose.yaml` 两处 `IPX_PLANNER_MAX_TOKENS` 默认 2000→**4096**（容器重建、health 200）后 f506 生成完整 2926 字符 HTML 计划。最终定向 pytest **37 passed（18.19s）**，日志 `build/desktop/qa/p7/pytest-targeted.log`。
  验收脚本另有 1×1 视口 bug（`resetTabs` 后 `userNavigate` 用 `CREATE_BOUNDS=(0,0,1,1)`，在无 active tab 时提前 `panel_show` 不生效；点击被 `#inc` 遮挡）。在 `agent-counter.mjs`/`counter.mjs`/`delivery.mjs`/`restart.mjs` 的导航后补 `panel_show`，并在修正后全量重跑：counter 15/15、agent-counter B01 7/7 + 缺陷 8/8 + 首次修复 8/8 + 二次修复 7/7、delivery 15/15（未写 API）、restart 13/13（tasks 50→50、旧 run/3 attempts 一致）；证据全部在 `build/desktop/qa/p7/*-fixedviewport/` 及各 `b01-real-coder-recheck`。旧 1×1 结果不再引用。**仍是验收操作/脚本编排**（创建 task/worktree、修复题面、审批、BrowserTask、写 attempt 都是操作者/脚本；没有产品内置自动诊断/规格门/自动回归），目标不能标完成；详见 `docs/desktop/pegasus-optimization-acceptance.md` §14。
- **产品级修复闭环前置修复（第 8 轮新增，部分修复）**：尝试走产品 `POST /api/teams/{id}/fix-loops` 时，真实 Browser QA run 因 Worktree 绑定 run 的 device 工具门禁先拒绝 `browser_task_list`（run `0d6405a6-…`，error `Device tool has no Worktree-aware file-scope adapter`）。`services/agent_runtime/execution.py` 新增 `WORKTREE_SAFE_DEVICE_TOOLS` 白名单（12 个 `browser_*`）；路径/files_scope 检查与 `computer_*`/其他 transport 仍拒绝，`tests/unit/test_scoped_tool_dispatch.py` 增 `device/computer_click` 阻止与 `browser_task_list/create` 允许的用例。重建 api/agent-worker 后同一探针 run `3d2c1fc0-…` 不再被策略拒绝，但 error 变为 `no online device provides browser_task_list`——在线设备 `717ab3a0…` 的 standalone runtime 只声明 `local_*`、无 `browser_sender`；Tauri e2e harness 不接网关，尚无真实 BrowserTask/qa-verdict/fix-loop。定向 pytest **39 passed（17.00s）**，health 200；证据 `build/desktop/qa/p8/`，详见 `docs/desktop/pegasus-optimization-acceptance.md` §15。目标仍未完成。
- **产品级 Browser QA→Coder→Regression QA 修复闭环（第 9 轮新增，通过）**：`POST /api/teams/1518922f-14a2-4c99-a2c1-2a9c30436cf7/fix-loops` 消费源 Browser QA run `c2aef3a0-083b-4122-8df2-ac7d44d6cb10` 的 `qa-verdict 7ca558d3-…`（c1 FAIL，589B sha `9bc24d43…`），team run `dc7c4afb-364c-498f-b4f5-1a07ceb4b6ef` completed；fix child `d2ba3ac7-…` 以 `local_apply_patch` 把 worktree `4fb52060-…` 的 `public/index.html` 从 2405→2409 bytes（sha256 `eb978b01…6f37921a`，`count = count - 1;`）；regression child `c989efdb-…` 的真实 Chrome BrowserTask `bt_1797276645244_351` 7/7 通过并发布新 `qa-verdict fc7982cb-…`（v13，713B，c1 PASS），产品 `validate_regression` 接受，两 task SUCCEEDED。本轮修复：`run/plan_loop.py` 审批恢复后继续 replan（上限 5 轮）、Browser 结果 observation digest、`run/execute.py` planner run_id 注入、`browser_task_get_result` 有界等待终态、Chrome 快照 precheck 回退与 `name:<可访问名>` 稳定 ref、restricted worktree 子 run 的 `browser_task_create` 可见性（仍需审批）、worktree 下 `publish_artifact`、审批设备固定（Temporal/非 Temporal 两路传 `execution_context`）、`team.py` 等审批恢复、`fix_loop.py` 分轮契约与只读回归提示。定向 pytest **97 passed（31.80s）**、`cargo test` **197 passed**；证据 `build/desktop/qa/p9/`。边界（第 9 轮当时）：仍需人工发起源 QA/审批高风险工具，未自动写交付 attempt/构建摘要；其中自动交付记录/构建摘要已在第 10 轮补齐（§17）。B03 未在闭环重验，R01 仍样例级。详见验收记录 §16。
- **产品 fix-loop 自动交付尝试与构建摘要（第 10 轮新增，通过）**：产品 `run_fix_loop.finalize` 在 team run completed 后从持久化的 child steps、source/regression `qa-verdict` 和 worktree 元数据调用既有 `record_run_delivery`，自动写同一 team run 的 `run_delivery_attempts` 并设置响应 `delivery_attempt`；`fix_loop.build_delivery_attempt` 生成 `build`（manifest 每文件 path/bytes/sha256，规范 JSON 的 sha256 为 build sha）、changes（before/after hash）和 9 条 evidence。写后 hash 先取写后重读内容；本轮 Coder 未写后 read，`_patched_content` 只在精确 hunk 按 `start_line` 唯一匹配且新字节数匹配时重建（line 89 `count = count;`→`count = count - 1;`），不猜测。
  真实 r10e：源 QA run `c962da24-…` completed、BrowserTask `bt_1797298871564_507` failed（8/11、第 9 步 verify），verdict `422a2a5b-…` v19 589B sha `db78dc32…` c1 FAIL；产品 fix-loop team run `b97ca877-…` completed，fix child `dcab7779-…` 4/4、regression child `a92a4014-…` 6/6，真实 Chrome BrowserTask `bt_1797298916300_525` **7/7** PASS、verdict `dbdaf8bc-…` v20 861B sha `df01828a…` c1 PASS。自动 attempt **`bb8873ec-e2e6-4941-a6c3-220659ce745f`** attempt 1 passed、digest `ca1938b1…`；build `fix-loop-b97ca877` sha256 `700a56a5…`、manifest `public/index.html` 2409B sha256 `eb978b01…`，before/after sha 为 `43febbcb…`→`eb978b01…`。`GET /api/runs/b97ca877-…/deliveries` 回读 1 条。Team UI 挂载 `RunDeliveries` 并按 run 状态刷新，真实 Vite + API 的 1440×1000 脚本 10/10 检查通过、consoleErrors `[]`；截图 `build/desktop/qa/p10/p10-team-delivery.png`。定向 pytest **35 passed in 18.77s**（fix_loop/run_delivery_attempts/team_api/team_runtime），desktop typecheck 通过、vitest **65 files / 454 passed**。边界：仍需人工发起源 QA/审批高风险工具，B03 未在闭环重验，R01 仍样例级；build 是 Coder 落盘文件的 manifest 摘要，不是独立编译流水线产物。证据 `build/desktop/qa/p10/r10e/`（含 `verification-summary.json`、`qa-run.json`、`fixloop-response.json`、`deliveries.json`、`source-verdict.json`、`regression-verdict.json`、`team-delivery-ui.log` 等）及验收记录 §17。
- **阻塞判定（第 3–8 轮历史；第 9–10 轮已解除）**：以下为第 5–8 轮当时的阻塞记录（第 9 轮产品 fix-loop 已真实跑通，见上条及验收记录 §16；第 10 轮自动交付记录见 §17）：产品内仍没有把 run、文件修改、启动、浏览器验证、修复 attempt、回归与交付报告串起来的内置编程编排器；`delivery.mjs` 只是验收样例的外部编排。B01/B02 与 R01 已按“通过（样例级）”记录，B03 机制级；第 6 轮真实 Workspace Coder 已能在审批后写 worktree 并经真实 BrowserTask 验证（§13），但操作者/脚本仍把手动提交、审批、项目服务器启停、BrowserTask 与 attempt 写入串起来。R01 的关联由验收脚本读取 API + 真实应用重启组合而成，重启后 UI 仍可查 3 张记录卡（浏览器级真实 API），仍未自动生成构建摘要/自动绑定 latest attempt。第 7 轮真实 Workspace Coder B02 修复链仍是验收操作/脚本编排的样例（§14），没有产品内置自动诊断/规格门/自动回归。第 8 轮已解除 Worktree 绑定 run 对 `browser_*` device 工具的误拦截，但仍没有可用的 browser 设备会话，产品 fix-loop 无真实 BrowserTask/qa-verdict/通过记录（§15），目标不能标完成。验收记录 §9、§11、§12、§13、§14、§15、§16、§17 给出边界与下一步。

- **第 11 轮 B03 交付恢复点基线（2026-12-15，已提交 3251c3b）**：把第 10 轮真实交付 `bb8873ec…` 的备份与 Coder 写后文本带入独立副本，真实 Coder 的 `local_apply_patch` 参数重放产物与已交付文件逐字节一致，人工追加的中文/CRLF 修改保留；写前/写后摘要均匹配才能恢复，未知/损坏版本不会覆盖。`3251c3b` 独立提交 3 文件（+271/-22），第 12 轮复跑运行时 96 passed、证据回放 1 passed、desktop 文件历史 5 passed；证据 `build/desktop/qa/p12/baseline/`、验收 §18。
- **第 12 轮 R01 只读恢复入口（2026-12-15，浏览器级 + 原生 debug 进程退出冷启通过）**：`desktop/src/app/recovery.ts` 按 tenant+user 保存最多 8 条本机恢复索引（project/run/status/last_event_seq/last_synced_at，不含令牌/正文），`App.tsx` 在首次进入 scope 时自动打开 `RecoveryResume` 卡片，`Shell` 标题栏保留入口，`TeamsPage` 写索引，`router/dispatch` 支持 `#/app/teams/:id`；`team.py` 的 board 补 `project_id`。卡片只读 GET board/deliveries/project，区分 completed/running/needs-decision 或 404/403/不可达，不重试不写入。真实 Vite+API 900×600 两次关闭页面→新页面：31/31 检查通过（同一 attempt `bb8873ec…`、build `700a56a5…`、digest `ca1938…`；model_usage/agent_runs/steps/attempts 增量全 0；无 console/page error）。另用真实 macOS Tauri debug 构建（`desktop/src-tauri/target/debug/ipx-desktop`，`ai.ipx.desktop.e2e`，sha256 `b46cb157…`，默认 1440×900，经 18080 代理）登录原生窗口并查看原 Team Run：两次关闭主窗后 `ps` 确认 PID 30747/31336 已退出，冷启 PID 31336/31580 均自动弹出同一恢复卡片（b97… / fix-loop-b97ca877 / sha256 700a56a5…），点“查看交付与证据”回同一 `#/app/teams/b97…` 与原交付；7 项 DB counts（model_usage 287、agent_runs 106、steps 370、attempts 20、target 1、fix 4、reg 6）delta 全 0。`npm run typecheck` 通过，desktop vitest **68 files / 472 passed**，`pytest -q tests/test_team_api.py` **4 passed**；证据 `build/desktop/qa/p12/r01/`（含 `native-restart-summary.json`、`native-reopen-*.png`/`.ax.txt`、`native-process-exit-check.txt`、`native-build.log`）、验收 §19。**边界**：原生是 e2e identifier debug 构建、未在原生窗口复测 900×600；R02–R12 正式矩阵、light/键盘焦点/跨租户 UI/目录丢失未执行，自动续跑未开放。
- **第 12.1 轮 R02–R03 安全 wait 恢复与后台运行重连（2026-12-15，真实原生 Tauri debug 进程；机制范围通过）**：R02 用既有 `desktop/e2e-macos/restart.mjs`（真实 debug/WKWebView，同一 app data，新 Harness 冷启）复验 `bt_1797308746737_52`：重启前第 1 步 running/attempts=1，重启后同一任务续跑 completed 3/3，三步 attempts **2 / 1 / 1**，tasks 50→50 无复制，恢复期间 fixture 新请求 0，**11/11 断言通过**（3 notes）；证据 `build/desktop/qa/p12/r121-r02/`。R03 最终 trial team run **`ffd5ba95-bfa4-4bf1-919b-1859c7e34c53`**（task `cbad8a92…`、child `32a6fc80…`、branch `ipx/qa-browser-r121e`）：ux32 04:46:20.234Z 批准 `browser_task_create`，navigate 后 **wait 04:46:23.037Z 开始 → 04:46:23.647Z 关闭主窗（`ps` 确认 PID 45433 退出）→ 冷启 PID 45832 → 恢复卡片仍显示「原任务仍在后台运行」→ 回同一 `#/app/teams/ffd5…` 看板 04:46:30.130Z RUNNING → wait 04:46:38.094Z 完成（attempts=1）→ 04:46:41.764Z team completed → 04:46:43.835Z UI completed**。BrowserTask `bt_1797309980252_76` completed 2/2；批准前→完成后 `team_runs 19 / team_tasks 32 / agent_runs 118 / agent_run_steps 381` 等不变（无新增运行/子任务/步骤），仅 `model_usage 306→309`、pending 3→2。顺手修 `TeamsPage` 列表 badge 与 board poll 不同步（新增 `syncRunSummaryFromBoard`，`TeamsPage.sync.test.ts` 3 例），完成后左侧 badge 确认「已完成」；typecheck 通过，desktop vitest **69 文件 / 475 passed**。证据 `build/desktop/qa/p12/r121-r03/`（`verification-summary.json`、`attempt6/` 的 recovery/board/completed 截图与 AX、timeline、close、child、steps、sanitized）与验收 §20。**边界**：R04–R12、release 原生、模型请求/写入自动重试仍未执行；attempt2–5 是失败/探索 trial，不计通过（attempt5 关闭在审批等待期，attempt6 才在真实 wait 中关闭）。
- **第 12.2 轮 R04–R07 模型、文件与浏览器副作用保护（2026-12-15，初始组件级验证）**：R04 改 `services/model_gateway/call_control.py`：同授权已有 `status='unknown'` 时 `claim_model_request` 以 `unknown_outcome` 拒绝后续请求、不重试不切 fallback，`ReadError/WriteError/RemoteProtocolError` 亦记 unknown；新增/更新 `tests/test_model_call_control.py` 用例，MockTransport 收下请求后 ReadTimeout，外发 calls=1、重装 context 后 fallback backup calls=0、memory 拒绝、used=1/unknown=1，模块 **21 passed**。R05 为 `tests/test_wp11_10_durable.py` 新增写后回执丢失测试，durable 写动作保持 `UNCERTAIN`/attempt 1，fresh DB+新 executor 不再调用 delegate，after SHA-256 只匹配一次，reconcile 后回放已存结果；**6 passed**。R06 新增 `desktop/src/file-history.conflict.test.ts`（2 passed）并读取真实 Chromium 900×600 三方冲突弹层结果（8/8 checks、无 console error、无溢出、截图 `build/desktop/qa/p12/r122/r06/r06-revert-conflict.png`），真实临时 workspace 的 `fix_loop_rollback` **3 passed / 1 ignored**，人工字节保留、revert_file 报 Conflict。R07 `desktop/src-tauri/src/browser/executor.rs` 抽出等价 `mark_uncertain_outcome` 并新增 3 个测试：click 超时 uncertain、attempts=1、can_replay=false，任务 `NeedsUserInput`、无 pending 后续；executor tests **6 passed**，完整 src-tauri lib **200 passed**。初始整体回归 pytest **48 passed in 25.85s**、typecheck 通过、vitest **70 文件 / 477 passed**；证据 `build/desktop/qa/p12/r122/`（`verification-summary.json`、r04–r07 日志与 r06 截图/脚本/UI JSON）。**边界**：初始用例中 R04/R05 用 MockTransport + fresh DB/context 模拟重启，R07 的 submit 计数是 Rust 合成的，R06 的浏览器 UI 由模块直接调用渲染；随后补真实子进程/WKWebView 证据见下条。未做计划 §07 的每项独立测试项目全矩阵，R08–R12、release 未执行。
- **第 12.2 轮 R04–R07 真实子进程/WKWebView 补验（2026-12-15）**：最终五文件 pytest **50 passed in 27.86s**（初轮 48 passed 25.85s）；新增真实子进程用例 **2 passed in 11.86s**。R04 用本地 `ThreadingHTTPServer` + 两个独立 Python 进程：首个 `OpenAIChatClient(timeout=0.25,max_retries=2)` 收到请求后 0.8s 超时，complete/memory 均 `unknown_outcome`；第二进程 `FallbackChatClient`（primary+backup）同样被拒；server 合计只 1 POST，DB unknown 1 / denied≥2 / used 1（未用真实外部供应商或计费）。R05 新子进程的 fake delegate 真写 after 后 `os._exit(23)`：父断言 returncode 23、DB `STARTED`/attempt_count1/uncertain_calls1、文件 after；第二子进程 resume 得 uncertain、delegate 未调用且字节未变；手工 reconcile 后回放同 result。R07 新脚本 `desktop/e2e-macos/r07-submit-timeout.mjs`：真实 Tauri debug（sha256 `8c31fb5c…f40b`、sourceCommit `f0bbd8d`）打开本地 HTTP 表单，submit handler 先 sendBeacon 一次 POST、再阻塞 48s；WebView eval **12s** 超时 → task `needsUserInput`、click uncertain attempts1、uncertainStepId `bt_1797311720679_53_s2`；server POST 在超时前恰 1 次；SIGTERM 退出→冷启同 app data 后同 task/step，5s 后 postings 1→1、同 rootRun 仅 1 task；**13/13 checks、5 notes**，task `bt_1797311720679_53`，证据 `build/desktop/qa/p12/r122-r07/`。R06 无新改动仍为组件级（临时 workspace 真字节冲突 + 模块级浏览器 UI）。**仍属机制范围**：未做计划 §07 每项独立测试项目全矩阵、真实外部模型供应商/计费、R05 完整桌面 app kill、R06 完整原生工作区面板、R07 的 45s 外层步骤超时和其他浏览器；R08–R12、release 未执行，自动重试未开放；汇总 `build/desktop/qa/p12/r122/verification-summary.json`。
- **第 12.3 轮 R08–R10 审批中断、并发租约与交付幂等（2026-12-15，后端组件级 + 真栈 HTTP）**：R08 用真实 Postgres harness 在 gate 等待中取消等待端（不清理）→新 DB 连接仍读到 pending；拒绝使 approval/execution 变 rejected、无 grant、重复决定 409；过期→expired、决定 410、重复 409；run 仍 waiting_approval（边界）。R09 `_sweep_expired_resumes` 取 `lease_generation`，`_fail_expired_resume` 和 `resume_run_in_background` 异常写回加 owner+generation 条件（0 row 回滚/不写事件）；测试旧 owner 异常不覆盖新租约、过期 watchdog 不能 fail 新 generation、过期 claim 单赢家新 generation，3 passed。R10 V156：`run_delivery_attempts.operation_id` 可空 + 局部唯一索引，`record_run_delivery` 同 op 同 digest 重放同记录 201，同 op 改 summary 409，新 op 下一 attempt；team 自动 op `team-fix-loop:{run id}`；真实 Compose V155→V156 迁移/API 重建后，run `7373b976…` attempts 1-2→3-4、audit 20→22（读响应头后丢 body；首次 header 前 close 失败仅记录）。测试：R08 2 passed（10 deselected，11.90s）、R09 3 passed（12 deselected，11.60s）、R10 1 passed（2 deselected，13.17s）、七文件 37 passed（26.03s）；desktop typecheck 通过，vitest 70/477；证据 `build/desktop/qa/p12/r123/`（`verification-summary.json`、logs、probe JSON、DB snapshots、migration/API logs）。未执行/边界：R11–R12、release、§07 全矩阵；R08/R09 非桌面重启/双窗口；R10 非主机断网/并发，未重跑完整 fix-loop E2E。
- **第 12.3.1 与 12.4 轮（2026-12-15，本地组件及浏览器验证）**：R08 拒绝或过期后，等待端消失的 Harness 运行收尾为 failed，仍存活的等待端保留处理权。R11 联网重验身份、按租户与用户重新挂载恢复视图。R12 区分历史交付与当前目录，只读比对分支和已落盘文本摘要。PostgreSQL 定向 52 项、桌面 Vitest 487 项通过，Chromium 模拟 API 检查仅有 GET。详见 [§23](desktop/pegasus-optimization-acceptance.md#23-第-1231-与-124-轮)。原生 Release、真实主机断网与独立项目矩阵待验证。
- **第 12.5–12.6 轮（2026-12-15，本地）** 已核对 arm64 测试包与原生恢复入口，修复 R10 并发重试误报 409。后端 97 项、Chromium 12 项通过。未部署后端，独立项目完整中断矩阵尚未签收，详见桌面验收记录 §24–25。
- **第 12.7 轮（2026-12-15，本机部署）** 三个服务已更新，真实 R10 双请求仅新增一次交付与一条审计。原生双实例异常退出重开，第二轮按租户检查未增加模型、运行、步骤和交付记录。详见桌面验收记录 §26。
- **第 13 轮（单页静态包）** 第 10 轮计数器已完成两次独立打包、改动拒绝与包内 Chromium 复测。桌面测试包增加源码清单标识。一般项目编译和服务端发布未开放，见桌面验收记录 §27。
- **第 14 轮（本地 QA 专项）** 计数器首测生成修复与回归任务描述，预算耗尽或拒绝确认均停止。模拟确认的历史候选和包内页面分别 7/7，定向 pytest 73 项通过。未开启线上自动派发，详见桌面验收记录 §28。

## 桌面端全功能巡检与修复（2026-12-14）

方法：本地 Compose core（27 个容器，edge `127.0.0.1:18000`，桌面默认 `18080` 用本机转发）加临时租户；Playwright 驱动本机 Chrome 遍历 59 个合法视图（1440/1280/900 宽）并做真实表单/按钮交互，同时通过 dsh 桌面控制在本机 Tauri 窗口（release 与 Vite debug）完成登录、对话和打开本地工作区。全程无 console error / pageerror。

- **工作区聊天 404 `Model profile not found`**：`ipx.desktop.chat.model` 跨租户留在 localStorage，切换租户或停用模型后 `ModelPicker` 因找不到选中项显示 Auto，但仍把失效 id 作为显式模型发送；`resolve_run_model` 因此 404。新增 `explicitModelProfileId()`，仅当自动路由关闭且所选 Profile 仍存在并启用才发送 id；`useChatPanelCore` 在模型目录加载后清掉失效选择并回到自动路由。`chat-panel-utils.test.ts` 补 5 例。修复后真实 Tauri 窗口对话成功（run `355b36a3`）。
- **工作流创建/发布 422**：`WorkflowsPage` 向 `/v1/workflows/{id}/versions` 发送 `{ definition }`，后端 `publish_workflow` 接收的是定义对象本身，报 `workflow must contain 1..100 nodes`；create 与 publish 均改为直接发送 `definition`。失败/调度失败（`FAILED`/`DISPATCH_FAILED`）运行不再显示绿色“运行良好”，改为提示检查执行器连接。
- **Harness 创建 422**：native Harness 不允许非空 `config`；表单对 native 发送 `{}`，外部 Harness 缺 `config` 时前端先提示。
- **工作区/编辑器**：上次目录已不存在时 `restore()` 静默清除 root 与原始路径红错；新增 Monaco 全选/撤销/重做按钮（`runFileCommand`），并捕获 `⌘A`/`⌘Z`/`⇧⌘Z` 规避 WKWebView 原生菜单抢事件；新增光标监听立即回放当前位置。
- **其他 UI**：登录页品牌马 logo、密码显示切换、租户校验；任务中心把 `waiting_approval` 拆成“待审批”筛选（原“运行中”吞掉 queued/waiting_approval）、补测试；`task` slug 无 id 时回落任务列表而非 404 页；Skills 页头操作在 ≤1100px 可换行（900 宽不溢出）；管理页 `aw-nav` 与下方 Tabs 留间距；账户页说明指向实际可用的账户菜单编辑入口。
- 验证：`desktop npm run typecheck`、`npm run test`（62 files / **431 passed**）通过；`cargo test --offline` 194 passed；`npm run tauri build` 重建 `Pegasus.app` / dmg 通过。真实原生窗口验证登录、59 视图渲染、知识库检索、工作区打开（文件树/31 变更）、项目/任务/组织/模板/模型供应商与 Profile/Harness/自动化/Skill/记忆/OAuth/工作流创建、记忆删除、工作流发布；`/api/agent/chat/stream` 直连与原生聊天均成功。
- 环境限制：本地未启动 Temporal，工作流运行调度返回 503（界面正确显示调度失败）；未启动 Elasticsearch，`test_tenant.py` 的 storage propagation 检查不可用；IM 手机配对与外部 A2A 服务未做完整联调。

## 安全、部署与执行内核加固（2026-12-14）

依据：[修复清单](engineering/remediation-backlog.md)、[execute_agent_run 拆分方案](engineering/agent-run-split-plan.md)。

- **迁移与租户隔离**：V152 为 `context_snapshots`、`context_snapshot_items`、`agent_skill_bindings` 启用并 FORCE RLS，补 V100/V102 缺失的 ipx_app 授权；跨租户快照清理收进 SECURITY DEFINER 函数；`agent_skill_bindings` 的 UPDATE 补租户条件；`REQUIRED_SCHEMA_VERSION=152`。
- **密钥与内部认证**：`internal_auth` 改文件优先；生产叠加层给 mcp-server、device-gateway、feishu-worker、approval-worker、agent-worker、autonomy-worker、collaboration-dispatch 挂 HMAC 文件密钥，connector-worker 挂 SK，并置空全部明文默认值；8 个 worker 入口加 `validate_startup(required=...)`；browser runtime 未配置令牌即 403；内部恢复端点改为 HMAC 签名绑定 run_id 与 tenant，静态令牌不再接受。
- **部署**：新增独立 `IPX_DB_APP_PASSWORD`（18 处 DSN、identity、init 脚本，生产用 `:?` 强制）；生产叠加层除 edge 外不再发布主机端口；生产关闭 `/docs` 与 `/openapi.json`；device-gateway 镜像补 `psycopg[pool]`。
- **稳定性**：`database.connect()` 接入 psycopg_pool（每 DSN 一池、归还清 `app.tenant_id` 与 ROLE、`SELECT 1` 探活、connect_timeout）；async 处理器里的同步阻塞分两组卸载（纯同步改 `def`、混合段用线程池整体包裹），限流中间件与租约看门狗移出事件循环。
- **客户端与门禁**：web 接入 `@ipx/ui-contract` 传输（30 秒默认超时、单一并发 401 刷新、SSE），25 个同步耗时方法放宽到 10 分钟；web 加 vitest 并进 CI；desktop vitest（425 例）与 `cargo test`（194 例）进 CI；新增 `scripts/doc_facts.py --check`；conftest 的重复 fixture 防护改用公开 API，并拒绝 DROP 名字不含 test 的库。
- **执行内核**：`execute_agent_run` 与外部 Harness 桥整体搬进 `services/agent_runtime/run/`（`agent.py` 5630 → 约 2567 行），`agent.py` 保留同名门面；拆分方案 PR 0–PR 13 全部完成：安全网 `tests/test_agent_run_safety.py`（10 个用例，含行为指纹）、失败处理收敛到 `failures.fail_run()`、租约/事件/步骤引用外提（`lease.py`、`events.py`、`refs.py`）、沙箱/策略/工具可见性链外提（`setup.py`）、零计划直答外提（`direct_answer.py`）、运行落库/worktree 预留/用户消息/恢复审计外提（`persist.py`）、记忆/能力快照/上下文 bundle/账单外提（`bundle.py`）、工具处理器与委派外提（`tool_handlers.py`、`delegation_bridge.py`）、步骤执行器与恢复回放外提（`executor.py`）、多轮规划循环外提（`plan_loop.py`）、答案合成外提（`synthesis.py`）、收尾外提（`finalize.py`）、审批决策端点搬入 `services/approval_workflow/decision.py`。
- **真实验证**：Compose core 用新镜像重建后启动，edge 健康检查 200；库已到 V152，三张表 `relrowsecurity/relforcerowsecurity=t`、`internal_request_nonces` 按设计为 f；ipx_app 对四张表的授权齐全；内部恢复端点未签名 403、签名后 404（签名已通过）。`scripts/e2e_smoke.py --load 30 --concurrency 5` 通过：连接器→摄取→Qdrant→检索→LLM 回答带引用，30 次查询 0 错误，p95 1.5s。
- **测试基线**：去掉 `no_proxy` 里的 `[::1]` 后全量 pytest **2350 passed / 8 skipped / 0 failed**；此前记录的 6 failed / 43 errors 全是 httpx 0.28.1 解析该值失败导致的环境问题（详见 `docs/quality/known-test-failures.md`）。
- **响应模型**：全量 JSON 响应已具名。前两批为 costs、runs、projects、tasks、harnesses、knowledge、skills、mcp、context、auth、devices、memory_governance、workflow、task_control、artifacts、traces、capabilities、agent、knowledge_graph、memory_knowledge 二十个 router 共 255 个端点补 `response_model`；本批为 data_sources、learning、collaboration、autonomy、plugins、plugin_marketplace、layout_gallery、a2a、a2a_identity、a2a_trust、guidance、team、workspace、oauth、feishu、memory、model_providers、delegation、evaluation、phone、templates、tool_contracts、code_review、inbox、push、intelligence 等 27 个 router 及 main 的 185 个端点补齐。OpenAPI 到 733 个 schema、503 个 operation 中 500 个有具名响应（其余 3 个为非 JSON：`/`、`/metrics`、`/data-sources`），TS 类型已重新生成。
- **P2 收尾**：`packages → services` 反向引用清零并新增分层检查（`scripts/check_import_layers.py` + CI）；前端超大文件全部拆分（desktop ChatPanel/WorkspacePage/style/herdr、web PhoneConsole）；k8s 清单补齐为 13 文件/35 对象并接入 `make k8s-validate` + CI 的 k8s-validate job；镜像全部固定 tag、browser-runtime 安装脚本改固定 URL + SHA-256；运行时播种收敛为 V153 的 `ipx_seed_agent_platform` 单一事实源（`REQUIRED_SCHEMA_VERSION=153`）；补齐 auth/feishu/traces/templates/push/circuit_breaker/versioning 测试与 `run_id_override` 安全网用例。P2-10 的 37 个残留 worktree 已清理（38 个合并的 `ipx/*` 分支已删，保留 5 个 e2e 未合并分支）；根目录 `.env` 第三方明文密钥仍需人工轮换（本轮未改）。

## 统一任务控制面与图表 Skill 产品化（2026-12-02）

规格：[ipx-task-control-plane](specs/ipx-task-control-plane/spec.md)。

- 新增 `/api/task-control`：preview、list、get、events、pause、resume、cancel、input、wait。`task_id` 直接复用 `execution_runs.id`，事件游标复用 `run_events.sequence`；桌面、手机与 CLI 不再各自维护任务状态。
- 能力按真实运行时返回：当前 Harness 没有暂停能力，pause 一律 409 `unsupported_action`；resume 仅 `waiting_approval`（租约原子抢占，重复调用返回 `already_resuming`）；cancel 幂等；input 仅回答 `waiting_input` 追问。
- `V084__task_control_and_schedule_history.sql`：`agent_runs/execution_runs` 增加 `schedule_id`，定时触发按计划可查独立历史；`REQUIRED_SCHEMA_VERSION = 84`（同时修正落后于 V083 的版本门禁）。
- 新增 `ipx task list/show/events/wait/cancel`（`cli/ipx.py`，标准库 HTTP，无新依赖）。
- Diagram Skill 增加 IPX 品牌 Profile（`skills/diagram-design/assets/ipx-brand.json`）；新增 `scripts/validate_diagram_html.py`，拒绝脚本、外链、事件属性与 `javascript:`；Artifact 发布支持可选 `run_id` 关联运行。
- 桌面：`RunDetailPage` 按能力矩阵渲染取消/恢复/回答追问，pause 只显示原因；`TasksPage` 增加运行任务树（父任务 + 按需展开子任务）。
- 验证：目标 pytest（task-control、autonomy、agent questions、artifacts、run events、schema、diagram）41 passed；`scripts/export_openapi.py --check` 通过；Desktop `typecheck` 与 `build` 通过。

## Web + Desktop UI/UX 重构第一轮（2026-11-30）

目标：消除模板化 "AI 味"，建立 Web 与 Desktop 共享的设计权威与 token，先统一外壳、核心页面与桌面视图。

- 设计权威：新增 `docs/design/` 九份规范（`DESIGN_PHILOSOPHY`、`DESIGN_SYSTEM`、`COLOR_TOKENS`、`TYPOGRAPHY`、`SPACING`、`COMPONENT_RULES`、`UX_PATTERNS`、`WEB_GUIDELINES`、`DESKTOP_GUIDELINES`）与 `UI_AUDIT.md`；视觉方向 Professional / Quiet / Precise。
- Tokens：`packages/design-tokens/tokens.css` 为唯一源，`scripts/sync_design_tokens.py` 同步到 `web/src/styles/tokens.css` 与 `desktop/src/tokens.css`，旧变量降级别名；导入顺序保证 token 先于页面样式。
- Web：`App.tsx` 导航重分为 工作/知识/自动化/管理 四组（21 入口不变），新增 390px 抽屉与 48px 移动顶栏；主区最大宽 1280；新增 `components/ui.tsx` 与 `styles/ui.css`、`styles/v1.css` 统一页头/面板/按钮/表单/chip/表格/空态/登录页；工作台改用 StatStrip，AI 对话移动端不再挤压。
- Desktop：品牌 mark、主按钮、登录背景、专业总览 hero、面板头全部去渐变/去 Glow/去静态阴影；导航激活态统一；命令面板 560px 全键盘；Inspector 移除管理区重复总览；工作台统计由 4 项收敛为 3 项，空态补主操作；运行记录与审批页全 0 时不再渲染统计卡。
- 验证：`scripts/ui_snapshot.mjs` 55 张截图（Web 21 视图 + 登录 + 1024/390；Desktop 登录 + 两模式全视图 + 1024 + 命令面板/折叠）；`scripts/ui_quality_checks.mjs` 86 项检查（H1 唯一、横向溢出、可见渐变、图标按钮标签、键盘焦点）**problems=0**；两端 `typecheck`/`build` 通过；`sync_design_tokens.py --check` 通过。
- 说明：已在本机 Tauri 原生窗口验证登录、任务中心、代码工作台文件树/编辑器/终端，以及 Git 变更列表、Diff、未跟踪文件检测与丢弃确认；暂存、提交、分支切换、重命名、删除改在临时 Git 仓库验证，真实仓库索引未改动；编辑器修改后「保存」可写盘，保存后按钮正确禁用。审查用账号 `ui-audit@ipx.local` 仅存在于本地开发库（无用户删除 API），保留用于重跑截图；临时 `/tmp` 产物已清理。
- 2026-11-30 复审 P0（Anthropic Frontend Design）：`扩展中心` 移除已隐藏的装饰 hero/轨道动画与卡片渐变、光晕、入场动画和箭头；`adminStats` 全 0 时不再渲染（Harness Center 生效）；协作运行统一 `normalizeStatus`，补齐 `WAITING_REVIEW`/`COMPLETED` 中文映射与 `task_completed` 文案；两端 `typecheck` 通过，浏览器复核无 console 错误。

## Plugin L1 声明式插件运行时（2026-11-30）

「多人协作画布 / Plugin 沙箱运行时」两个架构主题里，先落地风险更低、且是两者
共同地基的 **Plugin L1：声明式插件（permissions + hook 执行器）**。hook 先挂在
工具调用前后（tool_runtime 与 agent_runtime 两条链共用同一套声明语义）。

- `V054__plugin_runtime_declarations.sql`：`plugins` 表补 `permissions_json`、
  `hooks_json` 两个 JSONB 列；`REQUIRED_SCHEMA_VERSION = 54`；Java 迁移副本已同步。
- 新增 `packages/plugin_runtime`（纯逻辑，可单测）：
  - `manifest.py`：`PluginManifest`（key/name/version/permissions/hooks）与
    `HookSpec`（event + tool 匹配 + action + params + effect）。静态校验覆盖命名、
    semver、权限格式，以及权限绑定——`deny`/`require_approval` 需 `tool:execute`、
    `observe` 需 `tool:read`；`tool.post_invoke` 只允许 `observe`（执行已发生，
    事后「拒绝」只会被拿来假装有治理）；
  - `engine.py`：`PluginRuntime` 在 `tool.pre_invoke`/`tool.post_invoke` 求值，
    产出统一 `HookOutcome`（allowed / obligations / denials / observations），
    纯函数、不抛异常，把落地交给调用方。
- 新增 `services/plugin_runtime/repository.py`：`load_runtime()` 从 `plugins` 表
  加载启用插件；**fail-closed**——任一声明非法即抛错让 run 失败，不静默跳过它的
  deny hook（跳过等于放行本应拒绝的调用）。
- hook 接入两条执行链：
  - 受控执行链 `services/tool_runtime/runtime.py`：`GovernedToolRuntime.invoke()`
    在 policy 判定后、执行账本前跑 pre-hook，执行成功后跑 post-hook；
  - 生产编排链 `services/agent_runtime/execution.py`：`make_executor.execute()`
    在审批门后、transport 分派前跑 pre-hook；`deny` 抛 `plugin_denied`（不重试），
    `require_approval` 复用现有审批门（暂停 + 落审批单），`observe` 写 `audit_logs`。
  - `durable.py` 把 `plugin_denied` 与 `approval_required` 同视为「进程外调用前
    拦截」，释放幂等 claim 而非标记 UNCERTAIN；`orchestrator.py` 的
    `NON_RETRYABLE` 加入 `plugin_denied`。
- `routers/plugins.py` 注册/更新接收 permissions/hooks，落库前用 manifest 校验层
  把关（非法声明 400，不存进去等运行时炸）；agent run 端点对 `load_runtime` 的
  fail-closed 异常做友好处理（标记 run FAILED + 写 error 事件 + 明确 500）。
- 验证：全量 `pytest -q` → **713 passed, 2 skipped**（较上轮基线净增 17 个用例，
  无回归）；新增 `tests/unit/test_plugin_runtime.py`（manifest 校验 + 匹配语义 +
  受控链接入）与 `tests/test_plugin_executor.py`（生产链 deny 拦截、observe 审计、
  fail-closed 端到端）。

后续可选：Canvas「保存 + 多端可见」（复用 outbox→relay 事件链 + document_acl 租户
隔离）；Plugin L2（hook 从声明式规则扩展到受限代码 handler，配合 WASM/OCI 沙箱）。

## 外部 Harness 与桌面 Worktree/检查点（2026-11-30）

- `V053__harness_external_config.sql`：`harnesses.config_json`（JSONB，默认 `{}`）；
  `REQUIRED_SCHEMA_VERSION = 53`，Java 迁移副本已同步。
- Harness Center 新增实例配置：
  - API `config`（`command`、`protocol`、`timeout_seconds`、`env` 变量名白名单），
    创建与 PATCH 均校验；native 不接受运行配置；
  - Desktop 新建表单支持 JSON 配置，列表展示协议与命令。
- 新增 `services/agent_runtime/external.py`：
  - `ipx-jsonl`：stdin 一行运行请求，stdout 逐行
    `message/tool_call/tool_result/usage/final/error`；
  - ACP：`initialize → session/new → session/prompt`，处理 `session/update`，
    权限请求一律 cancelled；
  - 子进程只继承环境白名单、cwd 固定为 Agent 工作区、单行 2 MiB 上限、
    1–3600 秒总时限、stderr 最多保留 64 KiB。
- `execute_agent_run()`：外部 Harness 跳过 native planner；Run、步骤、assistant
  消息、模型用量与 `answer/done` 事件沿用现有执行索引；`read_only` 对外部
  Harness 直接 400，不提供虚假沙箱保证。
- 统一事件新增 `execution.harness.started`、`execution.message.created`、
  `execution.tool.started/succeeded/failed`、`execution.usage.reported`，
  `execution-run-event.v1` 契约枚举同步。
- Desktop Git 面板新增工作树与检查点：
  - `git_worktree_list/create/remove`；路径必须位于仓库父目录内；
  - `checkpoint_create/list/restore`，使用隐藏 ref `refs/ipx/checkpoints/*`；
    `read-tree --reset -u` 恢复已跟踪文件，未跟踪文件保留。
- 验证：全量后端 `pytest -q` **696 passed, 2 skipped**；
  `pytest tests/test_external_harness.py` 6 passed；相关 Harness/执行事件测试 18 passed；
  `cargo test` 22 passed；`npm run typecheck`、`npm run build` 通过；
  `python3 scripts/export_openapi.py --check` 通过。

## Agent → Harness 绑定 B03（2026-11-30）

- `V050__agent_runtime_binding.sql`：`agent_definitions` 增加
  `harness_id`、`model_profile_id`、`system_prompt`，复合外键保证租户隔离；
  `REQUIRED_SCHEMA_VERSION` 提升到 50；价格草案顺延为 V051。
- 新增 `PATCH /api/agents/{agent_id}`：配置变化才升版，响应返回版本与完整 config。
- 新增 `services/agent_runtime/harness.py`：Harness 适配器边界；当前只注册 native。
  新 Run 在写库前解析 Harness，未接入或已停用直接 400，不产生僵尸 Run。
- `agent_versions` 与 `agent_runs.definition_snapshot` 记录 Harness/Profile/提示词；
  首个执行事件 payload 增加 `harness_id` / `harness_kind`。
- 验证：`tests/test_agent_harness.py` 2 passed；全量 681 passed, 2 skipped。
- 记录：`docs/architecture/integration-pack/09-agent-harness-binding.md`。

## Harness Center B02 + D05（2026-11-30）

- 新增 `services/api/routers/harnesses.py`：
  - `GET/POST /api/model-providers`、`GET/POST /api/model-profiles`
  - `GET/POST /api/harnesses`、`PATCH /api/harnesses/{id}`
  - 凭证只接受环境变量引用；`base_url` 规范化；能力去重；跨租户 Profile 引用 404。
- Desktop 新增 `#/professional/harnesses`：
  - Harness 列表、启用/停用、能力与默认模型；
  - 新建 Harness、模型供应商、Model Profile 三张表单；
  - 智能提示按「无供应商 / 无 Harness / 未绑定模型」给出下一步。
- 边界：只登记配置，Harness Adapter 尚未执行任何外部框架；Agent 版本仍未绑定
  Harness/Profile。
- 验证：`pytest tests/test_harnesses.py -q` → 2 passed；全量 `pytest tests/` →
  **679 passed, 2 skipped**；`npm run typecheck`、`npm run build` 通过；
  1440px 静态截图检查 Harness Center 布局。
- 记录：`docs/architecture/integration-pack/08-harness-center.md`。

## Desktop 双工作区 D01–D03（2026-11-30）

- 新增 `desktop/src/router.ts`：`#/workspace/...` 与 `#/professional/...` hash 路由；
  `#/workspace/tasks/:id` 与 `#/professional/runs/:id` 指向同一个 `task-detail`。
- 新增 `desktop/src/modes.ts`：两种模式的侧栏分组与导航；侧栏改为运行时渲染，
  顶部增加 Workspace / Professional 切换。
- 模式切换使用 `paint(reuse)` 复用已渲染 panel：不销毁 Monaco、不终止终端；
  回到代码工作台时 `bootstrapWorkspace(reuse)` 跳过重绘。退出登录/401 停止事件轮询。
- 任务详情新增「执行事件」面板：按 `after` 游标轮询 `GET /api/runs/{id}/events`，
  展示 sequence、事件类型、工具/步骤/耗时与状态；终态自动停止，旧运行无事件时给出提示。
- 验证：`npm run typecheck`、`npm run build` 通过；两种模式的每个导航项做
  `routeHash → parseRoute` 往返冒烟；1200px 静态截图检查侧栏与模式切换无溢出；
  无头 Chrome 加载构建产物，登录页正常渲染。
- 记录：`docs/architecture/integration-pack/07-desktop-modes.md`。

## M1 统一执行底座（2026-11-30）

按整合包的 M1 落地执行核心的最底一层，**不改现有 API 的返回形状**：

- `V047`：`projects`、`model_providers`、`model_profiles`、`harnesses`、
  `harness_capabilities`、`agent_versions`、`execution_runs`。
- `V048`：`run_events`、`project_id` 回填列、`agent_runs.agent_version_id`、
  `model_usage.run_id/step_id/agent_execution_id`。
- `REQUIRED_SCHEMA_VERSION` 提升到 50（V049 权限模式为已有迁移，本次同步副本）；Java 迁移副本由 `scripts/sync_migrations.sh` 同步。
- 新增 `services/api/execution_events.py`：事件先写 `run_events` 再转发 SSE；
  `sequence` 由 `execution_runs.next_sequence` 原子分配；token 级 `delta` 不落库。
- 新增 `GET /api/runs`、`GET /api/runs/{id}`、`GET /api/runs/{id}/events`
  （`format=json|sse`，支持 `after` / `Last-Event-ID`）与项目 CRUD。
- Agent 路径的规划器/问答已把 `run_id` 透传到 `model_usage`；价格与成本表仍是草案。
- B04：`services/api/agent_versions.py` 按「定义 + 启用工具」计算有效配置，配置变化
  才写新版本；新 Run 写 `agent_version_id` 与 `definition_snapshot`，新增
  `GET /api/agents/{id}/versions`。
- 验证：全量 `pytest tests/ -q` → **677 passed, 2 skipped**；其中
  `tests/test_run_events.py` 5 passed、`tests/test_agent_versions.py` 2 passed、
  流式 Agent 13 passed；契约校验与 OpenAPI 快照通过。当前 85 张表 / 195 个路由声明。
- 详细交付记录与未完成项：`docs/architecture/integration-pack/06-m1-delivery.md`。

## M1x 增量：收件箱 / Team 看板 / 权限模式 / 模型服务（2026-11-30）

在 M1 执行底座上补齐四块可操作界面与契约，**不新增表、不替换现有 API 形状**：

- `Run.permission_mode`（`default|auto|read_only`）：创建与恢复 Run 时落到
  `agent_runs/execution_runs`，`execution.run.started` 事件回带；恢复旧 Run 沿用
  已存模式，不允许请求提权。`read_only` 在执行器内拒绝非 LOW 工具，同时把
  `allowed_tools/max_risk_level` 收紧为低风险；`auto` 仅 CRITICAL 仍需人工审批。
- `GET /api/inbox`：聚合待审批、等待确认（无 pending approval 的
  `waiting_approval` 运行）与近 7 天失败；计数总览与 `kinds` 过滤分离；普通成员
  只看自己，管理员看全租户。Desktop「需要你」页面支持批准/拒绝、查看运行，
  侧栏徽标每 30 秒刷新。
- Team Run 写入统一事件：`execution.team.started/task.started/task.succeeded/
  task.failed/succeeded|failed`，与单 Agent 共用 `run_events` 与 `/api/runs/{id}/events`；
  新增 `GET /api/team-runs/{id}/board`（四列 + 任务明细），Desktop「Agent Team」
  页面提供看板与按事件序列回放（1x/2x/4x，任务卡高亮）。
- `services/api/routers/model_providers.py`：补齐供应商 PATCH/DELETE、Profile
  POST/PATCH/DELETE；`auth_ref` 只接受大写环境变量名；Desktop「模型服务」页面
  支持供应商/Profile 全生命周期，非管理员只读。
- Desktop 任务详情改为 `fetch` 流式 SSE：游标 `after` 续读、去重、500ms→8s
  指数退避重连，连续 5 次失败自动降级 2s 轮询；页头显示实时/重连/轮询/结束状态。
- 原生窗口冒烟后修复运行记录行的键盘可达性：运行行改为原生 `<button>`，支持
  Tab 聚焦、Enter/Space 打开详情，并补充 `:focus-visible` 焦点样式与无障碍标签。
  已在原生 Tauri 窗口验证：聚焦运行行后 Enter 打开「原生窗口 SSE 时间线验收」
  详情，权限模式显示「自动执行」，事件时间线 6 条（run.started → run.succeeded）。
- 验证：新增 `tests/test_run_permission_mode.py`（3）、`test_inbox.py`（2）、
  `test_team_events.py`（2）、`test_model_providers.py`（2），全部通过；
  `python3 scripts/export_openapi.py` 更新快照（149 paths），
  `python3 scripts/validate_contracts.py` 通过；Desktop `npm run typecheck` 与
  `npm run build` 通过。
- 后置未做（明确不在本次范围）：OSC 7501 终端集成、多机执行目标选择、
  Computer Use。

## 架构整合包 v1：Workspace + Professional（2026-11-30）

按产品架构修订 v2.0 做了一次**只盘点、不重构**的工程对齐，结论落在
`docs/architecture/integration-pack/`：

- 事实基线：23 个业务 router / 173 个端点声明（OpenAPI 去重 132 paths / 171 ops）、
  39 个迁移 / 77 张表、Desktop 为 Tauri + 原生 TS（不是 React）。
- 关键缺口：没有 `projects`、`harnesses`、`agent_versions`、`run_events`、
  `pricing_versions`；`model_usage` 没有 `run_id`；`tool_executions` 与
  `agent_tool_executions` 双账本；现有 SSE 是进程内队列，无 sequence / Last-Event-ID。
- 三个决策：保持单库 public + RLS（不拆 Schema、不迁 Rust 后端）；用
  `execution_runs` 做统一 Run 索引；事件先落库再广播，Professional 只读事件表。
- 交付物：现状盘点、领域映射、数据与事件设计、Desktop 双模式路由、P0–P4 任务清单；
  `contracts/openapi/ipx-api-v1.json`、执行事件 JSON Schema、执行事件 Proto 草案；
  一份未纳入 Flyway 的 V051 价格草案。
- 验证：`python3 scripts/validate_contracts.py` 通过（11 JSON Schema / 2 Proto）；
  `pytest tests/test_contracts.py -q` → **7 passed**；三份 DDL 草案在测试库事务中
  执行后回滚，语法、外键与 RLS 语句通过，未污染 `ipx_test`。

## 桌面端补齐六个管理模块（2026-11-30）

「更多」不再是占位页：MCP 市场、Skills、工作流、本地设备、审批中心、运行监控
六个页面直接复用 Web 管理端的 `/api` 契约，入口集中在「更多」扩展中心，命令面板
也能直接跳转。侧栏保持单入口，避免把后台导航整排塞进桌面窗口。

- **MCP 市场**：端点注册（仅登记 / 立即发现）、探测、同步工具；工具目录搜索与
  启停筛选；按 Agent 绑定并设置「需要审批」，停用保留审批配置。
- **Skills**：列表 / 详情 / 搜索 / 状态筛选；新建与编辑（含 Agent、部门归属）、
  一键启停、删除、版本历史与回滚；匹配预览固定 `limit=10`；JSON 导入 / 导出；
  学习候选的生成、评测、发布与拒绝。保存时内容无变化不会升版，与后端
  `_same` 语义一致。
- **工作流**：JSON 定义创建并发布 v1、追加版本、发起运行；运行中每 1.5s 轮询，
  终态停止并回刷历史；节点表展示类型、尝试次数、输出与错误。
- **本地设备**：注册（能力至少一项）、配对令牌一次性展示与复制、改名、覆盖式
  授权、吊销 / 重新启用、最近 50 条下发明细与状态筛选；网关不可达单独提示。
- **审批中心**：默认「待我审批」，按后端守卫隐藏自审与指定给他人处理的请求；
  批准 / 拒绝携带原因，失败信息（409 快照失效、410 过期等）原样提示。
- **运行监控**：7/14/30/90 天用量、成功率、平均耗时与 Token 汇总；异常摘要合并
  数据源异常、工具失败与待审批；可导出 JSON 报告。
- 权限边界：六页全部走管理员接口，403 会在页头显示；数据只对当前租户生效，
  退出登录时清空缓存状态。
- 排版：六页统一为「扩展中心 · 智能管理」页头（渐变标题 + 租户徽标）、按当前数据
  生成一条可执行的智能提示、指标卡、分段筛选和卡片化列表；「更多」改为带轨道视觉的
  扩展中心 hero 与模块卡，避免管理页像后台表格堆叠。
- 验证：`npm run typecheck`、`npm run build` 通过；本地 API 上 11 个依赖路由
  未登录均返回 401（非 404）。未使用管理员账号做真实数据联调。

## 逐 token 答案流式（2026-11-30）

上一轮的流式只到"进度级"（规划 → 每步 → 答案整段）。这一轮把答案本身也逐字送出去。

- 模型网关新增流式通道：`OpenAIChatClient.stream()` 按 SSE 读取 OpenAI 兼容端点的
  `choices[0].delta.content`；`FallbackChatClient.stream()` 在某个供应商**还没吐出
  任何内容**时改用下一个，一旦已经吐过就抛出——中途换供应商会让用户看到两段答案
  叠在一起。阻塞的 `complete()` 原样保留，规划器等调用方不受影响。
- `services/model_gateway/answer.py` 新增 `stream_answer()`：与 `generate_answer()`
  返回同样的结构，额外接受 `on_delta` 回调，逐段把文字推出去。模型没配好、没命中
  资料、或者供应商在开头就失败时，都退回摘录答案。
- **MCP 路径同样支持流式**。Compose 部署里 Agent 的知识检索是走 MCP 服务器的
  （`IPX_MCP_SERVER_URL`），不走进程内实现，所以只改内置路径是不够的：
  - MCP 服务器的 `knowledge_search` 改成 `async`，用 `stream_answer` 生成答案，每
    写出一段就发一条进度通知。
  - 通知必须**挂在请求 id 上**（`related_request_id`），否则它会落到会话的独立通知
    流上；而 MCP 服务器跑在 `stateless_http=True` 模式，请求结束会话就没了，通知
    会写进一个没人读的流里把整个调用挂住。
  - 客户端 `call_ipx_tool` 改成异步，从**这次请求自己的事件流**里读进度通知；调用
    时带上 `_meta.progressToken`，服务端只有看到令牌才会发通知，老客户端行为不变。
- 前端：`web/src/api.ts` 的 `streamAgent()` 处理 `delta` 事件；工作区把收到的文字
  攒起来每 40ms 刷一次（逐 token 重绘会变成渲染风暴），最终答案到达时用完整文本
  替换。
- 验证：`pytest tests/test_agent_stream.py -q` → **13 passed**（新增模型网关流式
  解析、供应商切换、兜底、以及走真实 MCP 服务器的进度通知端到端用例）；
  全量 `pytest tests/ -q` → **670 passed, 2 skipped**。
- 真实栈端到端（nginx → api → mcp-server → 模型网关）：一次带引用的年假问答收到
  **78 条 token 级 delta**，答案与引用正确。
- **桌面端尚未接上流式**：桌面前端由另一条并行的开发线在改（原生 TS 实现），它
  目前只调用 REST 接口。接流式只需要在它的 API 客户端里加一个
  `fetch` + `ReadableStream` 的读取器，按 `delta` 事件渲染即可，接口契约见
  `docs/api/overview.md`。

## 流式对话与多会话（2026-11-30）

- 新增 `services/api/routers/agent_stream.py`：`POST /api/knowledge-bases/{kb_id}/agent/stream`
  以 SSE 边跑边推，事件序列 `run → plan → step_started → step_finished → answer → done`，
  失败时是 `error`。现有阻塞接口 `POST /api/knowledge-bases/{kb_id}/agent` 原样保留。
- `execute_agent_run` 增加可选的 `on_event` 回调，`execute_plan` 增加可选的事件出口；
  两者都是可选参数，**阻塞调用方的行为没有变化**（`tests/test_agent_stream.py` 有一项
  专门盯这个）。
- 连接由流式端点自己开、自己关：客户端中途断开不会让 Agent 写进已关闭的连接。
  事件写入队列后主动让出一次控制权，否则下一步阻塞式工具调用会把已产生的事件一起
  堵到整轮结束——那正是这个端点要消除的行为。
- 前端：`web/src/api.ts` 新增 `streamAgent()`，用 `fetch` + `ReadableStream` 消费 SSE
  而不是 `EventSource`（后者只能 GET，也带不了 Authorization 头，而本端点两者都需要）。
- 工作区（`web/src/components/Workbench.tsx`）改为多段对话标签页：每段各自记住知识库
  与执行者，可新建 / 切换 / 关闭 / 重开历史会话；运行中的步骤实时显示状态与耗时。
  右侧新增「会话」面板，列出 `GET /api/agent/conversations`（这个接口此前已存在但
  没有界面在用）。
- 共享工作区新增 `ipx:new-conversation` 事件；桌面端绑定 `⌘N`。
- 验证：`pytest tests/test_agent_stream.py -q` → **7 passed**。

### 顺带修掉两个会让流式失效的问题

1. **`@app.middleware("http")` 会缓冲响应体。** Starlette 的 `BaseHTTPMiddleware`
   把下游响应读进内存再转发，SSE 于是被攒到请求结束才一次性发出——流式接口等于
   白做。已把限流与计量改写成纯 ASGI 中间件
   （`RateLimitAndMetricsMiddleware`），只包住 `send`、不碰响应体；限流、429、
   `X-RateLimit-Remaining` 与 `/metrics` 的行为保持不变。
   注意：是否缓冲与 Starlette 版本有关（本机 1.0.0 不缓冲，容器里 1.10.0 缓冲），
   所以回归测试直接盯中间件栈，而不是盯观察到的行为。
2. **nginx 边缘默认缓冲代理响应。** 已为流式端点加了一个 location，与既有的
   `/device/ws` 一致：`proxy_buffering off` + 长读超时；应用侧的
   `X-Accel-Buffering: no` 作为第二道保险。

- 端到端验证（真实 Compose 栈、真实模型调用）：`run` 在 +0.03s 到达客户端，
  `plan` 在规划器返回后到达，`step_finished` 与 `answer` 在检索与生成结束后到达，
  容器内直连与经 nginx 边缘两条路径都逐帧到达。
- `web` 与 `desktop` 的 `npm run typecheck` 与 `npm run build` 均通过；
  全量 `pytest tests/ -q` → **664 passed, 2 skipped**。
- 未做逐 token 的答案流式：答案由模型网关一次性返回，要做 token 级流式需要改
  `services/model_gateway/client.py` 与检索链路。

## 设备通道：注册接口与断连清理（2026-11-30）

- 新增 `services/api/routers/devices.py`：注册（同时授权能力并返回派生令牌）、列表
  （带 `online` 与网关健康状态）、改名/改状态、覆盖式授权、软吊销、重新配对六个
  端点，全部要求租户管理员并写审计；`capabilities` 只接受本租户 `transport='device'`
  的已定义工具，未知工具整单 400，不留半成品设备行。
- 修掉网关的一处会话泄漏：`device_socket` 原先只把接收循环包在 `try/finally` 里，
  客户端握完手立刻断开（取消落在注册之后、进入循环之前）时 `registry.unregister`
  永远不会执行，该设备会一直"在线"，后续调用全部投递到已关闭的 socket。现在清理
  从 `registry.register` 起就受保护，共享在线表在取消路径上走 `asyncio.shield` 清除。
- 验证：`pytest tests/test_devices_api.py tests/test_device_gateway.py
  tests/test_device_gateway_db.py tests/test_device_presence.py -q` → **57 passed**
  （连跑三轮无抖动）。
- 前端新增「本地设备」页（`web/src/components/AdminWorkspace.tsx` 的 `devices` 模块）：
  勾选授权能力的注册表单、注册后就地展示 `device_id` + 令牌并可复制、逐台改名 /
  改授权 / 取令牌 / 吊销与重新启用，列表显示在线状态与「网关不可达」提示；
  API 客户端与类型在 `web/src/api.ts`、`web/src/types.ts`。
- 前端验证：`npm run typecheck`、`npm run build` 通过（产物输出到
  `services/api/static`，API 直接托管）。
- 新增设备调用明细：`GET /api/devices/{id}/requests`（管理员、先校验设备属本租户，
  支持 `status` 过滤与 `limit` ≤ 200，耗时由 `created_at`/`completed_at` 计算），
  面板里「调用明细」就地展开该设备最近 50 条下发审计，可切换状态筛选。
- 验证：`pytest tests/test_devices_api.py ...` → **60 passed**（新增 3 个用例覆盖
  倒序与参数解码、状态过滤与 limit、跨租户 404 与无管理员 403）。

## 前端工作台改版（2026-11-29 ~ 2026-11-30）

原 `docs/frontend-workspace.md` 已并入本节。

### 视觉设计

设计依据：用户提供的 `frontend-design` Skill。页面以企业文档和可核对的来源为视觉主题，
现采用用户指定的 Gadget Store 五色变量（`#2563EB`、`#3B82F6`、`#60A5FA`、`#F3F4F6`、
`#111827`），苹方/Avenir Next 负责正文，等宽字体只用于数据标识。知识库首页的主要视觉
元素展示真实最近入库文档及索引状态，取代纯装饰图形。统计改为连续信息带，卡片降低阴影
和圆角，管理界面按模块呈现。窄屏、键盘焦点和减少动态效果的系统偏好均有对应样式。

### 知识库与管理页（2026-11-29）

- 知识库首页增加引导区、统计卡片和最近文档入口；知识库支持名称与描述筛选。
- 知识库详情支持多文件上传、拖放上传、文档名称和状态筛选、手动刷新、失败文档重新索引
  以及删除确认。
- 问答区增加示例问题、复制回答和新对话。来源引用仍由现有 Agent 接口返回。
- 企业管理页接入已存在的 Skill API：创建、编辑、启停、版本查看和回滚、匹配预览、
  JSON 导入导出。
- 适配窄屏设备的首页和知识库详情布局。

按 `web-design-guidelines` 进一步整理：知识库卡片改用原生按钮；增加跳过导航、表单自动
填写与标签、动态提示、可见焦点及移动端模块导航滚动；压缩管理页空状态的多余高度。已在
390px 视口检查页面没有横向溢出，并重新构建、部署。

### 数据源、权限、审批与引用闭环（2026-11-29）

- 索引管理页已有六类连接器（文件系统、S3、WebDAV、PostgreSQL、GitHub、飞书知识库）的
  创建、同步、后台运行、暂停、删除及逐源同步记录。此轮核对现有实现，未重复创建第二套入口。
- 知识库文档列表新增管理员"可见范围"编辑，可授权给部门、用户或角色。空列表表示继承
  连接器源权限；人工上传文档恢复租户默认可见。文档列表、元数据、原文下载与引用链接按
  ACL 复核；管理员可管理全部文档。
- 审批中心的操作队列只显示当前管理员可处理的待审批请求，完整审批历史仍保留在下方。
- 回答中的引用可点击。后端在点击时核验租户、ACL、当前文档版本和 chunk，再签发 15 分钟
  原文链接；PDF 引用带页码锚点。
- 验证：`npm run build` 通过；`tests/test_document_acl.py` 与 `tests/test_data_sources.py`
  共 16 项通过；本地 API ready 返回成功。

限制：PDF 查看器通常支持 `#page=`，但具体页跳转取决于浏览器；TXT/Markdown 打开原文
但没有片段级高亮。连接器源 ACL 的精细授权仍由源记录决定，清空文档显式 ACL 不会覆盖
源 ACL。上传逐个发送，文件很多时需要等待；后端负责文件类型和大小校验。最近文档需要
读取当前租户所有知识库，知识库数量很大时应改为后端聚合接口。Skill 管理依赖服务端
Skill 路由与当前用户的管理员权限。

### 个人资料（2026-11-30）

- `V039__user_profiles.sql` 在统一 `users` 表增加简介、头像对象键和更新时间；Java 与
  基础设施迁移文件保持一致。
- `PATCH /api/auth/me` 更新姓名与简介；`POST/DELETE /api/auth/me/avatar` 上传或移除头像。
  上传校验 2 MB 上限、解码 PNG/JPEG/WebP，并转成最大 512px 的 WebP 后存入私有 RustFS。
- Web 侧栏展示头像，资料弹窗支持姓名、简介、头像预览、更换与移除。
- TypeScript/Vite 构建和头像解码检查通过；`tests/test_user_profile.py` 与
  `tests/test_document_acl.py` 共 9 项通过。已重建本地 API 镜像，`/api/health/ready`
  返回 ready，PostgreSQL 中 V039 的四个用户资料字段均存在。

### 工作台与导航整理（2026-11-30）

- 左侧导航按工作空间、自动化、管理分组；窄屏时改成可横向滚动的导航条。
- 首页增加真实数据概览：知识库、数字员工、进行中的任务、管理员待审批数。统计卡片可直接
  进入相应模块。
- 增加知识库、数据源、工作流和审批快捷入口；普通成员不显示管理员专属入口。
- 最近任务扩展到 20 条，提供搜索和独立滚动区域；增加数据刷新按钮。点击任务仍会把原
  问题带入 AI 对话，由用户确认后再次执行。
- `npm run build` 通过，已重建并更新本地 `api` 容器。浏览器验证了首页数据、任务搜索及
  知识库快捷入口。

### 企业后台布局修订（2026-11-30）

- 首页移除与侧栏重复的快捷入口和装饰性英文标签，概览收紧为一行；任务输入、常用问题和
  最近运行记录进入首屏。
- 知识库页移除宣传横幅、重复创建按钮和租户 slug 展示，改成知识资产列表与最近文档并排。
  列表行按内容高度排列，支持原有搜索、创建与详情操作。
- 非管理员不显示创建知识库按钮；创建权限仍由后端执行校验。
- 本地 TypeScript/Vite 构建通过，API 镜像已重建；浏览器确认知识库行高约 72px、最近文档
  可见且知识库详情可正常打开。

### 管理页信息层级检查（2026-11-30）

- 检查了系统设置、工作流、数据源和 MCP 市场。移除这些独立页面中与左侧栏重复的模块标签；
  系统设置只保留组织、审计、OAuth、学习候选、自主策略和 Agent 委派等设置项。
- 数据源、MCP 端点、工作流改为先展示已有资源和运行记录。创建表单折叠在明确命名的入口中，
  展开后仍保留原配置与提交操作。
- 限制资源列表和运行详情的高度，记录多时在各自区域滚动；数据源 JSON 配置框可调整高度。
- `npm run build` 和 `git diff --check` 通过。本地 API 镜像更新未完成；Docker 重建在依赖
  下载阶段耗时较长。本次已启动 Vite 开发服务，但未在登录后的新页面完成浏览器复核。

### AI 对话、数字员工与 Agent 团队排版（2026-11-30）

- AI 对话页移除大幅宣传区，知识范围、执行者、任务输入进入首屏；常用任务示例放到输入区下方。
- 数字员工页改成可搜索、按工具授权筛选的目录。员工信息在宽屏呈横向行，窄屏恢复单列；
  状态文案按当前运行状态与工具配置显示。
- Agent 团队页突出已有团队选择、任务提交和最近运行。没有团队时显示明确的创建入口，隐藏
  不可提交的表单和重复按钮。
- TypeScript/Vite 构建与 `git diff --check` 通过。前端静态产物已复制到本地运行中的 API
  容器；在已登录浏览器中检查了三页的实际布局。

### 统一任务输入（2026-11-30）

- 工作台的"开始执行"现在进入 AI 对话后自动提交一次任务，不再要求在第二个输入框里重复点击；
  普通导航、员工派单和历史任务仍只打开或预填对话。
- 工作台与 AI 对话的输入组件只在外层显示焦点边框，避免 textarea 与容器叠出双框；保留
  键盘焦点可见性。
- `npm run build` 与 `git diff --check` 通过，静态产物已同步到本地 API 容器。未发起实际
  模型调用来验证自动提交结果。

## 全量回归与缺陷修复（2026-11-29）

对运行中的 Compose 做了一次完整回归，并修掉四个真实缺陷：

| 缺陷 | 影响 | 修复 |
|---|---|---|
| `QueryRequest` 只接受字符串 | Temporal 恢复/队列执行把 `agent_runs` 的 UUID 列直接传入，排队 Agent 运行必定失败 | 模型层统一把 UUID 转成字符串（`routers/models.py`） |
| 飞书审批结果回复抢跑 | 审批表态后、工具结果落库前就回复并标记已通知；`result_json` 默认 `{}`，真实结果永久丢失 | V029 让结果函数暴露 `execution_status`，仅 `completed`/`failed` 才投递 |
| 审批执行失败会卡死 | 工具报错后事务已中止，失败状态写不进去，执行永远停在 `running` | 异常分支先 `rollback()` 再写失败状态 |
| planner 自造 `knowledge_base_id` | 模型可能给出 `"default"` 等占位值，审批通过后才在活动中失败 | 内置 `knowledge_search` 的知识库由接口强制覆盖，不再 `setdefault` |

回归结果：`pytest` **367 passed, 2 skipped**；Go 两个模块、Maven 13 个用例、
契约、Compose config、前端构建通过；七语言 MCP 14/14；Identity、Agent
Temporal、DAG 三个 smoke 通过；真实 Compose E2E 10 次查询 / 3 并发 / 0 错误、
`answer.mode=llm`；Feishu → Agent → 两人审批 → 回复链路 **21/21** 通过。

另外发现一次环境漂移：identity 容器是旧镜像/旧环境（缺 `IPX_INTERNAL_HMAC_SECRET`、
旧 SecurityConfig），会让内部换票和飞书链路 401。已按当前代码重建 identity、
api 与各 Worker；排障时先确认容器镜像与代码同版本。

### 容量基线（1k 文档，真实 Compose）

`scripts/capacity_smoke.py`（`make capacity-smoke`）在 API 容器内跑完整链路：
filesystem Connector → 摄取 → Qdrant/ES → 纯检索 → 端到端问答。

第一轮（同步内联索引、ES 每篇 `refresh=wait_for`）只有 0.98 篇/秒，并暴露了
同步超时与刷新开销两个问题。改为 outbox 派发 + ES 自动刷新后复测：

| 指标 | 结果 |
|---|---|
| 同步 | 1000 篇 **3.96s**（只写文档与 outbox，不再等索引） |
| 摄取 | 1000 篇 / **155s**，**6.44 篇/秒**，0 失败；1000 chunks |
| 索引增量 | Qdrant +1000、Elasticsearch +1000（租户级精确计数） |
| 纯检索（30 次 / 5 并发） | p50 148ms、p95 693ms、p99 695ms，0 空结果 |
| 端到端问答（30 次 / 5 并发） | p50 0.97s、p95 1.38s、p99 2.87s，全部 200 |

结论与风险：

- 吞吐提升约 6.6 倍，主要来自去掉 ES 逐篇 `refresh=wait_for`（单次约 1.2s）；
  改为 ES 默认 1 秒自动刷新后，检索可见性最多延迟 1 秒，对异步摄取可接受。
- 剩余瓶颈是逐篇 embedding（bge-m3 / Ollama 约 100ms/篇，单进程串行）；
  批量 embedding 仍可再提升，但不是当前主要矛盾。
- 查询延迟主要由 LLM 决定（p50 0.97s），检索本身 p50 148ms，混合检索不是瓶颈。
- 容量脚本按租户精确统计并清理 Qdrant/ES 残留；长任务查询前会重新登录，
  避免 access token 过期被误判为接口故障。

### 批量同步改为 outbox 派发（2026-11-29）

容量测试暴露出同步接口是内联索引：1k 篇的 `/sync` 是一个约 17 分钟的 HTTP
请求，edge 的 120s 读超时会在百篇量级断开。现已改为事务性 outbox 派发：

- `IPX_CONNECTOR_INGEST=dispatch` 成为 Compose 默认；Sink 与文档行同一事务写入
  `outbox_events`，relay 投递 `document.uploaded.v1`，ingestion-worker 异步索引；
- 1 篇同步耗时从约 3s 降到 **10ms**；200 篇同步 **0.45s**、全部索引 35s
  （5.7 篇/秒，0 失败），outbox 待投递与死信均为 0；
- `inline` 保留给没有独立 Worker 的单进程开发，`off` 仍供测试使用；
- E2E 冒烟改为同步后轮询文档状态直到 `indexed`，覆盖新的异步路径。

### Context Engine 第一切片：时序事实（2026-11-29）

- V030 `facts`（append-only，valid/tx 双时间）与 `fact_evidence`（文档、页码、
  引文），RLS 与双份迁移同步。
- `packages/context_engine` 规则抽取：`负责/主管/分管` → `RESPONSIBLE_FOR`，
  `担任/出任/任` → `HOLDS_POSITION`；时间取同句日期，无日期回退文档时间。
- 取代按谓词语义：`RESPONSIBLE_FOR` 以对象为函数依赖（换负责人也关闭旧事实），
  `HOLDS_POSITION` 以主体为函数依赖；旧事实只写 `valid_to` / `tx_to`。
- API：`GET /api/context/facts?entity=&predicate=&as_of=`、
  `GET /api/context/entities`；事实可见 = 全部证据文档对当前用户可见。
- V031 `entity_aliases`：别名解析到同一实体；`POST /api/context/entities/{id}/aliases`
  登记别名，`POST /api/context/entities/{id}/merge` 合并实体（事实改指向、别名迁移、
  同一对象只保留最新负责人）。
- 检索注入：`IPX_CONTEXT_FACTS_RETRIEVAL=true` 时把问题实体的当前事实与被取代的
  历史事实一起交给模型（“此前：…，已被取代”），避免模型把新旧文档当成冲突；
  API 问答、MCP `knowledge_search`、Agent 内置检索共用同一入口。
- `IPX_CONTEXT_FACTS` 控制抽取，默认关闭，本地 `.env` 已开启。
- 实跑：张三（2025-01）→ 李四（2026-03）两份文档，当前只返回李四，
  `as_of=2025-06-01` 返回张三；问答给出“李四负责、此前张三已被取代”的时间线；
  别名“IPX”能命中“IPX 项目”；收紧新文档 ACL 后事实立即不可见。

验证：`pytest` **377 passed, 2 skipped**；`scripts/smoke_context_facts.py` 与
Agent Temporal 冒烟通过。修复了 MCP 镜像缺 `COPY packages` 的部署缺陷。

边界：只有规则抽取与手工别名，没有自动同义词挖掘/实体消歧、无 LLM 抽取；
合并后只对 `RESPONSIBLE_FOR` 做冲突收敛，职位类事实需人工核对；
重索引只清理仅由该文档支撑的旧事实。

### 规则抽取 golden 评测与 LLM 抽取决策（2026-11-29）

`evaluation/context_facts/golden.json`（`make context-eval`）覆盖基本负责关系、
职位有效期、换人、协助边界、否定、泛化噪声、ISO 日期与两个已知缺口：

| 指标 | 结果 |
|---|---|
| 必需用例 | **7/7 通过** |
| 精确率 | **1.0**（5/5） |
| 召回率 | **0.714**（5/7） |
| 禁止命中 | **0** |

评测发现并修复两个规则缺陷：`担任` 被贪婪主语吞掉“担”；否定词检查看了匹配起点
而不是谓词位置。已知缺口是“李四接替张三，负责…”与“张三于 2025 年加入公司，负责…”，
需要共指/事件理解，规则版标记为 required=false。

决策：**暂不引入 LLM 抽取**。规则版在当前集合上零误报，足以作为默认；LLM 抽取
会提高召回，但引入成本与幻觉，需在真实语料召回率低于 0.6 或业务明确要求处理指代时
再开启，并复用同一 golden 集作为发布门禁。评测已纳入 `pytest`（必需用例 + 禁止项
+ 精确率），后续规则改动必须先过 `make context-eval`。

## 架构收口（2026-11-29）

按架构评审的 P0–P2 建议完成第一批：

- **P0 文档校正**：`overview.md` 更新到 V028；重写 `agent-runtime.md`，
  删除 SQLite 测试适配与“只有确定性规划器”等过期描述。
- **P1 Document Intelligence 接入**：`IPX_DOCUMENT_IR=off|auto|native`；
  PDF 走 `analyze_pdf`，文本走 `analyze_text`；V028 保存 `documents.ir_json`、
  `document_chunks.chunk_kind/parent_chunk_index`；parent 不写向量，
  child 写 Qdrant/ES；检索回填 `parent_text`。
- **P1 ACL 统一**：V028 `document_acl`；Connector 同步双写该表；人工上传可
  通过 `GET/PUT /api/documents/{id}/acl` 设置；检索优先读显式 ACL，
  无记录时回退旧的 `data_source_records.acl_json`。
- **P2 连接器异步**：`IPX_CONNECTOR_SYNC_MODE=inline|async`；`?mode=async`
  提交 Temporal 并返回 202。
- **P2 事件平面**：新增 `IPX_OUTBOX_TRANSPORT=split`，文档/连接器事件走
  Kafka，飞书/审批留在 RabbitMQ；默认仍为 Rabbit。
- **P2 可观测性**：新增 outbox 死信、Feishu 死信、连接器同步耗时/失败指标，
  并补 Prometheus 告警。

本轮新增/更新用例：`test_document_intelligence`、`test_ingestion_pipeline`、
`test_document_acl`、`test_data_sources`、`test_eventbus`。
全量验证：**362 passed, 2 skipped**；契约、Compose config、`compileall`、
`git diff --check` 通过。

真实 Compose 冒烟：`scripts/e2e_smoke.py` 打通
`edge → API → filesystem Connector → 摄取 → Qdrant → 查询/引用/ACL`。
最新一轮在 `IPX_DOCUMENT_IR=native`、bge-m3（1024 维）、Elasticsearch 词法、
DeepSeek 真实回答下通过：同步 1 篇 3.4s，`answer.mode=llm` 且引用 1 条；
10 次查询 / 3 并发 / 0 错误，p50≈0.89s、p95≈1.58s；`--fault-qdrant` 停
Qdrant 后仍由 Elasticsearch 词法返回引用，恢复后健康。过程中修掉两个缺陷：
ES 词法按列表位置而非 `chunk_index` 建索引（IR 子块从 1 开始时命中被丢弃）、
Compose 给 `IPX_LITELLM_BASE_URL` 设默认值导致聊天误走不存在的 LiteLLM。
详见 [E2E 冒烟](engineering/e2e-smoke.md)。

## Connector Hub Phase 1（2026-11-29）

按「吸收算法与设计、原生实现」的策略，完成企业数据接入第一批：

- 源码研究：Onyx（MIT，`ee/` 除外）、Airbyte Python CDK（MIT）、
  Meltano/Singer SDK（Apache-2.0）、rclone（MIT），并记录 Nango（Elastic 2.0）
  与 Debezium（Apache-2.0）的边界，见
  [研究报告](research/connector-projects-study.md)。
- 新增原生 Connector Hub SDK（`packages/connector_hub`）：Connector/Sink/State
  协议、增量同步引擎、检查点、删除检测、ACL、注册表，以及本地目录、S3
  （RustFS/MinIO）、GitHub 仓库、飞书 Wiki、WebDAV 与 PostgreSQL 查询连接器。
- 新增 V026：`data_sources`、`data_source_sync_runs`、`data_source_records`
  （RLS + 迁移双份同步），并接入 `services/connector_hub` 与
  `DatabaseSink`（文本/PDF → documents → 可选内联索引）。
- 新增 V027：`oauth_connections`。OAuth 2.0/PKCE 授权、state HMAC 签名、
  token Fernet 加密与自动刷新；GitHub 连接器可直接使用
  `oauth_connection_id` 而不是长期 Token。
- 飞书 Wiki 支持可选协作者权限同步（user/group 映射，未映射时 fail closed）。
- 新增管理 API：`/api/data-sources` 的 CRUD、立即同步、Temporal 异步同步、
  运行历史、已同步对象列表（管理员、租户隔离、审计），以及管理页
  `/data-sources`（含 OAuth 入口）；`/api/oauth/connections` 与公开回调
  `/api/oauth/callback`。
- 新增 Temporal 工作流/Worker（`ipx-connector-sync`）与
  `scripts/schedule_connector_sync.py --cron` 周期调度。
- 新增文档级 ACL：数据源 `acl_json` 在检索结果进入 LLM 前过滤（user / 角色 /
  部门），覆盖知识库问答、MCP 工具与内置检索。
- 新增 Kafka 变更事件 `ipx.connector.document.changed.v1` 与消费示例
  `scripts/connector_event_consumer.py`。
- 新增可选 Debezium `cdc` Compose profile（默认不注册 connector）。
- 设计文档：[Connector Hub](architecture/connector-hub.md)。

本轮验证：`pytest -q tests/test_connector_hub.py tests/test_data_sources.py
tests/test_document_acl.py tests/test_oauth.py tests/test_connector_event_consumer.py`
→ **35 passed**。已知边界：Debezium 仅提供可选 profile 与说明，未自动注册
connector；飞书权限同步需要在应用中开通 Drive 协作者读取权限；数据库连接器
为轮询而非日志 CDC。

## 开源技术吸收：Document Intelligence Phase 1（2026-11-29）

集成策略从「部署开源项目」调整为「吸收算法与设计并原生实现」，见
[吸收策略](architecture/open-source-absorption.md)。第一批交付：

- 完成 MinerU 源码研究（commit `097de7f`）：分级 effort、原生文本表格优先、
  规范化、阅读顺序、标题层级与许可证边界，见
  [研究报告](research/mineru-source-study.md)。MinerU 实际是 Apache-2.0 +
  附加条款，不是 AGPL，已修正旧文档。
- 新增 IPX 原生 Document Intelligence（`packages/document_intelligence`）：
  `IPXDocumentIR`、pypdf 文本层、标题/段落/页眉页脚、XY-cut 阅读顺序、
  文本层表格、规范文本与 Markdown、结构感知父子块、可选 Tesseract OCR、
  PDF 检查脚本 `scripts/document_ir.py`。
- 设计文档：[Document Intelligence](architecture/document-intelligence.md)，
  包含 Phase 2 接入既有摄取链路、V026 IR/父子块持久化与回滚方案。

本轮验证：`pytest -q tests/test_document_intelligence.py` → **11 passed**。
尚未接入生产摄取链路，默认行为不变。

## WP13 开源集成（2026-11-29）

九项集成全部采用「代码接入层 + 可选 Compose profile」，默认关闭；身份仍由
Java Identity 唯一签发，数据库仍只有 PostgreSQL。逐项说明见
[集成文档总览](integrations/README.md)。

| 集成 | 落地内容 | 主开关 | profile |
|---|---|---|---|
| Kafka | `services/eventbus`、outbox/摄取 Worker 双传输、V025 之前的迁移无改动 | `IPX_KAFKA_BROKERS` | `events` |
| MinerU / Docling | `services/api/parsers`，外部 HTTP 解析，失败回退原生 | `IPX_PARSER_MINERU_URL` / `IPX_PARSER_DOCLING_URL` | `parsing` |
| LiteLLM | `provider_chain()` + `FallbackChatClient`，主备模型 | `IPX_LLM_PROVIDER=litellm` | `models` |
| OpenTelemetry | 检索/LLM/MCP span、消息 `traceparent` 续接、metrics 管道 | `IPX_OTEL_ENABLED` | `observability` |
| RAGFlow | 启动期按租户幂等登记 MCP server + 检索工具 | `IPX_RAGFLOW_ENABLED` | 远端 |
| n8n | `WebhookPublisher`，outbox 事件推送 | `IPX_OUTBOX_TRANSPORT=webhook` | `automation` |
| Haystack | `scripts/retrieval_benchmark.py` 离线 A/B（不引入运行时依赖） | 脚本参数 | 无 |
| 知识图谱 | V025 三表 + 实体抽取 + 一跳邻居扩展 | `IPX_GRAPH_ENABLED` / `IPX_GRAPH_RETRIEVAL_ENABLED` | 无 |

本轮验证：

| 检查 | 结果 |
|---|---|
| `pytest -q` | **310 passed, 2 skipped**（跳过项为需要真实 Kafka broker 的往返用例与既有可选用例） |
| `python3 scripts/validate_contracts.py` | 通过（3 Schema、23 个控制器操作、protobuf） |
| `go test ./...`（gateway、feishu-connector） | 通过 |
| `mvn -B -q test`（identity-java） | 通过 |
| `docker compose ... config --quiet` | 通过 |
| `git diff --check` | 通过 |

边界：Kafka、MinerU、Docling、LiteLLM、RAGFlow、n8n 只完成代码与编排接入，
未在本机实际拉取镜像或联调（缺镜像/凭据）；知识图谱只做一跳共享实体扩展，
不做实体消歧与多跳推理。

## 文档版本对比（2026-11-29）

「这份文档有什么变化」从「无法判断」变成真实能力。版本本来就存在（同名文件重新
上传即新增一行 `documents`，旧版本的 chunk 按 `document_id` 保留），缺的只是读取与
比较。

- `services/api/document_diff.py`：以 chunk 为单元的差异内核（纯函数）。句级 diff
  更细，但无法把一句变化映射回可点击的引用；chunk 自带页码与索引。比较前先剔除
  页眉/水印：跨片段重复出现的短行按「两版合并后的出现次数」判定，保证两侧用同一
  组噪声，不会因 chunk 数量不同而出现伪差异。
- `services/api/document_versions.py`：版本链、按版本取 chunk、缺省版本（缺
  `to_version` 取最新，缺 `from_version` 取前一版，即「最近一次改动」），以及
  `resolve_target`——没有 `document_id` 时按文件名定位，再退化为「知识库内唯一有
  多版本的文件」。
- `GET /api/documents/{id}/versions` 与
  `GET /api/documents/{id}/versions/{from}/diff/{to}`，走 `_require_document_read`
  的 ACL，跨租户一律 404。
- 内置工具 `compare_versions`（`transport=builtin`），随快照/审计同源返回
  `answer`、`citations`、`changes`。V041 为存量租户补工具定义并绑定默认知识助手，
  新租户由 `seed_agent_platform` 直接创建；两处 schema 与描述必须逐字一致。
- 规划器修正：`deterministic_plan` 原来在「没有任何词法匹配」时选第一个工具，绑定
  新工具后会按名称排序劫持所有普通问答。现在兜底优先选择声明了 `question/query`
  入参的工具；并且**没有必填参数的工具需要至少两个词面 token 才算匹配**（中文按字
  分词，"差旅报销"与"修订差异"共用一个"差"字不足以选中对比工具），这类工具也不再
  被当作"可派生"而提到计划首位。

本轮验证：

| 检查 | 结果 |
|---|---|
| `pytest -q` | **536 passed, 2 skipped** |
| `tests/test_document_versions.py` | 9 passed（差异内核、去水印、API、工具定位） |
| 两份 V041 迁移 | 内容一致 |

边界：只做 API 与 Agent 工具，文档详情页暂无版本对比入口；表格被拉平的问题需
`IPX_DOCUMENT_IR=on` 重建索引后才会改善，本次未改动摄取链路。

## IPX Team 协作 API：数据库 / Temporal 双引擎（2026-11-29）

协作（`/api/collaborations`）现在有两种执行引擎，HTTP 契约完全相同，由
`IPX_COLLABORATION_ENGINE` 选择（默认 `database`）：

- 请求体、任务图校验、能力匹配与响应装配收敛到
  `services/api/routers/collaboration_models.py` 一处，两条路由只共享、不复制；
- Temporal 版（`collaboration_temporal.py`）在 HTTP 层只启动工作流、发信号、查状态，
  从不写 `collaboration_runs`；列表读工作流 Activity 维护的读模型，多副本下没有第二写入者；
- 信号尾部固定为 `command_id, actor`：前者用于回查「被接受还是被拒绝」，后者进审计；
  业务拒绝仍是 400/404/409，非法任务图 422，尚未处理的命令返回 `accepted=true` 而不是报错；
- 响应结构对齐：两种模式都返回 `version`、`ready_tasks`、`terminal`，推进类接口都在
  `result` 里给出与领域对象一致的载荷；
- 审计唯一写入路径 `services/api/audit_log.py`：数据库模式在请求事务里写，Temporal 模式
  与快照在同一个 Activity 事务里写；事件 ID 由租户+资源+业务键确定性派生，
  Activity 重试不会产生重复行；
- Compose 新增 `collaboration-worker`（`services.team.worker`，队列 `ipx-collaboration`，
  profile `workflow`），api 服务补齐引擎与队列两个环境变量。

本轮验证：

| 检查 | 结果 |
|---|---|
| `pytest -q` | **527 passed, 2 skipped** |
| `pytest -q tests/test_collaboration_api.py tests/test_collaboration_temporal_api.py tests/test_collaboration_audit.py` | **20 passed** |
| 默认模式下 `services.team.client` 是否被 API 导入 | 否（Temporal SDK 不进默认 HTTP 进程） |
| `compose.yaml` 解析与 `collaboration-worker` 命令 | 通过 |

边界：Temporal 路径用替身客户端验证了 HTTP 语义与审计，未连接真实 Temporal Server
联调；`cancel` 仍只有工作流信号，没有对外端点。

## 当日核对（2026-11-29 · 本节为最新状态）

### 1. 身份：Java Identity 是唯一种子方

- Python `/api/auth/register|login` 改为薄代理：请求转给 identity，响应映射回
  `access_token` / `tenant_slug` / snake_case `user`；`services/api/security.py` 只剩验签。
- 自签 HS256（`issue_token`）、`hash_password`、`verify_password` 已从生产代码删除；
  注册时 Java 写租户、用户与 admin 角色，Python 只补 `agent_definitions` 默认数据。
- 新增 `POST /api/v1/internal/tokens`：服务方用 `IPX_INTERNAL_HMAC_SECRET` 对
  `timestamp.tenantId.userId` 签名换取短期用户票；飞书 worker 与审批 smoke 脚本改用此路径，
  不再持有任何签发密钥。契约 `contracts/openapi/identity-v1.yaml` 已同步（23 个操作）。
- 测试侧 `tests/conftest.py` 提供与 Java 同形的 `issue_token` 和 `register_account`，
  避免测试再造一套签发逻辑。

### 2. 数据：PostgreSQL 是唯一后端

- 删除 SQLite 运行分支：`sqlite3`、`PRAGMA`、`initialize()` 建表、`DB_PATH`、
  `INSERT OR IGNORE` 正则翻译全部移除；`IPX_DATABASE_URL` 未配置时直接报错启动。
- `initialize()` 改为校验 `flyway_schema_history` 版本 ≥ V028，schema 只由 Flyway 维护。
- 查询仍写 `?` 占位符，但只保留一个 `_to_pyformat` 适配函数；JSONB 参数改为按类型
  （`dict`/`list` → `Jsonb`）适配，uuid 列按文本加载，避免 `UUID` 对象流入 JSON 响应。
- 所有 `is_postgres()` 分支删除：飞书 scope/卡片查询统一走 SECURITY DEFINER 函数，
  reconcile/outbox-relay 不再接受 `postgres=` 参数。
- 测试改为真库：`IPX_TEST_DATABASE_URL`（默认 `postgresql://...:55432/ipx_test`），
  `conftest` 自动建库、执行 V001–V024、每个用例前 TRUNCATE；CI 增加 `postgres:17` service。
- `scripts/migrate_sqlite_to_postgres.py` 删除（已无 SQLite 数据源）。

### 3. 本轮验证

| 检查 | 结果 |
|---|---|
| `python3 -m pytest -q` | 269 passed（PostgreSQL，含 RLS 用例） |
| `python3 scripts/validate_contracts.py` | 通过，23 个控制器操作与契约一致 |
| `go test ./...`（gateway、feishu-connector） | 通过 |
| `mvn -B test`（identity-java） | 通过（新增内部 HMAC 校验单测） |

## 历史记录（2026-11-28 及以前）

以下章节按时间倒序保留各阶段实施记录；其中出现的"业务数据仍写 SQLite"
"PostgreSQL 未启用"等描述是**历史状态**，不再代表当前代码。

## 当日最终核对（2026-11-28）

本节记录**当前代码与实跑环境**的真实状态。以下章节按时间倒序保留了各阶段的实施记录；
其中出现的"业务数据仍写 SQLite""PostgreSQL 未启用"等描述是**历史状态**，不再代表当前代码。

### 1. 数据后端：PostgreSQL 已是唯一业务库

- `/api/health/ready` 实测返回 `{"status":"ready","backend":"postgresql"}`。
- Compose 中全部 Python 服务（`api`、`mcp-server`、`feishu-worker`、`ingestion-worker`、
  `outbox-relay`、`reconcile`、`approval-worker`、`agent-worker`、`workflow-worker`）
  的默认 DSN 都是 PostgreSQL；
  `IPX_DATABASE_URL` 一旦设置，SQLite 分支即被禁用，SQLite 只作为单元测试后端。
- Flyway 在本地 PostgreSQL 已迁移到 **V024**（API 启动硬性要求 V023 以上）。

### 2. 远端 MCP 工具 + 两人审批：端到端实测通过

链路：注册远端 MCP Server → 发现两个工具 → Agent 绑定 → 提问 → 两步计划 →
高风险工具暂停 → 另一管理员审批 → Worker 执行 → run 完成。

```text
1) plan: crm_customer_lookup(completed) -> crm_customer_report(waiting_approval)
2) decision: decision_accepted
3) run: completed
   answer: 客户 C-10086 等级 VIP，经营分析报告已生成
   execution: report completed {'level': 'VIP', 'customer_id': 'C-10086'}
```

关键点：第二步的 `level` **不是模型编的**，而是第一步 `crm_customer_lookup` 输出的
`structuredContent.level` 按字段名回填；模型幻觉出的 `level: "A"` 在计划阶段即被丢弃。

### 3. 本轮修复的缺陷

| 缺陷 | 影响 | 修复位置 |
|---|---|---|
| JSON Schema 只校验类型，不校验 `enum`/`pattern`/数值边界 | 非法参数直接发往远端，run 以远端错误失败 | `agent_runtime/remote_mcp.py` |
| 跨步骤取值只查 MCP 结果顶层 | `structuredContent` 里的字段永远取不到，依赖交接形同虚设 | `agent_runtime/orchestrator.py` |
| 占位符只认 `{{step.field}}`，且解析失败时保留原文 | `{step1.data.level}` 被当作字面量发给远端 | `orchestrator.py` |
| LLM 计划未经 schema 复核就执行 | 幻觉参数/缺失必填参数导致运行失败 | `agent_runtime/planner.py` |
| `make_executor(...)` 传入 `secret` 函数而非密钥 | 远端调用必抛 `AttributeError`，被幂等层掩盖为 UNCERTAIN | `api/routers/agent.py` |
| `RemoteMcpClient` 发送裸 token | bearer 模式服务端一律拒绝（`missing bearer token`） | `remote_mcp.py` |
| 审批活动把结果 JSON 直接当答案 | 用户看到原始 MCP 信封 | `approval_workflow/activities.py` |
| 飞书多轮测试未隔离数据库 | 测试读进程继承的旧 SQLite 而失败 | `tests/test_feishu_connector.py` |

### 4. 本轮验证

| 检查 | 结果 |
|---|---|
| `pytest -q` | **270 passed** |
| `validate_contracts.py` | 3 JSON Schema + OpenAPI + protobuf 通过 |
| `/api/health/ready` | `backend: postgresql` |
| 远端 MCP 审批闭环 | 通过（见上） |
| 七语言 MCP 一致性 | 本轮未重跑；既有记录 9/9（`make test-mcp-examples`） |
| Java Identity / Go Gateway | 本轮未重跑 |

### 5. 仍未完成（不要视为已交付）

1. **真实飞书应用联调**：卡片回调、群绑定与真实消息回复只有 stub 级验证，缺应用凭据与公网回调。
2. **文档解析面**：仅 TXT/Markdown/可提取文本 PDF；扫描件 OCR、Office、表格结构化未实现。
3. **Web 端**：已迁到 React + TypeScript 工程（`web/`），但功能面仍与旧页面等价；
   Workflow Studio 是 JSON 编辑器而非拖拽画布，审批与 MCP 工具管理仍只有 API。
4. **DAG 工作流**：只调度内置数据节点，不支持任意代码/MCP 工具；补偿是状态标记，不回滚外部副作用。
5. **生产验证证据**：缺压测、SLO、备份恢复演练；K8s 清单仅覆盖 namespace/secret/api/edge/jobs。

### 6. Web 工作区迁到 React + TypeScript（2026-11-29）

- 新增 `web/`：Vite 7 + React 19 + TypeScript，构建产物输出到 `services/api/static`，
  API 继续托管 `/` 与 `/static/*`，无新增部署单元。`make web` 构建，`make web-dev` 热更新。
- 组件拆分：`AuthPanel`（注册/登录）、`Workspace`（知识库列表/创建/筛选）、
  `KnowledgeBaseDetail`（上传/下载/删除/问答轨迹/引用）、`AdminWorkspace`（组织/审计/Workflow Studio）。
- 上传仍是三步直传：`presign` → 浏览器 `PUT` 到 RustFS → `complete`，校验 SHA-256 落在服务端。
- 视觉层重做为统一的 `web/src/app.css` 设计系统（深色侧栏 + 渐变品牌块、卡片阴影与悬停抬升、
  `focus-visible` 焦点环、文档状态徽章、对话气泡与引用卡、概览指标条、骨架与空状态、移动端断点）；
  旧 `services/api/static/styles.css` 单行样式已被 Vite 产物取代。

本次同时修掉三个"重新部署就会踩"的环境缺陷：

| 缺陷 | 症状 | 修复 |
|---|---|---|
| `api.Dockerfile` 未 `COPY packages` | 重建镜像后容器启动即 `ModuleNotFoundError: packages` | 补 `COPY packages ./packages` |
| `tests/conftest.py` 改写共享集群的 `ipx_app` 密码 | 跑一次 `pytest`，所有运行中的服务立刻 `password authentication failed` | 改用 `SET ROLE` 的 `runtime_connection()`，不再触碰角色密码 |
| PostgreSQL init 脚本不更新已存在角色的密码 | 改过 `POSTGRES_PASSWORD` 后 `ipx_app` 永久不匹配 | init 脚本追加幂等 `ALTER ROLE ... PASSWORD` |

验证：`pytest` 353 passed / 2 skipped（连上 PostgreSQL 测试库后，之前被跳过的集成用例已全部执行；
`test_connector_hub` 在全量首跑时偶发失败一次，复跑不复现，属既有测试隔离问题，待单独处理）；
`/api/health/ready` 200；
`/` 返回 Vite 产物；组织、审计、工作流、知识库、文档、工具、飞书映射等端点在 edge 上逐个探活 200；
工作流 DAG 实跑 `SUCCEEDED`（`sum = 17.0`）。

## 边缘代理与 DeepSeek 接入（2026-11-28）

- **nginx 边缘代理**（`deployments/nginx/nginx.conf`，Compose 服务 `edge`）：API 不再
  绑定宿主端口，只 `expose`，由 nginx 统一发布 `${IPX_API_PORT}`。上游 keepalive、
  `proxy_next_upstream` 故障转移、`X-IPX-Upstream` 响应头标注实际副本。
  实跑 3 副本各 10/10/10 均匀轮询；`make scale-api N=3` 一键扩容并 reload。
- **DeepSeek 接入**：`.env` 的 `DEEPSEEK_*` 凭据映射到 `IPX_CHAT_*`，模型
  `deepseek-flash`，`IPX_PLANNER_MODE=auto`。实测一次 Agent 运行：planner 300→201
  tokens（2.1s），answer 120→11 tokens，`model_usage` 分别记为 `planner` 与 `answer`。
- **MCP 服务补模型配置**：`knowledge_search` 由 MCP 服务执行，缺 `IPX_CHAT_*` 时
  回答会退回摘录；已补齐，复跑返回 LLM 答案「员工年假为每年十五天 [1]」。

## 五个交付缺口收口（2026-11-28）

1. **数据路径统一**：Python API 与全部 Worker 的 Compose DSN 已是 PostgreSQL，
   `IPX_DATABASE_URL` 一旦设置 SQLite 分支即禁用；SQLite 只作为测试后端。
   实测 `/api/health/ready` 返回 `backend: postgresql`。
2. **Outbox 投递器**（新增 `services/outbox_relay`，Flyway V023）：租约领取 →
   RabbitMQ publisher confirm → 回写 `published_at`；失败指数退避，超预算写
   `dead_lettered_at`。实测单条事件投递成功；双副本并发下 10 条事件恰好投递
   10 次、队列计数 11（含先前 1 条），无重复。
3. **检索主链路**：hybrid 检索已用 Qdrant 稠密召回 + BM25/ES 词法召回 + RRF 融合
   + rerank，Qdrant 集合 `ipx_chunks_1024` 实存 26 个向量点，链路已在主路径上。
4. **LLM 规划器**（新增 `services/model_gateway/planner.py`）：把绑定工具的
   Function Calling Schema 交给模型，输出结构化计划；步骤按注册工具白名单过滤，
   失败/不可解析时回退确定性规划器。`IPX_PLANNER_MODE=auto|llm|deterministic`。
5. **生产化**：`/api/model-usage` 租户级 Token 报表（`planner`/`answer` 均记账）；
   可选 OpenTelemetry（`IPX_OTEL_ENABLED`，未安装 SDK 时零开销降级）；
   Redis 共享熔断状态（实测跨进程可见）；网关补齐 6 组 Go 测试；
   API 第二副本实跑并与第一副本共享 PostgreSQL 数据。

验证：`pytest` 225 passed；`go test ./...`（gateway）通过；Flyway 迁移至 V023。

## PDF 页码引用（本地实装）

- Flyway V021 为文档片段增加真实 PDF 页范围；摄取时用原文件逐页提取，并且只在重解析文本与已存文本完全一致时写入页码。
- PDF 按页切分，避免单个检索片段跨页；API、Web 引用和飞书来源显示页码。现有飞书政策 PDF 已重建为 23 个片段，23 个均有页码，跨页片段为 0；Qdrant 中的对应向量点为 23 个。
- 扫描件 OCR、表格结构化解析以及无页码来源的推断仍未实现；不会虚构页码。

## 数据库统一（本地运行路径已切换）

- 业务服务的 Compose 默认 DSN 已统一为 PostgreSQL；Flyway V020 已应用，正式租户和飞书测试 PDF 已从 SQLite 导入，旧库与备份保留。
- PostgreSQL API 的登录、知识检索、Agent 执行及 RLS 双租户隔离已实测。飞书 Worker 已在新库下读取绑定会话；切换后的真人消息回复仍待验证。
- 详细迁移、检查和剩余限制见 [数据库统一实施记录](engineering/database-consolidation.md)。本页后续旧阶段描述是当时的历史状态。

## 2026-11-28 Web Workflow Studio 接入

- 管理员 Web 界面现可通过 Bearer API 创建工作流、发布不可变版本、启动 Temporal 执行、查看运行历史及节点输入输出状态。编辑器采用 JSON 定义与本地 JSON 检查；尚非拖拽式可视化节点编辑器。
- 新增租户隔离的工作流列表和运行历史 API。运行创建者可查看自己的运行，租户管理员可查看同租户运行。
- 验证：工作流相关测试 5/5、JavaScript 语法、Python 编译检查、契约验证通过。全量 pytest 遇到 sandbox 禁止 localhost socket bind：41 passed、84 skipped、4 个 socket 测试 setup errors、1 个依赖本地端口的测试失败；本轮 Docker daemon 同样不可访问，无法进行浏览器/容器视觉验收。
- 未解决的架构缺口：Python API 和 Temporal Workflow Worker 仍使用 SQLite；Java Identity/Flyway 使用 PostgreSQL。此次没有实现统一 PostgreSQL/RLS repository，也不代表生产验收完成。

## WP11.11 DAG Workflow Engine

- 已实现租户工作流创建、不可变版本发布、启动和运行查询 API；编译器验证节点、依赖、循环、重试/超时及条件来源。当前只注册安全内置数据节点，不运行任意用户代码或 MCP 工具。
- Temporal `ipx-dag-workflows` 队列负责并行层调度和 Activity 重试；节点输出与状态写入 SQLite，成功结果可在 Activity 重投时复用。失败节点完成重试后，按逆序调用已成功节点声明的补偿动作。
- PostgreSQL Flyway V016 已实际执行；本地 PostgreSQL 到版本 016。Compose `workflow-worker` 启动正常。
- 实测 DAG：CRM=10 和 ERP=7 并行，SUM=17，条件分支写出 `approved`；API 查询状态为 `SUCCEEDED`。测试脚本：`scripts/smoke_workflow_dag.py`。
- 验证：Python 130/130，Maven、OpenAPI/Event/Proto 契约、Compose 配置检查通过。失败+逆序补偿由本地 Activity 单测验证。
- 边界：节点/定义/Run 运行时存储仍走 SQLite，V016 PostgreSQL 表已迁移但尚未作为 Python Repository 使用；补偿目前是受限的 `mark_compensated` 数据节点状态动作，不回滚外部系统副作用。并行分支同时失败时只报告首个错误，其他已成功分支会按定义补偿。

本页后半部分保留各阶段当时的验收记录；最新实测结果见下节，早期的“Docker 不可用”记录已被本次容器验证取代。

## WP11.10 状态（阶段记录）

Temporal `ipx-agent-runs` 队列、独立 Agent Worker、单轮 Planner 检查点、工具调用幂等记录和飞书回复去重已接入当前 Python 执行路径。Flyway V015 已在本地 PostgreSQL 17 实际迁移；Python 业务执行仍写 SQLite。Worker 停机期间提交的任务在重启后完成，完整 Python 测试 126/126 通过；七语言 MCP 一致性测试各 14/14 通过。远端写操作的业务幂等、执行中崩溃的人工核对、PostgreSQL 业务路径统一、DAG/Saga 尚未完成。详见 [WP11.10 实测记录](wp11-10-agent-recovery.md)。

## WP11.4 / WP11.5 / WP11.6 集成验证记录

本轮把 IPX 从「固定三个内置工具的 Agent 平台」推进为「可扩展的跨语言企业工具生态」。

### 1. 安全加固：内部 MCP 签名绑定身份链（已修复）

- **修复前的缺陷**：内部 MCP 的 HMAC 规范串只覆盖 `timestamp|nonce|method|path|body`，
  租户与用户身份以**未签名**请求头传输，而服务端直接信任它们写入认证主体并做租户作用域。
  后果是持有共享密钥的一方可以声明任意租户，`knowledge_search` 的租户隔离失效。
  已用仓库真实代码复现（改写 `X-IPX-Tenant-ID` 后签名原样通过）。
- **修复**：签名规范串升级为 `ipx-mcp-context-v1`，覆盖
  `tenant_id / user_id / agent_id / approval_id / timestamp / nonce / method / path / body`。
  服务端只接受新版本，并新增 `_assert_signed_agent`——工具参数里的 `agent_id`
  必须等于签名里的 Agent，堵住「参数冒充 Agent」的旁路。
- **回归证据**：正常调用通过；签名后篡改租户头 → `-32001`；缺签名版本头 → `-32001`；
  缺少版本头 → `-32001`。详见 [WP11.6 实施记录](wp11-6-remote-mcp-access.md)。

### 2. 七语言 MCP 参考工程（全部 9/9 通过）

`examples/mcp/` 下新增 Python / TypeScript / Go / Rust / Java / C / C++ 七个参考工程，
共同实现 [IPX MCP Tool Protocol v1](../examples/mcp/spec/mcp-tool-protocol-v1.md)：
JSON-RPC 2.0 over Streamable HTTP + `ipx-mcp-context-v1` 签名 + 同一个 `crm_customer_lookup` 工具。
协议规范含统一错误码（`-32001` ~ `-32005` 为 IPX 扩展）。

```text
python       PASS 9/9      go            PASS 9/9      c   PASS 9/9
typescript   PASS 9/9      rust          PASS 9/9      cpp PASS 9/9
java         PASS 9/9
```

一致性测试 `scripts/test_mcp_consistency.py`（`make test-mcp-examples`）对每种语言
跑同一组 9 项断言，其中两项是安全断言：签名后篡改租户头、缺少签名版本头，均必须返回 `-32001`。
详见 [WP11.5 实施记录](wp11-5-multilanguage-mcp-sdk.md)。

### 3. 企业工具注册中心与 MCP Gateway

- **Flyway V013**：新增 `mcp_servers` / `tool_definitions` / `agent_tool_bindings` /
  `tool_executions` / `tool_approvals`，全部开启 RLS 租户隔离。
- **Flyway V014**：为 `mcp_servers` 增加健康状态、熔断截止时间、协议版本、发现工具等字段。
- **Java Tool Registry API**：`POST /api/v1/tools` 动态注册工具（Schema 校验、Endpoint 白名单校验、
  版本管理）、`PUT /api/v1/agents/{agentId}/tools/{toolId}` 绑定、`GET /api/v1/mcp-endpoints` 端点健康查询。
- **Python MCP Gateway**：注册 → 探活（`initialize` + `tools/list`）→ 同步工具 →
  熔断管理（连续失败 3 次熔断 60 秒）→ 参数按 Schema 校验 → 代理调用 → 审计记录**实际工具版本**。
- **动态工具选择**：按 Agent 绑定动态生成 Function Calling Schema，
  提供可注入的 planner 接口与确定性选择器（词法打分），远程工具调用已接入 Agent 运行链路。
- 详见 [WP11.4 实施记录](wp11-4-tool-registry.md)。

### 4. 实跑发现并修复：RLS 之前根本没生效

V013/V014 已在**真实 PostgreSQL 16** 上执行验证（本地实例，不依赖 Docker）。
实跑暴露了两个只有真跑才会出现的问题：

- **应用连的是超级用户，RLS 被整体绕过。** 官方 postgres 镜像把 `POSTGRES_USER`
  创建为超级用户，而超级用户绕过行级安全。而本项目把 RLS 当作租户隔离的**唯一**保证。
  实测：超级用户下租户 A 与 B 各自都能看到全部工具；改用普通角色后隔离才生效，
  跨租户 INSERT 被正确拒绝。已新增 `deployments/postgres/init/01-create-app-role.sh`
  创建 `NOSUPERUSER` 的 `ipx_app` 角色，Identity 服务改用该角色连接。
- **读方法缺少事务边界，RLS 会过滤掉全部行。** `TenantContext.set()` 用的是
  事务局部的 `set_config(..., true)`，设置与查询不在同一事务时策略取不到租户值。
  此前被超级用户完全掩盖。已为 `ToolRegistryService` 的读方法补
  `@Transactional(readOnly=true)`。

详见 [WP11.4 实施记录](wp11-4-tool-registry.md)。

### 5. 本轮实测

| 检查 | 结果 |
|---|---|
| `pytest -q` | **30/30 通过**（含 Gateway 端到端：真实启动参考 MCP Server） |
| `make test-mcp-examples` | **7/7 语言通过**，每种 9 项断言 |
| `mvn -o test`（identity-java） | **8/8 通过**（3 既有 + 5 新增 `EndpointValidatorTest`） |
| `python3 scripts/validate_contracts.py` | 通过 |
| **PostgreSQL 16 实跑 V001–V005、V013、V014** | **全部成功**，RLS 与复合外键验证通过 |
| RLS 跨租户隔离（普通角色） | 读隔离正确，跨租户写入被拒 |
| `cargo build --release`（Rust 参考工程） | 通过 |
| `go build`（Go 参考工程） | 通过 |
| `cc` / `c++ -std=c++20`（C / C++ 参考工程） | 通过 |
| `docker compose config --quiet` | 通过 |

**本轮未验证**：Docker daemon 仍不可达，因此 Compose 全栈未实启，
`01-create-app-role.sh` 只在本地 PostgreSQL 验证过；端点探活为按需触发，
尚未接入 60 秒周期调度；OpenTelemetry 分布式追踪未接入；熔断状态在多副本部署下
需 Redis 或数据库锁统一。

### 6. 仍然存在的最大集成缺口

Java/PostgreSQL 身份与工具注册中心，与 Python/SQLite 业务运行时仍是两条数据路径。
本轮新增的 MCP Gateway、工具版本与健康状态同时存在于两侧，
**生产部署前必须合并**，否则两侧注册的工具集合会不一致。

## 历史集成验证（2026-11-28 早于 WP11.4）

- 本地 Compose `core` + `workflow` 已启动；Flyway 在真实 PostgreSQL 中迁移成功，Java Identity、Python API、Temporal、审批 Worker、MCP Server、RabbitMQ、RustFS、Go Feishu Connector 均达到启动状态。
- Java Identity 修复 refresh session 写入 `Instant` 时 PostgreSQL JDBC 无法推断类型的错误，改用 `Timestamp`；Maven 测试通过。HTTP 双租户实测完成注册、登录、知识库创建，租户 A 越权登记租户 B 文档返回 404。复测脚本：`scripts/smoke_identity_postgres.py`。
- Temporal 审批链路完成 HIGH 风险 `knowledge_search` 的创建、等待、审批 Signal、参数快照执行及审计；等待时重启审批 Worker 后仍能完成。复测脚本：`services/approval_workflow/smoke.py`。
- 修复 Feishu worker 在 RabbitMQ 上声明默认 exchange 导致循环崩溃的问题；Go Connector 单元测试通过。Python 全量测试 15/15，Compose 配置检查通过。
- MCP Server 同步改为保留历史工具与绑定；Schema 或描述变化时创建新版本并迁移绑定，远端移除的工具禁用。Python 全量测试现为 16/16。尚未用多语言远端 MCP Server 做端到端验收。
- **未解决的集成边界**：Java/PostgreSQL 身份库与 Python/SQLite 业务及飞书映射仍是两条数据路径；未用真实飞书应用完成卡片发送和回调；外部写操作 MCP 的多语言端到端执行、工具版本发布/回滚策略尚未验收。不能将当前状态称为整个 IPX 项目完成。

## 阶段交付快照（早期，已被顶部的当日核对取代）

项目已从空目录建立为 Git 管理的 Monorepo，并实现第一条可运行的知识问答闭环原型。

| 模块 | 状态 | 已完成内容 |
|---|---|---|
| Phase 0 工程基础 | 已完成基础版 | Git、目录约定、配置样例、Python 项目配置、Makefile、Docker Compose |
| Phase 1 身份基础 | MVP 版 | 企业租户注册、登录、密码哈希、签名访问令牌、租户数据范围 |
| Phase 1 组织与权限 | 基础版 | 租户管理员角色、组织记录与管理员审计日志 |
| Phase 2 知识管理 | MVP 版 | 知识库管理、文档管理及版本记录 |
| Phase 3 文档处理 | 初版 | UTF-8 TXT/Markdown 与可提取文本的 PDF 上传、解析、分块 |
| Phase 4 检索 | 初版 | BM25 + 字符相似度本地检索，返回引用及分项评分 |
| Phase 5 RAG | 原型 | 检索片段拼接式回答；尚未接入 LLM、向量库或重排器 |
| Web 工作区 | MVP 版 | 中文注册/登录、知识库管理、上传文档、问答与引用展示 |
| Engineering Baseline | 初版 | 服务边界、协议、数据隔离原则与发布门禁 |
| WP02 Identity | 基础联调完成 | SQL 基线、RLS、Go 网关、Java Identity；真实 PostgreSQL 中双租户 HTTP 隔离实测通过 |
| WP03 Identity | 基础联调完成 | Spring Security、租户注册/登录、BCrypt、HS256 JWT、refresh rotation、重放撤销、logout、me；PostgreSQL 注册/登录/隔离 HTTP 实测通过 |
| WP04 Organization | 第一轮 | 多租户组织、部门层级/递归树、部门成员角色与审计接口；管理能力继续完善中 |
| WP05 Knowledge | 第一轮 | Java 知识库/成员 ACL/文档元数据登记与 outbox；真实 PostgreSQL 验证待执行 |
| WP06 Object Storage | 第一轮 | RustFS S3 适配、预签名上传/下载、文档对象校验与清理；容器联调待执行 |
| WP07 Hybrid Retrieval | 未落地到当前代码 | 当前仓库检索仍为本地 BM25 + 字符重合；Qdrant/Elasticsearch、Java HMAC Retrieval 调用未发现实现 |
| WP08 Agent Runtime | 第一轮 | 持久化同步 Agent Run/会话/步骤、只读工具白名单、MCP JSON-RPC 搜索入口；LLM/LangGraph/异步恢复待实现 |
| WP09 MCP Tool Platform | 第一轮可运行骨架 | 官方 Python MCP SDK Streamable HTTP 服务、HMAC 身份边界、工具绑定/审批/审计 API 与外部 MCP 目录同步；SQLite 开发存储，Java/PostgreSQL 正式管理面待接入 |
| WP10 Feishu Connector | 第一轮 | Go webhook、Python worker、Java 绑定管理接口和 Flyway V005；Java 绑定库尚未接入 worker，真实飞书联调待完成 |
| WP11 Temporal/人工审批 | 本地闭环已实测 | 官方 Python SDK 的等待/Signal Workflow、独立 Worker、审批 Activity；Compose 中的 MCP 高风险工具创建审批，Signal 后按快照执行，仍使用 Python/SQLite 身份数据 |
| WP11.2 风险门禁 | 本地闭环已实测 | HIGH/CRITICAL 执行前拦截、租户/用户/Agent/工具/参数审批快照、MCP 服务端拒绝、Temporal 执行；外部写工具和一次性 grant 尚未实测 |
| WP11.3 飞书审批卡片 | 本地链路 | 指定审批人、脱敏卡片、Go 验签回调、点击者映射与审批 API；Java/PostgreSQL 身份源及 Temporal 恢复执行未接通 |

### 2026-11-28 持续实现

- 新增受限工具注册表与可追踪的知识检索 Agent 调用链：计划、工具调用和引用会随响应返回。
- 新增 Agent 工具目录 API 与知识库 Agent API。
- 增加非 root 用户运行的 API Docker 镜像，并将 API 纳入 Compose，可持久化 SQLite 开发数据。
- Web 问答界面改为调用 Agent 接口，展示步骤轨迹、答案和文档引用。
- 检索排序升级为 BM25 与字符相似度融合，并返回分项评分。
- 增加租户管理员角色、组织查询/创建与管理员审计日志接口。
- 同名文档上传形成保留式版本，记录版本号、状态和 SHA-256 校验和。
- Engineering Baseline：新增服务职责图、身份 ER 模型、PostgreSQL RLS 迁移、Identity protobuf/OpenAPI 与文档上传事件契约。
- WP02：新增 Go Gateway HTTP 代理入口，包含 identity/knowledge 路由、health endpoint、请求体大小上限和上游错误处理。
- Go Gateway `go test ./...` 编译通过（当前无 Go 测试用例）。
- WP02 未完成：Java Spring Boot Identity Service、JWT/OAuth2、Repository、PostgreSQL 集成与跨租户安全测试。
- Agent 在早期提交中是确定性单工具策略；WP08 第一轮已增加 MCP JSON-RPC、持久化对话与单步运行检查点，但尚无 LLM 规划器、多步流程和跨请求恢复。

### WP01 工程基线补齐

- 新增 `scripts/doctor.sh`、`scripts/validate_contracts.py`、开发依赖清单和 `.env.example`。
- Compose 增加 `core` profile 与 Flyway migration runner。
- 增加 GitHub Actions：契约验证、Python 编译/pytest、Go 编译、Compose 配置校验。
- 添加 3 份文档事件 JSON Schema。契约检查覆盖 3 JSON Schema、OpenAPI 3.1 YAML、protobuf 语法头。
- 本机验证：契约验证通过、Python 编译通过、Go 编译通过、Compose config 通过、pytest 通过。
- 环境限制：Docker daemon 当前不可达，Flyway 实际连库迁移尚未验证；Java 当前是可构建的 Spring Boot/Flyway 启动骨架，尚无身份业务 API。
- 增加 C17 缓冲区核心、C++20 cosine similarity、Rust RRF 检索核及单元测试；Clang 与 Rust 测试已在本机运行通过。
- 新增 Maven/Spring Boot Identity 构建骨架并接入 Flyway classpath migration；CI 增加 Java、Rust、C/C++ 构建任务。
- 增加 protoc Go/Python gRPC 生成脚本；CI 安装 protoc 与 Go 插件后生成代码。
- Docker Compose 为 Qdrant、Elasticsearch、MinIO 增加健康检查。

### WP03 Identity 第一轮（当前提交）

- Java Identity Service 实现企业注册、按 tenant slug 登录、JWT Access Token、哈希存储 Refresh Token、轮换、重放后撤销 token family、登出、当前用户/角色/权限。
- 增加 V2 refresh session 与 login attempt Flyway migration，Spring Security stateless JWT filter chain，BCrypt cost 12。
- Go Gateway 保留 `/api/...` 原始路径并代理到 Identity/Knowledge 上游；Compose 增加 Java Identity、Gateway，并等待 Flyway/健康检查。
- Maven Security/JWT 单测 2/2 通过；Go 编译、Compose config 通过。
- 未完成/未验证：Java 用户 CRUD、动态 RBAC/ABAC、限流锁定、密钥轮换/JWKS、双租户 PostgreSQL E2E；Docker daemon 不可达，迁移未实跑。

### WP04 Organization 第一轮

- 新增组织查询/创建、部门创建、Recursive CTE 部门树、部门成员添加/移除及 owner/manager/member 角色。
- JWT permissions claim 映射为 Spring authorities，组织与部门写操作同事务记录审计。
- V3 migration 增加部门父级约束与树索引，并升级已有部门成员表。
- Maven 测试覆盖 JWT 权限声明映射；真实 PostgreSQL 双租户隔离测试仍待 Docker 环境验证。

### WP05 Knowledge 第一轮

- V4 migration 建立 knowledge base、成员 ACL、document、document version、ingestion job、outbox 表及 tenant RLS。
- Java API 支持知识库创建/受权列表/成员授权、文档对象元数据登记；版本、摄取任务与上传事件在同一事务落库。
- `objectKey` 要求以 tenant UUID 为前缀；尚未实现 MinIO 预签名上传、对象存在性/病毒校验、解析和索引消费者。
- Maven 3 个 Java 单测通过；真实 PostgreSQL migration/RLS 和双租户 HTTP 测试未执行。

### WP06 Object Storage：RustFS（当前工作区）

- 已将 Compose 对象存储服务从 MinIO 替换为官方 `rustfs/rustfs`，启用 S3 API/Console、健康检查及数据/日志 named volumes；API 容器等待 RustFS healthy。
- Python API 新增 boto3 S3 adapter，区分浏览器可访问 public endpoint 与容器 internal endpoint，配置 path-style SigV4 和 bucket CORS。
- Web 新增签名上传流程：服务端生成 tenant-scoped object key 和限时 PUT URL，浏览器直传；complete 接口核对对象长度、SHA-256 metadata 与服务端重算 checksum 后解析入库。增加限时下载链接。
- 文档行记录 object key；单文档和知识库删除都先清理对应对象。历史 SQLite 数据库通过启动时的列升级兼容。
- 上传仍由 API 同步解析并写 SQLite；杀毒扫描、RabbitMQ 消费者、Office/OCR 解析、Qdrant/Elasticsearch 索引仍未实现。跨数据库与对象存储删除不具备分布式事务保证，后续应加入删除 outbox/补偿任务。
- 验证：`pytest -q` 3/3 通过；Python API 编译/导入通过；`docker compose ... config --quiet` 与 `git diff --check` 通过。Docker daemon socket 当前拒绝连接，因此尚无 RustFS 容器实启、S3 上传/下载实测或 UI 端到端验证。

### WP08 Agent Runtime：第一轮（当前工作区）

- SQLite 新增 agent conversations、runs、run steps、messages 持久化表；升级路径为既有数据库增加消息顺序字段，保留用户/租户/知识库归属。
- Agent API 现持久化同步运行步骤、工具结果、状态、会话消息和引用；新增运行详情与对话查询 API，查询范围同时受 tenant/user 约束。Web 在知识库会话内续接 conversation id 并展示历史问答。
- Tool Registry 增加 JSON Schema 基础参数检查、allowlist 和 `requires_approval` 执行门控。当前实际注册的 `knowledge_search` 是只读工具。
- 新增受 Bearer Token 保护的 MCP Streamable HTTP JSON-RPC POST endpoint：initialize、ping、tools/list、tools/call；验证 MCP Origin，只执行当前租户知识库搜索。当前 endpoint 返回 JSON，不提供 SSE 或 GET 推送。
- 验证：新增 Agent/MCP 测试后 `pytest -q` 7/7 通过；契约、Python compile、Go build、Compose config 通过。Docker 服务未实启。
- 未完成：LangGraph 编排、LLM tool planner、跨请求运行恢复/后台队列、可操作审批 API、外部业务写入工具、长期语义记忆，以及 Java Identity 到独立 Retrieval API 的签名调用链。不能将此阶段描述为完整企业 Agent 平台。

### WP09 MCP Tool Platform：第一轮

- 新增独立 `services/mcp_server`，使用官方 Python MCP SDK 暴露 Streamable HTTP `/mcp`，工具包含 `knowledge_search`、`list_agent_tools`、`get_agent_run`；父 Starlette lifespan 管理 SDK session manager。
- 内部服务只接受带时间戳、nonce、tenant/user 和原始请求体 HMAC 签名的请求；nonce 写入 SQLite 防重放，校验 Host 与可配置 Origin 白名单。tenant/user 不从 MCP tool 参数获取。
- API 提供租户工具/Agent/远端 MCP Server 注册与绑定、JSON Schema 校验、工具调用审计和审批记录；要求审批的调用先创建待审批项，并要求不同管理员批准/拒绝。远端 MCP 工具发现使用 MCP initialize/tools/list，并限制 endpoint 主机及仅引用环境变量中的 token。
- Agent 可在配置 `IPX_MCP_SERVER_URL` 后通过 MCP HTTP 调用知识工具；未配置则保持本地工具路径。
- 当前控制面与 MCP 数据服务仍是同一 Python API/SQLite schema；此前报告中提及的 Java `ToolRegistryController`、PostgreSQL V8 migration 并未出现在本仓库，不能作为已交付内容。
- 验证：官方 MCP SDK 真实握手、初始化、工具列表和授权知识搜索测试；Origin 拒绝测试。更完整结果见本轮验证记录。

### WP10 Feishu Connector：第一轮

详细实施与集成边界见 [WP10 飞书集成实施记录](wp10-feishu-integration.md)。Java `FeishuBindingController` 和 PostgreSQL V005 已加入工程；worker 当前仍读 SQLite 映射，Java 绑定表及 PostgreSQL Inbox/Outbox 尚未接入事件处理链路。

- 新增 Go webhook 服务，处理 URL challenge、验证 token / SHA-256 签名、AES-256-CBC 解密、时间窗口、2 MiB 请求上限；事件通过 RabbitMQ 持久队列发布并等待 publisher confirm 后才返回成功。
- 新增 Python worker：按 Feishu `open_id` 映射 IPX 用户；私聊只使用用户默认知识库，群聊必须存在同租户的 `chat_id` 显式绑定；把用户/租户身份签发为本地访问令牌后调用 Agent API，并通过 Feishu 消息 API 回复文字答案和来源文件名。
- 消费端按事件 ID 记录处理状态和租约，重复事件幂等确认；可重试失败经延迟队列重投，超过次数进入 DLQ。API 增加 Feishu 用户映射及群聊绑定的管理接口。
- 不包含交互卡片审批、Feishu 用户自动身份联合/SCIM、群组同步、长任务消息更新，也没有外部 MCP Server 的完整凭证保险库。需要配置飞书应用并向飞书提供 HTTPS 回调地址才能做真实联调。
- 数据仍落在开发用共享 SQLite 卷，生产部署前必须先将身份映射、幂等表、工具目录与审计迁移到 PostgreSQL，并加密存储外部密钥。

### WP11 Temporal 工作流：本地审批闭环

- 新增官方 Temporal Python SDK `ApprovalWorkflow`、独立 Worker、开发用 CLI，以及 Compose Temporal Server、独立 PostgreSQL 和 UI（`workflow` profile）。Workflow 使用 `wait_condition` 等待 Signal，超时返回 `EXPIRED`，Signal 需匹配启动时固定的参数 SHA-256 摘要。现有工具审批 API 同时保存参数摘要，决策时拒绝被篡改的参数快照。
- `/api/mcp` 已在 Compose 的 Temporal 模式下启动审批工作流；决策 Signal 由 API 发送，独立 Activity 读取原参数快照、复核工具绑定并执行。已用真实 Temporal Server、API 和 Worker 完成一次 HIGH 风险知识检索审批。Java 审批 API 尚未接入该链路；飞书卡片仍走 Python/SQLite 身份数据。
- Flyway 已在真实 PostgreSQL 容器执行完成；业务数据仍未迁移到该库。重启恢复需单独验证。详见 [WP11 实施记录](wp11-temporal-approvals.md)。

### WP11.2 工具风险门禁：第一轮

详见 [WP11.2 风险与审批门禁](wp11-2-risk-approval-gate.md)。新增高风险工具强制审批、完整操作快照摘要和 MCP 服务端拒绝逻辑。审批后经 Temporal 恢复高风险 MCP 调用仍未实现，不应视为端到端闭环。

### WP11.3 飞书审批卡片：本地链路

详见 [WP11.3 实施状态](wp11-3-feishu-approval-cards.md)。Go Connector 与 Python worker 已处理卡片发送和回调，指定审批人及参数快照由 Python API 验证。Java/PostgreSQL 与 Python/SQLite 双路径仍是重大集成缺口。
- 验证：Go webhook 签名/解密/challenge 单测，Python MCP/Feishu API 与身份范围测试，Compose 静态解析。容器实启及真实 Feishu/RabbitMQ/PostgreSQL 联调受当前 Docker daemon 不可用和缺少应用凭据影响。

## 当时的技术边界（早期）

- API 与首版业务模块使用 Python/FastAPI；当前数据适配器是 SQLite，方便零依赖本地启动。
- Compose 已定义 PostgreSQL、Redis、Qdrant、Elasticsearch（可选 profile）、RustFS、RabbitMQ；Python API 当前接入 RustFS，但主要业务元数据仍使用 SQLite。
- BM25 + 字符重合仍是词项检索，不是向量语义检索；Compose 容器仍未接入应用数据路径。
- “问答”是可解释的检索摘录，不调用大模型。前端明确显示来源片段，避免将原型误认为已具备生成式推理能力。
- 当前登录令牌为自实现 HMAC 签名令牌，适合本地 MVP，不是 OAuth2/OIDC 企业认证实现。

## 当时的下一阶段建议（大部分已完成，见顶部）

1. 把现有 API、Agent、MCP、Feishu 身份映射和幂等记录迁移到 PostgreSQL，并将 Java Identity/JWT 作为唯一身份签发方。
2. 运行 Compose 全栈，实测 Flyway、RustFS、RabbitMQ、MCP 握手、跨租户拒绝及 Feishu webhook -> worker -> Agent -> 回复。
3. 配置真实 Feishu 应用和 HTTPS 回调，补充审批交互卡片及事件订阅验收。
4. 将文档摄取改为可恢复 RabbitMQ 任务并增加病毒扫描、Office/OCR 解析与失败重试。
5. 接入 Embedding + Qdrant 与 Elasticsearch，实现真正混合检索；当前检索不是向量检索。
6. 接入可配置模型网关、LangGraph/持久工作流、完整外部 MCP sandbox 与生产级密钥管理。

## 如何运行

见 [本地开发指南](development/local-setup.md)。本轮的运行检查、不能验证的依赖以及交付边界已记录在本页与本地开发指南中；当前交付状态以源码和配置为准。

---

## 2026-11-30 · IPX 产品信息架构第二轮（Web / Desktop）

规格：[IPX 产品信息架构实施规格](specs/ipx-product-ia/spec.md)、[任务清单](specs/ipx-product-ia/tasks.md)。
设计依据：[IPX 产品设计系统](design/IPX-PRODUCT-DESIGN-SYSTEM.md) 附录 C。

### 已实施

- Web 导航从 4 组 21 视图重组为七组 34 项：Workspace、Intelligence、Agents、Orchestration、Observability、Integrations、Administration。原有 21 个视图全部保留。
- 新增能力状态体系：`CapabilityBadge`（已实现 / 部分可用 / 规划中）、`BoundaryNote`、统一中文状态映射 `web/src/lib/status.ts`。
- 新增工作台：
  - Workspace：项目、任务、活动（收件箱 + 最近运行）。
  - Agent Studio：Web 只读 Harness 注册表 + 健康检查；创建/编辑仍在 Desktop Harness Center。
  - Orchestration：自动化调度 CRUD、启停、立即运行、删除确认。
  - Execution Observatory：运行列表、事件时间线、Trace/Span 瀑布、运行成本；Token 与成本汇总/明细/预算/价格；单次无状态评估。
  - Governance：策略与安全只读盘点、审计日志（最近 200 条 + 关键词过滤）。
- Planned 页面：企业知识图谱、A2A、实验；只说明依赖与替代入口，无可提交控件。
- Desktop 重组 Workspace / Professional 导航分组；视图、hash 路由、命令面板与双模式默认视图未变。
- 修复：新增管理视图不再叠加渲染旧的系统设置页；评估 JSON 输入恢复 220px 高度。

### 验证

- `web` / `desktop` 的 typecheck、build 通过；设计 token 同步检查通过。
- 真实租户 UI 验证：34 个导航入口全部可达；1440/1024/390 无横向溢出；console error 0；Planned 页无保存/提交/执行控件。
- 项目与任务通过 UI 创建，任务状态更新为 `in_progress` 后经 API 校验成功；验证数据已从数据库清理。
- 后端未修改；新增页面只调用既有 projects/tasks/inbox/runs/traces/costs/evaluation/harnesses/autonomy/audit-logs API。

### 仍未提供

- 企业知识图谱查询、A2A、Experiments/Replay/Benchmark。
- 策略编辑器、ABAC、策略 Diff。
- 价格/预算写入界面、审计导出与保留策略、项目成员编辑与运行/交付物关联。

---

## 2026-12-01 · IPX Web 导航外壳与页面去重（第三轮）

规格：[导航外壳与页面去重规格](specs/ipx-nav-shell/spec.md)。

### 问题

第二轮的七组单列侧栏把 34 个入口摊在 224px 一列里，滚动距离长；同一类数据
（待审批、运行记录、Token 用量、数据源、工具）在多个页面各渲染一遍，折叠按钮
还是 `«`/`»` 文本字符。

### 已实施

- 侧栏最终为**单列 240px**：品牌区（logo · IPX · 从知识到行动 · 账户）+ 检索框 +
  5 个工作台分段（工作台 / 知识 / 智能体 / 执行 / 治理，段标题带 CTL/DATA/EXEC
  平面短码），段内是这一类工作的 34 个页面。首版的「64px 轨道 + 216px 上下文
  导航」两级方案因并排拥挤、需先选工作台才能看到页面而收敛为单列。
- 折叠按钮改为底栏右侧的 chevron 图标按钮（28×28），替换 `«`/`»` 文本；
  收起后整列隐藏，主区左缘留一个展开页签；退出登录改用独立 logout 图标，
  避免与折叠箭头混淆。
- 34 个视图与 id 全部保留，路由、`ipx:navigate` 事件与桌面端不受影响；
  `navigation.ts` 成为唯一数据源，并给每个页面写明唯一职责（`purpose`，侧栏 tooltip 展示）。
- 页面去重：同一份数据只留一个权威页面。
  - 总览：合并「最近任务 + 正在执行」为「我的任务」，移除与待办/审批重复的列表。
  - 活动 → **待办**：只保留收件箱，移除运行明细。
  - 运行监控 → **服务健康**：移除用量图、工具调用列表与审批队列，改为四张健康卡 + 异常跳转。
  - Token 与成本：新增「模型用量」台账，成为用量的唯一出处。
  - `content.tsx` 的 `PageHeader` 复用 `ui.tsx` 实现，消除两套页头。
- 移动端：切换工作台不再关闭抽屉，选页面才关闭（修复抽屉内页面不可点的缺陷）。

### 验证

- `web` 的 typecheck、build 通过。
- `scripts/ui_snapshot.mjs`：Web 35 个视图 + 1024/390 各 3 个视图全部可达，
  console error 0，无点击失败（剩余唯一 issue 是 Desktop 未提供审计账号）。
- `scripts/ui_quality_checks.mjs`：Web 70 项检查 problems=0；Desktop 未运行时
  只记录 issue，不再中断整轮检查。
- 重建 api 镜像并重启容器，`http://localhost:18000/` 已命中新 bundle（前端产物
  烤进镜像，不挂载工作区，改完需 `build api` + `up -d api` + `edge-reload`）。

### 未改动

- 后端 API、数据库与 Desktop 外壳；34 个视图的功能与路由保持不变。

第六十三轮只让 Inspector 的上下文页签读取同一运行详情已有的 `allowed_tools`，空数组显示「未限制（空名单）」并注明仍受风险上限与沙箱约束、非空显示真实工具名、缺失或无法解析显示「未提供」；不改 API、SSE、权限、风险上限、审批或沙箱语义，Chrome 以真实 completed run 的 `[]` 和仅浏览器内响应替换验证 after 16/16 vs before 8/16（134 个真实 run 的白名单均为空数组），未覆盖真实非空白名单、其它 Inspector 数据覆盖或整页验收，P2 仍未完成。
 第六十七轮只让 RunDetail 的基本信息显示同一运行详情已有的运行风险上限、沙箱档位、审批次数与续跑次数（风险显示生效值，受限/只读收紧会注明，缺失显示未提供），并把共享风险收紧函数抽到 `riskPolicy.ts`（Inspector 行为不变）；不改 API、SSE、权限、风险或沙箱语义；Chrome 以真实三条 completed run 与仅浏览器内响应替换验证 after 33/33 vs before 12/33，未覆盖其它字段或整页验收，P2 仍未完成。 第六十八轮只让 RunDetail 的基本信息显示同一运行详情已有的 worktree_id、device_id 与 files_scope：复用 Inspector 的共享解析与渲染，缺失、空白或非法 JSON 显示「未提供」，空路径显示「无允许路径」「无拒绝路径」，不改 API、SSE、权限、沙箱或运行控制；Chrome 以真实 completed run 与天然空值 run 验证 after 28/28 vs before 9/28，格式错误与已解析对象仅用浏览器内响应替换验证，未覆盖其它字段或整页验收，P2 仍未完成。

第六十九轮只让 RunDetail 新增「能力快照」区，显示同一运行详情已有的能力模式、Harness、已选技能与按 tools 逐项统计的工具可用性（不采用 summary），缺失/空/非法快照有明确状态；不改 API、SSE、权限或运行控制；Chrome 以真实 completed run 与天然空值 run 验证 after 34/34 vs before 11/34，空快照与非法 JSON 仅用浏览器内响应替换验证，未覆盖其它字段或整页验收，P2 仍未完成。

第七十一轮只让 RunDetail 的「运行血缘」区显示同一运行详情已有的委派层级、子运行序号、根/父运行引用与委派步骤（根/父引用可跳转，0 为有效值，parent 为空显示「根运行」，缺失显示「未提供」）；不改 API、SSE、权限或运行控制，Chrome 以真实 completed delegated/root/legacy run 与仅浏览器内响应替换验证 after 37/37 vs before 11/37，未覆盖租约/续跑字段、完整运行树交互或整页验收，P2 仍未完成。 第七十二轮只让 RunDetail 的基本信息显示同一运行详情已有的 lease_generation、resume_owner 与 resume_lease_expires_at：代次 0 是有效值，owner 缺失或为空白时显示「未提供」，到期时间用既有 fmtTime 格式并保留来源 title；不改 API、SSE、权限、运行控制或续跑/租约语义，Chrome 以真实 cancelled run（有租约）、completed gen2（owner 已清空）与 completed gen0 run 验证 after 30/30 vs before 11/30，受控值/缺失均只用浏览器内响应替换验证且服务端读回未变，未覆盖真实续跑流程、其它字段或整页验收，P2 仍未完成。 第七十三轮只让指挥中心 Inspector 的「执行」页签显示同一运行详情已有的 lease_generation、resume_owner 与 resume_lease_expires_at：代次 0 是有效值，owner 缺失或为空白时显示「未提供」，到期用既有 fmtTime 并保留来源 title；不改 API、SSE、权限或运行控制，Chrome 以真实 cancelled gen1 run 与 completed gen0 run 验证 after 28/28 vs before 9/28，受控 gen3/owner/到期与全字段 null 只用浏览器内响应替换验证且服务端读回未变，未覆盖真实续跑流程、其它字段或整页验收，P2 仍未完成。
