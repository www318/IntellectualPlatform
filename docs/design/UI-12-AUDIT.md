# UI-12 知识工作区审计

基线：`9a6140a refactor(change-review): 修复审阅行布局并收敛共享组件与状态语义`（UI-11 已完成）
范围：`desktop/src/app/pages/KnowledgePage.tsx`、`DatasourcesPage.tsx`、`MemoryPage.tsx`、`MemoryInternalsPage.tsx`、`IntelligencePage.tsx`、`GuidancePage.tsx`、`desktop/src/app/knowledge-graph/{KnowledgeGraphPage,GraphCanvas,OntologyPanel,GovernancePanel}.tsx`，以及 `style.css` / `herdr.css` / `enterprise.css` 中的 `knowledge-*`、`kb-*`、`kdoc-*`、`doc-*`、`kg-*`、`guidance-*`、`admin-*`、`ep-*` 相关块
性质：只读审计；本报告之外不修改业务代码，审计结论作为本阶段实施依据。

## 结论

知识工作区 7 个路由视图的数据流完整：知识库、数据源、记忆、事实/实体、每日情报、指南语料与图谱查询均走既有 API，写操作带确认与 toast，图谱子图与路径查询在后台完成 ACL 过滤。**不重写数据层、索引/同步/记忆/图谱业务与查询语义**。缺口集中在六类：

1. **页面头不一致**：6 个页面使用共享 `PageHead`；`GuidancePage` 使用私有 `AdminHead`，包含隐藏的 Eyebrow、`租户级` 标记与自绘返回按钮，绕过页面头原语。
2. **共享原语绕过**：本组页面仍有约 60 处 `className="btn" / "btn sm" / "btn primary" / "btn danger"`；数据源、记忆、本体、治理与指南设置仍用 `.ep-field` / `.admin-form` 原生 `input` / `select` / `textarea`；知识库检索、每日情报筛选、图谱搜索与构建/审计过滤仍是裸输入框。
3. **状态语义分散**：
   - 加载态：12 处 `<div class="panel-body ep-loading">加载中…` 或 `.muted-box` 文案，无 `role="status"`。
   - 错误态：页面级 `.ep-error`、面板级 `.io-block danger admin-error`，多数没有重试动作。
   - 空态：`EmptyState` 与 `<p class="ep-muted">暂无…</p>` 混用；记忆、实体、每日情报、图谱子面板仍只有“没有”，没有下一步。
4. **页签语义不完整**：`KnowledgeGraphPage` 的 `.kg-tabs` 已声明 `role="tablist" / role="tab" / aria-selected`，但没有 roving tabIndex、方向键与 Home/End，并复制了一套 Tabs 样式。共享 `Tabs` 已具备这些行为。
5. **可访问性缺口**：
   - 知识库文档表用 `<tr onClick>` 选中，键盘无法触达、选中态不暴露；
   - 知识库列表的当前项没有 `aria-current`；
   - 图谱画布只能鼠标点选（左侧实体列表可键盘浏览，但画布没有说明）；
   - `MemoryInternalsPage` 的章节列表使用 `<nav>` 包裹纯文本 `<ol>`，没有可跳转目标。
6. **Token 与字号越界**：
   - 焦点外环仍写字面量 `rgba(37, 99, 235, 0.08)`（知识库检索、`.admin-search`、`.admin-form` 三处）；
   - `.doc-index > span` / `.doc-index small` 为 10px，`.cite-index` 为 9px，`.doc-section h2` 为 14px，均不在 11/12/13/15/20/24 阶梯；
   - `GuidancePage` 的 `Stats` 用内联 `var(--${tone})` 指向旧 `--ok` / `--danger`，不是 `--ipx-ok` / `--ipx-danger`；
   - `GraphCanvas` 的颜色字面量是 Cytoscape 运行时取值的兜底，属于 canvas 例外，保留但记录。

## 组件差异矩阵

