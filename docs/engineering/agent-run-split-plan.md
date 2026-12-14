# `execute_agent_run` 拆分方案

> 日期：2026-12-14。对象：`services/api/routers/agent.py:2144-4518`（2375 行，约 486 个分支）。
> 依据：对该函数的完整通读与外部契约取证；行号以当前工作树为准。

## 进度

| PR | 状态 | 说明 |
|---|---|---|
| 0 安全网 | 已完成（2026-12-14） | `tests/test_agent_run_safety.py`，10 个用例 |
| 1 整体搬迁 | 已完成（2026-12-14） | `agent.py` 5630 → 2117 行 |
| 2 失败处理收敛 | 已完成（2026-12-14） | `services/agent_runtime/run/failures.py` |
| 3 叶子闭包与纯函数 | 已完成（2026-12-14） | `run/lease.py`、`run/events.py`、`run/refs.py` |
| 4 工具可见性链 | 已完成（2026-12-14） | `run/setup.py` |
| 5 直答路径 | 已完成（2026-12-14） | `run/direct_answer.py` |
| 6 持久化阶段 | 已完成（2026-12-14） | `run/persist.py`（落库、worktree 预留、用户消息、恢复审计） |
| 7 上下文装配 | 已完成（2026-12-14） | `run/bundle.py`（记忆、能力/技能快照、bundle、账单与装配事件） |
| 8 工具处理器与委派 | 已完成（2026-12-14） | `run/tool_handlers.py`、`run/delegation_bridge.py` |
| 9 步骤执行器 | 已完成（2026-12-14） | `run/executor.py`（隔离事务/租约包装/恢复回放） |
| 10 多轮规划循环 | 已完成（2026-12-14） | `run/plan_loop.py`（replan、验证候选、重复指纹过滤、恢复限制）；`ResumeLeaseLost` 移入 `lease.py` |
| 11 答案合成 | 已完成（2026-12-14） | `run/synthesis.py`（知识检索 RAG 兜底、多工具结果合成、JSON 直出重写与降级） |
| 12 收尾 | 已完成（2026-12-14） | `run/finalize.py`（取消/验证声明/回答清洗、失败与暂停判定、终态与消息落库、审计、记忆/学习、审批派发、answer/done 事件） |
| 13 审批决策端点 | 已完成（2026-12-14） | `POST /api/tool-approvals/{id}/decision` 搬入 `services/approval_workflow/decision.py`；路由保留薄包装，用 `deps` 传入原模块辅助函数以保持 monkeypatch 生效 |

PR 0 的实际覆盖：内部恢复端点（签名、抢占、幂等、终态）、`queue_only` 早退、租约在启动前/运行中被接管（含 `abandoned`）、恢复时重放已完成工具结果、`schedule_id` 与 `inherited_files_scope` 的落库、`read_only` 的工具收紧，以及一个固定场景的行为指纹（事件类型序列、状态流转、每张表写入行数）。

PR 2 的实际落点：`run/failures.py` 的 `fail_run()` 收敛了 `execute.py` 里 10 处"更新 `agent_runs` → 记 `error` 事件 → 抛 `HTTPException`"。差异都在参数里：是否同步 `execution_runs`、事件文本与 HTTP 详情的各自前缀/是否截断、走 `append_run_event` 还是走 `emit` 推流、是否加 `status NOT IN ('cancelled','failed')` 守卫、`raise ... from` 的来源异常。`execute.py` 里已经没有直接写 `status='failed'` 的地方。

PR 3 的实际落点：租约从四个闭包收成 `RunLease`（判定、续租、心跳、`wrap` 步骤执行器）；`emit` 变成 `make_emit(...)` 工厂，显式接收 tenant/run/user/mode/on_event 与同一个租约；`rename_refs` 与 `has_external_reference` 外提为 `run/refs.py` 的 `rename_step_refs` / `has_external_step_reference`，并补了 `tests/unit/test_run_refs.py`。`execute.py` 里不再有 `holds_lease`、`renew_lease`、`lease_state` 这些名字，`PLACEHOLDER`、`append_run_event`、`RESUME_LEASE` 等随之不再需要导入。

