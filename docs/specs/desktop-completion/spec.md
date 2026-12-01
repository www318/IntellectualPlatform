# Desktop 功能补全规格（对齐 Web 34 视图）

- 状态：已实现（2026-11-30，构建通过，Playwright 20 条专业路由 + 4 条工作区路由 console error=0）
- 范围：`desktop/` 桌面客户端；不改后端、不改 Web、不新增依赖
- 目标：把 Web 已有、Desktop 缺失的 20 个视图完整接入，达到同能力（同 API、同操作、同权限边界），保留现有 herdr 风格浅色布局与 256px 侧栏
- 非目标：像素级复刻 Web；不新增后端路由；不实现 Web 自身标注为“规划中”的功能；不做侧栏平面标记/视觉重构（此前已按用户要求回退侧栏）

## 1. 当前差距

Desktop 现有 18 个 `ViewName`：dashboard、chat、tasks、task-detail、workspace（代码工作台）、inbox、teams、models、agents、knowledge、more、harnesses、mcp、skills、workflows、devices、approvals、monitor。

缺少 20 个 Web 视图：

| 批次 | 视图 | Web 数据来源 / 操作 |
| --- | --- | --- |
| 业务 | projects | `/projects` 列表/详情/成员、创建项目、项目任务增改 |
| 业务 | artifacts | `/artifacts` 列表/详情/版本/事件/下载、发布文件、发新版本（multipart） |
| 业务 | collaborations | `/collaborations` 列表/详情/创建、任务 start/complete/fail、ACCEPT/REVISE 评审 |
| 业务 | activity | 组合现有 `agentRuns` + `inbox` 时间线 |
| 知识与数据 | memory | `/context/facts`、`/context/entities`、别名、实体合并 |
| 知识与数据 | graph | Web 为规划页：静态说明 + 跳转知识库 |
| 知识与数据 | datasources | `/data-sources` CRUD、同步、同步历史 |
| 知识与数据 | intelligence | `/intelligence/daily` 只读日报 |
| Agent/执行 | agent-workspaces | `/workspaces` CRUD、文件浏览/读写、快照/恢复 |
| Agent/执行 | automations | `/agent-schedules` CRUD、立即运行；依赖 agents+kbs |
| 观测 | costs | `/costs`、`/costs/summary`、`/budgets`、`/model-prices`、项目列表 |
| 观测 | evaluations | `POST /evaluations/run` 无状态评估并展示报告 |
| 观测 | experiments | Web 为规划页：静态说明 + 跳转评估 |
| 集成 | a2a | Web 为规划页：静态说明 + 跳转 Agent 团队 |
| 集成 | integrations | OAuth 连接 CRUD/授权/刷新、飞书群绑定、飞书身份映射、上下文规范 CRUD |
| 治理 | settings | `/organizations`、`/users`、`/agent-delegations`、`/learning/candidates` 评审 |
| 治理 | policies | Web 为静态能力盘点（Guard 现状 + 跳转），无写操作 |
| 治理 | audit | `/audit-logs` + 用户映射，客户端筛选 |
| 治理 | templates | `/templates` 列表/创建/删除 |
| 治理 | plugins | `/plugins` 列表/注册/启停/删除 |

规划型页面（graph、experiments、a2a、policies）按 Web 当前真实行为实现为“能力边界说明 + 现有入口跳转”，不伪造表单。

## 2. 新文件

### 2.1 `desktop/src/types.ts`（追加）

追加与 Web 对齐的实体类型（字段以 `web/src/types.ts` 为准，只取桌面用到的）：

- 项目：`Project`、`ProjectMember`、`TaskItem`、`TaskDetail`
- 交付物：`Artifact`、`ArtifactDetail`、`ArtifactVersion`、`ArtifactEvent`、`ArtifactDownload`
- 协作：`CollaborationRunSummary`、`CollaborationRun`、`CollaborationTask`、`CollaborationTaskSpec`、`CollaborationMessage`
- 上下文：`ContextFact`、`ContextEvidence`、`ContextEntity`、`ContextConvention`
- 数据源：`DataSource`、`DataSourceRun`（保留现有 `DataSourceItem` 给 monitor，不复用不改名）
- 智能：`DailyIntelligence`
- 工作区：`AgentWorkspace`、`WorkspaceEntry`、`WorkspaceListing`、`WorkspaceFileContent`、`WorkspaceWriteResult`
- 自动化：`AgentSchedule`、`AgentDelegation`
- 观测：`CostEntry`、`CostSummary`、`Budget`、`ModelPrice`、`EvaluationReport`
- 集成：`OAuthConnection`、`FeishuChatBinding`、`FeishuUserMapping`
- 治理：`Organization`、`AuditLog`、`TemplateItem`、`PluginItem`

