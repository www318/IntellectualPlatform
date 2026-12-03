-- waiting_approval 从“终止点”改为“恢复点”：一次运行可以多次进出审批门。
--
-- step_id 让审批单、步骤记录与幂等账本指向同一个计划步骤：批准后写回该步骤的
-- 结果，续跑才能跳过它而不是再次触发审批。
-- resume_count 让反复进出审批门的运行有上限，并给审计提供“第几次恢复”的归因。
ALTER TABLE agent_run_steps ADD COLUMN IF NOT EXISTS step_id VARCHAR(120);
ALTER TABLE tool_executions ADD COLUMN IF NOT EXISTS step_id VARCHAR(120);
ALTER TABLE agent_runs ADD COLUMN IF NOT EXISTS resume_count INTEGER NOT NULL DEFAULT 0;

CREATE INDEX IF NOT EXISTS idx_agent_run_steps_run_step ON agent_run_steps(run_id, step_id);
CREATE INDEX IF NOT EXISTS idx_tool_executions_run_step ON tool_executions(run_id, step_id);
