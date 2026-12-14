# Pegasus 优化方案验收记录（P0 调用控制 + 桌面可靠性 + P1 机制子集 + 交付尝试记录）

日期：2026-12-15

方案：[Pegasus 优化方案](./pegasus-optimization-plan.md)

构建：Pegasus `0.1.0`，macOS `26.6.2 (25G83)` arm64，源码含本记录同批改动

责任人：lead（本轮 P0 实现与验证）

本记录只覆盖本轮实际执行并有证据的条目。P1 中 B03 的冲突回滚机制已完成验证（§2、§6）；B01/B02 的产品级编程交付闭环仍未建立，本轮补了真实 BrowserTask/WKWebView 执行层子集（§7），不据此把 B01/B02 记为通过；P2 R01 补了真实应用退出重开的恢复机制子集（§8），项目/产物/构建摘要 UI 仍缺，不能记为通过。第 4 轮新增编程交付尝试记录（§10，schema V155）的持久化 API 与详情 UI，记录层仍不等于自动修复/交付编排。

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
| B01 | 阻塞（仅执行层子集通过） | 计划样例：隔离本地计数器（0→+→+→2→-→1→reset→0，刷新 0）。本轮在真实 Tauri debug 构建的 BrowserTask 契约执行层跑完 14 步计划，页面先由夹具提供，未经过“从需求写代码→启动项目→交付”的产品级闭环。 | `e2e-b01` 任务 completed，14/14 步；真实 WKWebView 页面数值按计划为 0→1→2→1→0；重新加载后仍为 0。另有单元级冲突回滚见 B03。 | `build/desktop/qa/p1/ipx-p1-counter-e2e.log`、`counter-report.json`、`b01-observation.json`；§7；lead |
| B02 | 阻塞（仅执行层子集通过） | 人为令减号失效 → 首轮应准确失败 → 修复后全量重跑。本轮用 `?broken=minus` 使页面减号失效，再手动切到 `?fixed=1`，没有自动修复 Agent、尝试编号和自动补丁流程。 | 首轮 `e2e-b02-attempt-1` 任务 failed：第 11 步 verify 连续三次失败“结果验证失败：页面内容不包含「计数：1」”，`连续失败达到 3 次，任务中止`，页面停在 2；修复版 `e2e-b02-attempt-2` 同一份 14 步计划全量重跑 completed，结束为 0。两轮任务 id 与完整步骤 JSON 已保留。 | `build/desktop/qa/p1/b02-attempts.json`、`counter-report.json`；§7；lead |
| B03 | 通过（机制级：冲突检出 + 三方差异 + 本机撤销接线；未在 B02 自动修复进程内复验） | 本地 `write_file`/`delete_file` 写入（sidecar 记录 after_sha256），手工改写/重建当前文件后调用 `revert_file_checked`；浏览器级以 `revert_local_file` 返回 conflict 的 Tauri mock 驱动 `RunDetailPage` 的“撤销”与“全部撤销”。 | Rust：冲突时返回 `status=conflict`（含 before/agent/current 三版），不写盘、人工内容保留，`revert_file` 报 Conflict，错误目标 InvalidArgument 拒绝；成功匹配才回滚。UI：点击撤销/全部撤销弹出“回滚已暂停”，列出“① 原始→② Agent 后 / ②→③ 当前（手工）”，不 POST 决策、仍保留待决与撤销按钮；全流程 revert 调用 2 次、POST 0 次。 | `desktop/runtime/src/tools.rs` 3 个新测试；`desktop/src/file-history.ts`；`desktop/src/app/pages/RunDetailPage.tsx`；`build/desktop/qa/b03-conflict.png`；`/tmp/desktop-b03-ui.log`；lead |
| R01 | 阻塞（仅重启恢复机制子集通过） | 真实 debug 应用打开 `/counter?r01=before`，创建仅含 3 个 `wait` 的 BrowserTask，在第 1 步 running、attempts=1 时退出应用，再用同一 app data 冷启动；另把 debug 二进制 sha256/源码 commit 写入证据。 | 任务 `bt_1797266310797_24` 重启前 running（23 条任务记录），重启后仍存在、历史记录仍 23 条且无复制；自动续跑到 completed 3/3，第 1 步 attempts 从 1→2；恢复过程新夹具请求 0；标签 URL 记录恢复；10/10 断言通过。没有产品项目/代码产物/构建摘要 UI，未完成完整 R01。 | `desktop/e2e-macos/restart.mjs`；`build/desktop/qa/p1/r01-restart.json`、`ipx-r01-restart.log`；§8；lead |

