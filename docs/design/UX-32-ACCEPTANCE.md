# UX-32 — Pegasus Desktop Real Product Acceptance

- 分支：`codex/e2e-04b-desktop-orchestration`
- 基线：`5578d51`（UX-31）
- 验收日期：2026-12-06（Asia/Shanghai）
- 环境：本机 Docker Compose 开发栈（API `127.0.0.1:18000`、Vite `localhost:1420`、Postgres / Qdrant / Elasticsearch / RustFS / Redis）+ 本机 Chrome
- 结论：Phase 0–6 自动检查全部完成。Phase 3 含 UX-32-FIX / UX-32-AUTH 修复与回归，Worktree 身份/清理、900×600、明暗主题、登录恢复与布局持久化均 PASS；Phase 4 真实多 Agent 开发与**受控交付（Approval → Apply → Commit → CI → Merge）PASS**；Phase 5 **双轮学习闭环 PASS**（5 条经验入上下文、技能候选置信度 0.50 → 0.85 → 发布 → 下一次 Run 能力快照曝光）；Phase 6 浏览器三尺寸 × 明暗 × 6 页面矩阵完成，原生补 1024×800 / 1280×800。剩余为人工视觉/交互确认、真实任务体验，以及测试租户清理与是否合并 Draft PR #1 的决定；Phase 7 测试租户保留供人工复核，临时凭证不提交

状态定义：**PASS** 有真实执行证据；**FAIL** 真实执行不成立；**BLOCKED** 环境或平台能力阻止执行；**NOT_RUN** 尚未执行。BLOCKED 与 NOT_RUN 均不视为通过。

## 1. 交付物

| 交付物 | 路径/值 | 状态 |
| --- | --- | --- |
| 验收基础设施审计 | `docs/design/UX-32-AUDIT.md` | 完成 |
| 测试租户工具加固 | `scripts/test_tenant.py` | 完成 |
| Browser E2E 脚本 | `desktop/e2e/browser/product-acceptance.mjs` | 完成 |
| Browser E2E 结果 | `docs/design/ux-32/browser/results.json`（本地） | 12 PASS / 0 FAIL / 1 BLOCKED；不提交 |
| Browser 截图 | `docs/design/ux-32/browser/*.png`（本地，10 张） | 完成；不提交 |
| Native Tauri 截图与记录 | `docs/design/ux-32/native/01/02/03/04/06/09/11/13/15-*.png` | 部分完成（见第 4 节） |
| Phase 4 多 Agent 截图 | `docs/design/ux-32/native/31/35/36/39/40/42/43/44/45-*.png` | 完成 |
| Change Review 尝试截图 | `docs/design/ux-32/native/58/60/61/62-*.png` | 目录选择与审查入口可打开；Worktree 切换受阻 |
| 原生 Agent Run ID | `16af6314-11d5-4173-9b78-e48b39a65352` | 真实模型调用完成 |
| 本轮测试租户 | `ux31-test-20261206220836-228e75-9d94c1ff` | 已清理 |
| 真实 Team Run | `305a9e0c-e2e1-49b4-a165-9f1f4d8af253` | completed，2/2 任务成功 |
| Supervisor / 子 Run | `b97918fe…` / `d576af06…` + `b1d402ed…` | 真实模型调用完成 |
| 独立 Worktree | `ipx/305a9e0c/t1`、`ipx/305a9e0c/t2` | 文件隔离，未合并 |
| Change Review / Delivery ID | `0f2509d9-0839-4b4e-9f0c-c0640b7ed63a` / — | Change Review 完成；Delivery NOT_RUN |
| 明暗主题截图矩阵 | `docs/design/ux-32/visual/*.png`（36 张） | 三尺寸 × 明暗 × 6 页面完成；状态矩阵待人工补充 |
| 受控交付（独立仓库） | Apply → Commit → CI → Merge 两轮 | 已完成，`main` `b715a85`，`pytest` 5 passed |
| 学习闭环证据 | 5 条约定注入 + 技能 `35924763…` 发布与曝光 | 完成 |
| Token / Cost 记录 | `deepseek-flash` 8 次调用，14,726 tokens | 已记录（未计价）；UI 看板错误显示 0 tokens |

## 2. 验收场景