PR 4 的实际落点：`run/setup.py` 的 `resolve_sandbox()`（profile 与委派深度）、`resolve_policy()`（normalize → apply_sandbox → read_only 收紧）、`resolve_tools()`（绑定 + 策略 → web 开关 → 设备可用性 → 编码任务收窄 → 点名工具 → 本地文件收窄 → 知识门禁 → 去掉 `knowledge_base_id` schema）。三段原来内联在 `execute_agent_run` 的 361–468 行，拒绝对应位置与文案逐字保留；`execute.py` 相应删掉了 6 个只被它们使用的 helpers 导入。

PR 5 的实际落点：`run/direct_answer.py` 的 `answer_directly()` 承接原 878–1076 行的零计划分支（RAG 检索 / 直接模型回答 / 知识库不可用三种结果、写助手消息与 run 终态、记账、记忆抽取、answer 与 done 事件、结果字典）。函数签名把原来读的局部变量显式列出（PR 12 会用 RunEnv 收敛）；`audit` 通过 `audit_fn` 参数传入而不是模块导入，这样测试对 `agent.audit` 的 monkeypatch 继续生效（门面只把晚绑定名字同步进 `run.execute`）。

PR 1 的实际落点：

- `services/agent_runtime/run/execute.py`（2921 行）：`execute_agent_run`、`_execute_external_run`、`_record_acp_permission`、`HARNESS_ENGINE`、`ResumeLeaseLost`。
- `services/agent_runtime/run/helpers.py`（741 行）：22 个只被这两个函数使用的模块级辅助函数，以及两边共用的常量。
- `agent.py` 保留同名门面：签名不变，委托前把 `assemble_run_plugins`、`get_chat_client`、`audit` 三个名字在 `agent.py` 当前的绑定同步给 run 模块。现有测试用 `monkeypatch.setattr(agent, ...)` 替换它们，直接 re-export 会让替换失效。测试改为 patch run 模块后可以换成纯 re-export。
- run 包不导入 `agent.py`。但它导入 `services.api.routers.common` 与 `.models`，会触发 `routers/__init__.py` 导入全部 router，所以门面在模块导入时不访问 run 模块的任何属性。

## 1. 目标与不变量

**目标**

- `agent.py` 从 5630 行降到 1500 行以内。
- `execute_agent_run` 变成 100 行以内的编排器。
- 阶段代码落在 `services/agent_runtime/run/`，单函数不超过 150 行。
- 拆分过程不改任何行为。

**不变量**（每一步重构后都必须逐字成立）

| 类别 | 内容 |
|---|---|
| 签名与返回 | 现有 20 个参数不变；返回字典 12 个键不变；四个变体不变：`queued`（2921）、`reused`（2369）、租约丢失 `{"status":"running","abandoned":True}`（2393/4067/4423）、直答早退（3300） |
| 事件 | 事件类型集合与顺序不变；"先 `append_run_event` 落库再 `on_event`"（2258-2265）不变；只有 PERSISTED 集合落库，`delta`/`reasoning` 只推流 |
| 状态流转 | `queued→running→completed / failed / cancelled / waiting_input / waiting_approval`；租约丢失不写终态 |
| 写表 | `agent_runs`、`agent_conversations`、`agent_messages`、`agent_worktrees`、`execution_runs`、`agent_run_steps`、`agent_run_questions`、`run_events`/`traces`/`spans`、`checkpoints`、`tool_executions`/`tool_approvals`、`context_snapshots`、`model_usage`、`audit_logs`、`agent_delegations`、`outbox_events` |
| 开关语义 | `permission_mode`、`harness kind`、`sandbox_profile`、`delegation_depth`、`queue_only`、`resume`、`on_event`，以及 10 个环境变量（`IPX_PLANNER_MODE`、`IPX_ANSWER_MODE`、`IPX_SKILLS_ENABLED`、`IPX_LEARNING_ENABLED`、`IPX_WEB_SEARCH_ENABLED`、`IPX_RUN_MAX_PARALLEL`、`IPX_MAX_DELEGATION_DEPTH`、`IPX_DELEGATION_TIMEOUT_SECONDS`、`IPX_ENABLE_HARNESS_TOOL_BROKER`、`IPX_MCP_SERVER_URL`） |
| 资源 | `finally: await close_assembly()`（4516-4518）必须继续覆盖 3024 之后的所有路径 |

