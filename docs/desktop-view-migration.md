# IPX 桌面端视图迁移实施手册

更新日期：2026-12-02
适用目录：`desktop/`
目标：由维护者按本文把桌面端旧命令式页面完整迁移到 React/TSX，保留功能和视觉表现，最终移除旧页面状态、渲染器、事件代理与重复 API 入口。

## 1. 完成定义

一页只有满足以下条件才算迁移完成：

1. 路由由 `desktop/src/app/dispatch.ts` 注册 React 页面，路由刷新、深链、前进/后退均正常。
2. 页面结构用 JSX 表达；业务页面不通过 `dangerouslySetInnerHTML` 注入旧 renderer 输出。
3. 数据加载、筛选、表单、忙碌态、错误、空态和导航由组件或专用 Hook 管理。
4. 原功能、权限边界、API 请求、确认步骤、审计行为、键盘交互和可访问性没有丢失。
5. 请求、轮询、SSE、订阅、终端与编辑器资源在卸载时正确取消或释放；过期响应不能覆盖新页面状态。
6. 路由从旧 `EXTRA_VIEWS` 移除，且 `pages.ts` 不再包含该页的 state/load/render/click/submit 逻辑。
7. 旧 renderer 没有其他消费者后删除；有共享消费者时先迁移所有引用，再删除。
8. 构建通过，相关行为在 UI 或手动验收中核对，并更新本手册状态。

仅有 React 文件、但仍调用 `renderX()` 或旧 `pages.ts` 的页面属于“React 包装/混合”，不算完成。

## 2. 当前入口和状态管理

```text
index.html
  └─ src/app/main.tsx
      ├─ AuthProvider / 登录与会话恢复
      └─ App.tsx
          ├─ app/router.ts：hash 路由和导航
          ├─ app/dispatch.ts：React 页面注册表
          └─ app/shell/*：侧栏、状态栏、上下文区
```

旧扩展页仍通过以下兼容路径运行：

```text
App → dispatch → LegacyPage
  ├─ pages.ts: renderPage / loadPage
  ├─ pages.ts: handlePageClick / handlePageSubmit
  └─ views/*.ts: 旧 HTML 字符串 renderer
```

迁移时从 React 页面直接调用 `client`（`app/api.ts`）或可复用 Hook。不要给新页面加回 `pages.ts` 的全局状态或总事件代理。旧 `api.ts` 是旧页面当前使用的 API 门面；迁移页面时逐步把接口调用转换到 `client.request<T>()`，最终统一传输、认证和错误模型。

## 3. 代码位置

| 路径 | 职责 | 迁移时处理 |
| --- | --- | --- |
| `desktop/src/app/App.tsx` | 登录态门控、Shell 和页面装配 | 通常不写页面业务逻辑 |
| `desktop/src/app/router.ts`、`desktop/src/router.ts` | React hash 路由与路由类型/兼容映射 | 新路由或深链变化要同步更新与核验 |
| `desktop/src/app/dispatch.ts` | `PAGE_REGISTRY` 页面工厂和迁移分类 | React 页面完成后登记；移除已完成的 legacy 项 |
| `desktop/src/app/pages/` | React 页面组件 | 页面 UI、数据和具名交互状态 |
| `desktop/src/app/hooks/` | 可复用的浏览器/Tauri 生命周期 Hook | 共享逻辑放此处，避免页面间复制 |
| `desktop/src/app/api.ts` | React API client、SessionStore 和 token storage | React 页使用此处 client |
| `desktop/src/api.ts` | 旧页面 API 门面 | 页面全部迁完并确认无引用后再删除/合并 |
| `desktop/src/pages.ts` | 旧页面全局状态、请求、操作和总事件路由 | 逐页删空；不要一次盲目删除共享初始化 |
| `desktop/src/views/*.ts` | 旧 HTML 字符串 renderer | 页面 JSX 稳定且无引用后删除对应函数/文件 |
| `desktop/src/views/extra-views.ts` | 旧页面列表 | React 页面完成后移出；最后删除该清单 |
| `desktop/src/app/pages/LegacyPage.tsx` | 旧页面兼容宿主 | 所有 legacy 页面迁完后删除 |
| `desktop/src/style.css`、`enterprise.css` | 既有视觉规则 | 先复用现有类名；结构稳定后再清理真正无引用 CSS |
| `desktop/src-tauri/src/` | 桌面本机命令、工作区和凭据 | 前端迁移不能绕开现有路径边界和权限审计 |

