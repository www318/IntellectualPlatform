# IPX Computer Control · API 与事件契约（CC-00）

> 依赖 [architecture.md](architecture.md)、[domain-model.md](domain-model.md)、[action-schema.md](action-schema.md)。
> **所有接口复用现有身份认证、租户隔离与授权机制**（`Depends(current_user)` + RLS）。
> 新增路由必须同步更新 OpenAPI 快照（`python3 scripts/export_openapi.py`），CI 用 `--check` 校验。

## 1. 现有 API（复用，不重建）

### 1.1 设备管理 — `services/api/routers/devices.py`

要求租户管理员角色（`require_admin`），每步写审计事件。

| Method | 路径 | 作用 |
| --- | --- | --- |
| POST | `/api/devices` | 注册设备并同时授权能力，返回一次设备令牌 |
| GET | `/api/devices` | 列表，附 `online` 与会话能力；`gateway` 字段区分「无设备在线」与「网关不可达」 |
| PATCH | `/api/devices/{id}` | 改名 / 改平台 / 改工作区 / `status=active\|revoked` |
| PUT | `/api/devices/{id}/capabilities` | 用完整集合覆盖授权，返回 `reconnect_required` |
| DELETE | `/api/devices/{id}` | 软吊销（`status='revoked'`），并让网关断开在线连接 |
| DELETE | `/api/devices/{id}/purge` | 彻底清除 |
| POST | `/api/devices/{id}/token` | 重新配对；已吊销返回 `409` |
| POST | `/api/devices/{id}/approve` | 批准配对 |
| POST | `/api/devices/{id}/reject` | 拒绝配对 |
| GET | `/api/devices/{id}/requests` | 调用明细（`limit ≤ 200`，可按 `status` 过滤） |
| POST | `/api/devices/{id}/tool-catalog` | 设备上报本地 MCP 目录 |
| GET | `/api/devices/{id}/tool-catalog` | 读取目录 |

**CC 复用这些接口，不新建 `/api/computer-control/devices`。** spec 提出的设备 API 与现有接口功能重叠，新建会造成两套设备注册路径。

**CC 仅需新增：**

| Method | 路径 | 作用 |
| --- | --- | --- |
| GET | `/api/devices/{id}/permissions` | 读取设备上报的 OS 权限快照（`devices.permission_snapshot_json`） |
| POST | `/api/devices/{id}/permissions/refresh` | 请求设备重新检测并上报权限 |

### 1.2 Run 事件 — `services/api/routers/runs.py`

```
GET /api/runs/{run_id}/events?after=<int>&limit=<1..500>&format=sse|json
Header: Last-Event-ID: <sequence>
```

- `format=json` 返回 `{run_id, status, events, next_after, terminal}`
- `format=sse` 返回 `text/event-stream`，帧格式 `id: <aggregate_version>\nevent: <event_type>\ndata: <json>\n\n`
- `TERMINAL = {succeeded, failed, cancelled}` 时流结束
- `HEARTBEAT_SECONDS = 15.0`（`: keep-alive` 注释帧）、`POLL_SECONDS = 0.5`
- 响应头：`Cache-Control: no-cache, no-transform`、`Connection: keep-alive`、`X-Accel-Buffering: no`

**CC 复用此接口，不新建 `/sessions/{id}/events`。** spec 提出的 SSE 端点与现有实现功能重叠；Computer Session 的事件就是其关联 `run_id` 的事件。

### 1.3 设备网关内部接口 — `services/device_gateway/server.py`

| Method | 路径 | 鉴权 |
| --- | --- | --- |
| WS | `/device/ws` | `hello.token` = `device_token(tenant, device)` |
| POST | `/internal/invoke` | `X-IPX-Internal` |
| POST | `/internal/forward` | `X-IPX-Internal` |
| GET | `/internal/devices?tenant_id=` | `X-IPX-Internal` |
| POST | `/internal/devices/{id}/disconnect?tenant_id=` | `X-IPX-Internal` |
| GET | `/health` | 无 |

### 1.4 技能 — `services/api/routers/skills.py`

