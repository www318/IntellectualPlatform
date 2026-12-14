# Pegasus 优化方案验收记录（P0 调用控制 + 桌面可靠性 + P1 机制子集/交付样例 + 交付尝试记录 + R01 项目关联样例）

日期：2026-12-15

方案：[Pegasus 优化方案](./pegasus-optimization-plan.md)

构建：Pegasus `0.1.0`，macOS `26.6.2 (25G83)` arm64，源码含本记录同批改动

责任人：lead（本轮 P0 实现与验证）

本记录只覆盖实际执行并有证据的条目。P0（M01–M04、U01–U03）与 B03 冲突回滚机制已通过；B01/B02 先做了真实 BrowserTask/WKWebView 执行层子集（§7），第 5 轮又用 `delivery.mjs` 在干净临时项目目录完成写源码→启动项目脚本→真实 BrowserTask→注入缺陷→最小源码修复→重启后全量重跑，并把三次尝试写入正式记录（§11）。因此 B01/B02 本次升级为 **通过（样例级）**：由验收脚本充当编排器，不是产品内置的自动修复/交付功能。P2 R01 在原重启恢复机制子集（§8）之上追加了项目归属 run、3 次交付/构建摘要与真实应用重启的一致性验证（§12），也达到 **通过（样例级）**；它仍由验收脚本组合前后端证据，不是产品内置编排。第 4 轮新增的交付尝试记录见 §10（schema V155）。

## 1. 环境与数据

- 后端：本地 Compose core，edge `127.0.0.1:18000`，桌面默认 `18080` 经本机转发；P0 验收时 schema `V154`，第 4 轮新增交付尝试记录后为 `V155`。
- 桌面：Vite dev（`http://localhost:1420`）驱动真实 React 页面，Tauri 命令在浏览器测试中以明确标注的 mock 注入；release 原生窗口早前验证过登录、聊天、打开本地工作区（见 `docs/progress.md` 的 2026-12-14 段）。本文的 U02 为浏览器级真实 Monaco 验证，原生 macOS 菜单入口未单独复验。
- 隔离租户：`ux31-test-20261214214548-85e512-3b0fc43f`（tenant `9e8a68ad-49a2-48dc-8196-26da2094cc44`）。
- 本地模拟供应商 `/tmp/ipx-mock-llm.py`（`127.0.0.1:18765`，`/stats` 计数，`/mode` 可置 `break`、`limited`）：
  provider `3f090e6d-d4cc-42ba-afb0-b479efeab1d8`，profile `18770de4-f44c-48fe-b330-7e19161fa998`
  （`p0a-mock-chat` / model `mock-chat`）。测试结束已把 profile 重新启用。
- 自动化脚本：`/tmp/desktop-p0a-ui.mjs`、`/tmp/desktop-p0a-m03.mjs`、`/tmp/desktop-p0a-m04.mjs`、
  `/tmp/desktop-u01.mjs`、`/tmp/desktop-u02.mjs`、`/tmp/desktop-u03.mjs`；日志同名 `.log` 在 `/tmp`。
  可复核的截图在 `build/desktop/qa/`（构建产物目录被 `.gitignore` 忽略，保留在本机工作区）。

## 2. 验收结果（每项状态仅用 通过 / 失败 / 阻塞 / 未执行）