## 2. 现状地图

| 行号 | 阶段 | 耦合 |
|---|---|---|
| 2186–2265 | 入参归一化；租约与 `emit` 闭包 | 写 `agent_runs`；所有事件的出口 |
| 2267–2354 | 快照保存与派发回写闭包 | `context.snapshot` |
| 2356–2427 | 既有 run 校验；resume 三道门（租约 / 不确定调用 / 恢复上限） | 早退点 2369、2393 |
| 2428–2479 | Agent 定义、Harness 解析与守卫、生效模型 | 读 `agent_definitions`、harness、model profiles |
| 2481–2590 | 沙箱策略与可见工具链 | 读 `agent_tool_bindings`、`devices`；无事件 |
| 2591–2656 | 路由提示、会话与历史、附件还原 | `route_hint` |
| 2657–2711 | 项目 / 任务 / 设备 / worktree → `execution_context` | 读 `projects`、worktrees |
| 2712–2827 | run 落库、worktree 预留、用户消息、恢复审计 | `run` 事件；写 8 张表 |
| 2828–2918 | 记忆、能力解析、上下文 bundle、账单 | 5 类事件 |
| 2919–2930 | `queue_only` 早退；外部 Harness 分支 | 早退点 2921、2923 |
| 2931–3100 | 规划器 checkpoint 还原、planner 构建、插件装配 | `planner`、`reasoning` |
| 3101–3307 | 零计划直答（RAG 或直接模型） | 自洽并 `return`（3300） |
| 3308–3504 | plan 事件、RAG 盖章、三个工具处理器闭包、插件加载 | `plan`、`delta`、`error` |
| 3505–3572 | ask_user：落问题、推送、暂停 | `question` |
| 3574–3696 | 委派：递归子 run、worktree 认领与释放 | 写委派表 |
| 3698–3738 | 隔离事务步骤执行器、租约心跳、恢复回放 | 读工具账本 |
| 3739–4076 | 三轮再规划主循环 | `replan`、`step_diff`、`step_verification`；早退点 4067 |
| 4078–4405 | 结果扁平化、分类、RAG 回填、合成、清洗 | `delta`、`error` |
| 4407–4518 | 终态、助手消息、审计、记忆、学习、审批派发、`done` | 早退点 4423、4500 |

**控制流**：心跳 `while True`（2236–2238）；主循环 `for iteration in range(1, 4)`（3773–4060，break 在 3776、3911、4057）；`try/finally`（3024–4518）；8 个提前 return。

## 3. 真正的障碍

阶段之间只共享约 12 个变量，拆分本身不难。难的是 21 个闭包在后期才绑定 `run_id`、`auth`、`db`、`mode`、`emit`、`rag`、`plugins`、`assembly`、`run_db`：

```
2198 holds_lease        2208 renew_lease        2235 _lease_heartbeat
2240 with_lease_heartbeat（内含 2241）          2258 emit
2270 snapshot_call      2334 mark_snapshot_dispatched
2980 run_is_cancelled   3016 close_assembly
3334 _workspace_tool    3383 builtin_handler    3453 streaming_builtin_handler
3505 question_handler   3574 delegate_handler（内含 3595 run_child）
3702 isolated_step_executor                   3733 _resumed_plan_runner
3797 emit_iteration_event                     4010 rename_refs   4022 has_external_reference
```

**共享可变状态**：`lease_state`、`bundle`、`body`（在 2379、2639/2641、2938 三处重建）、`bound_tools`、`execution_context`、`bindings`、`guidance_tool_state`、`tool_budget`、`planner_reasoning`/`planner_diagnostics`、`all_steps`/`all_outcomes`/`current_plan`、`verification_*`、`decision_summary`、`answer_text`、`citations`、`status`。

