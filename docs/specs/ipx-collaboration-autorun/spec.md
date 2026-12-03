# IPX 协作运行 · 后端自动执行闭环

> 状态：待确认后实施
> 范围：在现有「协作运行」任务图上增加可选的自动执行能力
> 关系：接续 `services/team/orchestrator.py`、`services/api/routers/collaboration.py` 与 `desktop/src/app/pages/CollaborationsPage.tsx`
> 原则：默认行为不变，手动 start/complete/fail/review 全部保留；不新增数据库迁移

## 1. 目标与非目标

### 1.1 目标

1. 任务开始时后端真实调用分配到该任务的 Agent（模型、工具、审批配置取自 Agent 定义），把结果写回任务。
2. 任务成功后自动启动依赖已满足的就绪任务，直到全部完成并进入 `REVIEWING`。
3. 任务失败时写入错误并让运行进入 `FAILED`，错误原因在界面上可读。
4. 桌面端在自动执行期间自动刷新，用户无需手动点「刷新」就能看到任务依次完成。
5. 现有手动接口与既有测试保持可用：不传 `execute` 时行为与现在完全一致。

### 1.2 非目标

- 不改 Temporal 引擎：`IPX_COLLABORATION_ENGINE=temporal` 时继续手动推进，本规格的 `execute` 仅在数据库引擎生效。
- 不支持 `REVISE` 后自动重新执行：现有领域模型会把任务重置为 `PENDING` 且不保留 assignee，继续推进需要另外的重新分配设计。
- 不引入跨进程 durable worker：后台执行绑定在处理 `start` 请求的 API 进程内，进程重启会丢失正在进行的那一段执行。
- 不新增数据库字段或迁移；执行模式由请求参数表达，不落库。
- 不做任务级自动审批：Agent 遇到审批/追问暂停时，该任务按失败处理并给出明确原因。

## 2. 接口契约

### 2.1 启动任务

`POST /api/collaborations/{run_id}/tasks/{task_id}/start?execute=true`

| 请求 | 行为 | 响应 |
| --- | --- | --- |
| 无 `execute` 或 `execute=false` | 与现状完全一致：任务 `ASSIGNED → RUNNING` | 200，标准运行视图 |
| `execute=true`（数据库引擎） | 先提交 `start`，再在后台驱动整条依赖链 | 200，运行视图 + `"executing": true` |
| `execute=true` 但引擎为 Temporal | 不静默降级 | 409，说明自动执行仅支持数据库引擎 |

约束：

- 依赖未完成时仍按现有规则返回 400，不创建后台任务。
- `start` 的乐观锁冲突仍返回 409，不创建后台任务。
- 手动 `complete` / `fail` / `review` 契约不变。

### 2.2 后台驱动

新增 `services/api/collaboration_executor.py`：

```python
async def drive_run(
    *,
    tenant_id: str,
    user_id: str,
    run_id: str,
    runner: Runner | None = None,
) -> None
```

`Runner` 形状：

```python
Runner = Callable[[str, str], Awaitable[dict]]  # (agent_id, question) -> agent run result
```

循环逻辑：

1. 打开独立数据库连接，加载协作运行；运行已终态则退出。
2. 若存在 `RUNNING` 任务，执行它；否则从 `ready_tasks()` 中按任务图顺序取任务并 `start()`。
3. 调用 `runner` 真实执行任务 assignee。
4. 成功：`complete(task_id, {"run_id": ..., "answer": ...})`；失败：`fail(task_id, error)`。
5. 保存运行；遇到 `CollaborationConflict` 重新加载并重试，最多 3 次。
6. 继续下一轮，直到运行进入 `REVIEWING` / 终态，或没有可运行任务。
7. 循环上限 100 次，防止异常情况空转。

任务问题文本：

```
<objective>

当前子任务：<task.title>
依赖任务结果：
- <dep_id>: <结果摘要>
```

结果摘要取依赖任务 `result["answer"]`，没有则 `str(result)`，每条截断 600 字符。

默认 runner（`run_agent_task`）：

