# IPX 产品信息架构实施任务

状态：已完成（2026-11-30）
规格：[spec.md](spec.md)
上位设计：`docs/design/IPX-PRODUCT-DESIGN-SYSTEM.md`

## T1 共享原语与状态体系

- [x] `web/src/components/ui.tsx`：`PageHeader` 增加 `badge`；新增 `CapabilityBadge`、`BoundaryNote`、`Tabs`、`JsonBlock`
- [x] 新增 `web/src/lib/status.ts`：运行/任务/优先级/审批/风险/Harness/调度/成本状态中文映射
- [x] `web/src/styles/ui.css`：新增 `.ipx-capability`、`.ipx-boundary`、`.ipx-button`、`.ipx-table`、`.ipx-tabs`、`.ipx-json`
- [x] 新增 `web/src/styles/product.css`：split、detail、timeline、waterfall、filter-bar、form-grid、kv、table-wrap
- [x] `web/src/main.tsx`：在 `ui.css` 后导入 `product.css`
- [x] 验证：`cd web && npm run typecheck`

## T2 类型与 API 客户端

- [x] `web/src/types.ts`：新增 Project、ProjectMember、TaskItem、TaskDetail、InboxItem/Response、ExecutionRun、RunEvent、RunTrace、RunSpan、CostEntry、CostSummary、Budget、ModelPrice、EvaluationReport、HarnessInfo
- [x] `web/src/api.ts`：projects/project/projectMembers/createProject、tasks/task/createTask/updateTask、inbox、harnesses/harnessHealth、runs/run/runEvents/runTraces/traceSpans、costs/costSummary/budgets/modelPrices、runEvaluation
- [x] 所有新增请求复用现有 `request<T>`、认证与刷新逻辑，不改 API_BASE
- [x] 验证：`cd web && npm run typecheck`

## T3 Web 七组导航外壳

- [x] `web/src/App.tsx`：View 增加 projects/tasks/activity/graph/harnesses/automations/runs/costs/evaluations/experiments/a2a/policies/audit
- [x] `NAV` 与 `NAV_GROUPS` 重写为 §4.1 七组；现有 21 视图全部保留
- [x] `ADMIN_VIEWS` 增加 automations/costs/audit/policies；`HEADINGS` 补 13 项
- [x] 接入新页面组件；Activity → runs 传 `focusRunId`；Planned 页面的替代入口跳转
- [x] 不改 NAVIGATE_EVENT / NEW_CONVERSATION_EVENT / 登录与权限流程
- [x] 验证：34 个导航项逐项可达；390 宽度抽屉正常

## T4 Workspace 工作台

- [x] `web/src/components/Projects.tsx`：列表、详情、成员、任务计数、管理员新建；边界说明
- [x] `web/src/components/Tasks.tsx`：项目/状态过滤、新建、详情、状态与优先级更新；负责人选择
- [x] `web/src/components/Activity.tsx`：inbox 三类聚合 + 最近运行；跳转审批/运行
- [x] 验证：创建项目/任务真实写入；非管理员不显示新建项目；空态与错误态

## T5 Knowledge Studio 与 Planned 页面

- [x] 保留 `Workspace.tsx`、`AgentWorkspaces.tsx`、`Artifacts.tsx` 原实现，仅改导航归属与页头徽标
- [x] `web/src/components/PlannedPages.tsx`：KnowledgeGraphPlan、A2APlan、ExperimentsPlan
- [x] Planned 页面含状态、依赖契约、已有替代入口，且无可提交控件
- [x] 验证：三页无表单提交按钮；知识库/工作区/交付产物仍可用

## T6 Agent Studio 与 Harness

- [x] `web/src/components/HarnessRegistry.tsx`：Harness 表格、能力、配置只读、健康检查
- [x] 页面明确「创建与编辑在 Desktop Harness Center」，Web 无写入按钮
- [x] Agents 组保留 employees/teams/agent-workspaces 原有组件
- [x] 验证：Harness 列表真实加载；健康检查结果中文；Desktop 入口说明可见

## T7 Orchestration

- [x] `web/src/components/Automations.tsx`：调度列表、新建/编辑、启停、立即运行、删除确认
- [x] 管理员限制：非管理员显示说明，不请求接口
- [x] 保留 workflows/approvals 原实现
- [x] 验证：调度 CRUD 真实调用；错误信息可读；表格状态中文

## T8 Execution Observatory

- [x] `web/src/components/RunsObservatory.tsx`：运行列表、过滤、详情页签（概览/事件/Trace/成本）、`focusRunId`
- [x] Trace 瀑布：层级缩进、时长条、错误高亮；无 Trace 时明确空态
- [x] `web/src/components/CostsObservatory.tsx`：按模型/项目/运行汇总、成本明细、预算、价格目录只读
- [x] `web/src/components/Evaluations.tsx`：样本 JSON、k、阈值；结果指标与失败原因；明确不保存
- [x] 验证：真实运行数据加载；空数据不伪造；成本金额等宽右对齐

## T9 Governance Center

- [x] `web/src/components/Policies.tsx`：Guard 能力只读盘点 + 跳转审批/设置/审计；无假表单
- [x] `web/src/components/AuditLogs.tsx`：审计表格、客户端过滤、详情 JSON；仅管理员请求
- [x] 保留 settings/templates/plugins 原实现
- [x] 验证：非管理员看到权限说明；审计操作/资源/用户可读

## T10 Desktop 导航重组

- [x] `desktop/src/modes.ts`：按 §4.2 重组 Workspace / Professional 分组
- [x] 不新增/删除 ViewName；不改 `router.ts`、`main.ts`、命令面板动作
- [x] 验证：`cd desktop && npm run typecheck && npm run build`；两模式全部路由可切换

## T11 验收与文档

- [x] `cd web && npm run typecheck && npm run build`
- [x] `cd desktop && npm run typecheck && npm run build`
- [x] `python3 scripts/sync_design_tokens.py --check`
- [x] grep 新文件：无渐变、无硬编码颜色、无静态阴影
- [x] Playwright 临时脚本：1440/1024/390 截图；console error 0；无横向溢出
- [x] `git diff --stat`：后端零改动
- [x] 更新 `docs/progress.md` 与 `docs/design/IPX-PRODUCT-DESIGN-SYSTEM.md` 实施状态
- [x] 清理临时脚本与截图
