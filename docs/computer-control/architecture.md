# IPX Computer Control · 架构基线（CC-00）

> 状态：**CC-00 设计基线**。本文是 CC-01～CC-14 的唯一架构依据。
> 审计基准：`main` @ `04e6467`（B3-07-05），迁移基线 Schema **V134**（126 个迁移，Baseline v1 已冻结于 `d360f73`）。
> 审计方法：逐文件读取实现，不依据文档描述推断。凡本文标注 EXISTS 的能力，均已给出文件路径与符号名。

## 1. 结论先行

**IPX 已经有一套可用的 Computer Use 实现。** CC 工程不是从零建设，而是把现有能力扩展为完整子系统。spec 中「不重建 Agent Runtime / Tool Registry / Skills / Approval / Harness / Run-Trace / Cost Ledger」的约束在当前仓库是**天然满足**的，因为这些系统都已存在且被 Computer Use 实际使用。

真正的缺口集中在四处：

| 缺口 | 影响 | 阻塞阶段 |
| --- | --- | --- |
| **无屏幕截图/采集能力** | Observation Engine 没有图像来源；多模态 VLM 闭环无法成立；PiP 无画面可显示 | CC-03 / CC-06 / CC-11 |
| **无 Permission Manager** | 只有内联 `AXIsProcessTrusted()`；无 Screen Recording / Input Monitoring 检测、无系统设置引导、无撤销检测 | CC-01 |
| **无坐标空间抽象** | 无 `DisplayInfo` / `CoordinateSpace`；多显示器与 Retina 缩放未建模 | CC-02 |
| **无 Recorder / Workflow DSL / Replay / PiP** | 录制生成技能、语义重放、悬浮接管全部缺失 | CC-07～CC-11 |

## 2. 三条边界（与 spec 一致，经审计确认可落地）

1. **Computer Control 独立于 Browser Runtime。** `services/browser_runtime/`（Temporal workflow + activities + schedule）与 `desktop/src-tauri/src/browser/` 是既有独立子系统，CC 不合并、不复用其执行路径。
2. **本地系统能力归 Rust，Agent 规划归 Python，界面归 React/TypeScript。** 现有实现已严格遵守：`desktop/runtime/src/computer_use.rs` 只做采集/执行/转发，无任何模型推理；`services/agent_runtime/` 负责规划、审批与编排。
3. **设备侧不运行模型推理。** 现有 `computer_use.rs` 全文件无模型调用；所有决策来自服务端下发的 `invoke` 帧参数。

## 3. 现有实现清单（EXISTS，禁止重建）

### 3.1 Rust 原生控制层 — `desktop/runtime/src/computer_use.rs`（2269 行）