- 新开连接（后台任务不能复用请求连接）。
- 调用 `execute_agent_run(None, QueryRequest(question=question, agent_id=assignee), {"tenant": tenant_id, "sub": user_id}, db, delegation_depth=1, sandbox_profile="restricted")`。
- Agent 的模型、工具、审批配置由 `execute_agent_run` 现有快照逻辑决定，不在这里另造一套。
- 返回值状态不是 `completed` 时（如 `waiting_approval` / `waiting_input`），视为本任务失败，错误写明暂停状态，避免协作运行静默卡住。
- 捕获 `HTTPException` 时用其 `detail` 作为错误；其它异常用 `str(exc)`。

审计：

- 后台推进与手动接口写同样的动作名：`collaboration.task.start` / `collaboration.task.complete` / `collaboration.task.fail`。
- actor 使用发起 `start` 的用户 `auth["sub"]`。

## 3. 前端

文件：`desktop/src/app/pages/CollaborationsPage.tsx`

1. `startTask` 请求改为 `POST .../tasks/{id}/start?execute=true`。
2. 运行中出现 `RUNNING` 任务时，每 4 秒静默调用一次 `loadDetail(selectedId)`；运行终态、切换运行或组件卸载时清理计时器。
3. 运行中在详情头部显示「自动执行中」提示；开始按钮文案改为「开始执行」。
4. 自动刷新失败不弹 toast，保留当前详情并沿用现有错误展示。

不改 `desktop/src/types.ts`：`executing` 是可选附加字段，前端不依赖它。

## 4. 文件清单

| 文件 | 类型 | 说明 |
| --- | --- | --- |
| `services/api/collaboration_executor.py` | 新增 | 后台驱动、默认 Agent runner、审计与乐观锁重试 |
| `services/api/routers/collaboration.py` | 修改 | `start_task` 改 async，新增 `execute` 查询参数并 spawn 后台任务 |
| `desktop/src/app/pages/CollaborationsPage.tsx` | 修改 | `execute=true`、运行中轮询与提示 |
| `tests/test_collaboration_autorun.py` | 新增 | 驱动链路、失败路径、接口 opt-in 测试 |
| `docs/specs/ipx-collaboration-autorun/tasks.md` | 新增 | 执行清单 |

## 5. 测试

### 5.1 驱动链路（不启动模型）

- 用 `collaboration_store` 创建两任务依赖运行（`b` 依赖 `a`）。
- 注入 fake runner，按 `agent_id` 返回 `{"run_id": "mock", "status": "completed", "answer": "..."}`。
- 断言：`a`、`b` 依次 `SUCCEEDED`，运行 `REVIEWING`，审计各一条。

### 5.2 失败路径

- fake runner 对第二个任务抛错。
- 断言：`b` 为 `FAILED`，运行 `FAILED`，错误文本可读。

### 5.3 接口 opt-in

- 不传 `execute`：响应无 `executing`，任务保持 `RUNNING`（现有行为）。
- 传 `execute=true` 且 monkeypatch spawn 为记录函数：响应 200 且 `executing is True`，spawn 被调用一次。
- 依赖未满足时传 `execute=true`：仍 400，spawn 未调用。

### 5.4 回归

- `pytest tests/test_collaboration_api.py tests/test_collaboration_autorun.py`
- `cd desktop && npm run typecheck && npm test && npm run build`

## 6. 手工冒烟

1. 开发窗口「协作运行」新建两个有依赖的任务，成员选择真实 Agent。
2. 点击第一个任务的「开始执行」。
3. 观察第一个任务完成、第二个任务自动开始并完成，运行进入「待评审」。
4. 接受评审后显示「已接受」。
5. 再建一条只含真实 Agent 的运行，手动完成第一个任务，确认手动链路仍可用。

## 7. 风险与取舍

- 后台执行在 API 进程内：进程重启会丢失当前段执行；任务会停在 `RUNNING`，需要人工 `fail` 或重试。后续可迁移到 Temporal activity。
- 依赖任务串行启动：执行时长变长，但并发与配额更可控，也避免同一 Agent 被同时占用。
- Agent 不存在或模型未配置：任务会以清晰错误失败，而不是伪装成功。
- `execute` 未落库：同一个运行的手动与自动混合推进是允许的，不需要额外状态。

## 8. 审批点

实施前需确认：

1. 用 `start?execute=true` 作为 opt-in，默认手动；不新增持久化字段或迁移。
2. 依赖任务按任务图顺序串行自动启动。
3. 后台执行仅在数据库引擎启用，Temporal 模式明确拒绝。
4. 前端运行中 4 秒轮询，终态停止。
