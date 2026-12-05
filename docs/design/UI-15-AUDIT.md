# UI-15 跨工作区共享组件审计

基线：`df0024a refactor(admin): 收敛企业管理工作区共享组件与状态语义`（UI-14 已完成，基线 52 个测试文件 / 358 个用例通过）
范围：`desktop/src/app/pages/` 全部视图的私有面板、智能提示、统计行与原生表格；`desktop/src/style.css` 中 `admin-*` 历史覆写；`desktop/src/app/ui/` 共享原语。
性质：只读审计 + 保守收敛；不改业务 API、成本账本、Agent 委派与审批状态机。

## 结论

UI-14 之后，页面级页头与按钮/表单/状态已基本收敛，但**跨页面复制的小组件**仍是主要技术债：

1. **`Panel` / `AdminPanel` 共 17 份私有定义**，结构完全一致（`section.panel` + `panel-head` + 可选 `more`）。其中 6 份命名 `AdminPanel` 且属性名混用 `more` / `actions`；`McpPage` 的版本额外支持 `id`。
2. **`AdminInsight` 共 7 份私有定义**，文案标签与结构一致；`Monitor`、`Inbox`、`Teams`、`Harnesses` 带装饰 glyph，`Approvals`、`Models`、`Mcp` 不带。
3. **`AdminStats` 共 7 份私有定义**，其中 `Approvals`、`Inbox`、`Teams` 仍用内联 `var(--${tone})` 指向旧别名 `--ok` / `--danger`；`Monitor` 已在 UI-14 改为类名语义。
4. **表格内联控件**只有一个真实场景：`CostsPage` 预算超额策略的原生 `select.ep-inline-select`。`Select` 组件带 `.ui-field` 包裹层，直接放进 `DataTable` 会破坏行内布局。
5. **Monitor 模型用量表**仍是原生 `<table className="tbl admin-table">`，未走 `DataTable`。
6. **历史 CSS**：`.admin-head` 在 `style.css` 有 3 组规则（6716、7219、8065），`.admin-insight` 有 3 组重复规则（6517、7267、8082）；`.more-hero` 已无页面引用。`ApprovalsPage`、`TeamsPage` 仍手写 `.page-head.admin-head` 页头。

本轮只做共享原语收敛与死代码清理，不重写布局骨架，不引入 UI 依赖，不进入新的页面视觉设计。

## 重复组件清单

| 组件 | 私有定义位置 | 差异 |
| --- | --- | --- |
| `Panel` | Settings、Costs、Im、Integrations、Datasources、Automations、Skills、Guidance、Workflows、Devices、LocalMcp（11） | 是否带 `ep-panel`（该类在 CSS 中未定义）、是否带 `more` |
| `AdminPanel` | Approvals、Monitor、Models、Mcp、Harnesses、Inbox（6） | `more` / `actions` 属性名不一致；Mcp 额外需要 `id` |
| `AdminInsight` | Approvals、Monitor、Teams、Models、Mcp、Harnesses、Inbox（7） | 是否渲染 glyph；文案标签一致 |
| `AdminStats` | Approvals、Monitor、Teams、Models、Mcp、Harnesses、Inbox（7） | 3 份内联旧 Token，4 份已用类名 |

## 专项检查

| 检查项 | 结果 |
| --- | --- |
| 私有 `Panel` 是否与共享样式冲突 | 否。`ep-panel` 类在 CSS 中无定义，迁移后 DOM 只少一个空类 |
| 智能提示是否可被读屏感知 | 当前只有视觉容器；本轮保留现有静默语义，不新增 live region，避免打断审批流 |
| 统计卡旧 Token | `Approvals:131`、`Inbox:78`、`Teams:90` 内联 `var(--${tone})`；`style.css:8151-8152` 已有 `.admin-stats .stat-cell.is-ok/.is-danger strong` |
| 表格内联控件 | `CostsPage:300` 原生 `select.ep-inline-select`，样式已定义在 `enterprise.css:180` |
| Monitor 原生表格 | `MonitorPage:103` 用量表；列：用途、模型、调用、成功率、平均耗时、输入/输出 Token |
| `.admin-head` 使用 | `ApprovalsPage:95`、`TeamsPage:362` 两处手写页头 |
| `.more-hero` 使用 | 无 TSX 引用（UI-14 已迁移 MorePage） |
| 其他原生 admin 表 | `Approvals:293`、`Workflows:370`、`Devices:650`、`AgentTimeline:266`；不在本轮范围 |

## 实施计划

### Phase 1：只读审计（本报告）

不修改业务代码。

### Phase 2：共享面板与状态块（P0）

- 新增 `ui/Panel.tsx`：`title` / `actions` / `className` / `id` / `children`，复用 `.panel` 与 `.panel-head`。
- 新增 `ui/Insight.tsx`：`text` / `tone` / `icon`，统一标签文案与 `.admin-insight` 结构。
- 新增 `ui/StatsRow.tsx`：`cells`，统一零值隐藏逻辑与 `.stat-cell.is-*` 语义色。
- 迁移 17 份 `Panel` / `AdminPanel`、7 份 `AdminInsight`、7 份 `AdminStats`；删除页面内重复定义。
- `ApprovalsPage`、`TeamsPage` 手写页头迁移 `PageHead`。

### Phase 3：表格内联控件与 Monitor 表格（P0/P1）

- `Select` 增加 `inline` 模式：只渲染 `select.ui-select.ui-select-inline`，不生成 `.ui-field` / label / hint 包裹；`CostsPage` 预算策略迁移。
- `MonitorPage` 用量表迁移 `DataTable`，保留列顺序、数值对齐与空态文案。

