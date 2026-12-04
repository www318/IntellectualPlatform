# IPX Capability Center 源码盘点

审计日期：2026-12-04（Asia/Shanghai）  
范围：仓库源码、迁移文件和测试代码；本轮没有执行测试，也没有连接运行中的服务或数据库。  
状态：`IMPLEMENTED` 已有可追踪实现；`PARTIAL` 有实现但链路/治理不完整；`API_ONLY` 主要是接口；`DOCUMENTED` 仅有文档/契约；`NOT_IMPLEMENTED` 未发现实现。

> 测试路径仅表示仓库中存在相应测试代码，不代表本轮执行通过。文档内容不作为功能实现证据。

## 总览

| 能力 | 状态 | 源码依据 | 现有测试代码（未运行） | 结论 |
|---|---|---|---|---|
| 统一 Capability Resolver | `PARTIAL` | `services/agent_runtime/capabilities.py`：`resolve_tools`、`resolve_skills`、`resolve_capabilities`、`snapshot_payload`、`render_selected`；`services/api/routers/capabilities.py` | `tests/test_capabilities.py` | 能汇总 Skill/Tool 可见性、绑定、风险、设备/MCP 状态并生成快照；Agent Run 当前把解析出的技能列表传给上下文构建。持久化 snapshot 仅含摘要，不含正文，恢复重建仍需确认。 |
| Skill CRUD、可见性与版本 | `IMPLEMENTED` | `services/api/routers/skills.py`；`services/agent_runtime/skills.py`；`services/api/routers/agent.py` 的 Agent Skill 绑定路由 | `tests/test_skill_engine.py`、`tests/test_capabilities.py` | 有 CRUD、导入导出、预览、版本/回滚、scope 和 Agent 绑定/版本 pin。全局开关默认关闭；Skill 是提示词内容，不是代码插件。 |
| Skill 包导入 | `PARTIAL` | `services/api/skill_package.py`：`preview`、`create_skill` | `tests/test_skill_package.py` | 校验相对路径、文件/总大小、SKILL.md、摘要和声明字段；导入目录内容为路径+文本，不执行脚本、不安装依赖。无通用 zip 安装和签名验证链路。 |
| MCP Streamable HTTP Client | `IMPLEMENTED` | `services/agent_runtime/mcp_client.py`：URL 校验、initialize、tools/list、tools/call | `tests/test_mcp_transport.py`、`tests/test_mcp_gateway.py` | 支持 Streamable HTTP；POST 返回 JSON 与 `text/event-stream` 中 JSON-RPC 响应。后者不等于 Legacy SSE 双通道传输。 |
| MCP 远程 Gateway | `PARTIAL` | `services/agent_runtime/mcp_gateway.py`；`services/api/routers/mcp.py` | `tests/test_mcp_gateway.py`、`tests/test_mcp_hub_e2e.py` | 有端点健康探测、允许主机校验、Schema、超时、熔断、审计和远程调用；缺少通用传输适配/完整重试与取消治理。 |
| MCP Server 注册、工具发现/同步 | `PARTIAL` | `services/api/routers/mcp.py`；`services/api/tool_sync.py::synchronize_server_tools` | `tests/test_mcp_manifest.py`、`tests/test_mcp_hub_e2e.py` | 注册/探测/同步可生成工具定义并更新版本；旧 server 与 endpoint API 并存，命名与版本升级策略仍需收敛。 |
| MCP Manifest v1 | `PARTIAL` | `services/api/mcp_manifest.py::validate_manifest`、`apply_manifest_policy`；`contracts/mcp-manifests/remote-readonly.manifest.json` | `tests/test_mcp_manifest.py` | 只接受 Streamable HTTP、单凭据引用和 deny-by-default 策略；明确拒绝不支持的能力。不是完整通用插件/包管理器。 |
| 工具注册/绑定/调用授权 | `IMPLEMENTED` | `services/api/routers/agent.py` 的工具目录/绑定/审批路由；`services/api/routers/mcp.py` JSON-RPC 调用 | `tests/test_tool_registry.py`、`tests/test_mcp_hub_e2e.py`、`tests/test_tool_approvals.py` | 有租户工具定义、Agent 绑定、启停、Schema/risk、执行记录和审批复核。实际执行入口会重新检查绑定与策略。 |
| 风险 Guard 与审批快照 | `IMPLEMENTED` | `services/agent_runtime/approval_gate.py`；`services/agent_runtime/execution.py`；`services/api/routers/agent.py` 审批/执行路由 | `tests/test_tool_approvals.py`、`tests/test_approval_gate.py` | 有风险分类、参数快照摘要、审批人检查、绑定重检及执行审计。外部 Harness 自带工具链未被同一 Guard 完整强制，见下项。 |
| Native Agent 工具执行 | `IMPLEMENTED` | `services/agent_runtime/execution.py`、`services/agent_runtime/tool_policy.py`、`services/api/routers/agent.py` | `tests/test_agent_runtime.py`、`tests/test_tool_approvals.py` | 内建/注册工具通过 IPX 执行路径受策略控制；执行和审批记录独立持久化。 |
| 外部 Harness | `PARTIAL` | `services/agent_runtime/harness.py`、`services/agent_runtime/external.py`、`services/api/routers/agent.py::_execute_external_run` | `tests/test_agent_harness.py`、`tests/test_external_harness.py`、`tests/test_harness_api.py` | 有 Native、JSONL 子进程和基础 ACP；Claude/Codex/OpenCode 是需用户配置命令的 wrapper。外部进程工具事件可记录，但不等于被 IPX 阻断/代理执行，也没有通用隔离沙箱。 |
| Harness 工具调用 Guard | `PARTIAL` | `services/api/routers/agent.py::_execute_external_run`：`emit_governed` 与 `tool_call.out_of_policy` | `tests/test_external_harness.py` | 源码对越权工具事件记录事件/审计，但没有可靠地终止进程并阻止 Harness 已自行执行的工具。ACP permission request 当前取消/记录，不能替代 IPX 审批后恢复执行。 |
| 执行事件、用量与工具审计 | `PARTIAL` | `services/api/execution_events.py`；`services/api/routers/agent.py`；`tool_executions`、`model_usage_records` 查询路由 | `tests/test_agent_events.py`、`tests/test_model_usage.py` | Run events、Tool execution、approval、usage 各有记录；未形成一个覆盖 skill 实际采用、Guard 决策、Harness 外部副作用的统一事件/trace ledger。 |
| Legacy MCP SSE / STDIO Client | `NOT_IMPLEMENTED` | `services/agent_runtime/mcp_client.py` 只见 Streamable HTTP 请求路径；`services/api/mcp_manifest.py` 明确只支持 Streamable HTTP | `tests/test_mcp_transport.py` 仅测 JSON/SSE 响应封装 | 未发现 Legacy SSE 双通道 client 或外部 MCP STDIO client。Harness subprocess 不等同于 MCP STDIO transport。 |
| 前端管理入口 | `PARTIAL` | `desktop/src/app/pages/SkillsPage.tsx`、`McpPage.tsx`、`LocalMcpPage.tsx`、`ToolsPage.tsx`、`HarnessesPage.tsx`、`AgentBoardPage.tsx`、`ApprovalsPage.tsx`、`RunDetailPage.tsx`、`CostsPage.tsx` | 本轮未检查前端测试执行结果 | 页面源码存在；此审计不对每个交互的运行可用性作结论。 |

## 数据模型与迁移证据

- `deployments/postgres/migrations/V102__capability_center.sql` 定义/扩展 Skill 绑定与 Agent Run capability snapshot 数据。
- Skill 定义和不可变版本由 `skill_definitions`、`skill_versions` 使用；Agent 绑定由 `agent_skill_bindings` 使用。
- 工具目录/授权/执行/审批分别落在 `tool_definitions`、`agent_tool_bindings`、`tool_executions`、`tool_approvals` 等模型中，具体变更分散于迁移目录。
- 仓库存在后续迁移文件至 V114；本轮只核对源码/迁移文件，不代表 V1–V114 已在某个数据库成功应用。

## 关键判断

Capability Center 的组成部件大多有实际源码，但它还不是一个对所有执行引擎都具备单一、不可绕过执行语义的统一运行时。最重要的两个具体风险是：Skill snapshot 和 Native prompt 可能不一致；External Harness 工具调用没有被 IPX Guard 完整拦截。
