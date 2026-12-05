# UI-10 Development Workspace 审计

基线：`acdda59 refactor(command-center): 收敛指挥中心共享组件与键盘语义`（UI-09 已完成）
范围：`desktop/src/app/pages/WorkspacePage.tsx`、`desktop/src/app/pages/workspace/**`、`desktop/src/herdr.css` 与 `desktop/src/style.css` 中的 `.ws-*` 样式块、`desktop/src/app/ui/**`、`docs/design/COMPONENT_RULES.md`、`COLOR_TOKENS.md`
性质：只读审计；本报告之外不修改业务代码，审计结论作为本阶段实施依据。

## 结论

开发工作区的四区结构（文件树 / 编辑器 + Diff / 终端 / AI 对话 + 浏览器 + 审阅）与数据流（`workspaceApi` / Tauri 命令 / Monaco / xterm / 子 WebView）完整，**不重写面板与数据层**。缺口集中在四类：

1. **图标按钮缺少可读名称**：`WorkspaceToolbar` 的 8 个图标、编辑器页签关闭、浏览器工具栏、终端标签与动作条、ChatPanel 标题栏都只设置 `title`，读屏与键盘用户拿不到名称；工具栏开关没有 `aria-pressed`。
2. **私有状态实现**：Git 面板、文件树、终端、Diff / 文件 / Stash / 提交详情、文件历史与 Blame 使用 `.ws-file-panel-empty`、`.ws-placeholder`、`.ws-terminal-state` 等裸文本，加载、错误、空态语义混用；错误态有的没有重试，空态缺少“为什么空 + 下一步”。
3. **交互语义缺口**：`SidePanelHead` 的“文件 / 更改”是普通按钮且没有选中语义；`SidePanelHead` 的关闭按钮没有任何点击处理（死按钮）；终端标签是可点击 `div`，无法键盘聚焦；工具栏下拉菜单没有菜单项角色与方向键移动。
4. **样式违规**：`.ws-*` 中存在 9px / 10px 字号、`#fff` 与 `#b45309` 一类硬编码语义色、状态点外发光、同色 `linear-gradient` 空壳；浏览器面板与 ChatPanel 的局部状态样式重复。

## 组件差异矩阵

| 区域 | Current | Target | Gap | Tests |
| --- | --- | --- | --- | --- |
| 工作区标题 | `workspace/PageHead.tsx` 包装共享 `PageHead` | 共享 `PageHead` | 已合规 | 无 |
| 图标工具栏 | `.ws-main-icon` + `title`，无 `aria-label` / `aria-pressed` | 共享语义：可读名称 + 开关状态 | 读屏无法识别按钮与开关状态 | 无 |
| 切换文件夹菜单 | `role="menu"`，条目为普通按钮/div，无方向键 | `menuitem` / `menuitemradio` + 方向键 + 焦点进入与归还 | 键盘用户无法在菜单内移动，打开后焦点仍停在触发器 | 无 |
| 文件 / 更改切换 | 普通按钮，无 `aria-selected`，关闭按钮无行为 | `role="tablist"` + `aria-selected`；关闭按钮接回调 | 选中状态不可读；关闭按钮是死按钮 | 无 |
| 文件树 | `.ws-file-panel-empty`：`正在加载目录…` / `目录为空` | `LoadingState` / `EmptyState`（说明下一步） | 状态语义与文案不合规 | 无 |
| Git 面板状态 | `.ws-file-panel-empty` 裸文本：非仓库 / 读取中 / 错误 / 干净 | `EmptyState` / `LoadingState` / `ErrorState`（重试） | 错误无重试，空态无下一步 | 无 |
| Diff / 文件 / Stash | `.ws-placeholder` 裸文本，错误用 `.io-block danger` + `btn sm` | `LoadingState` / `ErrorState` | 私有状态实现 | 无 |
| 提交详情 / 文件历史 / Blame | `.ws-placeholder` + 内联 `btn sm` 重试 | `LoadingState` / `ErrorState` | 私有状态实现 | 无 |
| 编辑器页签 | 关闭按钮只有 `title="关闭"` | `aria-label` 含文件名 | 图标按钮无名称 | 无 |
| 终端标签 | 可点击 `div`，无键盘与选中语义 | `role="tablist"` + `button role="tab"` + `aria-selected` | 键盘无法切换终端 | 无 |
| 终端动作条 | 6 个图标按钮仅 `title` | `aria-label` | 图标按钮无名称 | 无 |
| 终端空 / 错误态 | `.ws-terminal-state` / `.ws-terminal-error` + `btn sm` | `EmptyState` / `LoadingState` / `ErrorState` + 共享 `Button` | 私有状态实现 | 无 |
| 浏览器工具栏 | 8 个图标按钮仅 `title`，收藏/视图无 `aria-pressed` | `aria-label` + `aria-pressed` | 开关状态不可读 | 无 |
| ChatPanel 标题栏 | 5 个图标按钮仅 `title` | `aria-label` | 图标按钮无名称 | 无 |
| 字号 | `.ws-*` 中 9px / 10px 共 40+ 处 | 11px 基座 | 违反字号阶 | 无 |
| 硬编码颜色 | `.ws-git-commit-btn` `#fff`、浏览器状态 `#b45309` / `#15803d` / `#b91c1c`、终端状态点 `rgba(...)` | `--ipx-*` 语义 Token | 未走共享语义色 | 无 |
| 装饰性效果 | `.ws-term-dot.on` 外发光；`.ws-term-bar` 同色渐变；终端 active 标签阴影内联 rgba | 去发光 / 去空壳渐变 / Token 阴影 | 违反“无 Glow / 无渐变” | 无 |
| 响应式 | 文件树、对话宽度可拖拽；工具栏按停靠位重排；窄屏靠列宽收缩 | 保留拖拽与停靠；1024px 不横向溢出 | 无独立断点，需截图验证 | 无 |

