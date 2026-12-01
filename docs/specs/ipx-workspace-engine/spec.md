# IPX Workspace Engine · M1 技术设计

> 状态：草案，待确认后实施  
> 范围：M1 — Layout Schema、Tab Runtime、预设、动态标题、持久化与导入导出  
> 原则：只包装现有视图，不改造 Agent / Run / Task 业务状态，不新增后端接口

## 1. 背景与目标

Herdr Gallery 真正值得 IPX 借鉴的是：**Layout 是窗口级 UI 数据，Mod 是受控能力扩展**；布局可以保存、分享、由 Agent 生成，但不会侵入业务状态。

M1 的目标不是一次做完整的可拖拽面板系统，而是先建立一层稳定的“工作空间壳”：

1. 用 Tab 组织现有视图，而不是单页切换。
2. 定义可持久化、可校验、可迁移的布局 Schema。
3. 提供 4 个可直接使用的预设。
4. Tab 标题跟随 Task / 文件 / 知识库等上下文变化。
5. 布局可保存、重置、导入、导出。

M1 结束后，用户已经可以把 IPX Desktop 调成自己的工作方式；M1.1/M2 再在此基础上增加拖拽分屏、Agent Board、Timeline 和 Gallery。

## 2. 现状与约束

| 事实 | 代码位置 | 对 M1 的影响 |
| --- | --- | --- |
| 视图由 `ViewName` + hash 路由驱动 | `desktop/src/router.ts:7-45` | 布局不能取代路由；Tab 必须与路由保持同步 |
| `PANEL` 把视图映射为固定 DOM id | `desktop/src/main.ts:133-172` | 现有视图是**单例**，同一视图不能同时出现两份 |
| `paint()` 只激活一个 `.view`，按需重写 `innerHTML` | `desktop/src/main.ts:1079-1117` | Tab 切换可以复用同一套渲染逻辑，不需要重写视图 |
| `navigate()` 负责加载数据、同步 hash、`paint()` | `desktop/src/main.ts:1365-1399` | Tab 激活要复用 `navigate()`，但需要“软切换”避免重复请求和丢滚动位置 |
| 工作台是单块模板，包含文件树、编辑器、终端、浏览器 | `desktop/src/views/workspace.ts:424-475` | M1 不拆工作台内部面板；保持其内部布局不变 |
| Inspector 是 `#main` 外的独立区域 | `desktop/index.html:86-132` | M1 不把 Inspector 改成通用 Panel，只让预设控制显隐 |
| 现有宽度通过 CSS 变量 + `ipx.desktop.layout.*` 持久化 | `desktop/src/main.ts:5607-5678` | 布局文档不重复保存宽度，避免双份状态 |
| 已有 JSON 导出模式（Blob + `<a download>`） | `desktop/src/main.ts:3497-3501` | 复用现有方式，不新增 Tauri 权限 |
| `.main` 是滚动容器，`.view` 通过 `display:none/block` 切换 | `desktop/src/style.css:424-437` | Tab 栏可作为 `.main` 内的 sticky 头，隐藏 Tab 保留 DOM |

结论：M1 采用 **“Tab 运行在现有单例视图之上”** 的方案，而不是重写视图容器。这样可以在不破坏 Monaco、终端、轮询和事件委托的前提下，先交付可保存的工作空间体验。

## 3. M1 范围

### 3.1 做

- Layout Schema v1（校验、迁移、版本号）。
- 中央区域多 Tab：打开、激活、关闭、重排（重排为 M1.1，不影响 Schema）。
- 4 个预设：Developer / Control / Knowledge / Team。
- 动态 Tab 标题与状态点。
- 本地持久化（按租户 + 用户隔离）。
- 布局导出 / 导入 / 重置。
- 与命令面板、导航、hash 路由的集成。

### 3.2 不做

- 自由拖拽面板、任意分屏、面板停靠（M1.1）。
- 把工作台内部的文件树 / 编辑器 / 终端拆成独立 Panel（M2）。
- Agent Board、Agent Timeline（M2）。
- AI 自然语言生成布局（M1.5，依赖 Schema 稳定）。
- 第三方扩展、Gallery、WASM / OCI 沙箱（P2）。
- 服务端同步、多设备布局漫游。
- 按 Task 类型自动切换预设（需要规则语义，M2+）。
- 把左侧全局导航变成可移动 Panel。

## 4. 总体架构

