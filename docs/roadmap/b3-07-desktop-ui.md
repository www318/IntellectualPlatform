# B3-07 · IPX Desktop Unified Workspace（改造清单）

> 阶段：**B3-07-00 桌面端现有架构审计（已完成）**
> 审计基线：`origin/main` 的 `c5f46af`（IPX Baseline v1 已冻结）
> 方法：只读审计（目录/路由/状态/数据流/样式/工程约束三线并行），未修改代码、未启动服务、未执行构建。
> 本文只描述现状事实与改造范围，不新增后端 API、不改已应用迁移、不改已冻结的 API 请求/响应契约。

## 1. 现状规模

| 指标 | 事实 |
| --- | --- |
| `desktop/src` 代码量 | `.ts/.tsx` 51,194 行（含测试 55,676 行） |
| 路由视图 | 56 个 `ViewName`（`desktop/src/router.ts:7-63`），`APP_SLUGS` 55 条映射（`:70-128`） |
| 页面组件 | 56 个页面 + 1 个非路由 `LoginPage`（`app/App.tsx:21`） |
| 常驻导航项 | **9**（`app/modes.ts:67-92`），扩展分组 36 项（`:94-171`） |
| 样式 | 6 个文件约 21,190 行（`tokens.css` 156 / `style.css` 9,614 / `herdr.css` 9,074 / `enterprise.css` 1,861 / `first-session.css` 475 / `mount.css` 10） |
| 桌面测试 | 27 文件 / 202 用例 / 55 describe；**CI 不执行 vitest**（`.github/workflows/ci.yml:135-144` 只跑 `npm run build`） |
| API 客户端 | 4 个模块（`app/api.ts`、`app/capabilities-api.ts`、`app/change-reviews-api.ts`、`app/plugins-api.ts`）+ 1 个裸 fetch（`app/pages/agent-command-center/api.ts:13-27`）+ 1 套旧客户端（`src/api.ts`，约 198 方法） |

## 2. 现状事实与差距诊断

### 2.1 结构与路由

| # | 事实（证据） | 差距 |
| --- | --- | --- |
| G1 | `app/shell/Sidebar.tsx:181` 只渲染 `PRIMARY_GROUPS`（9 项）；其余 36 模块需先进 `more` 页（`MorePage.tsx:27-60`） | 56 视图里 9 项可见，47 项需二次跳转；`MorePage.tsx:18` 文案承诺 "⌘K 直达"，全仓无 ⌘K 处理器（仅 `WorkspacePage.tsx:706` ⌘S、`panels.tsx:1488` 终端清屏、`ChatPanel.tsx:2123` ⌘Enter） |
| G2 | 无嵌套路由、无布局路由；`Route` 仅 `{view, id}`（`router.ts:65-68`）；仅 9 个视图接受第二段 id（`:193-203`） | 详情类页面无法表达"面包屑 + 上下文"，`goBack` fallback 各页自定 |
| G3 | `app/shell/Shell.tsx:64` 的 `main-tabs` 容器硬编码 `hidden` 且全仓无 JS 引用；`Shell.tsx:77` 的 `.inspector` 是空节点；`Shell.tsx:48` 的 `data-toggle-inspector` 按钮无监听器 | 外壳"有控件无行为" |
| G4 | `desktop/src/workspace/layout/schema.ts` 已实现布局 Schema v1（版本常量 `:10`、10 个预设 `:15-26`、`LayoutDocument` 含 center.tabs / right.inspector / bottom.terminal `:36-53`、`createDefaultLayout` `:118-130`、`normalizeLayout` `:135+`）；唯一引用方是 `src/types.ts:1` 的 `import type`；`src/api.ts:1330-1357` 的 `/layout-gallery` 6 个方法在 `app/` 零调用 | 布局与标签页能力"已设计未接线"，是能力孤岛而非缺失 |
| G5 | 每页自带 `<section className="view active">`（75 处）、手写 `page-head`（58 处）；`app/pages/workspace/PageHead.tsx` 仅服务工作区 | 页面层没有共享抽象点 |
| G6 | 11 个视图不在任何导航分组：`task-detail`、`plugin-detail` 与 6 个 `change-review-*` 子页 | 详情与深链页面缺统一返回路径 |
| G7 | 6 个页面无任何数据接入：`a2a`、`experiments`、`agent-internals`、`memory-internals`、`policies`、`more` | 占位页面伪装成功能入口 |

