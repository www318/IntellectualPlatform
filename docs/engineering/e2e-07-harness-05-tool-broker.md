# E2E-07 HARNESS-05：Controlled Tool Broker

> 状态：已完成（只读闭环，默认关闭）
>
> 基线：HEAD `149b933`，CI Run `47815263291`（12/12 success）
>
> 上游：[e2e-07-harness-04-tool-protocol.md](./e2e-07-harness-04-tool-protocol.md)
>
> 后续：[e2e-07-harness-06-approval-lifecycle.md](./e2e-07-harness-06-approval-lifecycle.md)

## 1. 目标与结论

HARNESS-05 把外部 Harness 的 `tool_request` 接入 IPX 已有的受控执行器：

```text
Harness --tool_request--> Tool Broker --make_executor--> 现有权限/执行链路
Harness <--tool_response-- Tool Broker <--result-------- Workspace Store
```

Broker 是适配层，不是第二套权限系统。它不做自己的工具注册表，也不绕过
Tool Policy、Agent 绑定、审批门、Files Scope 或 durable 账本。

本阶段只开放两个明确无副作用的 LOW 风险内置工具：

- `workspace_read`
- `workspace_list`

`controlled_tool_execution` **仍为 false**。本阶段是管理员显式开启的只读闭环，
不是对外宣称的通用工具能力。

## 2. 启用条件（全部满足才可能执行）

| 条件 | 默认 | 说明 |
| --- | --- | --- |
| `IPX_ENABLE_HARNESS_TOOL_BROKER` | 关闭 | 管理员显式开启；生产保持关闭 |
| 全局 kill switch `IPX_DISABLE_HARNESS_TOOL_PROXY` | 未开启 | 任一时刻可立即停用 |
| Harness `enabled` | 是 | 服务端记录 |
| `verify_capabilities().isolation_ready` | false | 五项隔离全部通过服务端探测 |
| 本次 Run 实际 `isolated` | 依环境 | 不信缓存 probe；无隔离的 Run 一律拒绝 |
| Harness 声明 `ipx-tool-proxy-v1` | 否 | 未声明时通道本身不建立 |
| Tenant policy / Run authorization | 拒绝 | 由 `allowed_tools` 与服务端上下文约束 |

缺少任一项 → `denied`，不存在自动降级或部分放行。

## 3. 可信上下文

`BrokerRunContext` 只由服务端当前 Run 构造：

`tenant_id`、`user_id`、`agent_id`、`run_id`、`project_id`、`task_id`、
`device_id`、`worktree_id`、`files_scope`、`allowed_tools`、
`permission_mode`、`requires_worktree`。

`ipx-tool-proxy-v1` 在契约层已拒绝 Harness 携带这些字段；Broker 不再从请求
JSON 反序列化任何身份或授权信息。

## 4. 授权顺序

对每个请求依次检查：

1. 重复 `request_id` → `tool_proxy.duplicate_request`
2. 单 Run 请求数上限（64）→ `tool_proxy.request_limit`
3. Run 已取消 → `tool_proxy.run_cancelled`
4. 请求自带 `cancelled` → `status=cancelled`
5. Broker 未启用 → `tool_proxy.not_enabled`
6. 本次 Run 未隔离 → `tool_proxy.isolation_not_established`
7. 工具不在只读白名单 → `tool_proxy.tool_not_allowed`
8. 工具不在 Run 的 `allowed_tools` → `tool_proxy.tool_not_bound`
9. 工具不存在/未启用 → `tool_proxy.tool_not_found`
10. 未绑定到当前 Agent → `tool_proxy.tool_not_bound`
11. 风险级别不是 LOW → `tool_proxy.tool_not_allowed`
12. transport 不是 `builtin` → `tool_proxy.transport_not_allowed`
13. 需要审批 → `tool_proxy.approval_required`（HARNESS-06 之前不自动批准）
14. 参数 schema 不通过 → `tool_proxy.invalid_arguments`

只有全部通过才进入执行。

## 5. 执行链路

Broker 的 `_dispatch` 为每次调用：

