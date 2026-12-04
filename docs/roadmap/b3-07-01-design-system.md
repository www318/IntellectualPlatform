# B3-07-01 · Design System 规格（第二阶段）

> 阶段：B3-07-01 设计（**尚未实现**；实现在 B3-07-02 基础组件层）
> 基线：`origin/main` 的 `d78cea9`
> 依据：B3-07-00 样式与工程约束审计。核心判断：**样式基础已经存在，缺的是组件层**。

## 0. 现状与结论

| 事实 | 证据 | 结论 |
| --- | --- | --- |
| token 单一源已就绪 | `packages/design-tokens/tokens.css` → `scripts/sync_design_tokens.py:17-26` → `desktop/src/tokens.css` 与 `web/src/styles/tokens.css`（逐字节相同） | **不新建 token 体系**，新组件只消费 `--ipx-*` |
| token 变量集 | `desktop/src/tokens.css:7-105` 基础、`:108-110` light、`:115-156` dark；含 bg/surface/line/ink/brand/ok/warn/danger/info/data-1..4/focus/font/mono/text-*/space-*/radius-*/shadow-overlay/scrim/layout/motion/z-*/selected | 覆盖本阶段所需全部语义位 |
| 兼容别名层 | `desktop/src/style.css:1-56` 把 `--brand` 等旧名映射到 `--ipx-*` | 新代码只用 `--ipx-*`，别名层逐步废弃 |
| 通用基础件不存在 | 无 Button/Input/Select/Modal/Table/Tabs/Card/Badge 组件；基础件以 CSS 类（`.btn/.chip/.panel/.page-head/.trow/.ep-table`）和 HTML 字符串（`ui.ts:122-131` 的 `emptyState()`）两种形态存在 | 本阶段把 CSS 类沉淀为 React 组件 |
| 重复实现 | 11 份独立 `EmptyState`、2 份同名 `DocSection/DocTable`、20+ 处手写 `ep-table`、多份 `StatusChip`、58 处手写 `page-head` | 抽取后删除副本，以静态护栏防止回潮 |
| 样式层双层叠加 | `style.css` 9,614 行 + `herdr.css` 9,074 行；含 32 + 44 处硬编码 hex（多为语法高亮） | 新组件不新增硬编码色值；存量硬编码登记为技术债，不在 B3-07-01 处理 |
| 样式护栏已存在 | `app/style-guard.test.ts`：仅允许 `app/mount.css` 一个 CSS（`:30-32`）、`mount.css` 内容逐字符比对（`:34-40`）、只允许导入 6 张样式表（`:42-50`）、禁止 `rx-` 前缀（`:52-61`） | 沿用该模式扩展为组件层护栏 |

## 1. 使用规则（强制）

1. **只消费 `--ipx-*`**：组件内禁止字面量颜色、禁止 `rgba()` 拼色；需要新语义值时先加到 `packages/design-tokens/tokens.css`，再跑 `scripts/sync_design_tokens.py`，禁止直接改 `desktop/src/tokens.css`（生成文件，带 `do not edit` 头）。
2. **不新增 CSS 文件**：`app/` 下只允许 `mount.css`（`style-guard.test.ts:30-32`）。组件样式一律进入既有 5 张表（`tokens/style/herdr/enterprise/first-session`）或 `app/` 外的样式入口，命名遵循现有 `ep-` / `ws-` / `view-` 前缀约定，禁止 `rx-`。
3. **不引入新样式框架**：不新增 Tailwind / styled-components / emotion；继续用 CSS 变量 + 既有类名体系。
4. **主题自适应**：所有组件必须在 `data-theme="dark"`（桌面默认，`desktop/index.html:2`）与 `light` 下都可读；深浅差异只通过 token 表达。
5. **重型依赖特例**：Monaco 与 xterm 不读 CSS 变量，分别由 `editor.ts:96-103`、`terminal.ts:24-54` 的 `MutationObserver` 显式跟随主题；Cytoscape 用 `getComputedStyle` 读 token（`knowledge-graph/GraphCanvas.tsx:20-22,39-49`）。新组件若需图表，同样走 `getComputedStyle`。

## 2. 组件目录与 API 规格

目标目录：`desktop/src/app/ui/`（与 `shell/`、`hooks/` 同级，属 `app/` 一层）。

```
app/ui/
├── Button.tsx        Input.tsx       Select.tsx
├── Dialog.tsx        Drawer.tsx     Popover.tsx
├── DataTable.tsx     Toolbar.tsx
├── StateViews.tsx    （Empty / Loading / Error）
├── Toast.tsx         （含 Notification）
├── primitives.ts     （cn()、variant 映射、类型）
└── index.ts
```

### 2.1 Button

