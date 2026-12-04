# B3-07-01 · Desktop Workspace Architecture（信息架构 · Shell · 工程基础）

> 阶段：B3-07-01 设计（**尚未进入实现**）
> 基线：`origin/main` 的 `d78cea9`（含 B3-07-00 审计清单 `docs/roadmap/b3-07-desktop-ui.md`）
> 输入依据：B3-07-00 三线审计 + localStorage 数据来源溯源 + Desktop CI/测试接入审计。
> 约束：遵守六条不可违反原则——不重建后端功能、不改 API 契约、不绕开现有 Desktop Router、不创建第二套全局状态系统、不重复创建实时通信机制、不允许假数据 UI。

## 0. 本阶段交付边界

| 属于 B3-07-01（设计） | 不属于 B3-07-01（后续实现） |
| --- | --- |
| 五大 Workspace 信息架构定稿 | 基础组件代码（B3-07-02） |
| 主/二级导航与命令面板规格 | Shell 组件实现（B3-07-03） |
| Layout Schema 接入方案 | Query Cache / 订阅层代码（B3-07-04、05） |
| API 客户端统一方案与退役路径 | API 客户端合并代码（B3-07-06） |
| localStorage 键的 canonical 决策与迁移方案 | 迁移脚本与清理代码 |
| Desktop 测试进 CI 的最小改动清单 | CI 配置实际修改 |

---

## 1. 第一阶段：信息架构

### 1.1 五大 Workspace（沿用 B3-07-00 第 3 节映射，56 视图全覆盖）

| Workspace | 视图数 | 一级入口 | 二级分组建议 |
| --- | --- | --- | --- |
| Agent Workspace | 12 | Agent 概览（`agent-board`） | 运行与任务（tasks / task-detail / activity / automations）、团队与委派（teams / agent-command-center）、追踪（agent-timeline）、审批（inbox / approvals / collaborations）、内部实现（agent-internals） |
| Knowledge Workspace | 7 | 知识库（`knowledge`） | 文档与数据源（knowledge / datasources）、图谱（graph）、记忆（memory / memory-internals）、检索与情报（intelligence / web-guidance） |
| Development Workspace | 14 | 代码工作台（`workspace`） | 工作区与产物（workspace / first-session / projects / artifacts）、变更审查（`change-reviews` + 9 个子页） |
| Integrations Workspace | 14 | 能力中心（`tools`） | 插件（plugins / plugin-detail / plugin-market）、MCP 与设备（mcp / local-mcp / devices）、模型与运行时（models / harnesses / skills / workflows）、外部系统（a2a / integrations / im） |
| Enterprise Administration | 9 | 组织与策略（`settings`） | 组织与权限（settings / policies / templates）、成本与观测（costs / monitor / evaluations）、审计（audit）、实验（experiments） |

计数校验：12 + 7 + 14 + 14 + 9 = 56 = `router.ts:7-63` 的 `ViewName` 数量；`LoginPage`（`app/App.tsx:21`）保持非路由。

### 1.2 导航结构

```
Sidebar（常驻，5 个 Workspace 入口 + 当前 Workspace 二级）
  ├── 一级：Agent / Knowledge / Development / Integrations / Administration
  ├── 二级：随一级切换，来源 app/modes.ts（新增 workspace 归属字段）
  └── 底部：账号菜单 + 主题（现有 Sidebar.tsx:340-372 保留）

Header（新增，内容随 Workspace 切换）
  ├── Workspace 名称 + 一句话定位
  ├── 当前上下文（工作区根目录 / 知识库 / 租户）
  └── 右侧：全局动作（新建、刷新、命令面板入口）

Inspector（Shell.tsx:77 现为空节点 → 接入 Layout Schema 的 right.inspector）
```

路由不变：`ViewName`、`APP_SLUGS`（`router.ts:70-128`）、旧地址兼容表（`:134-185`）全部保留；新增的只是"视图 → 所属 Workspace"这一份映射表（放 `app/modes.ts` 或新 `app/navigation.ts`），由它派生 Sidebar 与命令面板，**单一数据源**。

### 1.3 命令面板（⌘K）规格

