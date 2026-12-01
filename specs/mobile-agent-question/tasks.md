# 任务清单：回答 Agent 提问闭环

> 对应 spec：`specs/mobile-agent-question/spec.md`。按顺序执行，每项完成后更新 TodoWrite。

## T1 数据模型与工具定义

- [x] 新建 `deployments/postgres/migrations/V063__agent_run_questions.sql`：
  - `agent_run_questions` 表、唯一约束 `(tenant_id, run_id, step_id)`、pending 索引。
  - RLS（enable + force + `tenant_isolation`）与 `ipx_app` 授权。
  - 所有租户插入 `ask_user` 工具定义（builtin / LOW / 1.0.0）。
  - 绑定到现有 Knowledge Assistant Agent。
- [x] `services/api/database.py::seed_agent_platform` 为新租户写入同样定义与绑定。
- [x] 执行 `bash scripts/sync_migrations.sh`。
- [x] 应用迁移到容器数据库。

**验收**：`agent_run_questions` 存在；每个租户有 `ask_user` 定义；Knowledge Assistant 已绑定。

## T2 运行时暂停与重放

- [x] `orchestrator.py`：`STATUS_WAITING_INPUT`、`question_required` 不可重试、`StepOutcome.question_id`、`_run_step` 状态映射、`summarize` 分支。
- [x] `durable.py`：`question_required` 释放 STARTED claim。
- [x] `execution.py`：`make_executor` 新增 `question_handler`，在 transport 分派前拦截 `ask_user`。
- [x] `planner.py`：deterministic planner 排除 `ask_user` 的常规匹配，仅唯一工具时兜底。

**验收**：单测中执行器抛 `question_required` 得到 `waiting_input`；普通问题不会被 deterministic planner 规划成 `ask_user`。

## T3 Agent 运行暂停逻辑

- [x] `agent.py::execute_agent_run`：
  - `question_handler` 创建/复用问题、推送通知、发出 `question` 事件、抛 `question_required`。
  - 聚合 `waiting_input` 与 `question_id`。
  - 暂停时写助手消息为问题正文、跳过 `answer` 事件、`done` 带 `question_id`。
  - 最终完成时取消残留 pending 问题。
  - 恢复守卫拒绝直接恢复 `waiting_input`。
- [x] `list_builtin_agent_tools` 注册 `ask_user`。

**验收**：运行在最需要澄清时进入 `waiting_input`，问题行与事件都存在。

## T4 回答接口与恢复

- [x] `models.py` 新增 `AgentQuestionAnswerRequest`。
- [x] `agent.py` 新增 `POST /api/agent/questions/{question_id}/answer`：
  - 租户/归属/状态/长度校验，原子 claim，审计，事件。
  - `BackgroundTasks` 调用 `resume_answered_run`。
- [x] `resume_answered_run`：自建连接、调用 `execute_agent_run(existing_run_id=...)`、失败落库。
- [x] `resume_agent_run` 对 `waiting_input` 返回 409。

**验收**：回答后运行继续；重复回答返回 409；越权返回 403。

## T5 事件契约与收件箱/详情

- [x] `execution_events.py`：`waiting_input` 状态/事件、`question` / `question_answered` 映射、trace span。
- [x] `contracts/json-schema/execution-run-event.v1.schema.json`：枚举补齐。
- [x] `runs.py::get_run` 返回 `pending_question`。
- [x] `inbox.py::_question_items` 聚合真实待回答问题，保留旧兜底。
- [x] `push.py` 新增 `notify_question_created`。

**验收**：`GET /api/runs/{id}` 带 `pending_question`；待办出现“Agent 提问”；提问触发一次推送（noop 下无外部调用）。

## T6 手机端回答 UI

- [x] `types.ts`：`PendingQuestion`、`ExecutionRun.pending_question`、回答结果类型。
- [x] `api.ts`：`answerAgentQuestion`。
- [x] `format.ts`：`waiting_input` 文案/色调与 question 事件标签。
- [x] `run/[id].tsx`：问题卡、快捷选项、输入框、提交、错误处理、提交后继续轮询。
- [x] 检查 `(tabs)/index.tsx` question 项路由。

**验收**：`npx tsc --noEmit` 通过；运行详情可完成“读问题→回答→继续”。

## T7 测试

- [x] 新建 `tests/test_agent_questions.py`：
  - `map_event` 映射。
  - deterministic planner 排除 ask_user。
  - `execute_plan` 的 `waiting_input` 结果。
  - 回答接口：成功、重复 409、越权 403、状态不符 409。
  - run detail `pending_question` 与 inbox question 项。
- [x] 运行 `pytest tests/test_inbox.py tests/test_run_events.py tests/test_request_models.py tests/test_agent_questions.py -q`。

**验收**：全部通过。

## T8 统一验证

- [x] `bash scripts/sync_migrations.sh`
- [x] `python -m compileall -q services`
- [x] `pytest`（T7 范围）
- [x] `cd mobile && npx tsc --noEmit && npx expo-doctor`
- [x] 接口 E2E：未绑定其他工具的 `ask_user` Agent → 运行等待 → 回答 → 完成 → 重复回答 409。
- [x] 若 dev API 无热重载，重启后台 8000 进程后复测。

**验收**：spec 第 9 节全部满足。
