# E2E-07 HARNESS-01：Capability Contract

> 状态：已完成（HARNESS-01）
>
> 基线：HEAD `ac7457d`，CI Run `47787640845`（12/12 success）
>
> 上游审计：[e2e-07-harness-00-audit.md](./e2e-07-harness-00-audit.md)
>
> 后续阶段：HARNESS-02 Isolation Provider

## 1. 目标与边界

本阶段只做一件事：把 Harness 能力拆成 **声明（Declared）**、**验证（Verified）**、
**本次 Run 的有效授权（Effective）** 三层，让平台能准确回答：

> 当前外部 Harness 为什么不能调用工具，以及满足哪些条件之后才可以。

明确不做：

- 不执行外部工具，不开启工具代理；
- 不修改现有 fail-closed：
  - JSONL/ACP 的 `tool_call` 仍在第一次出现时终止 Run（`tool_call.blocked` 审计 + 502）；
  - ACP `session/request_permission` 仍回 `cancelled`；
- 不重写 Harness Adapter，不建立第二套 Tool Gateway；
- 不降低审批与 Files Scope 要求；
- 不把 `cwd`、环境变量白名单当成安全沙箱；
- 不允许客户端或外部进程写入 verified 状态；
- 不修改无关 KG Planner，不引入新的中间件或虚拟机设施。

因此，本阶段的成功标准不是“能调用工具”，而是“能证明当前不能调用，并给出可验证的条件”。

## 2. 为什么先冻结契约

Phase 0 审计结论：

| 能力 | JSONL | ACP |
| --- | --- | --- |
| 流式消息 | 支持 | 支持 |
| 工具执行前请求 | 不支持 | 部分支持 |
| 人工审批回传 | 不支持 | 固定取消 |
| 代理工具结果注入 | 不支持 | 不支持 |
| 环境变量白名单 | 支持 | 支持 |
| 工作目录限制 | 仅约定 | 仅约定 |
| 进程组终止 | 支持 | 支持 |
| 超时与心跳 | 支持 | 支持 |
| 文件系统 / 网络 / 进程隔离 | 无 | 无 |
| CPU / Memory / PID 限制 | 无 | 无 |

关键风险：外部进程即使不发 `tool_call_started`，也可以直接调用宿主文件、网络与子进程。
事件阻断只能约束“愿意上报”的进程。因此平台必须同时具备两层边界：

1. **Execution Isolation（HARNESS-02/03）**：OS 级文件、网络、进程、凭证与资源隔离；
2. **Authorization（HARNESS-05）**：外部 Harness 通过 IPX 请求工具时，复用
   `execution.make_executor()` 的策略、审批、Files Scope、Worktree 与预算。

HARNESS-01 冻结第二层的身份与消息契约，同时把第一层的缺失如实记录为 `unsupported`，
从而保证在隔离落地之前 `controlled_tool_execution` **永远为 false**。

## 3. 领域模型

实现位置：

- [harness.py](../../services/agent_runtime/harness.py)：扩展 `HarnessCapabilities`
- [harness_capabilities.py](../../services/agent_runtime/harness_capabilities.py)：三层模型与解析

### 3.1 Declared（声明）

来源：`harness_capabilities` 表的旧能力名 + `config_json.declared_capabilities`。
用户可以编辑，但**不产生任何授权效力**。

```json
{
  "streaming": true,
  "usage_reporting": true,
  "interrupt": true,
  "tool_proxy_protocols": ["ipx-tool-proxy-v1"],
  "native_tools_disabled": true,
  "tool_request_proxy": true,
  "tool_result_input": false,
  "approval_wait": false,
  "supported_protocol_versions": ["ipx-jsonl-v1"]
}
```

规则：

- 旧能力名（streaming / interrupt / resume / tools / usage_reporting / approval /
  heartbeat / checkpoint / sandbox）保持不变，旧 Harness 记录无需迁移。
- 新字段缺失时采用安全默认值：布尔为 `false`，列表为空。
- `tool_proxy_protocols` 只接受白名单协议；当前仅 `ipx-tool-proxy-v1`。
- `supported_protocol_versions` 只接受 `ipx-jsonl-v1`、`acp-v1`、`ipx-tool-proxy-v1`。
- `declared_capabilities` 中出现未知字段直接 422（包含所有 verified/effective 字段名）。

### 3.2 Verified（验证）