```
用户操作（导航 / 命令面板 / 预设 / 深链）
            │
            ▼
   layout store（纯 UI 状态）
   ├─ ensureTab(view)
   ├─ activateTab(view)
   ├─ closeTab(view)
   ├─ applyPreset(id)
   └─ persist / import / export
            │
            ▼
      navigate(view, { origin })
            │
            ├─ 同步 state.view + hash
            ├─ 按需加载业务数据
            └─ paint(reuse)
                    │
                    ├─ renderTabBar()   ← 动态标题 / 状态点
                    └─ .view.active     ← 现有视图渲染不变
```

关键约束：

1. `state.view` 仍然是“当前焦点视图”的唯一真相。
2. `layout` 只描述“哪些视图以 Tab 形式存在、哪个 Tab 激活、Inspector/Terminal 的显示偏好”。
3. 业务数据仍由 `navigate()` 现有的 loader 负责；布局层不缓存 Run / Task 数据。
4. 所有视图保持单例；如果某视图已在 Tab 中，只激活，不创建第二份。

## 5. Layout Schema v1

### 5.1 类型

```ts
export type LayoutSchemaVersion = 1;

export type PresetId = "developer" | "control" | "knowledge" | "team";

export interface LayoutTab {
  /** M1 中等于视图名，因为视图单例；M2 自定义面板再用 uuid */
  id: string;
  panel: ViewName;
  /** 手动改名，M1 先保留字段，M1.1 再接 UI */
  title?: string;
}

export interface LayoutDocument {
  schemaVersion: LayoutSchemaVersion;
  presetId: PresetId | "custom";

  center: {
    tabs: LayoutTab[];
    /** 恢复提示；hash 路由优先级更高 */
    activeTabId: string | null;
  };

  right: {
    /** 仅控制现有 Inspector，不描述任意 Panel */
    inspectorVisible: boolean | null;
  };

  bottom: {
    /** 仅控制工作台终端；高度仍用现有 ipx.desktop.workspace.terminalHeight */
    terminalOpen: boolean;
  };

  updatedAt: string;
}
```

### 5.2 示例

```json
{
  "schemaVersion": 1,
  "presetId": "developer",
  "center": {
    "tabs": [
      { "id": "workspace", "panel": "workspace" },
      { "id": "tasks", "panel": "tasks" },
      { "id": "task-detail", "panel": "task-detail" }
    ],
    "activeTabId": "workspace"
  },
  "right": { "inspectorVisible": true },
  "bottom": { "terminalOpen": true },
  "updatedAt": "2026-12-01T10:00:00.000Z"
}
```

### 5.3 不变量

- `tabs` 内 `panel` 不得重复（单例视图）。
- `activeTabId` 必须指向存在的 Tab；否则回退到第一个 Tab。
- `panel` 必须是当前版本已注册的 `ViewName`；导入时未知面板丢弃并提示。
- 不保存 Task / Run / Project 的业务 id；这些由 hash 路由和现有状态提供。
- 不保存宽度、终端高度、Inspector 侧边；继续使用现有 `ipx.desktop.layout.*` 与 `ipx.desktop.inspector.side`，避免双份状态。
- 未知字段忽略；高版本 `schemaVersion` 直接拒绝，不做猜测迁移。

### 5.4 默认布局

无存储时创建：

- `presetId: "custom"`
- `tabs: [storedView ?? "workspace"]`
- `activeTabId: storedView ?? "workspace"`
- `inspectorVisible: null`（沿用当前响应式默认）
- `terminalOpen: false`

## 6. Layout Store

### 6.1 运行态与持久态分离

```ts
interface LayoutRuntime {
  doc: LayoutDocument;
  /** 每个 Tab 的滚动位置，不持久化 */
  scrollTop: Record<string, number>;
  /** 每个视图最近一次加载时间，用于软切换 */
  loadedAt: Partial<Record<ViewName, number>>;
}
```

`scrollTop` 与 `loadedAt` 只存在于内存；重启后重新加载。

### 6.2 操作

