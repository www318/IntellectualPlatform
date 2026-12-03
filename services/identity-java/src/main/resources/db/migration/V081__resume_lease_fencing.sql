-- 租约 fencing 与看门狗扫描索引。
--
-- lease_generation 每次抢占 +1：旧 owner 的写入带 (resume_owner, lease_generation)
-- 条件，被接管后写不进去，交叉写入从“静默覆盖”变成显式失败。
ALTER TABLE agent_runs ADD COLUMN IF NOT EXISTS lease_generation INTEGER NOT NULL DEFAULT 0;

-- 看门狗每 60 秒按 (status, 过期租约) 扫描；条件索引只覆盖有待补偿租约的行。
CREATE INDEX IF NOT EXISTS idx_agent_runs_resume_scan
    ON agent_runs(status, resume_lease_expires_at) WHERE resume_owner IS NOT NULL;