| 能力 | 状态 | 关键符号 |
| --- | --- | --- |
| 工具名常量（7 个） | EXISTS | `COMPUTER_LIST_WINDOWS` `COMPUTER_UI_TREE` `COMPUTER_CLICK` `COMPUTER_TYPE` `COMPUTER_KEY` `COMPUTER_SCROLL` `COMPUTER_FOCUS_APP`；`TOOLS: [&str; 7]` |
| 能力声明 | EXISTS | `capabilities()` — macOS 返回全集；非 macOS 仅在 `external::available()` 时返回 |
| **单会话互斥锁** | EXISTS | `SessionState{busy, epoch}` + `Condvar`；`acquire_session()` → `SessionSlot`（`Drop` 释放）；`cancel_pending()` 递增 epoch 取消排队项 |
| **观察快照防重放** | EXISTS | `Snapshot{id, generation, observed_at}`；`SNAPSHOT_TTL = 120s`；`issue_snapshot(pid)` / `invalidate_snapshot(pid)` / `require_fresh_snapshot()` |
| 动作回执 | EXISTS | `receipt()` 固定写入 `status: "dispatched_unverified"`，不声称已核验 |
| macOS AX 控件树 | EXISTS | `imp::ui_tree` / `node_value`（`AXRole` `AXSubrole` `AXTitle` `AXDescription` `AXValue` `AXPosition` `AXSize` `AXEnabled` `AXFocused` `AXChildren` `AXActions`）；`TreeOptions{max_depth, max_nodes, budget}` |
| macOS 窗口枚举 | EXISTS | `imp::list_windows`（`CGWindowListCopyWindowInfo`） |
| macOS 输入注入 | EXISTS | `CGEventCreateMouseEvent` / `CGEventCreateKeyboardEvent` / `CGEventCreateScrollWheelEvent2` / `CGEventKeyboardSetUnicodeString`；`post_to()` → `CGEventPostToPid`；`PostMode::{Pid, Hid}` |
| macOS 元素点击 | EXISTS | `imp::click` / `click_at` / `find_element` / `count_matches` / `matches`；优先 `AXUIElementPerformAction("AXPress")` |
| 窗口定向路由 | EXISTS | `window_at` / `pid_at` / `window_for_pid_at` / `element_at`；`set_window_location()` 经 `dlsym` 取 `CGEventSetWindowLocation`；`ax_window_number()` 经 `_AXUIElementGetWindow` |
| 权限检查 | **PARTIAL** | 仅 `require_accessibility()` → `AXIsProcessTrusted()`；`permission_error()` |
| 键码映射 | EXISTS | `keycode(name)` / `modifier(name)` |
| 跨平台后端 | EXISTS | `mod external` — 经 `agent-desktop` CLI（Apache-2.0），argv 传参不经 shell |
| 平台分发 | EXISTS | `execute()` 按 `cfg(target_os)` 选 `imp::execute` 或 `external::execute` |
| **截图/采集** | **MISSING** | 全文件无 `CGWindowListCreateImage` / `ScreenCaptureKit` / `SCStream` |
| **OCR** | **MISSING**（本文件） | OCR 存在于另一 crate：`desktop/src-tauri/src/workspace/files.rs` 用 `objc2-vision` `VNRecognizeTextRequest`（仅用于图片文件，非屏幕） |
| **Recorder** | **MISSING** | 无事件捕获、无时间线 |
| **坐标空间抽象** | **MISSING** | 无 `DisplayInfo` / `CoordinateSpace` / `scale_factor`；坐标直接用全局屏幕坐标 |
| **Move / Drag / Wait / Screenshot 动作** | **MISSING** | 现有 7 工具无对应实现 |

### 3.2 Rust 工具与设备通道 — `desktop/runtime/src/`

| 能力 | 状态 | 位置 |
| --- | --- | --- |
| 工具分发 | EXISTS | `tools.rs::execute()` — `_ if computer_use::is_computer_tool(tool) => computer_use::execute(...)`；`execute_async()` 对 computer_* 走 `spawn_blocking` |
| 能力上报 | EXISTS | `tools.rs::capabilities()` = 6 个 local_* + `computer_use::capabilities()` |
| 错误类型 | EXISTS | `ToolError::Computer(String)` — 消息保留机器可读前缀 `stale_target:` / `ambiguous_target:` / `cancelled:` |
| 设备通道 | EXISTS | `client.rs`（`DeviceConfig` `Runtime` `spawn_runtime` `run` `session` `handshake` `handle_invoke` `backoff_seconds`）+ `protocol.rs`（`ServerFrame` `MAX_FRAME_BYTES = 2_000_000`） |
| TLS | EXISTS | `Cargo.toml`：`rustls 0.23`（ring/std/tls12）+ `tokio-tungstenite 0.24`（`rustls-tls-webpki-roots`） |
| 心跳与重连 | EXISTS | `PING_INTERVAL` interval；`backoff_seconds(attempt)` 1/2/4/…/30s，握手成功后重置 |
| macOS 依赖 | EXISTS | `core-foundation 0.10` / `core-foundation-sys 0.8`（**无** objc2 / core-graphics crate，AX 与 CGEvent 全部手写 `extern "C"` 声明） |
| Tauri 命令层 | EXISTS | `desktop/src-tauri/src/lib.rs` — `run_local_tool` `runtime_status` `start_runtime` `stop_runtime` `runtime_publish_catalog` 等；`generate_handler!` 注册 |
| Tauri 窗口 | **PARTIAL** | `tauri.conf.json` 仅一个 `main` 窗口；**无 always-on-top / PiP 窗口** |
| Tauri OCR 依赖 | EXISTS | `src-tauri/Cargo.toml`：`objc2 0.6.5` `objc2-foundation 0.3.2` `objc2-vision 0.3.2` |

