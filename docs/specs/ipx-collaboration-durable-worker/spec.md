# IPX 协作运行 · 持久化任务认领与 Worker 恢复

> 状态：实施中
> 前置：数据库模式自动执行已验证（运行 `f6e94b35…`、`b6ad9f45…`）；协作记录已备份
> 范围：只改数据库引擎；Temporal 模式保持现有手动信号路径，下一步再接管自动执行
> 原则：不删除现有数据、不切换环境、不改变手动 start/complete/fail/review 契约

## 1. 目标

1. 任务执行不再依赖 API 进程内 `asyncio` 后台任务，改由独立 Worker 从数据库队列认领。
2. 每个任务执行有持久化状态、尝试次数、Agent 子运行 ID、起止时间、结果/错误与幂等键。
3. 认领使用 `FOR UPDATE SKIP LOCKED` + 租约；两个 Worker 并发时同一任务只被认领一次。
4. 定义重启恢复规则：
   - 未产生 Agent 子运行时租约过期 → 重新排队，可安全重跑。
   - 已产生 Agent 子运行时租约过期 → 标记 `UNCERTAIN`，不自动重跑，协作任务失败并保留原因。
5. API 的 `start?execute=true` 只做「推进任务 + 入队」，立即返回；Worker 负责真实执行。
6. 桌面端继续轮询同一运行详情接口，并展示排队/执行/失败/结果未知。

## 2. 数据模型（迁移 V087）

新表 `collaboration_task_executions`：

| 列 | 类型 | 说明 |
| --- | --- | --- |
| `id` | UUID PK | 执行记录 |
| `tenant_id` | UUID → tenants | RLS 隔离 |
| `run_id` | UUID → collaboration_runs | 所属运行 |
| `task_id` | TEXT | 任务 ID |
| `attempt` | INT ≥ 1 | 第几次执行（预留重试） |
| `status` | VARCHAR(16) | QUEUED / CLAIMED / RUNNING / SUCCEEDED / FAILED / UNCERTAIN |
| `idempotency_key` | TEXT | `sha256(tenant:run:task:attempt)`，唯一 |
| `requested_by` | UUID | 入队用户，Worker 创建子运行与审计时使用 |
| `claim_owner` | TEXT | Worker 标识 |
| `lease_generation` | INT | 每次认领 +1，用于 fencing |
| `lease_expires_at` | TIMESTAMPTZ | 租约到期 |
| `child_run_id` | UUID | Agent 子运行；写入后不再自动重跑 |
| `result_json` | JSONB | 任务结果 |
| `error` | TEXT | 失败/未知原因 |
| `started_at` / `finished_at` | TIMESTAMPTZ | 起止时间 |
| `created_at` / `updated_at` | TIMESTAMPTZ | 审计时间 |

约束与索引：

- `UNIQUE (tenant_id, run_id, task_id, attempt)`。
- 认领扫描索引 `(status, lease_expires_at) WHERE status IN ('QUEUED','CLAIMED','RUNNING')`。
- 运行详情查询索引 `(tenant_id, run_id, created_at)`。
- 与 `collaboration_runs` 相同的 `ENABLE/FORCE ROW LEVEL SECURITY` 与 tenant 策略。
- `GRANT SELECT, INSERT, UPDATE, DELETE ... TO ipx_app`。
- 迁移同时写入 `deployments/postgres/migrations/V087__collaboration_task_executions.sql`
  与 `services/identity-java/src/main/resources/db/migration/V087__collaboration_task_executions.sql`。

## 3. 队列与租约协议

新增 `services/api/collaboration_executions.py`：

- `enqueue(db, tenant_id, run_id, task_id, attempt) -> str | None`
  - `INSERT ... ON CONFLICT DO NOTHING RETURNING id`；重复入队不产生第二行。
- `claim_next(db, tenant_id, *, owner, lease_seconds) -> dict | None`
  - 只认领 `QUEUED`：子查询 `ORDER BY created_at FOR UPDATE SKIP LOCKED LIMIT 1`；
  - 更新为 `CLAIMED`、写 `claim_owner`、`lease_expires_at`、`lease_generation+1`。
- `expire_stale(db, tenant_id) -> list[dict]`
  - 扫描 `CLAIMED/RUNNING` 且租约已过期；
  - `child_run_id IS NULL` → 回到 `QUEUED`（清空 owner/lease）；
  - `child_run_id IS NOT NULL` → `UNCERTAIN`、`finished_at=now()`、写入未知原因；
  - 返回转为 `UNCERTAIN` 的行，供 Worker 同步把协作任务标记失败。
- `mark_running(db, exec_id, *, owner, generation, child_run_id) -> bool`
  - fencing 条件更新，`0` 行表示租约已被接管。
- `heartbeat(db, exec_id, *, owner, generation, lease_seconds) -> bool`
- `finish(db, exec_id, *, owner, generation, status, result=None, error="") -> bool`
- `list_for_run(db, tenant_id, run_id) -> list[dict]`：供运行详情展示。

所有函数只操作传入连接，由调用方提交，保证「执行状态 + 协作快照 + 审计」原子提交。

## 4. Worker

新增 `services/team/dispatch_worker.py`：

