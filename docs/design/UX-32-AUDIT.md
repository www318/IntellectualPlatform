# UX-32 Phase 0 — 验收基础设施审计

- 分支：`codex/e2e-04b-desktop-orchestration`
- 基线：`5578d51`（UX-31 测试租户工具）
- 审计方式：只读检查仓库与本地运行中的开发栈，不修改业务代码、不创建租户、不执行清理
- 结论：Layer 1 已可用；Layer 2（Browser E2E）缺失；Layer 3（Native Tauri E2E）已有驱动骨架，但只覆盖浏览器子系统，不构成产品级验收

## 1. 现有能力清单

| 领域 | 现有资产 | 实际状态 | UX-32 复用建议 |
| --- | --- | --- | --- |
| 测试租户生命周期 | [`scripts/test_tenant.py`](../../scripts/test_tenant.py)（1117 行） | `create/seed/run/cleanup/verify/list` 可用；两次完整生命周期通过 | 直接复用，按 Phase 1 加固 |
| 后端业务闭环 | `test_tenant.py` 的 `run` | 5 项检查：身份、知识库、文档索引、检索引用、跨存储传播 | 保留，作为 Browser E2E 的前置数据准备 |
| UI 命令接入 | `run --ui-command` | 已预留，使用 `shell=True` 执行，超时 900s | 保留接口，改造凭证传递方式 |
| Vitest | `desktop/src` 下 59 个 `*.test.ts(x)`（上一次完整运行 60 文件 / 408 用例） | 通过；覆盖组件、路由、状态与交互 | 作为快速回归，不替代 E2E |
| Tauri E2E | [`desktop/e2e/wdio.conf.ts`](../../desktop/e2e/wdio.conf.ts)、`tauri.e2e.json`、12 个 spec | WebdriverIO + `tauri-driver` + WKWebView；覆盖 browser / browser-task / security 子系统 | 复用驱动与 `IPX_E2E=1` 调试桥，新增产品页验收 spec |
| 桌面启动 | `desktop/package.json`：`dev`、`build`、`tauri`；`tauri.conf.json` 固定 1440×900 | 可用；debug 二进制路径 `desktop/src-tauri/target/debug/ipx-desktop` | 复用 |
| 设备注册 | [`services/api/routers/devices.py`](../../services/api/routers/devices.py)：`POST /api/devices` → pending → `approve` | 可用；设备页 `DevicesPage.tsx` 已消费 | 复用；Phase 4 需补脚本化注册/批准 |
| 模型配置 | `GET/POST /api/model-providers`、`GET/POST /api/model-profiles` | 可用；`.env.example` 默认 `IPX_CHAT_*` 为空 | 复用；Phase 4 前必须显式配置真实模型 |
| Harness 配置 | `GET/POST /api/harnesses`、`PATCH /api/harnesses/{id}`、`GET .../health` | 可用；Harness 与模型解耦 | 复用；纳入 Phase 4 前置检查 |
| 凭证管理 | `.env` + `.env.example`、`scripts/bootstrap_secrets.sh`、`ui_snapshot.mjs` 环境变量 | 开发环境明文 `.env`；未发现统一脱敏层 | 复用变量约定；Phase 1 增加脱敏与权限约束 |
| 截图生成 | [`scripts/ui_snapshot.mjs`](../../scripts/ui_snapshot.mjs)（`playwright-core` + 本机 Chrome） | 可运行，但桌面登录选择器已过期 | 复用浏览器与截图能力，重写桌面登录与路由 |
| 既有验收报告 | `docs/design/UX-26~30-ACCEPTANCE.md`、`docs/engineering/e2e-04b-gui-acceptance.md`、`docs/desktop/browser-acceptance-report.md` | 有真实运行 ID、模型用量、截图与清理证据 | 作为回归基线，不重复已有结论 |

## 2. 当前可用的验收环境