- 现状：`MorePage.tsx:18` 文案承诺 ⌘K，但全仓无实现（仅 `WorkspacePage.tsx:706` ⌘S、`panels.tsx:1488` 终端清屏、`ChatPanel.tsx:2123` ⌘Enter）。
- 入口：`⌘K`（macOS）/ `Ctrl+K`；`Esc` 关闭；`↑↓` 移动、`Enter` 执行。
- 数据源：56 条视图记录 + 当前可用动作（新建 Review、打开工作区、切换主题、发起审批查询等，均为**已有真实能力**的跳转，不新增后端接口）。
- 索引：视图 slug、页面标题、Workspace 名、关键词；前端本地索引，不需要新服务。
- 冲突处理：工作区内部已有 `⌘K`（终端清屏，`panels.tsx:1488`）需在终端聚焦时不劫持。

### 1.4 页面路由关系（详情类页面补齐上下文）

现状问题：11 个视图不在导航分组（`task-detail`、`plugin-detail`、9 个 `change-review-*`），`goBack` fallback 各页自定。

方案：统一"来源上下文"约定——

| 场景 | 入口 | 返回目标 |
| --- | --- | --- |
| 从列表进详情 | 列表页 | 列表页（`goBack` 默认 fallback 改为来源 Workspace 首页） |
| 深链进入详情 | 无 | Workspace 首页 |
| 变更审查子页之间互跳 | 会话页 | 会话页（`change-review-session`） |
| 命令面板进入 | ⌘K | Workspace 首页 |

实现不新增路由字段：`Route` 仍是 `{view, id}`（`router.ts:65-68`），来源信息由**调用方显式传入** `navigate(view, id, {from})`，由 `app/router.ts` 的模块级历史栈（`:43-63`）承载，不写进 URL。

---

## 2. 第三阶段：Shell 架构

### 2.1 目标结构

```
Application Shell（app/shell/Shell.tsx 扩展）
├── Sidebar        常驻：5 个 Workspace + 二级项 + 账号/主题
├── Header         新增：Workspace 标题、上下文、全局动作
├── CommandPalette 新增：⌘K 全局跳转
├── WorkspaceRouter 复用 app/router.ts（hash + 56 ViewName，不绕开）
├── Main Content   复用现有 renderView（app/dispatch.ts:132-144）
└── Inspector      启用 Shell.tsx:77 的空节点，接 Layout Schema
```

### 2.2 Layout Schema 接入方案

现状：`desktop/src/workspace/layout/schema.ts` 已实现完整布局 Schema v1（版本常量 `:10`、10 个预设 `:15-26`、`LayoutDocument` 含 `center.tabs` / `right.inspector` / `bottom.terminal` `:36-53`、`createDefaultLayout` `:118-130`、`normalizeLayout` `:135+`），但唯一引用是 `src/types.ts:1` 的 `import type`；`src/api.ts:1330-1357` 的 `/layout-gallery` 6 个方法在 `app/` 零调用。

接入四步（**不新建格式**，复用 v1 Schema）：

1. **存储**：布局文档落在**后端**（`/layout-gallery` 已存在）还是**本地**？—— 决策：默认本地（复用现有偏好存储，见第 4 节的 canonical 键决策），`/layout-gallery` 作为可选的"布局预设市场"，二者共用同一 `LayoutDocument` 结构，不新增后端接口。
2. **加载**：`createDefaultLayout()` 作为缺省；`normalizeLayout()` 负责兼容与裁剪（越界面板宽高、缺失字段）。
3. **应用**：Inspector 显隐与宽度、底部终端高度、中心标签页集合直接映射 Schema 字段；现有 `WorkspacePage` 内的面板尺寸（`WorkspacePage.tsx:265,290,338,993`）改为读写 Schema，而不是各自 localStorage。
4. **切换**：`Shell.tsx:64` 的 `main-tabs` 从硬编码 `hidden` 改为受 Schema 驱动；`Shell.tsx:48` 的 `data-toggle-inspector` 按钮接真实行为。

约束：布局是**视图级偏好**，不进入 URL，不改变 `ViewName` 语义，不影响 `dispatch.test.ts` 的视图集合断言。

### 2.3 响应式

- 现有窗口约束：最小 900×600，默认 1440×900（`src-tauri/tauri.conf.json:12-26`）。
- 三档：≥1440 全布局（Sidebar + Inspector + 底部终端）；1024–1439 默认收起 Inspector；<1024 折叠 Sidebar 为图标条。
- 组件层不引入响应式框架，用现有 `--ipx-layout-*` / `--ipx-space-*` token 与 CSS 断点实现。