### 2.2 状态与数据流

| # | 事实（证据） | 差距 |
| --- | --- | --- |
| G8 | 两套 API client 并存：`app/api.ts`（ui-contract `createApiClient`，`packages/ui-contract/src/transport/http.ts:62`）与旧 `src/api.ts`（自带 request/SSE/令牌，`src/api.ts:273-471`），共用同一批 localStorage 键（`app/api.ts:21-22` vs `src/api.ts:116-117`）但各持独立内存令牌副本 | 同一页面可同时出现两种调用风格（`LocalMcpPage.tsx:26-27`） |
| G9 | `app/pages/agent-command-center/api.ts:13-27` 自建 fetch：不读 `API_ORIGIN`、不带 Authorization、无 401 刷新；`desktop/vite.config.ts` 无 proxy | 该模块与其它页面基址不同源，鉴权路径不一致 |
| G10 | 无共享数据层：无 Redux/Zustand/TanStack Query；`useAsync` 只存在于 `hooks/useChangeReviews.ts:55-95` 内部；同一资源多处独立拉取（`/agent/runs` 4 处、`/agent/runs/{id}` 5 处、`/tool-approvals` 3 处、`/knowledge-bases` 5 处、`/model-profiles` 4 处等） | 导航即重复请求；写操作后其它页面无失效机制（`ApprovalsPage.tsx:380-389`、`InboxPage.tsx:217-229` 只刷新本页） |
| G11 | 无统一订阅层：5 处各自实现 SSE（`change-reviews-api.ts:1216`、`RunDetailPage.tsx:304`、`AgentTimelinePage.tsx:755`、`TeamsPage.tsx:318`、`ChatPanel.tsx:937`）+ 9 处独立 `setInterval`（1.5s～30s）+ `plugins-api.ts:100` 800ms 轮询 | 每处自行处理游标、重连、终态；事件契约类型各写一份 |
| G12 | `ChangeReviewEventProvider`（`app/change-review-events.tsx:183`）定义后从未挂载（`main.tsx:58-66` 只有 Auth + Confirm）；同一 session 的 5 个请求在 3 个页面各拉一次（`hooks/useChangeReviews.ts:109-120`） | 设计意图（共享一条事件流）未落地 |
| G13 | 工作区根目录三套键：写 `ipx.workspace.root`（`hooks/useWorkspaceFiles.ts:11`）、读 `ipx.desktop.workspace.root` + `ipx.desktop.workspace.recent`（`app/workspace-root.ts:8-9`）、最近列表 `ipx.desktop.workspace.recentRoots`（`workspace-prefs.ts:52`）；两个读键**全仓无写入方** | 功能性断链，影响 `RunDetailPage.tsx:19,463`、`FirstSessionPage.tsx:6,152`、`ApprovalsPage.tsx:9,403`、`ChangeReviewNewPage.tsx:12,86` |
| G14 | 契约漂移：`contracts/openapi/ipx-api-v1.json` 232 条 path 缺 `change-reviews` / `/api/capabilities` / `/api/knowledge-graph`（路由已在 `services/api/routers/__init__.py:27-78` 注册）；CI 的 `scripts/validate_contracts.py` 只 glob `contracts/openapi/*.yaml`（`:319-327`），JSON 快照不在校验范围 | 后端已挂载的接口在契约快照中不可见，CI 不会发现 |
| G15 | 前端类型手写维护（`types.ts` 1,875 行 156 个类型 + `change-reviews-api.ts` 52 个 + 页面内联 17 处）；无 zod/ajv/openapi-typescript；`change-reviews-contract.test.ts:4` 引用的生成脚本 `tests/test_dump_change_review_contracts.py` **不存在** | "第二份契约"靠 2 份 Vitest 局部锁定 |

### 2.3 样式与工程约束