补充：M01–M04 的本轮对象是隔离租户内的本地模拟供应商；真实 DeepSeek 供应商只做过此前的普通对话验证，未纳入本轮调用控制验收。P0-A 的关键安全断言（越权外发为零）由 `tests/test_model_call_control.py`
的用量、并发、重复 request_key、purpose 白名单、过期、fallback 测试共同覆盖；本轮全量回归结果见 §4。

## 3. 当前未完成的边界

- B01、B02 没有产品级“从需求到编程、验证、自动修复、回归、交付”的编排实现；本轮只完成了真实执行层的机制验证（§7），不把该子集当作完整通过证据。第 4 轮新增的交付尝试记录（§10）只提供人工/编排器可写入的记录与展示，尚未自动产生 attempt 或驱动修复。B03 只完成冲突回滚机制验证（§6），尚未在完整的自动修复进程内复验。
- R01 只验证真实调试应用退出重开后的 BrowserTask/BrowserStore 恢复（wait、attempts、无页面请求、build sha 写入证据）；产品项目恢复仍缺，交付记录 UI 现可展示构建摘要，但构建摘要尚不由产品自动写入或与重启恢复关联，未达到完整预期。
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

## 5. 已知风险与后续

- 真实供应商和真实 UI 回归仍需单独授权后再做一轮（本报告的 M01–M04 是模拟供应商/受控断流）。
- P0 已实现；P1/P2 只完成机制子集，仍缺“建工作区 / 构建产物 / 尝试编号 / 完整自动修复与交付 / 用户可见构建摘要”的完整链路，当前不应开启“自动修复/自动回滚”的对外承诺。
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

## 8. R01 重启恢复机制子集（2026-12-15，机制级）

- **范围声明**：只测试桌面 BrowserTask/BrowserStore 在真实应用退出重开后的恢复行为，使用 debug Tauri 构建与本地夹具；不覆盖“产品项目、代码产物、可追溯交付物、每次构建内容摘要 UI”的完整 R01。因此 §2 仍记“阻塞（仅重启恢复机制子集通过）”。
- **方法**：新增 `desktop/e2e-macos/restart.mjs`，顺序创建两个真实 Harness（不是 bridge 的 `simulate_interrupt`）。第一次 `setSettings` → 打开 `/counter?r01=before` → 创建 task `bt_1797266310797_24`（root `e2e-r01-restart`，3 个 `wait`：12000/500/500ms）→ 等 task running 且第 1 步 running attempts=1 → 用 SIGTERM 退出 app+fixture；第二次新建 Harness 冷启动同一 app data。
- **实际结果**：重启前 task running、第 1 步 running attempts=1、任务记录 23 条、标签 `/counter?r01=before`；重启后任务仍存在（status running），任务记录仍 23 条（无复制），标签 URL 记录恢复；随后自动续跑到 completed 3/3，第 1 步 attempts=2、其余为 1；新夹具 fixtureLog 请求为 0（恢复过程未发起页面请求）；抽查历史 B01 任务仍可读。断言 10/10（通过 10、失败 0，3 条观察项）。
- **build 摘要**：`r01-restart.json` 记录 `kind=debug`、app `desktop/src-tauri/target/debug/ipx-desktop`、sha256 `c60b7d0035b38dfbe31840b85581aecd9564ad351e3d5f75e836bcea5e201dfb`、bytes 74269936、builtAt `2026-12-14T16:32:51Z`（本地 00:32:51）、运行 sourceCommit `761155d58145e334ddafefb64b79c95c1d815269`、worktree 空。该字段只是验收证据里的构建摘要，不是产品 UI 可查的交付产物构建记录。
- **证据入口**：`build/desktop/qa/p1/r01-restart.json`、`build/desktop/qa/p1/ipx-r01-restart.log`；运行命令 `IPX_E2E_EVIDENCE_DIR=<repo>/build/desktop/qa/p1 node desktop/e2e-macos/restart.mjs`。
- **未覆盖**：产品项目/代码产物与构建摘要 UI；运行中 click/fill 等副作用步骤中断后的 uncertain→人工确认分支、pending approval 失效分支（本轮只测了无副作用 wait 的安全重放）；真实 DeepSeek 与自动交付链路。