---

## 3. 第四阶段：工程基础（方案，不含实现）

### 3.1 API 客户端统一（退役 `desktop/src/api.ts`）

事实：两套客户端并存——`app/api.ts`（基于 `packages/ui-contract` 的 `createApiClient`，`packages/ui-contract/src/transport/http.ts:62`）与旧 `src/api.ts`（自研 request/SSE/令牌，约 198 方法，`src/api.ts:273-471`）；共享同一批 localStorage 键（`app/api.ts:21-22` vs `src/api.ts:116-117`）但各持独立内存令牌副本；`app/pages/agent-command-center/api.ts:13-27` 是第三种裸 fetch（不读 `API_ORIGIN`、不带 Authorization、无 401 刷新）。

统一路径（**不是新建客户端，是收口到已有 `ui-contract` 客户端**）：

| 步骤 | 动作 | 触及 |
| --- | --- | --- |
| 1 | 旧客户端中仍在使用的少数方法（`pair.ts:3`、`im.ts:8`、`LocalMcpPage.tsx:26-27` 依赖）迁到 `app/api.ts` 或 `@ipx/ui-contract` | `src/api.ts`、`src/pair.ts`、`src/im.ts` |
| 2 | `agent-command-center/api.ts` 改用 `client.request` | `app/pages/agent-command-center/api.ts` |
| 3 | `PluginsPage.tsx:47,106,161,188`、`PluginDetailPage.tsx:180,235` 的直连改走 `plugins-api.ts` | 两个页面 |
| 4 | 删除 `src/api.ts` 中无引用方法，逐步删除整个文件 | `src/api.ts` |
| 5 | 令牌存储收口：唯一 `SessionStore`，生产只写系统凭据存储（`src-tauri/src/secure_store.rs:49`），localStorage 仅 dev 与旧安装迁移 | `app/api.ts`、`src-tauri/src/secure_store.rs` |

不动：令牌键名 `ipx.desktop.token` / `ipx.desktop.refresh`（已有双写与迁移逻辑，删除会造成登出）。

### 3.2 Query Cache（不创建第二套全局状态系统）

原则 4 禁止引入 Redux / Zustand / TanStack Query。因此方案是**在既有 React Context 模式内自研一个轻量只读缓存**，目标 ≤200 行，放在 `packages/ui-contract` 或 `app/data/`：

```
app/data/
├── queryCache.ts     键 → {state, data, error, fetchedAt, inflight}
├── QueryProvider.tsx React Context（与 auth.tsx / confirm.tsx 同构）
├── useQuery.ts       订阅 + 失效 + 去重 + AbortController
└── invalidate.ts     写后广播（按资源 key 前缀）
```

行为约定：
- 默认 TTL 0（不缓存），由调用点显式声明 TTL；只对高频只读资源（`/agent/runs`、`/knowledge-bases`、`/tool-approvals`、`/model-profiles`）启用。
- 同键并发合并为一次请求；写操作后按 key 前缀失效，替代"每页各自 reload"。
- 不做持久化，不做乐观更新，不做全局 mutation 队列（超出 B3-07 范围）。

替代现状清单（审计实证的重复拉取）：`/agent/runs` 4 处、`/agent/runs/{id}` 5 处、`/tool-approvals` 3 处、`/tool-executions` 2 处、`/knowledge-bases` 5 处、`/agents/directory` 2 处、`/model-profiles` 4 处、`/model-providers` 2 处、`/harnesses` 2 处、`/projects` 2 处、`/devices` 2 处、`/inbox` 2 处。

### 3.3 统一实时事件层（不重复创建实时通信机制）

现状：5 处各自实现 SSE（`change-reviews-api.ts:1216`、`RunDetailPage.tsx:304`、`AgentTimelinePage.tsx:755`、`TeamsPage.tsx:318`、`ChatPanel.tsx:937`）+ 9 处独立 `setInterval`（1.5s～30s）+ `plugins-api.ts:100` 800ms 轮询；`ChangeReviewEventProvider`（`app/change-review-events.tsx:183`）定义后从未挂载。