### 2.2 `desktop/src/api.ts`（扩展）

1. `RequestOptions` 增加 `form?: FormData`；存在 `form` 时直接作为 body，不设置 `Content-Type`（浏览器自动带 boundary）。
2. 新增方法（命名与 Web 对齐；不改现有方法）：

```
projects(limit=50), project(id), projectMembers(id), createProject(input)
projectTasks({project_id?, status?, limit?}), createProjectTask(input), updateProjectTask(id, input)
artifacts(artifactKey?), artifact(id), artifactDownload(id)
publishArtifact(file, input), publishArtifactVersion(id, file, input)
collaborations(limit=50), collaboration(runId), createCollaboration(input)
startCollaborationTask(runId, taskId), completeCollaborationTask(runId, taskId, result), failCollaborationTask(runId, taskId, error)
reviewCollaboration(runId, {verdict, feedback})
contextFacts({entity?, predicate?, as_of?, limit?}), contextEntities(q?, limit?), addEntityAlias(entityId, alias), mergeEntity(entityId, sourceEntityId)
createDataSource(input), updateDataSource(id, input), deleteDataSource(id), syncDataSource(id), queueDataSourceSync(id), dataSourceRuns(id, limit=20)
dailyIntelligence(date?)
workspaces(), createWorkspace(input), workspaceFiles(id, path?), readWorkspaceFile(id, path, maxBytes?), writeWorkspaceFile(id, input), deleteWorkspace(id), snapshotWorkspace(id, upload?), restoreWorkspace(id)
agentSchedules(), createAgentSchedule(input), updateAgentSchedule(id, input), deleteAgentSchedule(id), runAgentScheduleNow(id), agentDelegations(limit=50)
costs(filter), costSummary(groupBy), budgets(), modelPrices(), runEvaluation(input)
oauthConnections(), createOAuthConnection(input), deleteOAuthConnection(id), oauthAuthorizeUrl(id, redirectUri), refreshOAuthConnection(id)
feishuChatBindings(), bindFeishuChat(input), unbindFeishuChat(chatId), feishuUserMappings(), mapFeishuUser(input), unmapFeishuUser(openId)
contextConventions(includeArchived?), createContextConvention(input), updateContextConvention(id, input), deleteContextConvention(id)
users(), organizations(), createOrganization(name), auditLogs(limit=100)
templates(), createTemplate(input), deleteTemplate(id)
plugins(), registerPlugin(input), updatePlugin(id, input), deletePlugin(id)
```

### 2.3 `desktop/src/pages.ts`（新增，全部新视图的控制器）

职责：持有新视图状态、加载数据、渲染、事件分发；避免继续膨胀 `main.ts`。

导出：

```ts
export const EXTRA_VIEWS: readonly ViewName[]           // 20 个
export function initPages(opts: {
  paint: () => void;                                    // main 提供强制重绘
  toast: (message: string, kind?: "info" | "error") => void;
  canManage: () => boolean;                             // 管理员判定
  navigate: (view: ViewName) => void;
}): void
export function renderPage(view: ViewName): string | null
export async function loadPage(view: ViewName): Promise<void>
export function handlePageClick(target: HTMLElement): boolean
export async function handlePageSubmit(form: HTMLFormElement): Promise<boolean>
```

状态（`const pageState`，按视图分桶，字段统一含 `loading/error/busy`）：

```ts
projects:        { list, selectedId, detail, members, tasks, loading, error, busy, formOpen }
artifacts:       { list, selectedId, detail, loading, error, busy, formOpen }
collaborations:  { list, selectedId, detail, loading, error, busy, formOpen }
activity:        { runs, inboxItems, loading, error, filter }
memory:          { facts, entities, query, loading, error, busy }
datasources:     { list, kbs, selectedId, runs, loading, error, busy, formOpen, editingId }
intelligence:    { report, date, loading, error }
workspaces:      { list, selectedId, listing, path, file, loading, error, busy, fileSaving }
automations:     { list, agents, kbs, loading, error, busy, formOpen, editingId }
costs:           { summary, entries, budgets, prices, groupBy, loading, error }
evaluations:     { report, busy, error }
integrations:    { tab, oauth, bindings, mappings, conventions, kbs, users, departments, loading, error, busy }
settings:        { tab, organizations, users, delegations, candidates, loading, error, busy }
audit:           { logs, users, action, resource, loading, error }
templates:       { list, loading, error, busy, formOpen }
plugins:         { list, loading, error, busy, formOpen }
```

事件约定（新视图统一）：

- 点击：`data-ep-action="<动作>"`，可带 `data-ep-id`、`data-ep-id2`
- 表单：`data-ep-form="<表单名>"`；提交由 `handlePageSubmit` 分发
- 刷新：`data-ep-refresh`
- 跳转：复用现有 `data-nav="<view>"`

