# IPX Capability Center 缺口与优先级

审计日期：2026-12-04（Asia/Shanghai）  
结论基于源码、迁移文件和仓库现有测试代码；本轮未执行测试、未启动服务。测试文件路径不表示测试已通过。

## P0：安全语义与快照一致性

### 实施跟进（2026-12-04）

- Skill 快照分叉已在代码中修正：Agent Run 将 `resolve_capabilities` 返回的 `selected_skills` 直接传入 `build_context(resolved_skills=...)`，Native prompt 不再重新查询/排序技能，也沿用解析时确定的绑定版本正文。涉及 `services/api/routers/agent.py` 与 `services/context_engine/bundle.py`。
- External Harness 工具已改为 fail-closed：只要子进程报告 `tool_call_started`，API 记录阻断事件与审计并抛出 `ExternalHarnessError`，运行器随后终止子进程。涉及 `services/api/routers/agent.py::_execute_external_run`。
- 安全边界仍有限：JSONL/ACP 是外部进程协议，IPX 无法证明 Harness 在发出 `tool_call_started` 事件前没有自行产生副作用。因此当前处理是发现事件后尽快终止，而不是可信的前置沙箱。要支持外部 Harness 工具，仍需让调用经由 IPX Tool Gateway/Guard Proxy，并且外部进程本身禁止直连工具。
- 本次未运行测试；不能据此宣称回归通过。


### 1. External Harness 工具调用 Guard（已采取 fail-closed 缓解）

- 状态：`PARTIAL`，原有静默放行路径已改为事件触发即终止；前置隔离仍未完成。
- 证据：`services/api/routers/agent.py::_execute_external_run` 的 `emit_governed` 会核对名称并对 out-of-policy 事件记审计；但没有证据显示它能阻断 Harness 进程自行执行的原生工具。ACP permission request 当前走记录/取消。
- 影响：事件触发后会 fail-closed，但仅凭子进程上报事件仍不能证明副作用发生前已被拦截，也没有让获批参数经 Gateway 执行。
- 后续：将外部工具调用协议改为 IPX Proxy/Guard 前置代理，并在 Harness 配置中禁用原生工具；通过 allow/deny/approval 对照集成测试证明副作用只能由 Gateway 触发。
- 现有测试参考（未运行）：`tests/test_external_harness.py`、`tests/test_harness_api.py`。

### 2. Capability Snapshot 与 Native 实际注入的 Skill（代码路径已统一）

- 状态：`IMPLEMENTED`（本地代码已改；待回归验证）。
- 证据：Run 创建在 `services/api/routers/agent.py` 中先调用 `resolve_capabilities` 并保存 snapshot，之后将同一 `selected_skills` 传给 `build_context(resolved_skills=...)`；`services/context_engine/bundle.py::_skill_items` 对预解析列表直接渲染，不重新查询或排序。原 auto 路径仍保留给非 Run 调用者。
- 影响：Agent Run 的 Native prompt 与 Resolver 选出的技能集/版本保持一致；需回归验证 prompt 渲染和上下文预算截断后的一致性。
- 后续：把最终实际注入的 Skill ID/version/hash（包括预算截断结果）落为运行事件，并让恢复执行从持久化快照读取同一列表。
- 现有测试参考（未运行）：`tests/test_capabilities.py`、`tests/test_skill_engine.py`；需要新增端到端断言。

## P1：审批、传输和执行治理

### 3. 外部 Harness 审批无法自然恢复其被暂停的原生调用

- 状态：`PARTIAL`。
- 证据：`services/api/routers/agent.py::_execute_external_run` 处理 ACP permission request 时取消请求；没有通用 resume/continue 协议把已批准的同一参数送回 Harness 并绑定审批摘要。
- 影响：UI/飞书审批记录不自动构成 Harness 工具调用的有效授权闭环。
- 建议：只对能暂停并传回原始参数的适配器启用受控审批；审批后用同一参数摘要，经 Guard Proxy 执行；不支持时明确拒绝高风险工具能力。

### 4. MCP transport 只实现 Streamable HTTP