```tsx
type ButtonVariant = "primary" | "secondary" | "ghost" | "danger";
type ButtonSize = "sm" | "md" | "lg";
interface ButtonProps extends React.ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: ButtonVariant;   // 默认 secondary
  size?: ButtonSize;         // 默认 md
  loading?: boolean;         // 禁用点击并显示 spinner，禁止改变宽度
  icon?: React.ReactNode;    // 图标在文字前
  iconOnly?: boolean;        // 无文字，必须提供 aria-label
}
```
- 语义元素固定为 `<button type="button">`；提交场景显式 `type="submit"`。
- 禁用态用 `disabled` + `aria-disabled`，不使用 `pointer-events:none`。
- 迁移来源：`.btn` / `.btn.primary` 等 CSS 类（`style.css`）与各页面内联按钮。

### 2.2 Input / Select

```tsx
interface InputProps extends React.InputHTMLAttributes<HTMLInputElement> {
  label?: string;            // 有 label 必须渲染 <label for>
  hint?: string;             // 辅助说明
  error?: string;            // 错误态；同时设置 aria-invalid
  fieldId?: string;          // 缺省用 useId()
}
interface SelectProps extends Omit<React.SelectHTMLAttributes<HTMLSelectElement>, "children"> {
  label?: string; hint?: string; error?: string;
  options: { value: string; label: string; disabled?: boolean }[];
  placeholder?: string;
}
```
- 错误态统一由 `error` 驱动，不允许各页面自造红色样式。
- 受控/非受控都支持（`value`/`defaultValue`），不引入表单库。

### 2.3 Dialog / Drawer / Popover

```tsx
interface DialogProps {
  open: boolean; onClose: () => void; title: string;
  children: React.ReactNode; footer?: React.ReactNode;
  size?: "sm" | "md" | "lg";
  dismissible?: boolean;      // 默认 true
}
interface DrawerProps { open: boolean; onClose: () => void; side?: "left" | "right"; width?: number; title: string; children: React.ReactNode; }
interface PopoverProps { open: boolean; onClose: () => void; anchor: HTMLElement | null; placement?: "top" | "bottom" | "left" | "right"; children: React.ReactNode; }
```
- 基座复用现有 `app/confirm.tsx`（Promise 化确认，`useConfirm`，`:42`）的焦点管理与 `Esc` 处理；`Dialog` 抽出后 `confirm.tsx` 改为基于它实现，行为不回退。
- 焦点陷阱、`Esc` 关闭、遮罩点击关闭、`aria-modal`、返回焦点到触发元素，作为组件级默认行为，不交给调用方。
- `src/pair.ts:123-129` 的配对弹窗（依赖静态 DOM 骨架 `#pair-mask`）纳入收口，替代当前"无骨架时退化为 toast"（`ImPage.tsx:295`）。
- 不引入 headless 库；Overlay 用 Portal 渲染到 `document.body`。

### 2.4 DataTable（替代手写 `ep-table`）

```tsx
interface Column<T> {
  key: string;
  header: React.ReactNode;
  width?: number | string;
  align?: "left" | "right" | "center";
  sortable?: boolean;
  render: (row: T, index: number) => React.ReactNode;
}
interface DataTableProps<T> {
  columns: Column<T>[];
  rows: T[];
  rowKey: (row: T) => string;
  loading?: boolean;
  error?: string | null;
  empty?: React.ReactNode;
  onRowClick?: (row: T) => void;
  selection?: { selected: string[]; onChange: (next: string[]) => void };
  density?: "compact" | "normal";
}
```
- 替换 20+ 处 `<div className="ep-table-wrap"><table className="ep-table">`（`ArtifactsPage.tsx:224,271,293`、`PluginsPage.tsx:305`、`PluginDetailPage.tsx:529,717,768`、`PluginMarketPage.tsx:333`、`IntelligencePage.tsx:136,153`、`TemplatesPage.tsx:218`、`KnowledgeGraphPage.tsx:658,721`、`GovernancePanel.tsx:115,176,214`、`OntologyPanel.tsx:138,205`）。
- 排序、分页、选择为组件内建能力，不引入 TanStack Table（原则 4：避免第二套全局状态；表格状态保持局部）。
- 虚拟滚动：行数 > 200 时才启用；否则保持简单 DOM。
- 加载/错误/空态统一由 `StateViews` 渲染，表格不再各自实现。

### 2.5 StateViews（Empty / Loading / Error）

```tsx
interface EmptyStateProps { title: string; description?: string; action?: { label: string; onClick: () => void }; icon?: React.ReactNode; }
interface LoadingStateProps { label?: string; rows?: number; }   // rows>0 时渲染骨架屏
interface ErrorStateProps { title?: string; message: string; retry?: () => void; }
```
- 收口 11 份独立 `EmptyState`（`GuidancePage.tsx:58`、`TeamsPage.tsx:104`、`AgentTimelinePage.tsx:186`、`DatasourcesPage.tsx:30`、`SkillsPage.tsx:85`、`AutomationsPage.tsx:22`、`DevicesPage.tsx:94`、`WorkflowsPage.tsx:92`、`KnowledgePage.tsx:11`、`AgentBoardPage.tsx:163`、`KnowledgeGraphPage.tsx:37`）与共享版 `workspace/panels/shared.tsx:38`。
- 现有 `ui.ts:122-131` 的 `emptyState()` 返回 HTML 字符串，由调用方 `innerHTML` 注入；新组件为 React 版本，旧字符串函数在全部调用点迁移后删除。

