# UI-14 企业管理（admin）工作区审计

基线：`dede5a9 refactor(integrations): 收敛集成工作区共享组件与状态语义`（UI-13 已完成）
范围：`desktop/src/app/pages/` 下 9 个 admin 视图——`SettingsPage`（settings）、`PoliciesPage`（policies）、`TemplatesPage`（templates）、`CostsPage`（costs）、`MonitorPage`（monitor）、`EvaluationsPage`（evaluations）、`AuditPage`（audit）、`ExperimentsPage`（experiments）、`MorePage`（more），以及 `style.css` / `herdr.css` / `enterprise.css` 中 `admin-*`、`ep-*`、`more-*`、`stat-*` 相关块。
性质：只读审计；本报告之外不修改业务代码，审计结论作为本阶段实施依据。

## 结论

9 个视图的数据流完整：组织/成员、Agent 委派、学习候选、模板 CRUD、成本汇总/预算/价格、运行监控与异常摘要、无状态评估、审计日志过滤分页、扩展中心索引都走既有 API；写操作带确认与 toast。**不重写数据层、权限判断、成本/监控/评估/审计业务与状态机**。缺口集中在五类：

1. **页面头不一致**：`MonitorPage` 复制一份私有 `AdminHead`（含 `扩展中心 · 智能管理` eyebrow、`租户级` 胶囊、返回按钮）；`MorePage` 使用私有 `.more-hero` 作为页面头，两组标题样式与 `PageHead` 并行。其余 7 个视图已使用 `PageHead`。
2. **共享按钮绕过**：9 个页面共 18 处 `className="btn ..."`，变体与尺寸靠字符串拼接，没有 `aria-busy`；`ExperimentsPage` 用 `<a className="btn primary" href>` 伪装按钮。
3. **表单控件分散**：`SettingsPage`（2 个表单、6 个控件）、`TemplatesPage`（1 个表单、4 个控件）、`EvaluationsPage`（3 个控件）、`AuditPage`（过滤输入）仍使用 `.ep-form` / `.ep-field` + 原生 `input` / `textarea`；标签由 `<label>` 包裹，语义基本成立，但与共享 `Input` / `Textarea` 的错误、提示、禁用与焦点语义不一致。
4. **状态语义分散**：
   - 加载态：5 处 `.ep-loading` 或 `.muted-box` 纯文案，没有 `role="status"`。
   - 错误态：`TemplatesPage`、`CostsPage`、`MonitorPage` 使用 `.ep-error` / `.io-block danger admin-error`，没有 `role="alert"`，也没有原地重试；`SettingsPage`、`AuditPage` 已迁移 `ErrorState`。
   - 空态：`TemplatesPage`、`AuditPage` 已用 `EmptyState`；`SettingsPage`（组织/成员/委派/候选）、`CostsPage`（汇总/明细/预算/价格/完整性）、`EvaluationsPage`（失败原因）仍是 `<p class="ep-muted">` 纯文案，没有下一步。
5. **可访问性与 Token**：
   - `MonitorPage` 统计卡用内联 `style={{ color: \`var(--${tone})\` }}` 指向旧别名 `--ok` / `--danger`，且 `AdminStats` 是页面私有组件；
   - `MorePage` 没有共享页面头，读屏缺少统一的页面标题结构；
   - `CostsPage` 表格内的超额策略 `select` 没有 `aria-label`；
   - `ep-loading` / `ep-busy` 没有播报；`MonitorPage` 的 `muted-box` 加载态不可感知。

## 组件差异矩阵

| 区域 | Current | Target | Gap | Tests |
| --- | --- | --- | --- | --- |
| 系统设置 | `PageHead` + 2 个原生表单 + 5 个裸 `.btn` | `PageHead` + `Button` + `Input` | 表单/按钮未走原语；加载无 `status`；4 处纯文案空态 | 无 |
| 策略与安全 | `PageHead` + 只读表格 | `PageHead` + 表格 | 基本达标；`ep-link` 按钮保留链接语义 | 无 |
| 模板管理 | `PageHead` + 原生表单 + 4 个 `.btn` | `PageHead` + `Button` + `Input` / `Textarea` | 错误无 `alert`/重试；加载无播报 | 无 |
| Token 与成本 | `PageHead` + 1 个 `.btn` + 表格内原生 `select` | `PageHead` + `Button` + 具名 `select` | 错误无 `alert`/重试；5 处纯文案空态 | 无 |
| 运行监控 | 私有 `AdminHead` + 私有 `AdminStats` + 3 个 `.btn` | `PageHead` + `Button` + 类名色调 | 页头复制；统计卡内联旧 Token；错误无语义/重试；加载不可感知 | 无 |
| 评估 | `PageHead` + 原生表单 + 1 个 `.btn` | `PageHead` + `Button` + `Textarea` / `Input` | 表单未走原语；失败空态为纯文案 | 无 |
| 审计日志 | `PageHead` + 原生过滤 + 2 个 `.btn` | `PageHead` + `Button` + `Input` | 过滤未走原语；加载无播报 | 有（分页） |
| 实验 | `PageHead` + `<a class="btn primary">` | `PageHead` + `Button` + `navigate` | 链接伪装按钮 | 无 |
| 扩展中心 | 私有 `.more-hero` 页面头 | `PageHead` + `meta` 胶囊 | 绕过共享页头 | 无 |