### 3.3 Python 设备网关 — `services/device_gateway/`

| 能力 | 状态 | 位置 |
| --- | --- | --- |
| 帧协议 | EXISTS | `protocol.py` — `HELLO` `HELLO_OK` `HELLO_REJECTED` `INVOKE` `RESULT` `PING` `PONG` `CATALOG` `CATALOG_OK` `CATALOG_REJECTED`；`MAX_FRAME_BYTES = 2_000_000`；`LOCAL_MCP_CATALOG_FEATURE` |
| 设备令牌 | EXISTS | `device_token(tenant, device)` = `HMAC-SHA256(IPX_INTERNAL_HMAC_SECRET, "ipx-device:{tenant}:{device}")`，不落库；`verify_device_token` / `internal_token` / `verify_internal` |
| 在线设备表 | EXISTS | `registry.py` — `DeviceSession{device_id, tenant_id, workspace, platform, capabilities, send, close, pending}`；`DeviceRegistry.{register, unregister, online, online_all, disconnect, pick, invoke, deliver}` |
| 能力交集 | EXISTS | `server.py` — `capabilities = announced & granted`，为空即 `hello_rejected` |
| 定向投递 | EXISTS | `invoke(..., session=...)`；`device_tools.call_device_tool(device_id=...)` |
| 状态码映射 | EXISTS | `404` 无在线设备 / `504` 超时 / `502` 设备执行失败；`DEFAULT_TIMEOUT_MS = 30_000` |
| 断线处理 | EXISTS | `register()` 顶掉旧连接并 `fail_pending("device reconnected")`；`unregister()` → `fail_pending("device disconnected")` |
| 吊销即时生效 | EXISTS | `disconnect()` 摘表 + `close()`（WebSocket close code `4403`） |
| 在线状态共享 | EXISTS | `presence.py`（`claim` / `keep_alive`） |
| 内部接口 | EXISTS | `POST /internal/invoke`、`POST /internal/forward`、`GET /internal/devices`、`POST /internal/devices/{id}/disconnect`、`GET /health`、`WS /device/ws` |
| **设备会话/租约** | **MISSING** | 无 lease、无超时回收、无「同一设备单一输入控制者」的服务端约束（现有互斥只在设备进程内） |

### 3.4 Agent 运行时 / 工具 / 审批 — `services/agent_runtime/`

| 能力 | 状态 | 位置 |
| --- | --- | --- |
| 设备工具投递 | EXISTS | `device_tools.py::call_device_tool`（读超时 = `timeout_ms/1000 + 5`）；`online_device_ids`；`disconnect_device` |
| 执行器设备分支 | EXISTS | `execution.py` L329 `elif row["transport"] == "device"` — 设备期限 = `step.timeout_seconds*1000 - 500`，严格小于步骤预算 |
| 审批快照与风险 | EXISTS | `approval_gate.py` — `RISK_LEVELS` `canonical_arguments` `snapshot_digest` `needs_approval` `is_self_approvable_device_tool`（`computer_*` 前缀即自审） |
| 工具策略与沙箱 | EXISTS | `tool_policy.py` — `ToolPolicy` `ResourceScheduler` `RISK_ORDER` `SANDBOX_MAX_RISK = "MEDIUM"` `filter_tools` `apply_sandbox` |
| 幂等与不确定账本 | EXISTS | `durable.py` — `idempotency_key` `durable_executor`；`agent_tool_executions.status ∈ {STARTED, SUCCEEDED, UNCERTAIN}`；`uncertain_calls()` |
| 参数提取（禁止猜测） | EXISTS | `tool_selector.py::extract_text` — 只取显式引号/反引号内容，无引用则留空交审批拒绝 |
| 能力解析 | EXISTS | `capabilities.py` — `resolve_skills`、`agent_skill_bindings` 版本钉住 |
| 编排 / 恢复 | EXISTS | `orchestrator.py` `delegation*.py` `circuit_breaker.py` `budget_reservation.py` `redaction.py` |
| Harness | EXISTS | `harness.py` `external.py`；`services/harness_kernel/`（`contracts` `engine` `hooks` `lifecycle` `ports` `profile` `registry` `versioning`）；`services/harness_plugins/`（`agent_native` `agent_runtime` `rag_knowledge` `assembly`） |

