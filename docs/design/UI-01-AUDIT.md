# IPX UI-01 只读审计报告

> 依据：仓库实际源码，未修改任何代码。审计时间 2026-12-05。
> 范围：`packages/design-tokens/`、`desktop/src/{tokens.css,style.css,herdr.css,enterprise.css}`、`desktop/src/app/{shell,ui,pages}`、`web/src/{styles,layout.css,components,navigation.ts}`。
> 说明：本轮之前已完成的 5 个桌面组件提交（Dialog 复用、Tabs、对比度、Inspector 默认收起）已计入现状。

## 一、结论摘要

1. **共享 Token 在 Desktop 被整体替换，而非局部覆盖。** 品牌色之外，中性色、语义色、字体、字号、侧栏宽度均被重写；共享 Token 的变更不会改变 Desktop 外观。
2. **Web 没有真正的组件层。** `web/src/components/ui.tsx` 只提供页面头、Tabs、Dialog、空态、错误行、骨架、Field；按钮和表格全是页面内手写（315 个原生 `<button>`、17 个原生 `<table>`）。
3. **Desktop 组件层已成形但覆盖率不足。** `desktop/src/app/ui/` 有 12 个共享组件，但页面里仍有 329 处手写 `btn` 类按钮、178 个 `chip`、10 个原生表格、51 处 `ep-error`、23 处 `admin-error`。
4. **导航差异属于“双端定位不同 + 命名不统一”的混合问题。** 两端都是 5 个工作台，但名称、分组和职责划分不同；部分同一对象跨端叫法不同，是真实的认知成本。
5. **主题、响应式、无障碍均有可证实缺口。** Web 的暗色 Token 实际不可达；两端断点体系不同；多个 tablist 与自建弹层缺少完整键盘语义。

## 二、Token 清单与双端差异

### 2.1 共享 Foundation（`packages/design-tokens/tokens.css`）

| 类别 | 代表变量 | 共享值（浅色） | 共享值（深色） |
|---|---|---|---|
| 背景/表面 | `--ipx-bg` / `--ipx-surface` / `--ipx-surface-2` | `#f5f6f8` / `#ffffff` / `#fafbfc` | `#0e1015` / `#141821` / `#181d27` |
| 文字 | `--ipx-ink` / `--ipx-ink-3` / `--ipx-muted` | `#101828` / `#475467` / `#667085` | `#edf0f5` / `#a3adbc` / `#838da0` |
| 品牌 | `--ipx-brand` / `--ipx-brand-soft` | `#2563eb` / `#eef4ff` | `#6f9bff` / 14% 透明 |
| 语义 | `--ipx-ok` / `--ipx-warn` / `--ipx-danger` / `--ipx-info` | `#067647` / `#b54708` / `#b42318` / `#175cd3` | `#5fd39a` / `#e8b36b` / `#f07d72` / `#82aaff` |
| 字体 | `--ipx-font` / `--ipx-mono` | 系统字体栈 | 同左 |
| 字号 | `--ipx-text-11…24` | 11/12/13/15/20/24 | 同左 |
| 间距 | `--ipx-space-1…16` | 4–64px | 同左 |
| 圆角 | `--ipx-radius-xs…lg` | 4/6/8/10 | 同左 |
| 阴影 | `--ipx-shadow-overlay` | 仅浮层 | 更深 |
| 布局 | `--ipx-sidebar-w` / `--ipx-page-max` | 224px / 1280px | 同左 |

同步链路：`packages/design-tokens/tokens.css` → `web/src/styles/tokens.css`、`desktop/src/tokens.css`（脚本 `scripts/sync_design_tokens.py`）。

### 2.2 Desktop 的全量覆盖（`desktop/src/style.css:61-165`）

文件头注释已声明这是有意覆盖（`style.css:56-59`），但覆盖范围远超“平台专属变量”：