## 专项检查

| 检查项 | 结果 |
| --- | --- |
| CSS 是否重复定义组件样式 | 部分重复。`.admin-head` / `.admin-insight` 在 `style.css` 各出现两套（6716 与 7219 区块，另有 8061 覆写）；`.more-hero` 与 `PageHead` 并行 |
| 组件是否硬编码颜色 | 语义色无字面量；`MonitorPage` 统计卡内联 `var(--ok)` / `var(--danger)` 指向旧别名 |
| 是否使用共享语义 Token | 本组选择器基本走 `--ipx-*`；`MonitorPage` 内联旧别名，`ep-loading` 等仍有字面量 `12px` |
| 键盘导航是否完整 | 模板/候选/预算操作均为真实 `<button>`；扩展中心卡片为 `<button>`；无自定义按键陷阱 |
| Focus 是否可见 | 全局 `:focus-visible` 与 `.ui-*` 焦点环生效；迁移按钮后沿用 `.btn:focus-visible` |
| Dialog / Popover / Drawer | 本组无自定义弹窗；删除模板使用共享 `confirm` |
| 表格是否支持键盘操作 | `DataTable` 只读；预算内联 `select` 可聚焦，缺 `aria-label` |
| Icon-only Button 是否有 aria-label | 无 icon-only 按钮；监控返回按钮带文字 |
| 页面级重复实现 | 页头 2 处（`AdminHead`、`more-hero`）、按钮 18 处、表单 4 处、状态 10+ 处 |
| 响应式 | `.ep-grid-2`、`.admin-split`、`.ep-kpi-grid` 在窄屏折列；需复核 1024px 下成本 KPI 与监控双栏 |

## 实施计划

### Phase 1：只读审计（本报告）

不修改业务代码。

### Phase 2：页面头与按钮

- `MonitorPage` 私有 `AdminHead` 替换为共享 `PageHead`：`租户级` 放入 `meta`，返回、刷新、导出迁移 `Button`。
- `MorePage` 的 `.more-hero` 替换为 `PageHead`，模块计数与 `⌘K` 提示放入 `meta`。
- 9 个页面的 18 处 `.btn` 迁移共享 `Button`；`primary` / `danger` / `ghost` / `sm` 映射为 `variant` / `size`；异步动作保留 `disabled`。

### Phase 3：表单、状态与可访问性

- `SettingsPage`、`TemplatesPage`、`EvaluationsPage`、`AuditPage` 的原生控件迁移 `Input` / `Textarea`。
- 加载统一 `LoadingState`；错误统一 `ErrorState` 并原地重试；空态统一 `EmptyState` 并说明下一步。
- 补充 `role="status"` / `aria-live`；预算策略 `select` 补 `aria-label`。
- 移除 `MonitorPage` 的内联颜色，改用 `.stat-cell.is-ok` / `.is-danger` 类名。

### Phase 4：Token 与响应式

- 统计卡色调收敛到 `--ipx-ok` / `--ipx-danger`。
- 复核 1024px 下成本 KPI 栅格、监控双栏与模板表单列宽。

### Phase 5：验收

- `npm run typecheck`、`npm test -- --run`、`npm run build`。
- 明暗主题与 1024px 截图；键盘检查页面头、过滤与重试。
- 独立提交 `refactor(admin): ...`，不推送。

## 实施结果

### 修改文件