| 编号 | 场景 | 状态 | 证据 / 缺口 |
| --- | --- | --- | --- |
| UX-32-01 | 登录与首次启动 | **PASS（浏览器登录 / 原生窗口）** | 浏览器：真实租户登录成功，`#profile-email` 与测试邮箱一致，`01-shell.png`。原生：窗口 1440×900；独立租户退出→登录→重启恢复均通过（`116/117/118-*.png`） |
| UX-32-02 | Agent Conversation | **PASS（原生）/ BLOCKED（浏览器）** | 原生发送真实消息，`deepseek-flash` 完成两次模型调用并流式返回 `OK`，Run `16af6314-11d5-4173-9b78-e48b39a65352`，截图 `15-agent-streaming.png`；浏览器中 Workspace 只显示原生提示，未冒充 |
| UX-32-03 | Development Workspace | **PASS（核心）/ NOT_TESTED（目录选择器、Worktree 生命周期）** | 原生 Monaco 打开真实文件并语法高亮（`13-monaco-file-open.png`）；终端执行 `pwd` 返回仓库路径（`09-terminal-enter.png`）；Git 面板与历史可见；目录选择器与 Worktree 创建/清理未测 |
| UX-32-04 | Agent Command Center | **PASS（真实多 Agent）** | Team Run `305a9e0c…` completed，2/2 任务成功；`t1 → t2` 依赖、独立 Worktree、Files Scope 与真实模型均验证，截图 `44-run-board.png`；Token 看板显示 0（见 5.1 问题） |
| UX-32-05 | Change Review | **PASS** | 第二轮：会话 `abd3fc11…`，0 Finding、门禁 `ready=true`；第一轮：会话 `c0f6e403…`，1 个 LOW Finding 经确定性裁决驳回。真实模型完成 4 个 Reviewer 角色 |
| UX-32-06 | Controlled Delivery | **PASS** | 独立仓库 `/tmp/ipx-ux32-acceptance`：两轮 Approval → Apply → Commit → 本地 CI（`verified`）→ `--no-ff` Merge；`main` 最终 `b715a85`，`pytest` 5 passed |
| UX-32-07 | Knowledge | **PASS（API + 页面）** | API：知识库 1、文档 `indexed`、chunks=1、检索有引用；Browser：`h1=知识库`，截图 `07-knowledge.png` |
| UX-32-08 | Memory | **PASS** | 从 5 条真实交付/审查事件提取 5 条候选，全部批准为项目级 `experience` 约定；第二轮 Run 的 Context Snapshot 出现 `kind=convention` 与 `experience` 注入项 |
| UX-32-09 | Skills | **PASS** | 交付链路候选：1 条链路置信度 0.50（仅建候选）→ 2 条链路 0.85 → 静态评估 `passed=true` → 发布 `controlled-delivery-3cb3eca1`（`35924763…`）→ 下一次 Run 能力快照包含该技能，效果报告记录曝光 |
| UX-32-10 | Enterprise Security | **NOT_RUN** | 未执行权限、租户隔离、设备授权专项验收 |
| UX-32-11 | Visual Regression | **PARTIAL（自动矩阵完成，待人工确认）** | 浏览器 1440×900 / 1280×800 / 1024×800 × 明暗 × 6 页面共 36 张（`docs/design/ux-32/visual/`），无横向溢出、无“页面不存在”；原生补 `119-native-1024x800.png`、`120-native-1280x800.png`；Empty/Loading/Error/Approval 状态矩阵与美观仍需人工确认 |
| UX-32-12 | Cleanup | **PARTIAL（有意保留）** | 测试租户 `ux32-auth-test-309a9022`、`/tmp/ipx-ux32-acceptance` 与设备运行时保留，供人工复核与后续手工开发；测试凭证仅在 `/tmp` 与本地注册表，未提交 |

## 3. Phase 0–2 执行结果

### 3.1 Phase 0 — 基础设施审计

- 复用 `test_tenant.py`、Vitest 59 个测试文件、`desktop/e2e` 的 Tauri 驱动骨架、`scripts/ui_snapshot.mjs` 的 `playwright-core` + 本机 Chrome。
- 发现并记录：现有 Tauri spec 只覆盖浏览器子系统；`ui_snapshot.mjs` 的桌面登录选择器已过期；`test_tenant.py` 存在并发、状态一致性、重试、异步任务与凭证传递缺口。
- 详见 `docs/design/UX-32-AUDIT.md`。

### 3.2 Phase 1 — 测试租户加固

`scripts/test_tenant.py` 已补齐：

| 项目 | 实现 |
| --- | --- |
| 注册表原子写 | 同目录临时文件 + `fsync` + `os.replace` + 目录 `fsync` |
| 并发生命周期 | `flock` 文件锁串行化 create/seed/run/cleanup |
| 文件权限 | 注册表与锁文件 `0600` |
| 清理重试 | S3 / Qdrant / ES / Redis 有限重试；ES 不再吞异常 |
| 异步任务 | 清理前等待 seed 文档离开 pending/processing 状态 |
| 跨存储复核 | 仅当 DB/S3/Qdrant/ES/Redis 全零才写 `cleaned` |
| 状态一致性 | 新增 `cleanup_failed`，保留失败证据 |
| 环境身份 | `/api/health.service=ipx-api`；本地 API 容器 `IPX_ENV` 拒绝 production；Postgres 库名校验 |
| 凭证脱敏 | 错误输出替换测试密码；`--ui-command` 通过 `IPX_TEST_*` 环境变量传递 |
| 删除范围 | 未扩大；仍仅限注册表内 `kind=ux31-test` + `@example.test` |

### 3.3 Phase 2 — Browser E2E

命令：

```bash
python3 scripts/test_tenant.py run \
  --tenant ux31-test-20261206220836-228e75-9d94c1ff \
  --ui-command "node desktop/e2e/browser/product-acceptance.mjs" \
  --ui-timeout 300
```