来源：服务端 `verify_capabilities()`，由 Adapter + 协议 + 运行环境探测生成。
客户端、外部 Harness、`config_json` 都不能写入。

```json
{
  "adapter_support": true,
  "protocol_compatible": true,
  "tool_request_proxy": false,
  "tool_result_input": false,
  "filesystem_isolation": false,
  "network_isolation": false,
  "process_isolation": false,
  "resource_limits": false,
  "credential_isolation": false,
  "verification_status": "unsupported",
  "verification_source": "server:harness_capability_probe",
  "verified_at": "2026-12-07T00:00:00+00:00",
  "failure_reason": "当前部署没有可用的文件/网络/进程隔离实现（HARNESS-02/03 未交付）"
}
```

状态语义：

| 状态 | 含义 |
| --- | --- |
| `verified` | Adapter 与协议可用；**不表示**隔离已验证 |
| `unverified` | 尚未探测 |
| `unsupported` | 当前部署无法提供所需隔离（外部 Harness 现状） |
| `failed` | 命令缺失或协议配置非法 |

当前所有外部 Harness 的隔离字段均为 `false`，状态为 `unsupported`。
`verified_at` 每次请求由服务端生成；本阶段不缓存验证结果，因此不存在过期缓存问题。

### 3.3 Effective（有效）

来源：`resolve_effective_capabilities()`。计算为多层交集：

```text
Effective =
    Declared
  ∩ Verified
  ∩ Tenant Policy
  ∩ Run Authorization
  ∩ Harness Enabled
  ∩ ¬ Global Kill Switch
```

默认策略（`TenantHarnessPolicy` / `RunHarnessAuthorization`）对代理与审批均拒绝：

```json
{
  "message_streaming": true,
  "usage_reporting": true,
  "controlled_tool_execution": false,
  "approval_wait": false,
  "native_tool_execution": false,
  "tool_proxy_disabled_reason": "Harness 未声明 ipx-tool-proxy-v1 工具代理能力"
}
```

约束：

- `controlled_tool_execution` 需要同时满足：声明代理协议、verified 全部隔离通过、
  `tool_request_proxy=true`、租户策略允许、Run 授权允许、Harness 启用、kill switch 未触发。
- 任一条件缺失即 fail-closed，并输出 `tool_proxy_disabled_reason`。
- `declared sandbox=true` 不会让隔离变真；`native_tools_disabled=true` 也不会授权代理。
- 全局 kill switch 环境变量：`IPX_DISABLE_HARNESS_TOOL_PROXY`（`1/true/yes/on` 生效）。
  当前即使打开它之外的开关，verified 隔离仍为 false，代理保持关闭。

## 4. `ipx-tool-proxy-v1` 协议契约

本阶段只冻结类型、Schema 与校验，不接入 Tool Gateway，不改变旧 JSONL/ACP 工具事件。

实现：

- [tool_proxy.py](../../services/agent_runtime/tool_proxy.py)
- [ipx-tool-proxy.v1.json](../../contracts/json-schema/ipx-tool-proxy.v1.json)

### 4.1 tool_request

```json
{
  "type": "tool_request",
  "protocol": "ipx-tool-proxy-v1",
  "request_id": "req-1",
  "tool_name": "read_file",
  "arguments": {"path": "notes.txt"},
  "timeout_ms": 60000,
  "cancelled": false
}
```

### 4.2 tool_response

```json
{
  "type": "tool_response",
  "protocol": "ipx-tool-proxy-v1",
  "request_id": "req-1",
  "status": "succeeded",
  "result": {"content": "..."},
  "error": null,
  "duration_ms": 12,
  "cancelled": false
}
```

执行状态：`succeeded` / `failed` / `denied` / `cancelled` / `timed_out`。
`failed`、`denied`、`timed_out` 必须携带结构化 error：

```json
{
  "code": "tool.timeout",
  "message": "tool execution timed out",
  "retryable": true,
  "details": {}
}
```

超时由 `timeout_ms`（1–3,600,000）表达；取消由 `cancelled` 与 `cancelled` / `timed_out`
状态表达。请求/响应均禁止未知字段，Schema 与 Python 校验保持一致。

### 4.3 Identity Boundary（身份边界）

以下字段只来自可信服务端 Run 上下文，**不得**出现在工具代理消息中：

`tenant_id`、`user_id`、`agent_id`、`run_id`、`project_id`、`task_id`、
`device_id`、`worktree_id`、`files_scope`、`allowed_tools`。

