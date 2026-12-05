# UI-11 Change Review 审计

基线：`1fe2e0b refactor(dev-workspace): 收敛开发工作区共享组件与可访问性`（UI-10 已完成）
范围：`desktop/src/app/ChangeReview*.tsx`、`ChangeReviewDiffPanel.tsx`、`ChangeReviewWorkbenchNav.tsx`、`change-review-events.tsx`、`hooks/useChangeReviews.ts`、`desktop/src/enterprise.css` 的 `.cr-*` / `.ep-*` 相关块、`desktop/src/app/ui/**`、`docs/design/COMPONENT_RULES.md`、`COLOR_TOKENS.md`
性质：只读审计；本报告之外不修改业务代码，审计结论作为本阶段实施依据。

## 结论

变更审阅的 10 个路由页面（入口列表、概览、新建、会话、决策列表、决策详情、冲突、人工审核、执行轨迹、审查报告）数据流完整：读接口来自 `change-reviews-api`，写操作全部走已实现端点并带幂等键与乐观锁，事件流按 sequence 续订。**不重写数据层、状态机与审阅流程**。缺口集中在五类：

1. **列表行布局失效（阻断级）**：所有审阅列表复用任务表的 `.trow`，而 `.trow` 是 7 列网格（首列固定 26px）。审阅行只放 3–4 个子元素，`trow-main` 被压进 26px 列，标题与摘要被截成 `se…` / `Dig…`。真实浏览器实测：`grid-template-columns: 26px 314px 100px 56px 92px 84px`，`.trow-main` 宽度 26px。入口、会话、决策、冲突、人工审核、轨迹、报告页全部受影响。
2. **共享原语绕过**：10 个页面共 60+ 处 `className="btn"` / `btn primary` / `btn sm`；表单字段全部使用 `.ep-field` 原生 `input` / `select` / `textarea`，没有使用共享 `Input` / `Select`；共享 UI 尚缺 `Textarea`。
3. **页签语义不完整**：`ChangeReviewWorkbenchNav` 已声明 `role="tablist"` / `role="tab"` / `aria-selected`，但没有 roving tabIndex、方向键与 Home/End；视觉上仍是胶囊背景，与 COMPONENT_RULES 的 32px 下划线 Tabs 不一致。
4. **状态语义分散**：加载、空、错误分别用 `<p class="ep-muted">正在…`、`<p class="ep-muted">暂无…`、`<p class="ep-error">…<button class="btn">重试` 表达；错误有的有重试、有的没有，空态多数只说明“没有”，没有“下一步”。
5. **Diff 查看器硬编码深色**：`ChangeReviewDiffPanel` 使用内联 `#7ee2a8` / `#ff8b8b` / `#8ab4f8` / `#c9d1d9` 与 `rgba(0,0,0,0.20)` 背景，浅色主题下对比度不足，且绕过 Token 与样式层。

## 组件差异矩阵

| 区域 | Current | Target | Gap | Tests |
| --- | --- | --- | --- | --- |
| 入口/会话/决策/冲突等列表行 | 复用 `.trow` 7 列网格 | 新增 `.cr-row`（主内容自适应 + 右侧元信息），保留整行按钮语义 | 首列 26px 导致标题与摘要在真实渲染中被截断 | 现有测试按文本查询，未覆盖布局 |
| 页面动作按钮 | `button.btn` / `btn primary` / `btn sm` | 共享 `Button`（`variant` / `size`） | 绕过原语，无法统一 loading / aria-busy | 无 |
| 表单字段 | `.ep-field` 原生 input/select/textarea | 共享 `Input` / `Select` / 新增 `Textarea` | label 关联、错误/提示语义、disabled 与 focus 样式不统一 | 仅 UI Kit 单测 |
| 工作台页签 | 手写 `.cr-workbench-tab` + role=tab，无键盘 | 共享 `Tabs`（roving tabIndex、方向键、Home/End、下划线） | 键盘用户不能切换；胶囊样式违反 Tabs 规则 | 有 role=tab 查询 |
| 空态 | 多数 `<p class="ep-muted">暂无…` | 共享 `EmptyState`（为什么空 + 下一步） | 空态无动作、无下一步 | 部分文本断言 |
| 加载态 | `<p class="ep-muted">正在…` | 共享 `LoadingState`（role=status） | 读屏不播报加载 | 无 |
| 错误态 | `<p class="ep-error">` + 内联按钮，部分无重试 | 共享 `ErrorState`（统一标题、说明、重试） | 结构不一致，部分错误不可恢复 | 部分文本断言 |
| Diff 查看器 | 内联深色字面量 + `rgba(0,0,0,.20)` | CSS 类 + `--ipx-ok` / `--ipx-danger` / `--ipx-info` / `--ipx-muted` / `--ipx-surface-2` | 浅色主题不可读，硬编码颜色 | 无 |
| 事件连接状态 | `.chip` 文本 | 保留 `.chip`，补 `role="status"` / `aria-live="polite"` | 连接状态变化不被读屏播报 | 无 |
| 缺失 Session / Decision 路由参数 | `PageHead` + 裸按钮 | `EmptyState` + 下一步按钮 | 错误使用页面空态 | 无 |
| `.ep-field:focus` | 硬编码 `rgba(37,99,235,.08)` 外环 | `var(--ipx-focus)` | 未走共享焦点 Token | 无 |
| 响应式 | `.ep-grid-2` 在 1180px 折为单列；列表页无横向溢出 | 保持 1024px 可用；`.cr-row` 元信息可收缩 | 行布局修复后需复核窄屏 | 无 |

