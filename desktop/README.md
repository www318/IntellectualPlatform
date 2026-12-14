# Pegasus

Tauri 2 桌面端 + Rust 本地运行时。界面是独立的 AI 原生工作空间外壳：标题栏内嵌顶部导航 +
中央工作区 + 右侧上下文面板 + 底部状态栏，登录后直接调用 IPX API（`http://127.0.0.1:18080`）。

桌面端**不复用 Web 页面**：`web/` 是管理端，桌面端有自己的页面与交互，
避免把大量后台导航塞进一个窗口。

```
desktop/
├── runtime/        # ipx-local-runtime：协议、工作区边界、本地工具、跨平台 Computer Use、重连
├── src-tauri/      # Tauri 命令层：运行时、本地试运行、工作空间文件与 Git、事件转发
│   └── src/workspace/  # 按子域拆分：mod（状态/类型/路径边界/审计）/ files / git_status / git_history / git_sync / git_local
├── src/
│   ├── api.ts      # 登录 / 令牌刷新 / agentRuns / run / agents / 知识库 / 文档 / 检索 / 对话
│   ├── workspace.ts # 本机工作空间命令的类型化封装（Tauri invoke）
│   ├── terminal.ts  # xterm.js 终端与 PTY 输出事件（按需动态加载）
│   ├── editor.ts   # Monaco 实例与 worker（按需动态加载）
│   ├── browser.ts  # 内嵌浏览器宿主的命令封装
│   ├── im.ts       # IM 适配器命令封装（浏览器预览下显式不可用）
│   ├── pair.ts     # 手机扫码登录的一次性配对码与二维码
│   ├── chrome.ts   # 图标栏停靠位置在 Shell 与工作区之间的共享状态
│   ├── theme.ts    # 主题选择（跟随系统 / 浅色 / 深色）与 <html data-theme> 同步
│   ├── modes.ts    # 顶部导航与扩展中心的分组定义
│   ├── file-history.ts # Agent 本地写入的差异预览与撤销
│   ├── style.css   # 设计系统（品牌蓝 #2563EB，surface #F6F8FB）
│   ├── tokens.css  # 与 Web 管理端共享的设计令牌
│   ├── enterprise.css / first-session.css / herdr.css # 分层样式
│   ├── app/        # React 外壳、路由、API client、Shell 与全部页面
│   │   └── pages/  # 42 个原生 React 页面（业务、管理、集成、治理与静态文档）
│   │       ├── WorkspacePage.tsx / workspace-prefs.ts  # 工作区编排与布局偏好
│   │       └── workspace/
│   │           ├── panels.tsx  # GitPanel / EditorPanel / BrowserPanel / TerminalPanel
│   │           ├── panels/     # shared、files、git-history、git-remote、git-controls、git-detail
│   │           ├── chat/       # ModelPicker、ComposerSelect、ProcessTimeline、text
│   │           ├── WorkspaceToolbar.tsx  # portal 到应用壳标题栏的工具栏（23 个 props）
│   │           ├── useWorkspaceReview.ts / useWorkspaceRemote.ts  # 审阅与远端状态机
│   │           ├── pane-state.ts / workspace-utils.ts / PageHead.tsx / errors.ts
│   └── ui.ts       # 时间/状态/字节格式化与 toast
└── index.html
```

## 架构与迁移状态

用户可见入口只有一个：`index.html` → `src/app/main.tsx`（React 19 外壳）。
视图归属由 `src/app/dispatch.ts` 判定，全部可路由视图都是原生 React 页面：

| 归属 | 数量 | 说明 |
| --- | --- | --- |
| React | 42 | 数据、交互与 JSX 都由 `src/app/pages/*.tsx` 持有 |
| 旧 TS 界面 | 已退役 | 旧入口和字符串视图不再参与构建；说明见 [`LEGACY.md`](LEGACY.md) |

**视觉约束**：迁移不改变任何既有样式。`src/app/mount.css` 只有
`#root { display: contents }` 一条规则，由 `style-guard.test.ts` 强制；
页面标记复用既有 `style.css` / `enterprise.css` 的类名，不新造设计 token。

