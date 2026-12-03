# 桌面终端功能实现 Spec

## 目标

在现有 React 工作区里补齐与旧版 `desktop/src/main.ts` 等价的真实终端能力：会话恢复、标签上限、切换焦点、高度记忆、Agent Run 关联。xterm 与 PTY 生命周期继续由 [terminal.ts](../../../desktop/src/terminal.ts) 负责，不恢复已删除的命令式 `main.ts`。

## 现状与证据

- [WorkspacePage.tsx](../../../desktop/src/app/pages/WorkspacePage.tsx) `startTerminal`（约 501-549 行）只创建新会话，未调用 `terminalApi.list()` / `restoreTerminal`。
- [WorkspacePage.tsx](../../../desktop/src/app/pages/WorkspacePage.tsx) `toggleTerminal` / `selectTerminalTab` / `closeTerminalTab` / `handleTerminalResizeStart`（约 793-861 行）缺少焦点恢复、标签清空后的状态复位、高度持久化。
- [panels.tsx](../../../desktop/src/app/pages/workspace/panels.tsx) `TerminalPanel`（约 2036-2186 行）里的 Run 下拉只有一个 `未关联` 选项，`onChange` 未接任何逻辑，属于假交互。
- [terminal.ts](../../../desktop/src/terminal.ts) 已导出 `restoreTerminal`、`prepareTerminalEvents`、`requestTerminalFocus`、`stopAll`，无需改动。
- [workspace.ts](../../../desktop/src/workspace.ts) `terminalApi` 已有 `list` / `bindRun`；[api.ts](../../../desktop/src/api.ts) `api.agentRuns(limit)` 可读取最近 Run。

## 变更设计

### 1. `desktop/src/app/pages/WorkspacePage.tsx`

1. 新增常量与读取函数：`MAX_TERMINAL_TABS = 5`、`TERMINAL_HEIGHT_KEY = "ipx.desktop.workspace.terminalHeight"`、`readTerminalHeight()`（默认 240，夹在 120 与 `window.innerHeight - 180` 之间）。
2. 终止端高度初值改用 `readTerminalHeight()`；新增 `terminalRuns` 状态与 `terminalSeqRef`（标签序号）。
3. 重写 `startTerminal`：
   - 标签数达到上限时 `toast("最多同时打开 5 个终端", "warn")` 并返回。
   - 首次打开且无标签：`prepareTerminalEvents()` → `terminalApi.list()` → 逐个 `restoreTerminal(null, saved, { onExit })`，最多 `MAX_TERMINAL_TABS` 个；标题为 `${shellName} ${seq}`，保留 `agent_run_id`；恢复出至少一个标签时设 `activeId` 并 `requestTerminalFocus`，直接返回。
   - 新建会话 id 改用 `crypto.randomUUID()`；工作目录取当前打开文件所在目录，否则工作区根；标题带序号；创建成功后 `requestTerminalFocus(id)`。
4. `toggleTerminal`：收起时同时 `terminalMaximized = false`；展开且已有标签时 `requestTerminalFocus(activeId)`。
5. `selectTerminalTab`：切换后调用 `requestTerminalFocus(id)`。
6. `closeTerminalTab`：关闭当前标签后聚焦相邻标签；标签清空时同时复位 `open` / `maximized` / `starting` / `error`。
7. `handleTerminalResizeStart`：上限取终端父容器（主区）的实际高度，可一直拖到主区顶部；`pointerup` 时把最终高度写入 `localStorage`。
8. 新增 `bindTerminalRun(runId: string | null)`：调用 `terminalApi.bindRun(activeId, runId)`，成功更新对应标签的 `agentRunId`，失败 `toast`。
9. 终端打开时用 `api.agentRuns(20)` 加载最近 Run 到 `terminalRuns`；失败静默，不影响终端。
10. 打开或切换工作区时，在 `files.open` 返回非空后停止全部终端并复位终端状态（与旧版 `resetTerminalState` 对齐）。
11. 向 `TerminalPanel` 传入 `runs`、`onBindRun`、`onOpenRun`（跳转 `task-detail`）。

### 2. `desktop/src/app/pages/workspace/panels.tsx`

1. `TerminalPanelProps` 增加：
   - `runs: { id: string; question: string; status: string }[]`
   - `onBindRun(runId: string | null): void`
   - `onOpenRun(runId: string): void`
2. Run 下拉改为受控 `select`：`value={activeTab.agentRunId ?? ""}`，选项由 `runs` 生成，文案 `${question.slice(0, 36) || id.slice(0, 8)} · ${status}`，`onChange` 调 `onBindRun(value || null)`。
3. 当前标签已有 `agentRunId` 时渲染「详情」按钮，调用 `onOpenRun(agentRunId)`。

### 3. `desktop/src/herdr.css`

1. 终端独占主区时不再 `flex: 1` 撑满，改为固定高度贴底，使顶部拖拽条始终可调整高度。
2. 拖拽条命中区从 6px 增至 10px，并提升绘制层级，避免难以抓取。

### 4. 目录宽度

1. `WorkspacePage` 增加 `filesWidth` 状态（180–560px，localStorage 记忆），以 `--files-width` 传给 `.ws-body`。
2. `FilePanel` / `GitPanel` 的 `ws-file-resize` 手柄接 `onMouseDown`，拖动时实时更新宽度，松手持久化。
3. `style.css` 中工作区网格列宽改为 `var(--files-width, 248px)`，此前硬编码 `248px` 导致变量不生效。

### 5. 不改动

- `desktop/src/terminal.ts`：现有恢复、焦点、复制/粘贴、清屏、尺寸同步能力已满足。
- 后端 Tauri 命令、ChatPanel、其他页面。

## 非目标

- 不做分屏、多窗口、终端搜索、Shell 选择。
- 不新增装饰性 CSS；沿用现有 `.ws-term-*` 样式。

## 验证

1. `cd desktop && npx tsc --noEmit` 通过。
2. `cd desktop && npx vitest run` 全部通过。
3. 实机（已有 `npm run tauri dev` 后台进程）：
   - 点击终端按钮，执行 `echo hello` 有真实输出。
   - 点「＋」新建、切换标签、关闭标签、终止全部正常。
   - 拖动高度条后重启应用，高度保持。
   - 关闭应用后重新打开并展开终端，已有 PTY 会话被恢复。
   - 在 Run 下拉选择一条运行后，重新选择标签仍显示该关联。

## 风险

- 恢复会话与首次新建共用同一个 effect，必须保留 `creatingTerminalRef` 防重入。
- `api.agentRuns` 在网络或鉴权失败时静默，Run 下拉仍可正常显示「未关联」。

## 审批

以上方案需用户确认后再执行代码修改。
