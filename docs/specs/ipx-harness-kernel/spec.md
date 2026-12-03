# IPX 统一 Harness 内核与插件化架构规格

更新日期：2026-12-01
状态：P0–P4 已实现
关联现状：
- [harness.py](../../../services/agent_runtime/harness.py)：现有 Native/External 适配器
- [agent.py](../../../services/api/routers/agent.py)：`execute_agent_run()` 运行主链路
- [common.py](../../../services/api/routers/common.py)：`knowledge_answer()` RAG 主实现
- [plugin_runtime](../../../packages/plugin_runtime)：L1 声明式插件
- [external-harness-and-worktree](../external-harness-and-worktree/spec.md)：外部 Harness 与协议

## 1. 目标

把 IPX 从「一个把 Agent、RAG、工具、模型调用写死在一起的应用」重构为：

> **统一 Harness 内核 + 可装配插件**：内核只负责运行生命周期、事件、策略与持久化编排；模型、工具、上下文、RAG、Agent 规划都以插件形式接入。

三条硬约束：

1. **内核不认识 RAG 和 Agent**：内核代码不得出现 `knowledge_base_id`、`kb_id`、`knowledge_search`、`planner`、`agent_definition` 等业务概念。
2. **现有能力不退化**：`/api/agent/chat`、`/api/knowledge`、桌面端 Harness Center、外部 Claude/Codex/ACP Harness 在迁移期保持可用。
3. **安全边界不变**：租户不能上传可执行插件代码；L1 声明式 hook、L3 子进程插件各自维持现有权限模型。

非目标（本轮不做）：

- 不实现运行时代码，只定义契约、边界、迁移阶段与验收标准。
- 不做插件市场、插件 SDK 分发、移动端 Runtime Provider。
- 不改变现有企业平台的租户、ACL、审批语义。

## 2. 概念模型

| 概念 | 定义 | 现状对应 |
| --- | --- | --- |
| Kernel | 运行生命周期、事件总线、策略/审批、持久化编排 | `agent.py::execute_agent_run` + `orchestrator.execute_plan` 的一部分 |
| Port | 内核定义的稳定接口，插件实现它 | 目前是直接函数调用 |
| Capability | 插件贡献的一类能力：model/tool/retriever/agent/context/answer | 目前硬编码在路由里 |
| Plugin | manifest + 若干 capability + 配置 + 权限 | `packages/plugin_runtime`（仅 hook） |
| Harness | Kernel + 本次运行装配的插件集合 | `harnesses` 表 + `HarnessAdapter` |

关键变化：**Harness 从「执行适配器」升级为「装配清单」**。`native` / `external` / `claude` / `codex` 不再是内核分支，而是不同的 Agent 插件或传输方式。

```mermaid
flowchart LR
  Client[Desktop / Web / Feishu / CLI] --> API[Harness API 门面]
  API --> Kernel[Harness Kernel]
  Kernel --> P1[Agent 插件]
  Kernel --> P2[RAG 插件]
  Kernel --> P3[Tool 插件]
  Kernel --> P4[Model 插件]
  Kernel --> P5[Context 插件]
  Kernel --> Store[(Run / Event / Usage)]
  P2 --> KB[(Knowledge / Retrieval)]
  P1 --> Model[(LLM Provider)]
```

## 3. 内核边界

### 3.1 内核职责

- Run 状态机：`queued → running → waiting_input | waiting_approval → running → completed | failed | cancelled`。
- 事件：把 `run`、`plan`、`step`、`delta`、`question`、`approval`、`evidence`、`answer`、`done` 统一为版本化事件，写 `run_events` 并推送 SSE。
- 工具执行的治理：权限策略、审批门、沙箱、超时、取消、幂等、检查点。
- 插件装配：按 Harness 配置解析插件、校验能力、注入端口、记录运行快照。
- 持久化：`agent_runs` / `agent_messages` / `agent_run_steps` / `model_usage` / `run_events` 的写入由内核完成，插件不直接写库。

### 3.1.1 审批是恢复点，不是终点

`waiting_approval` 是可恢复的中间态：批准只放行被卡住的那一次调用，运行随后由续跑入口继续执行已保存的计划。

