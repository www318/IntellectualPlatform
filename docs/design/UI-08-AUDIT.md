# UI-08 Agent Board 审计

基线：`f6c3064 refactor(desktop-ui): 统一共享组件尺寸与弹层行为`（UI-07 已完成）
范围：`desktop/src/app/pages/AgentBoardPage.tsx`、`desktop/src/herdr.css` 的 Agent Board 样式块、`desktop/src/app/ui/**`、`docs/design/COMPONENT_RULES.md`、`COLOR_TOKENS.md`
性质：只读审计；本报告之外不修改业务代码，审计结论直接作为本阶段实施依据。

## 结论

Agent Board 的数据聚合（运行 / 审批 / 工具执行 / 成本）和四列分组逻辑是完整的，**不需要重写页面**。缺口集中在四类：

1. **共享原语绕过**：页面标题动作、卡片动作、详情 Tabs、执行配置表单、错误提示仍使用页面私有写法；`AgentBoardPage.tsx` 中有 9 处 `className="btn"`。
2. **可访问性缺口**：目录卡片的选中状态只有 `.is-selected` 视觉类；详情 Tabs 是手写按钮，没有 `role=tab/tablist`、`aria-selected` 和方向键；卡片焦点环被 `overflow: hidden` 裁剪。
3. **样式违规**：Agent 头像与运行状态点使用 6 个字面量十六进制颜色，运行中状态点还带 Glow；页脚使用 `table-foot` 且颜色取 `--muted-2`（只允许占位/禁用文本）。
4. **响应式失效**：`@media (max-width: 1100px) .agent-board` 被更高优先级的 `.agent-board-page .agent-board` 覆盖，窄屏仍是三列；详情双列网格与双列配置表单在窄屏不折叠；指标条 3 个单元放在 4 列网格里，右侧始终空一格。

## 组件差异矩阵

| 区域 | Current | Target | Gap | Tests |
| --- | --- | --- | --- | --- |
| PageHead 动作 | 3 个原生 `button.btn` / `button.btn.primary` | 共享 `Button` | 绕过原语，尺寸与 variant 由类名手写 | 无页面测试 |
| Agent 目录卡片 | 原生 `button.agent-board-agent`，选中仅 `.is-selected` | 保留卡片结构，补 `aria-pressed` 与焦点可见性 | 选中状态不可被读屏识别 | 无 |
| 详情 Tabs | 手写 `agent-board-detail-tabs` + 5 个按钮，无 ARIA / 键盘 | 共享 `Tabs` | 缺 `role=tablist/tab`、`aria-selected`、roving tabIndex、←/→/Home/End | 无 |
| 执行配置表单 | 原生 `select` / `input` / `textarea`，页面私有字段样式 | 共享 `Select` / `Input`，保持 `FormData` 提交 | label 关联、错误/提示语义、disabled 样式与共享控件不一致 | 无 |
| 运行卡片 | 卡片主体原生按钮；动作原生 `button.btn.sm` | 卡片主体保留（全卡点击面），动作改用 `Button size="sm"` | 动作按钮绕过原语；卡片焦点环被裁剪 | 无 |
| 审批卡片 | 静态卡片 + 原生 `button.btn.sm` | 同上 | 同上 | 无 |
| 看板列 | `<section>` + 手写列头与计数 | 保留结构，补空态动作与窄屏折叠 | 空态无下一步动作；窄屏三列不折叠 | 无 |
| 指标条 | 3 个 `.stat-cell` 放入 4 列 `.stat-row` | 补齐为 4 个可比较指标（处理 / 运行中 / 排队中 / 已结束） | 第 4 列为空；运行中与排队中未拆分 | 无 |
| 加载 / 错误 / 空态 | 初始加载复用 EmptyState 文案；错误用 `.io-block` | `LoadingState` / `ErrorState` / `EmptyState` | 状态语义混用；错误无重试动作 | 无 |
| 详情加载 | 无加载/错误态；切换 Agent 时旧工具与旧配置会短暂残留 | 切换时清空并显示 `LoadingState`，失败显示 `ErrorState` | 会展示上一个 Agent 的数据 | 无 |
| 页脚 | `p.table-foot` + `--muted-2` | 独立页脚类 + `--ipx-muted` | 表格类名误用；占位色用于正文 | 无 |