| 组件 | 地址/名称 | 审计结果 |
| --- | --- | --- |
| API | `http://127.0.0.1:18000` | `/api/health` 返回 `{"service":"ipx-api","version":"0.1.0"}` |
| Vite | `http://localhost:1420` | HTTP 200 |
| Postgres | 容器 `ipx-postgres-1`，宿主 `55432`，库 `ipx` | 可用 |
| Qdrant | `http://127.0.0.1:6333` | 可用（按维度分片集合） |
| Elasticsearch | `http://127.0.0.1:9200`，索引 `ipx_chunks` | 可用 |
| RustFS/S3 | `http://127.0.0.1:9000`，桶 `ipx-documents` | 可用 |
| Redis | `redis://127.0.0.1:6379/0` | 可用 |
| 浏览器 | 本机 Google Chrome + 仓库根 `playwright-core` | 可用，无需下载浏览器 |

## 3. 关键缺口

### 3.1 缺少产品级 Browser E2E（阻塞 Phase 2）

- 仓库现有 `desktop/e2e/specs/**` 是 **Tauri 内嵌浏览器子系统** 的测试，不是登录、Shell、Conversation、Projects、Command Center、Change Review、Knowledge、Memory、Skills、Settings 这些产品页面的验收。
- 没有 Playwright 配置或产品页面 spec；只有 `scripts/ui_snapshot.mjs` 做截图巡检，不产生 PASS/FAIL 断言。
- 结论：Phase 2 需要新增独立浏览器验收脚本，明确声明“不是原生 Tauri 验收”。

### 3.2 截图脚本的桌面登录选择器已过期（中）

[`scripts/ui_snapshot.mjs`](../../scripts/ui_snapshot.mjs) 依赖：

- `#login-screen:not([hidden])`、`#login-slug`、`#login-email`、`#login-password`、`#login-submit`、`#login-error`

而当前 [`LoginPage.tsx`](../../desktop/src/app/pages/LoginPage.tsx) 只渲染 `.login-screen`、`.login-card`、三个 `<label className="field">` 和提交按钮，没有上述 id。该脚本的桌面登录分支会判定为“登录失败”或直接跳过。

同时脚本仍使用旧路由 `#/workspace/...`、`#/professional/...`；当前应用主路由是 `#/app/<slug>`（旧地址仍可解析，但截图命名与覆盖已偏离当前导航）。

### 3.3 `test_tenant.py` 的安全与一致性缺口（阻塞 Phase 1）

| # | 缺口 | 证据 | 影响 |
| --- | --- | --- | --- |
| 1 | 注册表无并发锁 | `load_registry` → 修改 → `save_registry` 之间没有 `flock` | 并发 `create/seed/cleanup` 可能互相覆盖 |
| 2 | 清理状态与真不一致 | `cmd_cleanup` 先写 `status="cleaned"`，之后才发现残留并返回 1 | 残留时注册表错误标记为已清理 |
| 3 | ES 清理吞异常 | `es_delete` 捕获所有异常后仅打印 warning | 清理失败仍可能继续并标记成功 |
| 4 | 无删除重试 | S3/Qdrant/ES/Redis 删除只调用一次 | 瞬时网络错误会导致半清理 |
| 5 | 未等待异步任务 | `seed` 等待索引，但 `cleanup` 前不检查是否仍有 pending/processing 文档 | Worker 可能在删除后重新写回数据 |
| 6 | 环境身份校验弱 | `ensure_local` 只检查 URL 主机名与 Postgres 容器 | 端口转发到远端时无法识别；未校验 API 服务身份与 `IPX_ENV` |
| 7 | 凭证传递方式 | `--ui-command` 通过 shell 字符串执行；注册表明文保存密码 | 密码可能进入日志/命令行；注册表权限未收紧 |
| 8 | 注册表文件权限 | 未见 `chmod`；`data/` 仅被 gitignore | 同机其他用户可能读取测试密码 |

已确认 **没有** 扩大删除范围：现有删除目标限定为注册表中 `kind=ux31-test` 且邮箱 `@example.test` 的租户。

### 3.4 Native Tauri 产品验收缺口（Phase 3）