- **逐步骤授权**：批准只覆盖当前步骤；后续步骤若同样需要审批，会生成新的 `tool_approvals` 记录并再次暂停，不存在“一次批准、批量放行”。
- **不新增轮次**：恢复后只继续 checkpoint 里已保存的计划，不再让规划器新增步骤，避免一次批准衍生出新的副作用调用。
- **幂等**：批准路径把结果写回 `agent_tool_executions`；恢复时已完成步骤从账本回放，不会重复调用工具。
- **租约**：续跑入口抢占时写 `resume_owner` / `resume_lease_expires_at` / `lease_generation`；执行期间（含长工具调用）每 45 秒续租，心跳连接是短生命周期连接。租约过期的 `running` 运行由看门狗接管，旧 owner 的写入因 generation 不匹配被拒绝。
- **失败语义**：某一步失败时，不依赖它的步骤继续执行，依赖它的步骤跳过；恢复路径与一次跑完的行为一致（`tests/test_approval_resume.py`）。
- **审计**：每次恢复写 `agent.run.resumed`（带 `approval_id`），运行上累计 `approval_count` / `resume_count`。旧语义（审批直接完成运行）的历史数据由 `scripts/backfill_approval_attribution.py` 补 `agent.run.attribution.backfill` 归因。

#### 接管时仍有在途工具调用

心跳丢失后看门狗会接管。若此时旧执行者还有一个工具调用在跑，最终状态取决于新 owner 读账本的时机：

| 新 owner 读到的账本状态 | 结果 |
| --- | --- |
| `STARTED`（工具尚未回写） | 运行落 `failed`，提示人工核对；旧执行者稍后写入的 `COMPLETED` 成为孤立记录 |
| `SUCCEEDED` | 回放该结果并继续，运行正常完成 |

两种结果都是安全的：工具只执行一次，`failed` 不代表副作用失败。排查时看到“运行 failed 但账本里是 COMPLETED”属于这一分支，不是新问题。

### 3.2 内核端口（Port）

| Port | 职责 | 现有实现 | 目标插件 |
| --- | --- | --- | --- |
| `ModelPort` | chat / stream / token 统计 | `services/model_gateway/client.py` | `ipx.model.openai`（内置） |
| `AgentPort` | 规划或完整运行 | `model_gateway/planner.py` + `execute_agent_run` 内循环 | `ipx.agent.native`、外部 Harness 插件 |
| `ToolPort` | 工具发现与调用 | `agent_runtime/execution.py`、`tool_runtime` | `ipx.tool.*`（workspace/device/mcp） |
| `RetrieverPort` | 证据检索 | `hybrid_retrieval` | `ipx.rag.knowledge` |
| `AnswerPort` | 基于证据/步骤生成最终答案 | `model_gateway/answer.py` | `ipx.rag.knowledge`、`ipx.agent.native` |
| `ContextPort` | 规划前上下文 | `context_engine/bundle.py` | `ipx.context.facts` 等 |
| `PolicyPort` / `ApprovalPort` | 权限与审批 | `tool_policy`、`approval_gate` | 内核内置，不可插件覆盖 |
| `RunStore` / `EventStore` / `UsageStore` | 持久化 | `services/api/database.py`、`execution_events.py` | 内核内置 |

### 3.3 内核禁止事项

- 禁止 `import services.api.routers.*`。
- 禁止读取 `agent_definitions.knowledge_base_id`、`agent_tool_bindings` 等业务表；这些由门面转换成插件配置。
- 禁止实现具体规划算法或检索算法；只能调用端口。

## 4. 统一 Run 契约

```python
@dataclass(frozen=True)
class RunRequest:
    tenant_id: str
    user_id: str
    question: str
    conversation_id: str | None
    harness: str                      # 装配模板 key，如 "ipx.native"
    plugin_config: Mapping[str, Mapping[str, Any]]  # plugin_key -> config
    permission_mode: str              # auto / default / read_only
    metadata: Mapping[str, Any]       # 会话、项目、任务等门面信息

@dataclass(frozen=True)
class RunEvent:
    event_type: str                   # plan / step / evidence / answer / question / done ...
    run_id: str
    sequence_no: int
    payload: Mapping[str, Any]        # 版本化，扩展 contracts/json-schema
```

`RunRequest` 不包含 `agent_id`、`kb_id`。兼容期由门面把：

```text
agent_id + knowledge_base_id
  → harness="ipx.native"
  → plugin_config["ipx.rag.knowledge"] = {"knowledge_base_id": ...}
  → plugin_config["ipx.agent.native"] = {"max_steps": ..., "model_profile_id": ...}
```

### 4.1 关键端口定义