| 编号 | 状态 | 测试数据与操作 | 实际结果 | 证据位置 / 责任人 |
| --- | --- | --- | --- | --- |
| M01 | 通过 | 隔离租户；“你好”走 Auto；`call_limits.max_requests=1`、允许 `answer/planner/memory/tool`、`allow_fallback=false`、`memory_extraction=true`、`IPX_AGENT_MEMORY_AUTO_EXTRACT=true`，用计数 MockTransport。另在桌面 UI 选 `mock-chat`、预算 1 次、开记忆提取发送。 | HTTP 外发恰 1 次；`model_call_requests` 为 answer=completed、memory=denied/quota_exhausted；授权 used/max=1/1、status=exhausted；run 起始事件带 `model_authorization_id` 与 `model_call_limit=1`。UI 摘要显示“模型调用 1 / 1 次 已用尽 记忆提取已跳过：模型调用额度已用尽”；`/stats` count=1（仅 answer stream）；用量按用途两行（回答 19 tokens、$0.0000；记忆提取 0 tokens、费用未知）。 | `tests/test_model_call_control.py::test_m01_greeting_with_one_call_budget_skips_background_memory`；`build/desktop/qa/p0a-m01-ui.png`、`p0a-m01-budget.png`；`/tmp/desktop-p0a-ui.log`；lead |
| M02 | 通过 | 同一授权 `max_requests=1`，两并发线程各构造 `OpenAIChatClient` 并 `complete`，在网关前用同一 Barrier 同时起跑；MockTransport 计数外发。另有 12 线程 / `max_requests=3` 的扩展一致性用例。 | gateway handler 仅进入 1 次；两路结果恰为 `ok` 与 `quota_exhausted`（消息含“用完”）；`model_call_requests` 只有 completed 1 行 + denied quota_exhausted 1 行；used=1/1。12 线程用例为 3 claimed / 9 denied、used=3/3。 | `tests/test_model_call_control.py::test_m02_two_concurrent_callers_share_the_last_slot_with_one_outbound_request`、`test_concurrent_claims_never_overspend_the_last_slot`；lead |
| M03 | 通过 | UI 中选定 `mock-chat`；管理员把该 profile `enabled=false`，等模型目录刷新后发送；后端再直接用显式 `model_profile_id` 调模型。 | UI 选择项变为“模型已停用”，横幅：“所选模型已停用。请打开模型菜单改选，或手动切回 Auto。”并带“使用 Auto”动作；发送被服务端 400 拒绝，遗留错误“该模型已停用，无法用于本次对话”；`/stats` count=0（未外发、未转备用）。后端用例断言备用 provider 调用数为 0。 | `build/desktop/qa/p0a-m03-blocked.png`；`/tmp/desktop-p0a-m03.log`；`tests/test_model_call_control.py::test_m03_disabled_explicit_model_is_refused_without_any_fallback_call`；lead |
| M04 | 通过 | 限流：MockTransport 先 429 后 200；超时：`httpx.ReadTimeout`；断流：UI 选 `mock-chat`、mock `/mode break` 后发送，刷新并重新打开该历史对话。 | 限流重试每次 attempt 独立占额度（2 次均记录，最多 2 时阻止第 3 次）；超时记 `unknown`、不自动重试、不退额度；断流原先会被当成 completed，修复后因缺少 `[DONE]`/`finish_reason` 抛 “model gateway stream ended before completion”，run failed，刷新后历史仍显示失败与同一错误；`/stats` 仍为 count=1，无自动重发。 | `tests/test_model_call_control.py::test_m04_stream_disconnect_is_recorded_once_and_never_retried`、`test_stream_that_ends_without_done_or_finish_reason_is_failed_not_completed`、`test_rate_limit_retry_consumes_the_shared_authorization_and_records_each_attempt`、`test_timeout_is_unknown_and_not_retried_or_refunded`；`build/desktop/qa/p0a-m04-break.png`、`p0a-m04-refreshed.png`；`/tmp/desktop-p0a-m04.log`；lead |
| U01 | 通过 | 900×600 窗口，light/dark 两主题：Skills 页与任务中心；点击所有筛选、键盘 ArrowRight 切换筛选。 | Skills 21 个按钮均在窗口内（无 overflow），`scrollWidth=900`；筛选状态与行数 correct（2/2/0/0），键盘选中正确。任务 6 个 tab 全在视口内（最右 right=595），无溢出；全部 14 条聚合正确：运行中 1、已完成 10、失败 2、排队中 0、待审批 0；各筛选行状态正确、空态正确、无 console/page error。 | `build/desktop/qa/u01-skills-light.png`、`u01-skills-dark.png`、`u01-tasks-light.png`、`u01-tasks-dark.png`；`/tmp/desktop-u01.log`；lead |
| U02 | 通过（范围：快捷键 + 工具栏；未串行验证原生 macOS 菜单入口） | 临时工作区文件字节 `第一行中文\n\n第三行 abc\n`；在真实 Monaco 中：⌘A 全选 → 剪贴板文本一致 → ⌘V 替换 → ⌘S 保存 → ⌘Z 撤销 → ⌘S → ⇧⌘Z 重做 → ⌘S；再用工具栏“全选/撤销/重做”重复替换并每步校验磁盘。另打开 ⌘P 文件搜索框，⌘A 只选中搜索词，编辑/撤销搜索框，⌘S 后磁盘不变。 | 所有磁盘断言逐字节符合预期（中文、空行、末尾换行保留）；撤销恢复原始内容、重做恢复替换内容；搜索框作用域正确、撤销搜索不触碰文件；`ERRORS 0`。 | `build/desktop/qa/u02-editor-after.png`；`/tmp/desktop-u02.log`；`desktop/src/app/pages/workspace/chat/...` 对应 editor 既有测试与 `npm run test`；lead |
| U03 | 通过 | 浏览器级 route 注入 SSE：`run` → `planner` → `delta` → `done completed`，随后迟到 `planner(step_id=p-late)` 与 `step_started(s-late)`。 | 完成后 1.5s 页面仍显示“已完成回答”和“已完成”，文本中不出现“正在规划”，终态不被覆盖；`ERRORS 0`。相关单测覆盖“完成后迟到事件不能改回 streaming”。 | `build/desktop/qa/u03-late-planner.png`；`/tmp/desktop-u03.log`；`desktop/src/app/pages/workspace/chat/ProcessTimeline.test.tsx`；lead |
| B01 | 通过（样例级：验收脚本编排；非产品内置自动修复） | `delivery.mjs` 在干净临时目录生成 `package.json`/`server.mjs`/`public/index.html`；启动 `node server.mjs` 并解析实际随机端口；在真实 Tauri debug + WKWebView 的 BrowserTask 中执行 14 步（读页、断言、加加、减、重置）。 | `delivery-b01` 任务 `bt_1797267381032_29` completed 14/14；页面按 0→1→2→1→0，重新加载仍为 0；正式记录 attempt 1 id `3fc159cd-…` passed，构建 `counter-delivery.b01` sha256 `84c1f189…39895`。 | `build/desktop/qa/p1/delivery-sample/`（`delivery-report.json` 18/18、`delivery-b01.json`、`delivery-attempts.json`、`ipx-delivery-sample.log`）；§11；lead |
| B02 | 通过（样例级：验收脚本编排；修复是脚本对同一源码的最小补丁，非自动诊断 Agent） | 从 B01 的同一项目把减号处理器 `if (false) return;` 改为 `if (true) return;`，重启项目；首轮 BrowserTask 准确失败后，对同一 `public/index.html` 做最小补丁改回，重启并全量重跑同一 14 步计划。 | 首轮 `bt_1797267383927_54` failed（第 11 步 verify 连续 3 次失败：“结果验证失败：页面内容不包含「计数：1」”，`连续失败达到 3 次，任务中止`，页面停在计数：2）；修复后 `bt_1797267385963_72` completed 14/14，页面 0。正式记录 attempt 2 `f986cffc…` failed、attempt 3 `0b6ea886…` passed 且 parent 指向 attempt 2；构建 `counter-delivery.b02-defect` → `counter-delivery.b02-fixed`。 | `build/desktop/qa/p1/delivery-sample/delivery-b02-attempt-1.json`、`delivery-b02-attempt-2.json`、`delivery-b02-minimal-patch.json`、`delivery-attempts.json`；§11；lead |
| B03 | 通过（机制级：冲突检出 + 三方差异 + 本机撤销接线；未在 B02 自动修复进程内复验） | 本地 `write_file`/`delete_file` 写入（sidecar 记录 after_sha256），手工改写/重建当前文件后调用 `revert_file_checked`；浏览器级以 `revert_local_file` 返回 conflict 的 Tauri mock 驱动 `RunDetailPage` 的“撤销”与“全部撤销”。 | Rust：冲突时返回 `status=conflict`（含 before/agent/current 三版），不写盘、人工内容保留，`revert_file` 报 Conflict，错误目标 InvalidArgument 拒绝；成功匹配才回滚。UI：点击撤销/全部撤销弹出“回滚已暂停”，列出“① 原始→② Agent 后 / ②→③ 当前（手工）”，不 POST 决策、仍保留待决与撤销按钮；全流程 revert 调用 2 次、POST 0 次。 | `desktop/runtime/src/tools.rs` 3 个新测试；`desktop/src/file-history.ts`；`desktop/src/app/pages/RunDetailPage.tsx`；`build/desktop/qa/b03-conflict.png`；`/tmp/desktop-b03-ui.log`；lead |
| R01 | 通过（样例级：验收脚本组合真实应用重启 + 项目/交付 API 对照；非产品内置恢复编排） | 项目归属 run `78b5deb9-3901-4a92-a128-a7d5c9e1b71a`（`project_id=61bdcc31-7b88-4561-aa00-6b21dcc8d5a6`，`桌面验收项目`）已有 3 次交付尝试与构建摘要；真实 debug 应用打开 `/counter?r01=before`，创建仅含 3 个 `wait` 的 BrowserTask，在第 1 步 running、attempts=1 时 SIGTERM 退出应用，再用同一 app data 冷启动，并在前后读取项目/run/交付记录及任务。 | 重启前项目关联与 3 次尝试正确；任务 `bt_1797267771198_37` 从 running、第 1 步 attempts=1 续跑到 completed 3/3、第 1 步 attempts=2；任务记录 36→37（新建 1 条），重启后仍 37 条、无复制；恢复过程新夹具请求 0；旧 B01 及样例 B02 失败/修复任务仍在；重启前后项目名/run 关联/三条 attempts 的 id、digest、build `counter-delivery.b01`/`b02-defect`/`b02-fixed` sha256 完全一致；13/13 断言通过。之后 UI 打开该 run 仍显示 3 张交付卡与失败轮明细。 | `desktop/e2e-macos/restart.mjs`、`scenarios/delivery.mjs`；`build/desktop/qa/p1/r01-project/r01-restart.json`、`ipx-r01-project.log`、`delivery-sample-records.png`；`build/desktop/qa/p1/delivery-sample-r01/`；§8、§12；lead |

