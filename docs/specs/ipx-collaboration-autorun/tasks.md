# IPX 协作运行 · 后端自动执行闭环 · 任务清单

> 对应规格：`docs/specs/ipx-collaboration-autorun/spec.md`
> 执行顺序：执行器 → 路由 → 测试 → 前端 → 回归验证
> 约束：默认手动行为不变；不新增数据库迁移；Temporal 模式不启用自动执行

## [x] 任务 1：实现后台驱动与默认 Agent runner

**文件**

- 新建 `services/api/collaboration_executor.py`

**改动**

1. 定义 `Runner = Callable[[str, str], Awaitable[dict]]`。
2. 实现 `run_agent_task(tenant_id, user_id, agent_id, question)`：
   - `database.connect(tenant_id)` 新开连接，`finally` 关闭。
   - 调用 `execute_agent_run(None, QueryRequest(question=question, agent_id=agent_id), {"tenant": tenant_id, "sub": user_id}, db, delegation_depth=1, sandbox_profile="restricted")`。
   - 返回原始结果；不在这里吞掉异常。
3. 实现 `drive_run(*, tenant_id, user_id, run_id, runner=None)`：
   - 独立连接加载运行；终态退出。
   - `RUNNING` 任务优先执行；否则按 `ready_tasks()` 顺序 `start()`。
   - 构造问题文本：objective + 任务标题 + 依赖结果摘要（answer 或 str，截断 600）。
   - 成功 `complete` 写 `{"run_id", "answer"}`；失败 `fail` 写错误文本。
   - 运行非 `completed` 状态按失败处理（写明 `waiting_approval` / `waiting_input`）。
   - 保存用 `save_run(expected_version=...)`；`CollaborationConflict` 最多重试 3 次。
   - 审计动作与手动接口同名，actor 为 `user_id`。
   - 循环上限 100，终态或无可运行任务时退出。
4. 捕获 `HTTPException` 用 `detail`，其它异常用 `str(exc)`；后台异常只记录日志，不抛出到请求。

**验收**

- fake runner 下两任务依赖运行能推进到 `REVIEWING`。
- runner 抛错时任务 `FAILED`、运行 `FAILED`。
- 不依赖 FastAPI 请求上下文即可运行。

## [x] 任务 2：在 start 接口增加 opt-in 执行参数

**文件**

- `services/api/routers/collaboration.py`

**改动**

1. `start_task` 改为 `async def`，签名增加 `execute: bool = Query(default=False)`。
2. 保留 `_mutate` 调用与错误映射；`mutate` 结果不变。
3. 仅当 `execute` 为真时：
   - `services.team.engine.temporal_enabled()` 为真 → `HTTPException(409, "automatic execution requires the database engine")`。
   - 用 `asyncio.create_task(drive_run(...))` 启动后台任务，`auth["sub"]` 作为 user_id。
   - 响应中追加 `"executing": True`。
4. 依赖未满足、状态非法、冲突等原有异常路径不启动后台任务。
5. 不在 Temporal 路由 `collaboration_temporal.py` 增加该参数。

**验收**

- 不带 `execute` 时响应与现状一致。
- 带 `execute=true` 时立即返回 200 与 `executing: true`，任务为 `RUNNING`。
- 被依赖阻塞时仍 400。

## [x] 任务 3：补充后端测试

**文件**

- 新建 `tests/test_collaboration_autorun.py`

**改动**

1. `test_drive_run_executes_dependency_chain`：创建 `b→a` 运行，fake runner 记录调用顺序并返回 completed，断言调用顺序 `a, b`，两任务 `SUCCEEDED`，运行 `REVIEWING`。
2. `test_drive_run_marks_failure`：fake runner 对 `b` 抛 `RuntimeError`，断言 `b` `FAILED`、运行 `FAILED`、`error` 非空。
3. `test_start_without_execute_keeps_manual_behaviour`：`POST start` 无参数，断言无 `executing`、任务 `RUNNING`。
4. `test_start_with_execute_spawns_background`：monkeypatch 路由模块中的 `drive_run`，断言 `executing is True` 且调用一次；不等待真实执行。
5. `test_start_execute_blocked_by_dependency`：对 `b` 传 `execute=true`，断言 400 且未 spawn。

**验收**

- 新增测试全部通过。
- `tests/test_collaboration_api.py` 无需修改仍通过。

## [x] 任务 4：桌面端自动刷新与提示

**文件**

- `desktop/src/app/pages/CollaborationsPage.tsx`

**改动**

1. `startTask` 请求 URL 追加 `?execute=true`。
2. 新增轮询 effect：`detail && !detail.terminal && detail.status === "RUNNING"` 时每 4 秒调用 `loadDetail(selectedId)`；条件不满足、切换运行或卸载时清理。
3. 运行中详情头部显示「自动执行中」。
4. 任务开始按钮文案改为「开始执行」。
5. 轮询失败不弹 toast，保留现有详情与错误条。

**验收**

- 点击开始后无需手动刷新即可看到任务状态变化。
- 运行进入 `REVIEWING` 或终态后轮询停止。
- `npm run typecheck` 通过。

## [x] 任务 5：回归验证

**命令**

```bash
pytest tests/test_collaboration_api.py tests/test_collaboration_autorun.py
cd desktop && npm run typecheck && npm test && npm run build
```

**手工冒烟**

1. 开发窗口新建两个有依赖的任务，成员选真实 Agent。
2. 点第一个任务「开始执行」。
3. 观察第一个完成后第二个自动开始并完成，运行进入「待评审」。
4. 接受评审，确认显示「已接受」。
5. 再建一条只含真实 Agent 的运行，手动完成第一个任务，确认手动链路未退化。

## 完成标准

- 自动执行链路在数据库引擎下跑通，运行最终进入 `REVIEWING`。
- 失败可读，运行进入 `FAILED`。
- 不传 `execute` 时行为与改动前一致，既有协作测试全绿。
- 桌面端自动刷新可用，typecheck / test / build 通过。
- 无数据库迁移、无 Temporal 行为变化。
