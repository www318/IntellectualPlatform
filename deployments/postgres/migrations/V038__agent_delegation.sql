-- Autonomy v3: sandboxed child runs and explicit Agent-to-Agent delegation.
--
-- A delegated child is a normal agent_runs row with parent_run_id/depth set
-- and sandbox_profile='restricted'. Its tool policy excludes HIGH/CRITICAL
-- tools and tools that require approval, so a child can never silently inherit
-- the parent's privileges.

ALTER TABLE agent_runs
    ADD COLUMN IF NOT EXISTS parent_run_id UUID,
    ADD COLUMN IF NOT EXISTS delegation_depth INTEGER NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS sandbox_profile VARCHAR(20) NOT NULL DEFAULT 'standard';

DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'agent_runs_sandbox_profile_check') THEN
        ALTER TABLE agent_runs ADD CONSTRAINT agent_runs_sandbox_profile_check
            CHECK (sandbox_profile IN ('standard', 'restricted'));
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'agent_runs_delegation_depth_check') THEN
        ALTER TABLE agent_runs ADD CONSTRAINT agent_runs_delegation_depth_check
            CHECK (delegation_depth BETWEEN 0 AND 4);
    END IF;
END $$;

CREATE TABLE IF NOT EXISTS agent_delegations (
    id UUID PRIMARY KEY,
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    parent_run_id UUID NOT NULL,
    child_run_id UUID,
    parent_agent_id UUID NOT NULL,
    target_agent_id UUID NOT NULL,
    knowledge_base_id UUID NOT NULL,
    question TEXT NOT NULL,
    status VARCHAR(20) NOT NULL DEFAULT 'running'
        CHECK (status IN ('running', 'completed', 'failed', 'blocked')),
    answer TEXT NOT NULL DEFAULT '',
    error TEXT NOT NULL DEFAULT '',
    duration_ms INTEGER,
    created_by UUID,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    FOREIGN KEY(tenant_id, parent_run_id) REFERENCES agent_runs(tenant_id, id) ON DELETE CASCADE,
    FOREIGN KEY(tenant_id, child_run_id) REFERENCES agent_runs(tenant_id, id) ON DELETE SET NULL,
    FOREIGN KEY(tenant_id, created_by) REFERENCES users(tenant_id, id) ON DELETE SET NULL
);
CREATE INDEX IF NOT EXISTS idx_agent_delegations_parent
    ON agent_delegations(tenant_id, parent_run_id, created_at DESC);

ALTER TABLE agent_delegations ENABLE ROW LEVEL SECURITY;
ALTER TABLE agent_delegations FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_isolation ON agent_delegations;
CREATE POLICY tenant_isolation ON agent_delegations
    USING (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid);

GRANT SELECT, INSERT, UPDATE, DELETE ON agent_delegations TO ipx_app;
