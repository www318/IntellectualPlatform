# 手机端「回答 Agent 提问」闭环 Spec

## 1. 目标

补齐手机端最后一块高风险闭环：Agent 在运行中主动提问 → 运行暂停 → 手机待办/运行详情收到问题 → 用户回答 → 运行从中断处继续执行直至完成。

必须复用现有 run / run_events / durable checkpoint / 审批恢复机制，不新增并行执行系统，不破坏现有工具审批链路。

## 2. 非目标

- 不做扫码登录 / 设备流。
- 不改 Web 前端；只改 API、运行时、契约与手机端。
- 不引入 Celery/独立队列；恢复使用 FastAPI BackgroundTasks + 现有 `POST /api/agent/runs/{id}/resume` 兜底。
- 不改变原有 `waiting_approval` 审批语义。

## 3. 关键设计

1. **提问来源：内置工具 `ask_user`**
   - 参数：`question`（必填，2–500 字）、`options`（可选，2–4 个字符串）。
   - 由 LLM planner 在请求信息不足时主动选择。
   - deterministic planner 不允许靠关键词选中 `ask_user`，避免普通问答被反问；仅当它是唯一可用工具时兜底选中。
   - 工具定义随迁移常驻，默认绑定 Knowledge Assistant，便于所有 Agent 使用。

2. **新增暂停状态 `waiting_input`**
   - `agent_runs.status`、`execution_runs.status` 使用 `waiting_input`。
   - 不复用 `waiting_approval`，审批与提问在 UI、收件箱和事件契约上保持独立。
   - `waiting_input` 不是终态：事件流继续轮询，回答后恢复。

3. **问题持久化：新表 `agent_run_questions`**
   - 一行对应一个计划步骤的一次提问。
   - `UNIQUE(tenant_id, run_id, step_id)` 保证重复执行同一步骤时复用同一个问题。
   - 状态：`pending` → `answered`；运行最终完成时把残留 `pending` 置为 `cancelled`。
   - 回答是纯文本；`options` 仅作为手机端快捷选项，不限制自由输入。

4. **恢复机制（与审批一致的重放模型）**
   - 回答接口原子完成：问题 `pending→answered`，`agent_runs.status waiting_input→running`。
   - 随后后台调用现有 `execute_agent_run(existing_run_id=run_id)`。
   - 计划来自 `agent_run_checkpoints` 中的 `planner:0`；已成功步骤由 `agent_tool_executions` 缓存重放；`ask_user` 步骤重新执行时检测到 `answered`，返回 `{"question": ..., "answer": ..., "answered": true}` 作为工具结果。
   - 后续步骤可通过 `{{step_id.answer}}` 消费回答。
   - `durable_executor` 对 `question_required` 释放 STARTED claim（与 `approval_required` 相同），保证恢复时可以重新执行该步骤。

5. **手机端**
   - 运行详情在 `waiting_input` 时显示 Agent 问题卡：问题正文、可选快捷选项、自由文本输入、提交按钮、提交后“运行继续中”提示。
   - 待办中的 `question` 项直接进入运行详情回答。
   - 推送：提问创建时给运行所有者推送一条通知，点击进入运行详情（复用现有 `data.kind=run` 深链）。

## 4. 数据库变更

新增 `deployments/postgres/migrations/V063__agent_run_questions.sql`：

```sql
CREATE TABLE IF NOT EXISTS agent_run_questions (
    id UUID PRIMARY KEY,
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    run_id UUID NOT NULL,
    step_id VARCHAR(64) NOT NULL DEFAULT '',
    question TEXT NOT NULL,
    options_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    status VARCHAR(24) NOT NULL DEFAULT 'pending',
    answer TEXT NOT NULL DEFAULT '',
    answered_by UUID REFERENCES users(id) ON DELETE SET NULL,
    answered_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE(tenant_id, id),
    UNIQUE(tenant_id, run_id, step_id),
    FOREIGN KEY(tenant_id, run_id) REFERENCES agent_runs(tenant_id, id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_agent_run_questions_pending
    ON agent_run_questions(tenant_id, status, created_at DESC) WHERE status='pending';
```

- 启用并强制 RLS，策略 `tenant_isolation`（照抄 V044 模式）。
- `GRANT SELECT, INSERT, UPDATE, DELETE ON agent_run_questions TO ipx_app;`
- 为所有租户插入 `ask_user` 工具定义：版本 `1.0.0`、`transport='builtin'`、`risk_level='LOW'`。
- 为现有 `name='Knowledge Assistant'` 的 Agent 绑定该工具（`ON CONFLICT DO NOTHING`）。
- 执行 `bash scripts/sync_migrations.sh` 同步到 identity-java 迁移目录。