每个写操作成功后 `toast` + 重新加载该视图 + `paint()`；失败展示 `error` 与 toast，不清空现有数据。

### 2.4 `desktop/src/views/enterprise.ts`（新增，纯渲染）

导出 20 个渲染函数，输入为对应状态切片 + `isAdmin`：

```ts
renderProjects, renderArtifacts, renderCollaborations, renderActivity,
renderMemory, renderGraphPlan, renderDatasources, renderIntelligence,
renderAgentWorkspaces, renderAutomations, renderCosts, renderEvaluations,
renderExperimentsPlan, renderA2APlan, renderIntegrations, renderSettings,
renderPolicies, renderAudit, renderTemplates, renderPlugins
```

复用现有组件类：`page-head`、`stat-row`、`tabs/tab`、`panel`、`trow`、`emptyState`、`statusChip`、`fmtTime`，并新增少量样式。

各页最小功能集：

- **projects**：左列表（搜索/状态）+ 右详情；新建项目；详情内成员表、任务表、内联建任务、任务状态切换。无项目时引导创建。
- **artifacts**：列表（按 artifact_key 筛选）+ 详情（元数据、版本、事件）；上传发布（`input[type=file]` + 名称/键/类型）；对选中产物发新版本；下载（优先 `window.open(download_url)`，失败则 `a.click()`）。
- **collaborations**：列表 + 详情（目标、修订轮次、任务图、消息）；创建表单（objective、max_revisions、任务行、Agent 行）；任务开始/完成（JSON 结果）/失败（原因）；评审 ACCEPT/REVISE + 反馈。
- **activity**：Agent 运行 + Inbox 合并按时间倒序，类型筛选，点击运行进入 `task-detail`，点击审批进入 `inbox`。
- **memory**：查询输入（实体/谓词）、事实表（主体-谓词-客体、置信度、有效期、证据数）、实体表（别名、类型）；新增别名、合并实体（二次确认）。
- **graph**：规划页，说明文档级关系图在知识库内，按钮跳 `knowledge`。
- **datasources**：列表（状态/上次同步）+ 新建/编辑（名称、kind、knowledge_base、config JSON、sync_mode、schedule）+ 删除确认 + 立即同步 + 排队同步 + 最近运行历史。
- **intelligence**：日期选择 + 指标卡（Agent/工作流/Token/成本/新增文档）+ Top Agent + 决策列表；无数据的空态。
- **agent-workspaces**：工作区列表 + 新建 + 删除确认；目录浏览（面包屑、进入目录）；文件读取（截断提示）、编辑保存、快照、恢复。
- **automations**：调度列表（启停、下次/上次运行、错误）+ 新建/编辑（agent、kb、问题、间隔、允许工具、最高风险）+ 立即运行 + 删除。
- **costs**：分组切换（project/model/execution）汇总卡与条目表 + 预算表 + 模型价格表；只读。
- **evaluations**：samples JSON、k、thresholds JSON 表单；提交后展示 passed、metrics、failures、sample_count；JSON 校验错误就地提示。
- **experiments**：规划页，跳 `evaluations`。
- **a2a**：规划页，跳 `teams`。
- **integrations**：四个 Tab——OAuth 连接（建/删/授权/刷新）、飞书群绑定（绑定/解绑）、飞书身份映射（映射/解除）、上下文规范（建/改/删/归档）；下拉依赖 kbs/users/departments。
- **settings**：四个 Tab——组织（列表/创建 + 成员 users 表）、Agent 委派记录、经验候选（列表/评估/批准/驳回/从运行创建）、我的会话信息（只读）。
- **policies**：静态能力盘点表（租户隔离、RBAC、文档 ACL、工具审批、运行权限、自动化限制、审计）+ 对应跳转；明确“策略编辑器未提供”。
- **audit**：日志表（时间、用户、动作、资源、详情展开）；按动作/资源类型/用户筛选（客户端）。
- **templates**：列表 + 新建（name/kind/description/definition JSON）+ 删除。
- **plugins**：列表 + 注册（name/key/kind/version/description/config JSON）+ 启停 + 删除。

非管理员访问受限视图（datasources、automations、costs、integrations、settings、policies、audit、templates、plugins）显示权限说明，不发起写请求。

### 2.5 `desktop/src/router.ts`

- `ViewName` 追加上述 20 个。
- 工作区模式 slug：`projects|artifacts|collaborations|activity`（业务核心）+ 现有。
- 专业模式 slug：全部 20 个 + 现有；`knowledge` 也加入专业模式（Web 知识工作台需要）。
- 反向表同步；`modeForView`：业务 4 视图返回 `null`（双模式都有），其余新视图返回 `professional`。
- `ADMIN_VIEWS` 追加 `datasources|automations|costs|integrations|settings|policies|audit|templates|plugins`（供权限提示与现有管理分组复用）。