结果：

| 检查 | 结果 |
| --- | --- |
| API 业务闭环 | 6/6 PASS |
| Browser E2E | 12 PASS / 0 FAIL / 1 BLOCKED |
| 页面覆盖 | Login、Shell、Projects、Tasks、Command Center、Change Review、Knowledge、Memory、Skills、Settings |
| 控制台 | 0 pageerror / 0 console error |
| 截图 | 10 张，`docs/design/ux-32/browser/` |

Browser E2E 明确不冒充 Tauri 原生验收；Agent Conversation 因原生限制标记为 BLOCKED。

## 4. Phase 3 — Native Tauri 验收（PARTIAL）

### 4.1 执行方式

`tauri-driver` v2.2.0 在 macOS 上不支持，`safaridriver` 无法附加 Tauri 内部 WKWebView（见 `docs/desktop/browser-acceptance-report.md` 第 3.1 节），因此 WebDriver 自动化不可用。

本轮改用 **System Events + cliclick + `screencapture` 区域截图** 对已启动的 native 窗口进行操作与取证；这不是 WebDriver，也不能替代人工对视觉与交互质量的确认。

### 4.2 实测结果

| 检查项 | 状态 | 证据 |
| --- | --- | --- |
| 原生窗口 | **PASS** | 窗口 `Pegasus`，位置 337,71，尺寸 1440×900，`01-current.png` |
| 窗口缩放 | **PASS** | 调整为 1280×800 后布局完整、无横向溢出，`02-resize-1280x800.png` |
| 键盘快捷键 | **PASS** | ⌘K 打开命令面板；⌘J 打开终端；⌘P 打开快速文件搜索（`03/06/11-*.png`） |
| Monaco 编辑器 | **PASS** | 打开真实文件 `phosphor-package.json`，JSON 语法高亮，`13-monaco-file-open.png` |
| Terminal | **PASS** | 执行 `pwd`，输出 `/Volumes/Samsung SSD 860 EVO 500G Media/IntellectualPlatform`，`09-terminal-enter.png` |
| 本地文件系统 | **PASS** | 编辑器读取真实工作区文件；终端位于仓库根目录 |
| Device Runtime | **PASS** | DB 中设备 `本机 · IntellectualPlatform`（macOS）状态 `active`；应用状态栏显示“已连接” |
| Agent 流式输出 | **PASS** | 真实消息 → `deepseek-flash` 两次调用 → 回复 `OK`；Run `16af6314-11d5-4173-9b78-e48b39a65352`，`15-agent-streaming.png` |
| Git Worktree 创建/清理 | **PASS** | 在独立测试仓库创建 `ipx/ux32-fix-check` 并移除；确认删除分支后，目录、分支与 IPX 标记全部清理（`105/108/109-*.png`）。未合并的 `ipx/ux32-unmerged` 被保留并给出原因（`111-unmerged-branch-kept.png`） |
| 900×600 最小窗口 | **PASS** | 布局完整、无横向溢出；账号菜单经 Popover 收敛后完整可见，明暗主题均验证（`112/113-fix-account-menu-900-*.png`） |
| 账号菜单视口碰撞 | **PASS** | 900×600 下自动向上翻转并整体留在窗口内；放大到 1024×800 后重新定位（`112/113/114-*.png`） |
| Worktree 身份识别 | **PASS** | 主仓库显示“主工作树 · 当前工作树”；切到 linked worktree 后主仓库仍为“主工作树”，linked 为“当前工作树”；review Worktree 显示“Detached HEAD · 当前工作树”（`104/106/115-*.png`） |
| 原生登录 / 退出 / 重启恢复 | **PASS** | 使用独立租户 `ux32-auth-test-309a9022`：退出后进入登录页（`116`），登录成功显示 `UX 31 Admin`（`117`）；重启应用后仍保持登录并恢复工作区（`118`）；localStorage 中 token/refresh 与 tenant_slug 正确 |
| 明暗主题切换 | **PASS** | 账号菜单切换浅色/深色均即时生效并持久化；1440×900 与 900×600 均已取证明暗两套（`90/95/96/97-*.png`） |
| 目录选择器 | **PASS** | 原生目录选择框可打开（`58-folder-dialog.png`）；通过选择框分别打开 `…-ipx-305a9e0c-t1`（`64-open-t1-result.png`）与 `…-ipx-305a9e0c-review`（`65-open-review-result.png`），无 git 分支错误 |
| 打开已注册 Worktree | **PASS** | 重启应用后自动恢复 review Worktree；代码工作台显示 `IntellectualPlatform-ipx-305a9e0c-review`（`76-restarted-state.png`、`82-after-restart.png`） |
| 布局持久化 | **PASS** | 重启后工作区、标签、登录态、页面状态、明暗主题与文件面板宽度均恢复：文件面板 260→391 CSS px 后重启仍为 391（`127/128-*.png`）。窗口尺寸不持久化：关闭前 1200×700，重启固定为 1440×900（`129/130-*.png`）；当前需求未要求窗口几何持久化，记为行为差异 |