- owner：`<hostname>:<pid>`。
- 主循环：`dispatch_once()` → 有活立刻继续，无活按 `IPX_COLLABORATION_POLL_SECONDS`（默认 2s）休眠。
- `dispatch_once(owner, runner=None)`：
  1. 列出 tenants（`SELECT id FROM tenants`；该表无 RLS），逐租户：
     - `expire_stale`，对 `UNCERTAIN` 行调用 `_fail_task`；
     - `claim_next`。
  2. 认领到任务后执行：
     - 读取协作运行，构造问题文本（objective + 任务标题 + 依赖结果摘要）。
     - 若无 `child_run_id`：`execute_agent_run(..., queue_only=True)` 创建子运行并 `mark_running` 持久化 ID。
     - 心跳协程每 `LEASE/3` 秒续租；执行 `execute_agent_run(..., existing_run_id=child_run_id)`。
     - 成功 → 在同一事务里 `finish(SUCCEEDED)` + `run.complete` + 入队所有就绪任务 + 审计。
     - 失败 → `finish(FAILED)` + `run.fail` + 审计。
     - Agent 返回非 `completed` 状态（审批/追问暂停）按失败处理。
  3. 任一步 fencing 失败（`0` 行）→ 丢弃结果，不写协作状态。
- 执行失败不自动重试；`attempt` 与最终错误保留在记录里。规则明确：可能已有副作用的运行不盲目重跑。

环境变量：

- `IPX_COLLABORATION_POLL_SECONDS`（默认 2）
- `IPX_COLLABORATION_LEASE_SECONDS`（默认 120）
- 复用 `IPX_DATABASE_URL`、`IPX_CHAT_*`、`IPX_LLM_*`。

## 5. API 与部署

- `services/api/routers/collaboration.py`
  - `start_task(execute=true)`：加载运行 → `run.start` → `save_run` → `enqueue(attempt=task.attempts+1)` →
    审计 → commit；返回 `executing: true`，不再创建进程内任务。
  - 失败/阻塞/冲突路径不入队。
  - `get_collaboration` 与 mutate 响应附带 `executions` 列表。
  - 删除 `_BACKGROUND`、`asyncio.create_task` 与 `drive_run` 调用。
- `services/api/collaboration_executor.py`
  - 保留 `run_agent_task`、问题文本与摘要工具供 Worker 复用；
  - 删除进程内 `drive_run`。
- `deployments/compose/compose.yaml`
  - 新增 `collaboration-dispatch` 服务，`profile: core`，命令 `python -m services.team.dispatch_worker`，
    与 API 共用镜像和数据卷，依赖 `postgres` 健康。
  - 现有 `collaboration-worker`（Temporal，profile workflow）保持不动。
- `desktop/src/types.ts` / `CollaborationsPage.tsx`
  - 任务行展示执行状态与尝试次数；`UNCERTAIN` 显示「结果未知」；错误文本可见。
  - 轮询逻辑沿用现有 4 秒。

## 6. 恢复规则

| 场景 | 处理 |
| --- | --- |
| Worker 在认领前退出 | 行仍是 QUEUED，其他 Worker 继续认领 |
| Worker 认领后、创建子运行前退出 | 租约过期且 `child_run_id IS NULL` → 重新 QUEUED |
| Worker 在 Agent 执行期间退出 | 租约过期且 `child_run_id` 存在 → `UNCERTAIN`，任务 FAILED，不自动重跑 |
| 两个 Worker 同时认领 | `SKIP LOCKED` 只让一个成功；fencing 阻止旧 owner 写入 |
| 完成一个任务后崩溃 | 完成与后继入队同一事务提交，不会停在「依赖已满足但无人执行」 |

## 7. 验证

现有：

```bash
python -m pytest tests/test_collaboration_api.py tests/test_collaboration_autorun.py
cd desktop && npm run typecheck && npm test && npm run build
```

新增 `tests/test_collaboration_durable.py`：

1. 入队后 `claim_next` 只返回一次；第二个调用返回 `None`。
2. `child_run_id IS NULL` 的过期租约恢复为 `QUEUED`。
3. `child_run_id` 存在的过期租约变为 `UNCERTAIN`，协作任务 `FAILED`，错误可读。
4. `dispatch_once` + fake runner：依赖任务依次完成并进入 `REVIEWING`。
5. `start?execute=true` 只入库不入进程内任务；响应 `executing: true`。
6. 手动 `start` 不产生执行记录。

部署验收：

```bash
docker compose -f deployments/compose/compose.yaml --profile core up -d --no-deps collaboration-dispatch
docker compose -f deployments/compose/compose.yaml --profile core logs --tail=50 collaboration-dispatch
```

再走一次真实依赖链：点「开始执行」→ Worker 日志显示认领/完成 → 运行进入待评审 → 接受后 `ACCEPTED`。

## 8. 审批点

1. 新增迁移 V087 与 `collaboration_task_executions` 表。
2. 数据库模式执行由 `collaboration-dispatch` Worker 接管，API 只入队。
3. 已产生子运行的失联任务标记 `UNCERTAIN`，不自动重跑。
4. Temporal 模式本次不接管自动执行。

## 9. UNCERTAIN 人工对账（V088）

`POST /api/collaborations/{run_id}/tasks/{task_id}/executions/{execution_id}/reconcile`

请求体：

```json
{"action": "recheck | accept | mark_failed | defer", "note": "", "expected_version": 0}
```

规则：

- 只有 `UNCERTAIN` 执行可对账；读取 `agent_runs` 时强制按 `tenant_id` 过滤。
- 子运行 `agent_id` 必须等于任务 assignee，否则 409。
- `recheck`：记录 `last_checked_at` 与备注，返回 `recommendation`
  （completed / failed / running / missing），不改变任务状态。
- `accept`：仅当子运行 `completed`；原子写回结果、执行记录 `SUCCEEDED`、
  任务 `SUCCEEDED`，并推进下游就绪任务。
- `mark_failed`：仅当子运行 `failed/cancelled`；写回错误并让任务与运行失败。
- `defer`：必须带备注，保持 `UNCERTAIN`。
- 所有写操作使用 `reconcile_version` 做 fencing；旧页面或重复提交返回 409。
- 审计记录操作者、旧状态、子运行状态、备注与时间。
- 子运行仍在运行/不存在时不提供成功或失败提交，只能重查或稍后处理。