```python
class AgentPort(Protocol):
    def plan(self, request: RunRequest, tools: list[ToolSpec],
             context: ContextBundle) -> list[Step]: ...
    def compose(self, request: RunRequest, outcomes: list[StepOutcome],
                context: ContextBundle) -> Answer | None: ...

class AgentRuntimePort(Protocol):
    """外部 Harness：自己拥有循环，内核只负责生命周期与事件。"""
    async def execute(self, request: RunRequest, emit: EventSink) -> RunResult: ...

class RetrieverPort(Protocol):
    def retrieve(self, request: RunRequest, query: str,
                 scope: RetrievalScope) -> list[Evidence]: ...

class AnswerPort(Protocol):
    def compose(self, request: RunRequest, question: str,
                evidence: list[Evidence], outcomes: list[StepOutcome]) -> Answer: ...
```

`Evidence` 至少包含 `evidence_id / source / title / url / score / excerpt`；`Answer` 至少包含 `text / citations / usage`。

## 5. 插件模型

### 5.1 信任级别

| 级别 | 形态 | 能力 | 安全边界 |
| --- | --- | --- | --- |
| L1 | 租户声明式插件 | 仅 `tool.pre_invoke` / `tool.post_invoke` hook | 无代码，现有 `plugin_runtime` 规则不变 |
| L2 | 内置进程内插件 | 贡献 model/tool/retriever/agent/context/answer | 只能来自仓库白名单，租户只能启停与配置 |
| L3 | 外部子进程插件 | 通过 `ipx-jsonl` / ACP 执行 | 现有外部 Harness 模型，平台无法约束其内部权限 |

**决策**：租户插件永远不能提供 `entrypoint`；`plugins.entrypoint` 只对 `trust_level='builtin'` 生效，且必须命中代码内注册表。这样避免把「装配」变成任意代码执行入口。

### 5.2 Manifest

```json
{
  "key": "ipx.rag.knowledge",
  "name": "Knowledge RAG",
  "version": "1.0.0",
  "trust": "builtin",
  "capabilities": [
    {"type": "retriever", "id": "knowledge"},
    {"type": "tool", "id": "knowledge_search"},
    {"type": "answer", "id": "grounded"}
  ],
  "config_schema": {
    "type": "object",
    "properties": {
      "knowledge_base_id": {"type": "string"},
      "prefetch": {"type": "boolean", "default": true},
      "top_k": {"type": "integer", "minimum": 1, "maximum": 50}
    }
  },
  "permissions": ["knowledge:read", "tool:execute"],
  "hooks": []
}
```

现有 `plugins` 表新增（迁移 V070+）：

- `trust_level text not null default 'declarative'`
- `capabilities_json jsonb not null default '[]'`
- `config_schema_json jsonb not null default '{}'`
- `entrypoint text`（仅 builtin，不允许租户写入）

新增运行快照表 `run_plugins(run_id, plugin_key, version, config_digest, capabilities_json)`，保证一次运行可复现当时装配了哪些插件。

### 5.3 生命周期与校验

1. 门面解析 Harness → 插件清单。
2. 内核按 `PluginRegistry` 解析：内置注册表 + 租户启用记录。
3. 校验：manifest 格式、能力类型、配置 schema、权限与租户策略的交集；失败 fail-closed，拒绝启动该 Run。
4. 依赖解析：例如 `ipx.rag.knowledge` 依赖 `model` 能力；缺失则报明确错误，不静默降级。
5. 运行快照落库，再进入状态机。

#### 5.3.1 Profile 与依赖解析（已实现）

- Manifest 新增 `requires` / `optional_requires`（`type` + `id` + 可选版本范围）、`compatibility`（内核 API 范围）、`lifecycle_scope`（`application` / `workspace` / `run`）。
- `PluginRegistry` 注册期拒绝重复 key 与重复能力提供者；解析期按依赖闭包自动拉入提供者，依赖排在依赖方之前，循环依赖报完整链路，缺失依赖报 `owner -> requires type:id`，内核版本不兼容在 Run 创建前失败。`resolve(required=...)` 同时接受 `"retriever"` 与 `"retriever:knowledge"`。
- [profile.py](../../../services/harness_kernel/profile.py)：`ProfileLayer` 有序叠加（IPX 默认 → 工作区/项目 → 用户选择），后层按配置键覆盖前层，`enabled: false` 移除插件；输出 `ResolvedProfile`（插件顺序、版本、配置、每项配置来源层、sha256 摘要），可直接作为 Run 的 `plugin_config` 输入。
- Profile 只含插件 `key` 与 `config`；`entrypoint` / `module` / `command` 等代码字段在解析入口直接拒绝。
- 验收测试：`tests/test_plugin_resolution.py`。

