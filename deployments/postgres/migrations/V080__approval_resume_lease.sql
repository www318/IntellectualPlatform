-- 审批恢复的租约与计数：抢占只保证不并发，租约负责“抢占者崩了怎么办”。
--
-- resume_owner / resume_lease_expires_at 由恢复入口写入，执行期间持续续租；
-- 看门狗扫描租约过期的 running 运行，重新触发或落到 failed。
-- approval_count 记录一次运行进出审批门的次数，供运营观察审批摩擦。
ALTER TABLE agent_runs ADD COLUMN IF NOT EXISTS approval_count INTEGER NOT NULL DEFAULT 0;
ALTER TABLE agent_runs ADD COLUMN IF NOT EXISTS resume_owner VARCHAR(120);
ALTER TABLE agent_runs ADD COLUMN IF NOT EXISTS resume_lease_expires_at TIMESTAMPTZ;

CREATE INDEX IF NOT EXISTS idx_agent_runs_resume_lease
    ON agent_runs(resume_lease_expires_at) WHERE resume_owner IS NOT NULL;