新租户由 `services/api/database.py::seed_agent_platform` 写入同样的工具定义与绑定。

## 5. 后端改动（精确到文件/函数）

### 5.1 `services/agent_runtime/orchestrator.py`

- 新增 `STATUS_WAITING_INPUT = "waiting_input"`。
- `NON_RETRYABLE` 增加 `"question_required"`。
- `TransientToolError.__init__` 增加 `question_id: str | None = None`。
- `StepOutcome` 增加 `question_id: str | None = None`，并写入 `to_dict()`。
- `_run_step`：
  - 若 `reason == "question_required"` → `status = STATUS_WAITING_INPUT`。
  - 透传 `question_id`。
- `summarize` 增加 `waiting_input` 分支：`等待回答：<原因>`。

### 5.2 `services/agent_runtime/durable.py`

- `except TransientToolError` 中，`reason in {"approval_required", "plugin_denied", "question_required"}` 时删除 STARTED claim 并原样抛出；注释说明“问题暂停发生在任何外部副作用之前”。

### 5.3 `services/agent_runtime/execution.py`

- `make_executor(..., question_handler=None)` 新增可选参数。
- 在插件 pre hook 之后、transport 分派之前：
  - 若 `row["name"] == "ask_user"`：
    - 未配置 `question_handler` → `TransientToolError(..., "not_found")`。
    - 否则 `result = await question_handler(step, arguments)`；继续走结果大小校验与 post hook。
- 其余工具行为不变。

### 5.4 `services/agent_runtime/planner.py`

- 新增内部判断 `_is_ask_user(tool)`。
- `deterministic_plan`：
  - `matched` 与 `preferred` 都排除 `ask_user`。
  - `derivable` 排除 `ask_user`。
  - 兜底顺序：`preferred` → 可推导参数工具 → 非 ask 工具 → `scored[:1]`，保证只有 `ask_user` 可用时才会选中它。

### 5.5 `services/api/routers/agent.py`

- `list_builtin_agent_tools` 注册 `ask_user`（与迁移相同 schema）。
- `execute_agent_run`：
  - 新增 `waiting_input = [o for o in outcomes if o.status == STATUS_WAITING_INPUT]`。
  - 新增 `question_id = next((o.question_id for o in outcomes if o.question_id), None)`。
  - 状态优先级：`waiting_approval` > `waiting_input` > `completed`。
  - 暂停时助手消息内容使用问题正文（`waiting_input[0].error`），不写 `summarize()`。
  - `waiting_input` 时不发 `answer` 事件；`done` 事件携带 `question_id`。
  - `agent_runs` 写入 `status='waiting_input'`。
  - 运行最终 `completed` 时执行 `UPDATE agent_run_questions SET status='cancelled' ... WHERE status='pending'`。
  - 恢复入口守卫：`existing["status"] == "waiting_input"` → 409 `Run is awaiting an answer`（回答接口会先把状态改为 `running`）。
  - 返回值增加 `question_id`。
  - 构造 `make_executor(..., question_handler=question_handler)`。
- 新增内部 `_question_for_step(db, tenant_id, run_id, step_id)` 与 `question_handler(step, arguments)`：
  - 已有 `answered` → 返回 `{"question","answer","answered": True}`。
  - 已有 `pending` → 重新抛出 `question_required`（幂等）。
  - 否则创建问题行、提交、调用 `notify_question_created`、`emit({"type":"question", ...})`，再抛 `question_required`。
- 新增 `POST /api/agent/questions/{question_id}/answer`：
  - 入参 `AgentQuestionAnswerRequest.answer`（1–4000 字）。
  - 校验租户、问题存在、问题归属运行对当前用户可见（owner 或 admin）、`status='pending'`、运行 `status='waiting_input'`。
  - 原子 claim：`UPDATE ... WHERE id=? AND status='pending'`；失败 409。
  - 同一事务把 `agent_runs.status` 置 `running`。
  - 审计 `agent.question.answered`。
  - `append_run_event` 写入 `question_answered`。
  - `background_tasks.add_task(resume_answered_run, ...)`。
  - 返回 `{question_id, run_id, status: "answered"}`。