- 现有 `wdio.conf.ts` 只驱动 debug 二进制，spec 面向浏览器面板与安全边界，没有产品 Shell、窗口缩放、目录选择、Monaco、终端、Git Worktree、设备 Runtime 的验收。
- macOS 上 `tauri-driver` 依赖 `safaridriver`；部分系统能力（目录选择器、原生菜单、窗口管理）无法稳定自动化，需要人工验收步骤与截图证据。
- `tauri.e2e.json` 只在 E2E 构建打开 `withGlobalTauri`，生产构建不受影响，这是正确的复用点。

### 3.5 真实模型与学习闭环的前置条件（Phase 4/5）

- `.env.example` 中 `IPX_CHAT_BASE_URL`、`IPX_CHAT_API_KEY`、`IPX_CHAT_MODEL` 默认为空；`IPX_SKILLS_ENABLED=false`、`IPX_LEARNING_ENABLED=false`。
- E2E-04b 已提供一次真实多 Agent 运行证据（`deepseek-flash`、17,524 tokens、两个 Worktree），可在 Phase 4 复用其脚本与运行结构，但仍需本轮独立运行 ID。
- 经验学习的两轮闭环已有 `docs/engineering/e2e-06-09-two-round-acceptance.md`，Phase 5 应复用其判定口径，区分“经验曝光 / 技能调用 / 任务结果”。

### 3.6 视觉验收与清理缺口（Phase 6/7）

- 已有截图覆盖多为 1440/1280/1024，但缺少本轮统一的明暗主题 × 尺寸 × 状态矩阵。
- `test_tenant.py` 只清理 DB/S3/Qdrant/ES/Redis；不处理本地测试 Git 仓库、Worktree、设备绑定、测试凭证文件。
- Phase 7 需要先“等待异步任务结束”，再执行 `preview → confirm → cleanup → verify`；当前缺少等待步骤。

## 4. Phase 1 加固清单（按实际缺口）

1. **注册表原子写与并发**：`flock` 包住完整生命周期命令；临时文件 + `fsync` + `os.replace`；文件权限 `0600`。
2. **清理状态一致性**：新增 `cleanup_failed`；只有 `verify` 全零后才写 `cleaned`；残留时保留证据。
3. **删除重试**：对 S3/Qdrant/ES/Redis 删除做有限重试；ES 不再吞异常。
4. **清理前静默**：seed 的知识库文档进入终态（`indexed`/`failed`）后才允许删除；超时则失败并保留现场。
5. **环境身份**：校验 `/api/health.service == ipx-api`；若本地存在 API 容器，读取 `IPX_ENV` 并拒绝 production；Postgres 库名校验。
6. **凭证脱敏**：错误输出统一脱敏；`--ui-command` 通过环境变量传递租户/邮箱/密码/令牌，不拼接进命令行；注册表权限收紧。
7. **删除范围不变**：仍只接受注册表内 `ux31-test` + `@example.test`，不扩大到真实租户。
8. **幂等**：`cleanup` 与 `verify` 可重复执行；已 `cleaned` 的租户只做验证。

## 5. Phase 2 方案（Browser E2E）

- 新增独立脚本，使用仓库根 `playwright-core` + 本机 Chrome，不下载浏览器。
- 由 `test_tenant.py run --ui-command` 调用，凭证通过 `IPX_TEST_*` 环境变量注入。
- 覆盖：登录、Desktop Shell、Agent Conversation、Projects/Tasks、Command Center、Change Review、Knowledge、Memory、Skills、Settings。
- 断言：页面 h1/关键空状态存在、无“页面不存在”、无致命错误覆盖层、浏览器控制台无 error；截图落到 `docs/design/ux-32/browser/`。
- 明确标注为 Browser E2E，结果不能替代 Phase 3 的 Native Tauri 验收。

## 6. Phase 3–7 就绪度

| 阶段 | 就绪度 | 主要缺口 |
| --- | --- | --- |
| Phase 3 Native Tauri | 部分 | 需产品页 spec + macOS 人工验收清单 |
| Phase 4 真实多 Agent | 部分 | 需真实模型/Harness 配置、独立测试 Git 仓库、预算限制 |
| Phase 5 学习闭环 | 部分 | 需开启技能/学习开关并复用两轮验收口径 |
| Phase 6 视觉验收 | 部分 | 需统一截图矩阵与人工确认 |
| Phase 7 清理 | 部分 | 需等待异步任务 + 本地仓库/Worktree/设备/凭证清理 |

