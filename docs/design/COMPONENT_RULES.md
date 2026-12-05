# IPX Component Rules

所有组件基于 `packages/design-tokens/tokens.css`。Web 实现在 `web/src/components/ui.tsx` + `web/src/styles/ui.css`；Desktop 实现在 `desktop/src/ui.ts` 与 `style.css` 对应类。

## Button

- 高度：28（默认）/ 24（sm）/ 32（lg）；padding `0 12px`（sm `0 10px`）；圆角 6。
- primary：`--ipx-brand` 实色 + 白字；hover `--ipx-brand-hover`；active `--ipx-brand-active`。
- secondary：`--ipx-surface` + 1px `--ipx-line-strong`；hover 边框品牌色。
- ghost：透明底，hover `--ipx-surface-2`。
- 危险操作：danger 文本 + 危险边框；不默认填充红色。
- 禁用：40% 不透明度，不改变布局。
- 加载中：保留原文案宽度，文案改为"正在…"或显示 14px 指示器。
- 禁止：渐变、彩色投影、图标在文字左侧除非图标有明确语义。

### Web 实现（UI-06）

- 原语：`web/src/components/ui.tsx` 的 `Button` / `TextButton` / `IconButton` / `Table`；样式只在 `web/src/styles/ui.css`。
- `Button`：`variant`（`secondary` 默认 / `primary` / `ghost` / `danger`）+ `size`（`md` 28 / `sm` 24 / `lg` 32）+ `block`；默认 `type="button"`。
- `TextButton`：行内或表格内的文字动作，对应 `.ipx-text-button`。
- `IconButton`：必须传 `label`（渲染为 `aria-label`），对应 `.ipx-icon-button`。
- `Table`：自带 `.ipx-table-wrap` 横向滚动容器；仅封装 `div.ipx-table-wrap > table.ipx-table` 这一种结构。
- 页面不得再写 `className="button primary"`、`button subtle`、`cx-primary-button`、`cx-secondary-button` 或裸 `<button className="ipx-button">`；旧类与页面级 30/34/38px 尺寸覆盖已删除。
- 页面 CSS 如需布局微调，选择器使用 `.ipx-button` / `.ipx-button.is-primary`，只改间距、宽度或对齐，不重定义高度与颜色。

## Input / Select / Textarea

- 高度 30；圆角 6；边框 `--ipx-line-strong`；placeholder `--ipx-muted-2`。
- focus：边框品牌色 + `--ipx-focus`。
- 错误：边框危险色，下方 11px 说明；不使用红色背景。
- label 与控件间距 6；字段之间 12。
- 搜索框必须有 `aria-label` 或可见 label。

## Dialog

- 最大宽 520；圆角 10；遮罩 `rgba(16,24,40,.44)`；仅浮层阴影。
- 标题 15/600；描述 12 `--ipx-muted`；底部按钮右对齐，主操作在最后。
- 打开时焦点进入首个可操作元素；Tab 循环；Esc 关闭；关闭后焦点回到触发元素。
- 危险确认对话框必须说明影响范围。

## Dropdown / Menu

- 最小宽 160；行高 32；圆角 8；浮层阴影。
- 键盘：上下移动、Enter 选择、Esc 关闭；当前项有明确背景。
- 只放动作，不放说明性长文。

## Tooltip

- 200ms 延迟；深色 `#101828`；11px 白字；最大 240px。
- 不承载关键信息；触屏不依赖 tooltip。

## Tabs

- 高度 32；选中项 2px 品牌色底部指示条；未选中 `--ipx-muted`。
- 不使用胶囊背景、不使用卡片式 Tab。
- Tab 数量 > 7 时改为下拉或分组导航。

## Table / List

- 表头 11px / 500 / `--ipx-muted`，1px 底边；行高 36；单元格垂直居中。
- 数字列右对齐；状态列固定宽度；操作列靠右且不换行。
- hover 行 `--ipx-surface-2`；选中行 `--ipx-brand-soft`。
- 表格不包在阴影卡片中；容器只保留一条外边框或直接贴页面背景。
- 卡片列表仅用于实体有描述、缩略信息或独立操作时；纯字段数据必须用表格。

## Sidebar / Navigation