- 新增模块级 `async def resume_answered_run(tenant_id, user_id, run_id)`：
  - 自建 `database.connect(tenant_id)` 连接。
  - 读取 run，状态非 `running` 直接返回。
  - 调用 `execute_agent_run(kb_id, QueryRequest(question=..., agent_id=...), {"tenant": tenant_id, "sub": user_id}, db, existing_run_id=run_id, tool_policy={...})`。
  - 异常时写 `agent_runs.status='failed'` + `error="回答已保存，但恢复运行失败；可重试恢复"`，并尽力 `append_run_event(error)`；不向后台任务抛未处理异常。
- `resume_agent_run`：`waiting_input` → 409 `Run is awaiting an answer`。

### 5.6 `services/api/routers/models.py`

- 新增 `AgentQuestionAnswerRequest(BaseModel)`：`answer: str = Field(min_length=1, max_length=4000)`（与现有请求模型风格一致）。

### 5.7 `services/api/execution_events.py`

- `PERSISTED` 增加 `"question"`、`"question_answered"`。
- `_STATUS` 增加 `"waiting_input": "waiting_input"`。
- `_done_type` 增加 `"waiting_input": "execution.run.waiting_input"`。
- `map_event`：
  - `run` / `done` 透传 `question_id`。
  - `step_finished` 且状态 `waiting_input` → `execution.step.waiting_input`，并设置 `index_status="waiting_input"`。
  - 新增 `question` → `execution.question.asked`，属性 `question_id`、`step_id`、`question`（截断 500）、`options`（截断 4 项）。
  - 新增 `question_answered` → `execution.question.answered`，属性 `question_id`、`answer_chars`。
- `_POINT_SPAN_TYPE` 增加两个 question 事件 → `"question"`。
- `started_at` CASE 的写入状态集合加入 `waiting_input`。

### 5.8 `contracts/json-schema/execution-run-event.v1.schema.json`

- `event_type` enum 增加：`execution.run.waiting_input`、`execution.step.waiting_input`、`execution.question.asked`、`execution.question.answered`。
- `payload.status` enum 增加 `"waiting_input"`。

### 5.9 `services/api/routers/runs.py`

- `get_run` 增加 `pending_question`：
  - 查询 `agent_run_questions` 中该 run 的 `pending` 行（`ORDER BY created_at DESC LIMIT 1`）。
  - 返回 `{id, step_id, question, options, created_at}`；无则 `None`。
- 其余字段与终端判定不变（`waiting_input` 仍非终态）。

### 5.10 `services/api/routers/inbox.py`

- `_question_items` 先查询 `agent_run_questions`：

```sql
SELECT q.id,q.created_at,q.question,q.step_id,ar.user_id,er.kind,er.permission_mode
FROM agent_run_questions q
JOIN agent_runs ar ON ar.id=q.run_id AND ar.tenant_id=q.tenant_id
JOIN execution_runs er ON er.id=q.run_id AND er.tenant_id=q.tenant_id
WHERE q.tenant_id=? AND q.status='pending' AND ar.status='waiting_input'
  [AND ar.user_id=? -- 非管理员]
ORDER BY q.created_at DESC LIMIT 100
```

- `item_id=q.id`、`run_id=q.run_id`、`title=q.question[:80]`、`subtitle="Agent 提问 · 等待你的回答"`、`status="pending"`、`severity="high"`。
- 保留原有 `waiting_approval` 且无 pending approval 的兜底查询（旧行为不回退）。

### 5.11 `services/api/push.py`

- 新增 `notify_question_created(db, *, tenant_id, user_id, run_id, question_id, question)`：
  - `kind="question"`、`subject_id=question_id`、`title="Agent 需要你的回答"`、`body=问题截断`、`data={"kind":"run","id":run_id}`。
  - 复用 `_deliver`，noop provider 下无副作用。

### 5.12 `services/api/database.py`

- `seed_agent_platform` 末尾写入 `ask_user` 工具定义并绑定到 Knowledge Assistant；schema 与迁移一致。

## 6. 手机端改动

### 6.1 `mobile/src/types.ts`

- 新增 `PendingQuestion { id, step_id, question, options: string[], created_at }`。
- `ExecutionRun` 增加 `pending_question?: PendingQuestion | null`。
- 新增 `AgentQuestionAnswerResult { question_id, run_id, status }`。

### 6.2 `mobile/src/lib/api.ts`

- 新增 `answerAgentQuestion(questionId, answer)` → `POST /agent/questions/{questionId}/answer`。

### 6.3 `mobile/src/lib/format.ts`

- `runStatusLabel` / `runStatusTone` 增加 `waiting_input: '等待回答'`（tone 用 `warning` 或现有等价色）。
- 事件标签增加：
  - `execution.run.waiting_input` → `等待回答`
  - `execution.step.waiting_input` → `步骤等待回答`
  - `execution.question.asked` → `Agent 提问`
  - `execution.question.answered` → `已回答`