`GET/POST /api/skills`、`GET /api/skills/{id}`、`GET /api/skills/{id}/versions`、`PATCH /api/skills/{id}`、`POST /api/skills/{id}/rollback`、`POST /api/skills/import`、`POST /api/skills/preview`、`DELETE /api/skills/{id}`、`POST /api/skills/package/preview`、`POST /api/skills/package/import`。

**CC 复用这些接口发布 computer_workflow 技能，不新建技能 API。**

## 2. 新增 API：`/api/computer-control`

前缀与 spec 一致。**仅包含现有接口未覆盖的能力。**

### 2.1 会话

| Method | 路径 | 功能 | 备注 |
| --- | --- | --- | --- |
| POST | `/api/computer-control/sessions` | 创建会话 | 需 `device_id`、`mode`、`policy`；返回 `session_id` 与关联 `run_id` |
| GET | `/api/computer-control/sessions` | 会话列表 | 支持 `device_id` `status` `limit` 过滤 |
| GET | `/api/computer-control/sessions/{id}` | 会话详情 | 含 `controller`、`lease_expires_at`、`policy` |
| POST | `/api/computer-control/sessions/{id}/start` | 启动 | `CREATED`→`CONNECTING`→`READY` |
| POST | `/api/computer-control/sessions/{id}/pause` | 暂停 | `RUNNING`→`PAUSED`；停止派发新动作 |
| POST | `/api/computer-control/sessions/{id}/resume` | 恢复 | `PAUSED`→`RUNNING` |
| POST | `/api/computer-control/sessions/{id}/cancel` | 取消 | →`CANCELLED`；**必须**调用设备侧 `cancel_pending()` 并释放输入状态 |
| POST | `/api/computer-control/sessions/{id}/takeover` | 用户接管 | `controller='user'`；Agent 停止自动输入 |
| POST | `/api/computer-control/sessions/{id}/handback` | 交还控制权 | `controller='agent'`；**Agent 必须重新观察**后才能继续 |
| GET | `/api/computer-control/sessions/{id}/events` | 会话事件 | **重定向到** `/api/runs/{run_id}/events`，不新建事件流 |

**幂等性：** `pause` / `resume` / `cancel` 必须幂等。重复 `cancel` 返回当前状态，不报错。

**状态守卫：** 非法状态转移返回 `409 Conflict` 并说明当前状态。

### 2.2 观察与动作

| Method | 路径 | 功能 |
| --- | --- | --- |
| GET | `/api/computer-control/sessions/{id}/observations` | 观察历史（分页） |
| GET | `/api/computer-control/sessions/{id}/observations/latest` | 最新观察 |
| GET | `/api/computer-control/sessions/{id}/observations/{oid}` | 单条观察（含截图预签名 URL） |
| POST | `/api/computer-control/sessions/{id}/observations` | 提交观察（设备侧上报用） |
| GET | `/api/computer-control/sessions/{id}/actions` | 动作历史（分页） |
| GET | `/api/computer-control/sessions/{id}/actions/{aid}` | 动作详情（含截图、参数、结果、验证、Run Trace 链接） |
| POST | `/api/computer-control/sessions/{id}/actions` | 提交动作 |

**关于 `POST /actions`：** 这是统一控制入口，**实际设备执行必须通过已授权的 Device Gateway**，HTTP 请求不得绕过设备会话。实现上必须：

1. 校验 `computer_sessions.status` 允许该动作
2. 校验 `tool_definitions` schema
3. 走 `approval_gate.needs_approval`；需要审批则创建 `tool_approvals` 并返回 `202 Accepted` + `approval_id`
4. 审批通过后经 `device_tools.call_device_tool(device_id=...)` 定向投递
5. 写入 `computer_actions` + `device_requests` + `run_events`

### 2.3 录制

| Method | 路径 | 功能 |
| --- | --- | --- |
| POST | `/api/computer-control/recordings` | 开始录制 |
| POST | `/api/computer-control/recordings/{id}/pause` | 暂停 |
| POST | `/api/computer-control/recordings/{id}/resume` | 继续 |
| POST | `/api/computer-control/recordings/{id}/stop` | 停止 |
| DELETE | `/api/computer-control/recordings/{id}` | 删除（用户可删） |
| GET | `/api/computer-control/recordings/{id}` | 详情 |
| GET | `/api/computer-control/recordings/{id}/timeline` | 时间线（分页） |
| POST | `/api/computer-control/recordings/{id}/compile` | 编译为 Workflow DSL |