## 4. 当前登记状态

`dispatch.ts` 当前登记 **42 个 React 路由**，全部由 `app/pages/*.tsx` 原生 JSX 页面承接；`EXTRA_VIEWS`、`LegacyPage`、`pages.ts` 与 `views/*.ts` 旧 renderer 已移除。

### 4.1 已迁移页面（全部）

| 分组 | 页面 |
| --- | --- |
| 对话与运行 | `workspace`、`first-session`、`tasks`、`task-detail`、`inbox`、`approvals`、`activity`、`agent-board`、`agent-timeline`、`teams` |
| Agent 与工具 | `agents`、`agent-internals`、`harnesses`、`mcp`、`models`、`skills`、`workflows`、`web-guidance`、`devices` |
| 知识与记忆 | `knowledge`、`memory`、`memory-internals`、`graph`、`intelligence` |
| 企业协作 | `projects`、`artifacts`、`collaborations`、`agent-workspaces` |
| 数据与集成 | `datasources`、`automations`、`integrations`、`im` |
| 治理与运营 | `costs`、`evaluations`、`experiments`、`a2a`、`audit`、`policies`、`settings`、`templates`、`plugins`、`monitor` |
| 导航 | `more` |

验收方式：`npm run build`、`npm run test -- --run` 通过；页面不引用 `views/*` 或 `pages.ts`，业务页面无 `dangerouslySetInnerHTML`（仅 `Sidebar`/`MorePage` 用可信静态图标常量渲染 SVG）。

### 4.2 迁移记录

- 2026-12-02：完成全部 42 个路由的原生 React 迁移，删除旧 renderer 注册表与兼容宿主。
- 保留的已知视觉/行为差异：`web-guidance` 正文由 Markdown HTML 改为纯文本段落；`devices` 运行时启停在浏览器预览中仍为说明性状态；`workspace` 的未接线工具栏项（切换目录、搜索、远端管理、AI 审阅等）保持原状。

## 5. 推荐顺序与依赖

采用“一页一个改动集”的顺序。每个页面完成并通过验收再进入下一页；不要并行改动同一文件。

### 阶段 A：迁移台账与基线

1. 当前仓库有未提交改动；先检查 `git status`，不要 reset、checkout 或覆盖其他人的变更。
2. 从 `dispatch.ts`、`EXTRA_VIEWS` 和 `pages.ts` 核对当前页面清单。本文件是指南，不是高于源码的事实来源。
3. 为每页列出旧 renderer、`pageState` 字段、`loadPage` 分支、click/submit action、API 方法、导航目标、角色限制和副作用。
4. 运行现有构建，记录基线错误。不要将既有无关错误归因于当前页面。

### 阶段 B：低风险静态页和轻量只读页

建议顺序：`agent-internals`、`memory-internals`、`graph`、`experiments`、`a2a`、`activity`（已完成）、`intelligence`。

静态文档优先改为 TSX 文档数据（标题、段落、表格、代码块、列表），用安全文本节点渲染；不要把旧 HTML 字符串直接包在 React 里。占位页继续明确标“规划/未实现”。

### 阶段 C：普通业务页

建议顺序：`projects`（已完成）、`artifacts`、`templates`、`plugins`、`collaborations`、`memory`、`evaluations`、`costs`、`audit`。

每个页面使用具名 React handler 和局部状态；操作成功后更新缓存或局部数据，避免无条件全页重载。先确保服务端权限校验存在，再做角色化 UI。

### 阶段 D：管理、集成和外部副作用