补充：M01–M04 的本轮对象是隔离租户内的本地模拟供应商；真实 DeepSeek 供应商只做过此前的普通对话验证，未纳入本轮调用控制验收。P0-A 的关键安全断言（越权外发为零）由 `tests/test_model_call_control.py`
的用量、并发、重复 request_key、purpose 白名单、过期、fallback 测试共同覆盖；本轮全量回归结果见 §4。

## 3. 当前未完成的边界

- B01、B02 已按 §11 的验收脚本样例升级为“通过（样例级）”：覆盖干净源码目录、真实项目脚本随机端口、BrowserTask 验证、修改源码注入缺陷、最小补丁、重启后全量重跑以及正式交付尝试记录。**仍未内置为产品级编排**：没有自动把需求变成计划/补丁/修复的 Agent 或执行器，三次 attempt 由验收脚本调用公开 API 写入，B03 也未在同一条自动修复进程内复验（§6）。
- R01 已达到样例级（§12）：真实应用退出重开恢复在途 BrowserTask，并在重启前后读取同一项目归属 run 的 3 次交付与构建摘要（id/digest/sha 一致、无重复尝试），重启后 UI 仍显示 3 张记录卡。仍未达到产品级：项目/交付记录本就在服务端持久化，前后读取由验收脚本通过公开 API 完成；没有在重启的主应用 UI 自动恢复“当前项目及最新交付”的独立验证，构建摘要也仍由验收脚本写入（见 §9）。
- U02 的原生 macOS 编辑菜单入口没有单独执行；本轮验证的是捕获键盘事件与工具栏命令，二者均逐字节正确。
- 真实供应商路径（DeepSeek）不在本轮 M01–M04 证据里；模拟供应商通过后仍需按计划单独授权再做真实供应商复验。
- 浏览器级 UI 脚本注入 Tauri 命令 mock；原生 Tauri 的 P0 新 UI 在刷新后构建中启动并看到“本轮模型调用授权”入口，但最终 00:09 构建完成时 macOS 会话已锁屏，未再做原生窗口点击复核，最终交互证据为浏览器级。

## 4. 验证命令与结果

