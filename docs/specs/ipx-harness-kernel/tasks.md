# IPX Harness 内核 P3 实施任务

关联规格：[spec.md](./spec.md) §10 P3
状态：已完成

## 任务

- [x] **P3-1 原生 Agent 插件**：新增 `services/harness_plugins/agent_native/__init__.py`
  - `MANIFEST`（`ipx.agent.native`，capabilities：agent/plan、answer/compose、tool/ask_user）。
  - `assemble(question, tools, planner, existing_plan, context)` 返回 `NativeAgent`。
  - `NativeAgent.bindings()` 构造与原 `execute_agent_run` 等价的 `RunBindings`（`plan_factory=build_plan`、`normalize_plan` 绑定当前问题）。
  - `NativeAgent.plan(request, engine)` 调用 `HarnessEngine.plan()`。
  - 迁入 `is_plain_greeting()`、`normalize_plan()`（原 `_normalize_plan_questions` 及两个辅助函数）、`DIRECT_ANSWER_PROMPT`。
  - 约束：不得导入 `services.api.routers.*` 或数据库。

- [x] **P3-2 外部 Harness 插件**：新增 `services/harness_plugins/agent_runtime/__init__.py`
  - `MANIFEST`（`ipx.agent.external`，capability：agent/external-runtime）。
  - `assemble(config, kind, workspace_dir, agent_id)` 返回 `ExternalAgentRuntime`。
  - `ExternalAgentRuntime.execute(request, emit)` 先发 `harness_started`，再委托 `run_external_harness`，返回其 `ExternalResult`（含 answer/citations/usage/steps）。

- [x] **P3-3 插件清单入口**：更新 `services/harness_plugins/__init__.py`
  - `BUILTIN_MANIFESTS = (agent_native.MANIFEST, rag_knowledge.MANIFEST, agent_runtime.MANIFEST)`。
  - `builtin_registry()` 每次返回注册好全部内置插件的 `PluginRegistry`。

- [x] **P3-4 Agent 门面改造**：更新 `services/api/routers/agent.py`
  - 原生分支：用 `agent_native.assemble(...)` 生成 `bindings`，`native.plan(RunRequest(...), HARNESS_ENGINE)`；`RunRequest.plugin_config` 写入 `ipx.agent.native`（`max_steps`）与已装配的 `ipx.rag.knowledge`（`knowledge_base_id`）。
  - 外部分支 `_execute_external_run`：构造 `RunRequest(harness="ipx.agent.external", metadata={run_id, agent_id, harness_id, harness_kind, protocol})`，用 `agent_runtime.assemble(...)` 执行；删除门面内重复的 `harness_started` 发送。
  - `question_handler` 改用插件导出的 `is_plain_greeting`；删除迁出的私有函数与常量。
  - 保持 DB 写入、响应字段、事件顺序不变。

- [x] **P3-5 通用 Harness API**：
  - `services/api/routers/models.py` 新增 `HarnessRunRequest`（`knowledge_base_id: str | None`，其余字段同 `AgentRunRequest`）。
  - 新增 `services/api/routers/harness.py`：
    - `POST /api/harness/runs`（201）→ 转 `QueryRequest` 后调用 `execute_agent_run`，透传 `tool_policy`。
    - `GET /api/harness/runs/{run_id}` → 委托 `runs.get_run`。
    - `GET /api/harness/runs/{run_id}/events` → 委托 `runs.get_run_events`（保留 `after/limit/format/Last-Event-ID`）。
    - `POST /api/harness/runs/{run_id}/cancel` → 委托 `agent.cancel_agent_run`。
    - `GET /api/harness/plugins` → `builtin_registry().manifests()` 的 `to_dict()` 列表。
  - `services/api/routers/__init__.py` 注册 `harness.router`（放在 `agent_stream.router` 之后）。

