-- Plan-level delegation: run lineage, idempotent child creation, delegation policy.
--
-- V038 gave us parent_run_id/delegation_depth and the agent_delegations ledger.
-- That covers the REST path where an external caller asks for one child. It does
-- not cover a plan that fans out to several children: we cannot tell which plan
-- step spawned which run, we cannot find the root of a three-level chain without
-- a recursive walk, and a retried step would silently create a second child.
--
-- These columns close that gap.

ALTER TABLE agent_runs
    ADD COLUMN IF NOT EXISTS root_run_id UUID,
    ADD COLUMN IF NOT EXISTS delegation_step_id TEXT,
    ADD COLUMN IF NOT EXISTS child_sequence INTEGER NOT NULL DEFAULT 0;

-- Roots are their own root; every child inherits its parent's root so the whole
-- task tree is reachable with one equality predicate instead of a recursive CTE.
UPDATE agent_runs SET root_run_id = id WHERE root_run_id IS NULL AND parent_run_id IS NULL;

WITH RECURSIVE lineage AS (
    SELECT id, root_run_id
      FROM agent_runs
     WHERE root_run_id IS NOT NULL
    UNION ALL
    SELECT child.id, lineage.root_run_id
      FROM agent_runs child
      JOIN lineage ON child.parent_run_id = lineage.id
     WHERE child.root_run_id IS NULL
)
UPDATE agent_runs r
   SET root_run_id = lineage.root_run_id
  FROM lineage
 WHERE r.id = lineage.id
   AND r.root_run_id IS DISTINCT FROM lineage.root_run_id;

CREATE INDEX IF NOT EXISTS idx_agent_runs_parent
    ON agent_runs(tenant_id, parent_run_id)
    WHERE parent_run_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_agent_runs_root
    ON agent_runs(tenant_id, root_run_id)
    WHERE root_run_id IS NOT NULL;

-- One child per (parent, plan step, attempt). The partial index keeps root rows
-- (parent_run_id IS NULL) out of the constraint entirely. A deliberate retry is
-- expressed by bumping child_sequence rather than by dropping the guard.
CREATE UNIQUE INDEX IF NOT EXISTS uq_agent_runs_delegation_execution
    ON agent_runs(tenant_id, parent_run_id, delegation_step_id, child_sequence)
    WHERE parent_run_id IS NOT NULL AND delegation_step_id IS NOT NULL;

-- Delegation policy: per-agent budget and target restrictions. A NULL column
-- means "inherit the tenant default"; an explicit value clamps it further.
CREATE TABLE IF NOT EXISTS agent_delegation_policies (
    id UUID PRIMARY KEY,
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    agent_id UUID NOT NULL,
    max_depth INTEGER CHECK (max_depth BETWEEN 1 AND 4),
    max_children INTEGER CHECK (max_children BETWEEN 1 AND 64),
    max_total_runs INTEGER CHECK (max_total_runs BETWEEN 1 AND 256),
    allowed_target_agent_ids UUID[],
    deny_target_agent_ids UUID[],
    require_target_in_team BOOLEAN NOT NULL DEFAULT FALSE,
    max_child_risk_level VARCHAR(10) NOT NULL DEFAULT 'MEDIUM'
        CHECK (max_child_risk_level IN ('LOW', 'MEDIUM', 'HIGH', 'CRITICAL')),
    enabled BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE(tenant_id, agent_id)
);

ALTER TABLE agent_delegation_policies ENABLE ROW LEVEL SECURITY;
ALTER TABLE agent_delegation_policies FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_isolation ON agent_delegation_policies;
CREATE POLICY tenant_isolation ON agent_delegation_policies
    USING (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid);

GRANT SELECT, INSERT, UPDATE, DELETE ON agent_delegation_policies TO ipx_app;