## 9. 阻塞判定（第 3 轮复核；第 4 轮已补交付尝试记录，见 §10）

- **P0、B03 和三项“机制子集”的证据可复现**：P0（M01–M04、U01–U03）及 B03 已通过；B01/B02 的真实 BrowserTask 执行层和 R01 的 BrowserStore 重启恢复也已在同一 debug 构建上复跑。它们都不构成产品级编程交付闭环。
- **同一阻塞条件在三轮内未变化**：仓库没有“编程任务”实体/编排器把需求、文件修改、启动、浏览器验证、修复 attempt、回归和交付报告串成同一条记录；`services/agent_runtime/fix_loop.py` 只有消费既有 QA verdict 生成修复/回归任务的片段，真实运行仍要求既有 device、worktree 与浏览器证据。桌面 BrowserTask 保存在 Tauri 本机 store，不是服务端可关联到 run 的产品任务；没有 attempt 编号、构建版本/摘要的数据模型或界面。`rg "buildSummary|构建摘要|attempt_id" desktop/src services` 除团队失败策略外没有对应实现，B01/B02/R01 的构建摘要只存在于验收证据 JSON。
- **为什么不能继续把本轮“通过”**：若强行补齐，需要新增跨运行时（agent run、workspace/文件变更、BrowserTask、artifact）的产品级编程交付编排、attempt/构建摘要存储与 UI，并配置可用 device/worktree 与浏览器证据，然后重新跑 B01–B03、R01；这超出“用现有产品执行验收”的范围，且没有可据以宣布目标完成的产品行为。验收规则禁止把机制子集写成完整通过。
- **需要的下一步**：产品层面确定/实现“编程任务交付记录”（run_id、attempt_id、browser_task_id、构建版本与内容摘要、变更摘要、测试结果、未通过项、校验值）及 B01/B02 的自动修复编排，再在最终候选包上重跑 B01–B03 与 R01。

## 10. 编程交付尝试记录（第 4 轮新增，2026-12-15）

