# IPX Capability Center API 与代码映射

审计日期：2026-12-04（Asia/Shanghai）  
以下根据路由注册及实现源码盘点；不是在线 API 探测结果。测试文件只列作存在证据，本轮未执行。

## Capability / Run

| 方法 | 路径 | 用途 | 实现证据 |
|---|---|---|---|
| GET | `/api/capabilities` | 查询当前 Agent 可用能力 | `services/api/routers/capabilities.py`；调用 `resolve_capabilities` |
| POST | `/api/capabilities/resolve` | 按请求条件解析能力 | 同上；租户/Agent 身份校验 |
| GET | `/api/runs/{run_id}/capabilities` | 查询 Run 保存的 capability snapshot | 同上；按 tenant 限定 |
| GET | `/api/agents/{agent_id}/skills` | 查询 Agent Skill 绑定 | `services/api/routers/agent.py` |
| PUT | `/api/agents/{agent_id}/skills/{skill_id}` | 绑定/更新 Skill 及版本 pin | 同上；管理权限校验 |

## Skills

| 方法 | 路径 | 用途 | 实现证据 |
|---|---|---|---|
| GET/POST | `/api/skills` | 查询/创建 Skill | `services/api/routers/skills.py` |
| GET/PATCH/DELETE | `/api/skills/{skill_id}` | 读取/更新/删除 | 同上 |
| GET | `/api/skills/{skill_id}/versions` | 版本历史 | 同上 |
| POST | `/api/skills/{skill_id}/rollback` | 回滚到已有版本 | 同上 |
| GET | `/api/skills/export` | 导出 | 同上 |
| POST | `/api/skills/import` | 导入 | 同上 |
| POST | `/api/skills/preview` | 预览 Skill 内容 | 同上 |
| POST | `/api/skills/package/preview` | 校验技能包内容 | `services/api/routers/skills.py` + `services/api/skill_package.py::preview` |
| POST | `/api/skills/package/import` | 导入有效技能包 | 同上 + `create_skill` |

技能包为路径+文本结构，不表示 zip 或可执行扩展部署接口。

## Tool Registry / Guard / Approval / Usage

| 方法 | 路径 | 用途 | 实现证据 |
|---|---|---|---|
| GET | `/api/tools` | 当前租户 Tool definitions | `services/api/routers/agent.py` |
| GET | `/api/tool-registry` | Registry 目录查询 | 同上 |
| GET | `/api/agent/tools` | Agent 内建工具目录 | 同上 |
| GET | `/api/agents/{agent_id}/tools` | 查询 Agent 绑定工具 | 同上 |
| PUT/DELETE | `/api/agents/{agent_id}/tools/{tool_id}` | 绑定/解除或更新绑定 | 同上 |
| GET | `/api/tool-executions` | 工具调用记录 | 同上 |
| GET | `/api/tool-approvals` | 审批待办/列表 | 同上 |
| GET | `/api/tool-approvals/{approval_id}` | 审批详情 | 同上 |
| POST | `/api/tool-approvals/{approval_id}/decision` | 提交审批决定 | 同上；重验审批人、参数摘要和当前绑定 |
| GET | `/api/model-usage` | 查询模型用量 | 同上 |
| POST | `/api/tools/contracts/validate` | 验证 Tool contract/schema | `services/api/routers/tool_contracts.py`；此端点是校验，不等于工具发布或沙箱执行 |

具体查询过滤字段与请求模型应以对应路由函数签名为准；这里不从文档推断。

## MCP Server 与 JSON-RPC

| 方法 | 路径 | 用途 | 实现证据 |
|---|---|---|---|
| GET/POST | `/api/mcp/servers` | Server 清单/注册 | `services/api/routers/mcp.py` |
| POST | `/api/mcp/servers/{server_id}/sync` | 发现并同步远程工具 | 同上、`services/api/tool_sync.py::synchronize_server_tools` |
| GET/POST | `/api/mcp/endpoints` | Endpoint 清单/注册 | `services/api/routers/mcp.py` |
| POST | `/api/mcp/endpoints/{endpoint_id}/probe` | 探测远端 MCP | 同上 |
| POST | `/api/mcp/endpoints/{endpoint_id}/sync` | 同步 Endpoint tools | 同上 |
| POST | `/api/mcp/manifests` | 校验/安装 declarative manifest | 同上、`services/api/mcp_manifest.py` |
| GET/POST | `/api/mcp` | MCP JSON-RPC endpoint（tools/list、tools/call 等） | `services/api/routers/mcp.py` |

Client/transport 代码在 `services/agent_runtime/mcp_client.py`；外部远程执行 gateway 在 `services/agent_runtime/mcp_gateway.py`。仓库实现只支持 Streamable HTTP，JSON/SSE response handling 不代表 Legacy SSE client 已实现。

## Harness / UI 入口

- Harness API 路由：`services/api/routers/harnesses.py` 与 `services/api/routers/harness.py`（具体可用路由以源码 decorators 为准）。
- Agent Run Harness 选择与执行：`services/api/routers/agent.py`、`services/agent_runtime/harness.py`、`services/agent_runtime/external.py`。
- 桌面管理 UI：`desktop/src/app/pages/SkillsPage.tsx`、`McpPage.tsx`、`LocalMcpPage.tsx`、`ToolsPage.tsx`、`HarnessesPage.tsx`、`AgentBoardPage.tsx`、`ApprovalsPage.tsx`、`RunDetailPage.tsx`、`CostsPage.tsx`。

## 相关测试源码（未执行）

`tests/test_capabilities.py`、`tests/test_skill_engine.py`、`tests/test_skill_package.py`、`tests/test_mcp_transport.py`、`tests/test_mcp_gateway.py`、`tests/test_mcp_manifest.py`、`tests/test_mcp_hub_e2e.py`、`tests/test_agent_harness.py`、`tests/test_external_harness.py`、`tests/test_harness_api.py`、`tests/test_tool_approvals.py`、`tests/test_approval_gate.py`。
