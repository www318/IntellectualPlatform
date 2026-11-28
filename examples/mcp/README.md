# IPX Multi-Language MCP SDK（参考工程）

> 用你熟悉的语言开发业务能力，注册到 IPX，交给飞书里的 Agent 调用。
> 你不需要了解 IPX 内部的 Agent、LangGraph、Temporal 实现。

本目录是 **IPX MCP Tool Protocol v1** 的七语言参考实现。所有实现行为一致，
由 `scripts/test_mcp_consistency.py` 用同一组断言校验。

## 目录

| 语言 | 目录 | 运行时依赖 | 构建 |
|---|---|---|---|
| Python | `python/` | 标准库 | 直接运行 |
| TypeScript | `typescript/` | Node.js 内置 | Node 原生剥离类型，无需构建 |
| Go | `go/` | 标准库 | `go build` |
| Rust | `rust/` | serde_json / sha2 / hmac | `cargo build --release` |
| Java | `java/` | Spring Boot + Jackson | `mvn package` |
| C | `c/` | json-c | `cc ... -ljson-c` |
| C++ | `cpp/` | json-c | `c++ -std=c++20 ... -ljson-c` |

协议规范：[`spec/mcp-tool-protocol-v1.md`](spec/mcp-tool-protocol-v1.md)

## 跑起来

```bash
# 构建需要编译的参考工程
make build-mcp-examples

# 七语言一致性测试（每种语言 9 项断言）
make test-mcp-examples
```

单独跑一种语言：

```bash
IPX_INTERNAL_HMAC_SECRET=dev-secret IPX_MCP_PORT=8211 python3 examples/mcp/python/server.py
curl -s http://127.0.0.1:8211/health
```

## 实现一个自己的工具 Server 只需要三步

### 1. 说协议

实现 `POST /mcp`，支持 `initialize`、`tools/list`、`tools/call`，返回标准 JSON-RPC 2.0。
**不要**自己发明工具发现格式——`tools/list` 的形状由规范固定。

### 2. 接住租户上下文

每个请求都要校验 HMAC 签名：

```text
规范串 = ipx-mcp-context-v1 \n
         tenant_id \n user_id \n agent_id \n approval_id \n
         timestamp \n nonce \n METHOD \n path \n sha256(body)
签名   = HMAC-SHA256(IPX_INTERNAL_HMAC_SECRET, 规范串)
```

**身份字段必须进入签名。** 只签 body 不签身份，等于允许持有密钥的一方伪造任意租户身份。

### 3. 实现业务逻辑

```python
@mcp.tool()
def crm_customer_lookup(customer_id: str) -> dict:
    """查询企业 CRM 客户信息"""
    return {"customer_id": customer_id, "name": "张三", "level": "VIP"}
```

参数必须按 `inputSchema` 校验，且校验要在业务逻辑之前。

## 注册到 IPX

```bash
POST /api/v1/tools
{
  "toolName": "crm_customer_lookup",
  "version": "1.0.0",
  "description": "查询企业 CRM 客户信息",
  "inputSchema": {
    "type": "object",
    "properties": { "customer_id": { "type": "string" } },
    "required": ["customer_id"],
    "additionalProperties": false
  },
  "executionMode": "REMOTE",
  "riskLevel": "LOW",
  "mcpServerUrl": "https://crm-mcp.example.com/mcp",
  "remoteToolName": "crm_customer_lookup",
  "authSecretRef": "CRM_MCP_BEARER",
  "timeoutMs": 30000
}
```

密钥**不入库**，只引用环境变量名：

```bash
IPX_TOOL_SECRET_CRM_MCP_BEARER=<真实密钥>
IPX_TOOLS_ALLOWED_HOSTS=crm-mcp.example.com
```

然后绑定给 Agent：

```bash
PUT /api/v1/agents/{agentId}/tools/{toolDefinitionId}
```

## 风险与审批

`riskLevel` 为 `HIGH` / `CRITICAL` 的工具在执行前强制进入审批门禁，
经 Temporal + 飞书审批后才按参数快照执行。**动态注册不会绕过这条链路。**

## 统一错误码

| 码 | 含义 |
|---|---|
| `-32700` / `-32600` / `-32601` / `-32602` / `-32603` | 标准 JSON-RPC 错误码 |
| `-32001` | `unauthorized`：身份上下文校验失败 |
| `-32002` | `tool_not_found`：工具不存在 |
| `-32003` | `tool_execution_failed`：工具执行失败 |
| `-32004` | `circuit_open`：端点熔断中 |
| `-32005` | `approval_required`：需要审批 |