#### 5.3.2 生命周期与作用域（已实现）

- [lifecycle.py](../../../services/harness_kernel/lifecycle.py)：插件 `start(context) -> disposer`，支持同步/异步；无运行时实现的声明式插件可没有 starter。
- 清理按启动的逆序执行（消费者先于其依赖停止）；`dispose()` 幂等，重复调用不再执行，单个 disposer 失败不会跳过其余清理，最后聚合为 `PluginDisposeError`。
- 启动失败逆序回滚已启动插件并抛 `PluginStartError`，不留下半注册状态。
- 每个装配只有一个 `LifecycleScope`；声明为 `run` 的插件不能挂到 `application` 装配（反之亦然），把作用域错配变成启动前失败。
- `run_plugin_scope(...)` 是 Run 作用域的异步上下文管理器：无论完成、取消还是异常，退出时释放 listener、临时文件与订阅；恢复时重新进入即重建 Run 资源，已冻结的计划由 `HarnessEngine.plan` 的 `existing_plan` 复用。
- `PluginHost.apply(layers)` 原子热更新：先解析并启动新装配，成功后才停止旧实例；解析或启动失败时旧实例保持运行。
- 验收测试：`tests/test_plugin_lifecycle.py`。

#### 5.3.3 类型化扩展点（已实现）

[hooks.py](../../../services/harness_kernel/hooks.py) 只开放四个横切点，其余调用仍走 Port：

| 扩展点 | 版本 | 允许的 kind | 默认超时 | 错误策略 | 审计事件 |
| --- | --- | --- | --- | --- | --- |
| `run.before_start` | v1 | observer / transformer | 2000ms | fail | `execution.hook.run.before_start` |
| `tool.before_execute` | v1 | observer / decision / transformer | 2000ms | fail | `execution.hook.tool.before_execute` |
| `tool.after_execute` | v1 | observer / transformer | 500ms | isolate | `execution.hook.tool.after_execute` |
| `answer.before_emit` | v1 | observer / transformer | 500ms | isolate | `execution.hook.answer.before_emit` |

- Observer 只读：返回值忽略、异常始终隔离，坏监听不会失败一次 Run。
- Transformer 按 `(priority, 注册顺序)` 执行，后者输入取前者输出，返回值必须仍是该扩展点的 payload 类型；`fail` 点失败即中止，`isolate` 点保留上一个 payload 并记录错误。
- Decision 只能拒绝：仅允许 `kernel=True` 的 hook 注册；任一拒绝即 `allowed=False` 并跳过全部 transformer，普通插件无法放行内核已拒绝的调用。
- 审计事件带扩展点、hook key、kind、payload 版本、结果（ok/error/timeout/denied）、耗时与 `run_id`；审计 sink 自身失败不会影响运行。
- 超时只作用于异步 handler；同步 handler 就地执行且应保持轻量。
- 验收测试：`tests/test_harness_hooks.py`。

#### 5.3.4 诊断与开发者工具（已实现）

- [diagnostics.py](../../../services/harness_kernel/diagnostics.py)：
  - `inspect_harness(layers, registry)`：输出插件顺序、信任级别、作用域、启用原因（`selected` / `dependency`）、来源层、提供的能力、依赖及其提供者、每项配置的覆盖层与最终摘要。
  - `validate_manifest(payload, registry)`：不导入、不执行插件代码，静态检查契约形状、未知字段与代码字段、内核兼容范围、能力冲突、依赖可解析性（可选依赖缺失记 warning）。
  - `render_docs(registry)`：从 `EXTENSION_POINTS`、`PluginManifest` 字段、`ports.py` 与注册表生成参考文档和示例 manifest，避免文档与契约漂移。
- [testing.py](../../../services/harness_kernel/testing.py)：为全部 Port 提供 fake，插件作者可用 `isinstance(fake, SomePort)` 做独立契约校验。
- CLI（`cli/ipx.py`，入口 `ipx`）：`ipx harness inspect <profile>`（`--required` 可重复、`--json`）、`ipx harness docs`、`ipx plugin validate <manifest>`（`--json`；不合法退出码 1）。三者均在本地运行，不依赖 API 服务。
- 验收测试：`tests/test_harness_diagnostics.py`。

