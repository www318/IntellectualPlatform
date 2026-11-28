# WP11.5 七语言 MCP 参考工程

> 目标：无论使用 Java、Go、Rust 还是 C++，开发者看到的工具接口应该一致。

## 本次实现

七种语言各一个 MCP Server 参考工程，全部位于 `examples/mcp/`，
共同实现 **IPX MCP Tool Protocol v1**（规范见
[`examples/mcp/spec/mcp-tool-protocol-v1.md`](../examples/mcp/spec/mcp-tool-protocol-v1.md)）。

| 语言 | 目录 | 实现方式 | 依赖 |
|---|---|---|---|
| Python | `python/` | 标准库 `http.server` + 手写 JSON-RPC | 无 |
| TypeScript | `typescript/` | Node.js 内置 `http` / `crypto` | 无（Node 原生剥离类型） |
| Go | `go/` | `net/http` + `encoding/json` + `crypto/hmac` | 无 |
| Rust | `rust/` | `std::net` 手写 HTTP + `serde_json` / `sha2` / `hmac` | 3 个 crate |
| Java | `java/` | Spring Boot + Jackson | Spring Boot |
| C | `c/` | POSIX socket + `json-c` + 手写 SHA-256/HMAC | json-c |
| C++ | `cpp/` | POSIX socket + `json-c` + C++20 SHA-256/HMAC | json-c |

## 关键设计：传输统一为 Streamable HTTP

WP11.5 最初的设想是 stdio 参考实现 + 后续再统一 HTTP。本仓库**直接实现 HTTP**，
因为远程端点注册、租户上下文传递、健康检查与熔断都以 HTTP 为前提，
先写 stdio 再改写会留下一批永远用不上的代码。

## 关键设计：身份上下文签名

七种语言实现**同一套**签名规范（`ipx-mcp-context-v1`）：

```text
ipx-mcp-context-v1
tenant_id
user_id
agent_id
approval_id
timestamp
nonce
METHOD
path
sha256(body)
        │
        ▼
HMAC-SHA256(IPX_INTERNAL_HMAC_SECRET)
```

签名覆盖**全部身份字段**。这不是可选加固：早期版本只签
`timestamp|nonce|method|path|body`，租户身份以未签名请求头传输，
服务端直接信任它做租户作用域——持有共享密钥的一方可以声明任意租户。
本仓库已在 WP11.6 之前先行修复该缺陷（见 `docs/wp11-6-remote-mcp-access.md`）。

## 一致性测试

```bash
make test-mcp-examples
```

`scripts/test_mcp_consistency.py` 对每种语言执行同一组 9 项断言：

1. `initialize` 握手返回受支持的 `protocolVersion`
2. `tools/list` 能发现 `crm_customer_lookup`
3. `inputSchema` 与规范逐字段一致
4. `tools/call` 返回结构化结果与文本摘要
5. 缺少必填参数 → `-32602`
6. 未知方法 → `-32601`
7. **签名后篡改租户头 → `-32001`**
8. **缺少签名版本头 → `-32001`**
9. `GET /health` 返回 200

第 7、8 项是安全断言：任何语言实现只要没把身份绑进签名，就会在这里失败。

## 当前结果

```text
python       PASS 9/9
typescript   PASS 9/9
go           PASS 9/9
rust         PASS 9/9
java         PASS 9/9
c            PASS 9/9
cpp          PASS 9/9

7/7 language implementations conform to IPX MCP Tool Protocol v1
```

七种语言**全部编译通过并通过一致性测试**。Rust 与 Java 需要网络拉取依赖
（`serde_json` / `sha2` / `hmac`、Spring Boot），其余均可离线构建。

## 开发者接入路径

见 [`examples/mcp/README.md`](../examples/mcp/README.md)：
实现协议 → 校验 HMAC → 写业务逻辑 → 通过 `POST /api/v1/tools` 注册 → 绑定给 Agent。