### 3.5 持久化事件与 Run/Trace — `services/api/`

| 能力 | 状态 | 位置 |
| --- | --- | --- |
| 事件持久化 | EXISTS | `execution_events.py::append_run_event` — `UPDATE execution_runs SET next_sequence=next_sequence+1 RETURNING` 取序号；`INSERT INTO run_events ... ON CONFLICT DO NOTHING` |
| 事件白名单 | EXISTS | `PERSISTED` 集合（含 `step_recovery` `tool_call.out_of_policy` `context.bill` `capabilities_resolved` 等） |
| 事件映射 | EXISTS | `map_event()` → `execution.*` 事件名；`CAPABILITY_EVENT_ALIASES` 对外命名映射 |
| 终态保护 | EXISTS | 终态 run 不被迟到事件拖回非终态 |
| SSE 订阅 | EXISTS | `routers/runs.py` — `GET /api/runs/{run_id}/events?after=&limit=&format=sse\|json`，支持 `Last-Event-ID` 断点续订；`TERMINAL = {succeeded, failed, cancelled}`；`HEARTBEAT_SECONDS = 15`；`POLL_SECONDS = 0.5` |
| 事件信封 | EXISTS | `_envelope()` 输出 `event_id` `event_type` `tenant_id` `source="ipx.execution"` `aggregate_id=run_id` `aggregate_version=sequence` `occurred_at` `payload` |
| 追踪投影 | EXISTS | `_project_trace_span()` 写 `trace_id` / `span_id` |
| 前端实时层 | EXISTS | `desktop/src/app/realtime/`（`realtime.ts` `run-events.ts` `useRealtimeEvents.ts` `realtime.test.ts`）— B3-07-04-06/07 已提交；含可续传 SSE 与断线重连 |

### 3.6 数据库（Schema V134）

| 表 | 迁移 | 关键字段 |
| --- | --- | --- |
| `devices` | V046 | `id` `tenant_id` `name` `platform` `status∈{active,revoked}` `workspace` `fingerprint` `last_seen_at` `created_by`；`UNIQUE(tenant_id,id)` |
| `device_capabilities` | V046 | `PRIMARY KEY(device_id, tool_name)`；`granted` `scope` |
| `device_requests` | V046 | `status∈{pending,ok,failed,timeout,offline}`；`arguments_json` `result_bytes` `run_id`；`device_id` 可空（离线留痕） |
| `tool_definitions` | V013 / V046 / V133 | `transport ∈ {builtin, mcp, device, plugin}`；`risk_level ∈ {LOW,MEDIUM,HIGH,CRITICAL}`；`input_schema_json` `output_schema_json`(V102) `timeout_ms` |
| `agent_tool_bindings` | V013 | `requires_approval` `enabled`；`UNIQUE(agent_id, tool_id)` |
| `tool_executions` | V013 / V102 | `status` `arguments_json` `result_json` `duration_ms` `cost_usd`(V102) |
| `tool_approvals` | V013 | `execution_id UNIQUE`；`status∈{pending,approved,rejected,expired}`；`arguments_sha256` `expires_at` `requested_by` `resolved_by` `approver_user_id` |
| `agent_runs` | V013 / V102 | `status` `answer` `error`；`capability_snapshot_json`(V102) |
| `execution_runs` | V047 | `kind ∈ {agent, workflow, team, collaboration, autonomy}`；`next_sequence` `trace_id` `total_cost_usd`；`UNIQUE(tenant_id, kind, subject_id)` |
| `run_events` | V048 | `UNIQUE(tenant_id, run_id, sequence)`；`event_type` `payload` `trace_id` `span_id` |
| `agent_tool_executions` | V015 | `status ∈ {STARTED, SUCCEEDED, UNCERTAIN}`；`idempotency_key` `arguments_sha256` `attempt_count` |
| `agent_run_checkpoints` | V015 | `PRIMARY KEY(tenant_id, run_id, checkpoint_key)` |
| `model_prices` / `cost_entries` / `budgets` / `budget_allocations` | V056 | `cost_entries.execution_id` `agent_run_id` `usage_record_id` `price_id` `amount` `currency` |
| `skill_definitions` | V032 / V033 / V070 / V102 | `name` `content` `version` `scope` `status` `source` `manifest_json`(V102) |
| `skill_versions` | V033 | `UNIQUE(tenant_id, skill_id, version)`；`change_note` `source` |
| `agent_skill_bindings` | V102 | `UNIQUE(tenant_id, agent_id, skill_id)`；`version` 钉住 |
| `workflow_definitions` / `workflow_definition_versions` / `workflow_runs` / `workflow_node_runs` | V016 | `definition JSONB` `definition_sha256` `temporal_workflow_id UNIQUE` |
| `artifacts` / `artifact_events` | V044 | `object_key` `sha256` `media_type` `size_bytes` `metadata_json`；下载留痕 |
| **computer_* 全部 10 张表** | — | **MISSING** |