## 6. RAG 插件

RAG 从「路由里的 `kb_id` 分支」变成 `ipx.rag.knowledge` 插件：

- 贡献 `RetrieverPort`：封装 `hybrid_retrieval.retrieve()`、ACL 过滤、context facts。
- 贡献工具 `knowledge_search`：Agent 循环中可显式调用。
- 贡献 `AnswerPort`：封装 `generate_answer()` / `stream_answer()` 与引用裁剪。
- 贡献 `ContextPort`：预取证据注入规划上下文（`prefetch=true` 时）。

迁移后：

- `/api/knowledge` 与 `/api/agent/chat` 都通过同一插件执行 RAG，引用与流式行为保持一致。
- 无知识库的 Agent 不再需要「过滤 knowledge_search 工具」这类特判：未装配 RAG 插件就没有这个工具。
- 引用与证据写入 `run_events` 的 `evidence` 事件，并保留 `agent_messages.citations_json` 兼容。

## 7. Agent 插件

Agent 规划与循环策略从 `execute_agent_run` 中抽出：

- `ipx.agent.native`：贡献 `AgentPort` + `AnswerPort`。
  - 内部继续使用现有 LLM planner、确定性 planner、`max_steps`、`ask_user` 等逻辑。
  - `ask_user` 的暂停/恢复由**内核**负责：内核产生 `waiting_input`，回答到达后回到 Agent 插件继续组装结果，而不是把回答当最终答案回显。
- 外部 Harness（Claude/Codex/OpenCode/ACP）：实现 `AgentRuntimePort`，内核只负责 Run 生命周期、事件、用量、取消与审批能力声明。
- 工具选择、权限、审批、沙箱仍由内核的 `ToolPort` + `PolicyPort` 统一治理，Agent 插件只拿到被允许的工具清单。

这样 `native` 与 `external` 的差异被归一为「Agent 插件是否自己拥有循环」，内核不需要 `if external_harness:` 分支。

## 8. API 与兼容

新增通用门面（迁移期与旧接口并存）：

- `POST /api/harness/runs`、`GET /api/harness/runs/{id}`、`GET /api/harness/runs/{id}/events`、`POST /api/harness/runs/{id}/cancel`
- `GET /api/harness/plugins`：列出可用插件与能力
- 保留 `POST /api/agent/chat`：内部转换为 `RunRequest`，行为与响应保持兼容（`status/mode/question/answer/citations`）。

事件契约：`contracts/json-schema/execution-run-event.v1.schema.json` 新增 `evidence`、`plugin` 事件类型；`execution_events.py::PERSISTED/map_event()` 同步。旧客户端忽略未知事件即可。

## 9. 目录建议

```text
services/harness_kernel/
  contracts.py      # RunRequest / RunEvent / Evidence / Step / Answer
  ports.py          # Protocol 定义
  engine.py         # 状态机 + 通用循环
  registry.py       # 内置插件注册表 + 能力协商
  stores.py         # Run/Event/Usage 的数据库适配
services/harness_plugins/
  agent_native/     # 现有 planner + answer + ask_user
  rag_knowledge/    # retriever + knowledge_search + grounded answer
  tools_workspace/  # 从 execution.py 抽出的工作区工具
  tools_device/     # 设备/computer_use 工具
  model_openai/     # profile_client 的插件封装
packages/plugin_runtime/   # L1 声明式 hook，保持不变
services/agent_runtime/    # 迁移期保留，逐步瘦身为兼容层
```

## 10. 迁移阶段与验收

### P0：契约与测试骨架

- 新增 `contracts/json-schema/harness-*.v1.json`（放在现有目录，`scripts/validate_contracts.py` 会自动扫描）与 `services/harness_kernel/contracts.py`、`ports.py`、`registry.py`。
- 新增契约测试：`tests/test_harness_contracts.py`、`tests/test_plugin_registry.py`。
- 验收：不改变任何现有接口；`npx tsc --noEmit` 与现有 pytest 全绿。

### P1：内核抽取（行为不变）