### 2.6 `desktop/src/modes.ts`

保持现有视觉与结构，只增分组/条目（不加平面标记）：

- Workspace：`工作`（工作台/需要你/AI 对话/任务）、`业务`（项目/交付产物/协作运行/活动）、`知识与 Agent`（知识库/Agent）。
- Professional：`概览`、`业务`（项目/交付产物/协作运行/活动）、`知识`（知识库/上下文与记忆/知识图谱/每日情报）、`Agent`（Harness/注册表/模型/Skills/团队/Agent 工作区）、`执行`（运行记录/需要你/审批/自动化）、`编排`（工作流）、`集成`（工具与 MCP/数据源/A2A/外部系统/本地设备）、`观测`（运行监控/Token 与成本/评估/实验）、`治理`（系统设置/策略与安全/审计日志/模板管理/插件管理）、`工作台`（代码工作台）。
- 新增 20 个图标 SVG（沿用 24×24 stroke 风格）。

### 2.7 `desktop/index.html`

为 20 个新视图各加 `<section class="view" data-panel="<view>"></section>`。

### 2.8 `desktop/src/main.ts`（最小改动）

1. 引入 `EXTRA_VIEWS/initPages/loadPage/renderPage/handlePageClick/handlePageSubmit`。
2. `PANEL` 增加 20 个映射（view→同名 panel）。
3. `panelHtml` 的 `default` 改为先 `renderPage(state.view)`，为空再 `renderPlaceholder`。
4. `navigate()` 末尾：`if (EXTRA_VIEWS.includes(view)) void loadPage(view)`。
5. 在登录成功后调用 `initPages({ paint: () => paint(true, true), toast, canManage, navigate })`。
6. `paint(reuse=false, force=false)`：`force` 时忽略“已渲染”判断，强制重绘当前面板。
7. 全局 click 委托：在导航处理之后加 `if (handlePageClick(target)) return;`。
8. 全局 submit 委托：最前面 `if (await handlePageSubmit(form)) return;`。
9. 退出登录时清空 `pages` 状态（`resetPages()`，由 pages.ts 导出，可选调用）。

### 2.9 `desktop/src/enterprise.css`（新增）

只补充新视图所需：列表/详情双栏、宽表横向滚动、指标卡、JSON 编辑区、文件树与编辑器、规划页说明块、权限提示。颜色全部走 `tokens.css` 变量，保持浅色 herdr 风格；`main.ts` 在 `herdr.css` 之后导入。

## 3. 兼容与约束

- 现有 18 个视图的路由、行为、样式不变。
- 新增路由必须可被 `parseRoute` 与 `routeHash` 双向还原；非法 slug 仍回退默认视图。
- 所有请求走现有 `request()`（自动刷新令牌、401 处理）。
- 文件上传只通过 `FormData`；不引入第三方库。
- 规划型页面不展示可提交表单。
- 权限边界与 Web 一致：受限视图对非管理员只读提示。

## 4. 验证

1. `cd desktop && npm run build`（`tsc --noEmit` + `vite build`）必须通过。
2. `npm run typecheck` 单独通过。
3. Playwright（dev server `http://localhost:1420`，若需登录使用环境变量 `IPX_E2E_SLUG/IPX_E2E_EMAIL/IPX_E2E_PASSWORD`，缺失则记录 BLOCKED 不伪造）：
   - 逐一访问 `#/professional/{projects,artifacts,collaborations,activity,memory,graph,datasources,intelligence,agent-workspaces,automations,costs,evaluations,experiments,a2a,integrations,settings,policies,audit,templates,plugins}`，断言标题渲染、无 placeholder 面板、console error 为 0。
   - 工作区模式验证 `projects/artifacts/collaborations/activity` 可达。
   - 在数据可用时执行关键写操作：创建项目、发布产物、创建协作、创建数据源、创建自动化、创建模板、注册插件，并断言列表刷新。
   - 刷新页面后 hash 路由保持当前视图。
4. 结果以中文简报输出：通过项、阻塞项（凭据/后端不可用）、未覆盖项。

## 5. 验收标准

- 20 个视图全部出现在导航并可路由，双模式映射正确。
- 每个数据型视图使用真实 API，具备 loading / error / empty / busy 状态。
- 上表列出的创建、更新、删除、同步、运行、评审、下载等操作全部接通现有后端。
- Desktop 之外无代码改动（除本规格文档）。
- 构建通过，浏览器 console 无错误。