**RLS 统一模式**（所有租户表一致，必须沿用）：

```sql
ALTER TABLE <t> ENABLE ROW LEVEL SECURITY;
ALTER TABLE <t> FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON <t>
  USING (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid)
  WITH CHECK (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid);
GRANT SELECT, INSERT, UPDATE, DELETE ON <t> TO ipx_app;
```

### 3.7 契约与治理

| 项 | 状态 | 位置 |
| --- | --- | --- |
| OpenAPI 快照 | EXISTS | `contracts/openapi/ipx-api-v1.json`；`scripts/export_openapi.py --check` 校验过期 |
| 事件契约 | EXISTS | `contracts/json-schema/event-envelope.v1.json`（`event_type` 模式 `^[a-z][a-z0-9]*\.[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*$`）；`execution-run-event.v1.schema.json`（43 个 `execution.*` 枚举 + `payload` 字段集，含 `requires_observation` `reason` `attempt` `next_attempt`） |
| 其他契约 | EXISTS | `skill-manifest.v1.json` `workflow-ir.v1.json` `cost-ledger.v1.json` `trace-span.v1.json` `harness-run-event.v1.json`；`contracts/asyncapi/ipx-events.v1.yaml` |
| 迁移治理 | EXISTS | `docs/architecture/migration-governance.md`（7 条规则 + 流程）；`docs/architecture/database-migration-registry.md`（登记模板）；`scripts/check_migration_integrity.py`；`tests/test_contracts.py::test_flyway_migrations_are_ordered_and_synced` |
| 迁移基线 | EXISTS | 磁盘 126 个迁移，最高 **V134**；pg 与 `services/identity-java/.../db/migration` 文件名与字节完全一致（已实测 `diff` 为空）；`services/api/database.py` `REQUIRED_SCHEMA_VERSION = 134`；已知空缺版本：V6～V12、V120 |
| Baseline v1 | EXISTS | `docs/governance/baseline-v1/README.md` — 冻结于 `d360f73`，四方签署（KG / Plugin / Migration / Security），已应用迁移不可修改、不执行 repair |
| 开源吸收流程 | EXISTS | `docs/architecture/open-source-absorption.md` §6 许可证登记表 + 「许可证审查→源码分析→核心能力提取→IPX 原生适配实现→测试验证」 |

### 3.8 前端外壳