**重复代码**：失败处理块 8 处（2396–2411、2412–2427、3123–3135、3220–3231、3493–3504、4068–4076、4360–4378、4383–4405）；RAG 回答 2 处；`knowledge_search` 2 处；助手消息 DELETE+INSERT 2 处；`schedule_run_extraction` 2 处；步骤序列化 2 处；快照加流式调用 2 处；`record_usage` 2 处；`_step_review_fields` 对同批步骤算两次。

## 4. 目标结构

```
services/agent_runtime/run/
  __init__.py          execute_agent_run 门面（保持现有签名与返回）
  context.py           RunRequest / RunEnv / RunState 三个数据类
  lease.py             租约：holds / renew / heartbeat
  events.py            emit：先落库再推流
  resume.py            既有 run 校验与 resume 三道门
  setup.py             Agent、Harness、模型、沙箱策略、工具、会话、项目、worktree
  persist.py           run 落库、worktree 预留、用户消息、恢复审计
  bundle.py            记忆、能力、上下文 bundle、账单
  planner_stage.py     checkpoint 还原、planner 构建、插件装配
  direct_answer.py     零计划直答
  tool_handlers.py     工作区 / 内置 / 流式处理器、ask_user
  delegation_bridge.py 委派子 run
  executor.py          隔离步骤执行器、恢复回放
  plan_loop.py         三轮再规划主循环
  synthesis.py         扁平化、分类、RAG 回填、合成、清洗
  finalize.py          终态、消息、审计、记忆、学习、审批派发、done
  failures.py          fail_run()：8 处失败处理块收敛为一处
```

**上下文对象**。把函数局部变量搬进三个数据类，替代闭包的延迟绑定：

- `RunRequest`：不可变的输入，对应现有 20 个参数。
- `RunEnv`：解析一次后只读的结果——`db`、`tenant`、`run_id`、`mode`、`agent_id`、`harness`、`chat_client`、`policy`、`bound_tools`、`conversation_history`、`execution_context`、`bundle`、`bindings`、`rag`、`assembly`、`plugins` 等。
- `RunState`：运行期可变的进度——租约、步骤与结果、当前计划、验证状态、答案、引用、终态、审批与追问。

阶段函数统一签名 `async def stage(ctx) -> StageResult | None`，`None` 表示继续主流程，返回值表示早退。

**中间态**。不要一步到位。先在 `execute_agent_run` 内部把各阶段改成嵌套函数（仍然闭包，不需要传参），让编排器缩到 150 行左右；再把需要独立测试的阶段逐个提升为模块级函数，每提升一个就引入它需要的 `ctx` 字段。闭包的延迟绑定问题只在这一步解决。

## 5. 执行顺序

每个 PR 只搬代码，不改逻辑；移动不超过 400 行；测试与行为指纹全绿。

| PR | 内容 | 收益 |
|---|---|---|
| 0 | 安全网（见第 6 节） | 后续每一步可验证 |
| 1 | 把 `execute_agent_run` 与它专用的模块级辅助函数整体搬进 `run/`，`agent.py` 保留 re-export | `agent.py` 5630 → 约 3200 行 |
| 2 | 8 处失败处理块收敛为 `failures.fail_run()` | 去掉最大的重复 |
| 3 | 叶子闭包与纯函数外提：`rename_refs`、`has_external_reference`、租约、`emit` | 闭包从 21 降到 16 |
| 4 | 工具可见性链 2481–2590 → `setup.resolve_tools()` | 纯过滤、无事件，最容易 |
| 5 | 直答路径 3101–3307 → `direct_answer` | 自洽且早退 |
| 6 | run 落库 2712–2827 → `persist` | 写表集中 |
| 7 | 上下文 bundle 2828–2918 → `bundle` | 事件集中 |
| 8 | 工具处理器 3308–3572 → `tool_handlers`；委派 3574–3696 → `delegation_bridge` | 去掉 5 个闭包 |
| 9 | 执行器 3698–3738 → `executor` | 为循环拆分铺路 |
| 10 | 主循环 3739–4076 → `plan_loop` | 最难，放最后 |
| 11 | 合成 4078–4405 → `synthesis` | |
| 12 | 收尾 4407–4518 → `finalize` | 门面成型 |
| 13 | 审批决策端点 `agent.py:1248-1551`（40 多次 db 调用）→ `services/approval_workflow/decision.py` | `agent.py` 降到 1500 行以内 |

