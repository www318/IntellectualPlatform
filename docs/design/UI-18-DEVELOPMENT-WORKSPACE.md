# UI-18 — Development Workspace 体验升级

> 基线：`origin/main` @ `38c48ab`（UI-17 Agent 指挥中心已推送）。
> 本文记录代码工作台的现状审计、本轮升级范围、真实数据契约、验收结果与受限项。
> 编号映射见 `UI-17-AGENT-CENTER-EXPERIENCE.md`：原路线图 UI-17 的
> Development Workspace 在本轮实际编号为 **UI-18**。

## 1. 审计结论（UI-18-00）

工作台不是空白页，已有能力全部复用，没有重写：

| 能力 | 现有实现 |
| --- | --- |
| 文件树、新建/重命名/删除、右键菜单、文件搜索 | `useWorkspaceFiles` + `panels/files.tsx` |
| Monaco 编辑、Diff、Patch、二进制预览 | `editor.ts` + `panels.tsx` `EditorPanel` |
| Git 状态、暂存、提交、历史、分支、标签、Stash、Worktree、检查点、远端、PR 预览 | `workspaceApi` + `panels/git-*.tsx` |
| AI 审阅（Change Digest：准备、分批、模型、历史、重试） | `useWorkspaceReview` + `ReviewView` |
| xterm 终端、多标签、最大/复原、清屏/复制/粘贴 | `terminal.ts` + `TerminalPanel` |
| 终端关联 Agent Run 并跳转运行详情 | `terminal_bind_run` + `onOpenRun` |
| 内嵌浏览器预览 | `BrowserWorkspace` |
| AI 对话、审批、过程时间线、上下文账单、技能 | `ChatPanel` + `workspace/chat/*` |
| 空 / 错误 / 加载 / 断线状态 | `EmptyState` / `ErrorState` / `LoadingState` 已覆盖文件、Diff、Git、终端、审阅 |

审计发现的缺口与处理：

| 缺口 | 处理 |
| --- | --- |
| 文件面板与对话面板的显隐、左侧 Files/Git 页签刷新后丢失 | 新增 `ipx.desktop.workspace.layout.v1`，持久化显隐与页签 |
| 没有一键恢复默认布局 | 顶部「图标栏位置」菜单新增「重置面板布局」 |
| 面板快捷键只有 ⌘S / Esc | 新增 ⌘B 文件、⌘J 终端、⌘P 快速打开；Monaco 聚焦时仍生效 |
| 没有工作区级状态条，分支/变更/当前文件/关联 Run 分散在各面板 | 新增底部状态条，全部读取真实数据 |
| 收起目录后只剩编辑区与对话，栅格落入隐式布局，高度被压到 577px | 增加 `with-chat` 两列显式栅格，收起后编辑区 836px、高度恢复 730px |
| 1024px 三列下编辑区只剩 240px | ≤1040px 目录 160、对话 300、间距 8；1024 下编辑区 360px |

明确未做（避免重复建设或伪造）：

- 不新增任务状态机、不重写后端 API、不新增顶级工作台；
- 不把 Git 工作树、Agent Run、任务列表硬塞进工作区中央画布；
- 不持久化终端展开状态：终端打开会自动启动 PTY，恢复窗口时静默起 shell 是副作用；
- 不持久化浏览器预览：原生子 WebView 的生命周期由用户显式操作控制。

## 2. 真实数据契约

| 字段 | 来源 | 缺失时的表现 |
| --- | --- | --- |
| 分支 | `workspace_git_status.branch`，回退 `WorkspaceInfo.git.branch` | 「未连接 Git」 |
| 变更文件数 | `workspace_git_status.files.length` | 「Git 不可用」 |
| 当前文件 | `useWorkspaceFiles.activePath` | 「未打开文件」 |
| 未保存标记 | 编辑器草稿 `file.dirty` | 不显示 |
| 关联 Run | 当前终端标签的 `agentRunId` 匹配 `/agent/runs?limit=20` | 不显示 |
| 终端 / 文件 / Diff / Git 内容 | Tauri 本机命令 | 对应面板显示空、错误或加载态 |
| 演示截图数据 | 仅 `.screenshots/ui18-workspace.mjs` 的本地夹具 | 不进入产品、不入库 |

约束：

- 状态条不推断 ahead/behind、成本或耗时，没有来源就不显示；
- 终端关联 Run 读取失败只是不显示该胶囊，不影响终端；
- 浏览器验收脚本注入最小 Tauri 适配器，只用于视觉验收，不作为运行数据。

## 3. 实施清单