| 检查 | 结果 | 备注 |
| --- | --- | --- |
| 后端全量 `python -m pytest -q` | 2414 passed, 13 skipped, 1 failed, 84 errors（811.05s） | 84 errors 为 `tests/test_mcp_http_services.py` 环境问题（未构建 `./target/release/ipx-mcp-reference-rust`，按已知基线应忽略该文件）；唯一失败 `tests/test_db_pool.py::test_returned_connection_is_reused` 已在 f530338 基线 worktree 同样复现（非本轮回归，见 `docs/quality/known-test-failures.md`）。日志：`build/desktop/qa/p0/pytest-full-p0.log` / `/tmp/pytest-full-p0.log`；`no_proxy=127.0.0.1,localhost,::1` |
| 调用控制定向回归 | 30 passed（`tests/test_model_call_control.py` + `tests/test_agent_stream.py`）；本轮新增 M02 用 `-k m02` 1 passed | 另有 `test_agent_runtime.py`/chat integration/stream 19 passed |
| Desktop `npm run typecheck` | 通过 | `/tmp/desktop-final-typecheck.log` |
| Desktop `npm run test` | 64 文件 / 448 passed | `/tmp/desktop-final-vitest2.log` |
| `npm run tauri build` | 通过（`Pegasus.app` 26.84 MiB、dmg 11.11 MiB，00:09 生成） | 见 `build/desktop/qa/p0/desktop-tauri-build-final2.log` |
| `python3 scripts/export_openapi.py --check` | 通过 | P0 当时 OpenAPI 路径 414、操作 505；第 4 轮新增交付记录后增至 415/507（见下表） |
| `python3 scripts/doc_facts.py --check` | 通过（V154） | — |
| `python3 scripts/check_migration_integrity.py` | 提交后通过：146 个迁移，双目录一致，版本唯一 | 未提交前只报 V154 尚未纳入 Git，属预期 |
| B03 Rust：`cd desktop/runtime && cargo test --offline` | 通过：90 passed；另 `cd desktop/src-tauri && cargo test --offline` 194 passed | 新增 3 个冲突测试（§6） |
| B03 前端：`cd desktop && npm run typecheck` / `npm run test` | 通过；64 文件 / 448 passed | 新增/修改文件类型通过；重新跑全量 vitest |
| B03 浏览器 UI：`/tmp/desktop-b03-ui.mjs` | `B03_UI_OK true`（revert 调用 2 次、决策 POST 0 次；真实 404 资源噪声 3 条） | 日志 `/tmp/desktop-b03-ui.log`；截图 `build/desktop/qa/b03-conflict.png` |
| B01/B02 真实 macOS E2E：`cd desktop/e2e-macos && node run.mjs counter` | 15 条断言 / 15 通过，0 失败，1 条观察项；debug 构建（commit ef59cb6 + 夹具/场景改动，构建于 00:32，sha256 `c60b7d00…5e201dfb`） | 真实 Tauri debug + WKWebView + 回环控制通道；报告与日志 `build/desktop/qa/p1/`，详情 §7 |
| R01 真实重启：`IPX_E2E_EVIDENCE_DIR=<repo>/build/desktop/qa/p1 node desktop/e2e-macos/restart.mjs` | 10 条断言 / 10 通过，0 失败，3 条观察项；debug 二进制 sha256 `c60b7d00…5e201dfb`，运行 sourceCommit `761155d`（干净工作树） | 两个真实 Harness 顺序启动；证据 `build/desktop/qa/p1/r01-restart.json`、`ipx-r01-restart.log`，详情 §8 |
| 交付尝试 API：`python -m pytest -q tests/test_run_delivery_attempts.py` | 2 passed | 覆盖失败轮保留、parent 关联、重复 attempt_no 409、非法 parent/编号 422；§10 |
| 交付尝试迁移：本地 Compose `db-migrate` | V155 successfully applied；API 重建、health 200 | Flyway 日志 “Successfully applied 1 migration… now at version v155”；真实库内以 ux31 写入 2 条后回读成功 |
| 交付尝试 UI：desktop `npm run typecheck` / `npm run test` | typecheck 通过；65 文件 / 453 passed | 新增 `RunDeliveries.test.tsx` 5 例；全量 vitest 日志 `/tmp/desktop-vitest-p1-deliveries.log` |
| 交付尝试浏览器级 UI：`node /tmp/desktop-p1-deliveries-ui.mjs` | `ok true`；`2 次尝试`、失败/通过两卡、首个默认折叠、失败轮检查与未通过项可见；console/page errors 0 | 真实 API `/api/runs/7373…/deliveries` 200；截图 `build/desktop/qa/p1-delivery-records.png`；§10 |
| `python3 scripts/export_openapi.py --check` / `scripts/doc_facts.py --check` | 通过；OpenAPI 415 paths / 507 operations；文档数字与代码一致（V155） | 第 4 轮；`V155` 两处迁移与 REQUIRED_SCHEMA_VERSION 一致 |
| B01/B02 干净项目样例：`cd desktop/e2e-macos && IPX_E2E_EVIDENCE_DIR=<repo>/build/desktop/qa/p1/delivery-sample IPX_API_URL=http://127.0.0.1:18080 IPX_API_TOKEN=<token> IPX_RUN_ID=4aa4ef63-607c-4a39-b8fe-049fdeb7e328 node run.mjs delivery` | 18 条断言 / 18 通过，0 失败，1 条观察项；3 次交付尝试写入正式 API | 真实 `node server.mjs` 项目脚本、随机端口、真实 Tauri debug + WKWebView BrowserTask；证据 `build/desktop/qa/p1/delivery-sample/`；§11 |
| B01/B02 样例交付记录 UI：`node /tmp/desktop-p1-delivery-sample-ui.mjs` | `ok:true`；3 张卡（通过/未通过/通过）；默认展开最新一张，前两张点开后均可见；检查状态正确；errors 0 | 真实 API `GET /api/runs/4aa4ef63…/deliveries`；截图 `build/desktop/qa/p1/delivery-sample-records.png`；§11 |
| B01/B02 项目归属样例：`IPX_RUN_ID=78b5deb9-3901-4a92-a128-a7d5c9e1b71a IPX_E2E_EVIDENCE_DIR=<repo>/build/desktop/qa/p1/delivery-sample-r01 node run.mjs delivery` | 18 条断言 / 18 通过，0 失败，1 条观察项；3 次尝试写入 project run（attempt 1 passed、2 failed、3 passed） | 与 §11 同一脚本/同一 14 步，但 run 绑定 `桌面验收项目`；修复了证据路径跟随 `IPX_E2E_EVIDENCE_DIR`；证据 `build/desktop/qa/p1/delivery-sample-r01/`；§12 |
| R01 重启 + 项目/交付对照：`IPX_API_URL=http://127.0.0.1:18000 IPX_API_TOKEN=<token> IPX_RUN_ID=78b5deb9-… IPX_E2E_EVIDENCE_DIR=<repo>/build/desktop/qa/p1/r01-project node desktop/e2e-macos/restart.mjs` | 13 条断言 / 13 通过，0 失败，3 条观察项；task `bt_1797267771198_37` 从 running→completed 3/3；重启前后 project/run/3 attempts/id/digest/build sha 一致；fixture 恢复请求 0 | 真实 debug 构建 `sha256=c60b7d00…5e201dfb`、sourceCommit `c5f1ae6`（工作树含本轮脚本改动）；证据 `build/desktop/qa/p1/r01-project/r01-restart.json`、`ipx-r01-project.log`；§8、§12 |
| R01 重启后交付 UI：`node build/desktop/qa/p1/r01-project/desktop-p1-r01-ui.mjs` | `ok:true`；3 张卡通过/未通过/通过，默认展开最新，`missing:[]`，errors 0 | 重启后打开 `#/app/tasks/78b5deb9-…` 由真实 API 读取；截图 `build/desktop/qa/p1/r01-project/delivery-sample-records.png`；§12 |

## 5. 已知风险与后续

- 真实供应商和真实 UI 回归仍需单独授权后再做一轮（本报告的 M01–M04 是模拟供应商/受控断流）。
- P0 已实现；B01/B02 现为验收脚本编排的干净项目样例（含构建摘要、失败修复与全量重跑、正式交付尝试记录），B03 是机制级冲突回滚；产品仍未内置“从需求→规划→修改→启动→验证→自动修复→回归→交付”的编排器。`delivery.mjs` 的缺陷与补丁是样例硬编码，不能外推为任意项目自动修复或“自动回滚”承诺。
- R01 现为样例级通过（§12）：重启前后同一项目归属 run 的 3 次交付/构建摘要在 API 与详情 UI 中一致，BrowserTask 安全续跑且无重复页面请求。但项目/交付记录仍由服务端保存、由验收脚本读取比对，构建摘要由脚本写入；没有产品自动生成/绑定 latest attempt 或在重启后自动打开对应项目的流程。
- 原生 macOS 编辑菜单入口、全屏最小窗口的原生滚动、以及跨平台（Windows/Linux）行为未覆盖。

证据文件：`build/desktop/qa/p0/` 保存了脚本、日志与 `pytest-full-p0.log` 副本；B01/B02 E2E 证据在 `build/desktop/qa/p1/`；截图在 `build/desktop/qa/`。这些构建产物目录被 `.gitignore` 忽略，以本报告的测试名及源码提交为准可复跑。

## 6. B03 冲突回滚机制补充验证（2026-12-15）

