-- 协作任务的持久化执行队列（docs/specs/ipx-collaboration-durable-worker）。
--
-- API 只把任务推进到 RUNNING 并写入一条 QUEUED 记录；真实 Agent 执行由
-- collaboration-dispatch Worker 认领。认领使用 FOR UPDATE SKIP LOCKED，
-- 租约 + lease_generation 提供 fencing：被接管后的旧 Worker 写不进结果。
--
-- 恢复规则（由 Worker 扫描过期租约）：
--   child_run_id IS NULL      -> 尚未开始副作用，安全回到 QUEUED；
--   child_run_id IS NOT NULL  -> 结果未知，标记 UNCERTAIN，不自动重跑。
CREATE TABLE IF NOT EXISTS collaboration_task_executions (
    id UUID PRIMARY KEY,
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    run_id UUID NOT NULL REFERENCES collaboration_runs(id) ON DELETE CASCADE,
    task_id TEXT NOT NULL,
    attempt INTEGER NOT NULL DEFAULT 1 CHECK (attempt >= 1),
    status VARCHAR(16) NOT NULL
        CHECK (status IN ('QUEUED', 'CLAIMED', 'RUNNING', 'SUCCEEDED', 'FAILED', 'UNCERTAIN')),
    idempotency_key TEXT NOT NULL,
    requested_by UUID,
    claim_owner TEXT,
    lease_generation INTEGER NOT NULL DEFAULT 0,
    lease_expires_at TIMESTAMPTZ,
    child_run_id UUID,
    result_json JSONB,
    error TEXT NOT NULL DEFAULT '',
    started_at TIMESTAMPTZ,
    finished_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, run_id, task_id, attempt),
    UNIQUE (idempotency_key)
);

-- 认领扫描只覆盖未终结的执行；条件索引让轮询保持廉价。
CREATE INDEX IF NOT EXISTS collaboration_task_executions_claim
    ON collaboration_task_executions(status, lease_expires_at)
    WHERE status IN ('QUEUED', 'CLAIMED', 'RUNNING');

CREATE INDEX IF NOT EXISTS collaboration_task_executions_run
    ON collaboration_task_executions(tenant_id, run_id, created_at);

ALTER TABLE collaboration_task_executions ENABLE ROW LEVEL SECURITY;
ALTER TABLE collaboration_task_executions FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS collaboration_task_executions_tenant_isolation ON collaboration_task_executions;
CREATE POLICY collaboration_task_executions_tenant_isolation ON collaboration_task_executions
    USING (tenant_id = current_setting('app.tenant_id', true)::uuid)
    WITH CHECK (tenant_id = current_setting('app.tenant_id', true)::uuid);

GRANT SELECT, INSERT, UPDATE, DELETE ON collaboration_task_executions TO ipx_app;
