# IPX 产品信息架构与专业工作台实施规格（第二轮）

更新日期：2026-11-30
状态：已批准并实施（2026-11-30）
上位设计：`docs/design/IPX-PRODUCT-DESIGN-SYSTEM.md`（v1.0，已批准）
前序规格：`docs/specs/ipx-ui-redesign/spec.md`（第一轮视觉重构，已完成；本规格只取代其 §7 导航分组，不回退其视觉成果）

## 1. 目标

把已批准的产品设计系统落到 Web 与 Desktop 的真实界面：

1. Web 导航从 4 组 21 视图重组为七组目标导航（01 Workspace … 07 Administration），现有 21 个视图全部保留并映射。
2. 建立 `Implemented / Partial / Planned` 能力状态体系：`CapabilityBadge` + `BoundaryNote`，未实现能力不伪装可用。
3. 新增五个专业工作台的真实界面：Workspace（Projects/Tasks/Activity）、Knowledge Studio（已有知识库 + 记忆 + 规划页）、Agent Studio（Harness 注册表）、Execution Observatory（Runs/Traces/Costs/Evaluations）、Governance Center（Policies/Audit）。
4. 所有新增页面只调用现有后端 API；不修改数据库、路由或业务逻辑。
5. Desktop 重组导航分组，保留 workspace / professional 双模式与全部 18 个视图、hash 路由和命令面板。

## 2. 非目标

- 不新增后端 API、迁移或表结构。
- 不为 Planned 能力（A2A、企业知识图谱、Experiments/Replay/Benchmark）制造可点击的假操作。
- 不重写已有的知识库、对话、数字员工、团队、工作流、审批、设备、设置页面；只改导航入口与必要的页头。
- 不引入新的 UI 依赖、暗色主题、国际化。
- 不删除任何现有视图、按钮或路由。

## 3. 已确认决策

| 决策 | 结论 |
| --- | --- |
| 导航分组 | 固定七组，见 §4.1；现有 21 视图全部映射 |
| 能力状态 | `Implemented` 无徽标；`Partial` 显示「部分可用」+ 边界说明；`Planned` 显示「规划中」+ 只读说明 |
| Planned 页面 | 只出现在导航中作为说明页，无提交/保存/执行按钮，不伪造数据 |
| Web 与 Desktop 边界 | Web 管协作与管理；Harness 创建/编辑只在 Desktop；Web Harness 页只读并明确指向 Desktop |
| 状态文案 | 新页面的所有枚举通过 `web/src/lib/status.ts` 映射为中文；不直接渲染原始枚举 |
| 数据来源 | 只使用现有 API：projects/tasks/inbox/runs/traces/costs/evaluation/harnesses/autonomy/audit-logs |
| 无持久化能力 | Evaluations 明确标注「结果不保存」；Experiments 为规划页 |
| 设计 token | 只使用 `--ipx-*`；新增 CSS 不得出现硬编码颜色、渐变、静态阴影 |

## 4. 信息架构

### 4.1 Web 七组导航（34 项，含 13 个新增）

```text
01 Workspace 工作台
   home 总览
   chat AI 对话
   projects 项目（新，Partial）
   tasks 任务（新，Partial）
   collaborations 协作运行
   activity 活动（新，Partial）
   artifacts 交付产物

02 Intelligence 知识与上下文
   workspace 知识库
   memory 上下文与记忆
   graph 知识图谱（新，Planned）
   skills 技能中心
   intelligence 每日情报

03 Agents 智能体
   employees Agent 注册表
   teams Agent 团队
   harnesses Harness 注册表（新，Web 只读）
   agent-workspaces Agent 工作区

04 Orchestration 编排
   workflows 工作流
   automations 自动化（新，Partial，管理员）
   approvals 审批中心

05 Observability 可观测性
   runs 运行与 Trace（新，Partial）
   monitor 运行监控
   costs Token 与成本（新，Partial）
   evaluations 评估（新，Partial）
   experiments 实验（新，Planned）

06 Integrations 集成
   datasources 数据源
   market MCP 工具
   a2a A2A（新，Planned）
   integrations 外部系统
   devices 本地设备

07 Administration 管理
   settings 系统设置
   policies 策略与安全（新，Partial）
   audit 审计日志（新，Partial，管理员）
   templates 模板管理
   plugins 插件管理
```

现有 21 视图映射核对：home、chat、employees、teams、collaborations、workspace、agent-workspaces、artifacts、datasources、workflows、memory、skills、market、approvals、devices、monitor、integrations、templates、plugins、intelligence、settings 全部保留。