方案：
- 在 `packages/ui-contract/src/transport/http.ts` 的 `client.stream` 之上新增**一个**适配器 `createEventStream({ path, cursor, onEvent, onError })`，统一：游标推进、3s 重连、`after` 续传、终态停止、sequence 去重、AbortController。
- 适配器只做"事件 → 回调"，**不合并业务事件表**：`run_events`、Browser Task Events、A2A Task Events、Change Review SSE 各自保留，前端只统一呈现（原则：现有 `run_events` / Browser / A2A / CR SSE 不合并成一张表）。
- 轮询保留但收敛到同一 `usePolling` 封装（复用查询层缓存，避免与 SSE 双拉）。
- 挂载 `ChangeReviewEventProvider`：同一 session 的事件流在 Session / Trace / Decisions / Conflicts / HumanReview 页面共享一条（现状是 3 个页面各拉一次 session 的 5 个请求）。

### 3.4 localStorage 数据修复（按"查清来源、不用默认值掩盖"）

溯源结论（详见审计证据）：

| 键 | 写方 | 结论 |
| --- | --- | --- |
| `ipx.workspace.root` | `hooks/useWorkspaceFiles.ts:15` | **canonical 持久化键**（`desktop/README.md:105` 亦如此声明） |
| `ipx.desktop.workspace.root` | **无** | 旧 `desktop/src/main.ts` 遗留读方；React 迁移提交 `ecbd9e7` 删除唯一写方后残留 |
| `ipx.desktop.workspace.recent` | **无** | 旧 `main.ts` 的最近目录数组格式；新格式为 `ipx.desktop.workspace.recentRoots`（有写方 `workspace-prefs.ts:68,78`） |
| `ipx.desktop.inspector.side/.width`、`workspace.filesWidth`、`workspace.terminalHeight`、`ipx-theme`、令牌键 | 有 | 读写一致，正常 |
| `ipx.desktop.chat.permission` | 有写方（`FirstSessionPage.tsx:228`） | `ChatPanel.tsx:286` 不消费 → 权限模式两套状态 |

**canonical 决策**：`ipx.workspace.root` 为唯一持久化键（与 README 一致；B3-07-00 清单第 114 行写的 `ipx.desktop.workspace.root` 与 README 矛盾，本次以溯源结论修正）。

修复四步（**不引入任何默认值**）：
1. **会话内真源收敛**：`workspace.ts:244` 已有模块级 `workspaceRoot`（由 `workspaceApi.open` 赋值 `:258-262`）→ 暴露只读 getter；`app/workspace-root.ts` 改为读 getter，而非第二份 localStorage。
2. **一次性迁移**：应用启动时把旧键 `ipx.desktop.workspace.root` → `ipx.workspace.root`、旧 `recent` 数组合并进 `recentRoots`，迁移后删除旧键。
3. **删除旧读路径**：`workspace-root.ts` 不再读旧键；`currentWorkspaceRoot()` 返回 null 仍表示"没有可信根目录"，这是正确信号。
4. **安全优先**：`file-history.ts:249-253` 会把该路径传给 `run_local_tool`；旧键残留会指向**错误目录**，因此必须删除旧读路径而不是兜底。

受影响页面（修复后行为改变，需回归）：`ApprovalsPage.tsx:403-408`、`RunDetailPage.tsx:462-478`、`ChangeReviewNewPage.tsx:86-87`、`FirstSessionPage.tsx:152`。

Rust 侧现状：`src-tauri/src/workspace/mod.rs:62-64` 的 `WorkspaceState` 仅进程内内存；`app_config_dir` 只存 `local-mcp-services.json`、`browser-store.json`、`adapters.json`（`lib.rs:331-338`、`browser/store.rs:392-393`、`im/mod.rs:20-25`），**没有工作区根目录持久化**；`workspace-audit.jsonl` 只写不读。
→ 决策：本阶段**不新增 Rust 持久化**（跨 WebView 数据清理后的恢复不在 B3-07 范围），若后续要求，需要独立子阶段在 `app_config_dir` 增加状态文件。

测试缺口：现有 `ChangeReviewNewPage.test.tsx:22-24` mock 掉了 `./workspace-root`，因此断链无法被测出 → 必须补一条**不 mock 存储**的契约测试："打开工作区 → 新页面 `currentWorkspaceRoot()` 读到同一根"。