建议顺序：`datasources`、`automations`、`policies`、`settings`、`integrations`、`im`、`agent-workspaces`。

先画清每个外部动作状态机（idle → pending → success/error/cancelled）。OAuth、IM 配对和数据源凭据不能写入普通页面状态或日志；清理监听器和一次性 token。工作区路径操作只能使用已有 Tauri/API 安全接口。

### 阶段 E：移除旧 renderer 的混合页面

建议顺序：`MorePage`、`TasksPage`、`InboxPage`、`MonitorPage`、`ApprovalsPage`、`AgentsPage`、`ModelsPage`、`McpPage`、`HarnessesPage`、`WorkflowsPage`、`SkillsPage`、`KnowledgePage`、`AgentBoardPage`、`AgentTimelinePage`、`TeamsPage`、`FirstSessionPage`、`RunDetailPage`、`GuidancePage`、`WorkspacePage`。

优先处理文本型和列表型页面；工作区、运行详情、SSE/轮询页面放后。不要把页面复杂度集中到单个“大组件”，可拆 `components/` 和 `hooks/`，但类型与状态归页面所有。

### 阶段 F：统一与删除

1. 所有页面不再由 `LegacyPage` 承载后，移除 `EXTRA_VIEWS` 和旧 `pages.ts` 页面渲染/加载/事件函数。
2. 用 `rg` 查找每个旧 renderer/API/type 的引用；零引用后才删除。
3. 把有价值的 API 方法迁移到 `app/api.ts`/契约层，合并重复认证、刷新、错误处理逻辑。
4. 删除 `LegacyPage`、旧 `api.ts`、`enterprise.ts` 中页面 renderer、过渡 CSS 和迁移专用逻辑。
5. README 改为真实页面结构与权限说明；同步删掉过时架构描述。
6. 检查 Tauri capabilities、CSP、服务端权限和工作区审计没有因迁移变宽。

## 6. 每页执行模板

每一页都按下面的步骤完成：

1. **梳理旧行为**：阅读 renderer、状态初始化、load 分支、所有 action/form 分支、API 类型和导航目标；用表格记下“触发 → 请求/副作用 → 成功 → 失败 → 恢复”。
2. **建立页面组件**：在 `desktop/src/app/pages/<Name>Page.tsx` 创建页面，明确 props、领域类型、状态和错误呈现。页面身份由 router 提供，不在模块级保存选中状态。
3. **搬移请求**：统一用 `client.request<T>()`；query/path 参数编码；请求采用 `AbortController` 或 request sequence，切换选择/卸载时丢弃旧结果。
4. **搬移交互**：每个按钮/表单对应具名 handler。写操作显示 pending，阻止重复提交，失败保留用户输入并给出可理解错误；不可逆动作保留确认和后端审计。
5. **构建 JSX**：沿用已有 CSS token 和 class，不把 API 返回文本拼入 HTML。图标用项目现有图标方案；表单有 label、禁用态和键盘操作。
6. **注册新路由**：将页面添加到 `dispatch.ts`，从 `extra-views.ts` 删除。核对 App 的权限/登录门控和深链 ID 参数。
7. **切断旧路径**：删除本页 pageState、load/render/action/submit case 和旧类型导入。用 `rg` 证明没有孤立引用。
8. **验收**：按第 7 节逐项操作；更新台账为“已迁移”或标清剩余风险，不因编译通过就标完成。

## 7. 全局验收

### 7.1 构建与路由

```bash
cd desktop
npm run build
npm run test -- --run
```

检查路由注册无漏项/重复项，未知路由有明确回退；登录后刷新深链仍在原页，登出后私有页不会泄漏。

### 7.2 页面手动检查

至少检查常见桌面窗口和较窄窗口各一次：

