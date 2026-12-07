# CI 全量稳定化（CI-01 ～ CI-09）

本文件记录将 GitHub Actions 从「部分 Job 红」收敛到 **12/12 全绿** 的完整过程：
失败矩阵、MCP 测试职责调整、每个失败的根因、代码与 fixture 修复、测试数量变化、
安全回归、构建成本与遗留问题。

## 1. 基线与目标

- 分支：`main`（PR #1 已合并，merge commit `f5a1e54`）。
- 失败基线：CI Run [`47757488812`](https://github.com/www318/IntellectualPlatform/actions/runs/47757488812)，
  对应提交 `baa58a7`。
- 基线结果：`contracts-and-python` Job 为
  `20 failed, 2134 passed, 11 skipped, 84 errors in 17:27`。
- 目标：所有 Job 通过，且 84 个 `ERROR` 与 20 个 `FAILED` 都变成**真实执行**的通过用例，
  不以 skip/xfail/continue-on-error 掩盖。

> 说明：UX-32 之前的 Run `47527032512` 在 pytest 开始前就失败（没有任何测试结果），
> 因此不能把本次 20 个失败简单归因为「历史问题」。本文件中的每一项都给出可复现的
> 根因与修复位置。

## 2. 原始失败矩阵

### 2.1 84 个 ERROR（同一个根因）

全部位于 `tests/test_mcp_http_services.py`：

```
FileNotFoundError: './server'
```

该文件以子进程启动 7 种语言的 MCP 参考服务，但 `contracts-and-python` Job 从未
构建这些二进制，因此每个测试在启动阶段就报错，共 84 个 ERROR。

### 2.2 20 个 FAILED

| # | 测试 | 根因分类 |
|---|------|----------|
| 1 | `test_observability_trace.py::test_tracing_is_a_noop_by_default` | 包导出缺失 |
| 2 | `test_observability_trace.py::test_enabled_tracing_injects_and_extracts_trace_context` | 测试 patch 目标错误 |
| 3–8 | `test_collaboration_temporal_api.py`（6 个） | 测试替身方法缩进错误 |
| 9 | `test_device_gateway.py::test_agent_executor_sends_device_tools_to_the_gateway` | 生产签名新增参数，fixture 未跟 |
| 10 | `test_device_gateway.py::test_agent_executor_passes_catalog_route_to_the_gateway` | 同上 |
| 11 | `test_device_gateway_db.py::test_a_new_tenant_gets_local_tools_and_only_command_is_bound_for_approval` | 迁移演进后断言过时（按行数锁定） |
| 12–13 | `test_external_harness.py`（2 个） | 安全语义升级：原生工具 fail-closed |
| 14 | `test_harness_api.py::test_external_harness_runs_through_the_harness_api` | 同 12–13 |
| 15 | `test_mcp_hub_e2e.py::test_external_mcp_closed_loop` | 测试直接修改内置 Agent（只读） |
| 16 | `test_agent_stream.py::test_stream_emits_answer_deltas` | 真实缺陷：零计划/知识检索路径未流式输出 |
| 17 | `test_approval_resume.py::test_failed_step_keeps_the_same_shape_on_the_resume_path` | 安全语义升级：未知工具失败记为 `uncertain` |
| 18 | `test_rag_plugin_parity.py::test_agent_and_knowledge_query_share_the_same_rag_answer` | 真实缺陷：Agent 把检索原始 JSON 当答案 |
| 19 | `test_sql_adapter.py::test_initialize_rejects_a_database_without_migrations` | 测试硬编码端口 |
| 20 | `test_user_profile.py::test_avatar_upload_rejects_invalid_data_and_replaces_object` | 缺 `pytest-asyncio` |

## 3. MCP 测试职责调整（CI-02）

MCP 的 HTTP 一致性测试需要 7 种语言的构建产物，属于「跨语言一致性」Job 的职责，
不属于通用 Python 单元测试。调整如下：

- `contracts-and-python`：`pytest -q --ignore=tests/test_mcp_http_services.py`。
  该 Job 仍会执行其余全部 Python 测试，不再因缺少二进制产生 84 个假 ERROR。
- `mcp-examples`：在 `make build-mcp-examples` 之后新增
  `python -m pytest tests/test_mcp_http_services.py -q`，并设置
  `IPX_UNIT_ONLY=1`（该文件只启动本地服务，不需要 PostgreSQL）。
- 缺任何一个二进制时，测试仍会**显式失败**，不会被跳过。

## 4. 根因与修复

### 4.1 依赖缺失：`pytest-asyncio`

`tests/test_user_profile.py` 使用了 `@pytest.mark.asyncio`，但
`requirements-dev.txt` 未声明插件，3.12 直接报
`async def functions are not natively supported`。

修复：`requirements-dev.txt` 增加 `pytest-asyncio>=0.24,<1`。

### 4.2 Observability 包导出与 patch 目标

- `services/observability/__init__.py` 未从 `.otel` 导出 `enabled`，导致
  `observability.enabled()` 不存在。
- `tests/test_observability_trace.py` 把 `_ENABLED`/`_TRACER` patch 到包顶层，
  而实现位于 `services.observability.otel.tracing`。

修复：顶层导出 `enabled`；测试改为 patch 实现模块的 `_ENABLED`/`_TRACER`。

### 4.3 Temporal 测试替身放错类

`tests/test_collaboration_temporal_api.py` 中 `_FakeTemporal` 只有 `__init__`，
`start_collaboration` / `state` / `send` / `await_command` 以及
`CollaborationWorkflowMissing` 被错误地缩进到 `_FakeRow` 里。路由对
`temporal.CollaborationWorkflowMissing` 的访问因此触发 500，其余用例因
`KeyError: 'run_id'` 连锁失败。

修复：把四个异步方法与异常类型放回 `_FakeTemporal`，`_FakeRow` 只保留
`fetchone`。

### 4.4 Device Gateway 契约漂移

- 生产 `execution.make_executor` 调用 `call_device_tool(..., execution_context=...)`，
  fixture 仍使用旧签名。修复：两处 `fake_call` 增加 `execution_context=None`。
- 设备工具绑定随 `V086`（内置预设）与 `V090`（Workspace Coder 写工具）演进，
  旧测试锁定「恰好 4 行绑定」。修复为**按安全语义断言**：
  - 六个 `local_*` 工具都存在且被预设绑定；
  - `local_list_dir` / `local_read_file` / `local_search_files` 为 `requires_approval = FALSE`；
  - `local_run_command` / `local_write_file` / `local_apply_patch` 为 `TRUE`。
  这不是放宽，而是把「只读免审批、写入/命令强制审批」写成显式回归。

### 4.5 外部 Harness：安全 fail-closed 测试化

`services/api/routers/agent.py` 对 `tool_call_started` 的行为是刻意 fail-closed：
外部进程里的原生工具无法经过 IPX 权限与审批门禁，因此发出
`tool_call.out_of_policy`、写审计 `tool_call.blocked`，并以 502 终止运行。

旧测试却在「成功路径」里 emit `tool_call`，与安全契约冲突。修复：

- JSONL / ACP / harness API 的成功路径只 emit message/usage/final，不再 emit 原生工具；
  断言成功运行 **没有** 工具步骤与 `execution.tool.*` 事件。
- 新增 `test_external_harness_tool_calls_are_blocked_fail_closed`：
  显式 emit `tool_call`，断言 502、运行 `failed`、审计 `tool_call.blocked`、
  无 `execution.tool.started`。

生产安全语义未做任何放宽。

### 4.6 内置 Agent 只读

内置 Agent 修改返回 403「内置 Agent 只读，请先复制为自定义 Agent」。
`test_mcp_hub_e2e` 原先把列表里的第一个 Agent（内置预设）直接绑定 MCP 工具。
修复：通过 `POST /api/agents` 创建租户自建 Agent 后再绑定。

### 4.7 流式答案缺失（真实缺陷）

`execute_agent_run` 在计划为空或只执行知识检索（`kg_graph_retrieve` / `knowledge_search`）
时，直接调用阻塞的 `rag.answer`，或在没有合成模型时把工具返回的 JSON 当成最终答案。
流式端点因此只有 `answer`，没有 `delta`。

修复（`services/api/routers/agent.py`）：

- 零计划知识直答在流式请求下改用 `rag.answer_streaming`，逐段 emit `delta`。
- 纯知识检索计划且没有可用合成模型时，回到 RAG 插件生成与 `/query` 相同的有引用答案；
  流式请求同样逐段推送。原始工具载荷不再作为最终回答。
- 标记 `answer_from_rag`，避免后续面向模型口吻的清洗改动 RAG 正文的空白与段落。

### 4.8 审批续跑路径缺失导入（真实缺陷）

审批通过后执行工具，`agent.py` 需要脱敏结果时使用了未导入的 `redact_json`，
触发 `NameError`。修复：在模块顶部导入
`services.agent_runtime.redaction.redact_json`。

### 4.9 失败步骤状态语义

`uncertain` 是 V 系列安全语义的一部分：未知工具（无法判断副作用是否发生）失败时
必须记为 `uncertain`，不能记成可重试的 `failed`。
`test_approval_resume` 用未知工具 `fail` 代表失败，与新语义冲突。
修复：用已知只读工具 `local_read_file` 代表「确定失败」，继续验证
「一次跑完」与「恢复路径」同形的契约。

### 4.10 SQL Adapter 端口硬编码

测试把库地址硬编码为 `127.0.0.1:55432/postgres`，而 contracts Job 的 Postgres
映射为 5432。修复：从 `conftest.TEST_DATABASE_URL` 推导同一集群的 `postgres`
库地址，使契约与端口无关。

### 4.11 CI 外部依赖：setup-protoc 的 GitHub API 速率限制

修复验证过程中，`OpenAPI → TypeScript 契约生成` Job 在 `arduino/setup-protoc@v3`
步骤失败：共享 runner IP 的未认证 GitHub API 请求触发
`API rate limit exceeded`，protoc 未能下载。

修复：两个使用该 action 的 Job 都传入 `repo-token: ${{ secrets.GITHUB_TOKEN }}`，
以认证请求提高配额。这属于外部依赖稳定性加固，不改变构建产物。

## 5. 测试数量变化

| 项目 | 修复前 | 修复后 |
|------|--------|--------|
| contracts-and-python | 2134 passed / 20 failed / 84 errors / 11 skipped | **2155 passed / 11 skipped / 0 failed / 0 errors**（CI） |
| mcp-examples | 仅 `scripts/test_mcp_consistency.py` | 追加 `tests/test_mcp_http_services.py`（84 个用例：7 语言 × 12 检查） |
| 新增安全回归 | — | 外部 Harness 原生工具阻断 1 例 |

本地完整套件（排除 MCP HTTP 文件）为 `2165 passed, 1 skipped`；与 CI 的差异来自
CI 环境缺少的可选工具导致的跳过（例如本地已构建的原生库）。

## 6. 安全回归

本次修复没有放宽任何安全语义，反而把既有语义写成可执行断言：

- 设备工具：只读免审批、写入/命令强制逐次审批（`test_device_gateway_db`）。
- 外部 Harness：原生工具一律 fail-closed，运行终止并审计 `tool_call.blocked`。
- 内置 Agent：保持只读，测试改为先复制为自定义 Agent。
- RAG：答案只使用可见检索结果；不引入跨租户或 ACL 放宽。
- Temporal：未引入无限 sleep；命令仍通过 `command_id` 回查确认。

## 7. CI 结果

- 失败基线 Run：
  https://github.com/www318/IntellectualPlatform/actions/runs/47757488812
- 修复后 Run（12/12 Job 全部通过）：
  https://github.com/www318/IntellectualPlatform/actions/runs/47779538604

## 8. 构建时间与资源

- 基线 `contracts-and-python`：17:27（包含 84 个等待超时/启动失败的 ERROR）。
- 修复后 `contracts-and-python`：9:33（`2155 passed, 11 skipped`）。
  MCP 测试移入已具备构建产物的 `mcp-examples` Job，不再产生启动失败等待。
- `mcp-examples` 增加一次 pytest 进程启动，复用同一 Job 已构建的 7 个二进制，
  不引入新的构建产物。
- 桌面 Job 继续使用 `NODE_OPTIONS=--max-old-space-size=4096` 规避 OOM。

## 9. 遗留问题

1. `kg_graph_retrieve` 与 `knowledge_search` 的选择由规则规划器打分决定。本次修复保证
   两者都会得到有依据的自然语言答案，但规则打分仍可能在复杂问题上选择非最优检索工具。
2. 外部 Harness 的原生工具代理（经 Tool Gateway 执行）尚未实现；当前按设计 fail-closed。
3. MCP 7 语言 HTTP 测试依赖完整工具链，在本地未逐语言构建时只由 `mcp-examples` Job 覆盖。
4. 非确定性验证：本地完整套件重复运行通过（`2165 passed, 1 skipped`），失败集合
   连续两次通过；CI 重复运行结果以推送后的 Actions 记录为准。

## 10. 提交拆分（按根因）

1. `ci: install pytest-asyncio for async tests`
2. `ci: run MCP HTTP conformance tests in the build job`
3. `ci: authenticate setup-protoc to avoid API rate limits`
4. `fix(observability): export enabled from the package`
5. `fix(temporal): move fake methods onto the workflow client`
6. `fix(device-gateway): align executor signature and approval semantics`
7. `fix(agent): stream knowledge answers and repair approval resume`
   （同一次改动包含流式/接地答案与审批路径缺失的 `redact_json` 导入）
8. `test(agent): keep deterministic failure semantics with a known read tool`
9. `test(harness): assert external tool calls fail closed`
10. `fix(sql-adapter): derive admin database from the test URL`
11. `test(mcp-hub): bind tools on a custom agent`
12. `docs: record CI full stabilization`
