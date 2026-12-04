# IPX Capability Center 运行时调用链

审计日期：2026-12-04（Asia/Shanghai）  
依据：仓库源码和现有测试代码；没有运行测试或服务。测试路径仅为已有测试证据。

## 实际运行架构图

```mermaid
flowchart TD
  UI[Desktop / API caller] --> API[FastAPI Agent API]
  API --> CAP[Capability Resolver]
  CAP --> SKILLDB[(skill_definitions / skill_versions / agent_skill_bindings)]
  CAP --> TOOLDB[(tool_definitions / agent_tool_bindings)]
  CAP --> HEALTH[MCP endpoint / device state]
  CAP --> SNAP[agent_runs.capability_snapshot_json]
  API --> CTX[Context Engine build_context]
  CTX --> NATIVE[Native Agent loop]
  API --> EXT[External Harness JSONL / ACP]
  NATIVE --> GUARD[Tool policy + approval gate]
  GUARD --> MCP[MCP client / internal MCP API]
  MCP --> GW[Remote MCP gateway]
  GW --> REMOTE[Remote Streamable HTTP MCP server]
  GW --> AUDIT[(tool_executions / audit / run events)]
  API --> APPROVAL[Tool approval API]
  APPROVAL --> GW
  API --> EVENTS[(Run events / usage records)]
```

## 启动时 Capability 解析

1. `services/api/routers/agent.py` 的 Agent Run 创建路径调用 `services/agent_runtime/capabilities.py::resolve_capabilities`。
2. Resolver 汇总 Skill、Tool、设备在线状态、MCP endpoint health 等；输出通过 `snapshot_payload` 写入 `agent_runs.capability_snapshot_json`，并发出 `skill_selection_resolved` / `capabilities_resolved` 运行事件。
3. Agent Run 将同一 `capability_snapshot["skills"]["selected_skills"]` 传给 Context Engine 的 `build_context(resolved_skills=...)`；Native prompt 和外部 Harness 的 `skills_text` 均消费同一解析结果。
4. Run 主路径不在 prompt 构建时再次查询或排序 Skill；非 Run 的其他 `build_context` 调用仍可使用其原有自动选择逻辑。注意持久化 `snapshot_payload` 当前只保存摘要字段、不含 Skill 正文；跨进程恢复是否能完全复用原正文尚未实现/验证。

证据：`services/agent_runtime/capabilities.py`（`resolve_capabilities`、`snapshot_payload`、`render_selected`）；`services/api/routers/agent.py`（Run 初始化）；`services/context_engine/bundle.py`（`_skill_items`）。测试代码：`tests/test_capabilities.py`、`tests/test_skill_engine.py`，未运行。

## Native 工具执行链

```text
LLM tool call
  -> Agent Runtime tool policy
  -> 检查工具是否绑定/启用及风险级别
  -> 高风险时生成参数快照并等待审批
  -> 获批后重检绑定与参数摘要
  -> IPX MCP/Tool dispatch
  -> Remote MCP Gateway schema/host/timeout/circuit checks
  -> tool execution + audit/run events
```

- Guard 与审批：`services/agent_runtime/approval_gate.py`、`services/agent_runtime/execution.py`。
- API 最终执行及审批恢复：`services/api/routers/agent.py`。
- MCP tool call：`services/api/routers/mcp.py`，并连接 `services/agent_runtime/mcp_gateway.py`。
- 外部 HTTP MCP client：`services/agent_runtime/mcp_client.py`。
- 远程 server 工具同步：`services/api/tool_sync.py::synchronize_server_tools`。

工具执行权限由 dispatch 阶段重新检查；Capability snapshot 是可解释性/运行配置快照，不应当视为长期有效授权凭证。

## External Harness 调用链及边界

```text
Agent API -> resolve_harness -> JSONL/ACP subprocess -> emitted events -> run events / steps / usage
```

`services/agent_runtime/harness.py` 解析 Harness 类型和能力；`services/agent_runtime/external.py` 管理进程、JSONL/ACP 协议、超时、环境变量 allowlist；`services/api/routers/agent.py::_execute_external_run` 处理事件。

`tool_call_started` 会经过 `emit_governed` 做允许名称核对；不在策略中的调用会产生 out-of-policy 事件/审计，但源码没有证明该事件能阻止外部 Harness 在自身进程中直接执行工具。ACP permission 请求会被记录并取消。因而外部 Harness 运行不能等同于 Native MCP Gateway Guard 的执行安全保证。

## 记录与观测

- Run 生命周期和事件：`services/api/execution_events.py`、Agent API。
- Tool 执行与审批：`tool_executions`、`tool_approvals` 和 Agent API 路由。
- 模型用量：`model_usage_records` 与 `/api/model-usage`。
- Skill 当前记录的是解析/选择类事件和 Run snapshot；未看到能证明某个 Skill 指令实际影响了回答的可靠执行证据。

## 有针对性的现有测试（未执行）

- Resolver / scope / binding / explicit/off：`tests/test_capabilities.py`。
- Skill immutable version / visibility / tenant：`tests/test_skill_engine.py`。
- MCP HTTP response formats：`tests/test_mcp_transport.py`。
- MCP remote gateway / manifest / hub：`tests/test_mcp_gateway.py`、`tests/test_mcp_manifest.py`、`tests/test_mcp_hub_e2e.py`。
- Harness API/event/timeout/ACP：`tests/test_agent_harness.py`、`tests/test_external_harness.py`、`tests/test_harness_api.py`。
- Tool approvals and guard: `tests/test_tool_approvals.py`、`tests/test_approval_gate.py`。
