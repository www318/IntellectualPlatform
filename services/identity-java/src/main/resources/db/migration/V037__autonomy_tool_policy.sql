-- Autonomy v2: per-schedule tool policy.
--
-- A schedule can cap the tool risk it may plan with and optionally name an
-- explicit allowlist. Runs persist the same policy so a resumed or approved
-- run cannot silently regain tools that were filtered at scheduling time.

ALTER TABLE agent_schedules
    ADD COLUMN IF NOT EXISTS allowed_tools JSONB NOT NULL DEFAULT '[]'::jsonb,
    ADD COLUMN IF NOT EXISTS max_risk_level VARCHAR(16) NOT NULL DEFAULT 'MEDIUM';

ALTER TABLE agent_runs
    ADD COLUMN IF NOT EXISTS allowed_tools JSONB NOT NULL DEFAULT '[]'::jsonb,
    ADD COLUMN IF NOT EXISTS max_risk_level VARCHAR(16) NOT NULL DEFAULT 'CRITICAL';

DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'agent_schedules_risk_check') THEN
        ALTER TABLE agent_schedules ADD CONSTRAINT agent_schedules_risk_check
            CHECK (max_risk_level IN ('LOW', 'MEDIUM', 'HIGH', 'CRITICAL'));
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'agent_runs_risk_check') THEN
        ALTER TABLE agent_runs ADD CONSTRAINT agent_runs_risk_check
            CHECK (max_risk_level IN ('LOW', 'MEDIUM', 'HIGH', 'CRITICAL'));
    END IF;
END $$;

DROP FUNCTION IF EXISTS ipx_claim_due_agent_schedules(INTEGER);

CREATE OR REPLACE FUNCTION ipx_claim_due_agent_schedules(p_limit INTEGER)
RETURNS TABLE(
    id UUID, tenant_id UUID, user_id UUID, agent_id UUID, knowledge_base_id UUID,
    name VARCHAR(120), question TEXT, interval_seconds INTEGER,
    allowed_tools JSONB, max_risk_level VARCHAR(16)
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
                  s.name, s.question, s.interval_seconds, s.allowed_tools, s.max_risk_level
    )
    SELECT * FROM claimed;
END $$;

GRANT EXECUTE ON FUNCTION ipx_claim_due_agent_schedules(INTEGER) TO ipx_app;