## 专项检查

| 检查项 | 结果 |
| --- | --- |
| CSS 是否重复定义组件样式 | 是。`.ws-file-panel-empty`、`.ws-placeholder`、`.ws-terminal-state`、`.ws-terminal-error` 复制状态语义；`.ws-side-tab` 复制 Tabs 语义 |
| 组件是否硬编码颜色 | 是。浏览器状态、Git 提交按钮、终端状态点存在字面量颜色；ChatPanel 的 hljs 语法色属于代码主题，保留 |
| 是否使用共享语义 Token | 大多数颜色、边框、字号已用 Token；字号与少量语义色越界 |
| 键盘导航是否完整 | 终端标签、工具栏菜单不完整；其余面板按钮可 Tab |
| Focus 是否可见 | 全局 `:focus-visible` 为 2px 品牌色；工具栏与菜单项继承该规则 |
| Dialog / Popover / Drawer | 工作区不使用共享 Dialog/Drawer；工具栏菜单需要焦点进入与归还 |
| 表格是否支持键盘操作 | 工作区无 DataTable；文件树、历史、Blame 均为按钮/只读列表 |
| Icon-only Button 是否有 aria-label | 否，工具栏 / 浏览器 / 终端 / ChatPanel 共 25+ 个只有 `title` |
| 页面级重复实现 | 状态组件 8 处、菜单 1 处、页签 1 处、关闭按钮 1 处 |
| 响应式 | 依赖面板拖拽与 `hidden` 常驻挂载；需要 1024px 截图复核 |

## 实施计划

### Phase 1：只读审计（本报告）

不修改业务代码。

### Phase 2：原语与可访问性

- 工具栏图标补 `aria-label` 与 `aria-pressed`；切换菜单补 `menuitem` / `menuitemradio`、方向键、Home/End、焦点进入与归还。
- 文件 / 更改切换补 `tablist` / `aria-selected`；关闭按钮接 `onClosePanel`，真正收起文件面板。
- 编辑器页签关闭、浏览器工具栏、终端标签与动作、ChatPanel 图标补可读名称；终端标签改为可聚焦 `tab`。
- 浏览器收藏与视图切换补 `aria-pressed`。

### Phase 3：状态语义与样式收敛

- 文件树、Git 面板、Diff / 文件 / Stash、提交详情 / 文件历史 / Blame、终端统一使用 `EmptyState` / `LoadingState` / `ErrorState`；错误态提供重试，空态说明下一步。
- `.ws-*` 的 9px / 10px 字号统一为 11px。
- 语义色改 Token；移除状态点发光与同色渐变；终端 active 标签阴影改用 Token。
- 保留代码高亮主题色与二进制透明棋盘格（功能性，非装饰）。

### Phase 4：验收

- 新增工作区 UI 测试：工具栏名称与开关状态、菜单方向键、侧栏页签与关闭、终端页签键盘切换。
- `tsc --noEmit`、全量单元测试、`vite build`。
- 明暗主题与 1024px 截图、键盘与焦点检查。

## 实施结果

### 修改文件

