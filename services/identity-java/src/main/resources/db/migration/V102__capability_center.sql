-- IPX Capability Center: capability snapshot, skill manifest declarations,
-- agent↔skill bindings, tool output schema, tool execution cost, and the
-- MCP manifest policy needed for sync-time allow-list convergence.

-- G2: skill manifest declarations (tools/permissions/inputs/outputs/risk_level/entrypoint)
ALTER TABLE skill_definitions
    ADD COLUMN IF NOT EXISTS manifest_json TEXT;

-- G4: explicit agent ↔ skill bindings with a pinned version.
CREATE TABLE IF NOT EXISTS agent_skill_bindings (
    id UUID PRIMARY KEY,
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    agent_id UUID NOT NULL,
    skill_id UUID NOT NULL,
    version INTEGER NOT NULL DEFAULT 1,
    enabled BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    created_by UUID,
    UNIQUE (tenant_id, agent_id, skill_id)
);

CREATE INDEX IF NOT EXISTS idx_agent_skill_bindings_agent
    ON agent_skill_bindings(tenant_id, agent_id);

-- G13: optional tool output schema for result validation.
ALTER TABLE tool_definitions
    ADD COLUMN IF NOT EXISTS output_schema_json TEXT;

-- G22: third-party / tool execution cost accounting (NULL = not billed).
ALTER TABLE tool_executions
    ADD COLUMN IF NOT EXISTS cost_usd NUMERIC(14, 6);

-- G21: immutable per-run capability snapshot (skills/tools/policy resolved at start).
ALTER TABLE agent_runs
    ADD COLUMN IF NOT EXISTS capability_snapshot_json TEXT;

-- G12: manifest policy (tools.allow / approval_required / read_only) stored per
-- server so /sync can re-apply it after every tool refresh.
ALTER TABLE mcp_servers
    ADD COLUMN IF NOT EXISTS manifest_policy_json TEXT;