## 专项检查

| 检查项 | 结果 |
| --- | --- |
| CSS 是否重复定义组件样式 | 是。`.cr-workbench-tab*` 复制 Tabs；`.ep-field input/select/textarea` 复制 Input/Select；状态文案复制 StateViews |
| 组件是否硬编码颜色 | 是。仅 `ChangeReviewDiffPanel`：4 个字面量文本色 + `rgba(0,0,0,.20)` 背景；其余颜色已走 Token |
| 是否使用共享语义 Token | 大部分是；Diff 面板与 `.ep-field:focus` 越界 |
| 键盘导航是否完整 | 工作台页签缺方向键与 roving tabIndex；其余按钮可 Tab |
| Focus 是否可见 | 全局 `:focus-visible` 2px 品牌色；`.cr-row` 修复时需补内缩焦点环，避免被列表边缘裁切 |
| Dialog / Popover / Drawer | 本组页面不使用共享弹层，无焦点陷阱需求 |
| 表格是否支持键盘操作 | 无 DataTable；列表均为整行按钮或只读列表 |
| Icon-only Button 是否有 aria-label | 本组页面没有 icon-only 按钮 |
| 页面级重复实现 | 行布局 10 页、按钮 60+ 处、表单 20+ 处、页签 1 处、状态组件 30+ 处 |
| 响应式 | 1024px 无横向溢出；`.cr-row` 需保证长路径与 ID 可省略而不撑破 |

## 实施计划

### Phase 1：只读审计（本报告）

不修改业务代码。

### Phase 2：结构、原语与可访问性

- 新增 `.cr-row` / `.cr-row-main` 列表行样式，替换全部审阅页的 `.trow` / `.trow-main`；整行按钮保留 `aria-label` 与焦点环。
- 页面动作迁移到共享 `Button`；表单迁移到 `Input` / `Select`，补充共享 `Textarea`。
- `ChangeReviewWorkbenchNav` 改用共享 `Tabs`，获得 roving tabIndex、方向键与 Home/End；入口导航与工作台导航共用。
- 事件连接状态 Chip 补 `role="status"` / `aria-live="polite"`。

### Phase 3：状态语义与 Diff 样式

- 加载、错误、空态统一使用 `LoadingState` / `ErrorState` / `EmptyState`；错误给重试，空态说明为什么空与下一步。
- 缺失路由参数改用 `EmptyState` + 返回动作。
- `ChangeReviewDiffPanel` 去除内联样式与字面量颜色，改用 `.cr-diff*` 与语义 Token；浅色/深色都可读。
- `.ep-field:focus` 改用 `var(--ipx-focus)`；删除 `.cr-workbench-tab*` 私有样式。

### Phase 4：验收

- 新增/更新测试：工作台页签方向键与 aria-selected、审阅行类名、错误重试、Diff 行语义。
- `tsc --noEmit`、全量单元测试、`vite build`。
- 明暗主题与 1024px 截图、键盘与焦点检查。

## 实施结果

### 修改文件