| 区域 | Current | Target | Gap | Tests |
| --- | --- | --- | --- | --- |
| 指南页头 | 私有 `AdminHead` + `page-head admin-head` | 共享 `PageHead` + `meta` 放 `租户级`，返回/刷新用 `Button` | 绕过页头原语，Eyebrow 已被全局隐藏仍保留 DOM | 无 |
| 页面动作按钮 | 6 页约 60 处裸 `.btn` | 共享 `Button`（`variant` / `size`） | 无 loading / aria-busy，danger 语义靠类名 | 无 |
| 表单字段 | `.ep-field` / `.admin-form` 原生控件 | `Input` / `Select` / `Textarea` | label 关联、错误/提示、disabled 与 focus 不统一 | 仅 UI Kit 单测 |
| 知识库检索 | 裸 `input` + `defaultValue` + ref 读值 | 共享 `Input`，受控 `query` | 无 aria-label；焦点外环字面量 | 无 |
| 知识库文档行 | `<tr onClick>` | 文件名按钮 + 整行点击保留，按钮暴露选中态 | 键盘无法选择，选中态不可感知 | 无 |
| 数据源表单 | 原生 input/select/textarea | `Input` / `Select` / `Textarea` | label 与控件未关联 | 无 |
| 记忆表单 | 原生 input/select/textarea | `Input` / `Select` / `Textarea` | 同上；空态无下一步 | 无 |
| 每日情报筛选 | 裸 `input[type=date]` | `Input type="date"` + `aria-label` | 无标签 | 无 |
| 图谱页签 | 私有 `.kg-tabs` + role=tab，无键盘 | 共享 `Tabs`（roving、方向键、Home/End、下划线） | 键盘用户不能切换；私有样式重复 | 无 |
| 图谱构建/审计过滤 | `.ep-inline-select` 裸 select/input | `Select` / `Input` + `aria-label` | 无标签、无重试 | 无 |
| 加载态 | `ep-loading` / `muted-box` 文案 | `LoadingState`（`role=status`） | 读屏不播报 | 无 |
| 错误态 | `.ep-error` / `.io-block danger`，多数无重试 | `ErrorState`（统一标题、说明、重试） | 部分错误不可恢复 | 无 |
| 空态 | `EmptyState` 与 `ep-muted` 混用 | `EmptyState`（为什么空 + 下一步） | 记忆、实体、情报、图谱子面板缺下一步 | 无 |
| 记忆章节 | `<nav>` + 纯文本 `<ol>` | `<aside>` 目录，去掉假导航语义 | 导航元素不可交互 | 无 |
| 指南指标 | 内联 `var(--${tone})` | `var(--ipx-ok)` / `var(--ipx-danger)` | 旧 token 名 | 无 |
| 指南正文 | 内联 `whiteSpace: pre-wrap` | `.guidance-doc p` 样式 | 内联样式 | 无 |
| 字号 | 9/10/14px | 11/15px Token | 越出字号阶梯 | 无 |
| 响应式 | 知识库 1180 隐藏版本、900 隐藏时间；图谱 1180/860 折列；指南 1180 折列 | 保持 1024px 可用 | 需复核知识库 6 列表与图谱三栏 | 无 |

## 专项检查

| 检查项 | 结果 |
| --- | --- |
| CSS 是否重复定义组件样式 | 是。`.kg-tabs / .kg-tab` 复制 Tabs；`.ep-field` 复制 Input/Select；`.admin-form` 复制表单；状态文案复制 StateViews |
| 组件是否硬编码颜色 | 三处焦点外环 `rgba(37,99,235,.08)`；`GuidancePage` 内联旧 token；其余已走 Token。`GraphCanvas` 字面量是 canvas 兜底 |
| 是否使用共享语义 Token | 大部分是；焦点外环、指南 Stats、文档字号越界 |
| 键盘导航是否完整 | 图谱页签缺方向键与 roving tabIndex；知识库文档行不可键盘选择；其余按钮可 Tab |
| Focus 是否可见 | 全局 `:focus-visible` 2px 品牌色；迁移到共享原语后沿用 `.ui-input` / `.btn` 焦点 |
| Dialog / Popover / Drawer | 本组页面不使用共享弹层，无焦点陷阱需求 |
| 表格是否支持键盘操作 | `DataTable` 为只读展示；知识库文档表与图谱列表是本阶段重点 |
| Icon-only Button 是否有 aria-label | 本组页面没有 icon-only 按钮 |
| 页面级重复实现 | 页头 1 处、按钮 60+ 处、表单 20+ 处、页签 1 处、状态组件 30+ 处 |
| 响应式 | 1024px 无横向溢出；知识库表格在 900 以下隐藏时间列，需复核 1024 |

## 实施计划

### Phase 1：只读审计（本报告）