| 能力 | 状态 | 位置 |
| --- | --- | --- |
| 五工作区导航 | EXISTS | `desktop/src/modes.ts`（`WORKSPACES`，含 `agent` 工作区：`agent-board` `tasks` `activity` `automations` `teams` `agent-command-center` `agent-timeline` `inbox` `approvals` `collaborations` `agent-internals`）；`desktop/src/app/shell/{Shell,Sidebar,CommandPalette,InspectorPanel,layout-store,useShellLayout}.tsx` |
| 设备页 | EXISTS | `desktop/src/app/pages/DevicesPage.tsx`（`hasComputerUse = deviceTools.some(t => t.name.startsWith("computer_"))`；已含「电脑操作」说明文案） |
| 审批页 | EXISTS | `desktop/src/app/pages/ApprovalsPage.tsx` |
| 现有页面 | EXISTS | `desktop/src/app/pages/` 下 47 个 `.tsx` 页面，含 `SkillsPage` `WorkflowsPage` `ToolsPage` `RunDetailPage` `AgentTimelinePage` `CostsPage` `HarnessesPage` |
| **computer-control 页面组** | **MISSING** | 无 `desktop/src/app/pages/computer-control/` |
| **PiP 悬浮窗** | **MISSING** | 无 always-on-top 窗口 |

### 3.9 测试与构建