- **解决的缺口**：原先没有“同一 run 第几次尝试、这一轮构建和检查结果是什么、哪一轮失败、下一轮修复自哪里”的产品记录。新增的 `run_delivery_attempts` 与详情页 UI 让工作台可以保存并回看失败轮次、检查的期望/实际、未通过项、证据位置、构建版本及摘要；它**不是**自动修复编排器，记录不会自己产生或驱动编程任务，B01/B02/R01 仍按 §2/§9 记为阻塞。
- **数据迁移 V155**：`deployments/postgres/migrations/V155__run_delivery_attempts.sql` 与 `services/identity-java/src/main/resources/db/migration/V155__run_delivery_attempts.sql` 同内容。字段包括 id/tenant_id/run_id/attempt_no/parent_attempt_id/status（passed|failed）/goal/summary、plan_json/build_json/changes_json/checks_json/unresolved_json/evidence_json、digest、created_by、created_at；`UNIQUE(tenant_id,run_id,attempt_no)`、`parent_attempt_id` 同 run 自引用、按 run 与 parent 的索引、RLS `tenant_isolation` 和 `ipx_app` GRANT。`services/api/database.py` `REQUIRED_SCHEMA_VERSION=155`，`docs/architecture/overview.md` 同步 V155。
- **API**：`services/api/routers/runs.py` 新增 `GET /api/runs/{run_id}/deliveries`（按 attempt_no 排序）与 `POST /api/runs/{run_id}/deliveries`（201）。POST 校验 attempt_no 1..1000、parent 属于同一 tenant/run、同 run attempt_no 不可重复（409）、请求 JSON ≤512KB（413）；由服务端对 run_id + 完整请求规范 JSON 计算 sha256 `digest`，写入不可变的一行并写审计 `run.delivery.record`。每条记录含 `plan`、`build`、`changes`、`checks`、`unresolved`、`evidence`。
- **界面**：新增 `desktop/src/app/pages/RunDeliveries.tsx`（`RunDetailPage.tsx` 中在“本轮改动的文件”之后挂载）。首次进入时：最新 attempt 默认展开、旧 attempt 折叠可展开；每张卡显示通过/未通过、摘要/构建版本+摘要、检查的期望/实际/证据、未通过项、证据位置、计划/改动详情与校验值；失败轮与通过轮同时保留并标出“修复自尝试 N（未通过）”。样式位于 `desktop/src/herdr-16-tools-review.css`。`RunDeliveries.test.tsx` 5 个 Vitest 用例验证未记录状态不伪装通过、构建摘要截断、parent 关系、失败项与检查行。
- **真栈验证**：`db-migrate` 从 V154 升到 V155 成功，重建 `ipx-api` 镜像并重启，health 200。对 ux31 的现有 run `7373b976-2c6d-4e0b-ac15-c2f2ac0a43d8`（`汇总今天的变更`）通过真实 API 写入：attempt 1 `bef960de-1d3e-4bb4-a87a-fdc1cef42eb2`，status `failed`，含 `minus-once` 期望 1/实际 2 与未通过项；attempt 2 `6ba37088-0017-42db-a855-204a7b00aea1`，`parent_attempt_id` 指向上一条，status `passed`。`GET /api/runs/7373…/deliveries` 回读为 `[(1,failed),(2,passed,parent=attempt1)]`。这验证的是记录 API/迁移/展示，不代表这次 run 真由计数器修复流程产生。
- **浏览器级 UI 证据**：Vite dev + 真实后端（Chrome headless，1440×900）登录 ux31 后打开 `#/app/tasks/7373b976-…`，`details.run-delivery` 数量 2；attempt 1 初始 `open=false`、attempt 2 `open=true`；展开 attempt 1 后文本含 `未通过项（1）`、`减号按钮无效（- 后仍显示计数：2）`、`期望 计数：1 · 实际 计数：2`、`修复自尝试 1（未通过）`、`0.1.0+counter.1`。脚本 `/tmp/desktop-p1-deliveries-ui.mjs`，输出 `/tmp/desktop-p1-deliveries-ui.out`，截图 `build/desktop/qa/p1-delivery-records.png`，console/page error 0。
- **验证结果**：`tests/test_run_delivery_attempts.py` 2 passed；desktop `npm run typecheck` 通过，`npm run test` **65 files / 453 passed**；`scripts/export_openapi.py` 重新导出 OpenAPI 415 paths / 507 operations，`--check` 通过；`scripts/doc_facts.py --check` 报“文档数字与代码一致（V155）”。**边界**：尚未让执行器在失败/修复后自动写入 attempt；没有把 BrowserTask、文件改动、构建哈希自动关联到记录；没有人工从 UI 新建 attempt 的表单。下一步仍需把记录接入完整的编程/验证/自动修复编排，随后按计划重跑 B01–B03 与 R01。