| 操作 | 行为 |
| --- | --- |
| `ensureTab(view, activate)` | 已存在则激活；不存在则追加再到 `activeTabId` |
| `activateTab(view)` | 保存当前滚动位置 → 设置 `state.view` → 按需软加载 → `paint()` |
| `closeTab(view)` | 移除 Tab；若关闭的是当前 Tab，激活右邻 / 左邻；最后一个 Tab 关闭后导航到 `workspace` |
| `reorderTab(from, to)` | M1.1，仅调整数组顺序并持久化 |
| `applyPreset(id, keepCurrent)` | 生成新文档 → 应用 Inspector / Terminal 偏好 → 激活目标 Tab |
| `reset()` | 恢复默认布局并清空持久化 |
| `import(raw)` | 校验 + 归一化 + 覆盖文档；失败不修改现有布局 |
| `export()` | 返回带包装信息的 JSON |

### 6.3 持久化

- Key：`ipx.desktop.workspaceLayout.v1:<tenantSlug>:<userId>`。
- 保存时机：Tab 增删、切换、预设切换、显隐变更；300ms debounce。
- 读取时机：登录成功后、首次 `paint()` 前。
- 退出登录：清空内存运行态，但保留该账号的持久化布局。
- 损坏数据：捕获异常，回退默认布局，并在控制台记录，不阻塞启动。

## 7. Tab 运行时与 `navigate()` 集成

### 7.1 导航入口

- 左侧导航点击：`ensureTab(view, true)`。
  - 已有该视图 Tab → 直接激活。
  - 没有 → 新增 Tab。
  - 超过 8 个 Tab 时，关闭“最久未激活且非当前”的 Tab。
- 命令面板：沿用 `navigate()`，同样经过 `ensureTab()`。
- 深链 / 刷新：`applyRoute()` 先 `ensureTab()` 再 `navigate()`。
- `openTask(id)`：确保 `task-detail` Tab 存在并激活，再加载详情。

### 7.2 软切换

Tab 切换不应每次都重新请求并重写 `innerHTML`，否则会丢滚动位置，也会打断终端与编辑器。

给 `navigate()` 增加可选参数：

```ts
interface NavigateOptions {
  id?: string;
  reuse?: boolean;
  skipHash?: boolean;
  origin?: "nav" | "tab" | "route" | "preset";
  soft?: boolean; // true 时：数据在 TTL 内不重复加载
}
```

规则：

- `origin: "tab"` 且 `soft: true`：
  - `loadedAt[view]` 在 30 秒内 → 跳过该视图的 loader，直接 `paint(true)`。
  - 超过 30 秒 → 正常加载。
- 首次打开某 Tab：正常加载。
- 任务页仍保留现有 30 秒轮询；Tab 隐藏时轮询是否继续由现有逻辑决定，M1 不改变。
- `paint()` 前后保存/恢复 `.main.scrollTop`（按 Tab 存于 `scrollTop`）。
- 工作台切换走 `bootstrapWorkspace(true)`，不销毁 Monaco。

### 7.3 关闭与空状态

- 关闭当前 Tab：优先激活右侧邻 Tab，其次左侧。
- 关闭非当前 Tab：只移除，不改变焦点。
- 关闭最后一个 Tab：导航到 `workspace`，避免出现无法渲染的“无视图”状态。

## 8. 动态 Tab 标题与状态

### 8.1 接口

```ts
type TabTone = "idle" | "running" | "waiting" | "done" | "error";

interface TabTitle {
  text: string;
  tone: TabTone;
}

interface PanelDefinition {
  id: ViewName;
  label: string;
  singleton: true;
  title: (ctx: PanelTitleContext) => TabTitle;
}
```

标题优先级：`tab.title`（手动改名，M1.1）→ provider → registry 默认 label。

### 8.2 Provider

| 视图 | 标题来源 | 状态点 |
| --- | --- | --- |
| `workspace` | 当前编辑文件名；否则项目目录名 | 文件有未保存标记时为 `idle`（M1 先不显示 dirty） |
| `task-detail` | 任务标题；缺失时用 `Run <短 id>` | `run.status` 映射 |
| `tasks` | “任务” | 有运行中任务时 `running` |
| `knowledge` | 选中的知识库名称；否则“知识库” | `idle` |
| `graph` / `memory` | 固定标签 | `idle` |
| `monitor` / `approvals` / `projects` / `activity` | 固定标签 | 有异常或待审批时可显示 `waiting`（M2 接数据） |

状态映射：

- `queued` / `running` → `running`
- `waiting_approval` / `paused` → `waiting`
- `succeeded` → `done`
- `failed` / `cancelled` → `error`
- 其他 → `idle`

### 8.3 更新时机