## 6. 安全网

**现有首选测试**（全部需要真实 PostgreSQL，目前没有纯内存覆盖）：

```
tests/test_agent_runtime.py:200        步骤落库与会话消息序
tests/test_agent_chat_integration.py:55  事件类型与 run 作用域释放
tests/test_run_events.py:54            事件序与终态
tests/test_harness_api.py:103, 267     唯一覆盖 resume=True 续跑的用例
tests/test_agent_stream.py:35          SSE 顺序、delta、error 收尾
tests/test_two_round_learning.py:98    快照注入与项目隔离
```

**PR 0 要补的盲区**：

- `/api/internal/agent/runs/{id}/resume`（无任何测试）。
- `queue_only` 早退。
- 租约丢失返回 `abandoned`。
- 恢复时重放已完成的工具结果。
- `inherited_files_scope` 与 `schedule_id` 的传递。
- `permission_mode=read_only` 的收紧效果。

**行为指纹测试**。固定一个脚本化场景，记录三类事实并断言不变：`run_events` 的类型序列、`agent_runs` 状态变化序列、每张表的写入行数。它比逐个断言更能发现搬动时的漏写。

**每 PR 的验证命令**：

```
IPX_TEST_DATABASE_URL=postgresql://ipx:...@127.0.0.1:55432/ipx_test \
python3 -m pytest tests/test_agent_runtime.py tests/test_agent_chat_integration.py \
  tests/test_run_events.py tests/test_harness_api.py tests/test_agent_stream.py \
  tests/test_two_round_learning.py tests/test_external_harness.py \
  tests/test_plugin_executor.py tests/test_team_api.py tests/test_delegation.py -q
```

前置条件：`tests/conftest.py` 的防护要先修（见修复清单 P1-6），否则 `tests/unit` 下的同名 fixture 可能 DROP 掉测试库。

## 7. 风险与对策

| 风险 | 对策 |
|---|---|
| 搬动闭包时漏掉它捕获的变量 | 一次只搬一个闭包；搬完立即跑指纹测试 |
| `body` 在三处被重建，语义微妙 | PR 1–3 不碰 `body`；先确认 2938 重建是否丢字段 |
| 事件顺序或落库集合被改变 | 指纹测试逐条比对 `run_events` |
| 主循环的异常边界被扩大或缩小 | PR 10 单独评审；`except` 范围显式画在方案里 |
| 拆分与连接池、async 改造同时进行 | 三件事分开做。连接池（修复清单 P1-1）与 async 卸载（P1-2）在拆分完成后再做 |
| 引入上下文对象后变成新的上帝对象 | 三个数据类分开；`RunState` 只放运行期进度，不放配置 |

## 8. 顺手修的缺陷

单独 PR，不与搬动混在一起：

- `agent.py:4502` 与 `:4513` 的返回字典里 `question` 键重复，前者恒被覆盖。
- `agent.py:2938` 从 checkpoint 重建 `QueryRequest` 时没有带上 `project_id`、`task_id`、`device_id`、`worktree_id`、`permission_mode`。先写测试确认影响，再修。
- `agent.py:3772` 的 `except` 只覆盖主循环，4078 之后的异常不会统一落 `failed`。先确认是设计还是遗漏。

## 9. 完成标准

- `agent.py` 不超过 1500 行；`execute_agent_run` 不超过 100 行；`run/` 内没有超过 150 行的函数。
- 行为指纹与拆分前一致。
- 现有测试全绿，新增的盲区测试覆盖第 6 节列出的 6 项。
- 没有新增事件类型，没有新增写表。
