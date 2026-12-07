# E2E-07-HARNESS-00 只读审计

> 阶段：Phase 0（只读审计）。本文件不改变任何运行时行为，也不开启当前被阻断的
> 外部工具执行能力。所有结论均来自代码阅读与现有测试，未修改生产代码、迁移或 CI。

## 1. 审计范围与方法

- 目标：判断在现有外部 Harness 协议与进程隔离能力下，能否安全地实现「执行前工具代理」。
- 范围：
  - 外部 Harness 运行时与协议：`services/agent_runtime/external.py`
  - Agent 侧外部运行入口：`services/api/routers/agent.py`（`_execute_external_run` 等）
  - 可复用的受控执行链路：`services/agent_runtime/execution.py`、`approval_gate.py`、
    `files_scope.py`、`device_tools.py`、`mcp_gateway.py`、`tool_policy.py`
  - Harness 注册与能力模型：`services/agent_runtime/harness.py`、
    `services/api/routers/harnesses.py`、迁移 `V047` / `V053`
  - 现有测试：`tests/test_external_harness.py`、`tests/test_harness_api.py`
- 方法：静态阅读 + 现有测试语义核对；未启动外部进程、未执行写操作。

## 2. 现状架构

### 2.1 启动方式

`run_external_harness(...)`（`external.py`）通过
`asyncio.create_subprocess_exec(*command, cwd=workspace_dir, env=env,
stdin/stdout/stderr=PIPE, start_new_session=True)` 启动子进程：

- `cwd` 固定为本次 Agent 的 workspace；
- `env` 只包含 `_BASE_ENV`（`PATH/HOME/LANG/LC_ALL/TMPDIR/TEMP/TMP/SHELL/USER`）
  与 `config.env` 中显式列出的**变量名**，再注入 `IPX_RUN_ID/IPX_TENANT_ID/
  IPX_AGENT_ID/IPX_PERMISSION_MODE`；
- 没有密码或密钥自动转发；
- 超时由 `asyncio.wait_for` 控制，超时/退出异常时通过 `os.killpg(... SIGTERM→SIGKILL)`
  终止整个进程组。

### 2.2 两种协议

| 协议 | 形态 | 事件/方法 |
|------|------|-----------|
| `ipx-jsonl` | stdin 写入一条 `run`，stdout 逐行 JSON | `message` / `tool_call` / `tool_result` / `usage` / `final` / `error` |
| `acp` | JSON-RPC over newline-delimited JSON | `initialize` → `session/new` → `session/prompt`；更新为 `session/update`；权限为 `session/request_permission` |

### 2.3 工具事件如何进入平台

- `ipx-jsonl` 收到外部 `tool_call` 后，`_RunState.tool_started` 发出
  `tool_call_started`；收到 `tool_result` 后发 `tool_call_finished`。
- ACP 收到 `sessionUpdate: tool_call` 后同样映射为 `tool_call_started`；
  `tool_call_update` 映射为 `tool_call_finished`。
- 也就是说：**平台收到的是 Harness 已经决定（甚至已经执行）工具调用之后的信号**，
  不是执行前的同步请求。

### 2.4 当前安全处理（刻意 fail-closed）

`services/api/routers/agent.py` 的 `_execute_external_run` 对 `tool_call_started`
一律阻断：产生 `tool_call.out_of_policy` 事件、写审计 `tool_call.blocked`，并以
HTTP 502 终止运行。原因写在代码注释中：外部进程里的原生工具无法经过 IPX 的权限、
审批与参数门禁。

ACP 的 `session/request_permission` 是目前唯一接近「执行前」的协议钩子，但
`_handle_server_request` 只做留痕（发出 `acp_permission_request`），随后立即回复
`{"outcome": {"outcome": "cancelled"}}`，因为子进程会话内无法同步等待人工审批。

## 3. 能力矩阵