- `paint()` → `updateChrome()` → `renderTabBar()`。
- 数据加载完成后的既有 `paint()` 会自然刷新标题。
- 不新增定时器；Run 状态变化已由现有轮询 / 事件触发重绘。

## 9. 预设

| 预设 | 中心 Tabs | Inspector | 终端 |
| --- | --- | --- | --- |
| Developer | `workspace`、`tasks`、`task-detail` | 显示，右侧 | 打开 |
| Control | `tasks`、`task-detail`、`monitor` | 隐藏 | 关闭 |
| Knowledge | `knowledge`、`graph`、`memory` | 隐藏 | 关闭 |
| Team | `projects`、`approvals`、`activity` | 隐藏 | 关闭 |

说明：

- 预设只是“现有视图的组合 + 现有 UI 偏好”，不引入新面板。
- Control / Team 目前使用现有页面占位；M2 接入 Agent Board / Timeline 后替换 Tab 内容，不改变 Schema。
- `applyPreset(id, { keepCurrent: true })` 为默认：若当前视图不在预设中，追加到 Tab 列表，避免用户丢失上下文。
- 终端 `terminalOpen` 仅在已有工作区时生效；未打开工作区时忽略。
- 预设应用后同步 `presetId`；用户手动增删 Tab 后 `presetId` 变为 `"custom"`。

## 10. UI 与交互

### 10.1 Tab 栏

- 位置：`#main` 内、所有 `.view` 之前，`position: sticky; top: 0`。
- 高度 36px，背景使用 `--ipx-surface`，底边框 `--ipx-line`。
- 单行横向滚动；Tab 最大宽度 220px，超出省略。
- 激活态：文字 `--ipx-ink` + 底部 2px 品牌色指示条。
- 状态点：6px 圆点，颜色分别对应 running / waiting / done / error。
- 关闭按钮悬停显示；关闭按钮点击不触发 Tab 激活。
- 无障碍：`role="tablist"` / `role="tab"` / `aria-selected`，左右方向键切换。

### 10.2 布局入口

不新增标题栏图标，避免顶部再次拥挤。提供两个入口：

1. Tab 栏右端预设切换器：`Developer ▾`，下拉包含 4 个预设、重置、导入、导出。
2. 命令面板命令：
   - 切换布局预设：Developer / Control / Knowledge / Team
   - 重置工作空间布局
   - 导入布局…
   - 导出布局…

### 10.3 快捷键

- `⌘1` … `⌘9`：激活第 N 个 Tab。
- `⌘⇧[` / `⌘⇧]`：上一个 / 下一个 Tab。
- 不使用 `⌘W`（与窗口关闭冲突风险高）。

## 11. 导入 / 导出

### 11.1 导出

```json
{
  "kind": "ipx.workspace-layout",
  "schemaVersion": 1,
  "exportedAt": "2026-12-01T10:00:00.000Z",
  "layout": { "...": "LayoutDocument" }
}
```

- 使用现有 Blob + `<a download>` 模式。
- 文件命名：`ipx-layout-<presetId>-<yyyy-mm-dd>.json`。

### 11.2 导入

- 使用隐藏 `<input type="file" accept=".json,application/json">`，不新增 Tauri 文件权限。
- 大小上限 256KB。
- 校验顺序：
  1. JSON 可解析；
  2. `kind` 与 `schemaVersion` 匹配；
  3. 规范化 Tab：去重、过滤未知视图、修正 `activeTabId`；
  4. 数值/枚举越界时回退默认值。
- 导入前弹确认：覆盖当前布局；失败显示 toast，不修改现有布局。
- 导入只影响 UI 布局，不执行任何脚本、不加载外部资源。

## 12. 代码组织

实际仓库路径是 `desktop/src`（不是 `apps/desktop`）：

```
desktop/src/workspace/
  layout/
    schema.ts        # 类型、默认值、校验、迁移
    store.ts         # 运行态、操作、持久化、导入导出
    presets.ts       # 4 个预设定义
    tab-bar.ts       # Tab 栏 HTML 与无障碍属性
    tab-titles.ts    # 标题 provider 与状态映射
    index.ts         # 对外导出
  panels/
    registry.ts      # M1 仅注册现有 ViewName 元数据
```

集成点：

- `desktop/src/main.ts`
  - `navigate()` 增加 `origin` / `soft`；
  - 导航点击、`applyRoute()`、`openTask()` 调用 `ensureTab()`；
  - `paint()` / `updateChrome()` 调用 `renderTabBar()`；
  - 预设切换应用 `inspectorPref` / `state.workspace.terminalOpen`。