| 文件 | 变更 |
| --- | --- |
| `desktop/src/app/ui/Textarea.tsx` | 新增共享多行输入原语：label / hint / error、`aria-invalid` 与 `aria-describedby`、禁用态 |
| `desktop/src/app/ui/index.ts` | 导出 `Textarea` |
| `desktop/src/app/ui/ui.test.tsx` | 新增 Textarea label 关联与错误态用例 |
| `desktop/src/app/ChangeReviewWorkbenchNav.tsx` | 入口导航与工作台导航改用共享 `Tabs`，获得 roving tabIndex、方向键、Home/End 与 `aria-selected` |
| `desktop/src/app/ChangeReviewDiffPanel.tsx` | 去除内联颜色与 `rgba` 背景；改用 `Select`、`LoadingState` / `ErrorState` / `EmptyState` 与 `.cr-diff*` 语义类 |
| `desktop/src/app/ChangeReviewsPage.tsx` | 按钮 / 搜索框迁移共享原语；列表改用 `.cr-row`；错误可重试、空态给新建动作 |
| `desktop/src/app/ChangeReviewDashboardPage.tsx` | 按钮与状态组件统一；最近会话改用 `.cr-row`；决策分布与最近会话空态说明下一步 |
| `desktop/src/app/ChangeReviewSessionPage.tsx` | 按钮统一；Reviewer / Run / Finding 列表改用 `.cr-row`；事件连接状态 `role="status"`；实时事件、Run、Finding、冲突空态与错误重试统一 |
| `desktop/src/app/ChangeReviewDecisionsPage.tsx` | Session / Run / 阶段 / 搜索迁移 `Input` / `Select`；列表 `.cr-row`；错误重试与筛选空态 |
| `desktop/src/app/ChangeReviewDecisionPage.tsx` | 9 处按钮统一；证据、Reviewer、冲突、人工裁决、验证、决策链、追加历史全部改用状态组件；决策链错误可重试 |
| `desktop/src/app/ChangeReviewConflictsPage.tsx` | 按钮 / 裁决表单迁移原语；冲突分组与详情状态统一；提交错误保留原地重读 |
| `desktop/src/app/ChangeReviewHumanReviewPage.tsx` | 队列与裁决表单迁移原语；队列、详情、历史状态统一；撤回错误可重读 |
| `desktop/src/app/ChangeReviewTracePage.tsx` | 按钮统一；Agent / Run 行改用 `.cr-row`；事件流与空态统一 |
| `desktop/src/app/ChangeReviewReportPage.tsx` | 导出按钮统一；8 个报告分区空态说明“为什么空 + 下一步”；错误可重试 |
| `desktop/src/app/ChangeReviewNewPage.tsx` | 数量选择、模型选择、并行数迁移 `Select` / `Input`；嵌套 label 改为字段容器；Digest 空态说明过滤原因 |
| `desktop/src/app/ChangeReviewWorkbenches.test.tsx` | 新增 4 个用例：页签方向键与 `aria-selected`、`.cr-row` 布局、汇总错误重试、Diff 语义行类 |
| `desktop/src/app/ChangeReviewDecisionPage.test.tsx`、`ChangeReviewSessionPage.test.tsx` | 同步空态文案断言 |
| `desktop/src/enterprise.css` | 新增 `.cr-row` / `.cr-row-main` / `.cr-diff*` / `.cr-workbench-nav .tabs`；删除 `.cr-workbench-tab*`；`.ep-field:focus` 改 `--ipx-focus` |
| `desktop/src/herdr.css` | 新增 `.ui-textarea` 及其 focus / error / disabled 样式 |

### 行为变化

- 审阅列表行恢复为“主内容自适应 + 右侧元信息”布局，标题与摘要不再被 26px 首列截断。
- 工作台页签可用方向键、Home / End 切换，并始终暴露 `aria-selected`；视觉改为规范的下划线 Tabs。
- Diff 查看器在浅色与深色主题下都可读；新增 / 删除 / 段头 / 文件头分别使用语义 Token，不再有内联颜色。
- 所有页面动作按钮与表单字段进入共享原语；新增 Textarea 原语支持 label、提示、错误与读屏描述。
- 加载、错误、空态统一为 `LoadingState` / `ErrorState` / `EmptyState`：错误可原地重试，空态说明原因与下一步。
- 缺失路由参数不再显示裸按钮，改为带返回动作的空态。
- 事件连接状态变化通过 `aria-live="polite"` 播报。

### 验收

| 项 | 结果 |
| --- | --- |
| Desktop TypeScript | `tsc --noEmit` 通过 |
| Desktop 单元测试 | 50 个文件、352 个用例全部通过 |
| Desktop Build | `vite build` 通过；仅有既有的 chunk 体积提示 |
| 明暗截图 | 7 张，位于 `docs/design/audit/2026-12-05-ui11/`（本地产物，不入库） |
| 列表行实测 | `display:flex`，行宽 756px，主内容 536px（修复前 `trow-main` 仅 26px） |
| 键盘 | 真实浏览器中焦点置于「概览」后按 `←` 跳到「全部会话」，新页签 `aria-selected="true"` |
| 焦点 | `.cr-row:focus-visible` 实测 2px 品牌色内缩焦点环 |
| 响应式 | 1440 与 1024 均无横向溢出；行内长 ID 与路径省略显示 |
| 控制台 | 截图脚本无 `pageerror` 与 console error |

## 遗留问题

1. 冲突 / 人工审核详情中的成员级短提示（“该 Finding 没有关联决策”“无证据记录”等）仍是次要文本，不单独使用 EmptyState；它们属于详情内部子项，不是页面级空态。
2. 报告页 `humanReview.decisions` 在 `assignments` 为空时不会单独展示；这是既有数据结构与布局，不在本阶段改变审阅流程。
3. `.ep-field` 仍被其他非变更审阅页面使用，未整体删除；本阶段只把变更审阅页面迁出，并把 focus 外环改为共享 Token。
4. 视觉回归仍靠人工截图，未接入自动化像素对比。

## 明确不做

- 不改 `change-reviews-api`、Tauri 命令、事件流协议与幂等键 / 乐观锁逻辑。
- 不重写 Analysis Batch、Reviewer、冲突裁决与人工审核状态机。
- 不把整行审阅列表改成 DataTable；整行仍是按钮，保留直接跳转语义。
- 不引入新的 UI 依赖，不合并 Desktop 与 Web 的 React 实现。