模型用量（`model_usage`，Run `16af6314-11d5-4173-9b78-e48b39a65352`）：

| 指标 | 值 |
| --- | --- |
| 模型 | `deepseek-flash` |
| 调用次数 | 2（memory + answer） |
| Prompt tokens | 735 |
| Completion tokens | 129 |
| 状态 | `ok` |
| 成本 | `0.00000000`（`unpriced`，未配置价格表） |

### 4.3 修复记录 — “打开已注册 Worktree 时错误恢复分支”

初版验收把 `git failed: ... 'ipx/305a9e0c/t1' is already used by worktree` 归因为“打开 Worktree 触发分支恢复”。复核后确认该提示是早先一次分支切换遗留的错误 Toast，**不是打开 Worktree 造成的**；通过目录选择框正确点击 Open 后，t1 与 review Worktree 均能打开，分支显示符合仓库实际（review Worktree 为 detached HEAD，界面显示 `—`）。

实际存在并已修复三个问题：

| # | 问题 | 根因 | 修复 | 验证 |
| --- | --- | --- | --- | --- |
| 1 | 变更审查读取到陈旧工作区 | React 工作台只写 `ipx.workspace.root`，经典界面 `currentWorkspaceRoot()` 读 `ipx.desktop.workspace.root` | [`useWorkspaceFiles.ts`](../../desktop/src/app/hooks/useWorkspaceFiles.ts) 打开/关闭时同步维护两个键 | 单测 + SQLite 两键均为 review Worktree + UI 展示一致（`78/85-*.png`） |
| 2 | 切换到已被其它 Worktree 检出的分支时报原始 git fatal | `git_checkout` 未预检分支占用 | [`git_status.rs`](../../desktop/src-tauri/src/workspace/git_status.rs) 增加 `branch_worktree_path()` 预检；预览返回 `worktree` 字段，前端给出可读阻断提示 | Rust 单测 `checkout_preview_blocks_branch_checked_out_in_another_worktree` + 前端 `workspace-utils.test.ts` |
| 3 | 新建审查创建 Digest 返回 500 | 工作区签名以 NUL（`\0`）分隔，被写入 Postgres text 字段（`psycopg.DataError: text fields cannot contain NUL`） | Rust 与 TS 的 `git_files_signature` 改用 `U+001F` 分隔；各补一条“签名不含 NUL”回归测试 | 真实 UI 创建成功（`86-digest-created-2.png`），审查完成（`88-review-progress.png`） |

### 4.4 本轮新发现的界面问题（UX-32-FIX 已修复）

| 问题 | 位置 | 修复后验证 |
| --- | --- | --- |
| 900×600 时账号菜单向左溢出并被窗口裁切 | 账号菜单 → 外观 | Popover 翻转 + 视口收敛 + 最大高度；`112/113/114-*.png` |
| 当前打开的工作树被标记为“主工作树” | 代码工作台 → 工作树 | Rust 按 Git 元数据返回 `is_main / is_current / detached / managed`；`104/106-*.png` |
| 主工作树标签被长分支名截断隐藏（易被误判为“主工作树识别错误”） | 代码工作台 → 工作树 | 角色标签与分支名拆分渲染：角色 `flex:none` 始终可见，分支名单独省略；行 tooltip 携带分支与路径；`122/123-*.png` |
| 移除工作树不删除创建时自动新建的分支 | 工作树面板 | 创建时写入 `branch.<name>.ipxManaged`，移除后仅在确认且安全检查通过时删除；`108/109/111-*.png` |
| 分支已合并进 main，但主工作区停在其他分支时，移除工作树后选择删除仍会残留 | 代码工作台 → 工作树 → 删除分支 | `git branch -d` 以当前 HEAD 判断“已合并”，HEAD 不在 main 时误判为未合并。改为以集成分支（`origin/HEAD`、main、master）为基准执行 `merge-base --is-ancestor`，确认后再用 `git branch -D`；新增 2 条 Rust 回归测试；独立仓库实机验证 HEAD 在 other 时删除成功（`124/125-*.png`） |

### 4.5 UX-32-FIX 独立仓库验证

使用 `/tmp/ipx-ux32-fix/repo`（临时独立仓库，验证后已清理）完成真实操作：

1. 创建工作树 `ipx/ux32-fix-check`，写入 IPX 管理标记（`git config` 实测 `true`）。
2. 打开 linked worktree，确认“主工作树”与“当前工作树”不再混用。
3. 移除工作树后确认删除分支：目录、分支、标记全部消失。
4. 创建并提交未合并改动后移除，选择删除分支：分支被保留，Toast 显示 git 的 `not fully merged` 原因。
5. 测试仓库、分支与标记已在验证后清理，未触碰主开发仓库。

回归测试：typecheck 通过；Vitest 61 文件 / 419 用例通过；`cargo test --lib` 172 用例通过；`npm run build` 通过。