- `desktop/index.html`
  - 在 `#main` 内增加 Tab 栏容器（可由 JS 渲染，避免空节点闪烁）。
- `desktop/src/herdr.css`（或 `style.css`）
  - Tab 栏、状态点、预设下拉样式。

## 13. 实施顺序与验证

### 13.1 实施顺序

1. **Schema + Store**：类型、默认值、校验、迁移、持久化、单元级纯函数。
2. **Tab 运行时**：`ensureTab` / `closeTab` / 软切换 / 滚动恢复，接导航与深链。
3. **Tab 栏 UI**：渲染、激活、关闭、横向滚动、无障碍。
4. **动态标题**：4 类核心 provider + Run 状态映射。
5. **预设与布局菜单**：4 个预设、重置、导入、导出。
6. **回归**：工作台编辑器、终端、轮询、hash 路由。

### 13.2 验收标准

- 4 个预设均可切换，Inspector / 终端状态符合表格。
- 导航打开已有视图时激活对应 Tab，不再创建重复 Tab。
- 切换 Tab 不丢失已渲染视图的 DOM；30 秒内软切换不重复请求。
- 工作台 Tab 与任务 Tab 来回切换，Monaco 与终端不重建。
- 重启后恢复 Tab 列表、激活 Tab 与预设。
- 导出 JSON 可被重新导入；损坏 / 高版本文件被拒绝且现有布局不变。
- 导入未知视图或重复视图时自动清理并提示，不出现空白 Tab。
- hash 深链、任务详情深链、刷新恢复行为与当前一致。
- `npm run typecheck` 与 `vite build` 通过。
- 不新增后端接口、不新增 Tauri 权限、不修改 Run / Task / Approval 数据模型。

### 13.3 手工回归矩阵

| 场景 | 预期 |
| --- | --- |
| 登录后首次打开 | 默认开发者布局或上次布局；无空白 Tab |
| 导航到未打开的视图 | 新增 Tab 并激活 |
| 导航到已打开视图 | 仅激活，不重复渲染 |
| 关闭当前 / 非当前 Tab | 焦点与相邻 Tab 符合 7.3 |
| 关闭最后一个 Tab | 回到代码工作台 |
| 任务详情深链 | 自动创建 / 激活 `task-detail` Tab |
| 运行中任务标题 | 状态点变为 running |
| 导入旧版本 / 损坏文件 | 报错，布局不变 |
| 退出再登录另一账号 | 不加载上一账号的布局 |

## 14. 风险与取舍

| 风险 | 取舍 / 缓解 |
| --- | --- |
| 视图单例导致无法同时看两个任务详情 | M1 接受；M2 若需要，改为多实例 Panel 并引入 `panelInstanceId` |
| 软切换导致数据陈旧 | 30 秒 TTL；页面内已有轮询；刷新按钮与重新导航可强制刷新 |
| `.main` 是共享滚动容器 | 按 Tab 记录并恢复 `scrollTop` |
| 预设与用户手动布局冲突 | 手动修改后 `presetId` 变 `custom`；预设切换默认保留当前页 |
| 导入布局引用不存在 / 无权限视图 | 白名单校验 + 过滤 + 提示，不动态渲染未知内容 |
| 布局跨账号泄漏 | 持久化 key 带租户与用户 id |
| 工作台内部面板耦合终端 / 文件树 | M1 不拆；M2 再抽 Panel 适配层 |
| AI 生成布局破坏可用性 | M1.5 只接受经过 Schema 校验的 JSON，并要求用户预览确认 |

## 15. 后续衔接

- **M1.1**：Tab 拖拽重排、Tab 改名、导航打开方式设置（新建 / 替换）、冻结 Tab。
- **M1.5**：AI 生成布局。输入自然语言 → 输出 `LayoutDocument` → Schema 校验 → 预览 → 应用；禁止生成前端代码。
- **M2**：Agent Board / Timeline 作为新的 Panel 类型进入 `center` / `right` / `bottom`，布局文档增加 `panelKind` 与实例 id。
- **M3**：Worktree / Reviewer 与布局联动；进入 Coding Task 时按规则切换预设。

M1 的价值是把“布局”从硬编码页面变成**可保存、可迁移、可验证的 UI 数据**；后续所有 Gallery、AI 生成和团队分享都建立在这一层之上。