- **真正的缺口**：`RunDetailPage` 的“撤销/全部撤销”原先只向 `/change-set-files/{id}/decision` 写入审阅结论，不调用设备的文件还原；`desktop/runtime` 的 `revert_file` 也无条件覆盖备份，不检查 Agent 写入后是否又被人工修改；`workspace/store.py::restore` 与 `git_local.rs::checkpoint_restore` 仍是整树恢复，不能用于“保留人工修改”的回滚。
- **设备侧**：`desktop/runtime/src/tools.rs` 在每次 `write_file`/`delete_file` 后为备份 token 写 `.expectation.json`（授权目标、after 是否存在、after_sha256、after_text）。`revert_file_checked` 比较当前文件与 after：不一致即返回 `status=conflict`、`before/agent/current` 三版内容并拒绝写盘；`revert_file` 把它暴露为 `ToolError::Conflict`；非法/错配备份目标直接 InvalidArgument。旧备份没有 sidecar 时保留原兼容行为。
- **UI**：`desktop/src/file-history.ts` 新增三方差异对话框（`role=dialog`，“回滚已暂停”）；`RunDetailPage` 的单个“撤销”与“全部撤销”都先调用本机 `revertLocalWrite(workspace,path,backup)`，冲突时弹三方差异并**不**提交拒绝结论；全部撤销逐文件还原、每成功一个才记录 rejected，遇到冲突就停止，避免“界面已撤销、磁盘仍为新”的假状态。
- **验证**：`desktop/runtime` → 90 passed（新用例 `reverting_refuses_to_overwrite_edits_made_after_the_agent_write`、`restoring_a_deleted_file_refuses_when_it_was_recreated_by_hand`、`a_backup_token_cannot_be_applied_to_a_different_target`）；`desktop/src-tauri` → 194 passed；desktop `typecheck` 通过、vitest **64 文件 / 448 passed**。浏览器级（Vite + Tauri mock）：`B03_UI_OK true`，冲突对话框含三段值（80%、100%、90% 手工），两个撤销入口各调 revert 1 次，决策 POST 0 次；证据 `/tmp/desktop-b03-ui.log`、`build/desktop/qa/b03-conflict.png`。
- **边界**：B03 未在 B02 的自动失败修复/重建进程中串行执行；Rust 测试走真实文件与备份，浏览器 UI 的 `revert_local_file` 为明确标注的 mock（真实 Tauri 命令只是薄封装 `revert_file_checked`，其逻辑由 Rust 测试覆盖）。未涉及 `workspace/store.py` 与 Git checkpoint 的整树恢复工具，它们仍不承诺冲突检测。

## 7. B01/B02 浏览器执行层补充验证（2026-12-15，机制子集）

- **范围声明**：这不是计划中“从需求→规划→改代码→启动→浏览器验证→修复→交付”的产品级验收。夹具页是预先写好的本地计数器，不含源代码修改、项目构建、自动修复 Agent、attempt 编号或交付物摘要；因此 B01/B02 在 §2 仍记为“阻塞（仅执行层子集通过）”，不得据此标为通过。
- **环境与构建**：macOS 26.6.2 (25G83) arm64；`desktop/e2e-macos` 的 debug Tauri 构建（独立 identifier `ai.ipx.desktop.e2e`；构建于 2026-12-15 00:32，源码 HEAD `ef59cb6` + 本轮 `desktop/e2e/...` 改动，`ipx-desktop` sha256 `c60b7d0035b38dfbe31840b85581aecd9564ad351e3d5f75e836bcea5e201dfb`）。由 `desktop/e2e-macos` 回环控制通道驱动真实 Tauri + 真实 WKWebView + 真实受控出口代理；不采信任务自述，断言读取页面真实快照文本。
- **新增夹具与场景**：`desktop/e2e/fixtures/server.mjs` 新增 `/counter`（`?broken=minus` 使减号点击不改变计数）；`desktop/e2e-macos/scenarios/counter.mjs` 在 `run.mjs` 注册。计划 14 步：`read_page → verify 0 → click + → read_page → verify 1 → click + → read_page → verify 2 → click - → read_page → verify 1 → click reset → read_page → verify 0`。
- **B01 实际结果**：`e2e-b01`，task id `bt_1797265993285_21`，status `completed`，`completedSteps 14 / failedSteps 0 / totalSteps 14`；页面真实文本按顺序到达 0→1→2→1→0；结束后 `userNavigate('/counter?reloaded=1')` 重新加载仍为“计数：0”。完整 `final`、`detail`、页面文本在 `build/desktop/qa/p1/b01-observation.json`。
- **B02 实际结果**：首轮 `e2e-b02-attempt-1`，task id `bt_1797265995985_46`，status `failed`，error `连续失败达到 3 次，任务中止`；`completedSteps 10 / failedSteps 1 / totalSteps 14`，第 11 步 verify `attempts=3`，last error `结果验证失败：页面内容不包含「计数：1」`，第 12–14 步 pending；页面真实文本停在“计数：2”。修复版 `e2e-b02-attempt-2`，task id `bt_1797265997890_64`，同一份 14 步计划 `completed`、14/14、0 failed，页面为 0；两次 `detail.task` 与页面文本在 `build/desktop/qa/p1/b02-attempts.json`。所谓“修复”是切换到正确的 `/counter?fixed=1` 页面，没有自动补丁流程。
- **证据入口**：命令 `cd desktop/e2e-macos && IPX_E2E_EVIDENCE_DIR=<repo>/build/desktop/qa/p1 node run.mjs counter`，stdout 日志 `build/desktop/qa/p1/ipx-p1-counter-e2e.log`，报告 `counter-report.json`（15/15 通过），应用日志 `counter-app.log`。脚本与夹具改动已提交；报告、应用日志与 attempt JSON 位于被 `.gitignore` 忽略的 `build/desktop/qa/p1/`。
- **未覆盖**：UI 的人手点击、真实浏览器标签切换与窗口管理、项目脚本启动与端口识别、自动修复轮次/预算、产物版本与摘要。R01 不在本场景中，另见 §8。

## 8. R01 重启恢复机制子集（2026-12-15，机制级；第 5 轮项目关联见 §12）

- **范围声明**：本节只测试桌面 BrowserTask/BrowserStore 在真实应用退出重开后的恢复行为，使用 debug Tauri 构建与本地夹具；第 5 轮追加的 project run / 交付记录 / 构建摘要对照见 §12。两节合起来按“通过（样例级）”记录，仍未达到产品内置自动编排。
- **方法**：新增 `desktop/e2e-macos/restart.mjs`，顺序创建两个真实 Harness（不是 bridge 的 `simulate_interrupt`）。第一次 `setSettings` → 打开 `/counter?r01=before` → 创建 task `bt_1797266310797_24`（root `e2e-r01-restart`，3 个 `wait`：12000/500/500ms）→ 等 task running 且第 1 步 running attempts=1 → 用 SIGTERM 退出 app+fixture；第二次新建 Harness 冷启动同一 app data。
- **实际结果**：重启前 task running、第 1 步 running attempts=1、任务记录 23 条、标签 `/counter?r01=before`；重启后任务仍存在（status running），任务记录仍 23 条（无复制），标签 URL 记录恢复；随后自动续跑到 completed 3/3，第 1 步 attempts=2、其余为 1；新夹具 fixtureLog 请求为 0（恢复过程未发起页面请求）；抽查历史 B01 任务仍可读。断言 10/10（通过 10、失败 0，3 条观察项）。
- **build 摘要**：`r01-restart.json` 记录 `kind=debug`、app `desktop/src-tauri/target/debug/ipx-desktop`、sha256 `c60b7d0035b38dfbe31840b85581aecd9564ad351e3d5f75e836bcea5e201dfb`、bytes 74269936、builtAt `2026-12-14T16:32:51Z`（本地 00:32:51）、运行 sourceCommit `761155d58145e334ddafefb64b79c95c1d815269`、worktree 空。该字段只是验收证据里的构建摘要，不是产品 UI 可查的交付产物构建记录。
- **证据入口**：`build/desktop/qa/p1/r01-restart.json`、`build/desktop/qa/p1/ipx-r01-restart.log`；运行命令 `IPX_E2E_EVIDENCE_DIR=<repo>/build/desktop/qa/p1 node desktop/e2e-macos/restart.mjs`。
- **未覆盖**：产品项目/代码产物与构建摘要 UI；运行中 click/fill 等副作用步骤中断后的 uncertain→人工确认分支、pending approval 失效分支（本轮只测了无副作用 wait 的安全重放）；真实 DeepSeek 与自动交付链路。