### 6.4 `mobile/src/app/run/[id].tsx`

- 新增状态：`draft`、`submitting`、`answerError`、`answered`。
- 当 `run?.pending_question && !answered` 时渲染问题卡：
  - 标题「Agent 需要你的回答」。
  - 问题正文。
  - `options` 渲染为可点击快捷选项（点击填入输入框）。
  - 多行 `TextInput`，占位「输入你的回答…」，`maxLength=4000`。
  - 提交按钮：空输入或提交中禁用；点击调用 `api.answerAgentQuestion`。
  - 成功：`setAnswered(true)`、清空输入、`setPollKey(v=>v+1)`、`loadRun()`。
  - 409 视为已回答：`setAnswered(true)` + 刷新；其他错误展示在卡片内。
  - 提交后显示「回答已提交，运行继续中…」。
- `waiting_approval` 的「去待办处理审批」保留不变。
- 运行状态为 `waiting_input` 时保证轮询继续（现有非终态逻辑已满足）。

### 6.5 `mobile/src/app/(tabs)/index.tsx`

- 验证 `question` 项仍路由到 `/run/[id]`；如遇无 `run_id` 的情况保持现有兜底。预期无需代码改动。

## 7. 验证

### 7.1 静态与单测

```bash
bash scripts/sync_migrations.sh
python -m compileall -q services
pytest tests/test_inbox.py tests/test_run_events.py tests/test_request_models.py tests/test_agent_questions.py -q
cd mobile && npx tsc --noEmit && npx expo-doctor
```

新增 `tests/test_agent_questions.py`（沿用 `tests/test_inbox.py` 的 account/fixture 模式）：

- `map_event`：`waiting_input`、`question`、`question_answered` 的映射。
- `deterministic_plan`：普通问题不会选中 `ask_user`；仅绑定 `ask_user` 时兜底选中。
- `execute_plan`：执行器抛 `question_required` 时产出 `waiting_input` + `question_id`。
- 回答接口：pending → answered；重复回答 409；非 owner 403；运行状态非 `waiting_input` 409；run detail 返回 `pending_question`；inbox 出现该问题。

### 7.2 数据库

```bash
docker exec -i ipx-postgres-1 psql -U ipx -d ipx < deployments/postgres/migrations/V063__agent_run_questions.sql
```

### 7.3 接口 E2E（dev API :8000）

1. 登录种子账号 `mobile-ui-1796053895@example.com` / `mobile-ui-pass-123` / `ui-verify-41ee8033`。
2. 创建仅绑定 `ask_user` 的测试 Agent（或按现有绑定 API 绑定），取任一知识库 ID。
3. `POST /api/agent/runs` → 期望 `status=waiting_input` 且返回 `question_id`。
4. `GET /api/runs/{run_id}` → `pending_question.question` 非空。
5. `POST /api/agent/questions/{question_id}/answer` `{"answer":"使用 2025 年数据"}` → `answered`。
6. 轮询 `GET /api/runs/{run_id}/events?format=json` 直到 `succeeded`，断言包含 `execution.question.asked` 与 `execution.question.answered`。
7. 再答一次 → 409。

若 dev API 未热重载，停止现有后台进程并以同样命令重启（不重复启动第二个实例）。

### 7.4 手机端人工/浏览器

- 运行详情进入 `waiting_input` 运行：问题卡、选项、输入、提交可用。
- 提交后状态从「等待回答」转到「运行中」并最终完成。
- 待办 `question` 项点击直达运行详情。

## 8. 风险与回滚

- 后台恢复任务随进程重启丢失：回答已落库，运行状态为 `running`；可用 `POST /api/agent/runs/{id}/resume` 兜底恢复。
- 迁移是纯增量：回滚可 `DROP TABLE agent_run_questions` 并删除 `ask_user` 工具定义/绑定。
- `waiting_input` 为新增状态，旧客户端只会显示未知状态文案，不影响审批链路。
- `ask_user` 不默认参与 deterministic 匹配，避免普通问答被反问。

## 9. 验收标准

- Agent 能通过 `ask_user` 暂停运行，问题与选项持久化。
- 手机运行详情可回答问题；回答后运行从原计划继续并完成。
- 待办能看到真实问题并直达回答。
- 重复回答、越权回答、状态不符均被拒绝。
- 原有审批、运行事件、收件箱测试全部通过。