不修改业务代码。

### Phase 2：结构与共享原语

- `GuidancePage` 用 `PageHead` 替换 `AdminHead`，`租户级` 进入 `meta`，返回与刷新使用 `Button`。
- 7 个页面动作按钮迁移到共享 `Button`；表格行内动作使用 `size="sm"`，危险动作使用 `variant="danger"`。
- 数据源、记忆、本体、治理、指南设置与检索表单迁移到 `Input` / `Select` / `Textarea`。
- 知识库检索、每日情报筛选、图谱搜索与构建/审计过滤改用共享输入原语并补 `aria-label`。

### Phase 3：状态语义与可访问性

- 加载、错误、空态统一为 `LoadingState` / `ErrorState` / `EmptyState`；错误给重试，空态说明原因与下一步。
- 图谱页签改用共享 `Tabs`，获得 roving tabIndex、方向键与 Home/End。
- 知识库文档表增加文件名按钮作为键盘入口，暴露选中态；知识库侧栏当前项补 `aria-current`。
- 记忆章节目录改为 `<aside>`，去掉不可交互的 `nav` 语义；图谱画布补可读说明。

### Phase 4：Token、字号与响应式

- 三处焦点外环改用 `var(--ipx-focus)`。
- 文档目录 10px、引用编号 9px、章节标题 14px 收敛到 11/15。
- 指南 `Stats` 改用 `--ipx-ok` / `--ipx-danger`；正文 `white-space` 移入样式类。
- 删除 `.kg-tab*` 私有样式，保留布局边距；复核 1024px 下知识库表格与图谱三栏。

### Phase 5：验收

- 新增/更新测试：图谱页签方向键与 `aria-selected`、知识库文档行键盘选择、状态组件与重试、指南设置表单迁移。
- `npm run typecheck`、`npm test -- --run`、`npm run build`。
- 明暗主题与 1024px 截图、键盘与焦点检查。

## 实施结果

### 修改文件

| 文件 | 变更 |
| --- | --- |
| `desktop/src/app/pages/KnowledgePage.tsx` | 页头/刷新与检索迁移 `Button` / 受控 `Input`；文档加载/错误统一 `LoadingState` / `ErrorState`；文件名改为可聚焦按钮并暴露 `aria-pressed`；知识库当前项补 `aria-current`；移除内联对齐与间距 |
| `desktop/src/app/pages/DatasourcesPage.tsx` | 动作按钮迁移 `Button`；表单迁移 `Input` / `Select` / `Textarea`；加载、错误、无权限、空列表与无同步记录统一状态组件；空列表补新建动作 |
| `desktop/src/app/pages/MemoryPage.tsx` | 动作与筛选迁移 `Button` / `Input`；记忆、别名、合并表单迁移 `Textarea` / `Select` / `Input`；错误可重试，记忆与实体空态补下一步 |
| `desktop/src/app/pages/MemoryInternalsPage.tsx` | 返回动作改 `Button`；章节目录由假导航 `<nav>` 改为 `<aside>` |
| `desktop/src/app/pages/IntelligencePage.tsx` | 日期筛选迁移 `Input` / `Button`；加载与错误统一；日报、Agent 运行、决策空态补下一步 |
| `desktop/src/app/pages/GuidancePage.tsx` | 私有 `AdminHead` 替换为 `PageHead`；设置/检索表单迁移 `Input` / `Select`；状态、指标、正文、Diff 错误可重试；检索错误保留上次参数重试；`Stats` 改用 `--ipx-*`；正文 `white-space` 移入样式类 |
| `desktop/src/app/knowledge-graph/KnowledgeGraphPage.tsx` | 私有 `.kg-tabs` 替换为共享 `Tabs`；搜索、构建、审计过滤迁移 `Input` / `Select`；加载/错误/路径空态统一；构建与审计支持重试 |
| `desktop/src/app/knowledge-graph/GraphCanvas.tsx` | 工具栏迁移 `Button`；画布补 `role="img"` 与节点/边数量说明，指引键盘用户使用实体列表 |
| `desktop/src/app/knowledge-graph/OntologyPanel.tsx` | 按钮、表单与状态统一；空列表补创建动作，错误可重试 |
| `desktop/src/app/knowledge-graph/GovernancePanel.tsx` | 候选、合并、别名、证据按钮迁移 `Button`；输入迁移 `Input`；空态补下一步，错误可重试 |
| `desktop/src/style.css` | 知识检索/focus 外环改用 `--ipx-focus` 与控件高度 Token；补 `.knowledge-kb-head-main`、`.cite-empty`、`.doc-name-button` 焦点样式；两处后台表单 focus 外环 Token 化 |
| `desktop/src/enterprise.css` | `.doc-index` 10px、`.ep-field` 11/12px 收敛到 Token；`.doc-section h2` 14px → 15px；删除 `.kg-tab*` 私有样式，仅保留 `.kg-tabs` 间距；补 `.ui-field` 在筛选/内联表单中的弹性布局 |
| `desktop/src/herdr.css` | `.cite-index` 9px → 11px；指南正文 `white-space: pre-wrap` 移入 `.guidance-doc p` |
| `desktop/src/app/pages/KnowledgeWorkspace.test.tsx` | 新增 3 个用例：文件名按钮键盘选择与 `aria-current`、文档错误重试、日报空态与重试 |
| `desktop/src/app/knowledge-graph/KnowledgeGraphPage.test.tsx` | 新增 1 个用例：共享 Tabs 的 5 个视图、方向键切换与焦点移动 |