## 9. 阻塞判定（第 3 轮首记；第 5 轮更新）

- **已通过的范围**：P0（M01–M04、U01–U03）；B03 冲突回滚机制级；B01/B02 干净项目样例级（§11，真实源码、项目脚本、BrowserTask、缺陷、最小补丁与全量重跑、正式交付尝试记录）；R01 项目/任务/交付与构建摘要重启样例级（§12，同一项目归属 run 的 3 次交付在真实应用重启前后一致，UI 仍显示）；另有 §7、§8 的早期机制子集记录。
- **仍未达到目标的部分**：仓库仍没有“需求→计划→补丁→构建→浏览器验证→自动诊断→修复→回归→交付”的产品内置编排器。B01/B02 的编排器是验收脚本 `desktop/e2e-macos/scenarios/delivery.mjs`，三次 attempt 也由脚本调用公开 API 写入；B03 未在同一条自动修复进程内复验。R01 的重启前后对照由脚本通过 API 读取，尚不是应用重启后自动恢复主窗口项目/最新交付视图，构建摘要并非执行器自动生成/绑定。
- **同一阻塞条件的证据**：`services/agent_runtime/fix_loop.py` 只消费既有 QA verdict 并生成修复/回归任务，真实运行仍要求既有 device、worktree 与浏览器证据；桌面 BrowserTask 保存在 Tauri 本机 store，不是服务端可关联到 run 的产品任务。现有 Change Review delivery（apply/commit/CI/merge）不含此编排。第 4 轮交付尝试记录（§10）提供了 run 级 attempt/构建摘要/检查/未通过项/证据位置的持久化 API 与 UI，可由脚本或人工调用，但不会自动产生/驱动修复轮次；第 5 轮只是由验收脚本向它写入真实三次尝试。
- **为什么不能宣布目标完成**：验收规则不允许把脚本编排的样例外推为产品自动修复/交付；R01 的样例级关联和 B01–B03 同一自动修复链仍未成为产品能力。必须保持目标 active，不能补“通过”。
- **需要的下一步**：把样例编排器与 attempt 记录接入产品 run/任务流程（自动产生 attempt、绑定 browser_task_id 与变更/产物/构建摘要），把 R01 的项目/最新交付恢复接入重启后的产品界面；之后再在最终候选包上重跑 B01–B03 与 R01。

## 10. 编程交付尝试记录（第 4 轮新增，2026-12-15）

- **解决的缺口**：原先没有“同一 run 第几次尝试、这一轮构建和检查结果是什么、哪一轮失败、下一轮修复自哪里”的产品记录。新增的 `run_delivery_attempts` 与详情页 UI 让工作台可以保存并回看失败轮次、检查的期望/实际、未通过项、证据位置、构建版本及摘要；它**不是**自动修复编排器，记录不会自己产生或驱动编程任务。B01/B02 已由 §11 的验收脚本样例升级为“通过（样例级）”，R01 按 §2/§12 记为通过（样例级）；记录层仍不能替代自动编排。
- **数据迁移 V155**：`deployments/postgres/migrations/V155__run_delivery_attempts.sql` 与 `services/identity-java/src/main/resources/db/migration/V155__run_delivery_attempts.sql` 同内容。字段包括 id/tenant_id/run_id/attempt_no/parent_attempt_id/status（passed|failed）/goal/summary、plan_json/build_json/changes_json/checks_json/unresolved_json/evidence_json、digest、created_by、created_at；`UNIQUE(tenant_id,run_id,attempt_no)`、`parent_attempt_id` 同 run 自引用、按 run 与 parent 的索引、RLS `tenant_isolation` 和 `ipx_app` GRANT。`services/api/database.py` `REQUIRED_SCHEMA_VERSION=155`，`docs/architecture/overview.md` 同步 V155。
- **API**：`services/api/routers/runs.py` 新增 `GET /api/runs/{run_id}/deliveries`（按 attempt_no 排序）与 `POST /api/runs/{run_id}/deliveries`（201）。POST 校验 attempt_no 1..1000、parent 属于同一 tenant/run、同 run attempt_no 不可重复（409）、请求 JSON ≤512KB（413）；由服务端对 run_id + 完整请求规范 JSON 计算 sha256 `digest`，写入不可变的一行并写审计 `run.delivery.record`。每条记录含 `plan`、`build`、`changes`、`checks`、`unresolved`、`evidence`。
- **界面**：新增 `desktop/src/app/pages/RunDeliveries.tsx`（`RunDetailPage.tsx` 中在“本轮改动的文件”之后挂载）。首次进入时：最新 attempt 默认展开、旧 attempt 折叠可展开；每张卡显示通过/未通过、摘要/构建版本+摘要、检查的期望/实际/证据、未通过项、证据位置、计划/改动详情与校验值；失败轮与通过轮同时保留并标出“修复自尝试 N（未通过）”。样式位于 `desktop/src/herdr-16-tools-review.css`。`RunDeliveries.test.tsx` 5 个 Vitest 用例验证未记录状态不伪装通过、构建摘要截断、parent 关系、失败项与检查行。
- **真栈验证**：`db-migrate` 从 V154 升到 V155 成功，重建 `ipx-api` 镜像并重启，health 200。对 ux31 的现有 run `7373b976-2c6d-4e0b-ac15-c2f2ac0a43d8`（`汇总今天的变更`）通过真实 API 写入：attempt 1 `bef960de-1d3e-4bb4-a87a-fdc1cef42eb2`，status `failed`，含 `minus-once` 期望 1/实际 2 与未通过项；attempt 2 `6ba37088-0017-42db-a855-204a7b00aea1`，`parent_attempt_id` 指向上一条，status `passed`。`GET /api/runs/7373…/deliveries` 回读为 `[(1,failed),(2,passed,parent=attempt1)]`。这验证的是记录 API/迁移/展示，不代表这次 run 真由计数器修复流程产生。
- **浏览器级 UI 证据**：Vite dev + 真实后端（Chrome headless，1440×900）登录 ux31 后打开 `#/app/tasks/7373b976-…`，`details.run-delivery` 数量 2；attempt 1 初始 `open=false`、attempt 2 `open=true`；展开 attempt 1 后文本含 `未通过项（1）`、`减号按钮无效（- 后仍显示计数：2）`、`期望 计数：1 · 实际 计数：2`、`修复自尝试 1（未通过）`、`0.1.0+counter.1`。脚本 `/tmp/desktop-p1-deliveries-ui.mjs`，输出 `/tmp/desktop-p1-deliveries-ui.out`，截图 `build/desktop/qa/p1-delivery-records.png`，console/page error 0。
- **验证结果**：`tests/test_run_delivery_attempts.py` 2 passed；desktop `npm run typecheck` 通过，`npm run test` **65 files / 453 passed**；`scripts/export_openapi.py` 重新导出 OpenAPI 415 paths / 507 operations，`--check` 通过；`scripts/doc_facts.py --check` 报“文档数字与代码一致（V155）”。**边界**：尚未让执行器在失败/修复后自动写入 attempt；没有把 BrowserTask、文件改动、构建哈希自动关联到记录；没有人工从 UI 新建 attempt 的表单。下一步仍需把记录接入完整的编程/验证/自动修复编排，随后按计划重跑 B01–B03 与 R01。