- 新增 `services/harness_kernel/engine.py`：`HarnessEngine.plan/execute` + `RunBindings`，包装现有 planner、计划构建与执行循环；内核不导入路由或数据库。
- `execute_agent_run` 改为构造 `RunRequest` 调用内核；checkpoint、direct_answer、事件顺序与响应字段保留在门面。
- RAG/答案适配器延后到 P2，与 `ipx.rag.knowledge` 插件一起抽出。
- 验收：
  - 新增 `tests/test_harness_engine.py`，覆盖复用已有计划、规划上下文注入、计划归一化与取消透传。
  - 现有 `tests/test_agent_questions.py`、`test_agent_stream.py`、`test_chat_model_selection.py`、`test_run_events.py` 全部通过。
  - `grep -R "knowledge_base_id\\|knowledge_search" services/harness_kernel` 无结果。
  - 黄金对话的 `run_events` 序列与迁移前一致（新增事件除外）。

### P2：RAG 插件化

- 新增 `services/harness_plugins/rag_knowledge/`：`MANIFEST` 声明 retriever/tool/answer 能力，检索、ACL 过滤、上下文与回答逻辑集中在这里。
- `/api/knowledge`（经 `common.knowledge_answer` 兼容入口）与 Agent 的 `knowledge_search` 共用同一实现，引用、上下文与流式行为一致。
- Agent 门面按知识库装配插件：未装配时不向规划器暴露 `knowledge_search` / `compare_versions`，计划中的 `knowledge_base_id` 由插件写入。
- `RetrieverPort` / `AnswerPort` 的正式端口适配留到 P3，与 `ipx.agent.native` 一起接入内核。
- 验收：
  - 新增 `tests/test_rag_plugin_parity.py`：同一问题经知识库问答与 Agent 运行得到一致答案与引用。
  - 同一测试验证未装配 RAG 插件时规划器看不到知识类工具。

### P3：Agent 与外部 Harness 插件化

状态：已实现。

决策（与 P0–P2 保持兼容）：

1. `ipx.agent.native` 是内置 Agent 插件，只负责「规划装配 + ask_user 计划归一化 + 直接回答提示词」；不写库、不导入路由，规划仍走 `HarnessEngine.plan()`。
2. 外部 Harness 统一为 `ipx.agent.external` 插件并实现 `AgentRuntimePort.execute(request, emit)`；`claude` / `codex` / `acp` / `opencode` 只是该插件的配置（kind + protocol），门面不再按 kind 分支。
3. 新 `/api/harness/*` 是旧接口的薄门面：创建 Run 复用 `execute_agent_run`，查询/事件/取消分别复用 `runs.get_run`、`runs.get_run_events`、`agent.cancel_agent_run`；响应字段与 `/api/agent/*` 一致，不新增持久化结构。
4. `harness_started` 由外部 Runtime 插件在启动子进程前发出；门面只负责步骤/消息/用量落库与终态事件，事件顺序不变。
5. `ask_user` 的暂停/恢复仍由门面与 `agent_run_questions` 承担；插件只提供 `is_plain_greeting()` 与 `normalize_plan()`，回答后复用 checkpoint 重放计划并继续执行，不把回答当最终答案回显。

落地清单：

| # | 文件 | 变更 |
| --- | --- | --- |
| 1 | `services/harness_plugins/agent_native/__init__.py` | 新增 `MANIFEST`、`assemble()`、`NativeAgent.bindings()/plan()`、`normalize_plan()`、`is_plain_greeting()`、`DIRECT_ANSWER_PROMPT`；从 `agent.py` 迁入对应逻辑 |
| 2 | `services/harness_plugins/agent_runtime/__init__.py` | 新增 `MANIFEST`、`assemble()`、`ExternalAgentRuntime.execute(request, emit)`；内部委托 `run_external_harness` 并先发 `harness_started` |
| 3 | `services/harness_plugins/__init__.py` | 新增 `BUILTIN_MANIFESTS` 与 `builtin_registry()`，供 `/api/harness/plugins` 与测试复用 |
| 4 | `services/api/routers/models.py` | 新增 `HarnessRunRequest`（`knowledge_base_id` 可选，其余字段同 `AgentRunRequest`） |
| 5 | `services/api/routers/harness.py` | 新增 `POST /api/harness/runs`、`GET /api/harness/runs/{id}`、`GET /api/harness/runs/{id}/events`、`POST /api/harness/runs/{id}/cancel`、`GET /api/harness/plugins`；查询/事件/取消直接复用现有实现 |
| 6 | `services/api/routers/__init__.py` | 注册 `harness.router`；既有路由顺序不变 |
| 7 | `services/api/routers/agent.py` | 原生分支改用 `agent_native` 装配 `RunBindings`；外部分支改用 `agent_runtime` 插件执行；删除已迁出的私有函数 |
| 8 | `tests/test_harness_api.py` | 新增：通用接口创建/查询/事件/取消、插件清单、外部 Harness 经新接口的回归、`ask_user` 追问→回答→继续、ask_user-only 计划归一化 |