| 文件 | 变更 |
| --- | --- |
| `desktop/src/app/pages/WorkspacePage.tsx` | 应用壳没有 `#chrome-dock` 宿主时把工具栏兜底渲染到工作区顶部（修复整条工具栏消失）；文件 / Git 面板传入收起回调 |
| `desktop/src/app/pages/workspace/WorkspaceToolbar.tsx` | 图标按钮补 `aria-label` / `aria-pressed`；菜单补 `menuitem` / `menuitemradio`、方向键 / Home / End、打开后焦点进入、关闭后焦点归还 |
| `desktop/src/app/pages/workspace/panels.tsx` | 文件树 / Git / Diff / 文件 / Stash / 提交详情 / 文件历史 / Blame / 终端统一 `EmptyState` / `LoadingState` / `ErrorState`；终端标签改 `tablist` / `tab` + 方向键；页签关闭、浏览器与终端图标补可读名称与开关状态 |
| `desktop/src/app/pages/workspace/panels/files.tsx` | 目录加载与空态改用共享状态组件，空态说明下一步 |
| `desktop/src/app/pages/workspace/panels/shared.tsx` | 侧栏“文件 / 更改”补 `tablist` / `aria-selected`；关闭按钮接回调并补名称 |
| `desktop/src/app/pages/workspace/panels/git-detail.tsx` | 提交详情 / 文件历史 / Blame 改用共享状态组件，错误可重试 |
| `desktop/src/app/pages/workspace/ChatPanel.tsx` | 标题栏 5 个图标按钮补 `aria-label` |
| `desktop/src/herdr.css` | `.ws-*` 9px / 10px 字号统一 11px、11.5px 统一 12px；终端栏去同色渐变；终端激活页签阴影改 `--ipx-shadow-xs`；历史激活点去发光；新增工具栏兜底容器 |
| `desktop/src/style.css` | `.ws-*` 字号同批收敛；Git 提交按钮改 `--ipx-on-brand`；浏览器状态色改 `--ipx-ok` / `--ipx-warn` / `--ipx-danger` 与 soft Token；终端在线点去发光 |
| `packages/design-tokens/tokens.css` | 新增 `--ipx-on-brand` 与 `--ipx-shadow-xs`（明暗两套），并同步生成 `desktop/src/tokens.css`、`web/src/styles/tokens.css` |
| `desktop/src/app/pages/workspace/workspace-ui.test.tsx` | 新增 7 个用例：工具栏名称与开关状态、菜单焦点与方向键、焦点归还、侧栏页签与关闭、终端页签键盘切换、空终端动作 |
| `docs/design/UI-10-AUDIT.md` | 本报告 |

### 行为变化

- 工具栏在缺少应用壳停靠宿主时不再整体消失，而是固定在工作区顶部右侧。
- 键盘打开“切换文件夹”或“图标栏位置”菜单后，焦点进入第一项，方向键 / Home / End 可移动，Esc 关闭后焦点回到触发按钮。
- 文件 / 更改成为真正的页签语义；侧栏关闭按钮现在会收起文件面板。
- 终端标签可以用 Tab 聚焦、方向键切换；空终端与启动失败分别给出新建动作与重试。
- Git 面板错误可原地重试；文件树、空工作区、空提交、空文件历史与空 Blame 都说明“为什么空 + 下一步”。

### 验收

| 项 | 结果 |
| --- | --- |
| Desktop TypeScript | `tsc --noEmit` 通过 |
| Desktop 单元测试 | 50 个文件、347 个用例全部通过 |
| Desktop Build | `vite build` 通过；仅有既有的 chunk 体积提示 |
| 明暗截图 | 6 张，位于 `docs/design/audit/2026-12-05-ui10/`（本地产物，不入库） |
| 键盘 / 焦点 | 真实浏览器验证菜单焦点进入菜单项、方向键移动、Esc 后焦点回到“切换文件夹”；截图脚本无 `pageerror` 与 console error |
| 响应式 | 1440 与 1024 均无横向溢出；文件树 / 编辑器 / Git / 对话同屏可见 |
| 真实工作区验证 | 通过 `window.isTauri` + `__TAURI_INTERNALS__` 模拟 Tauri 命令，在浏览器中渲染真实工作区页面并完成截图 |

## 遗留问题

1. 工具栏停靠宿主 `#chrome-dock` 在应用壳中不存在；本批用工作区内联兜底，后续若要恢复标题栏停靠，需要在 Shell 中补宿主节点。
2. 终端高度拖拽条只有指针操作，没有键盘调整等价路径。
3. ChatPanel 的历史对话与位置菜单仍只有 `role="menu"`，没有菜单项方向键与焦点归还；本批只覆盖工作区工具栏菜单。
4. 代码高亮（hljs）仍使用主题内固定色值，属于代码配色而非界面语义色，未并入 `--ipx-*`。
5. 二进制预览的透明棋盘格保留 `repeating-conic-gradient`，属于功能性背景，未按装饰渐变处理。
6. 视觉回归仍靠人工截图，未接入自动化像素对比。

## 明确不做

- 不改 `workspaceApi` / Tauri 命令 / Monaco、xterm、子 WebView 生命周期。
- 不重写四区布局与拖拽尺寸逻辑，不改变专业工作区信息密度。
- 不把终端标签改成共享 `Tabs` 的受控数据模型（xterm 宿主生命周期由 WorkspacePage 管理）。
- 不引入新的 UI 依赖，不合并 Desktop 与 Web 的 React 实现。