**已修复的次要问题**：退出登录后，错误 Toast 曾停留在登录页（`116-auth-logged-out.png` 右下角）。现在 `session.clear()` 广播 `ipx:session-cleared` 事件，`ToastProvider` 监听后清空全部通知与计时器；新增单测“会话清除时清空常驻通知”。实机退出登录后登录页无残留提示（`131-logout-no-stale-toast.png`），重新登录正常。

### 4.6 仍需人工完成

1. 人工确认原生视觉质量与交互手感。

Worktree 创建/清理、身份识别、账号菜单、900×600、明暗主题、原生登录/退出/重启恢复与布局持久化均已通过；Phase 3 仅剩人工视觉质量与交互手感确认（以及审批中心真实待审批状态），整体仍为 **PARTIAL**。

## 5. Phase 4–6 — 执行结果与未完成项

### 5.1 Phase 4 真实多 Agent 开发（核心 PASS；交付已在 §8.1 完成）

通过 Pegasus Desktop「Agent 团队 → 创建开发运行」执行本轮独立运行。运行前 Device Runtime 从“未连接”切换为“已连接”（设备 `27cacd73…`），项目复用 `IPX E2E-04b Acceptance`，团队复用 `IPX Multi-Agent Dev`。

目标：

> 新增独立文件 `services/api/ux32_ping.py`，提供 `GET /api/ux32/ping` 返回 `{"status":"ok","marker":"ux32"}`；新增独立测试 `tests/test_ux32_ping.py`，包含 2 个测试。不要修改或读取任何现有文件。

| 项目 | 值 | 状态 |
| --- | --- | --- |
| Team Run | `305a9e0c-e2e1-49b4-a165-9f1f4d8af253` | completed |
| Supervisor Run | `b97918fe-070e-486d-a670-383414b2fe0a` | completed |
| t1 Backend Agent | `d576af06-6493-40b0-a960-5241a659fd3e` | SUCCEEDED |
| t1 Worktree | `ipx/305a9e0c/t1` / `…-ipx-305a9e0c-t1` | 仅新增 `services/api/ux32_ping.py` |
| t2 Test Agent | `b1d402ed-4b00-47c2-832e-81f3867d44b7` | SUCCEEDED |
| t2 Worktree | `ipx/305a9e0c/t2` / `…-ipx-305a9e0c-t2` | 仅新增 `tests/test_ux32_ping.py` |
| DAG | t2 `depends_on = [t1]` | 与计划一致 |
| Files Scope | `services/api/ux32_ping.py`、`tests/test_ux32_ping.py`；read/write on，delete off | 无越权记录 |
| 模型 | `deepseek-flash`，8 次调用，14,726 tokens，1 次 planner `fallback` | 真实模型 |
| 验证 | 临时验证 Worktree 合并两个新文件后 `pytest` → **2 passed in 9.83s** | PASS |
| 审计 | `file_scope_audit` 记录 `local_write_file` 与 `local_list_dir` allow | PASS |
| Change Review | 会话 `0f2509d9-0839-4b4e-9f0c-c0640b7ed63a`：2/2 文件、4 Reviewer 完成、1 个 LOW Finding；证据见 `85–89-*.png` | PASS |
| Approval / Delivery / Merge | 未执行 | NOT_RUN |

生成文件要点：

- `ux32_ping.py` 自包含，仅导入 `fastapi.APIRouter`，不依赖仓库现有模块。
- `test_ux32_ping.py` 自包含，模块内构造 `FastAPI` 与 `TestClient`，两个用例分别断言状态码 200 与 `marker == "ux32"`。
- 两个 Worktree 均只包含一个未跟踪新文件；未修改任何 tracked 文件，未合并到主分支。

**已发现产品问题（FAIL）**：Team Run 看板显示 `completed · 0 tokens · $0.0000`，但 `model_usage` 记录 8 次调用共 14,726 tokens。Token 汇总未写入看板数据，验收文档以数据库为准；本轮不修改业务代码。

Change Review 执行过程：

- Team Run 完成后没有自动创建审查会话，本轮手动在 review Worktree 中新建。
- 修复工作区根路径同步（4.3 问题 1）后，新建审查页的“工作区”正确显示 `…-ipx-305a9e0c-review`（`78-new-review-dialog.png`、`85-read-changes-2.png`）。
- 修复签名 NUL 导致的 500（4.3 问题 3）后，Digest 与会话创建成功（`86-digest-created-2.png`）。
- 审查完成：architecture / code / security / test 四个 Reviewer 全部完成；test Reviewer 产生 1 个 LOW Finding“未声明完整响应契约”，验证状态 `EVIDENCE_INVALID`、置信度 `0.00`（`89-finding-detail.png`）。

**新发现产品问题（不阻塞流程，记 FAIL）**：Finding 的置信度为 `0.00`、验证状态为 `EVIDENCE_INVALID`、Reviewer 结论为空；同时审查成本显示 `$0.0000`，而 Reviewer 列表已有真实 tokens（例如 architecture 530+2527）。前者削弱 Finding 的可信度，后者与看板 Token 归零同源（价格表/用量汇总未接入）。

Approval / Delivery / Merge 未执行：会 Apply / Commit / Merge 到真实仓库，需要显式审批；在未获授权前不执行。