### 4.2 Desktop 导航（保留双模式与全部视图）

- Workspace：工作（dashboard、inbox、chat、tasks）、知识与 Agent（agents、knowledge）。
- Professional：概览（more）、Agent（agents、harnesses、models、skills）、执行（tasks、teams、inbox、approvals）、编排（workflows）、集成（mcp、devices）、观测（monitor）、工作台（workspace）。
- 所有 `ViewName`、hash slug、`MODE_DEFAULT_VIEW`、`ADMIN_VIEWS` 不变。

## 5. 页面契约

### 5.1 Projects（Partial）

文件：`web/src/components/Projects.tsx`
API：`GET /api/projects`、`GET /api/projects/{id}`、`GET /api/projects/{id}/members`、`POST /api/projects`
- 表格列：项目、标识、状态、任务数、更新时间。
- 选中行右侧/下方详情：描述、成员、状态、时间；任务计数来自 `GET /api/tasks?project_id=`。
- 新建项目仅管理员可见（API 要求 admin）；无删除/编辑 API，不提供按钮。
- 边界说明：项目成员管理、运行/交付物关联未提供界面。

### 5.2 Tasks（Partial）

文件：`web/src/components/Tasks.tsx`
API：`GET /api/tasks`、`POST /api/tasks`、`GET /api/tasks/{id}`、`PATCH /api/tasks/{id}`、`GET /api/users`、`GET /api/projects`
- 过滤：项目、状态；表格列：任务、项目、状态、优先级、负责人、更新时间。
- 新建：项目、标题、描述、优先级、负责人。
- 详情：描述、依赖/Agent 分派/关联运行（只读展示 API 返回），状态与优先级可修改。
- 状态中文映射：open 待开始、in_progress 进行中、blocked 受阻、done 已完成、cancelled 已取消。
- 边界说明：任务依赖与 Agent 分派 API 已存在，本轮不提供编辑界面。

### 5.3 Activity（Partial）

文件：`web/src/components/Activity.tsx`
API：`GET /api/inbox`、`GET /api/runs?limit=10`
- 三个分区：待审批、等待确认、近期失败；显示计数、标题、副标题、时间。
- 动作：审批项跳转「审批中心」；运行项跳转「运行与 Trace」（`focusRunId`）。
- 边界说明：活动流只聚合收件箱与运行，不含文档/成员变更事件。

### 5.4 Harness Registry（Web 只读）

文件：`web/src/components/HarnessRegistry.tsx`
API：`GET /api/harnesses`、`GET /api/harnesses/{id}/health`
- 表格：名称、类型（native / ipx-jsonl / ACP）、版本、默认模型、能力、状态、更新时间。
- 选中详情：能力列表、配置（只读 JSON）、健康检查按钮。
- 明确提示：创建、编辑、external `read_only` 配置在 IPX Desktop 的 Harness Center 完成；Web 不提供写入。

### 5.5 Automations（Partial，管理员）

文件：`web/src/components/Automations.tsx`
API：`GET/POST /api/autonomy/schedules`、`PATCH/DELETE /api/autonomy/schedules/{id}`、`POST /api/autonomy/schedules/{id}/run`、`GET /api/agents`、知识库由 App 传入
- 表格：名称、Agent、知识库、间隔、状态、最近运行、下次运行。
- 新建/编辑：名称、Agent、知识库、问题、间隔秒、启用、最大风险级别、允许工具（逗号分隔）。
- 操作：启用/停用、立即运行、删除（二次确认）。
- 边界说明：调度执行依赖服务端 worker；页面只管理调度定义与触发。

### 5.6 Runs & Traces（Partial）

文件：`web/src/components/RunsObservatory.tsx`
API：`GET /api/runs`、`GET /api/runs/{id}`、`GET /api/runs/{id}/events?format=json`、`GET /api/runs/{id}/traces`、`GET /api/traces/{id}/spans`
- 左栏：运行列表（状态、类型、创建时间、Token、成本），支持 kind/status 过滤。
- 右栏页签：
  - 概览：状态、时间、问题/回答/错误、Token、成本。
  - 事件：按 sequence 时间线，展开 payload JSON。
  - Trace：Trace 列表 + 选中后 Span 瀑布（层级缩进、时长条、错误高亮）。
  - 成本：该运行的 `cost_entries`。
- 空态区分：没有运行、没有事件、没有 Trace（说明 V057 已落库但并非所有运行时写入 Span）。
- 支持 `focusRunId` 从 Activity 跳入并自动选中。

### 5.7 Token & Cost（Partial）

