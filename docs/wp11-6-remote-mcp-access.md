# WP11.6 远程 MCP 接入与安全加固

> 目标：让七种语言开发的业务工具能通过统一 HTTP 协议接入 IPX，
> 而不再局限于本地 stdio 通信；同时堵上内部 MCP 签名未绑定租户身份的缺口。

## 一、安全修复：签名绑定身份链

### 问题

内部 MCP 的 HMAC 签名规范串只覆盖传输层：

```text
timestamp | nonce | method | path | sha256(body)
```

租户与用户身份以**未签名**的请求头传输：

```text
X-IPX-Tenant-ID: tenant-b   ← 不在签名里
X-IPX-User-ID:   user-b     ← 不在签名里
```

而服务端 `services/mcp_server/main.py` 直接读取这两个头，写入认证主体，
并用它做租户作用域。后果：**任何持有内部共享密钥的一方，都可以声明任意租户身份**，
`knowledge_search` 的租户隔离形同虚设。

复现方式（改动租户头后签名原样通过）：

```python
# 两个租户下算出的签名完全相同
sign("tenant-a", ...) == sign("tenant-b", ...)   # True
```

### 修复

签名规范串升级为 `ipx-mcp-context-v1`，覆盖完整身份链：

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

配套改动：

| 文件 | 改动 |
|---|---|
| `services/mcp_server/auth.py` | 新增 `McpContext` 数据类、规范串构造、`sign_headers`、`context_from_headers` |
| `services/mcp_server/main.py` | 中间件校验签名版本与绑定后的身份；**新增 `_assert_signed_agent`**，工具参数里的 `agent_id` 必须等于签名里的 Agent |
| `services/agent_runtime/mcp_client.py` | 客户端签署完整身份链，`call_ipx_tool` 新增 `agent_id` / `approval_id` 参数 |
| `services/api/main.py` | 调用处传入 `agent_id` |
| `tests/test_agent_runtime.py` | 新增签名绑定测试与服务端跨租户篡改拒绝测试 |

服务端**只接受** `ipx-mcp-context-v1`，不再兼容旧的未绑定签名格式——
保留兼容等于漏洞继续存在。

### 回归证据

```text
正常调用                 : (200, tools 列表)
签名后篡改租户头          : 200  -32001 invalid internal signature
缺少签名版本头            : 200  -32001 unsupported signature version
```

## 二、统一 Streamable HTTP 接入

七种语言参考工程全部实现 `POST /mcp`（JSON-RPC 2.0）+ `GET /health`，
并接受 `ipx-mcp-context-v1` 签名。详见
[`wp11-5-multilanguage-mcp-sdk.md`](wp11-5-multilanguage-mcp-sdk.md)。

## 三、Endpoint 健康检查与熔断

### 新增 Flyway V14

`V014__ipx_mcp_endpoint_health.sql` 为 `mcp_servers` 增加：

| 字段 | 用途 |
|---|---|
| `endpoint_health_status` | `UNKNOWN` / `HEALTHY` / `UNHEALTHY` / `CIRCUIT_OPEN` |
| `endpoint_last_checked_at` | 最近检查时间 |
| `endpoint_last_error` | 最近错误 |
| `endpoint_consecutive_failures` | 连续失败次数 |
| `endpoint_circuit_open_until` | 熔断截止时间 |
| `endpoint_protocol_version` | MCP 协议版本 |
| `endpoint_discovered_tools` | 发现的工具 |

Python 开发适配器（SQLite）在 `mcp_servers` 上同步了同名语义字段。

### 探活流程

```text
MCP Health Checker（每 60 秒）
        │
        ├── initialize        检查 MCP 握手
        ├── tools/list        检查远程工具发现
        │
        ├── 成功 → HEALTHY，记录协议版本与工具清单
        └── 失败 → UNHEALTHY，记录错误
                    连续失败 3 次 → CIRCUIT OPEN
                                    熔断 60 秒，阻止工具调用
                                    冷却结束后放行探测恢复
```

熔断状态持久化在数据库里，服务重启不会丢失。

### 实现位置

| 能力 | 位置 |
|---|---|
| 远程 MCP 客户端 + 签名 | `services/agent_runtime/remote_mcp.py` |
| 网关（注册/探活/熔断/代理/审计） | `services/agent_runtime/mcp_gateway.py` |
| 健康状态与熔断计数器 | `services/agent_runtime/remote_mcp.py` 的 `HealthTracker` |

### 查询接口

```bash
GET /api/mcp/endpoints          # 健康状态、连续失败次数、熔断状态、最近检查时间
POST /api/mcp/endpoints/{id}/probe
POST /api/mcp/endpoints/{id}/sync
```

## 四、动态参数验证与调用审计

参数在**离开平台之前**按注册的 JSON Schema 校验，校验失败不产生执行记录：

```text
Gateway 调用链
    │
    ├── 读取 tool_definitions（含 input_schema_json、version）
    ├── 校验参数（缺字段/多余字段/类型不符 → 422，调用不发出）
    ├── 熔断检查（打开 → 503，不调用）
    ├── RemoteMcpClient 调用远端
    └── 写 tool_executions（记录 tool_version + endpoint_url）
```

审计记录**实际调用的版本**，而不是读取审计时才"当前"的版本。

## 五、验证

- Python：`pytest -q` → **30/30 通过**，含 Gateway 端到端（真实启动参考 MCP Server）
- 七语言一致性：`make test-mcp-examples` → **7/7，每种语言 9/9**
- Java：`mvn test` → **8/8 通过**
- 契约校验：`python3 scripts/validate_contracts.py` 通过

## 六、未完成

- **Compose 全栈未实启**（当前环境 Docker daemon 不可达）：
  `deployments/postgres/init/01-create-app-role.sh` 与 Compose 的非超级用户连接
  只在本地 PostgreSQL 16 上验证过，未在容器内端到端验证
- **端点探活目前是按需触发**（`POST /probe`），尚未实现 60 秒周期的后台调度器
- **熔断状态跨进程不共享**：Python 侧熔断器在进程内计数，状态虽落库，
  但多副本部署时各副本独立判断，需要 Redis 或数据库锁做统一
- **OpenTelemetry 分布式追踪尚未接入**：当前只有本地耗时记录（`duration_ms`）
- **真实外部 MCP Server 的端到端验收未做**：一致性测试跑的是仓库内七语言参考实现
- **健康探针使用合成身份**：探针以 `user_id=health-probe` / `agent_id=health-probe` 签名。
  平台自身的 MCP Server 接受该身份，但**会校验 Agent 绑定**的远端服务可能拒绝它，
  这类端点需要单独放行探针身份
- **内部 MCP 现在要求 `X-IPX-Agent-ID`**：签名上下文里 Agent 是必填字段，
  旧的调用方若不带该头会被 `-32001` 拒绝
