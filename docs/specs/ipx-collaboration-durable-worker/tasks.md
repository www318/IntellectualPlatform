# 持久化任务认领与 Worker 恢复 · 任务清单

> 对应规格：`docs/specs/ipx-collaboration-durable-worker/spec.md`
> 顺序：迁移 → 队列存储 → Worker → API 入队 → 部署 → 前端 → 测试与验收

## [x] 任务 1：新增执行记录表迁移 V087

**文件**

- `deployments/postgres/migrations/V087__collaboration_task_executions.sql`
- `services/identity-java/src/main/resources/db/migration/V087__collaboration_task_executions.sql`

**改动**

- 按规格第 2 节建表、唯一约束、扫描索引、RLS 策略与 `ipx_app` 授权。
- 两份迁移内容保持一致。

**验收**

- 测试库初始化后表存在；`\d collaboration_task_executions` 显示约束与索引。

## [x] 任务 2：实现队列与租约存储

**文件**

- 新建 `services/api/collaboration_executions.py`

**改动**

- `enqueue` / `claim_next` / `expire_stale` / `mark_running` / `heartbeat` / `finish` / `list_for_run`。
- 认领只用 `SKIP LOCKED` 取 QUEUED；过期恢复区分有无 `child_run_id`。
- 全部函数不自行 commit。

**验收**

- 重复 enqueue 不产生第二行；第二个 claim 返回 None；过期恢复语义正确。

## [x] 任务 3：实现数据库 Worker

**文件**

- 新建 `services/team/dispatch_worker.py`
- 修改 `services/api/collaboration_executor.py`

**改动**

- 主循环 + `dispatch_once`（可注入 runner）。
- 认领后先创建 queued 子运行并持久化 `child_run_id`，再执行；心跳续租。
- 成功/失败在同一事务完成执行记录、协作快照与审计；成功后入队就绪任务。
- fencing 失败丢弃结果。
- `collaboration_executor.py` 删除 `drive_run`，保留可复用的 runner 与问题文本工具。

**验收**

- fake runner 下依赖链完成并进入 `REVIEWING`。
- 子运行创建后失联标记 `UNCERTAIN`，任务 FAILED。

## [x] 任务 4：API 改为入队

**文件**

- `services/api/routers/collaboration.py`

**改动**

- `start?execute=true`：start + save + enqueue + audit 同一事务提交，返回 `executing: true`。
- 删除进程内后台任务与 `_BACKGROUND`。
- 运行详情响应附带 `executions`。

**验收**

- 手动 start 无执行记录；execute=true 产生 QUEUED 记录且请求立即返回。

## [x] 任务 5：部署与前端展示

**文件**

- `deployments/compose/compose.yaml`
- `desktop/src/types.ts`
- `desktop/src/app/pages/CollaborationsPage.tsx`

**改动**

- 新增 `collaboration-dispatch`（profile core）。
- 任务行展示执行状态、尝试次数与错误；`UNCERTAIN` 显示「结果未知」。

**验收**

- `docker compose ... up -d --no-deps collaboration-dispatch` 正常启动。
- 桌面端类型检查通过，运行中可看到排队/执行/失败状态。

## [x] 任务 6：测试与真实验收

**文件**

- 新建 `tests/test_collaboration_durable.py`
- 更新 `tests/test_collaboration_autorun.py`

**改动**

- 覆盖规格第 7 节 1-6 项。
- 移除对已删除 `drive_run` 的测试。

**验收**

```bash
python -m pytest tests/test_collaboration_api.py tests/test_collaboration_autorun.py tests/test_collaboration_durable.py
cd desktop && npm run typecheck && npm test && npm run build
```

- 重建 API 与 Worker 后真实依赖链进入 `REVIEWING`，接受后 `ACCEPTED`。

## [x] 任务 7：UNCERTAIN 安全对账

**文件**

- 迁移 `V088__collaboration_reconcile.sql`
- `services/api/collaboration_reconcile.py`
- `services/api/collaboration_executions.py`
- `services/api/routers/collaboration.py` / `collaboration_models.py`
- `desktop/src/app/pages/CollaborationsPage.tsx`
- `tests/test_collaboration_reconcile.py`

**验收**

- 已完成子运行可写回成功；失败子运行保留失败；运行中/不存在只能重查。
- 重复提交、旧版本、跨租户子运行均被拒绝。
- 真实验证：`23ddffff-e228-4965-af89-cd4a2b80ead8` 从 `UNCERTAIN` 对账成功后 `ACCEPTED`。