## 11. 干净项目 B01/B02 样例（第 5 轮新增，2026-12-15，通过（样例级））

- **范围声明**：仍是验收脚本充当编排器，不是产品内置的“从需求自动编程/自动修复”功能。样例覆盖的是：在干净临时目录写计数器项目源码、启动真实项目脚本并识别随机端口、用真实 Tauri debug + WKWebView BrowserTask 执行固定 14 步计划、修改同一源码注入缺陷、失败后对同一文件做最小补丁、重启项目并全量重跑、把三次 attempt 写入正式交付记录 API，再在任务详情 UI 回看。
- **新增/修改**：`desktop/e2e-macos/scenarios/delivery.mjs`（新增）、`desktop/e2e-macos/run.mjs`（注册 `delivery`）、`desktop/e2e-macos/README.md`（使用说明）。样例在 `os.tmpdir()` 下生成 `package.json`、`server.mjs`、`public/index.html`，`node server.mjs` 打印 `IPX_COUNTER_READY <port>` 后由脚本读取真实端口；每次重新运行都重新取页面按钮引用，不以旧快照冒充新验证。
- **运行对象**：隔离租户 ux31 的真实 run `4aa4ef63-607c-4a39-b8fe-049fdeb7e328`（简答“你好”，已完成；用 `permission_mode=read_only`、mock profile 与 8 次调用上限创建）。环境变量 `IPX_API_URL=http://127.0.0.1:18080`、`IPX_API_TOKEN=<ux31 token>`、`IPX_RUN_ID=4aa4ef63-…`、`IPX_E2E_EVIDENCE_DIR=<repo>/build/desktop/qa/p1/delivery-sample`；命令 `cd desktop/e2e-macos && node run.mjs delivery`。首次写入的记录用了错误的 check 字段（布尔 `passed`，UI 读 `status`），已在同一源码修正后新建 run 重新完整执行，下文只引用新 run 的证据；旧 run 仅留作失败样本，不作验收依据（见 `docs/quality` 及 `/tmp` 历史日志）。
- **断言**：`18 passed / 0 failed / 1 note`。`delivery-plan.json` 在任何执行前固定 14 步（读页→verify 0→click 加→verify 1→click 加→verify 2→click 减→verify 1→click 重置→verify 0）；`allowedFiles=["public/index.html"]`。
- **B01 实际**：task `bt_1797267381032_29`，`completed`，completedSteps 14 / failedSteps 0 / totalSteps 14；页面真实文本依次 0→1→2→1→0；重载后仍为 0。构建 `counter-delivery.b01`，sha256 `84c1f189f492c1ae61fc7e35a2e5bdf07398227717cdb591e834cb2db4b39895`；attempt 1 id `3fc159cd-bef3-4711-a6b2-add8a0c8e3fc`，digest `e2abe8df3ad32ed6a9d7c8aee7ebae2248ea2c28f60634988c1ecd97115eb9a5`，passed。
- **B02 首轮实际**：将同一 `public/index.html` 减号处理器的 `if (false) return;` 改成 `if (true) return;` 并重启项目；task `bt_1797267383927_54` 为 `failed`，`completedSteps 10 / failedSteps 1 / totalSteps 14`；第 11 步 verify attempts=3、lastError `结果验证失败：页面内容不包含「计数：1」`，任务 error `连续失败达到 3 次，任务中止`，页面停在计数：2。build `counter-delivery.b02-defect` sha256 `f0ee99328d20ac0b502ab1fb102f7d5c73f89ea3abfc38fde994564b6ff9d207`；attempt 2 id `f986cffc-4a6f-433c-b94f-0e23e1dbc019`，digest `9b5772c5bbfa7e0b07615554f34d775ff400aa974b4a07123a7a89fba84aa995`，failed。
- **修复与重跑**：对同一文件应用最小补丁 `removed: "if (true) return;"` → `added: "if (false) return;"`（beforeSha `f044e75f469e2bbd46b066e69681ac0d3becb7e3f49f37c38068683ef404a3a6`，afterSha `ad125ca3e8c31ea4f7cba1570de35f006ca761e429a6eb047afd6e6314ce48b9`，见 `delivery-b02-minimal-patch.json`）；重启后 task `bt_1797267385963_72` `completed` 14/14、0 failed，页面为 0。build `counter-delivery.b02-fixed` sha256 与 B01 相同 `84c1f189…39895`；attempt 3 id `0b6ea886-48fd-47d6-8940-277a50f68131`，digest `78c45fa628d150d937ec5b679de1a987a5e45383f3a34d9ad0eb3424e31e59fd`，passed，parent 为 attempt 2 的 `f986cffc…`。
- **正式记录与 UI**：三个 attempt 通过 `POST /api/runs/4aa4ef63…/deliveries` 创建（201），持久化在 V155 表，`GET` 可按顺序读取 1 passed → 2 failed → 3 passed。详情页 `#/app/tasks/4aa4ef63…` 显示 3 次尝试：最新默认展开，前两张点开后检查均完整；attempt 2 显示 `未通过`、`未通过项（1）`、`减号点击无效：期望计数：1，实际计数：2`、`修复自尝试 2（未通过）` 的关联；attempt 3 显示 `通过`、`counter-delivery.b02-fixed`。浏览器脚本 `desktop-p1-delivery-sample-ui.mjs` 输出 `ok:true`、`missing:[]`、console/page errors 0；截图 `build/desktop/qa/p1/delivery-sample-records.png`。
- **证据入口**（均位于 `.gitignore` 的 `build/desktop/qa/p1/delivery-sample/`）：`delivery-report.json`（18/18）、`delivery-plan.json`、`delivery-b01.json`、`delivery-b02-attempt-1.json`、`delivery-b02-attempt-2.json`、`delivery-b02-minimal-patch.json`、`delivery-attempts.json`（3 条已保存记录的 id/attempt/digest/parent）、`delivery-app.log`、`ipx-delivery-sample.log`、`desktop-p1-delivery-sample-ui.{mjs,out}`。
- **边界**：样例的缺陷位置与补丁文本由脚本写死；计划、写码、补丁选择和失败判断都是脚本逻辑，没有自动诊断 Agent；执行器不会自行在失败后写 attempt；BrowserTask 仍保存在 Tauri 本机 store，与 run 的关联只在脚本证据 JSON 与 attempt 的 evidence 文本中；R01 的项目/构建摘要关联已在 §12 补为样例级；B03 未串入本样例，产品自动编排仍未实现。