| Token | 共享 | Desktop 浅色 | Desktop 深色 | 影响 |
|---|---|---|---|---|
| `--ipx-brand` | `#2563eb` | `#397ed8` | `#5b9bea` | 主按钮、链接、选中态整体偏青蓝 |
| `--ipx-ok` | `#067647` | `#16845f` | `#52bf91` | 成功态色相不同 |
| `--ipx-warn` | `#b54708` | `#a86d19` | `#dfad5c` | 警示态色相不同 |
| `--ipx-danger` | `#b42318` | `#c2413a` | `#ec8078` | 危险态色相不同 |
| `--ipx-info` | `#175cd3` | `#2869b2` | `#78adef` | 信息态色相不同 |
| `--ipx-bg` | `#f5f6f8` | `#f3f5f8` | `#171b24` | 深色不是共享深色的加深，而是另一套灰蓝 |
| `--ipx-font` | 系统栈 | Inter + 系统回退 | 同左 | 两端字形不同 |
| `--ipx-sidebar-w` | 224px | 216px | 同左 | 布局差异 |
| 字号 | 11–24 | 新增 14/16/22 | 同左 | Desktop 有更细的 14px 正文层 |

另外新增 Desktop 专属控制尺寸：`--ipx-control-h 34px`、`--ipx-header-h 42px`、`--ipx-inspector-w 320px`（`style.css:111-124`）。

**判断**：品牌与窗口/侧栏/检查器尺寸可视为平台专属；语义色、中性色、字体栈整体替换属于分叉，应明确治理规则。

### 2.3 Web 侧

- `web/src/styles/tokens.css` 与共享源一致，没有品牌覆盖。
- `web/src/layout.css:4-10` 仅增加页面留白与面板圆角别名，未覆盖颜色。
- Web 页面是否统一消费变量：样式层基本使用 `--ipx-*`，但 TSX 中仍有 26 处字面量颜色、CSS 中 55 处十六进制值。

## 三、组件重复与分叉清单

| 组件 | Desktop 现状 | Web 现状 | 主要差异 |
|---|---|---|---|
| Button | `app/ui/Button.tsx`，variant/size/loading/icon | **无共享 Button**，315 个原生 `<button>` | Desktop 有 437 处 `btn` 类按钮；Web 靠 `ipx-button` 类名（仅 39 处） |
| Input / Select | `Input.tsx` / `Select.tsx`，label/hint/error + aria | `Field` 包裹原生素件 | Web 缺 `aria-invalid`/`aria-describedby` 统一封装 |
| Dialog | `app/ui/Dialog.tsx`，size/dismissible/closeOnMask + 焦点圈定 + inert | `ui.tsx:248-312`，无 size/遮罩策略，Tab 循环但无焦点归还与 inert | 关闭行为、宽度、可访问性不同 |
| Tabs | `app/ui/Tabs.tsx`（role/aria/方向键/roving），12 个页面已用 | `ui.tsx:66-93`，有 role/aria-selected，**无方向键与 roving tabIndex** | Web 键盘不可用 |
| Table | `DataTable.tsx`（loading/error/empty/pagination/density） | **无 Table 组件**，17 个原生 `<table>` | 表头、密度、空态行为各自实现 |
| Badge/Chip | 无组件，178 处 `<span className="chip">` | `StatusChip`（tone + dot） | 语义色映射与圆点规范不同 |
| Empty | `StateViews.EmptyState`（`.empty`） | `ui.tsx EmptyState`（`.ipx-empty`） | 类名体系与对齐方式不同 |
| Error | `ErrorState` + 51 处 `ep-error` + 23 处 `admin-error` | `ErrorLine`（`.ipx-alert`）+ 页面局部错误 | 三种以上错误视觉并存 |
| Page header | `PageHead` + 多份本地 `AdminHead` | `PageHeader`（`.ipx-page-head`） | 页面头结构、meta 位置不同 |
| Toast | `Toast.tsx` | 未见共享 Toast | Web 反馈方式不统一 |

优先统一顺序建议：Button → Table → Tabs → Dialog → Badge/Chip → Empty/Error。

## 四、颜色与字体使用情况

| 指标 | Desktop | Web |
|---|---|---|
| CSS 行数 | 21,029（style 9,592 / herdr 9,510 / enterprise 1,927） | 2,679 |
| CSS 十六进制颜色 | 127 | 55 |
| TSX 字面量颜色 | 24 | 26 |
| `font-size: Npx` 声明 | 583 | 9 |
| `font-family` 声明 | 71 | — |
| `!important` | 12 | — |

观察：