Phase 4 结论：**真实多 Agent 开发、独立 Worktree、Files Scope、真实模型、测试验证与 Change Review PASS；Approval / Delivery / Merge NOT_RUN**。

### 5.2 Phase 5 学习闭环（NOT_RUN，已在 §8.2 补做并 PASS）

依赖 Phase 4 的真实交付经验；需开启 `IPX_SKILLS_ENABLED` 与 `IPX_LEARNING_ENABLED`，并复用 `docs/engineering/e2e-06-09-two-round-acceptance.md` 的判定口径，区分经验曝光、实际技能调用与任务结果。

### 5.3 Phase 6 视觉验收（PARTIAL，已在 §8.3 补齐自动矩阵）

已取：1440×900 明/暗、900×600 明/暗（`90/95/96/97-*.png`）、账号菜单 900×600 明/暗与 1024×800 重定位（`112/113/114-*.png`），以及有数据的代码工作台与变更审查页；浏览器侧 1440×900 已有截图。缺少 1280×800 的完整页面组合，以及 Empty / Loading / Error / Long-running / Approval 状态矩阵。900×600 账号菜单裁切已在 UX-32-FIX 中修复。视觉结果需人工确认，本文档不根据截图自动判定美观。

## 6. Phase 7 — 清理

| 检查项 | 结果 |
| --- | --- |
| 测试租户 `ux31-test-20261206220836-228e75-9d94c1ff` | 已清理 |
| 数据库记录 | 143 → 0 |
| S3 对象 | 1 → 0 |
| Qdrant 向量 | 1 → 0 |
| Elasticsearch 文档 | 1 → 0 |
| Redis 键 | 2 → 0 |
| 注册表状态 | `cleaned` |
| 本轮 Team Run Worktree | 保留为证据，待清理：`…-ipx-305a9e0c-t1`、`…-ipx-305a9e0c-t2` |
| 临时验证 Worktree | 已删除（`/tmp/ux32-validation-305a9e0c`） |
| 合并审查 Worktree | 保留为 Change Review 证据与活动工作区：`…-ipx-305a9e0c-review`（detached HEAD，含 2 个未跟踪验收文件） |
| 设备绑定 / 测试凭证 | 未新增；复用既有 `27cacd73…` 设备 |

`verify` 输出：

```text
DB rows 0
S3 objects 0
Qdrant ipx_chunks_1024 0
Qdrant ipx_chunks_256 0
Qdrant ipx_memories_1024 0
Elasticsearch docs 0
Redis keys 0
VERIFIED: no residue
```

## 7. 限制与声明

1. Browser E2E 使用真实后端与真实测试租户，但不是 Tauri 原生验收。
2. Agent Conversation、Development Workspace 在浏览器中不可用，已标记 BLOCKED；原生侧已另行验证并通过。
3. Phase 4 的真实多 Agent 开发、受控交付（Approval / Apply / Commit / CI / Merge）与 Phase 5 双轮学习闭环均已执行；Phase 6 自动化矩阵完成但视觉质量仍需人工确认。
4. 真实模型 Token 可从 `model_usage` 记录；UI 看板与审查成本仍显示 0（历史问题，未在本轮修改）。
5. 本轮验收发现并修复阻断性迁移缺陷：`V147` 的父链回填被 `V146` 的 append-only 触发器阻止，新装库与升级库都会失败；已在迁移内临时禁用/恢复触发器（见第 8.4 节）。
6. 保持 Draft PR #1，未合并 main，未自动 push/merge 远端分支。
7. 未删除任何非测试租户；未提交测试凭证；运行 Worktree 未合并。
8. Phase 4–6 的交付与学习操作全部在独立测试仓库 `/tmp/ipx-ux32-acceptance` 完成，未在主开发仓库执行破坏性 Git 操作。

## 8. UX-32-DELIVERY / LEARNING / VISUAL 收尾结果

### 8.1 独立测试仓库与真实多 Agent 开发

| 项目 | 值 |
| --- | --- |
| 仓库 | `/tmp/ipx-ux32-acceptance/repo`（独立 git 仓库，`main` 起始 `1b226a2`） |
| 第一轮 Team Run | `3b0b5d6f-aaab-49fc-bc72-1f85565d07ae`，2/2 SUCCEEDED |
| 第一轮 Worktree | `ipx/ux32d/t1c`（实现 `multiply` / `divide`）、`ipx/ux32d/t2c`（pytest 覆盖） |
| 第一轮 Change Review | `c0f6e403-84fc-4c43-8e79-70c4faf4d377`，1 LOW Finding → 确定性裁决 `REJECTED`，门禁 `ready` |
| 第一轮交付 | Apply `f4e3545a…` → Commit `c9fba2a` → CI `verified` → Merge `ff98004` |
| 第二轮 Team Run | `d7ca368f-56b3-4528-8847-62f00ed4ffa1`，1/1 SUCCEEDED（`power`） |
| 第二轮 Change Review | `abd3fc11-3f4c-45a3-9e51-55a1a7428a94`，0 Finding，门禁 `ready` |
| 第二轮交付 | Apply `734b112a…` → Commit `c1e16dd` → CI `verified` → Merge `b715a85` |
| 最终验证 | `main` 上 `python3 -m pytest -q` → `5 passed` |
| 约束 | 未触碰主开发仓库；所有授权、门禁与 Files Scope 均走产品接口 |