**workspace 页面**：三栏布局——左侧目录树（或 Git 面板）、中间编辑器/终端/内嵌浏览器、
右侧 AI 对话面板。文件树、编辑器、终端、Git 面板与内嵌浏览器均为 React 组件，
Monaco/xterm/浏览器宿主通过 ref 初始化并在切换或卸载时释放；文件与 Git 操作仍走
`workspaceApi` / Tauri 命令，不绕过工作区根目录与审计边界。

已删除的过渡产物：`legacy.html`、旧 `src/main.ts` 与 `src/main.tsx` 残留、`src/pages.ts`、
旧 `src/views/` 目录、`LegacyPage.tsx`、`workspace-input.ts` 及其迁移测试。
构建只剩 React 单入口。

迁移收尾时又清掉了随页面一起废弃的字符串渲染侧模块：`inspector.ts`、`process.ts`、
`markdown.ts`、`model-picker.ts`、`review.ts`、`select.ts`、`chat-history.ts`、
`runtime.ts`、`workspace/layout/{index,presets,store}.ts`，
以及未被接线的 `app/hooks/{useMonacoEditor,useTerminalPane}`。
`workspace/layout/schema.ts` 仍保留：`types.ts` 的类型依赖它。

**注意**：`theme.ts` 不是废弃模块，它是外观主题的唯一实现（`Sidebar.tsx` 与
`src/app/main.tsx` 都在用），迁移时被误列入删除清单，不要再按那份旧清单删它。

跨页面共用的格式化与 DOM 小工具仍在 `src/ui.ts`（`fmtTime` / `fmtBytes` /
`statusMeta` / `toast`），React 页面直接复用它。`src/api.ts`、`src/types.ts`、
`src/router.ts`、`src/workspace.ts`、`src/editor.ts`、`src/terminal.ts`、`src/browser.ts`、
`src/im.ts`、`src/pair.ts`、`src/chrome.ts`、`src/modes.ts`、`src/theme.ts` 与
`src/file-history.ts` 也包含被 React 界面调用的共享服务或原生宿主适配代码；
它们不是旧 TS 界面，不能仅因扩展名是 `.ts` 就归档。

## 当前实现范围

* **登录**：`POST /api/auth/login`，访问令牌与刷新令牌写入系统凭据存储
  （macOS 钥匙串 / Windows 凭据管理器；Linux 与浏览器调试模式退回 localStorage）；
  401 时单次刷新，失败则回到登录页。
* **AI 对话**：工作区右侧的对话面板（工具栏对话图标可折叠），与左侧目录、中间编辑器
  同屏。选知识库时走 `POST /knowledge-bases/{id}/agent/stream` 并展示引用；不选时走
  `POST /agent/chat/stream`，只调用本地与设备工具、不做检索。回答按 SSE 增量渲染
  （`run / delta / answer / question / error`），正文经 marked + DOMPurify 清洗后输出，
  支持停止生成、清空对话与「查看运行详情」跳转。
  正文渲染按开源客户端惯例做了增强：代码块带语言标签与一键复制、外链新开页、
  表格与标题有独立排版；只对清洗后的 DOM 做装饰，清洗边界不变。
* **对话上下文**：问题与附件分开传输（`context.attachments`，最多 10 项、总计 64 KiB），
  附件按身份而不是文件名去重，编辑器版本与磁盘版本分开标注，改动后标记过期。
  上下文面板分「本轮准备 / 实际使用」：前者是本机草稿与 `POST /chat/context/preview`
  的发送前估算，后者是服务端 `context.bill`（`coverage=bundle_only`）与每次模型调用的
  `context.snapshot`（预算、估算方法与纳入/省略条数，逐项清单在
  `GET /agent/runs/{id}/context-snapshots`）。刷新历史会话从持久化事件重建，
  不用当前文件冒充历史正文。
  可附带来源：当前文件（编辑器未保存版本）、编辑器选区（含起止行号）、终端选区
  （只取用户选中的可见输出，不采集按键历史）、文本文件与未暂存 Git Diff。
  快照正文按保留期保存，可按 `offset`/`limit` 分页读取；到期后用
  `python -m scripts.purge_context_snapshots --apply` 清空正文但保留元信息。
  打开过的目录会记在 `ipx.workspace.root`，下次启动自动恢复；目录已不存在时清掉记录
  并回到「打开本地工作区」空状态。