- 状态：Streamable HTTP `IMPLEMENTED`；Legacy SSE 和 MCP STDIO Client `NOT_IMPLEMENTED`。
- 证据：`services/agent_runtime/mcp_client.py`；`services/api/mcp_manifest.py::SUPPORTED_TRANSPORTS` 仅包含 `streamable_http`/`http`；`tests/test_mcp_transport.py` 测的是 JSON 和 event-stream 响应格式，而非 Legacy SSE 双通道。
- 影响：市场上只提供 Legacy SSE 或 STDIO 的 MCP Server 无法直接由此 Client 接入。Harness 子进程不等同于 MCP STDIO。
- 建议：定义 transport adapter 协议，再逐个实现 HTTP/Legacy SSE/STDIO；STDIO 必须具备命令 allowlist、环境隔离、资源限制和进程生命周期控制。

### 5. Capability 状态有时效性，调用前仍需统一 recheck

- 状态：Resolver 有状态快照，授权本身部分在 dispatch 重检。
- 证据：`services/agent_runtime/capabilities.py` 设备在线状态缓存 5 秒；MCP health 与 Tool binding/risk 会在注册/dispatch 路径另行读取。
- 影响：Run snapshot 不能代表运行期间状态；若调用入口遗漏重检，就可能使用过期的在线/绑定/风险信息。
- 建议：明确 snapshot 用于解释与复现，dispatch 的单一 Guard 是最终授权决策点；统一其输入/版本并将 decision、policy version、binding version 写入每次执行记录。

## P2：可安装性、版本和可运维性

### 6. Skill 包格式和供应链治理有限

- 状态：`PARTIAL`。
- 证据：`services/api/skill_package.py` 接收本机相对路径和文件文本，校验大小、路径、SKILL.md、摘要及有限 manifest；不运行脚本、不安装依赖。未发现 zip 包签名、发布者验证或兼容矩阵。
- 建议：先保持纯声明型 Skill；增加规范化归档上传、签名/来源、版本兼容、导入回滚和扫描。任何可执行扩展应另建隔离执行服务，不放入 Skill prompt loader。

### 7. 注册 API 与 MCP Server 版本演进模型未收敛

- 状态：`PARTIAL`。
- 证据：`services/api/routers/mcp.py` 同时存在 `/api/mcp/servers` 和 `/api/mcp/endpoints` 管理路径；`services/api/tool_sync.py` 通过 schema/description 变化更新工具版本并保留部分 binding 属性；工具对外命名按 server name 与 remote name 拼接。
- 建议：选择一个规范 Server lifecycle API；稳定 tool identity（server ID + remote tool ID），显式提供兼容性、弃用与 binding migration 策略。

### 8. Tool 自动重试、取消和多实例管理不完整

- 状态：`PARTIAL`。
- 证据：`services/agent_runtime/mcp_gateway.py` 有 timeout/circuit/schema/audit，但当前源码未展示通用安全重试、调用取消、并发配额和多实例健康选择的统一策略。
- 建议：区分只读可重试与副作用不可重试；传递幂等键；支持调用取消；记录 endpoint 选择、重试决策和每次尝试。

### 9. Skill 实际采用与遵循情况无法可靠度量

- 状态：`PARTIAL`。
- 证据：Capability selection events/snapshot 在 `services/api/routers/agent.py`；没有发现每个 Skill 指令进入 prompt、被引用/采用的统一结果账本。
- 建议：先记录实际注入的 Skill version/hash 和 prompt section；“遵循”属于模型行为评估，不应伪装成确定性调用统计。

### 10. 全链路监控和成本关联不统一

- 状态：`PARTIAL`。
- 证据：Run events、Tool executions、approvals、model usage 分散在 `execution_events.py`、Agent API 和各表/路由。
- 建议：用 trace/run ID、tenant、agent、skill/tool version、policy decision 统一关联；提供失败原因、延迟、调用成本及审计查询。

## 推荐实现顺序

1. 封堵外部 Harness 原生工具旁路：默认禁止，未授权立即中止；明确哪些工具必须通过 IPX Guard Proxy。
2. 统一 Capability Snapshot：Run 启动只解析一次，所有 Harness/Native/context/recovery 消费同一快照，确保 Skill binding version pin 生效。
3. 为工具执行建立单一最终授权点和版本化审计记录；对高风险副作用明确幂等与恢复规则。
4. 收敛 MCP Server/Tool lifecycle 和稳定 ID、版本兼容策略。
5. 按需求补充 Legacy SSE/STDIO adapter 与运行隔离。
6. 完善 Skill 包供应链、全链路监控、配额、取消及端到端故障测试。