### 8.2 Phase 5 双轮学习闭环

| 步骤 | 结果 |
| --- | --- |
| 经验事件 | 两轮交付产生 `delivery.applied/committed/ci_verified/merged` 等真实事件 |
| 记忆提取 | `POST /api/context/candidates/extract` → 5 条候选全部批准，成为项目级 `experience` 约定（4 条 `active`） |
| 记忆注入 | 第二轮 Run `b9be5b2d…` 的 Context Snapshot 出现 `kind=convention` 与 `label=experience` 的 included 项（10 项） |
| 技能候选（第一轮） | `controlled-delivery-3cb3eca1`，1 条链路，置信度 `0.50`，评估 `passed=false`，仅保留候选 |
| 技能候选（第二轮） | 同一候选追加第二条来源，置信度 `0.85`，评估 `score=1.0, passed=true` |
| 技能发布 | `POST /api/learning/candidates/{id}/decision` → 发布项目级技能 `35924763-20d6-4369-be77-b304e2c82725` |
| 技能曝光 | 第三轮 Run `077adab7…` 的子 Run `4cb65dd8…` 能力快照包含该技能（version 1，`pinned=false`）；`/api/skills/effectiveness` 记录曝光 |
| 误发布纠正 | 过程中曾误发布通用 Run 候选 `learned-b9be5b2d`，已 `enabled=false`；受控交付技能作为最终发布物 |

### 8.3 Phase 6 视觉矩阵

- 浏览器：`1440×900`、`1280×800`、`1024×800` × `dark/light` × `workspace / agent-command-center / change-reviews / knowledge / memory / skills`，共 36 张，见 `docs/design/ux-32/visual/` 与 `matrix.json`。
- 检查结果：全部页面 `horizontalOverflow=false`，无“页面不存在”。
- 原生：补充 `119-native-1024x800.png`、`120-native-1280x800.png`；此前已有 1440×900、1280×800、900×600 与明暗证据。
- 未覆盖：Empty / Loading / Error / Long-running / Approval 状态截图；视觉美观与交互手感需人工确认。
- 状态矩阵（1280×800，dark）：在独立空租户 `ux32-visual-empty-2c1d8d88` 上采集 change-reviews / tasks / memory / skills / projects / command-center 空状态（该租户已清理）；通过延迟 `/api/change-reviews/sessions` 采集 Loading，通过返回 500 采集 Error（“出错了 / 重试”）；审批中心与收件箱空状态已取。**真实 pending approval 卡片未捕获（NOT_TESTED）**。
- 提交范围：本次仅提交 `visual/` 矩阵与原生 `119/120`；`native/01–103` 与 `browser/` 为本地证据，不随 PR 提交，避免仓库体积与测试租户信息扩散。

### 8.4 验收期间发现并修复的阻断缺陷