1. 打开独立的租户数据库事务；
2. 构造 `make_executor(..., permission_mode=mode, execution_context=...)`；
3. 用 `durable_executor` 包装，写入 `agent_tool_executions` 幂等账本；
4. 调用现有 `builtin` 实现（`workspace_store.read_file/list_files`）；
5. 关闭事务，返回结果。

因此：

- Tool Policy、Agent 绑定和只读模式仍由 `make_executor` 判定；
- 执行记录与 native 工具共用同一张账本；
- 成功结果记录为 `SUCCEEDED`，只读工具失败时按 `REPLAY_SAFE_TOOLS` 释放 claim；
- 不新建 Tool Gateway，不复制权限判断。

## 6. 响应语义

| 场景 | status | error.code |
| --- | --- | --- |
| 成功 | `succeeded` | — |
| 策略/绑定/Scope 拒绝 | `denied` | `tool_proxy.policy_denied` 等 |
| 需审批 | `denied` | `tool_proxy.approval_required` |
| 执行超时 | `timed_out` | `tool_proxy.execution_timeout` |
| 未知结果 | `failed` | `tool_proxy.uncertain`（`retryable=false`） |
| 结果超限 | `failed` | `tool_proxy.result_too_large` |
| 内部异常 | `failed` | `tool_proxy.execution_failed`（不泄露堆栈） |

`uncertain` 在 `ipx-tool-proxy-v1` 中没有独立状态，因此映射为
`failed + tool_proxy.uncertain`，并强制不可重试，避免外部 Harness 把未知副作用
当成可安全重放的失败。

所有结果：

- 与原 `request_id` 关联；
- 经 `redact_json` 屏蔽敏感键；
- 限制在 256 KiB；
- 不返回内部异常文本或凭据。

## 7. 审计

- `tool_proxy.requested`：记录 run、request_id、工具名；
- `tool_proxy.<status>`：记录结果状态与错误码；
- `agent_tool_executions`：由 durable 账本记录真实执行；
- `agent_run_steps`：外部 Runtime 结束后的步骤汇总逻辑保持不变。

拒绝的请求不会生成成功的工具执行记录。

## 8. 测试

`tests/test_harness_tool_broker.py`（21 项）：

- 白名单、Run 授权、未绑定、不存在、风险级别、transport、审批、schema；
- 未启用、未隔离、取消、重复、请求上限、关闭后拒绝；
- 成功与脱敏、超时、超大结果、`uncertain`、内部异常不泄露。

`tests/test_tool_proxy_protocol.py`（9 项）：协议通道与注入 handler。

`tests/test_external_harness.py` 新增端到端用例：真实外部进程发送
`tool_request`，默认配置下得到结构化 `tool_proxy.not_enabled`。

本地回归：`105 passed, 6 skipped`。

## 9. 平台与默认状态

- macOS：无完整隔离 Provider → `verify_capabilities().isolation_ready=false`
  → Broker 始终不可执行，端到端测试断言拒绝。
- Linux CI：bubblewrap 真实隔离门禁保持启用；Broker 仍需要管理员 env 才开启。
- 生产默认：`IPX_ENABLE_HARNESS_TOOL_BROKER` 未设置，所有请求 `denied`；
  `controlled_tool_execution=false`。

## 10. 已知边界

- 首批仅 `workspace_read` / `workspace_list`；`knowledge_search` 在 HARNESS-06 中接入
  （外部 Run 分支目前拿不到 RAG assembly）。
- 审批、取消恢复、写工具、Shell、MCP、设备工具、浏览器与 A2A 全部拒绝，
  留给 HARNESS-06。
- 声明式 plugins 已接入 `make_executor`（加载失败即停用 Broker）；Kernel hooks
  尚未接到 Broker 派发链路，随 HARNESS-06/08 补齐。
- 外部 Harness 仍无法直接调用模型；受控 Model Gateway 另行设计。

## 11. 下一步

HARNESS-06：Approval & Lifecycle。

进入条件：

1. 审批单必须复用现有 `tool_approvals` 与审批工作流；
2. 外部 Run 暂停/恢复不得重复执行已批准步骤；
3. 写工具只在批准后放行，且 Files Scope 必须可证明；
4. `uncertain` 永不自动重试；
5. 审计覆盖请求、授权、审批、执行与结果；
6. 未满足条件的请求继续返回 `denied`。