文件：`web/src/components/CostsObservatory.tsx`
API：`GET /api/costs`、`GET /api/costs/summary?group_by=`、`GET /api/budgets`、`GET /api/model-prices`
- 汇总切换：按模型 / 项目 / 运行；表格显示 key、金额、条目数。
- 明细：成本条目（类型、数量、单价、金额、币种、计算状态、时间）。
- 预算：限额、币种、周期、警告阈值、状态。
- 价格目录只读展示。
- 边界说明：价格与预算写接口已存在，本轮不提供编辑；成本口径以服务端 ledger 为准。

### 5.8 Evaluations（Partial，无持久化）

文件：`web/src/components/Evaluations.tsx`
API：`POST /api/evaluations/run`
- 表单：样本 JSON（默认模板）、k 值、可选阈值 JSON。
- 结果：passed、样本数、指标表（recall/precision/mrr/ndcg/faithfulness/tool_accuracy/latency_p95_ms）、失败原因。
- 明确提示：评估 API 无状态，结果不保存；对比、实验集与历史记录未实现（Experiments 规划中）。

### 5.9 Experiments / Knowledge Graph / A2A（Planned）

文件：`web/src/components/PlannedPages.tsx`
- 三个只读说明页，包含：能力当前状态、依赖的数据契约、已有替代能力入口、明确「当前不可用」。
- Knowledge Graph：说明文档级关系图已在知识库文档详情提供，企业级图谱查询未提供，提供「打开知识库」按钮。
- A2A：说明无路由与表结构，不提供任何提交按钮。
- Experiments：说明依赖评估结果持久化与样本集管理，提供「打开评估」按钮（只读单次评估可用）。

### 5.10 Policies & Security（Partial）

文件：`web/src/components/Policies.tsx`
- 只读盘点现有 Guard 能力：租户隔离、RBAC、文档 ACL、工具审批、运行权限模式、审计记录。
- 提供跳转：审批中心、系统设置、审计日志。
- 明确边界：策略编辑器、ABAC、策略 Diff 未提供，不渲染假表单。

### 5.11 Audit Logs（Partial，管理员）

文件：`web/src/components/AuditLogs.tsx`
API：`GET /api/audit-logs?limit=200`
- 表格：时间、操作、资源类型、资源 ID、用户、详情（可展开 JSON）。
- 客户端过滤：操作/资源类型/用户关键词。
- 非管理员显示权限说明，不请求接口。

## 6. 共享组件与基础设施

### 6.1 `web/src/components/ui.tsx`

- `PageHeader` 增加可选 `badge?: ReactNode`，渲染在标题右侧。
- 新增 `CapabilityBadge({ state, detail? })`：`implemented | partial | planned` → 已实现 / 部分可用 / 规划中；文字 + 中性样式。
- 新增 `BoundaryNote({ title, children })`：Partial 页面首屏边界说明。
- 新增 `DataTable` 不引入泛型组件；各页面使用统一 `.ipx-table` 语义与现有 `EmptyState`。
- 新增 `Tabs` 轻量组件（按钮 + `aria-selected`），用于 Runs 详情。
- 新增 `JsonBlock`（折叠 `<details>`）用于事件/配置/审计详情。

### 6.2 `web/src/lib/status.ts`（新）

导出 `statusLabel(kind, value)` 或分映射：
- runStatus、taskStatus、taskPriority、approvalStatus、severity、harnessKind、scheduleStatus、costStatus。
- 所有新页面必须使用；未知值回退为「未知」。

### 6.3 `web/src/types.ts`

新增：`Project`、`ProjectMember`、`TaskItem`、`TaskDetail`、`InboxItem`、`InboxResponse`、`ExecutionRun`、`RunEvent`、`RunTrace`、`RunSpan`、`CostEntry`、`CostSummary`、`Budget`、`ModelPrice`、`EvaluationReport`、`HarnessInfo`。

### 6.4 `web/src/api.ts`

新增：
`projects()`、`project(id)`、`projectMembers(id)`、`createProject(input)`、
`tasks(filter)`、`task(id)`、`createTask(input)`、`updateTask(id, input)`、
`inbox()`、`harnesses()`、`harnessHealth(id)`、
`runs(filter)`、`run(id)`、`runEvents(id)`、`runTraces(id)`、`traceSpans(traceId)`、
`costs(filter)`、`costSummary(groupBy)`、`budgets()`、`modelPrices()`、
`runEvaluation(input)`。
（`auditLogs`、`agentSchedules`、`knowledgeBases`、`agents` 已存在。）

### 6.5 CSS

