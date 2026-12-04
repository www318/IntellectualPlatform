# IPX Desktop Guidelines

适用于 `desktop/`（React 19 外壳 + Tauri）。Web 见 `WEB_GUIDELINES.md`。

## 外壳尺寸

几何只有一个来源：`desktop/src/first-session.css` 的 shell 块；表面与组件样式在 `desktop/src/style.css`。

| 区域 | 尺寸 | Token |
| --- | --- | --- |
| titlebar | 42px | `--ipx-header-h` |
| statusbar | 26px | — |
| sidebar | 216px | `--ipx-sidebar-w` |
| tab bar | 40px | `--ipx-tabbar-h` |
| inspector | 默认 320px，可拖拽 300–340px，可隐藏 | `--ipx-inspector-w` / `-min` / `-max` |
| main | 剩余空间，独立滚动 | — |

响应式：

- ≤1120px：收窄 rail 与页面留白。
- ≤900px：隐藏 Inspector 与其拖拽手柄。
- Inspector 显隐在 ≥1440px 默认展开，窄宽度自动折叠（`shell/useShellLayout.ts`）。

## 视觉

- 表面：`--ipx-surface` / `--ipx-surface-2`；画布 `--ipx-bg`；边框 `--ipx-line`。
- 品牌 mark：纯色容器，无渐变、无投影。
- 主按钮：实色品牌蓝；无渐变。
- 静态面板无阴影；只有浮层使用 `--ipx-shadow-overlay`。
- 标题：页面 H1 `--ipx-fs-page`（22px）；面板 `--ipx-fs-section`（16px）；不使用 eyebrow 与装饰图标。

## 五大工作区

- Agent / 知识 / 开发 / 集成 / 企业管理；56 个路由视图，每个视图唯一归属一个工作区（`desktop/src/modes.ts`）。
- 侧栏第一段是五个工作区入口；第二段是当前工作区的页面（首页 + 非详情页），不伪造「最近访问」或项目名。
- 不删除入口，不改变 hash 路由格式，不新增第六个工作区。

## 命令面板

- `⌘K` / `Ctrl+K` 打开；输入控件与终端内不拦截。
- 覆盖：全部视图跳转与布局命令；侧栏搜索按钮触发同一入口。

## Inspector

- 只承载布局与快捷键：重置布局、恢复默认宽度、`⌘K` 说明。
- 不重复主区信息：工作区、当前页面、打开的标签、本工作区页面四块已在 UI-02 删除，它们与标签栏、页面标题、命令面板重复。
- 不展示「选中对象详情」：当前架构没有跨页面的 selection 通道，对象详情由页面自己渲染。
- 宽度记忆使用独立键 `ipx.desktop.shell.inspectorWidth`（默认 320，夹在 300–340），不与对话面板宽度键共用。

## 列表与表格

- 行高 32-36；状态列固定宽；操作靠右。
- 统计使用 StatStrip，最多 4 项；0 值不与主指标同权。
- 空状态无装饰图标；提供主操作。

## 代码工作台

- 保留文件树、编辑器、终端、浏览器、搜索、Git 面板。
- 工具栏高度统一 32-36；面板边框 1px；Tab 高 30-32。
- 终端使用等宽字体；状态色只表达运行状态。
- 1024 宽窗口下不得出现面板重叠或横向页面滚动。

## 无障碍与键盘

- 所有可交互元素可 Tab 到达；焦点可见。
- 快捷键不与输入框冲突；`⌘K` / `Ctrl+K` 命令面板（当前没有侧栏折叠快捷键）。
- 图标按钮有 `aria-label` 与 tooltip。
- 支持 `prefers-reduced-motion`。

## 验收

1. `python3 scripts/sync_design_tokens.py --check`
2. `cd desktop && npm run typecheck && npm test && npm run build`
3. 1440×900 与 1280×800 × Light/Dark 截图（写 `localStorage["ipx-theme"]` 后刷新）
4. 报告必须标注 Tauri 专属区域未验证：Monaco 编辑器、终端、Git 面板、本地文件访问（浏览器 dev server 覆盖不到）
5. `scripts/ui_snapshot.mjs` 仍用旧路由与旧选择器，已失效；改用一次性 Playwright 脚本（放 `/tmp`，不进仓库）
