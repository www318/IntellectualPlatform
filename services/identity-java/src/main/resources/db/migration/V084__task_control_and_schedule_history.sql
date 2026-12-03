-- 统一任务控制面：记录一次 Run 由哪个定时计划触发。
--
-- execution_runs 是任务控制视图的唯一事实源；agent_runs 保留同名列，便于
-- 计划历史在 Agent 明细侧也能直接过滤。两列都可空，历史 Run 保持 NULL。

ALTER TABLE agent_runs ADD COLUMN IF NOT EXISTS schedule_id UUID;
ALTER TABLE execution_runs ADD COLUMN IF NOT EXISTS schedule_id UUID;

CREATE INDEX IF NOT EXISTS idx_execution_runs_schedule
    ON execution_runs(tenant_id, schedule_id, created_at DESC)
    WHERE schedule_id IS NOT NULL;