| 子任务 | 内容 | 状态 |
| --- | --- | --- |
| UI-18-00 | 审计现状、数据契约、复用面 | 完成 |
| UI-18-01 | 布局偏好：显隐、页签、容错归一化、持久化 | 完成 |
| UI-18-02 | 重置布局：宽度、显隐、页签、终端高度、最大化 | 完成 |
| UI-18-03 | 快捷键：⌘B / ⌘J / ⌘P，输入框与终端内让位 | 完成 |
| UI-18-04 | 状态条：分支、变更数、当前文件、未保存、关联 Run、快捷键提示 | 完成 |
| UI-18-05 | 收起目录后的两列栅格与 1024px 宽度收敛 | 完成 |
| UI-18-06 | 类型检查、全量单测、构建、明暗与多尺寸截图 | 完成 |
| UI-18-07 | Tauri 实机像素级验收 | **BLOCKED**（见第 6 节） |

## 4. 修改文件

- `desktop/src/app/pages/WorkspacePage.tsx`
- `desktop/src/app/pages/workspace-prefs.ts`
- `desktop/src/app/pages/workspace-prefs.test.ts`
- `desktop/src/app/pages/workspace/WorkspaceToolbar.tsx`
- `desktop/src/app/pages/workspace/workspace-ui.test.tsx`
- `desktop/src/app/pages/workspace/panels.tsx`
- `desktop/src/herdr.css`
- `desktop/src/style.css`

未纳入提交：`.screenshots/`（本地验收产物）、
`docs/engineering/mad-02-00-contract-audit.md`、`docs/engineering/multi-agent-dev-audit.md`。

## 5. 验证结果

### 5.1 静态与测试

| 项目 | 结果 |
| --- | --- |
| `npm run typecheck` | 通过 |
| `npm test -- --run` | 55 个文件 / 375 个用例全部通过 |
| `npm run build` | 通过（仅 Vite 既有 chunk 体积提示） |

新增覆盖：

- 布局默认值、写入/读取、损坏 JSON 与非法字段逐项回退；
- 顶部菜单「重置面板布局」触发回调；
- 原有工具栏、文件页签、终端标签、空终端态测试保持通过。

### 5.2 浏览器验收（Chromium via Playwright）

截图目录：`.screenshots/ui18-workspace/`

| 截图 | 场景 | 结果 |
| --- | --- | --- |
| `01-1440-light-default.png` | 1440×900 亮色三列 | 目录 260 / 编辑 576 / 对话 380；状态条 26px；无横向溢出 |
| `02-1440-light-files-collapsed.png` | ⌘B 收起目录 | 编辑 836 / 对话 380 / 高度 730，栅格不再塌陷 |
| `03-1440-light-quick-open.png` | ⌘P 快速打开 | 输入 `App` 命中 `src/App.tsx` |
| `04-1440-dark.png` | 1440×900 暗色 | 三列、Monaco、状态条对比度正常 |
| `05-1280-light.png` | 1280×800 | 目录 260 / 编辑 416 / 对话 380；状态条完整 |
| `06-1024-light-top.png` | 1024×768 顶部 | 目录 160 / 编辑 360 / 对话 300；无横向溢出 |
| `07-1024-light-bottom.png` | 1024×768 底部 | 状态条与全局状态栏均完整 |

补充测量与交互：

- 所有场景 `horizontalOverflow=false`，无 console error / pageerror；
- 布局持久化：收起目录后刷新，仍保持收起（`persistedHidden=true`）；
- 快速打开、Esc 关闭、⌘B 开关均在实际页面验证；
- Monaco 聚焦时 ⌘B 仍能收起目录（排除 `.monaco-editor` 输入宿主）。

### 5.3 Tauri 运行时

本轮会话中 `cargo run` 编译并启动成功（raspberry 警告为既有项），
`workspace.open` 审计日志正常写入。未做像素级窗口截图，见第 6 节。

## 6. 受限与 BLOCKED

| 项目 | 状态 | 原因 |
| --- | --- | --- |
| Tauri 实机像素级验收 | **BLOCKED** | 自动化环境没有对 WebView 窗口做像素级截图与交互断言；本轮以 Chromium + 最小 Tauri 适配器完成视觉与交互验收。实机需按同一组尺寸与明暗再走一次。 |
| 布局偏好的跨账号同步 | 不实现 | 当前是本地 localStorage，与工作区其它偏好一致；没有后端字段。 |
| 终端展开状态持久化 | 不实现 | 恢复窗口时自动启动 PTY 属于副作用，交由用户显式打开。 |
| 浏览器预览状态持久化 | 不实现 | 原生子 WebView 生命周期由用户操作控制。 |
| 超大文件 / 超多目录虚拟化 | 未做 | 现有目录按展开加载；本轮不引入虚拟列表，避免超出体验升级范围。 |
| 1024px 对话更宽 | 不支持 | 优先保证 Monaco 可用宽度；对话可通过工具栏或 ⌘B/收起按钮释放空间。 |

## 7. 后续建议

1. 若后端补齐 `worktree`、`ahead/behind` 的只读字段，可把状态条做成完整 IDE 式状态栏。
2. UI-19 Change Review 可复用工作台的状态条与布局偏好模式。
3. 产品级视觉验收阶段补 Tauri 实机截图、真实项目打开与终端关联 Run 的端到端记录。