### 2.4 工作流

| Method | 路径 | 功能 |
| --- | --- | --- |
| POST | `/api/computer-control/workflows` | 创建工作流 |
| GET | `/api/computer-control/workflows` | 列表 |
| GET | `/api/computer-control/workflows/{id}` | 详情 |
| POST | `/api/computer-control/workflows/{id}/versions` | 创建版本（不可变） |
| GET | `/api/computer-control/workflows/{id}/versions/{v}` | 版本详情 |
| POST | `/api/computer-control/workflows/{id}/publish` | 发布为 Skill（写 `skill_definitions` + `skill_versions`） |
| POST | `/api/computer-control/workflows/{id}/execute` | 执行（创建 `computer_workflow_runs` + `execution_runs`） |
| GET | `/api/computer-control/workflow-runs/{id}` | 执行详情 |

**发布约束：** `publish` 必须调用现有 Skill Registry（`skill_definitions` / `skill_versions` / `agent_skill_bindings`），**不得**独立创建 Agent 可见的技能数据源。

### 2.5 通用约定

| 项 | 约定 |
| --- | --- |
| 认证 | `Depends(current_user)`；沿用现有 refresh token 续期 |
| 租户隔离 | RLS（`app.tenant_id`）+ 代码层 `(tenant_id, id)` 复合外键 |
| 分页 | `limit` + `after`/`cursor`；`limit` 上限与现有接口一致（列表 ≤ 200，事件 ≤ 500） |
| 错误 | 沿用 FastAPI `HTTPException` + `detail`；`404` 不存在、`403` 无权限、`409` 状态冲突、`422` 参数校验 |
| 幂等 | 状态转移类接口幂等；动作提交携带 `idempotency_key` |
| 契约 | 新增路由后必须 `python3 scripts/export_openapi.py` 更新 `contracts/openapi/ipx-api-v1.json` |

## 3. 事件契约

### 3.1 现有事件机制（复用）

- 持久化：`services/api/execution_events.py::append_run_event` — 序号来自 `UPDATE execution_runs SET next_sequence=next_sequence+1 RETURNING next_sequence`；写入 `run_events` 时 `ON CONFLICT (tenant_id, run_id, sequence) DO NOTHING`
- 白名单：`PERSISTED` 集合（不在集合内的 `type` 直接跳过，返回 `None`）
- 映射：`map_event(event, run_id, sequence, kind)` → `(event_type, status, index_status, payload)`
- 终态保护：终态 run 不被迟到事件拖回非终态
- 追踪：`_project_trace_span()` 写 `trace_id` / `span_id`
- **失败不阻塞执行**：事件写入失败只记日志，不让执行失败

**CC 必须复用此机制，不新建事件表或事件流。**

### 3.2 事件信封（现有，不可改）

来源：`contracts/json-schema/event-envelope.v1.json`

```json
{
  "event_id": "uuid",
  "event_type": "execution.step.started",
  "tenant_id": "uuid",
  "source": "ipx.execution",
  "aggregate_id": "<run_id>",
  "aggregate_version": 105,
  "correlation_id": "...",
  "causation_id": "...",
  "schema_version": 1,
  "occurred_at": "2026-12-05T12:00:00Z",
  "payload": {}
}
```

`event_type` 必须匹配 `^[a-z][a-z0-9]*\.[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*$`。
幂等键：`tenant_id + event_type + aggregate_id + aggregate_version`。

### 3.3 spec 提出的 `computer.*` 事件 → 映射到现有 `execution.*`

**决策：不新增 `computer.*` 事件命名空间。** 理由：

1. `contracts/json-schema/execution-run-event.v1.schema.json` 的 `event_type` 是**封闭 enum**（43 个 `execution.*` 值），新增命名空间需要改契约并同步 `PERSISTED` + `map_event`。
2. 现有 `execution.step.*` / `execution.tool.*` / `execution.approval.*` 已能表达 CC 的全部生命周期。
3. 现有 `CAPABILITY_EVENT_ALIASES` 已建立「对外命名 → 现行事件名」的映射层，新增命名空间会形成第二条映射路径（违反「多路径实现会累积隐性维护负担」的既有教训）。