* **任务中心**：列表 + 5 个筛选 + 统计；点击行进入整页详情
  （基本信息 / 执行时间线 / 工具调用 / 输出 / 状态分布 / 持久化执行事件）。
* **知识库**：知识库切换、文档列表（索引状态 / 分块 / 大小 / 版本）、
  `POST /knowledge-bases/{id}/query` 混合检索，答案带引用卡片与检索耗时；
  点击引用定位文档，右侧面板显示文档详情并支持重新索引。
* **Agent 目录**：`agents/directory` 列表、能力统计、`/agents/{id}/tools` 工具绑定
  （风险等级 / 审批要求）、最近运行，一键带 Agent 进入对话。
* **工作空间**：`workspace_open` 打开本地目录，文件树（目录 / 搜索 / 新建 / 重命名 / 删除）、
  Monaco 编辑与 `⌘S` 保存、Git 状态 / Diff / 单文件暂存与丢弃 / 分支切换 / 提交全部变更。
  Git 面板固定展示当前分支、变更总数与刷新入口；冲突、已暂存、未暂存分组始终优先展示，
  提交区固定在面板底部并只提交已暂存内容。获取 / 拉取 / 推送与历史、分支、标签、远端、
  Stash、工作树、检查点按「历史与分支 / 远端 / 本地恢复」收进紧凑工具区，打开工具时
  切换为单面板，可直接返回变更列表。工作树列表按 Git 元数据区分主工作树、当前工作树与
  Detached HEAD；移除默认只删除目录，仅 IPX 创建、已合并且未被其他工作树占用的分支
  会在确认后通过 `git branch -d` 清理，未合并分支一律保留。
  文件与 Git 命令只由界面显式操作触发，路径锁在用户打开的工作区根目录内，
  写入、删除、重命名与 Git 操作追加到本地审计日志。
* **终端**：xterm.js + portable-pty，在当前工作区目录启动用户 shell（`$SHELL`）；
  支持新建/关闭、窗口缩放同步、进程退出提示。终端以当前用户的 shell 权限运行，
  不做文件系统沙箱；会话的启动与停止写入本地审计日志，按键内容不落盘。
* **单一导航**：顶部导航只保留 9 个日常入口，按工作、业务、知识与 Agent、更多分组；
  其余 28 个页面收进扩展中心。路由写入 hash（如 `#/app/tasks/:id`），旧的
  `#/workspace/...`、`#/professional/...` 地址仍然可用，进入后自动替换为新地址；
  刷新保持当前页面。
* **扩展中心**（原「专业总览」）：按工作、知识、Agent、执行、编排、集成、观测、治理
  八组展示全部扩展页面，命令面板可以直接跳到任意一个。这些页面与 Web 管理端共用
  `/api` 接口，需要管理员权限，非管理员会看到 403 提示。
* **Harness Center**：位于扩展中心的 Agent 组；登记执行框架与能力，独立配置模型供应商
  和 Profile。Harness 与模型解耦；凭证只保存环境变量引用。当前只登记配置，
  外部 Harness Adapter 尚未接入。
  * **MCP 市场**：注册远程端点（仅登记 / 立即发现）、探测健康、同步工具目录，
    按 Agent 绑定工具并设置「需要审批」。
  * **Skills**：新建 / 编辑技能（含 Agent、部门归属）、一键启停、版本历史与回滚、
    按问题预览命中技能；保存时内容变化才升版。
  * **工作流**：以 JSON 定义创建并发布 v1、追加新版本、发起运行；运行中每 1.5s
    轮询节点状态，终态自动停止。
  * **本地设备**：注册设备（能力至少一项）、一次性配对令牌、改名、覆盖式授权、
    吊销 / 重新启用，以及最近 50 条调用明细与状态筛选。Computer Use 在 macOS 原生运行，
    Windows/Linux 需安装 agent-desktop；都依赖目标应用提供可访问性控件树。
  * **审批中心**：默认展示「待我审批」，禁止自审、尊重指定审批人；批准后立即执行，
    拒绝原因与执行结果留档。
  * **运行监控**：7/14/30/90 天模型用量、成功率与平均耗时，合并数据源异常、
    工具失败与待审批，并可导出 JSON 报告。