### 行为变化

- 知识库文档可以用键盘聚焦文件名并按 Enter 选择，选中态通过 `aria-pressed` 暴露；知识库侧栏当前项通过 `aria-current` 暴露。
- 图谱页签与全局 Tabs 一致：方向键、Home/End 切换，焦点跟随，视觉改为下划线页签。
- 指南页页头回到共享 `PageHead`，`租户级` 通过 `meta` 展示，返回与刷新使用标准按钮。
- 加载、错误、空态统一为 `LoadingState` / `ErrorState` / `EmptyState`；错误可原地重试，空态说明原因与下一步。
- 所有页面动作按钮与表单字段进入共享原语；知识库检索改为受控输入，检索失败可直接重试。
- 焦点外环、控件字号与文档字号回到 Token 与 11/12/13/15 阶梯；指南指标不再引用旧 `--ok` / `--danger`。

### 验收

| 项 | 结果 |
| --- | --- |
| Desktop TypeScript | `tsc --noEmit` 通过 |
| Desktop 单元测试 | 52 个文件、356 个用例全部通过（新增 4 个） |
| Desktop Build | `vite build` 通过；仅有既有的 chunk 体积提示 |
| 明暗截图 | 11 张，位于 `.screenshots/ui12-after/`（本地产物，不入库） |
| 键盘选择文档 | 真实浏览器中聚焦 `.doc-name-button` 按 Enter，`aria-pressed="true"` |
| 图谱页签键盘 | 焦点在「图谱探索」按 `→`，焦点与 `aria-selected` 均切到「实体治理」 |
| 1024px | 知识库隐藏版本列后无横向溢出；图谱三栏、指南双栏可用 |
| 控制台 | 截图脚本无 `pageerror` 与 console error |

## 遗留问题

1. `GraphCanvas` 的颜色字面量是 Cytoscape 运行时读取 CSS 变量的兜底值，无法完全移除；画布本身仍以鼠标操作为主，键盘用户依赖左侧实体列表。
2. 各页面私有的 `Panel` 小组件仍在 19 个页面重复，属于跨工作区重构，本阶段不合并。
3. 实体详情中的「没有额外属性」「没有可见别名」「没有可见来源文档」「没有可见关系」仍是详情内子项提示，不单独使用页面级 `EmptyState`。
4. `.ep-field` 仍被其他工作区页面使用，本阶段只把知识工作区迁出，并同步字号 Token。
5. 每日情报顶部是 5 张 KPI 卡片，与 `StatStrip`「最多 4 项、禁止卡片」的规范不一致；调整会改变信息取舍，留待信息架构阶段。
6. 视觉回归仍靠人工截图，未接入自动化像素对比。

## 明确不做

- 不改知识库、数据源、记忆、情报、指南与图谱的 API、同步/索引/查询语义和数据结构。
- 不重写 Cytoscape 画布布局与图算法，不引入新的可视化或 UI 依赖。
- 不把 `DataTable` 改造成可编辑表格；只补键盘入口与选中态。
- 不合并各页面私有的 `Panel` 小组件（19 个页面共用同一模式，属于跨阶段重构）。