| spec 事件 | 映射到现有事件 | payload 关键字段 |
| --- | --- | --- |
| `computer.device.connected` | `execution.harness.started`（`harness_kind='device'`） | `device_id` `platform` `capabilities` |
| `computer.device.disconnected` | `execution.step.recovery`（`reason='observe_before_retry'`） | `device_id` `detail` |
| `computer.session.created` | `execution.run.queued` | `session_id` `device_id` `mode` |
| `computer.session.started` | `execution.run.started` | `session_id` |
| `computer.session.paused` | `execution.step.skipped`（`detail='session_paused'`） | `session_id` |
| `computer.session.resumed` | `execution.step.started` | `session_id` |
| `computer.session.interrupted` | `execution.step.recovery`（`requires_observation=true`） | `session_id` `reason` |
| `computer.session.completed` | `execution.run.succeeded` | `session_id` `verification` |
| `computer.observation.created` | `execution.step.verification` | `observation_id` `snapshot_id` `artifact_id` |
| `computer.action.proposed` | `execution.plan.created` | `action_id` `action_type` `target` |
| `computer.action.approval_required` | `execution.approval.requested` | `action_id` `approval_id` `risk_level` |
| `computer.action.approved` | `execution.approval.resolved` | `action_id` `approval_id` `decision='approved'` |
| `computer.action.rejected` | `execution.approval.resolved` | `action_id` `approval_id` `decision='rejected'` |
| `computer.action.started` | `execution.tool.started` | `action_id` `tool` `arguments_sha256` |
| `computer.action.completed` | `execution.tool.succeeded` | `action_id` `tool` `verification` |
| `computer.action.failed` | `execution.tool.failed` | `action_id` `tool` `error` |
| `computer.recording.started` | `execution.step.started`（`detail='recording'`） | `recording_id` |
| `computer.recording.step` | `execution.step.diff` | `recording_id` `sequence` `event_type` |
| `computer.recording.completed` | `execution.step.succeeded` | `recording_id` `step_count` |
| `computer.workflow.compiled` | `execution.artifact.created` | `workflow_id` `version` `artifact_id` |
| `computer.workflow.published` | `execution.step.succeeded`（`detail='workflow_published'`） | `workflow_id` `skill_id` `version` |
| `computer.workflow.execution.started` | `execution.run.started`（`run_kind='computer'`） | `workflow_run_id` `workflow_version_id` |
| `computer.workflow.execution.completed` | `execution.run.succeeded` | `workflow_run_id` `result` |

**如需对外保留 `computer.*` 命名**，走现有 `CAPABILITY_EVENT_ALIASES` 机制添加别名，不新增持久化事件名。

### 3.4 现有 `payload` 字段可直接复用

`execution-run-event.v1.schema.json` 的 `payload` 已含 CC 需要的字段：

| 字段 | 用途 |
| --- | --- |
| `requires_observation` | true 表示动作可能已投递，恢复前必须先重新观察，**禁止自动重放** |
| `reason` | `retry`（可安全重放）或 `observe_before_retry`（结果未知，先观察） |
| `attempt` / `next_attempt` / `max_attempts` / `delay_ms` | 恢复事件 |
| `step_id` / `node_id` / `tool` | 步骤与工具标识 |
| `approval_id` | 审批关联 |
| `artifact_ids` | 截图与产物引用 |
| `latency_ms` / `prompt_tokens` / `completion_tokens` / `cost_usd` | 成本归集 |
| `trace_id` / `span_id` / `parent_span_id` | 追踪 |
| `attributes` | 扩展字段；**不得放入密钥、原始文档全文或模型完整提示词** |

**CC 新增字段建议放入 `payload.attributes`**，并在契约中登记：
`session_id` `device_id` `action_id` `action_type` `observation_id` `snapshot_id` `workflow_id` `workflow_version` `recording_id` `verification_status` `controller`。

