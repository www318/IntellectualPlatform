# Desktop 功能补全任务清单

> 规格：`docs/specs/desktop-completion/spec.md`。按顺序执行；每个批次结束跑一次 `npm run typecheck`。

## T0 契约与底座

- [x] T0.1 `desktop/src/api.ts`：`RequestOptions` 支持 `form?: FormData`；`request()` 对 FormData 不设置 `Content-Type`、不 JSON 序列化。
- [x] T0.2 `desktop/src/types.ts`：按规格 §2.1 追加 30 余个实体类型；确认 `DataSourceItem`（monitor 用）保持原样，新类型命名为 `DataSource`。
- [x] T0.3 `desktop/src/api.ts`：按规格 §2.2 增加全部方法，路径与 Web 完全一致；`artifactDownload` 返回 `{download_url,...}`。
- [x] T0.4 `desktop/src/router.ts`：`ViewName` 增加 20 项；补工作区/专业模式 slug 与反向表；`modeForView`、`ADMIN_VIEWS` 更新。
- [x] T0.5 `desktop/src/modes.ts`：按规格 §2.6 重组分组并补图标；不改侧栏 DOM 结构与样式。
- [x] T0.6 `desktop/index.html`：加 20 个 `section.view[data-panel]`。
- [x] T0.7 `desktop/src/pages.ts`：建立 `EXTRA_VIEWS`、`pageState`、`initPages/renderPage/loadPage/handlePageClick/handlePageSubmit/resetPages` 骨架；所有新视图先返回空态。
- [x] T0.8 `desktop/src/main.ts`：PANEL、panelHtml、navigate、paint(force)、登录后 initPages、click/submit 委托、登出 resetPages 接线。
- [x] T0.9 `desktop/src/enterprise.css`：基础版式（双栏、宽表、指标卡、提示块），main.ts 在 herdr.css 后导入。

验收：`npm run typecheck` 通过；20 条专业路由和 4 条工作区路由均渲染空态而不是 placeholder。

## T1 业务核心

- [x] T1.1 `views/enterprise.ts`：`renderProjects`；`pages.ts`：加载项目列表、项目详情 + 成员 + 任务；创建项目、创建任务、更新任务状态。
- [x] T1.2 `renderArtifacts`；列表/筛选、详情（版本、事件）、上传发布、发新版本、下载。
- [x] T1.3 `renderCollaborations`；列表/详情/创建、任务 start/complete/fail、ACCEPT/REVISE 评审。
- [x] T1.4 `renderActivity`；合并 agentRuns + inbox，按时间排序、类型筛选、点击跳转。

验收：创建项目 → 详情出现该任务；上传文件 → 产物列表出现并可下载；创建协作 → 任务可开始/完成；活动页同时显示运行与待办。

## T2 知识与数据

- [x] T2.1 `renderDatasources`；CRUD、立即同步、排队同步、运行历史；config JSON 校验。
- [x] T2.2 `renderMemory`；事实查询、实体列表、新增别名、合并实体确认。
- [x] T2.3 `renderIntelligence`；日期切换与指标/Top Agent/决策展示。
- [x] T2.4 `renderGraphPlan`；静态边界说明 + 跳知识库。

验收：新建数据源并立即同步，运行历史出现记录；事实查询有结果；日报日期切换生效；知识图谱页无提交表单。

## T3 Agent 与执行

- [x] T3.1 `renderAgentWorkspaces`；列表/新建/删除、目录浏览、文件读写、快照/恢复。
- [x] T3.2 `renderAutomations`；列表/新建/编辑/删除/立即运行；agent 与 kb 下拉。
- [x] T3.3 `renderEvaluations`；samples/k/thresholds 表单校验与报告展示。
- [x] T3.4 `renderExperimentsPlan`；静态说明 + 跳评估。

验收：工作区可进入子目录并保存文件；自动化创建后可立即运行且列表刷新 last_run；评估提交返回 passed/metrics/failures。

## T4 观测、集成与治理

- [x] T4.1 `renderCosts`；分组汇总、成本条目、预算、模型价格；只读。
- [x] T4.2 `renderIntegrations`；OAuth 建/删/授权/刷新，飞书群绑定/解绑，飞书身份映射/解除，上下文规范 CRUD。
- [x] T4.3 `renderSettings`；组织列表/创建、成员表、委派记录、经验候选评估/批准/驳回/从运行创建。
- [x] T4.4 `renderAudit`；日志表 + 动作/资源/用户筛选。
- [x] T4.5 `renderTemplates`；列表/创建（definition JSON）/删除。
- [x] T4.6 `renderPlugins`；列表/注册/启停/删除。
- [x] T4.7 `renderPolicies`、`renderA2APlan`；静态能力盘点 + 跳转。

验收：集成页四个 Tab 可增删；审计筛选生效；模板与插件创建后出现在列表；非管理员访问治理视图看到权限提示且无请求。

## T5 样式与收口

- [x] T5.1 补齐 `enterprise.css`：产物预览、协作任务表、文件树、价格宽表、JSON 区、移动窄窗单栏。
- [x] T5.2 空态/错误态/加载态统一；toast 文案中文；无任何 `alert()`。
- [x] T5.3 清理未用导入/死代码；确认现有 18 视图 diff 仅为接线。

## T6 验证

- [x] T6.1 `cd desktop && npm run typecheck`。
- [x] T6.2 `cd desktop && npm run build`。
- [x] T6.3 启动/复用 dev server（1420），Playwright 遍历 20 条专业路由 + 4 条工作区路由：标题正确、无 placeholder、console error=0。
- [x] T6.4 在凭据可用时执行 T1–T4 的写操作冒烟；凭据缺失则记录 BLOCKED 与原因。
- [x] T6.5 hash 刷新保持视图；非法 slug 回退默认。
- [x] T6.6 输出中文简报：通过项、阻塞项、未覆盖项；不调用 NotifyUser。