## 12. R01 项目归属、任务与交付构建摘要关联（第 5 轮追加，2026-12-15，通过（样例级））

- **范围声明**：本轮把“项目 → run → 3 次交付尝试/构建摘要”与真实桌面应用退出重开后的 BrowserTask 恢复放进同一份证据。R01 仍由验收脚本读取/比对 API，并在真实 Tauri debug 应用里执行恢复；**不是**产品内置的自动交付编排，也不是重启主应用后自动打开某个项目/最新交付视图的 UI 验证。
- **项目归属 run**：`78b5deb9-3901-4a92-a128-a7d5c9e1b71a`（`project_id=61bdcc31-7b88-4561-aa00-6b21dcc8d5a6`，`桌面验收项目`，slug `ux-accept`）。用 `/api/agent/chat` 以“你好”、`permission_mode=read_only`、mock profile `18770de4-…`、8 次调用上限创建，`GET /api/runs/{id}` 证实 `project_id` 非空且 `status=succeeded`；旧样例 run `4aa4ef63-…` 仅作答、没有项目关联。
- **项目归属交付样例**：同一 `delivery.mjs` 在 `IPX_RUN_ID=78b5deb9-…` 和 `IPX_E2E_EVIDENCE_DIR=<repo>/build/desktop/qa/p1/delivery-sample-r01` 下重跑，**18/18 断言**通过（1 条观察项）。B01 task `bt_1797267688081_35` completed 14/14、页面 0→1→2→1→0 且刷新 0；B02 缺陷版 task `bt_1797267691530_60` failed（第 11 步 verify 3 次失败「结果验证失败：页面内容不包含『计数：1』」、页面停在 2）；修复版 task `bt_1797267694123_78` completed 14/14、页面 0。构建 sha256 与 §11 相同：`counter-delivery.b01` = `84c1f189…39895`，`counter-delivery.b02-defect` = `f0ee9932…f9d207`，`counter-delivery.b02-fixed` = `84c1f189…39895`。
- **三次正式尝试**：attempt 1 `fa736e2c-7568-454e-8c9a-fcec616189ef` passed（digest `79a6714803590bf383a604317dad6034ca05b92fba7aa44d8367ed3085d941a5`）；attempt 2 `1aaeca54-7bcb-4049-a1c0-0ad1bc32433b` failed（digest `bad28fa4d1af8bb0e8b263277a0dee4883ca46d5a323bb270cbf5398dcbbceaa`）；attempt 3 `247f47b0-38c7-4f05-8c5c-a2bd627cd504` passed（digest `0c816a97a99a31510d9ed3b8ac05ba8410f316e03452662d5f3608916db27887`），parent=attempt 2。已验证三条记录的 evidence 路径分别指向 `build/desktop/qa/p1/delivery-sample-r01/delivery-*.json`（修复了原先写死旧样例路径的问题；`delivery.mjs` 现用 `evidencePath()` 跟随 `IPX_E2E_EVIDENCE_DIR`）。
- **R01 重启对照**：`restart.mjs` 增加可选的 `IPX_API_URL`/`IPX_API_TOKEN`/`IPX_RUN_ID` 对照。真实 debug 应用（同一 app data）在新任务 `bt_1797267771198_37`（3 个 `wait`，root `e2e-r01-restart`）第 1 步 running、attempts=1 时 SIGTERM 退出；重启前 tasks=36，创建后 37；冷启动后任务仍在、任务数仍 37 且无复制；自动续跑 completed 3/3（第 1 步 attempts=2），fixture 新请求 0；旧 `e2e-b01` 与样例 B02 failed/completed 任务仍在。重启前后 `GET /api/runs/78b5…` + `/deliveries` + `/projects/61bd…`：项目名、run 关联、3 条 attempt 的 id/digest/parent、3 个 build 版本与 sha 全部一致，attempts 仍 3 条、无重复。**13/13 断言通过**（3 条观察项）；`r01-restart.json` 写入同一 `build`（sha256 `c60b7d00…5e201dfb`、sourceCommit `c5f1ae6`、worktree clean-at-run）。
- **重启后 UI**：在重启后的环境用 Vite + 真实 API（Chrome headless 1440×900）登录 ux31 打开 `#/app/tasks/78b5deb9-…`：`编程交付记录` 3 张卡（尝试 1 通过 / 尝试 2 未通过 / 尝试 3 通过）；默认仅最新展开，展开前两张后 `missing=[]`，失败轮完整显示 `未通过项（1）`、检查的期望/实际、`修复自尝试 2（未通过）`；console/page errors 0；`ok:true`。证据 `build/desktop/qa/p1/r01-project/desktop-p1-r01-ui.out`、截图 `.../delivery-sample-records.png`。
- **证据入口**：`build/desktop/qa/p1/delivery-sample-r01/`（`delivery-plan.json`、`delivery-b01.json`、`delivery-b02-attempt-1.json`、`delivery-b02-attempt-2.json`、`delivery-b02-minimal-patch.json`、`delivery-attempts.json`、`report.json`、`app.log`、`ipx-delivery-r01.log`）；`build/desktop/qa/p1/r01-project/`（`r01-restart.json`、`ipx-r01-project.log`、`desktop-p1-r01-ui.{mjs,out}`、截图）。这些目录在 `.gitignore` 的构建产物内。
- **边界**：R01 的“项目/最新交付恢复”通过公开 API 读取与脚本比对，不是应用主窗口自动恢复；构建摘要仍由验收脚本测量写入 attempt，而不是产品执行器自动产生。遗留记录：32 条历史 BrowserTask（主要由前次实验产生）不影响本次任务，但“当前项目对应任务”的 UI 关联尚未实现；`restart.mjs` 的 API 对照需要显式 token，未该 env 时仍只跑原 10 条机制断言。完整产品编排与 B03 串入自动修复链仍未实现，目标保持 active。