## 7. 本轮状态

| 项目 | 状态 | 证据 |
| --- | --- | --- |
| Phase 0 审计 | 完成（只读） | 本文档 |
| Phase 1 加固 | 完成 | `scripts/test_tenant.py`：文件锁、原子写、0600、删除重试、ES 不再吞异常、清理前等待、`cleanup_failed`、环境身份校验、凭证脱敏 |
| Phase 2 Browser E2E | 完成，12 PASS / 0 FAIL / 1 BLOCKED | `desktop/e2e/browser/product-acceptance.mjs`；`docs/design/ux-32/browser/results.json` |
| Phase 3 Native Tauri | PARTIAL | WebDriver 不可用（macOS 上 `tauri-driver` 不支持，`safaridriver` 无法附加 WKWebView）；改用 System Events + cliclick + 区域截图；目录选择器、Worktree 打开/创建/移除、身份识别、账号菜单、900×600、明暗主题、原生登录/退出/重启恢复已 PASS；仅剩人工视觉确认，详见 `UX-32-ACCEPTANCE.md` 第 4 节 |
| Phase 4 核心 | PASS | Team Run `305a9e0c…` 与独立仓库两轮交付：Apply → Commit → CI → Merge 全部 PASS；Change Review 两轮均完成（1 LOW 被驳回 / 0 Finding） |
| Phase 5 | PASS | 5 条经验批准并注入第二轮 Context Snapshot；交付技能候选 0.50 → 0.85 → 发布 → 下一次 Run 能力快照曝光 |
| Phase 6 | PARTIAL | 浏览器 3 尺寸 × 明暗 × 6 页面 36 张无横向溢出；原生补 1024×800 / 1280×800；状态矩阵与人工视觉确认待补 |
| Phase 7 清理 | 有意保留 | 测试租户 `ux32-auth-test-309a9022`、独立仓库与设备运行时保留供人工复核；凭证未提交 |
| UX-32-ACCEPTANCE.md | 已生成 | 记录 PASS / FAIL / BLOCKED / NOT_RUN |

### 7.1 Phase 3/4 运行期复核与修复

初版验收误把一条遗留错误 Toast 当作“打开 Worktree 触发分支恢复”。复核后确认三个真实缺陷并已修复：

| # | 缺陷 | 根因 | 修复与验证 |
| --- | --- | --- | --- |
| 1 | 变更审查读取陈旧工作区 | 两套界面分别读写 `ipx.workspace.root` 与 `ipx.desktop.workspace.root` | [`useWorkspaceFiles.ts`](../../desktop/src/app/hooks/useWorkspaceFiles.ts) 同步维护两个键；单测 + SQLite + UI 取证 |
| 2 | 切换已被占用的分支报原始 git fatal | `git_checkout` 无 Worktree 占用预检 | [`git_status.rs`](../../desktop/src-tauri/src/workspace/git_status.rs) 预检并在预览中返回 `worktree`；Rust/前端单测覆盖 |
| 3 | 创建审查 Digest 返回 500 | 工作区签名以 NUL 分隔，Postgres text 拒绝 `0x00` | Rust 与 TS `git_files_signature` 改用 `U+001F`，各补回归测试；真实 UI 创建成功 |

其余新发现问题（Finding 置信度 `0.00`、`EVIDENCE_INVALID`、审查成本 `$0`）已记录在 `UX-32-ACCEPTANCE.md` 第 5.1 节，未在本轮修改业务代码。

### 7.4 阻断性迁移缺陷（本轮发现并修复）

`V147__skill_version_evaluation.sql` 在 `V146__skill_version_contract.sql` 创建 append-only 触发器后直接 `UPDATE skill_versions`，导致任何升级或全新安装都在 V147 失败，API 无法启动、学习与技能功能不可用。修复方式：在父链回填前后临时 `DISABLE / ENABLE TRIGGER skill_versions_append_only_trigger`。已在本机真实数据库应用至 `V147 success`，并据此完成 Phase 5 验收。