## 专项检查

| 检查项 | 结果 |
| --- | --- |
| CSS 是否重复定义组件样式 | 是。`.agent-board` 在 `herdr.css:6800` 与 `6866` 重复；`.agent-board-page .agent-board-agent-grid + .agent-board-detail + .agent-board` 永不匹配（`.agent-board` 不是这两个节点的兄弟），是死规则 |
| 组件是否硬编码颜色 | 是。`.agent-board-agent-mark` 4 套 `#e8efff/#3265d6` 等、状态点 `#aab4c2/#17a77d`，运行中还有 `#17a77d22` Glow |
| 是否使用共享语义 Token | 部分。布局、字号、圆角已用 Token；头像、状态点、页脚颜色未回收 |
| 键盘导航是否完整 | 目录卡片与运行卡片是原生按钮，Enter/Space 可用；详情 Tabs 完全缺失方向键与 roving tabIndex |
| Focus 是否可见 | 全局 `:focus-visible` 已覆盖，但 `.agent-card` 的 `overflow: hidden` 会裁掉卡片主体的外扩焦点环 |
| Dialog / 弹层 | 本页无 Dialog / Drawer / Popover，无需验收弹层栈 |
| 表格是否支持键盘操作 | 本页是卡片看板，不使用 DataTable；审批与运行列表均为按钮行，键盘可用 |
| Icon-only Button 是否有 aria-label | 本页没有 icon-only 按钮 |
| 页面级重复实现 | 详情 Tabs、指标条、页脚、错误提示 4 处为页面私有实现；其余按钮为共享类名而非组件 |
| 响应式 | 1100px 以下三列不折叠（优先级问题）；详情网格、配置表单、指标条在窄屏不重排 |
| 实时刷新 | 20 秒轮询会重新把 `loading` 置为 true；空数据时每次轮询都会闪回“正在读取” |

## 本批实施内容（已完成）

### Phase 1：只读审计（本报告）

不修改业务代码。

### Phase 2：看板结构与原语对齐

- PageHead 动作、卡片动作、详情“开始对话 / 保存”改用 `Button`。
- 详情 Tabs 改用共享 `Tabs`，保留 `agent-board-detail-tabs` 作为布局类；补 `role="tabpanel"` 容器。
- Agent 目录按钮补 `aria-pressed`，保留 `.is-selected` 视觉。
- 执行配置表单改用 `Input` / `Select`；`FormData` 字段名与提交逻辑不变。
- 指标条拆分为 4 个可比较指标，修复 4 列空白。

### Phase 3：状态语义

- 初始加载用 `LoadingState`，请求失败用 `ErrorState` + 重试。
- 详情切换时清空旧数据并显示 `LoadingState`；失败显示 `ErrorState` + 重试。
- 保存配置时按钮进入 `loading`，避免重复提交。
- 列空态补充下一步动作；页脚改为独立类并使用 `--ipx-muted`。
- 轮询改为静默刷新，仅首次加载展示骨架。

### Phase 4：样式收敛

- 删除重复 `.agent-board` 规则与死选择器。
- 头像与状态点改为语义 / 中性 Token，移除 Glow。
- 修复 1100px 响应式优先级；详情网格、配置表单、指标条按断点重排。
- 卡片主体使用内缩焦点环，避免被 `overflow: hidden` 裁剪。
- 列内 EmptyState 收紧 padding，避免空态撑满整列。

### Phase 5：验收（已执行）

见下方“实施结果”。

## 实施结果

### 修改文件