| 项 | 状态 | 位置 |
| --- | --- | --- |
| Python 测试 | EXISTS | `tests/`（含 `test_device_gateway*.py` `test_devices_api.py` `test_device_presence.py` `test_contracts.py` `test_tool_selector.py` `test_step_recovery.py` `test_approval_resume.py`）；子目录 `unit/` `agent_runtime/` `agent_team_*/` `change_review/` `context_security/` `observability/` `fixtures/` |
| 桌面 E2E | EXISTS | `desktop/e2e/`（wdio；`specs/{browser,browser-task,security}`）；`desktop/e2e-macos/`（`scenarios/{redirect,ssrf,subresource}.mjs`） |
| Rust 测试 | EXISTS | `cd desktop/runtime && cargo test`；`cd desktop/src-tauri && cargo test` |
| Make 目标 | EXISTS | `unit`（`IPX_UNIT_ONLY=1 pytest tests/unit`）`contracts` `check` `rust` `e2e-smoke` `build-mcp-examples` |
| 端到端冒烟 | EXISTS | `scripts/device_gateway_smoke.py` |
| **tests/computer_control/** | **MISSING** | — |

## 4. 目标架构

```
┌─────────────────────────────────────────────────────────────────────────┐
│ IPX 服务端                                                              │
│                                                                          │
│  Agent Runtime ── Tool Registry ── Approval Gate ── Run/Trace ── Cost   │
│  (planner/orchestrator/durable)   (tool_definitions)  (tool_approvals)   │
│        │                                                                 │
│        │ transport='device'                                              │
│        ▼                                                                 │
│  services/computer_control/          ← CC 新增（Python 编排与领域层）      │
│    domain / session / observation / planner / executor / recorder /      │
│    workflow / integrations                                              │
│        │                                                                 │
│        ▼                                                                 │
│  Device Gateway (单实例)  ── WS /device/ws ── hello/invoke/result/ping    │
└─────────────────────────────────────────────────────────────────────────┘
                                    │  出站 WSS（rustls），服务端从不反向拨号
                                    ▼
┌─────────────────────────────────────────────────────────────────────────┐
│ 用户设备 · desktop/runtime (Rust)                                        │
│                                                                          │
│  computer/            ← CC 新增模块（与 computer_use.rs 同 crate）         │
│    permission.rs      权限检测/引导/撤销（CC-01）                          │
│    backend.rs         ComputerBackend trait + 坐标空间（CC-02）            │
│    capture.rs         截图采集（CC-02/03）                                 │
│    accessibility.rs   AX 树（从 computer_use.rs 迁移）                     │
│    input.rs           输入注入（从 computer_use.rs 迁移）                  │
│    recorder.rs        事件捕获（CC-07）                                    │
│    session.rs         设备侧会话（CC-04）                                  │
│    events.rs          设备事件上报                                         │
│                                                                          │
│  computer_use.rs      现有 2269 行实现，CC 期间保持可用，按模块渐进迁移      │
│  tools.rs / client.rs / protocol.rs   不变                                │
└─────────────────────────────────────────────────────────────────────────┘
                                    │
                                    ▼
┌─────────────────────────────────────────────────────────────────────────┐
│ Tauri 壳 (desktop/src-tauri) + React (desktop/src/app)                   │
│   shell/（五工作区，复用） + pages/computer-control/（CC-12 新增）         │
│   PiP 独立窗口（CC-11 新增，always-on-top）                               │
└─────────────────────────────────────────────────────────────────────────┘
```

### 4.1 Rust 目录决策（与 spec 目录树冲突，已确认）

spec 目录树写 `desktop/src-tauri/src/computer/`，但真实原生控制代码在**独立 crate** `desktop/runtime/src/`，且 `computer_use.rs` 已在该 crate 内。

**决策：CC 的 Rust 代码全部落在 `desktop/runtime/src/computer/`，不新建 `desktop/src-tauri/src/computer/`。**

理由：
- 满足 spec「不重复创建已有系统」的硬约束；新建 src-tauri 目录会产生两套原生控制代码。
- `desktop/runtime` 已具备设备通道、TLS、AX/CGEvent FFI 与 macOS 条件依赖，是原生能力的正确归属地。
- `src-tauri` 保持命令层与窗口层职责；PiP 窗口在 `src-tauri` 侧创建（窗口属于壳层），但采集/执行仍在 runtime。

`desktop/runtime/Cargo.toml` 需新增的依赖（当前**没有**）：截图采集（ScreenCaptureKit 或 CoreGraphics 图像）、图像编码（PNG/JPEG）、OCR（复用 `src-tauri` 已验证的 `objc2-vision` 组合，或在 runtime 侧引入）。

### 4.2 三种执行模式（沿用 spec）

| 模式 | 执行位置 | 现状 |
| --- | --- | --- |
| Local Computer | 本地 Rust | PARTIAL — 已有 `run_local_tool` Tauri 命令可本地试运行只读工具；computer_* 未接入本地直跑 |
| Remote Computer | Device Gateway | EXISTS — 完整可用 |
| Recorded Workflow | 本地或远程设备 | MISSING — 无 Recorder / DSL / Replay |

三种模式共用 Session、Action Schema、Policy、Run/Trace 与 Skill 系统。

## 5. 复用 / 新建边界表

| spec 阶段 | 复用（禁止重建） | 新建 |
| --- | --- | --- |
| CC-01 权限 | `computer_use.rs::require_accessibility` | `computer/permission.rs`：三类权限检测、撤销检测、系统设置引导、状态缓存（缓存不作授权依据） |
| CC-02 原生后端 | `computer_use.rs` 全部 AX/CGEvent 实现 | `computer/backend.rs`：`ComputerBackend` trait、`DisplayInfo`、`CoordinateSpace`、截图采集、Move/Drag/Wait |
| CC-03 观察 | `ui_tree` / `list_windows` / 快照机制 | Observation Bundle、截图存储、OCR 接入、元素索引、坐标统一映射、脱敏 |
| CC-04 会话 | `devices` / `device_capabilities` / `DeviceRegistry` / 单会话锁 | `computer_sessions` 表、Session Policy、Lease 与超时回收、服务端「单一输入控制者」约束 |
| CC-05 执行与安全 | `tool_definitions` / `agent_tool_bindings` / `tool_approvals` / `approval_gate` / `tool_policy` / `durable` | Action Schema 扩展、Action Validator、应用白名单、动作完成验证、紧急停止 |
| CC-06 Agent 闭环 | Agent Runtime 全套、Tool Registry、Run/Trace、Cost Ledger、Temporal | Observe→Plan→Act→Verify 循环、Prompt Builder、Action Parser、步骤/时间/成本预算 |
| CC-07 录制 | 设备通道、快照机制 | Recorder 引擎、事件捕获、脱敏、时间线、Recording Artifact |
| CC-08 编译 | `workflow-ir.v1.json` 契约形态 | Computer Workflow DSL、编译器、静态校验、可视化 |
| CC-09 技能 | `skill_definitions` / `skill_versions` / `agent_skill_bindings` / `skill-manifest.v1.json` | `computer_workflow` 技能类型、Manifest 扩展、发布审批、设备能力要求 |
| CC-10 重放 | Temporal、`workflow_runs`、快照机制 | Replay 引擎、语义重定位、前置校验、断点恢复 |
| CC-11 PiP | Tauri 窗口能力、SSE 事件流 | always-on-top 独立窗口、实时帧、暂停/恢复/停止/接管/交还 |
| CC-12 工作台 | `shell/` 五工作区、`modes.ts` 视图注册、现有 51 页面 | `pages/computer-control/` 页面组、PiP 入口 |
| CC-13 验收 | 现有测试基础设施 | `tests/computer_control/`（unit/integration/security/e2e） |
| CC-14 发布 | 现有构建与迁移流程 | 三平台构建、签名、权限声明、Release 报告 |

## 6. 关键技术风险（CC-00 已识别）

| 风险 | 说明 | 缓解 |
| --- | --- | --- |
| **帧大小上限** | `MAX_FRAME_BYTES = 2_000_000`（Rust 与 Python 两侧一致）。截图不可能走 `invoke`/`result` 帧 | 截图必须走对象存储（`artifacts` 表 + `object_key`），帧内只传引用与元数据；不得把图像 base64 塞进 JSON |
| **工具结果预算** | `IPX_TOOL_MAX_RESULT_BYTES` 默认 262144；runtime 侧 `Limits.max_bytes = 256 * 1024` | Observation Bundle 需分片或走 artifact 引用；`computer_ui_tree` 已有 `max_nodes ≤ 600` 预算机制可参照 |
| **网关单实例** | `registry.py` 明确：连接只存在于持有 WebSocket 的进程内，多副本会「设备在线却提示离线」 | CC 不得引入需要网关多副本的能力；Session Lease 若需跨进程，必须先解决粘性路由 |
| **无设备会话/租约** | 现有互斥只在设备进程内（`SessionState`），服务端无「同一设备单一输入控制者」约束 | CC-04 必须补服务端约束，否则多 Agent 可同时被网关派发到同一设备 |
| **Temporal 已集成但无 computer workflow** | `services/workflow_engine/workflow_dag.py` 的 `SUPPORTED` 仅 `{DATA_SET, DATA_COPY, DATA_MERGE, DATA_SUM, AGENT_QUERY}` | CC-08/CC-10 的 DSL 需独立定义，不得假设现有 DAG 引擎可直接承载桌面步骤 |
| **迁移版本分配** | 磁盘最大 V134，`database-migration-registry.md` 仍标 V134「可用」（与磁盘不一致），实际下一可用为 **V135** | 写迁移前先在 registry 登记 V135；必须同步 identity-java 镜像并更新 `REQUIRED_SCHEMA_VERSION` |
| **工作区状态** | 审计时工作区有未提交的 B3-07-04-05 改动；现已提交（`04e6467` B3-07-05）。`desktop/src/app/realtime/` 已纳入 Git | CC 提交仍应按路径精确暂存；不得使用 `git add -A`，避免把并行工作流改动混入 CC 提交 |
| **Windows/Linux 未实测** | 非 macOS 走 `agent-desktop` CLI；`docs/desktop-agent-cc-haha-adoption-guide.md` 检查表中「三平台分别实测」仍为未勾选 | CC-13 必须包含三平台实机验证，不得以编译通过代替 |

## 7. 相关文档

- [domain-model.md](domain-model.md) — 领域模型、状态机、10 张表
- [action-schema.md](action-schema.md) — Action Schema 与现有 7 工具的映射
- [api-contracts.md](api-contracts.md) — API 与事件契约
- [security-model.md](security-model.md) — 权限、租户、审批、攻击场景
- [workflow-dsl.md](workflow-dsl.md) — Computer Workflow DSL
- [dependency-analysis.md](dependency-analysis.md) — 开源项目与依赖分析
- [implementation-plan.md](implementation-plan.md) — CC-01～CC-14 依赖顺序与门禁