### Phase 4：历史 CSS 清理（P1）

- 删除 `.admin-head` 全部规则（页头迁移后无引用）。
- 删除 `.admin-insight` 在 6517 与 8082 的重复平铺覆写，只保留一份；`admin-insight-glyph` 的隐藏规则只保留一份。
- 不删除 `.more-card` / `.more-section-head` 等仍在使用的扩展中心样式。

### Phase 5：验收

- `npm run typecheck`、`npm test -- --run`、`npm run build`。
- 复用 `.screenshots/ui14-audit.mjs` 复核明暗主题与 1024px；确认监控、成本、审批、Agent Team 页头与表格无回归。
- 独立提交 `refactor(ui): 收敛跨工作区面板与状态块`，不推送。

## 实施结果

### 修改文件

| 文件 | 变更 |
| --- | --- |
| `desktop/src/app/ui/Panel.tsx` | 新增共享面板：`title` / `actions` / `className` / `id` / `children` |
| `desktop/src/app/ui/Insight.tsx` | 新增共享智能提示：统一标签文案、`tone` 与可选 `icon` |
| `desktop/src/app/ui/StatsRow.tsx` | 新增共享统计行：零值隐藏、`is-ok` / `is-danger` 语义色、可选 `hint` |
| `desktop/src/app/ui/Select.tsx` | 新增 `inline` 模式：不生成 `.ui-field` 包裹，供表格单元格使用 |
| `desktop/src/app/ui/index.ts` | 导出 `Panel` / `Insight` / `StatsRow` 与类型 |
| `desktop/src/herdr.css` | 新增 `.ui-select-inline` 行内尺寸规则 |
| `desktop/src/app/pages/*`（18 个） | 删除 17 份 `Panel` / `AdminPanel`、11 份 `Insight` / `AdminInsight`、11 份 `Stats` / `AdminStats`，统一从 `../ui` 引入 |
| `desktop/src/app/pages/CostsPage.tsx` | 预算超额策略迁移 `Select inline` |
| `desktop/src/app/pages/MonitorPage.tsx` | 模型用量表迁移 `DataTable` |
| `desktop/src/app/pages/ApprovalsPage.tsx` | 私有 `AdminHead` 迁移 `PageHead`；错误态迁移 `ErrorState` 并可重试 |
| `desktop/src/app/pages/TeamsPage.tsx` | 私有页头迁移 `PageHead`；错误态迁移 `ErrorState` 并可重试 |
| `desktop/src/style.css` | 删除 `.admin-head` 全部规则；删除 `.admin-insight` 重复平铺覆写，只保留一份 |
| `docs/design/UI-15-AUDIT.md` | 本报告 |

### 行为变化

- 18 个视图统一使用共享 `Panel` / `Insight` / `StatsRow`；DOM 结构、文案与显示条件保持不变。
- 统计卡色调全部走 `.stat-cell.is-ok` / `.is-danger`，不再有页面内联 `var(--ok)` / `var(--danger)`。
- `ApprovalsPage`、`TeamsPage` 回到共享 `PageHead`：`租户级` 通过 `meta` 展示，返回/刷新使用标准按钮；错误态提供原地重试。
- 成本预算策略改用 `Select inline`，保留 `aria-label`、禁用态与行内尺寸。
- 运行监控的模型用量表改用 `DataTable`，保留列顺序、数值右对齐与空态文案。
- 删除已无引用的 `.admin-head` 与重复的 `.admin-insight` 覆写，最终视觉由保留的规则决定。

### 验收

| 项 | 结果 |
| --- | --- |
| Desktop TypeScript | `tsc --noEmit` 通过 |
| Desktop 单元测试 | 52 个文件、358 个用例全部通过 |
| Desktop Build | `vite build` 通过；仅有既有的 chunk 体积提示 |
| 页面头 | 成本、监控、审批、Agent Team 均只渲染 1 个 `.page-head` |
| 成本表格 | 4 个 `DataTable`，预算策略渲染 1 个 `.ui-select-inline` |
| 监控表格 | 1 个 `.ui-table`、1 个统计行、1 条智能提示 |
| 1024px | 成本、监控、Agent Team 无横向溢出 |
| 明暗截图 | 9 张，位于 `.screenshots/ui15-after/`（本地产物，不入库） |
| 控制台 | 截图脚本无 `pageerror` 与 console error |

## 遗留问题

1. `ApprovalsPage`、`WorkflowsPage`、`DevicesPage`、`AgentTimelinePage` 仍有原生 `table.tbl`，后续按页面价值逐个迁移。
2. `.admin-actions`、`.admin-title-line`、`.admin-crumb` 等旧的页头辅助规则仍有少量残留，确认无引用后可继续清理。
3. `.more-hero` 相关规则已无页面引用，但不在本轮“`.admin-head` / `.admin-insight`”清理范围内，暂未删除。
4. 视觉回归仍靠脚本截图，尚未接入自动化像素对比。

## 明确不做

- 不改组织/成员、委派、模板、成本/预算、监控、评估、审计、审批、Team Run 的 API、状态机与数据结构。
- 不迁移 `Approvals`、`Workflows`、`Devices`、`AgentTimeline` 的原生表格（不属于本轮 P1）。
- 不新增视觉设计、不引入 UI 依赖、不重写 `.ep-*` / `.admin-*` 布局骨架。
- 不改变智能提示的显示条件与文案，只收敛实现。