- `web/src/styles/ui.css`：新增 `.ipx-capability`、`.ipx-boundary`、`.ipx-button`、`.ipx-table`、`.ipx-tabs`、`.ipx-json`。
- 新增 `web/src/styles/product.css`：`.ipx-split`、`.ipx-detail-panel`、`.ipx-timeline`、`.ipx-waterfall`、`.ipx-filter-bar`、`.ipx-form-grid`、`.ipx-kv`、`.ipx-table-wrap`。
- `web/src/main.tsx` 在 `ui.css` 之后导入 `product.css`。
- 只使用 `--ipx-*`；无渐变、无静态阴影、无硬编码颜色。

### 6.6 `web/src/App.tsx`

- `View` 联合类型增加 13 个新视图。
- `NAV`、`NAV_GROUPS` 按 §4.1 重写；`ADMIN_VIEWS` 增加 `automations`、`audit`、`policies`（`costs` 对普通用户开放只读汇总？预算与全租户成本仅管理员，页面自行处理：`costs` 加入 ADMIN_VIEWS）。
- `HEADINGS` 补 13 项。
- 渲染分支接入新组件；`Activity` 跳转 `runs` 时传入 `focusRunId`；`Knowledge Graph` 跳转 `workspace`。
- 不改变 `NAVIGATE_EVENT`、`NEW_CONVERSATION_EVENT`、登录与权限流程。

### 6.7 `desktop/src/modes.ts`

只重组 `MODES` 分组与顺序；不新增/删除 `ViewName`，不改 `router.ts`、`main.ts`。

## 7. 验证与验收

### 7.1 静态检查

- `cd web && npm run typecheck && npm run build`
- `cd desktop && npm run typecheck && npm run build`
- `python3 scripts/sync_design_tokens.py --check`
- 新文件 grep：不得出现 `linear-gradient`、`radial-gradient`、静态 `box-shadow`（`--ipx-shadow-overlay` 除外）、硬编码 `#` 颜色。
- `git diff --stat` 确认只改 `web/`、`desktop/src/modes.ts`、`docs/`；后端零改动。

### 7.2 运行验证（现有测试账户）

- 账户：tenant `ipx-ui-audit-e095ac02` / `ui-audit@ipx.local` / `UiAuditPass12345`。
- 使用 `playwright-core` 临时脚本（放 `/tmp`，验收后删除）访问 `http://localhost:5173`：
  - 七组导航逐项可达；34 个入口无空白页。
  - 新页面在 1440×900、1024×768、390×844 无横向溢出。
  - Console error 为 0；失败请求仅允许「无数据」类 404/空列表。
  - Projects/Tasks 创建与状态修改真实写入；Evaluations 运行真实返回；Planned 页面无可提交控件。
- 运行 `node scripts/ui_snapshot.mjs` 确认原有 21 视图无回归（如脚本仍可用）。
- Desktop：`npm run typecheck` 后浏览器/ Tauri 窗口检查两模式分组，全部路由可切换。

### 7.3 验收清单

- [ ] 七组导航与 §4.1 完全一致，现有 21 视图全部保留。
- [ ] 每个 Partial 页面首屏有边界说明；每个 Planned 页面无可提交控件。
- [ ] 新页面状态全部中文，无 `running / failed / waiting_review` 原始枚举。
- [ ] 无渐变、无装饰图标、无假数据图表、无卡片套卡片。
- [ ] 键盘可达、焦点可见、空/加载/错误态均有说明。
- [ ] Web/Desktop typecheck + build 通过。
- [ ] `docs/progress.md` 记录本轮；设计文档能力矩阵与实现状态同步。

## 8. 风险与回滚

| 风险 | 缓解 |
| --- | --- |
| 34 项导航过长 | 七组分组 + 折叠侧栏；390 宽度使用抽屉 |
| 为 Partial 页面误加假交互 | 统一 `BoundaryNote` + 验收列出控件清单 |
| Trace/Cost 数据为空导致页面像坏掉 | 空态明确区分「无数据」与「未接入」 |
| 新页面 CSS 污染旧页面 | 独立 `product.css`，类名 `ipx-*`，不改旧类 |
| Desktop 分组调整破坏路由 | 只改 `modes.ts`，不动 `router.ts`；逐路由切换验证 |

回滚：全部为前端与文档改动，可按文件回退；不涉及数据迁移。

## 9. 批准

需要用户确认本规格后开始实施。批准即表示：
1. 接受七组导航与 13 个新增视图；
2. 接受 Planned 页面只读、Partial 页面显式标注；
3. 接受不新增后端 API，Harness 写操作留在 Desktop。