| 文件 | 变更 |
| --- | --- |
| `desktop/src/app/pages/AgentBoardPage.tsx` | 动作按钮迁移到 `Button`；详情 Tabs 迁移到共享 `Tabs`；配置表单迁移到 `Input` / `Select`；加载/错误/空态统一；目录选中补 `aria-pressed`；指标条补齐 4 项；详情切换清空旧数据；Agent 目录状态单独映射；工具风险等级显示中文 |
| `desktop/src/herdr.css` | 删除重复与死选择器；头像与状态点改用 Token 并移除 Glow；修复 1100px 响应式优先级；补 760px 断点；卡片内缩焦点环；列内空态与页脚样式 |
| `desktop/src/app/pages/AgentBoardPage.test.tsx` | 新增 3 个用例：分列与目录选中、Tabs 方向键与配置表单控件、首载失败与重试 |
| `desktop/src/ui.ts` | 补充 `waiting_input` / `paused` / `in_progress` 的中文状态映射，避免目录与卡片暴露原始枚举 |
| `docs/design/UI-08-AUDIT.md` | 本报告 |

### 行为变化

- 轮询改为静默刷新：首次加载显示骨架，20 秒轮询不再把空看板切回“正在读取”。
- 切换 Agent 时先清空工具与配置，避免短暂显示上一个 Agent 的数据。
- “运行中 / 排队中”拆成两个指标，指标条不再空出第 4 列。
- 目录状态 `active` 在详情中显示为“待命”，不再暴露原始枚举。
- `waiting_input` / `paused` / `in_progress` 补入共享状态映射，目录最近运行与状态 Chip 不再显示英文枚举。
- 运行卡片主体使用内缩焦点环，`overflow: hidden` 不再裁切键盘焦点。
- 详情配置保存按钮在提交期间进入 `loading`，避免重复提交。

### 验收

| 项 | 结果 |
| --- | --- |
| Desktop TypeScript | `tsc --noEmit` 通过 |
| Desktop 单元测试 | 48 个文件、336 个用例全部通过 |
| Desktop Build | `vite build` 通过；仅有既有的 chunk 体积提示 |
| 明暗截图 | 13 张，位于 `docs/design/audit/2026-12-05-ui08/`（本地产物，不入库） |
| 键盘 / 焦点 | 真实浏览器验证目录卡片与运行卡片 `:focus-visible` 均为 true；Tabs 方向键 / Home / End 由单元测试覆盖 |
| 响应式 | 1440 / 1024 下三列折叠为单列、详情网格折叠；760px 断点补指标、配置表单与详情头重排 |
| 浏览器错误 | 截图脚本无 `pageerror` |

## 遗留问题

1. 共享 `Tabs` 尚未建立 `aria-controls` / `aria-labelledby` 关联；本批只补了 `role="tabpanel"` 与面板标签。若要完整关联，需要给 `Tabs` 增加可选的 tab/panel id 约定。
2. 看板顶层的“刷新”是静默刷新，没有可见的“刷新中”反馈；失败时会显示错误条。
3. 工具绑定与执行配置的详情错误只在对应 Tab 内展示，停留在概览时不会提示详情接口失败。
4. `.stat-row` 仍是页面级结构，本批只修本页 3/4 列错位，未抽成共享 StatStrip。
5. 页面仍保留全卡点击面、目录卡片、运行列表行等自定义按钮结构；它们不是共享 `Button` 的适用范围，后续如需统一应在设计系统中明确“卡片按钮”原语。
6. 视觉回归仍靠人工截图，未接入自动化像素对比。

## 明确不做

- 不改后端 API、请求路径、数据分组规则。
- 不引入拖拽看板；列由运行状态推导，保持只读。
- 不重写 Agent Board 的视觉结构或专业工作区布局。
- 不把 `.stat-row` 抽成共享组件；本批只修本页 3/4 列错位，避免跨页面回归。
- 不合并 Desktop 与 Web 的 React 实现，不引入新的 UI 依赖。
