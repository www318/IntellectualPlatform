# E2E-07 HARNESS-04：双向 JSONL Tool Protocol（deny-only）

> 状态：已完成（协议通道 + 拒绝语义）
>
> 基线：HEAD `71685e7`，CI Run `47811269794`（12/12 success）
>
> 上游：[e2e-07-harness-03-os-isolation.md](./e2e-07-harness-03-os-isolation.md)
>
> 后续：HARNESS-05 Controlled Tool Broker、HARNESS-06 Approval & Lifecycle

## 1. 目标与边界

本阶段把 HARNESS-01 冻结的 `ipx-tool-proxy-v1` 接到外部 Harness 的 JSONL
通道上，形成真正的双向通信：

```text
Platform ──{"type":"run", ...}──────────────▶ Harness
Harness  ──{"type":"tool_request", ...}─────▶ Platform
Platform ──{"type":"tool_response", ...}────▶ Harness
Harness  ──{"type":"final", ...}────────────▶ Platform
```

**但本阶段不执行任何工具。** 所有 `tool_request` 一律返回
`status="denied"`，错误码 `tool_proxy.not_enabled`。

`controlled_tool_execution` 继续保持 `false`；旧 `tool_call` 事件仍由 API 层
fail-closed 阻断（`tool_call.blocked` + 502），ACP `request_permission` 仍返回
`cancelled`。

明确不做：

- 不调用 Tool Gateway，不执行文件/Shell/网络/浏览器等任何工具；
- 不实现审批、Files Scope、预算与生命周期（HARNESS-05/06）；
- 不改变 Native 工具路径；
- 不把声明能力当作授权；
- 不降低隔离要求，不在隔离失败后降级。

## 2. 通道启用条件

双向通道会改变历史“写完 run 请求就关闭 stdin”的行为，因此必须显式声明：

```json
{
  "declared_capabilities": {
    "tool_request_proxy": true,
    "tool_proxy_protocols": ["ipx-tool-proxy-v1"]
  }
}
```

只有同时满足以下条件才保持 stdin 打开：

- 协议为 `ipx-jsonl`；
- `tool_request_proxy=true`；
- `tool_proxy_protocols` 包含 `ipx-tool-proxy-v1`。

未声明或声明不完整的 Harness：

- 维持原有单向 JSONL：写完 `run` 后关闭 stdin；
- 若仍发送 `tool_request`，Run 直接失败：
  `该 Harness 未声明 ipx-tool-proxy-v1，工具请求被拒绝`。

声明只是“我理解这个协议”，不是授权。真正的授权在 HARNESS-05。

## 3. 消息契约

复用 [tool_proxy.py](../../services/agent_runtime/tool_proxy.py) 与
[ipx-tool-proxy.v1.json](../../contracts/json-schema/ipx-tool-proxy.v1.json)，
不在本阶段新增字段。

### 3.1 请求

```json
{
  "type": "tool_request",
  "protocol": "ipx-tool-proxy-v1",
  "request_id": "req-1",
  "tool_name": "fs.read",
  "arguments": {"path": "a.txt"},
  "timeout_ms": 5000,
  "cancelled": false
}
```

校验：

- `type` / `protocol` 必须精确匹配；
- `request_id` 1-128，`tool_name` 1-200，仅允许 `[A-Za-z0-9._:-]`；
- `arguments` 必须是对象；
- `timeout_ms` 1-3600000；
- 未知字段直接失败；
- **身份字段一律拒绝**：`tenant_id`、`user_id`、`agent_id`、`run_id`、
  `project_id`、`task_id`、`device_id`、`worktree_id`、`files_scope`、
  `allowed_tools`。这些只能来自服务端 Run 上下文。

### 3.2 响应

正常请求：

```json
{
  "type": "tool_response",
  "protocol": "ipx-tool-proxy-v1",
  "request_id": "req-1",
  "status": "denied",
  "result": null,
  "error": {
    "code": "tool_proxy.not_enabled",
    "message": "受控工具代理尚未启用（HARNESS-05 未交付），请求未执行",
    "retryable": false,
    "details": {}
  },
  "duration_ms": 0,
  "cancelled": false
}
```