| # | 事实（证据） | 差距 |
| --- | --- | --- |
| G16 | token 单一源已就绪：`packages/design-tokens/tokens.css` → `scripts/sync_design_tokens.py` → `desktop/src/tokens.css` 与 `web/src/styles/tokens.css`（两者逐字节相同）；`desktop/src/tokens.css:1-2` 带 generated 头 | 这一层无需改造，应直接沿用 |
| G17 | `style.css` 9,614 行 + `herdr.css` 9,074 行双层叠加，含 32 + 44 处硬编码 hex（多为语法高亮） | 基础层与覆盖层并立，组件规范无处可查 |
| G18 | 不存在通用基础件（Button/Input/Select/Modal/Table/Tabs/Card/Badge）：11 份独立 `EmptyState`、2 份同名 `DocSection/DocTable`、20+ 处手写 `ep-table`、多份 `StatusChip` | 缺的是组件不是样式 |
| G19 | Monaco 全局单例（`editor.ts:105-110`，`mountEditor/mountDiff/mountPatch` 均先 `disposeEditors()`）；`ChangeReviewDiffPanel.tsx:20-22` 明确注释"刻意不使用 Monaco…跨页争用会销毁工作区编辑器" | 第二个只读 Diff 视图无法复用编辑器 |
| G20 | 桌面测试 27 文件/202 用例仅本地；CI desktop job 只跑 `npm run build`（含 `tsc --noEmit`） | 现有结构护栏（`dispatch.test.ts` 集合相等、`style-guard.test.ts` 样式边界）在 CI 中不生效 |
| G21 | CSP `connect-src` 硬编码 `http://localhost:18000`、`ws://localhost:18000`（`src-tauri/tauri.conf.json:27-29`），与 `VITE_API_ORIGIN` 不同源；桌面直连后端 + CORS 白名单（`compose.yaml:16-20` 含 1420） | 换基址需人工同步三处 |
| G22 | 快捷键在 WorkspacePage 非激活时整体禁用（`WorkspacePage.tsx:704` `if (hidden) return;`） | 与"常驻保状态"耦合，跨页快捷键不可用 |
| G23 | 字体文件 `assets/fonts/Geist.ttf`、`JetBrainsMono-VVariable.ttf` 无任何 `@font-face` 引用 | 死资源 |
| G24 | `desktop/src/api.ts:112-128` 与 `app/api.ts:19-37` 双份 `API_ORIGIN` / `USE_KEYCHAIN` / `session.*` | 与 G8 同源，清理时需一并处理 |
| G25 | 设备页文案与实现漂移：`DevicesPage.tsx:181,537,542` 称运行时启停"仍在经典界面/本页只呈现状态占位"，实际 `LocalMcpPage.tsx:313-338` 已调用 `startRuntime/stopRuntime` | 文案与事实不符 |

## 3. 目标信息架构（映射到现有 56 视图，不新增路由语义）

保留现有 hash 路由与 56 个 `ViewName`，只重组导航与外壳：

| 工作区 | 视图 | 数量 |
| --- | --- | --- |
| Agent Workspace | tasks、task-detail、agent-board、agent-timeline、agent-command-center、agent-internals、teams、inbox、approvals、collaborations、activity、automations | 12 |
| Knowledge | knowledge、graph、memory、memory-internals、datasources、intelligence、web-guidance | 7 |
| Development | workspace、first-session、projects、artifacts、change-reviews、change-review-new、change-review-session、change-review-decisions、change-review-decision、change-review-conflicts、change-review-human-review、change-review-trace、change-review-report、change-review-dashboard | 14 |
| Integrations | models、harnesses、skills、tools、mcp、local-mcp、workflows、a2a、integrations、im、devices、plugins、plugin-detail、plugin-market | 14 |
| Enterprise Administration | settings、policies、audit、costs、monitor、evaluations、experiments、templates、more | 9 |
| 合计 | | **56** |

一致性与路由一致（56 = `router.ts` 视图数）；`LoginPage` 仍为非路由页面。

## 4. 改造原则（不可违反）

1. **不新增后端 API**：Change Review、KG、A2A、Plugin 等后端能力已具备，本阶段只做前端整合。
2. **不改已冻结契约**：不改已应用迁移、不改已发布 API 请求/响应、不改 KG Agent 工具签名、不改 A2A 协议兼容性。
3. **不改路由语义**：`ViewName`、`APP_SLUGS`、旧地址兼容表（`router.ts:134-185`）保持不变；新增能力走增量。
4. **样式沿用 token 单一源**：新组件只消费 `--ipx-*`，不新增硬编码色值。
5. **Monaco 单例约束保留**：只读 Diff 继续用原生渲染（`ChangeReviewDiffPanel` 现状正确）。
6. **分阶段可交付**：每阶段独立可验收、可回退，不允许"先接页面再补架构"。

## 5. 分阶段改造清单