本机数据库对象由超级用户创建，Flyway 以 `ipx_app` 运行还会报 `must be owner of table`；这是本地环境初始化问题，本轮用一次性超级用户迁移容器完成 `V145–V147`，之后恢复正常服务账号。

### 7.5 交付与学习证据索引

- 独立仓库：`/tmp/ipx-ux32-acceptance/repo`，`main` 最终 `b715a85`，`pytest` 5 passed。
- 两轮 Team Run：`3b0b5d6f…`（2/2）、`d7ca368f…`（1/1）；审查会话：`c0f6e403…`、`abd3fc11…`。
- 技能：候选 `e799ba15…`（0.50 → 0.85）→ 发布 `35924763…` → 第三轮 Run `4cb65dd8…` 能力快照曝光。
- 视觉：`docs/design/ux-32/visual/matrix.json` 与 36 张截图；`visual/states/` 另有空/加载/错误与审批中心空状态。

### 7.6 收尾代码审查发现（已全部修复）

对 `5578d51..58956e2` 的审查报告 `review-ce0e8699-4591-485d-a60c-3864829fd203` 保留 4 个问题：

1. **major**：`scripts/test_tenant.py` 的 `deletion_order` 先删 `skill_versions`，被 V146 append-only 触发器阻止，带技能的租户清理失败（已修复，见下方 BUG-05 补充）。
2. **major**：`git_branch_cleanup` 的 `git branch -d` 以当前 HEAD 判断“已合并”，主工作区切换分支后可能删除未合并进默认分支的 IPX 分支（已在 BUG-03 复核中修复，见下方补充）。
3. **minor**：分支清理的来源校验/占用拒绝路径不写审计记录（已修复，见下方补充）。
4. **minor**：Popover 未监听锚点自身移动，布局变化时可能停留在旧坐标（已修复，见下方补充）。

以上 4 项均已修复，详见下方各条补充。

补充：复核 BUG-01 时发现浮层收敛使用 `maxHeight` 而非面板实际高度，导致 900×600 下短菜单被顶到视口顶部（68px 而非 396px）。已在 `computePopoverPosition` 修复并新增回归测试。

补充：审查报告中的“锚点移动不重算”已修复。浮层打开期间用 `requestAnimationFrame` 逐帧比较锚点矩形，位置变化时重算坐标（不依赖 resize/scroll 事件），并复用 `samePosition` 避免多余渲染；新增“锚点被布局移动后重新定位”单测。Vitest 424 用例、typecheck、build 通过。

补充：复核 BUG-05（租户清理顺序）确认 V146 触发器只允许 `skill_versions` 随 `skill_definitions` 级联删除，而 `deletion_order` 的“子表先删”逻辑会把版本表放在父定义之前。已调整 `deletion_order`：父表 `skill_definitions` 排在 `skill_versions` 之前，靠 `ON DELETE CASCADE` 删除版本，不再显式 DELETE 版本行。验证：真实 schema（191 张租户表）中定义为 #185、版本为 #186；新建独立测试租户并写入 2 条定义/版本后执行 `cleanup --confirm`，成功且 `cleanup verified: no residue`（修复前会因触发器报错标记 `cleanup_failed`）。

补充：分支清理的拒绝路径审计已补全。`workspace_git_branch_cleanup` 先保留执行结果，再统一写审计：成功或保留记录 `branch / removed / reason`，来源不可验证、被占用等报错记录 `branch / removed:false / error`，因此拒绝删除也会留痕。载荷构造抽为 `branch_cleanup_audit_payload` 并新增单测；`cargo test --lib` 175 用例通过。实机验证（独立仓库、未合并分支）：Toast 显示“未删除：branch ipx/audit is not merged into main”，`workspace-audit.jsonl` 新增 `{"action":"workspace.git_branch_cleanup","detail":{"branch":"ipx/audit","reason":"branch ipx/audit is not merged into main","removed":false}}`，见 `ux-32/native/126-branch-cleanup-audit-retained.png`。

