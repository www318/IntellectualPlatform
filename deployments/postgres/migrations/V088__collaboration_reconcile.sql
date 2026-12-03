-- UNCERTAIN 执行的人工对账（docs/specs/ipx-collaboration-durable-worker）。
--
-- Worker 在租约过期且 Agent 子运行已创建时只标记执行记录为 UNCERTAIN，
-- 不自动重跑。管理员读取子运行后，用 reconcile_version 做 fencing，
-- 把「已确认完成/失败」的结论原子地写回执行记录与协作快照。
ALTER TABLE collaboration_task_executions
    ADD COLUMN IF NOT EXISTS reconcile_version INTEGER NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS reconciled_by UUID,
    ADD COLUMN IF NOT EXISTS reconciled_at TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS reconcile_note TEXT NOT NULL DEFAULT '',
    ADD COLUMN IF NOT EXISTS last_checked_at TIMESTAMPTZ;