### B3-07-01 导航与信息架构接线
- 内容：按第 3 节重组 `modes.ts` 为 5 个工作区分组；`Sidebar` 渲染全部分组；`more` 页降级为"更多入口"而非唯一网关；补 ⌘K 全局跳转（当前只有文案）。
- 触及：`app/modes.ts`、`app/shell/Sidebar.tsx`、`app/pages/MorePage.tsx`、`app/shell/Shell.tsx`。
- 验收：56 个视图均可从导航到达（自动化断言覆盖）；⌘K 可搜索并跳转全部视图；`dispatch.test.ts` 视图集合断言保持通过。

### B3-07-02 基础组件层（Design System）
- 内容：抽取 `EmptyState`、`PageHead`、`StatusChip`、`DataTable`（替代手写 `ep-table`）、`Panel`/`Section`、`Modal`（含现有 `confirm.tsx` 与 `pair.ts` 弹窗收口）、`Button/Input/Select` 基础件；统一消费 `--ipx-*`。
- 触及：新增 `app/ui/` 目录；逐步替换 11 份 `EmptyState`、20+ 处表格、58 处 `page-head`。
- 验收：新增/改造页面不再新写 `ep-table`/`page-head`（加静态护栏，参照 `style-guard.test.ts` 模式）；样式仅引用 token。

### B3-07-03 外壳与布局协议接线
- 内容：启用 `main-tabs` 与 `inspector`（或明确废弃）；接入 `workspace/layout/schema.ts` 的 `LayoutDocument`（当前只有类型引用），提供布局预设、持久化与切换；统一 `goBack` fallback 策略与面包屑。
- 触及：`app/shell/Shell.tsx`、`desktop/src/workspace/layout/schema.ts`、`app/router.ts`、新增 `app/layout/`。
- 验收：标签页与检查器有真实行为；布局文档可保存/恢复；深链进入时布局可用。

### B3-07-04 统一数据层
- 内容：抽出公共 `useResource`（请求去重、失效、缓存、AbortController）；统一写后失效广播；把 `useAsync` 从 `hooks/useChangeReviews.ts` 提升为公共能力；统一 `/agent/runs`、`/knowledge-bases`、`/tool-approvals` 等高频资源的单一缓存源。
- 触及：新增 `app/data/`；改造 `app/hooks/`。
- 验收：同一资源在多页面只发一次请求；跨页写操作后目标页面数据自动失效；不引入新依赖或引入后须登记。

### B3-07-05 统一实时通道
- 内容：统一订阅层（游标、重连、终态、去重），迁移 5 处 SSE 与 9 处轮询；挂载 `ChangeReviewEventProvider`；统一事件 envelope 类型（保留各业务表，不合并）。
- 触及：新增 `app/realtime/`；改造 `change-reviews-api.ts`、`RunDetailPage`、`AgentTimelinePage`、`TeamsPage`、`ChatPanel`。
- 验收：所有实时通道走同一订阅层；断线重连与 `after` 续传行为一致；事件类型统一且不合并业务表。

### B3-07-06 API 客户端与契约收口
- 内容：退役 `desktop/src/api.ts`（旧 198 方法）到 `app/api.ts` + `packages/ui-contract`；`agent-command-center/api.ts` 改用统一 client；`PluginsPage`/`PluginDetailPage` 统一走 `plugins-api.ts`；修正工作区根目录键（统一 `ipx.desktop.workspace.root` 为唯一来源并补写侧）；OpenAPI 快照补齐三组路由并让 CI 校验 JSON 快照；补 `tests/test_dump_change_review_contracts.py` 或移除其引用。
- 触及：`src/api.ts`、`src/pair.ts`、`src/im.ts`、`app/pages/agent-command-center/api.ts`、`app/plugins-api.ts`、`app/workspace-root.ts`、`hooks/useWorkspaceFiles.ts`、`contracts/openapi/ipx-api-v1.json`、`scripts/validate_contracts.py`。
- 验收：`desktop/src` 只剩一套 API client；工作区根目录读写同源；CI 能发现 OpenAPI 快照落后。