- Desktop 的字号仍以像素字面量为主（583 处），Token 只覆盖了一部分；新增 14/16/22 后，共享字号与本地字号并存。
- `style.css` 与 `herdr.css` 存在同一组件的重复样式层（例如 admin 组件在 `style.css` 中先定义、后在文件末尾再覆盖），是维护成本的主要来源。
- 上一轮已把 `--ipx-muted` / `--ipx-muted-2` 提到 AA，但 Web 仍使用共享的 `#98a2b3`（浅色下用于小字时不达 AA）。

## 五、Shell、导航与职责重叠

### 5.1 两端导航对照

| 端 | 一级结构 | 示例 |
|---|---|---|
| Desktop | 5 个工作区：Agent / 知识 / 开发 / 集成 / 管理（`desktop/src/modes.ts:85-292`） | 管理下含能力中心、插件、工具与 MCP、本地设备、手机与 IM |
| Web | 5 个工作台：Workspace / Knowledge Studio / Agent Studio / Execution / Governance（`web/src/navigation.ts:151-308`） | Governance 下含审批、审计、策略、设置 |

**判断：部分成立。** 两端都是 5 个一级入口，但：

- 命名不一致：Agent ↔ Agent Studio、知识 ↔ Knowledge Studio、管理 ↔ Governance。
- Desktop 有“开发 / 集成”两个构建者工作区，Web 没有对应入口；Web 有独立 Execution，Desktop 的执行页分散在 Agent 与管理工作区。
- 同一对象跨端叫法不同（例如工具授权相关页面在 Desktop 叫“能力中心 / 工具与 MCP”，Web 归入 Agent Studio“MCP 工具”）。

### 5.2 Shell 区域职责

- Sidebar：只渲染 5 个工作区入口 + 当前工作区页面（`Sidebar.tsx:17-48`），职责清晰。
- Main Tabs：已打开页面 + 当前工作区的页面菜单 + 布局菜单（`Shell.tsx:125-176`）。
- Inspector：默认收起，仅布局与快捷键（本轮已改）；专业页面另有自己的详情面板（Tools/MCP/Change Review/Command Center）。
- **P0 判断成立**：全局 Inspector 与专业页面详情面板仍可能同时出现，信息类型不同但空间竞争真实存在；Inspector 已默认收起，风险降低但职责边界仍需在规范中写死。

### 5.3 Agent Board / Command Center / Run Timeline

| 页面 | 定位 | 证据 |
|---|---|---|
| Agent Board | 当前正在发生什么，20s 轮询的看板 | `AgentBoardPage.tsx:9-14` |
| Agent Command Center | 任务树 + 拓扑 + Agent 详情 + 执行时间线 | `AgentCommandCenterPage.tsx:1-15` |
| Agent Timeline / Run Detail | 单次运行的事件流、步骤、成本、错误 | `AgentTimelinePage.tsx:1-20`、`RunDetailPage.tsx:1-22` |

**P1 判断成立**：三处都展示运行事件与状态，只是粒度不同（看板 / 编排 / 单次运行）。需要明确“总览→编排→单次诊断”的进入关系，避免同一事件在三个页面重复消费同一 API。

## 六、响应式

- Desktop 共 35 条媒体查询，使用 12 个不同断点：1280 / 1180 / 1100 / 1080 / 980 / 960 / 900 / 880 / 860 / 820 / 760，另有 `prefers-reduced-motion`。
- Web 共 10 条媒体查询，断点为 1439 / 1180 / 960 / 900 / 720 / 640。
- Desktop Shell 在 `<1280px` 自动收起 Inspector（本轮实现）；更窄时由各页面自己的断点决定是否变成单列。
- 问题：断点不是一套尺度，同一类页面在不同宽度下的折行/隐藏行为不可预测；Web 与 Desktop 也没有共享的断点 Token。

## 七、主题

- Desktop：`theme.ts` 提供 system/light/dark，默认 **dark**，写入 `localStorage["ipx-theme"]` 并同步 `<html data-theme>`；Monaco 与 xterm 跟随（`editor.ts:96-103`、`terminal.ts:35`）。
- Web：`tokens.css` 定义了完整的 `:root[data-theme="dark"]`，但全仓只有手机控制台 `PhoneConsole.tsx:27-32,256-262` 使用自己的 `ipx-phone-theme`；**Web 主应用没有任何设置 `data-theme` 的入口**，暗色 Token 实际不可达。
- Desktop 的暗色不是共享暗色的派生，而是另一套灰蓝色板（见 2.2）。

## 八、无障碍