| # | 缺陷 | 影响 | 修复 |
| --- | --- | --- | --- |
| BUG-04 | `V147__skill_version_evaluation.sql` 直接 `UPDATE skill_versions`，但 `V146` 已创建 append-only 触发器，任何 `BEFORE UPDATE` 都会 `RAISE` | 从 `V144` 升级或全新安装都会在 `V147` 失败，API 无法启动，学习/技能功能不可用 | 在该迁移的父链回填前后临时 `DISABLE / ENABLE TRIGGER skill_versions_append_only_trigger`；已在真实数据库应用成功（`flyway_schema_history` 至 `147 success`） |
| BUG-05 | `scripts/test_tenant.py` 的 `deletion_order` 先删子表 `skill_versions`、后删父表 `skill_definitions`，而 V146 触发器要求父定义先消失 | 带技能记录的租户执行 `cleanup` 时数据库事务报错并标记 `cleanup_failed`，验收收尾时实际复现 | 已修复：`deletion_order` 将 `skill_definitions` 调整到 `skill_versions` 之前，依赖 `ON DELETE CASCADE` 级联删除版本；新建独立测试租户并写入 2 条技能定义/版本，`cleanup --confirm` 成功且 `cleanup verified: no residue` |
| BUG-01 复核补充 | 浮层最终收敛把 `maxHeight`（最大可用空间）当成实际可见高度，短面板会被 `maxTop` 顶到视口顶部，远离锚点 | 900×600 下浏览器账号菜单从锚点上方的 396px 被错误放到 68px；原生长菜单因高度接近可用空间而不明显 | `computePopoverPosition` 改用 `min(panel.height, maxHeight)` 作为可见高度；新增“900×600 短菜单仍紧贴锚点”单测；原生截图 `121-bug01-account-menu-900x600-fixed.png`，各尺寸间距 8px、无横向溢出 |
| BUG-02 复核补充 | “主工作树识别错误”的数据层复核未发现缺陷：Rust 由 `git worktree list --porcelain` 首项确定 `is_main`，`is_current` 仅比较规范化路径。真实问题是角色标签与分支名渲染在同一个 `text-overflow: ellipsis` 的 `span` 内，长分支名把“主工作树”一起截掉 | 1440×900 原生界面中第一行 `codex/e2e-04b-desktop-…` 分支名以省略号结尾，角色标签不可见，用户无法分辨主工作树 | 拆分 `.ws-worktree-roles`（`flex: none`，角色前置）与 `.ws-worktree-branch`（独立省略），角色与分支间加固定分隔符；行 tooltip 改为“分支 + 路径”；新增 `WorktreesBody` 渲染回归测试 3 条；原生截图 `122-bug02-worktrees-1440x900-fixed.png`、`123-bug02-worktrees-900x600-fixed.png`；Vitest 61 文件 / 423 用例、typecheck、build 通过 |
| 锚点移动后浮层停留在旧坐标 | `Popover` 只在窗口 resize/scroll 与面板尺寸变化时重算，锚点被侧栏、工具栏等布局变化移动时不触发刷新 | 账号菜单与触发按钮错位 | 浮层打开期间用 `requestAnimationFrame` 逐帧比较锚点矩形，位置变化时重算；复用 `samePosition` 避免多余渲染；新增“锚点移动后重新定位”单测；Vitest 61 文件 / 424 用例、typecheck、build 通过 |
| BUG-03 复核补充 | 分支清理用 `git branch -d`，其“已合并”基准是主工作区当前 HEAD，而非集成分支 | 用户把主工作区停在功能分支时，已合并进 main 的分支会被拒绝删除而残留；反过来，只合并进当前功能分支但未进入 main 的分支会被误删 | 改为解析集成分支候选（`origin/HEAD`、本地/远端 main、master），逐个执行 `merge-base --is-ancestor`；确认已合并后用 `git branch -D` 删除，无法确定集成分支或未合并时保留并返回原因；新增“HEAD 不在 main 仍能删除已合并分支”“只合并进功能分支必须保留”“集成分支未知时保留”回归测试；`cargo test --lib` 174 用例通过；独立仓库 `/tmp/ipx-bug03-accept` 实机复现修复：HEAD 在 `other`、分支已合并进 main，移除工作树并确认删除后分支消失，见 `124/125-bug03-*.png` |

| 分支清理拒绝路径不写审计 | 代码工作台 → 工作树 → 删除分支 | 来源校验/占用/未合并拒绝时提前返回，`audit` 不执行；保留分支只有 `removed` 没有原因 | 统一在返回前写审计：成功/保留记录 `branch / removed / reason`，报错记录 `branch / removed:false / error`；载荷抽为 `branch_cleanup_audit_payload` 并补 3 种结果单测；实机未合并分支验证记录 `{"branch":"ipx/audit","reason":"branch ipx/audit is not merged into main","removed":false}`，见 `126-branch-cleanup-audit-retained.png`；`cargo test --lib` 175 用例通过 |

环境说明：本机数据库对象由超级用户创建，Flyway 以 `ipx_app` 运行时还会遇到 `must be owner of table`；该问题属于本地环境初始化方式，不是迁移脚本缺陷，本轮用一次性超级用户迁移容器完成 `V145–V147`，随后恢复正常服务账号。


### 8.5 代码审查结果

对 `5578d51..58956e2`（UX-32 相关提交）执行了双验证代码审查，报告 `review-ce0e8699-4591-485d-a60c-3864829fd203`，共 4 个问题：

| 严重度 | 问题 | 位置 |
| --- | --- | --- |
| major | 清理含技能记录的租户时，`deletion_order` 先删 `skill_versions` 被 append-only 触发器阻止（即 BUG-05，已修复） | `scripts/test_tenant.py` |
| major | `git branch -d` 的“已合并”基准是当前 HEAD，而非默认/集成分支（已在 BUG-03 复核中修复） | `desktop/src-tauri/src/workspace/git_local.rs` |
| minor | 分支清理的来源校验/占用拒绝路径不写审计记录（已修复） | `desktop/src-tauri/src/workspace/git_local.rs` |
| minor | 锚点自身移动时 Popover 不会重新定位（已修复） | `desktop/src/app/ui/Popover.tsx` |

上述 4 项审查 finding 均已修复：租户清理顺序、分支清理合并基准、分支清理拒绝路径审计、Popover 锚点移动。

## 9. 建议的下一步

1. 人工确认视觉质量与交互手感（含审批中心真实待审批卡片状态）。
2. 由你使用 Pegasus 在独立测试仓库完成一次真实开发任务，确认界面是否好用。
3. 按需清理测试租户 `ux32-auth-test-309a9022`、`/tmp/ipx-ux32-acceptance` 与本地运行时。
4. 确认后再决定是否合并 Draft PR #1。

2026-12-07 决策：测试租户保留供人工复核；Draft PR #1 已合并到 `main`（merge commit `f5a1e54`），合并前补齐了 OpenAPI 契约生成产物。