特殊语义：

| 场景 | status | error.code |
| --- | --- | --- |
| 正常请求（本阶段全部） | `denied` | `tool_proxy.not_enabled` |
| 重复 `request_id` | `denied` | `tool_proxy.duplicate_request` |
| 请求自带 `cancelled=true` | `cancelled` | `tool_proxy.cancelled` |

契约违规（未知字段、身份字段、非法 `protocol`）不会得到响应，直接终止 Run。

## 4. 限制

| 限制 | 值 | 行为 |
| --- | --- | --- |
| 单次 Run `tool_request` 上限 | 256 | 超过即终止 Run |
| 单行上限 | 2 MiB | 与现有 JSONL 一致 |
| 输出总预算 | `max_output_bytes` | stdout/stderr 洪泛终止 |
| 无输出超时 | `heartbeat_timeout_seconds` | 与现有语义一致 |
| 墙钟超时 | `timeout_seconds` | 与现有语义一致 |

响应写入失败（管道关闭）→ Run 失败，不重试、不降级。

## 5. 与旧行为的关系

| 旧行为 | HARNESS-04 |
| --- | --- |
| 写完 `run` 立即关闭 stdin | 未声明 proxy 时保持不变 |
| Harness 发 `tool_call` → API 502 + 审计 | 不变 |
| 收到 `tool_result` 记录步骤 | 不变 |
| ACP permission → `cancelled` | 不变 |
| `controlled_tool_execution=false` | 不变 |

也就是说：**新增的是一条“可以安全拒绝”的通道，而不是执行能力。**

## 6. 实现位置

- [external.py](../../services/agent_runtime/external.py)
  - `_tool_proxy_channel(config)`：通道启用判定
  - `_handle_tool_request()`：契约校验、去重、取消、拒绝
  - `_write_tool_response()`：stdin 回写
  - `_run_jsonl(..., bidirectional=True)`：事件循环接入
- [tool_proxy.py](../../services/agent_runtime/tool_proxy.py)：未改动，复用冻结契约
- [test_tool_proxy_protocol.py](../../tests/test_tool_proxy_protocol.py)：协议测试

## 7. 测试

`tests/test_tool_proxy_protocol.py`（8 项）：

1. 合法 `tool_request` 得到 `denied` / `tool_proxy.not_enabled`，且没有
   `tool_call_started` 事件；
2. 携带 `tenant_id` → Run 终止（身份边界）；
3. 重复 `request_id` → 第二次 `tool_proxy.duplicate_request`；
4. `cancelled=true` → `status=cancelled`；
5. 未声明 `ipx-tool-proxy-v1` 的 Harness 发送 `tool_request` → Run 失败；
6. 未知字段 → 契约违规，Run 失败；
7. 声明 proxy 的普通 Run 仍可正常结束（stdin 保持打开不影响旧脚本）；
8. 单次 Run 超过 256 个请求 → 终止。

本地回归：`82 passed, 6 skipped`（含 HARNESS-01/02/03、Harness API 与隔离测试）。

## 8. 安全结论

- 本阶段没有任何工具执行路径；所有请求在服务端回答 `denied`；
- 身份字段不能由子进程注入；
- 通道启用是声明而不是授权，`controlled_tool_execution` 仍为 `false`；
- 即使隔离已就绪，工具请求也不会被转发到 Gateway。

## 9. 下一步

HARNESS-05：Controlled Tool Broker。

进入条件：

1. 只接受 `effective` 能力允许的 Harness；
2. 每个请求必须经过审批 / Files Scope / 预算 / Worktree 校验；
3. 执行必须走现有 Tool Gateway，不建立第二套执行路径；
4. Broker 返回成功/失败/拒绝/超时/取消的结构化响应；
5. 审计覆盖请求、授权、执行与结果，且与现有 Native 工具审计一致；
6. 任一环节缺失 → 继续 `denied`，不得部分放行。