| 能力 | ipx-jsonl | acp | 说明 |
|------|-----------|-----|------|
| 执行前工具请求 | 否 | 部分（`session/request_permission`） | JSONL 只有执行中/执行后的 `tool_call` |
| 同步审批回传 | 否 | 否（当前固定 cancelled） | 无 request/response 与恢复通道 |
| 工具结果注入 | 否（Harness 自行处理） | 否（仅取消） | 平台无法把代理执行结果写回子进程 |
| 环境变量白名单 | 是 | 是 | `_BASE_ENV` + `config.env` 变量名 |
| cwd 限定 | 是（workspace） | 是（workspace） | 仅约定，不是文件系统隔离 |
| 进程组强杀 | 是（POSIX） | 是（POSIX） | `start_new_session` + `killpg` |
| 超时/心跳 | 是 | 是 | 1–3600 秒，心跳超时 1–3600 秒 |
| 网络隔离 | 否 | 否 | 未设置任何网络限制 |
| 文件系统隔离 | 否 | 否 | 绝对路径仍可访问 workspace 之外 |
| CPU/内存/进程数限制 | 否 | 否 | 未使用 rlimit / cgroup / job object |
| OS 级沙箱 | 否 | 否 | 尚无 sandbox-exec / bwrap / firejail |

结论：`HarnessCapabilities.sandbox` 目前只是**声明位**（`harness.py` 中的
`HarnessCapabilities`），没有对应的系统级实现。外部 Harness 的真实隔离边界是
「环境变量白名单 + cwd 约定 + 进程组终止」，不是安全沙箱。

## 4. 威胁模型（当前状态）

| 编号 | 威胁 | 现有缓解 | 缺口 |
|------|------|----------|------|
| T1 | Harness 自行执行工具/系统调用，绕过 Tool Gateway | 首次 `tool_call` fail-closed（502 + 审计） | 不发出 `tool_call` 的副作用无法被平台感知；需要 OS 沙箱 |
| T2 | 读取/外传宿主敏感文件或环境变量 | env 白名单；cwd 约定 | 无文件系统隔离、无网络限制；`HOME` 仍可见 |
| T3 | 绕过审批执行写操作 | 阻断 `tool_call_started`；ACP 权限请求回 cancelled | 无执行前同步审批通道 |
| T4 | 伪造工具结果/步骤状态 | 事件与步骤落库 | `tool_result` 由 Harness 自报，缺少代理执行来源证明 |
| T5 | 资源耗尽（内存/CPU/进程数） | 超时 + 进程组强杀 | 无内存/CPU/PID/文件大小限制 |
| T6 | 路径逃逸 | cwd 指向 workspace | 绝对路径与 `..` 未被 OS 层阻止 |
| T7 | 协议洪泛/非法行 | 行长度上限、非法行计数、stderr 截断 | 无总输出量配额（仅单行限制） |
| T8 | 审计缺失 | 阻断事件 + `tool_call.blocked` | 未代理执行时的成功/失败来源仍由 Harness 自述 |

## 5. 可复用的受控执行链路

若未来实现 Broker，应复用而不另建第二套权限系统：

- **唯一执行入口**：`execution.make_executor(...)` 返回的 `execute(step, arguments)`。
  它已经统一处理：工具可见性、`read_only` 拒绝、审批门、Plugin 前后置、MCP/设备/目录
  路由、Files Scope/Worktree 校验、设备调用同步转发。
- **审批**：`approval_gate` 负责暂停；`tool_approvals` 与 `snapshot_digest` 绑定参数，
  防止「批 A 跑 B」。
- **文件边界**：`files_scope.authorize(...)` 与 `record_decision(...)`。
- **设备**：`device_tools.call_device_tool(..., execution_context=...)`。
- **远程 MCP**：`mcp_gateway.call_remote_tool(...)`。
- **脱敏**：`redaction.redact_json`。
- **工具语义**：`tool_policy.policy_for(...)` 的只读/可重试/资源占用分类。