### 3.5 需同步修改的现有代码

| 文件 | 修改 |
| --- | --- |
| `contracts/json-schema/execution-run-event.v1.schema.json` | `payload.run_kind` enum 加入 `computer`；`attributes` 字段登记 CC 扩展键 |
| `services/api/execution_events.py` | `RUN_KINDS` 加入 `computer`；`PERSISTED` 按需补充；`map_event` 处理 CC 事件 |
| `deployments/postgres/migrations/Vxxx` | `execution_runs.kind` CHECK 加入 `computer` |
| `contracts/openapi/ipx-api-v1.json` | `python3 scripts/export_openapi.py` 重新导出 |

**硬约束：** 事件必须先持久化再通过 SSE 推送；断线重连按 `sequence`（`aggregate_version`）恢复；**不得**只在进程内存保存事件。

## 4. 设备通道协议（现有，不改）

来源：`services/device_gateway/protocol.py` + `desktop/runtime/src/protocol.rs`（一一对应）。

| 方向 | type | 关键字段 |
| --- | --- | --- |
| 设备 → 服务端 | `hello` | `tenant` `device_id` `token` `workspace` `platform` `capabilities` `features` |
| 服务端 → 设备 | `hello_ok` | `device_id` `capabilities`（授权交集）`features` |
| 服务端 → 设备 | `hello_rejected` | `reason` |
| 服务端 → 设备 | `invoke` | `request_id` `tool` `arguments` `deadline_ms` `route?` |
| 设备 → 服务端 | `result` | `request_id` `ok` `result` \| `error` `elapsed_ms` |
| 设备 → 服务端 | `catalog` | `revision` `services` |
| 服务端 → 设备 | `catalog_ok` / `catalog_rejected` | — |
| 双向 | `ping` / `pong` | — |

- 单帧上限 `MAX_FRAME_BYTES = 2_000_000`（两侧一致）
- 关闭码：`4408` 握手超时、`4400` 帧解码失败、`4403` 令牌/状态/能力不通过
- 能力交集：`capabilities = announced & granted`，为空即拒绝握手
- 重连：设备侧 `backoff_seconds(attempt)` 1/2/4/…/30s，握手成功后重置；同一设备重连时旧连接 `fail_pending("device reconnected")`

### 4.1 CC 需要新增的帧（谨慎）

**优先不新增帧。** 现有 `invoke`/`result` 已能承载全部 CC 动作。

若截图上传必须走设备通道（而非设备直传对象存储），才需要新增帧类型，且必须：

1. 两侧同时实现（`protocol.py` + `protocol.rs`）
2. 保持 `MAX_FRAME_BYTES` 上限不变
3. 旧客户端遇到未知帧类型不得断开连接（`protocol.rs` 已刻意手写解析以容忍新字段）

**推荐方案：设备直传对象存储**，帧内只传 `artifact_ref` + `sha256` + `size_bytes`。避免新增帧与突破帧大小上限。

## 5. 设备侧 Tauri 命令（现有 + CC 新增）

现有（`desktop/src-tauri/src/lib.rs` `generate_handler!`）：`runtime_status` `start_runtime` `stop_runtime` `runtime_agent_status` `install_runtime_agent` `uninstall_runtime_agent` `run_local_tool` `read_backup_text` `revert_local_file` `default_workspace` `mcp_local_*` `runtime_publish_catalog` `secure_store_*` `im::*` `workspace::*` `terminal::*`。

**CC 新增命令（`desktop/src-tauri/src/computer/` 或 `lib.rs`）：**

| 命令 | 用途 |
| --- | --- |
| `computer_permissions` | 读取三类 OS 权限状态 |
| `computer_request_permission` | 触发系统授权弹窗 |
| `computer_open_settings` | 跳转系统设置对应面板 |
| `computer_start_recording` / `computer_stop_recording` | 录制控制 |
| `computer_open_pip` / `computer_close_pip` | PiP 窗口（CC-11） |
| `computer_pip_set_frame` | PiP 帧更新（事件驱动，非命令） |

**约束：** 前端不得直接持有任意文件系统访问权限；所有系统级操作经 Rust 层并做权限校验。
