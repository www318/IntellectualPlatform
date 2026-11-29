-- IPX Autonomy v1: tenant-scoped scheduled Agent runs.
--
-- Scope is deliberately limited to a recurring knowledge question executed by
-- an existing Agent. Browser/terminal tools, sandboxing and multi-Agent
-- delegation are not enabled by this migration.
--
-- The worker has no tenant context, so claiming due rows is a narrow SECURITY
-- DEFINER function instead of a cross-tenant table read.

CREATE TABLE IF NOT EXISTS agent_schedules (
    id UUID PRIMARY KEY,
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    user_id UUID NOT NULL,
    agent_id UUID NOT NULL,
    knowledge_base_id UUID NOT NULL,
    name VARCHAR(120) NOT NULL,
    question TEXT NOT NULL,
    interval_seconds INTEGER NOT NULL CHECK (interval_seconds BETWEEN 60 AND 86400),
    enabled BOOLEAN NOT NULL DEFAULT TRUE,
    next_run_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_run_at TIMESTAMPTZ,
    last_run_id UUID,
    last_error TEXT NOT NULL DEFAULT '',
    created_by UUID,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE(tenant_id, name),
    FOREIGN KEY(tenant_id, user_id) REFERENCES users(tenant_id, id) ON DELETE CASCADE,
    FOREIGN KEY(tenant_id, created_by) REFERENCES users(tenant_id, id) ON DELETE SET NULL
);
CREATE INDEX IF NOT EXISTS idx_agent_schedules_due
    ON agent_schedules(enabled, next_run_at);

ALTER TABLE agent_schedules ENABLE ROW LEVEL SECURITY;
ALTER TABLE agent_schedules FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_isolation ON agent_schedules;
CREATE POLICY tenant_isolation ON agent_schedules
    USING (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid);

GRANT SELECT, INSERT, UPDATE, DELETE ON agent_schedules TO ipx_app;

CREATE OR REPLACE FUNCTION ipx_claim_due_agent_schedules(p_limit INTEGER)
RETURNS TABLE(
    id UUID, tenant_id UUID, user_id UUID, agent_id UUID, knowledge_base_id UUID,
    name VARCHAR(120), question TEXT, interval_seconds INTEGER
)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
BEGIN
    IF p_limit < 1 OR p_limit > 50 THEN
        RAISE EXCEPTION 'p_limit must be between 1 and 50';
    END IF;
    RETURN QUERY
    WITH due AS (
        SELECT s.id FROM agent_schedules s
        WHERE s.enabled = TRUE AND s.next_run_at <= now()
        ORDER BY s.next_run_at
        LIMIT p_limit
        FOR UPDATE SKIP LOCKED
    ), claimed AS (
        UPDATE agent_schedules s
        SET next_run_at = now() + (s.interval_seconds * interval '1 second'),
            last_run_at = now(), updated_at = now()
        FROM due
        WHERE s.id = due.id
        RETURNING s.id, s.tenant_id, s.user_id, s.agent_id, s.knowledge_base_id,
                  s.name, s.question, s.interval_seconds
    )
    SELECT * FROM claimed;
END $$;

GRANT EXECUTE ON FUNCTION ipx_claim_due_agent_schedules(INTEGER) TO ipx_app;
