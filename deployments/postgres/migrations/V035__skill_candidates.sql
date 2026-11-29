-- IPX Learning Loop v1: candidate skills distilled from completed Agent runs.
--
-- A candidate never affects runtime directly. It is evaluated against the run
-- that produced it, then an administrator publishes it into skill_definitions
-- (source='learned') or rejects it. One candidate per run keeps the loop
-- idempotent.

CREATE TABLE IF NOT EXISTS skill_candidates (
    id UUID PRIMARY KEY,
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    agent_id UUID,
    run_id UUID NOT NULL,
    conversation_id UUID,
    name VARCHAR(120) NOT NULL,
    description VARCHAR(500) NOT NULL DEFAULT '',
    content TEXT NOT NULL,
    scope VARCHAR(24) NOT NULL DEFAULT 'agent'
        CHECK (scope IN ('personal', 'agent', 'department', 'enterprise', 'public')),
    status VARCHAR(20) NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'evaluated', 'published', 'rejected')),
    score REAL NOT NULL DEFAULT 0 CHECK (score >= 0 AND score <= 1),
    evaluation_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    review_reason VARCHAR(500) NOT NULL DEFAULT '',
    published_skill_id UUID,
    created_by UUID,
    reviewed_by UUID,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE(tenant_id, run_id),
    FOREIGN KEY(tenant_id, run_id) REFERENCES agent_runs(tenant_id, id) ON DELETE CASCADE,
    FOREIGN KEY(tenant_id, created_by) REFERENCES users(tenant_id, id) ON DELETE SET NULL
);
CREATE INDEX IF NOT EXISTS idx_skill_candidates_status
    ON skill_candidates(tenant_id, status, created_at DESC);

ALTER TABLE skill_candidates ENABLE ROW LEVEL SECURITY;
ALTER TABLE skill_candidates FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_isolation ON skill_candidates;
CREATE POLICY tenant_isolation ON skill_candidates
    USING (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid);

GRANT SELECT, INSERT, UPDATE, DELETE ON skill_candidates TO ipx_app;