- 初次加载、加载中、成功、有数据、空数据、API 500、断网、超时、手动刷新。
- 页面内每个筛选、按钮、表单、确认、详情跳转、返回、浏览器前进/后退。
- 慢请求期间快速切换记录/页面，确认旧响应不能覆盖新选择。
- 非管理员和管理员权限表现；后端拒绝写操作时 UI 能解释并保留上下文。
- 键盘焦点、Enter/Escape、读屏标签、禁用态和窄窗口布局。
- 外部副作用验证只用明确的开发/测试目标，不能在真实环境误触发。

### 7.3 本地启动

桌面前端默认请求 `http://localhost:18000`。先确认 API 健康：

```bash
curl -fsS http://127.0.0.1:18000/api/health
```

Compose 启动方式见 `docs/development/local-setup.md`。本地开发浏览器使用：

```bash
cd desktop && npm run dev -- --host 127.0.0.1
```

真实 Tauri 能力（文件、Git、终端、系统凭据）必须在桌面壳中验证：

```bash
cd desktop && npm run tauri dev
```

普通浏览器预览只能验证网页 UI；它无法替代 Tauri 本机命令测试。若 Docker 权限、API 导入或数据库阻塞，先记录阻塞并独立检查 UI，不要把空数据当成功数据验收。

## 8. 安全与质量要求

- 前端隐藏按钮不是安全边界；后端租户隔离、角色校验、所有权校验仍必须有效。
- 不把 token、密钥、OAuth code、IM pairing token 写入 console、URL、可持久化状态或错误 toast。
- 对用户/服务端文本使用 React 文本节点；确需 Markdown/HTML 时使用项目已有 sanitizer。
- 文件操作和 Git 操作继续走 Tauri workspace commands；不可用普通 fetch 绕过工作区根目录限制或审计。
- 停止 polling/SSE/event listeners/PTY/Monaco 资源。StrictMode 下 effect 可能重新挂载，初始化必须可重复且可清理。
- 网络失败不要自动清除有效 refresh token；提供重试或重新连接入口。
- 时间/金额展示需保持时区和精度；预算中的 unpriced 数据要保留其当前完整性提示。

## 9. 已知问题与启动阻塞

截至本文更新时间，桌面生产构建通过。上次启动 API 的尝试暴露两项环境问题：

- `localhost:18000` 无健康响应；端口由 Docker Desktop 占用，但 edge/API 不可达。
- Compose 命令在当前执行上下文无法连接 Docker daemon socket；本机 `make run` 又在 `services/api/routers/autonomy.py` 导入 `tool_policy.filter_tools` 时失败。

这不是 React 页面迁移的阻塞，但会阻止真实服务数据、登录后 API 和写入流程验收。恢复时先检查 Docker Desktop 与容器日志，再修复当前未提交代码中的导入错误；不要使用空数据截图作为完整验收。

## 10. 当前已知迁移债务

1. 页面层已完成；`desktop/src/api.ts` 仍被 `im.ts`、`pair.ts`、`review.ts`、`inspector.ts` 等非页面模块引用，后续可并入 `app/api.ts` 的统一会话/传输策略。
2. `desktop/src/inspector.ts`、`src/review.ts` 及其依赖的旧 UI 工具在页面迁移后已无入口消费，可在确认无动态引用后删除。
3. `WorkspacePage` 的部分工具栏项（切换目录、文件搜索、工具栏停靠、最近工作区、远端管理、AI 审阅、Blame/历史）在原实现中就没有状态或处理器，迁移后保持未接线，不应新增假交互。
4. `web-guidance` 正文当前以文本段落渲染（原为 sanitized Markdown HTML），如需恢复富文本样式应接入项目已有 sanitizer 后单独评估。
5. `desktop/src-tauri/src/workspace.rs` 职责较大；后续工作区功能不往该文件堆 UI 相关逻辑。
6. 路由测试现在校验真实 `PAGE_REGISTRY` 覆盖全部 `APP_VIEWS`，不再依赖迁移台账。

## 11. 维护本手册

每次合并一页后：更新“当前登记状态”的页面行、完成日期、验收方式和未解决项；重新核实扩展路由数量、renderer 引用和构建结果。手册是实施记录，所有数量必须由当前源码复核。