- 条目高 30；padding `0 9px`；图标 16；文字 12.5-13。
- 激活：`--ipx-brand-soft` + 左侧 2px 品牌标记 + `--ipx-brand-active` 文本。
- 分组标题 11/500 `--ipx-muted`；组间距 16。
- 折叠：宽度 56/64，仅图标，tooltip 显示名称。
- `<900px` Web：抽屉 + 48px 顶栏；Desktop 保持可折叠侧栏。

## Command Palette

- 宽 560；输入 36；结果行 34；圆角 10；`--ipx-z-command`。
- 分组标签 11px；选中行品牌浅底；底部显示 `↑↓ 选择 · ↵ 打开 · esc 关闭`。
- 必须覆盖：视图跳转、新建对话、刷新数据、切换模式、折叠侧栏/Inspector（Desktop）。

## StatusIndicator / Chip

- 圆点 6px + 11px 文本；圆角 4；padding `0 6px`；高度 20。
- 只使用语义四色；不使用发光外圈、不使用渐变。
- 运行状态与风险等级分开映射（见 COLOR_TOKENS）。

## EmptyState

- 无大图标；标题 15/600；说明 12；一个主操作（可选一个次操作）。
- padding 32；居左对齐（表单/列表区域）或居中（整页空态）。
- 文案说明"为什么空"与"下一步做什么"。

## Section / Panel

- 白底 + 1px `--ipx-line` + 圆角 8；头部 padding 12-16；标题 15/600。
- 禁止面板内再套面板；需要分组时用分隔线、次级背景或缩进。
- 面板头部动作最多 2 个；更多动作收进菜单。

## StatStrip

- 最多 4 项；数字 20/600 tabular；标签 11 `--ipx-muted`。
- 只在指标可行动或可比较时展示；0 值指标不占用首屏。
- 不使用独立卡片、不使用图标、不使用彩色背景。

## DataViz

- 颜色只用 `--ipx-data-*`；网格线 `--ipx-line`；轴标签 11。
- 禁止渐变填充、3D、装饰性阴影。
- 图表必须有标题与单位；空数据展示 EmptyState，不画空坐标系。

## 桌面端尺寸令牌（UI-01）

桌面端覆盖块提供控件与外壳尺寸令牌，外壳与页面只引用令牌：

| Token | 值 | 用途 |
| --- | --- | --- |
| `--ipx-control-h` | 34px | 输入、选择器 |
| `--ipx-control-h-sm` | 32px | 按钮、紧凑控件、侧栏搜索 |
| `--ipx-control-h-xs` | 28px | 小号按钮（表格行内、弹层底部） |
| `--ipx-control-h-lg` | 38px | 大号控件、主要操作按钮 |
| `--ipx-header-h` | 42px | titlebar、面板头部最小高度 |
| `--ipx-tabbar-h` | 40px | 标签栏 |
| `--ipx-sidebar-w` | 216px | 左侧工作区导航 |
| `--ipx-inspector-w` / `-min` / `-max` | 320 / 300 / 340px | Inspector |

UI-07 已把 `app/ui` 组件对齐到桌面尺寸令牌，同时保留 Desktop 与 Web 的尺寸差异：

- Desktop Button：默认 32（`--ipx-control-h-sm`）/ `sm` 28（`--ipx-control-h-xs`）/ `lg` 38（`--ipx-control-h-lg`）；图标按钮为同尺寸正方形。
- Desktop Input / Select：34（`--ipx-control-h`）。
- Desktop Tabs：32 高、2px 品牌色下划线，与上方通用 Tabs 规则一致。
- Web（UI-06）仍为 28 / 24 / 32，两组尺寸不得互相覆盖。
- 页面 CSS 不得再写死按钮或输入框高度，只能引用上述令牌。

## 实现约束

1. 同类组件只允许一个实现；页面私有重复实现必须删除。
2. 新组件先进入共享原语，再被页面使用。
3. 组件不得直接写颜色值；只引用 token。
4. 语义色（ok/warn/danger/info 及 soft）与字号必须来自共享 Token；平台样式只允许覆盖品牌色、桌面中性表面和外壳/控件尺寸（见 `COLOR_TOKENS.md`）。