### 3.5 Desktop 测试进入 CI（最小改动）

事实：`.github/workflows/ci.yml` 共 11 个 job，**无任何 `needs:` / `timeout-minutes` / `concurrency` / matrix**；`desktop` job（`:135-144`）只做 `npm ci` + `npm run build`（= `tsc --noEmit && vite build`），而 `desktop/tsconfig.json:21-25` 排除了测试文件，因此**连类型检查都不覆盖测试**；全仓无 `vitest` 调用。

审计结论：28 个测试文件 / 210 用例（desktop 27/202 + `packages/ui-contract` 8）**完全自包含**——无数据库、无后端、无真实 HTTP、无 Tauri 运行时；真实 I/O 只有仓库内 `contracts/*.json` 与源码树扫描。

最小改动清单：

| # | 改动 | 位置 | 说明 |
| --- | --- | --- | --- |
| 1 | 在 `desktop` job 的 `npm ci` 与 `npm run build` 之间插入 `npm test` | `ci.yml:141-144` | 复用同一次 `npm ci`；测试不依赖 `dist` |
| 2 | 给 `desktop` job 加 `timeout-minutes` | `ci.yml:135-144` | 全文件当前无超时，vitest 默认 5s 用例超时在冷启动下易抖动 |
| 3 | vitest 配置补 `testTimeout` / `hookTimeout` / `maxWorkers` | `desktop/vitest.config.ts` | 建议 15000 / 15000 / 2；针对 `ChangeReviewWorkbenches.test.tsx`（12 用例渲染 4 页）、`BrowserPanel.test.tsx`（15 用例巨型组件树）、`plugins-api.test.ts:157-159`（真实 1ms 轮询） |
| 4 | **先验证** `vitest.config.ts:19` 的 `../packages/ui-contract/src/**/*.test.ts` 是否真的被收集 | `desktop/vitest.config.ts` | 上跳 glob 可能静默失效 → CI 会"绿"但少跑 8 个用例；落地前用 `npx vitest list` 核对文件数应为 28、用例 210，若不符改用独立 project |
| 5 | **不加** `needs: desktop` 到 `desktop-tauri` | `ci.yml:145` | 保留并行；把两个 job 都设为分支保护必需项即可形成门禁，避免 Rust 信号被前端测试掩盖 |
| 6 | 更新过期事实 | `docs/quality/test-baseline.md:11`（仍写 "102 passed"）、`docs/roadmap/b3-07-desktop-ui.md:17,55` | 文档不得与 CI 事实相反 |
| 7 | 可选：新增 `desktop/tsconfig.test.json` 让测试也过类型检查 | `desktop/` | 不改 `tsconfig.json`，避免影响 `vite build` |
| 8 | 可选：Makefile 增加 `desktop-test` target | `Makefile` | 当前 Makefile 完全没有桌面入口；非 CI 落地必要条件 |

已知护栏（接 CI 后会变红，属设计意图）：`dispatch.test.ts:13-15` 断言视图集合完全相等且会加载全部 56 个页面；`style-guard.test.ts:34-40` 要求 `mount.css` 逐字符等于 `#root { display: contents; }`；`style-guard.test.ts:30-32` 要求 `app/` 下只允许一个 CSS 文件。

---

## 4. 第四阶段结论与下一步

**已定案**：五大 Workspace 映射（56 视图全覆盖）、导航与命令面板规格、Shell 三段结构、Layout Schema 接入四步、API 客户端退役路径、无库依赖的 Query Cache 方案、统一事件适配器、localStorage canonical 决策与四步修复、CI 接入八项清单。

**需在 B3-07-02/03 实现时验证的开放项**：
1. `vitest.config.ts:19` 上跳 include 的实际收集数（决定 CI 门禁是否真实）。
2. Layout Schema 的持久化归属（本地 vs `/layout-gallery`）需与后端确认是否已有读写端点可用；本方案默认本地。
3. `ChangeReviewEventProvider` 共享一条事件流后，Session/Trace 的一致性语义需补测试。
4. Inspector 启用后，Monaco 单例争用（`editor.ts:105-110`）是否会在 Inspector 内出现第二个编辑宿主——按既有约束，Inspector 只读展示一律原生渲染，不复用 Monaco。
