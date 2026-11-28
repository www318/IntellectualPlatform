# IPX MCP 工具协议 v1（跨语言统一契约）

> 状态：v1 · 冻结。本文件是七种语言参考实现共同遵守的规范。
> 任何实现只要通过 `scripts/test_mcp_consistency.py`，即视为协议兼容。

## 1. 设计目标

开发者用自己熟悉的语言实现业务逻辑，**不需要了解 IPX 内部的 Agent、LangGraph、Temporal 实现**。
MCP Server 只负责两件事：**说 MCP 协议** + **接住 HMAC 租户上下文**。
工具注册、授权、审批、调度、审计全部由 IPX 平台侧完成。

## 2. 传输层

| 项 | 约定 |
|---|---|
| 协议 | JSON-RPC 2.0 over HTTP POST |
| 端点 | `POST /mcp` |
| 健康检查 | `GET /health` → `200 {"status":"ok", ...}` |
| 请求体 | UTF-8 JSON，上限 2 MiB |
| 响应 | `application/json`；`notifications/*` 返回 `202` 且无响应体 |

> **与 stdio 的关系**：v1 只定义 HTTP。stdio 传输不进入 IPX 平台注册路径，
> 因为远程 Endpoint 注册、租户上下文与健康检查都以 HTTP 为前提。

## 3. 身份上下文（HMAC）

每个 `/mcp` 请求必须携带以下请求头，**且全部字段参与签名**：

| 请求头 | 必填 | 说明 |
|---|---|---|
| `X-IPX-Signature-Version` | 是 | 固定 `ipx-mcp-context-v1` |
| `X-IPX-Tenant-ID` | 是 | 租户标识 |
| `X-IPX-User-ID` | 是 | 调用用户标识 |
| `X-IPX-Agent-ID` | 是 | 调用 Agent 标识 |
| `X-IPX-Approval-ID` | 否 | 审批放行时的审批单标识，无审批时为空串 |
| `X-IPX-Timestamp` | 是 | Unix 秒，允许 ±300 秒时钟偏移 |
| `X-IPX-Nonce` | 是 | 单次随机串，防重放 |
| `X-IPX-Signature` | 是 | 下方 HMAC 值的 hex 小写 |

签名规范串（`\n` 连接，末尾无换行）：

```text
ipx-mcp-context-v1
<tenant_id>
<user_id>
<agent_id>
<approval_id>
<timestamp>
<nonce>
<METHOD 大写>
<path>
<sha256(body) 的 hex>
```

签名值：

```text
HMAC-SHA256(secret = IPX_INTERNAL_HMAC_SECRET, message = 上述规范串 UTF-8 字节)
```

**实现要求（各语言必须一致）**

1. 身份字段必须进入签名。**只签 body 不签身份是禁止的**——那等于允许持有密钥的一方
   伪造任意租户身份。
2. 验签必须使用常量时间比较。
3. 签名版本不匹配 → 拒绝（`-32001`）。
4. 缺失任一必填身份字段 → 拒绝（`-32001`）。
5. 时间偏移超过 300 秒 → 拒绝（`-32001`）。
6. 重复 nonce → 拒绝（`-32001`）。
7. 服务端只信任**签名覆盖的**身份字段，不得从其它来源读取租户。

> 七语言参考实现统一使用**纯函数**做验签，不引入各语言特有的密码学库 API，
> 以保证跨语言字节级一致。

## 4. JSON-RPC 方法

| 方法 | 请求 | 响应 |
|---|---|---|
| `initialize` | `{protocolVersion, capabilities, clientInfo}` | `{protocolVersion, capabilities, serverInfo}` |
| `notifications/initialized` | 无 id | `202`，无响应体 |
| `ping` | — | `{}` |
| `tools/list` | `{}` | `{tools:[{name, description, inputSchema}]}` |
| `tools/call` | `{name, arguments}` | `{content:[{type:"text",text}], structuredContent, isError}` |

`protocolVersion` 支持：`2025-11-25`、`2025-06-18`、`2025-03-26`。
协商规则：服务端返回客户端请求的版本；若客户端请求的版本不受支持，返回 `-32602`。

## 5. 统一错误码

| 码 | 名称 | 含义 |
|---|---|---|
| `-32700` | `parse_error` | 请求体不是合法 JSON |
| `-32600` | `invalid_request` | 不是合法的 JSON-RPC 2.0 请求 |
| `-32601` | `method_not_found` | 未知方法 |
| `-32602` | `invalid_params` | 参数不合法（含 schema 校验失败） |
| `-32603` | `internal_error` | 服务端内部错误 |
| `-32001` | `unauthorized` | 身份上下文校验失败（IPX 扩展） |
| `-32002` | `tool_not_found` | 工具不存在 |
| `-32003` | `tool_execution_failed` | 工具业务执行失败 |
| `-32004` | `circuit_open` | 熔断打开中，拒绝调用（IPX 扩展） |
| `-32005` | `approval_required` | 工具需要审批（IPX 扩展） |

标准 JSON-RPC 错误码（`-32700` ~ `-32603`）含义不变；`-32001` ~ `-32005` 为 IPX 扩展码。

## 6. 工具定义

```json
{
  "name": "crm_customer_lookup",
  "description": "查询企业 CRM 客户信息",
  "inputSchema": {
    "type": "object",
    "properties": { "customer_id": { "type": "string" } },
    "required": ["customer_id"],
    "additionalProperties": false
  }
}
```

**约束**

1. `inputSchema` 必须是 JSON Schema，`additionalProperties` 必须为 `false`。
2. `tools/call` 的 `arguments` 必须按 `inputSchema` 校验，不通过 → `-32602`。
3. 校验失败必须发生在**业务逻辑执行之前**。

## 7. 参考工具契约

七种语言实现同一个示例工具，保证行为一致：

```text
工具名称：crm_customer_lookup

输入： { "customer_id": "C-10086" }

输出： { "customer_id": "C-10086", "name": "张三", "level": "VIP" }
```

固定数据集（各语言实现必须返回同样的结果）：

| customer_id | name | level |
|---|---|---|
| `C-10086` | 张三 | VIP |
| `C-10087` | 李四 | NORMAL |
| 其它 | `未知客户` | `UNKNOWN` |

`customer_id` 为空串或缺失 → `-32602`。

## 8. 一致性测试

`scripts/test_mcp_consistency.py` 对七种语言实现执行同一组断言：

1. `initialize` 握手返回受支持的 `protocolVersion`
2. `tools/list` 能发现 `crm_customer_lookup`，且 `inputSchema` 结构一致
3. `tools/call` 返回结构化结果与文本摘要
4. 非法参数（缺少 `customer_id`）返回 `-32602`
5. 未知方法返回 `-32601`
6. 篡改 `X-IPX-Tenant-ID` 后签名失效，返回 `-32001`
7. 缺少签名版本请求头返回 `-32001`
8. `GET /health` 返回 200

任何一项不通过即判定该语言实现不合规。