| 文件 | 变更 |
| --- | --- |
| `desktop/src/app/pages/SettingsPage.tsx` | 刷新、创建组织、候选评估/批准/驳回迁移 `Button`；组织名与运行 ID 迁移 `Input`，当前账户 4 个只读字段迁移 `Input`；组织/成员/委派/候选空态迁移 `EmptyState`；加载迁移 `LoadingState`，忙碌补 `role="status"` |
| `desktop/src/app/pages/TemplatesPage.tsx` | 刷新/新建/创建/删除迁移 `Button`；名称、类型、描述迁移 `Input`，定义迁移 `Textarea`；错误迁移 `ErrorState` 并可重试；加载迁移 `LoadingState` |
| `desktop/src/app/pages/CostsPage.tsx` | 刷新迁移 `Button`；错误迁移 `ErrorState` 并可重试；加载迁移 `LoadingState`；汇总、明细、预算、价格与账本完整性空态迁移 `EmptyState`；预算策略 `select` 补 `aria-label` |
| `desktop/src/app/pages/MonitorPage.tsx` | 私有 `AdminHead` 替换为 `PageHead`（`租户级` 进入 `meta`，返回/刷新/导出迁移 `Button`）；统计卡移除内联 `var(--ok)` / `var(--danger)`；错误迁移 `ErrorState` 并可重试；加载迁移 `LoadingState` |
| `desktop/src/app/pages/EvaluationsPage.tsx` | 样本、k、阈值迁移 `Textarea` / `Input`；运行评估迁移 `Button` 并补 `loading`；错误迁移 `ErrorState`；失败原因为空时迁移 `EmptyState` |
| `desktop/src/app/pages/AuditPage.tsx` | 刷新与过滤迁移 `Button`；过滤输入迁移 `Input`；加载迁移 `LoadingState` |
| `desktop/src/app/pages/ExperimentsPage.tsx` | 伪装为按钮的链接改为 `Button` + `navigate` |
| `desktop/src/app/pages/MorePage.tsx` | 私有 `.more-hero` 页面头替换为 `PageHead`，模块计数与提示进入 `meta` |
| `desktop/src/style.css` | 新增 `.admin-stats .stat-cell.is-ok / .is-danger strong` 语义色规则，收敛旧 Token |
| `docs/design/UI-14-AUDIT.md` | 本报告 |

### 行为变化

- 运行监控与扩展中心回到共享 `PageHead`：`租户级` 通过 `meta` 展示，返回/刷新/导出使用标准按钮；扩展中心的模块计数与快捷键提示进入页头元信息。
- 18 处 `.btn` 迁移到共享 `Button`：`primary` / `danger` / `sm` 映射为 `variant` / `size`，保留 `type="submit"` 与 `disabled`；评估按钮补 `aria-busy`。
- 系统设置、模板管理、评估、审计的 14 个原生控件迁移到 `Input` / `Textarea`，标签、错误与焦点语义统一。
- 加载、错误与空态统一为 `LoadingState` / `ErrorState` / `EmptyState`；模板、成本、监控错误可原地重试，空态说明原因与下一步。
- 监控统计卡不再内联旧 `--ok` / `--danger`，改由 `.stat-cell.is-ok / .is-danger` 引用 `--ipx-ok` / `--ipx-danger`。
- 预算策略下拉补 `aria-label`；加载与忙碌提示可被读屏播报。

### 验收

| 项 | 结果 |
| --- | --- |
| Desktop TypeScript | `tsc --noEmit` 通过 |
| Desktop 单元测试 | 52 个文件、358 个用例全部通过 |
| Desktop Build | `vite build` 通过；仅有既有的 chunk 体积提示 |
| 明暗截图 | 14 张，位于 `.screenshots/ui14-after/`（本地产物，不入库） |
| 页面头 | 9 个视图均渲染共享 `PageHead`，标题与描述完整 |
| 1024px | 成本、监控、系统设置在 1024px 下无横向溢出，表单与页头动作可用 |
| 控制台 | 截图脚本无 `pageerror` 与 console error |

## 遗留问题

1. `PoliciesPage` 为只读能力盘点，未做组件迁移；`ep-link` 按钮保留链接语义，不属于本轮缺口。
2. `CostsPage` 表格内的预算策略使用原生 `select`：`Select` 组件带 `.ui-field` 包裹层，放进 `DataTable` 单元格会破坏行内布局；已补 `aria-label`，后续需要表格内联控件原语再迁移。
3. 各页面私有的 `Panel` / `AdminPanel` / `AdminInsight` / `AdminStats` 小组件仍重复，属于跨工作区重构。
4. `MonitorPage` 的用量表仍为只读原生 `table`，未迁移 `DataTable`；表格列宽与移动端折行依赖既有 `.admin-table`。
5. `.admin-head`、`.admin-insight` 在 `style.css` 中仍有多套历史覆写；本轮只新增统计卡语义色规则，未做样式去重。
6. 视觉回归仍靠人工截图，未接入自动化像素对比。

## 明确不做

- 不改组织/成员、委派、学习候选、模板、成本/预算/价格、监控、评估、审计的 API、状态机与数据结构。
- 不重写 `.ep-*` / `.admin-*` 布局骨架，不引入新的 UI 依赖。
- 不合并各页面私有 `Panel` 小组件（属于跨工作区重构）。
- 不为 `PoliciesPage` 增加策略编辑或模拟能力。