已确认的缺口：

1. **Main Tabs 的 tablist 结构不纯**：`Shell.tsx:125-176` 的 `role="tablist"` 直接包含“页面菜单”“布局”两个非 tab 按钮；tab 无 roving tabIndex，也没有左右方向键处理。
2. **自建 tablist 缺键盘**：Change Review、Knowledge Graph、Workspace Context/Chat、Agent Inspector 共用 6+ 套自建 tablist；Web 的 `ui.tsx Tabs` 同样没有方向键与 roving tabIndex。
3. **自建 dialog 缺完整焦点管理**：Sidebar 账号菜单、Workspace 文件搜索、Chat 技能选择、Context 预览等使用 `role="dialog"`，但没有统一的 Esc/焦点圈定/焦点归还；Web Dialog 有 Tab 循环但没有焦点归还与背景 inert。
4. **可点击行/卡片缺 `focus-visible`**：表格行与看板卡片的点击态主要靠 hover；键盘用户无法感知当前目标（本轮未覆盖）。
5. **对比度**：Desktop 上一轮已把 muted 系提到 AA；Web 的共享 `--ipx-muted-2: #98a2b3` 在浅色表面仍低于 4.5:1，且用于 11–12px 辅助文字。
6. **ARIA 一致性**：Desktop Sidebar、Tools 列表使用 `aria-current`，方向正确；但页面级 Tabs 上一轮前存在两套实现，现已统一到 `app/ui/Tabs`，Web 尚未跟进。

## 九、对文档五个架构级问题的核实

| 文档判断 | 结论 | 说明 |
|---|---|---|
| P0 Desktop/Web 导航不统一 | **部分成立** | 两端都是 5 个一级入口，但命名、分组、职责不同；跨端同名对象叫法不一致 |
| P0 全局 Inspector 与专业详情面板职责不清 | **成立（风险已降低）** | Inspector 已默认收起；但“全局上下文 / 页面详情”的边界尚未写成规范 |
| P1 WorkspacePage 状态过于集中 | **成立** | `WorkspacePage.tsx` 超过 2,000 行，文件、Git、终端、浏览器、对话状态集中协调 |
| P1 Agent Board / Command Center / Run Timeline 职责重叠 | **成立** | 三处都消费运行事件，粒度不同但入口关系未定义 |
| P1 Desktop 与 Web 实际 Token 有差异 | **成立且比文档描述更广** | 不只是品牌色，语义色、中性色、字体、字号、侧栏宽度均被 Desktop 覆盖 |

## 十、UI-01 后续阶段建议入口

本报告不修改代码。建议第二阶段按以下顺序收敛：

1. **治理规则先行**：在 `docs/design/COLOR_TOKENS.md` / `DESIGN_SYSTEM.md` 明确“共享 Foundation / 平台专属布局变量 / 允许覆盖的例外”。
2. **Token 收敛**：把 Desktop 的语义色、字体栈回收到共享层；仅保留品牌色与窗口/侧栏/检查器尺寸作为平台变量（需产品确认）。
3. **组件补齐**：Web 增加 Button/Table/Badge/Toast；Desktop 把手写 `btn`、`chip`、`ep-error/admin-error` 收口到共享组件。
4. **Shell 规范**：Main Tabs 改为纯 tablist（菜单移出）+ 方向键；Inspector 与页面详情面板互斥规则写入规范。
5. **验收**：两端 typecheck / 单测 / Light-Dark 截图 / 键盘走查。

## 附：关键证据索引

- Token：`packages/design-tokens/tokens.css:5-154`；`desktop/src/style.css:61-165`；`web/src/layout.css:4-10`
- Shell：`desktop/src/app/shell/Shell.tsx:125-203`；`Sidebar.tsx:197-243`
- 主题：`desktop/src/theme.ts:11-52`；`web/src/styles/tokens.css:113-154`；`web/src/phone/PhoneConsole.tsx:27-32`
- 导航：`desktop/src/modes.ts:85-292`；`web/src/navigation.ts:151-308`
- 组件：`desktop/src/app/ui/`；`web/src/components/ui.tsx:10-312`
- 运行视图：`AgentBoardPage.tsx:9-14`；`AgentCommandCenterPage.tsx:1-15`；`AgentTimelinePage.tsx:1-20`；`RunDetailPage.tsx:1-22`