`ToolRequest.from_dict()` / `ToolResponse.from_dict()` 会在解析前拒绝所有身份字段
（`assert_no_identity_fields`）。外部进程提供的同名字段不能成为授权依据。

## 5. 持久化

- 复用 `harnesses.config_json` 保存 `declared_capabilities`，不新增迁移；
- 旧迁移未修改；
- verified / effective 不落库，不进入用户可编辑字段；
- 旧 Harness 记录在缺失新字段时按安全默认值解释，行为与之前一致。

## 6. API 契约

`GET /api/harnesses`、`POST /api/harnesses`、`PATCH /api/harnesses/{id}`、
`GET /api/harnesses/{id}/health` 现在返回：

| 字段 | 说明 |
| --- | --- |
| `capabilities` | 旧客户端兼容的声明能力名列表，未改变 |
| `declared_capabilities` | 完整声明（旧能力名 + 新扩展字段） |
| `verified_capabilities` | 服务端生成，包含状态、来源、时间与失败原因 |
| `effective_capabilities` | 本次实际可用能力与禁用原因 |

写入约束：

- `POST` / `PATCH` 接受 `declared_capabilities`（仅扩展字段）；
- 请求体出现 `verified_capabilities`、`effective_capabilities`、
  `verification_status`、`verification_source`、`verified_at`、
  `verification_failure_reason` 时返回 422；
- 未声明的旧客户端请求保持可用；
- OpenAPI 快照与 TypeScript 契约已重新生成：
  - `contracts/openapi/ipx-api-v1.json`
  - `contracts/openapi/ipx-api.d.ts`

## 7. Desktop Harness Center

复用现有 Harness Center，不新增顶级工作台。每个 Harness 行新增只读标记：

- 已声明的工具代理协议（`声明 ipx-tool-proxy-v1`）；
- 验证状态（已通过 / 未验证 / 不支持 / 失败），悬停显示失败原因或验证来源；
- 隔离状态（当前显示“未启用”）；
- 工具代理状态（当前显示“未启用”），悬停显示 `tool_proxy_disabled_reason`。

没有新增“安全沙箱”标识，也没有把声明状态渲染成已启用。

## 8. 测试证据

新增 `tests/test_harness_capability_contract.py`（19 项），覆盖：

1. 旧 Harness 能力注册表向后兼容；
2. 缺失能力字段的安全默认值；
3. 不支持的协议版本被拒绝；
4. 非法 capability 载荷被拒绝；
5. 客户端不能伪造 verified / effective；
6. `declared sandbox=true` 不启用隔离；
7. `declared native_tools_disabled=true` 不授权代理；
8. 缺少隔离时工具代理保持关闭；
9. 全局 kill switch；
10. Effective 不得超过 Run 授权（以及租户策略）；
11. Native Harness 能力回归；
12. 外部 Harness 的能力视图保持 `native_tool_execution=false`；
13. `ipx-tool-proxy-v1` Schema / 类型 / 身份字段校验；
14. OpenAPI 快照与 TypeScript 契约一致。

既有测试继续承担运行时反证：

- `tests/test_external_harness.py::test_external_harness_tool_calls_are_blocked_fail_closed`
  —— 第一次 `tool_call` 即终止，写入 `tool_call.blocked` 审计；
- `tests/test_external_harness.py`（ACP 用例）—— `session/request_permission`
  仍返回 `cancelled`；
- `tests/test_harness_api.py` —— 外部 Harness 成功运行没有工具步骤。

本地验证：

```text
tests/test_harness_capability_contract.py   19 passed
tests/test_external_harness.py
tests/test_harness_api.py
tests/test_harnesses.py
tests/test_harness_contracts.py
tests/test_agent_harness.py                 31 passed
scripts/validate_contracts.py              18 schemas / 2 OpenAPI / 1 AsyncAPI / 2 proto
desktop npm run typecheck                  passed
```

## 9. 下一步

HARNESS-02：Isolation Provider 抽象（`probe / prepare / spawn / inspect / terminate / cleanup`），
先提供 `UnsupportedIsolationProvider` 并保持阻断，再评估 macOS / Linux / Container Provider。
在真实文件、网络、进程隔离通过反证测试之前，不得把 `verification_status` 改为
`verified`，也不得打开 `controlled_tool_execution`。