### B3-07-07 Change Review 工作台（B3-07-02/03/04/05 的落地验证场）
- 内容：三栏工作台（左：Session/文件/Finding；中：Diff + 行号 + 证据定位；右：Reviewer Trace/Decision/Validation/人工裁决）；复用已有 CR-12～CR-17 能力，不新写 Review API。
- 触及：`app/ChangeReview*Page.tsx`（10 个页面）、新增 `app/change-review/` 工作台容器。
- 验收：用户可在界面内回答"为什么产生该 Finding / 证据在哪 / 谁的意见冲突 / 裁决理由 / 校验是否通过 / 还需人工确认什么"六问；Diff 视图不受 Monaco 单例影响。

### B3-07-08 其余工作区接入
- 内容：Agent Workspace（运行/委派/轨迹/审批/协作统一入口）、Knowledge（图谱/记忆/文档联动）、Integrations（插件/MCP/A2A/连接器）、Enterprise Administration（组织/策略/审批/成本/审计）；占位页（`a2a`、`experiments`、`policies`、`agent-internals`、`memory-internals`）统一改为"能力说明 + 跳转目标"，不再与真实页面同级混淆。
- 验收：每个工作区首屏可完成其主要任务；占位页有明确状态标识。

### B3-07-09 跨模块事件与状态联动
- 内容：工作区切换时保留必要上下文（当前工作区、当前会话、筛选条件）；跨模块跳转携带上下文（如从 Approval 直达 Run、从 Finding 直达 Diff 证据）；统一 `goBack` 与深链行为。
- 验收：跨模块跳转不丢上下文；返回路径可预期；G13 断链不再存在。

### B3-07-10 GUI E2E 与验收
- 内容：macOS 走 `desktop/e2e-macos/` 回环控制通道补齐关键流程（工作台切换、CR 会话创建→裁决→报告、插件配置、审批决策）；把 `npm run test` 接入 CI（desktop job）。
- 验收：关键流程 GUI E2E 通过；CI desktop job 执行 vitest；`npm run build`、`cargo check --locked --all-targets` 保持通过。

## 6. 跨阶段风险与硬约束

| 风险 | 证据 | 应对 |
| --- | --- | --- |
| Monaco 单例跨页争用 | `editor.ts:105-110,227-249`、`ChangeReviewDiffPanel.tsx:20-22` | 只读 Diff 一律原生渲染；如需多编辑器，先改单例为按宿主 ref 管理（独立子阶段） |
| 旧 API client 退役面大 | `src/api.ts` 约 198 方法，引用点 `pair.ts:3`、`im.ts:8`、`LocalMcpPage.tsx:26` | 分模块替换，不整体删除；每替换一处补契约测试 |
| CSP/CORS 硬编码基址 | `tauri.conf.json:27-29`、`compose.yaml:16-20` | 基址变更时同步三处；纳入 checklist |
| 布局 Schema 已存在但未接线 | `workspace/layout/schema.ts` | B3-07-03 单独成阶段，避免与组件层混做 |
| CI 不跑桌面测试 | `ci.yml:135-144` | B3-07-10 收口；前置阶段至少本地强制 `npm run test` |
| 契约快照落后且 CI 盲区 | `validate_contracts.py:319-327` | B3-07-06 前置修复，否则后续 API 变更无从校验 |
| 工作区根目录断链 | `workspace-root.ts:8-9` 无写入方 | B3-07-06 一并修复，影响 4 个页面 |

## 7. 本阶段明确不做

- 不新增或重写后端 API；不新增数据库迁移；不改已冻结契约。
- 不重建 KG-13-04～10、A2A-07～09、BW-11、CR-18（属后续阶段）。
- 不合并 `run_events` / Browser Task Events / A2A Task Events / Change Review SSE 的业务表，只统一前端呈现（事件适配器）。
- 不做第二套 GraphRAG 检索链路、不做第二套权限系统。
- 不在未修好契约校验与 CI 测试门禁前扩大 API 变更面。

## 8. 建议的下一动作

1. 复核本文第 2 节事实与第 5 节范围，确认阶段划分与优先级。
2. 启动 **B3-07-01**（导航与信息架构接线）：改动面最小、收益最直接，也是后续所有页面的落点。
3. 同步启动 **B3-07-06 的前半段（契约快照与 CI 校验修复）**，避免后续阶段在无契约保护下改接口。
4. 清理隔离验收环境（容器 `ipx-cc-pg17`、`ipx-cc-pg17-r2` 与卷 `ipx-cc-pgdata17`、`ipx-cc-pgdata17-r2`），日志已归档进 `docs/governance/baseline-v1/clean-clone-logs/`。