- [x] **P3-6 测试**：新增 `tests/test_harness_api.py`
  - 原生 Run：`POST /api/harness/runs` → 查询详情 → `format=json` 事件含 plan/answer/done 且 sequence 连续。
  - 插件清单：`GET /api/harness/plugins` 含 `ipx.agent.native`、`ipx.rag.knowledge`、`ipx.agent.external`。
  - 取消与鉴权：seed `waiting_input` Run → `POST /api/harness/runs/{id}/cancel` → `cancelled`、问题状态 `cancelled`、终态事件 `execution.run.cancelled`；陌生用户查询被拒绝。
  - 外部 Harness 经新接口：fake `ipx-jsonl` 脚本 → 事件含 `execution.harness.started`、`execution.tool.*`、`execution.usage.reported`、`execution.answer.ready`、`execution.run.succeeded`，并落 `agent_run_steps` 与 `model_usage`。
  - `ask_user` 追问→回答→继续：monkeypatch `services.agent_runtime.harness.planner_for` 返回 `[ask_user, workspace_write]` 计划，绑定 `workspace_write`；首请求 `waiting_input` 且有 `question_id`；回答后 Run `completed`，answer 来自 `workspace_write` 结果（含文件名）且不等于回答文本；事件含 `execution.question.asked` / `execution.question.answered` / `execution.run.succeeded`。
  - `ask_user`-only 计划被 `normalize_plan` 丢弃（保持原行为）。

- [x] **P3-7 验证与规格状态**
  - `python3 -m pytest tests/test_harness_api.py tests/test_external_harness.py tests/test_agent_harness.py tests/test_agent_questions.py tests/test_agent_stream.py tests/test_run_events.py tests/test_agent_runtime.py tests/test_harness_engine.py tests/test_rag_plugin_parity.py tests/test_harness_contracts.py tests/test_plugin_registry.py -q`
  - `python3 scripts/validate_contracts.py`
  - `grep -R "knowledge_base_id\\|knowledge_search" services/harness_kernel` 无结果。
  - 全部通过后把 `spec.md` 状态更新为「P0–P3 已实现」。

## P4 任务（对外 Harness）

- [x] **P4-1 CLI 适配器**：新增 `services/harness_cli/__init__.py`
  - `HttpRunClient`：`create_run()` → `POST /api/harness/runs`；`get_run()`；`get_events(after)` → `GET .../events?format=json&after=`。
  - `translate_event()`：`execution.tool.*` → `tool_call` / `tool_result`，`execution.usage.reported` → `usage`，`execution.question.asked` → `message`。
  - `run_session()`：读取一条 `{"type":"run"}`，轮询事件与 Run 详情；成功发 `final`，失败/取消发 `error`，等待超时前发 `heartbeat`。
  - `main()`：参数与 `IPX_HARNESS_*` 环境变量解析；缺少 token 时输出协议错误并退出。
- [x] **P4-2 CLI 入口**：新增 `services/harness_cli/__main__.py`，支持 `python -m services.harness_cli`。
- [x] **P4-3 Run 详情引用**：`services/api/routers/runs.py::get_run` 增加 `citations`（最近一条 assistant 消息），旧字段不变。
- [x] **P4-4 测试**：新增 `tests/test_harness_cli.py`
  - 事件翻译；成功会话（tool_call/tool_result/usage/final）；失败会话（error、退出码 2）；非法请求（退出码 3）。
  - `HttpRunClient` 用 `httpx.MockTransport` 验证 URL、鉴权头与请求体。
- [x] **P4-5 验证**：`python3 -m pytest tests/test_harness_cli.py tests/test_harness_api.py tests/test_external_harness.py tests/test_run_events.py -q` 与 `python3 scripts/validate_contracts.py` 通过；更新 spec 状态。

## 验收标准

1. 旧 `/api/agent/chat`、`/api/agent/runs`、`/api/knowledge-bases/{id}/agent` 响应字段与事件顺序不变。
2. 外部 `claude`/`codex`/`acp` 运行仍产生 `harness_started`、步骤、用量与完成事件。
3. `ask_user` 回答后继续执行后续步骤，不把回答当最终答案回显。
4. 内核 `services/harness_kernel` 仍不含知识库/知识工具概念。
