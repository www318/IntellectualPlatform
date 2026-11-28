# WP11.4 企业工具注册中心

> 目标：企业注册一个工具，Agent 就能发现它；企业把工具绑定给 Agent，
> Agent 就能按任务调用它；工具风险等级决定是否需要人工审批。

## 设计原则：定义与实现分离

```text
┌────────────────────────┐        ┌──────────────────────────┐
│  Java Tool Registry    │        │  远端 MCP Server         │
│  （工具元数据）         │        │  （业务实现，可用任意语言） │
│  · inputSchema         │        │  · customer_lookup()      │
│  · version             │───────▶│  · 其他业务逻辑            │
│  · riskLevel           │  调用   │                          │
│  · endpoint 引用        │        │                          │
│  · Agent 绑定           │        │                          │
└────────────────────────┘        └──────────────────────────┘
```

注册中心只管**元数据**：工具是什么、哪个版本在用、指向哪个端点、风险等级、
绑给哪些 Agent。业务逻辑留在远端 MCP Server 里，用什么语言写都行。

## 本次实现

| 模块 | 实现内容 |
|---|---|
| PostgreSQL | **V013** 远程 MCP Endpoint 与工具平台表（`mcp_servers` / `tool_definitions` / `agent_tool_bindings` / `tool_executions` / `tool_approvals`），全部开启 RLS 租户隔离 |
| Java | `ToolRegistryController` / `ToolRegistryService` / `EndpointValidator`：动态工具注册、Endpoint 校验、版本管理、Agent 绑定、端点健康查询 |
| Python | `services/agent_runtime/mcp_gateway.py`：MCP Gateway，负责注册、探活、熔断、参数校验与代理调用 |
| Python | `services/agent_runtime/tool_selector.py`：按 Agent 绑定动态生成 Function Calling Schema 与确定性选择器 |
| Security | 租户隔离、Agent 绑定校验、审批验证、端点主机白名单 |
| Audit | 执行记录写入**实际调用的工具版本**与端点地址 |

## 注册接口

```bash
POST /api/v1/tools
```

```json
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
  "remoteToolName": "customer_lookup",
  "authSecretRef": "CRM_MCP_BEARER",
  "timeoutMs": 30000
}
```

绑定给 Agent：

```bash
PUT /api/v1/agents/{agentId}/tools/{toolDefinitionId}
```

## 三条硬约束

1. **密钥不入库。** `authSecretRef` 只是环境变量名，真实密钥留在运行环境。
2. **Schema 必须是封闭对象。** `additionalProperties` 必须为 `false`，
   否则远端服务可能收到平台从未校验过的参数。
3. **端点必须在白名单内。** `IPX_TOOLS_ALLOWED_HOSTS` 限定可注册的 MCP 主机，
   否则租户可以把网关指向任意内网地址。

## 实跑发现：RLS 之前根本没生效

V013/V014 已在**真实 PostgreSQL 16** 上执行验证（本地实例，非 Docker）。
过程中发现两个只有实跑才会暴露的问题。

### 问题一：应用连的是超级用户，RLS 被整体绕过

官方 postgres 镜像把 `POSTGRES_USER` 创建为**超级用户**，而超级用户**绕过行级安全策略**。
而本项目把 RLS 当作租户隔离的唯一保证——`engineering-baseline.md` 写的是
"All tenant-owned SQL rows carry `tenant_id` and PostgreSQL RLS enforces it"。

切换为普通角色后实测：

```text
超级用户 ipx      → 租户 A 看到 2 条工具，租户 B 也看到 2 条  ← RLS 完全失效
普通角色 ipx_app  → 租户 A 看到 1 条，租户 B 看到 1 条        ← RLS 生效
                    跨租户 INSERT → ERROR: new row violates row-level security policy
```

**修复**：新增 `deployments/postgres/init/01-create-app-role.sh` 创建
`NOSUPERUSER` 的应用角色 `ipx_app`，Compose 的 Identity 服务改用该角色连接；
超级用户仅保留给 Flyway（需要 DDL）。

### 问题二：读方法缺少事务边界，RLS 会过滤掉全部行

`TenantContext.set()` 用的是 `set_config('app.tenant_id', ?, true)`——
**事务局部**设置。一旦设置与查询不在同一事务，RLS 策略里的
`current_setting('app.tenant_id', true)` 取不到值，**所有行都被过滤**。

此前因为应用连的是超级用户，这个问题被完全掩盖。

实测对照（普通角色）：

```text
同一事务内 set_config + 查询   → 看到 1 条   ✓
分两次事务                    → 看到 0 条   ✗
```

**修复**：`ToolRegistryService` 的 `list` / `load` / `listEndpoints` 补上
`@Transactional(readOnly=true)`（与 `KnowledgeService`、`OrganizationService`
的既有约定一致）。**新增任何 Java Service 方法时都必须遵守这一条**。

## 版本管理

同一 `toolName` 下 Schema 变化 → 创建新版本、禁用旧版本，并把 Agent 绑定迁移到新版本。
旧版本不删除，审计里能看到某次调用当时跑的是哪个版本。

## 风险门禁

`riskLevel` 为 `HIGH` / `CRITICAL` 的工具，在执行前强制创建审批项，
经 Temporal + 飞书审批后按参数快照执行。动态注册不绕过这条链路。

## 验证

- **PostgreSQL**：V001–V005、V013、V014 在**真实 PostgreSQL 16** 上依次执行成功；
  RLS 策略、复合外键、`UNIQUE(tenant_id,id)` 均验证通过；普通角色下跨租户读写被正确拒绝
- Java：`mvn test` → 8 个用例（3 个既有安全用例 + 5 个 `EndpointValidatorTest`）
- Python：`pytest -q` → 30 个用例，含 Gateway 端到端（真实启动参考 MCP Server，
  注册 → 探活 → 同步 → 绑定 → Agent 运行 → 审计记录工具版本）
- 跨语言：`make test-mcp-examples` → 七种语言各 9/9

## 未完成

- ~~Java 注册中心与 Python Gateway 之间仍是两条存储路径~~：已合并为同一个
  PostgreSQL 库（`tool_definitions` + `mcp_servers`）。Java `POST /api/v1/tools`
  写入的 `transport` / `server_id` / `remote_name` 与 Python 运行时读取的列一致，
  `tests/test_tool_registry_unity.py` 用 Java 的写入形态断言 Python 能被 `load_bound_tools`
  取到并可执行。两端不再各自维护一份工具集合。
- LangGraph 动态工具选择当前为**确定性选择器**（词法打分 + 可注入的 planner 接口），
  尚未接入真实 LLM 规划器
- Compose 全栈未实启（当前环境 Docker daemon 不可达），
  `01-create-app-role.sh` 只在本地 PostgreSQL 上验证过，未在容器内验证。
  **该脚本只在数据库首次初始化时执行**，已存在的 `postgres-data` 卷需要手工建角色：
  ```bash
  docker compose exec postgres psql -U ipx -d ipx \
    -c "CREATE ROLE ipx_app LOGIN NOSUPERUSER PASSWORD 'change-this-local-password'" \
    -c "GRANT USAGE ON SCHEMA public TO ipx_app" \
    -c "GRANT SELECT,INSERT,UPDATE,DELETE ON ALL TABLES IN SCHEMA public TO ipx_app"
  ```
- Flyway 版本号从 V005 跳到 V013（沿用上游规划的编号）。Flyway 只要求版本唯一且有序，
  但**默认 `outOfOrder=false`**，若某个环境已经迁移过 V013 之后又回填 V006–V012，
  需要显式设置 `outOfOrder=true`