验收：

- 外部 `claude`/`codex`/`acp` 运行仍产生 `harness_started`、步骤、用量与完成事件，事件顺序与迁移前一致。
- `ask_user` 中断/恢复测试覆盖「追问 → 回答 → 继续」：回答后 Run 完成，最终 answer 来自后续工具步骤，而不是回答文本回显。
- 验证命令：
  - `python3 -m pytest tests/test_harness_api.py tests/test_external_harness.py tests/test_agent_harness.py tests/test_agent_questions.py tests/test_agent_stream.py tests/test_run_events.py tests/test_agent_runtime.py tests/test_harness_engine.py tests/test_rag_plugin_parity.py tests/test_harness_contracts.py tests/test_plugin_registry.py -q`
  - `python3 scripts/validate_contracts.py`
  - `grep -R "knowledge_base_id\\|knowledge_search" services/harness_kernel` 无结果。

### P4：对外 Harness

状态：已实现。

决策：以 L3 `ipx-jsonl` 协议暴露一个独立 CLI 适配器，而不是复制第二套执行内核：

- 新增 `services/harness_cli/`：`python -m services.harness_cli` 从 stdin 读取一条 `{"type":"run", ...}`，通过通用 Harness API 创建 Run，轮询事件并翻译为 L3 事件写到 stdout。
- 配置：`--base-url` / `--token` / `--agent-id` / `--knowledge-base-id` / `--timeout`，同名的 `IPX_HARNESS_*` 环境变量可替代；token 从租户身份解析，CLI 不直接连数据库。
- 事件映射：工具事件 → `tool_call` / `tool_result`；用量 → `usage`；追问 → `message`；终态成功 → `final`（答案与引用来自 Run 详情）；失败/取消 → `error`；等待期间发 `heartbeat`。
- `GET /api/runs/{id}`（及通用门面）补充 `citations`，供 `final` 透传引用；其余字段不变。
- 不新增持久化与内核改动。`ask_user` 的答案由上层平台回答：CLI 只转达问题并继续等待，L3 传输不支持反向回答。

验收：

- `tests/test_harness_cli.py` 覆盖事件翻译、成功/失败会话、HTTP 客户端请求形状与协议错误。
- CLI 可作为外部 Harness 的 `command` 启动：`python -m services.harness_cli --agent-id <native-agent>`（token 经 `config.env` 传入）。
- 旧接口与 P0–P3 回归全部通过。

## 11. 风险与决策记录

| 决策 | 选择 | 理由 |
| --- | --- | --- |
| 内核是否感知知识库 | 否，全部转插件配置 | 这是 RAG 可插拔的前提 |
| 租户插件能否带代码 | 否，仅 L1 声明式；代码插件只能 builtin | 避免任意代码执行与越权 |
| 外部 Harness 形态 | 实现 `AgentRuntimePort` | 取消 `if external_harness` 分支 |
| `ask_user` 归属 | 内核交互状态 | 回答不再被当作最终答案回显 |
| 外部 Harness 的 `harness_started` 归属 | Runtime 插件发出 | 插件拥有自己的循环，门面只做持久化 |
| 通用 Harness API 的数据模型 | 复用 `agent_runs` / `execution_runs` / `run_events` | 新旧接口共享同一事实源，迁移期可直接对比 |
| 对外 Harness 形态 | 独立 CLI 适配器 + L3 协议，复用通用 API | 不复制执行内核，保持单一事实源 |
| 兼容策略 | 旧 API 门面 + 运行快照 | 迁移期可回滚、可对比 |

开放问题（评审时拍板）：

1. RAG 的知识库绑定放在 Agent 配置还是 Harness 插件配置？建议两者都支持，运行快照记录最终值。
2. `plugins` 表是否与 `harnesses` 合并为一张「装配模板」表？建议保留两表：插件是能力，Harness 是装配。
3. 证据是否必须独立落表（`run_evidence`），还是只进事件与 `citations_json`？建议独立落表，便于审计与回放。
4. P4 是否要做独立 CLI/SDK，取决于是否需要把 IPX 内核嵌入其他产品。