### 2.6 Toast / Notification

```tsx
type ToastKind = "info" | "success" | "warn" | "error";
interface ToastOptions { kind?: ToastKind; title?: string; description?: string; durationMs?: number; action?: { label: string; onClick: () => void }; }
function toast(options: ToastOptions): string;      // 返回 id
function dismissToast(id: string): void;
```
- 现状 `ui.ts:9-131` 的 `toast` 直接操作 `#toast-stack` DOM（`:133-141`）；新实现改为 React 渲染，保留同名 API 以免大面积改调用点。
- 容器 `#toast-stack` 由 `app/ui/Toast.tsx` 挂载；`error` 类型不自动消失，其余默认 5s；同一时刻最多 4 条。

### 2.7 PageHead / Toolbar

```tsx
interface PageHeadProps { title: string; description?: string; actions?: React.ReactNode; meta?: React.ReactNode; }
interface ToolbarProps { children?: React.ReactNode; left?: React.ReactNode; right?: React.ReactNode; }
```
- 收口 58 处手写 `<div className="page-head">`；工作区现有 `workspace/PageHead.tsx:1-15` 并入本组件。
- 迁移后页面结构统一为 `PageHead` → `Toolbar`（可选）→ 内容区 `panel`，`view active` 容器保持不变（75 处引用不变）。

## 3. 组件层护栏（扩展 `style-guard.test.ts` 模式）

| 护栏 | 规则 | 实现位置 |
| --- | --- | --- |
| 禁硬编码色值 | `app/ui/**` 与 `app/pages/**` 新代码不得出现字面量 hex/rgb（语法高亮白名单除外） | 扩展 `app/style-guard.test.ts` |
| 禁新增 CSS 文件 | 维持现状：`app/` 仅 `mount.css` | 已在 `style-guard.test.ts:30-32` |
| 禁重复基础件 | 禁止再次出现函数式 `EmptyState` / `DocSection` / `DocTable` 定义 | 新增静态扫描断言 |
| 组件 API 冻结 | `app/ui` 导出符号清单固定，新增需改测试 | 新增导出快照断言 |
| 视图集合不变 | 56 视图与 `PAGE_REGISTRY` 保持一一对应 | 已在 `dispatch.test.ts:13-15` |

## 4. 无障碍与键盘基线

- 所有交互组件可键盘操作；焦点可见（`--ipx-focus` token）。
- Dialog/Drawer/Popover：`Esc` 关闭、焦点陷阱、关闭后焦点归位。
- 表格：行可聚焦、`Enter` 触发行点击、排序按钮带 `aria-sort`。
- 表单：`label` 与控件通过 `for/id` 关联，错误用 `aria-invalid` + `aria-describedby`。
- Toast/Notification：使用 `role="status"`（info/success）与 `role="alert"`（error）。

## 5. 与既有约束的冲突点及处置

| 冲突 | 事实 | 处置 |
| --- | --- | --- |
| Monaco 单例 | `editor.ts:105-110` 全局单例，`mountDiff/mountPatch` 会 `disposeEditors()`；`ChangeReviewDiffPanel.tsx:20-22` 因此不用 Monaco | DataTable/Popover 等新组件不引入编辑器；任何只读代码视图继续原生渲染 |
| Diff 体量上限 | `panels.tsx:846,851` 超过 400 万字符跳过渲染 | 新组件不改变该上限；代码面板仍由工作区负责 |
| `style.css` / `herdr.css` 双层 | 9,614 + 9,074 行，含 76 处硬编码 hex | 本阶段不重构存量；新组件样式放 `herdr.css` 的既有分区，避免再开新层 |
| 主题机制 | 属性驱动 + token 覆盖块，非 `prefers-color-scheme` | 组件不写媒体查询主题分支，只用 token |
| 字体文件未引用 | `assets/fonts/Geist.ttf`、`JetBrainsMono-VVariable.ttf` 无 `@font-face` | 属技术债登记项，不在组件层处理 |

## 6. 交付判定（B3-07-02 的验收口径）

1. `app/ui/` 组件按上文 API 规格实现，导出清单固定。
2. 11 份 `EmptyState`、20+ 处 `ep-table`、58 处 `page-head`、2 份 `DocSection/DocTable` 完成迁移且旧实现删除。
3. `app/` 下仍只有 `mount.css`；新增样式零硬编码色值。
4. `confirm.tsx` 改为基于 `Dialog` 实现，焦点与 `Esc` 行为不回退。
5. `src/pair.ts` 的配对弹窗纳入 `Dialog`，不再依赖静态 DOM 骨架。
6. 护栏测试通过：组件层静态扫描 + 导出快照 + 既有 `dispatch` / `style-guard` 全绿。