补充：复核 BUG-03（工作树移除后分支残留）确认根因是清理逻辑用 `git branch -d`，以主工作区当前 HEAD 作为“已合并”基准。主工作区停在功能分支时，已合并进 main 的 IPX 分支会被拒绝删除而残留；反之只合并进当前功能分支的分支会被误删。已改为解析集成分支（`origin/HEAD`、本地/远端 main、master），逐个用 `merge-base --is-ancestor` 判断，确认后再 `git branch -D`；集成分支无法确定或未合并时保留。新增 2 条 Rust 回归测试（HEAD 不在 main、只合并进功能分支、集成分支未知），`cargo test --lib` 174 用例通过。

补充：复核 BUG-02（主工作树识别错误）确认数据层无缺陷——`is_main` 取 `git worktree list --porcelain` 首项，`is_current` 仅比较规范化路径，detached/managed/locked 各自独立。实际问题是 UI 把角色标签与分支名放在同一个省略号 `span` 中，长分支名会把“主工作树”一起截掉。已拆分 `.ws-worktree-roles`（不收缩、前置）与 `.ws-worktree-branch`（独立省略），行 tooltip 携带分支与路径，并新增 `WorktreesBody` 渲染测试；原生 1440×900 与 900×600 截图见 `ux-32/native/122/123-bug02-*.png`。

### 7.2 Phase 2 实际结果

完整生命周期使用租户 `ux31-test-20261206220836-228e75-9d94c1ff`：

- API 业务闭环：6/6 PASS（身份、知识库、文档索引、检索引用、跨存储传播、UI suite）。
- Browser E2E：12 PASS / 0 FAIL / 1 BLOCKED（截图 10 张，控制台 0 error）。
- 唯一 BLOCKED：Agent Conversation。浏览器中 Workspace 显示“工作空间需要桌面端窗口”，对话面板只在 Tauri 原生窗口渲染；脚本未把它计为 PASS，也未用其他页面冒充。
- 清理：preview 显示 143 行数据库记录、1 个 S3 对象、1 条 Qdrant 向量、1 条 ES 文档、2 个 Redis 键；`--confirm` 后全部归零，注册表状态 `cleaned`。

### 7.3 UX-32-FIX 缺陷修复

| 缺陷 | 根因 | 修复 | 验证 |
| --- | --- | --- | --- |
| 账号菜单在 900×600 被裁切 | `.profile-pop` 以侧栏右边缘定位，宽度大于侧栏时向左溢出；无翻转与高度约束 | [`Popover.tsx`](../../desktop/src/app/ui/Popover.tsx) 增加 `computePopoverPosition`（翻转、视口收敛、最大高度、ResizeObserver、锚点矩形逐帧跟踪）；账号菜单改用统一 Popover | 900×600 明/暗、1024×800 重定位截图；4 组定位单测 |
| 当前工作树被误标为主工作树 | UI 用 `worktree.path === root` 推断主工作树 | [`git_local.rs`](../../desktop/src-tauri/src/workspace/git_local.rs) 按 `git worktree list --porcelain` 首项标记 `is_main`，按规范化路径标记 `is_current`，并区分 `detached` | 主仓库/ linked / detached 三类实机截图；Rust 单测覆盖 |
| 移除工作树后自动分支残留 | 移除只执行 `git worktree remove`；README 承诺与实现不一致 | 创建时写入 `branch.<name>.ipxManaged`；新增 `workspace_git_branch_cleanup`，仅对可验证归属、未被占用且已合并进集成分支（`origin/HEAD`、main、master）的分支删除，未合并返回原因并保留；成功与拒绝路径均写审计 | 独立仓库：已合并分支删除成功；未合并分支保留；用户分支拒绝；补充“HEAD 不在 main”回归测试 |

回归：Typecheck 通过；Vitest 61 文件 / 419 用例；`cargo test --lib` 172 用例；`npm run build` 通过。未使用主开发仓库做破坏性测试，独立测试仓库已清理。
