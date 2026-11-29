-- IPX Team：多 Agent 协作运行（docs/project.md §7.4）。
--
-- 一次协作的目标、任务图、任务状态、共享引用和评审记录属于同一个聚合：
-- 任务状态迁移必须和评审结论一起提交，否则会出现「已 ACCEPTED 但任务仍
-- RUNNING」的不一致。``version`` 提供乐观并发——API 可以多副本，两个请求
-- 同时推进同一个 run 时，后者拿到 409 重读，而不是静默覆盖别人的结果。
CREATE TABLE IF NOT EXISTS collaboration_runs (
    id UUID PRIMARY KEY,
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    objective TEXT NOT NULL,
    status VARCHAR(16) NOT NULL
        CHECK (status IN ('PENDING', 'RUNNING', 'REVIEWING', 'ACCEPTED', 'REVISING', 'FAILED', 'CANCELLED')),
    revision INTEGER NOT NULL DEFAULT 0 CHECK (revision >= 0),
    max_revisions INTEGER NOT NULL DEFAULT 3 CHECK (max_revisions >= 0),
    tasks_json JSONB NOT NULL,
    messages_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    shared_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    version INTEGER NOT NULL DEFAULT 0,
    created_by UUID,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS collaboration_runs_tenant_created
    ON collaboration_runs(tenant_id, created_at DESC);

ALTER TABLE collaboration_runs ENABLE ROW LEVEL SECURITY;
ALTER TABLE collaboration_runs FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS collaboration_runs_tenant_isolation ON collaboration_runs;
CREATE POLICY collaboration_runs_tenant_isolation ON collaboration_runs
    USING (tenant_id = current_setting('app.tenant_id', true)::uuid)
    WITH CHECK (tenant_id = current_setting('app.tenant_id', true)::uuid);

GRANT SELECT, INSERT, UPDATE, DELETE ON collaboration_runs TO ipx_app;
