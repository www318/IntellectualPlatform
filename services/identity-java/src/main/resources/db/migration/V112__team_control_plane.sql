-- V110: Team Control Plane — versioned team configuration.
--
-- Adds immutable team versions, member version bindings, team policies,
-- and lifecycle fields to team runs. Existing V042 tables are extended
-- (no historical migrations modified).

-- Immutable team configuration snapshots.
CREATE TABLE IF NOT EXISTS agent_team_versions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    team_id UUID NOT NULL,
    version_number INTEGER NOT NULL,
    config_snapshot JSONB NOT NULL DEFAULT '{}'::jsonb,
    config_hash CHAR(64) NOT NULL,
    created_by UUID,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE(tenant_id, team_id, version_number),
    UNIQUE(tenant_id, id),
    FOREIGN KEY(tenant_id, team_id) REFERENCES agent_teams(tenant_id, id) ON DELETE CASCADE
);

-- Per-version member snapshots with immutable agent version bindings.
CREATE TABLE IF NOT EXISTS agent_team_version_members (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    team_version_id UUID NOT NULL,
    agent_id UUID NOT NULL,
    agent_version_id UUID NOT NULL,
    role VARCHAR(40) NOT NULL DEFAULT 'member',
    execution_order INTEGER NOT NULL DEFAULT 0,
    config_override JSONB NOT NULL DEFAULT '{}'::jsonb,
    UNIQUE(team_version_id, agent_id),
    UNIQUE(tenant_id, id),
    FOREIGN KEY(tenant_id, team_version_id) REFERENCES agent_team_versions(tenant_id, id) ON DELETE CASCADE
);

-- Team-level policies (extends Agent-level delegation policies).
CREATE TABLE IF NOT EXISTS agent_team_policies (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    team_id UUID NOT NULL,
    policy_version INTEGER NOT NULL DEFAULT 1,
    max_children INTEGER NOT NULL DEFAULT 10,
    max_concurrent_children INTEGER NOT NULL DEFAULT 4,
    max_total_runs INTEGER NOT NULL DEFAULT 20,
    max_depth INTEGER NOT NULL DEFAULT 3,
    max_token_budget BIGINT NOT NULL DEFAULT 500000,
    max_cost_budget_usd NUMERIC(18,8) NOT NULL DEFAULT 50.0,
    max_execution_seconds INTEGER NOT NULL DEFAULT 3600,
    allowed_agents JSONB NOT NULL DEFAULT '[]'::jsonb,
    denied_agents JSONB NOT NULL DEFAULT '[]'::jsonb,
    allowed_tools JSONB NOT NULL DEFAULT '[]'::jsonb,
    denied_tools JSONB NOT NULL DEFAULT '[]'::jsonb,
    max_risk_level VARCHAR(16) NOT NULL DEFAULT 'MEDIUM',
    require_approval BOOLEAN NOT NULL DEFAULT TRUE,
    enabled BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE(tenant_id, team_id, policy_version),
    UNIQUE(tenant_id, id),
    FOREIGN KEY(tenant_id, team_id) REFERENCES agent_teams(tenant_id, id) ON DELETE CASCADE
);

-- Extend agent_team_members with immutable version binding.
ALTER TABLE agent_team_members
    ADD COLUMN IF NOT EXISTS agent_version_id UUID;

-- Extend agent_team_runs with version binding and lifecycle fields.
ALTER TABLE agent_team_runs
    ADD COLUMN IF NOT EXISTS team_version_id UUID,
    ADD COLUMN IF NOT EXISTS config_snapshot JSONB NOT NULL DEFAULT '{}'::jsonb,
    ADD COLUMN IF NOT EXISTS policy_snapshot JSONB NOT NULL DEFAULT '{}'::jsonb,
    ADD COLUMN IF NOT EXISTS checkpoint_data JSONB NOT NULL DEFAULT '{}'::jsonb,
    ADD COLUMN IF NOT EXISTS pause_reason VARCHAR(500) NOT NULL DEFAULT '',
    ADD COLUMN IF NOT EXISTS resumed_at TIMESTAMPTZ;

-- Extend agent_team_tasks with attempt tracking.
ALTER TABLE agent_team_tasks
    ADD COLUMN IF NOT EXISTS agent_version_id UUID,
    ADD COLUMN IF NOT EXISTS attempt_number INTEGER NOT NULL DEFAULT 1,
    ADD COLUMN IF NOT EXISTS previous_attempt_id UUID,
    ADD COLUMN IF NOT EXISTS operation_key VARCHAR(300) NOT NULL DEFAULT '';

-- Team approvals linked to specific tasks.
CREATE TABLE IF NOT EXISTS agent_team_approvals (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    team_run_id UUID NOT NULL,
    team_task_id UUID NOT NULL,
    agent_run_id UUID,
    approval_type VARCHAR(40) NOT NULL DEFAULT 'tool_execution',
    status VARCHAR(20) NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending','approved','rejected','expired','cancelled')),
    requested_action VARCHAR(200) NOT NULL DEFAULT '',
    requested_by UUID,
    decided_by UUID,
    decision_reason TEXT NOT NULL DEFAULT '',
    request_fingerprint CHAR(64) NOT NULL DEFAULT '',
    expires_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    decided_at TIMESTAMPTZ,
    UNIQUE(tenant_id, id),
    FOREIGN KEY(tenant_id, team_run_id) REFERENCES agent_team_runs(tenant_id, id) ON DELETE CASCADE
);

-- Team lifecycle events (append-only).
CREATE TABLE IF NOT EXISTS agent_team_events (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    team_run_id UUID NOT NULL,
    sequence BIGSERIAL,
    event_type VARCHAR(80) NOT NULL,
    payload JSONB NOT NULL DEFAULT '{}'::jsonb,
    occurred_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE(tenant_id, id),
    UNIQUE(tenant_id, team_run_id, sequence)
);

-- Indexes
CREATE INDEX IF NOT EXISTS idx_team_versions_team ON agent_team_versions(tenant_id, team_id, version_number DESC);
CREATE INDEX IF NOT EXISTS idx_team_version_members ON agent_team_version_members(tenant_id, team_version_id);
CREATE INDEX IF NOT EXISTS idx_team_policies_team ON agent_team_policies(tenant_id, team_id, policy_version DESC);
CREATE INDEX IF NOT EXISTS idx_team_runs_version ON agent_team_runs(tenant_id, team_version_id);
CREATE INDEX IF NOT EXISTS idx_team_approvals_run ON agent_team_approvals(tenant_id, team_run_id, status);
CREATE INDEX IF NOT EXISTS idx_team_events_run ON agent_team_events(tenant_id, team_run_id, sequence);

-- RLS
DO $$ DECLARE t TEXT; BEGIN
  FOREACH t IN ARRAY ARRAY[
    'agent_team_versions','agent_team_version_members','agent_team_policies',
    'agent_team_approvals','agent_team_events'
  ] LOOP
    EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
    EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', t);
    EXECUTE format('DROP POLICY IF EXISTS tenant_isolation ON %I', t);
    EXECUTE format(
      'CREATE POLICY tenant_isolation ON %I USING '
      '(tenant_id = nullif(current_setting(''app.tenant_id'', true), '''')::uuid) '
      'WITH CHECK (tenant_id = nullif(current_setting(''app.tenant_id'', true), '''')::uuid)',
      t
    );
    EXECUTE format('GRANT SELECT, INSERT, UPDATE, DELETE ON %I TO ipx_app', t);
  END LOOP;
END $$;
