-- V049：Run 权限模式。
--
-- 只新增可空语义的列并提供默认值，历史数据无需回填。
--   default    高风险工具按原审批流程挂起
--   auto       仅 CRITICAL 需要人工审批
--   read_only  只允许低风险工具，不产生审批

ALTER TABLE agent_runs
    ADD COLUMN IF NOT EXISTS permission_mode VARCHAR(16) NOT NULL DEFAULT 'default';

ALTER TABLE agent_runs
    DROP CONSTRAINT IF EXISTS ck_agent_runs_permission_mode;
ALTER TABLE agent_runs
    ADD CONSTRAINT ck_agent_runs_permission_mode
    CHECK (permission_mode IN ('default', 'auto', 'read_only'));

ALTER TABLE execution_runs
    ADD COLUMN IF NOT EXISTS permission_mode VARCHAR(16) NOT NULL DEFAULT 'default';

ALTER TABLE execution_runs
    DROP CONSTRAINT IF EXISTS ck_execution_runs_permission_mode;
ALTER TABLE execution_runs
    ADD CONSTRAINT ck_execution_runs_permission_mode
    CHECK (permission_mode IN ('default', 'auto', 'read_only'));