关键约束：`execution_context` 需要 `worktree_id / files_scope / task_id / device_id /
requires_worktree` 等键；设备 `local_run_command` 在受限 Worktree 下被禁用；远程 MCP
在 `requires_worktree` 时会被拒绝。

## 6. 注册与能力契约现状

- Harness 记录字段：`kind`、`version`、`capabilities`、`config_json`、启用状态、
  默认模型 Profile 等（`V047`、`V053`）。
- `config` 校验（`harnesses.py`）：
  - `command` 必填、≤64 项、总长 ≤8192、每项 1–1024 字符；
  - `protocol` 仅 `ipx-jsonl` / `acp`；
  - `timeout_seconds`、`heartbeat_timeout_seconds` 为 1–3600；
  - `env` 仅变量名，最多 32 项，不允许值；
  - `native` Harness 不接受运行配置。
- `capabilities` 由 adapter 默认值 + 实例级 `harness_capabilities` 覆盖，当前包含：
  `streaming / interrupt / resume / tools / usage_reporting / approval / heartbeat /
  checkpoint / sandbox`。
- 缺少的契约字段（建议在后续阶段评估）：
  - `native_tools_disabled` 或等价的「禁止原生工具」声明；
  - 工具代理协议版本（如 `tool-proxy-v1`）；
  - 每个 Harness 的最大输出量、允许的路径根、网络策略。

## 7. 测试覆盖

- `tests/test_external_harness.py`
  - 外部超时：API 返回 504，运行记录失败/超时；
  - 原生工具 fail-closed：`tool_call` 后 502、`agent_runs.status=failed`、
    审计 `tool_call.blocked`、无 `execution.tool.started`；
  - `permission_mode=read_only`：创建 run 前即拒绝。
- `tests/test_harness_api.py`
  - 外部 Harness 成功运行只包含 message/usage/final，不产生工具步骤；
  - 配置校验与 Harness 注册/更新。
- `tests/test_mcp_hub_e2e.py` 覆盖租户自建 Agent 的 MCP 工具绑定与调用。

## 8. 结论与阶段建议（本轮不实施）

**结论**：以现有协议，平台无法在执行前拦截并代理外部 Harness 的工具调用；ACP 的
`session/request_permission` 是可扩展的入口，但当前被固定为 cancelled。进程侧只有
「环境白名单 + cwd + 进程组终止」，没有可依赖的 OS 沙箱。因此当前 fail-closed 是
正确且必要的默认行为。

建议的后续阶段（需单独授权，不在本轮执行）：

1. **契约阶段**：在 Harness capability 中增加「禁止原生工具 / 代理协议版本 / 路径根 /
   网络策略」字段，配套向前迁移与校验。
2. **ACP 代理阶段**：把 `session/request_permission` 改为可暂停的异步审批：
   保存 request id、等待人工决策、把批准后的执行结果写回 `session/prompt` 会话；
   仅对声明支持代理的 ACP Harness 开启。
3. **JSONL 扩展阶段**：新增 `tool_request` / `tool_response` 请求-响应对，带
   `request_id` 与超时；未声明支持的 Harness 继续 fail-closed。
4. **隔离阶段**：在启用任何代理前，补齐 macOS `sandbox-exec` 与 Linux
   `bubblewrap/firejail` 级别的文件系统/网络/资源限制，并把「沙箱可用」作为开启前提。
5. **灰度阶段**：按 Harness 维度 opt-in，保留全局 kill switch 与完整审计。

## 9. 审计边界声明

- 本文件不修改任何业务代码、数据库迁移或 CI 配置。
- 现有 `tool_call_started` fail-closed 行为保持不变。
- 唯一随本文件提交的额外改动，是把
  `docs/engineering/ci-full-stabilization.md` 第 7 节的绿色 Run 引用更新为最终
  Run `47779538604`。