* **本地运行时**：桌面端「更多 · 本地设备」负责注册、授权和连接；Tauri 内嵌 Rust 运行时
  通过出站设备通道连接网关。命令行运行时仍可独立用于无头部署与排障。

### 快捷键

| 快捷键 | 作用 |
| --- | --- |
| `⌘K` / `⌘⇧P` | 打开命令面板，跳转到任意页面 |
| `⌘S` | 在工作空间保存当前文件 |
| `⌘↩` | 在 AI 对话输入框里发送 |
| `esc` | 关闭命令面板 |

## 开发

```bash
npm install
npm run tauri dev
```

桌面端默认连接 `http://127.0.0.1:18080`。API 的 `IPX_CORS_ORIGINS` 应包含开发环境的 `http://localhost:1420` 和 macOS 应用的 `tauri://localhost`。如使用 Compose，请将入口映射到本机 18080 端口。

`runtime/` 也可以单独构建与测试，不需要 webview：

```bash
cd runtime
cargo test                    # 协议 / 越界 / 握手 / 退避
cargo run -- --gateway ws://127.0.0.1:8110/device/ws \
  --tenant <uuid> --device-id <uuid> --token <token> --workspace ~/Documents/project
```

## 打包

```bash
npm run tauri build
```

macOS 分发需要签名与公证；`src-tauri/icons/` 里的图标由 `npm run tauri icon` 可重新生成
（`icon.icns` 已随仓库提供）。

## 边界

* **本地文件访问受限**：`local_read_file` 与 `local_list_dir` 仅限授权工作区；
  `local_run_command` 以当前用户权限运行且每次审批。Computer Use 通过辅助功能树读取界面；
  macOS 使用系统 API，Windows/Linux 需要安装 agent-desktop CLI（或设置 `IPX_AGENT_DESKTOP_BIN`）。
  点击、输入、快捷键、滚动与切换前台都逐次审批；目标应用不暴露可访问性元素时无法操作。
* 工作空间根目录由用户显式打开并 `canonicalize`；绝对路径、`..`、符号链接逃逸会被拒绝，
  新文件只信任已解析的父目录。
* 工作空间的写文件 / 建目录 / 重命名 / 删除 / Git 暂存、丢弃、切换分支与提交追加本地审计日志
  （优先 `~/Library/Application Support/ai.ipx.desktop/workspace-audit.jsonl`；
  Application Support 不可写时回退到 `~/Library/Logs/ai.ipx.desktop/workspace-audit.jsonl`）。
* 「丢弃修改」只处理未暂存的变更：已跟踪文件还原到 HEAD，未跟踪文件会被直接删除；
  已暂存的文件需要先取消暂存，后端会拒绝直接丢弃。
* 终端在打开的工作区目录里启动，但**不是文件系统沙箱**：shell 以当前用户权限运行，
  可以主动 `cd` 到其他目录；审计只记录会话启动/停止，不记录按键内容。
* 令牌只留在本机：正式构建下访问令牌与刷新令牌写入系统凭据存储
  （`secure_store_*` → macOS 钥匙串 / Windows 凭据管理器），内存里只留副本；
  旧安装的 localStorage 明文令牌在首次 `hydrate()` 时迁移并删除。
  `vite dev` 与非 Tauri 预览不碰钥匙串（未签名构建会触发交互式授权），退回
  localStorage；凭据存储不可用时也走同一回退，避免把用户锁在登录页。令牌不写日志。
* 详细协议与部署说明见 [docs/desktop-local-runtime.md](../docs/desktop-local-runtime.md)。
