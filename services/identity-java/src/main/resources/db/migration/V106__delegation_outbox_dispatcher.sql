-- Delegation outbox dispatcher: claim delegation events for Temporal starts.
--
-- The outbox_events table already provides the write-only transactional outbox
-- (V004) and the lease/backoff/dead-letter delivery columns (V023). This
-- migration adds a claim function that only picks up delegation events, so the
-- document relay and the delegation dispatcher never steal each other's rows.

-- Claim function filtered to agent_delegation aggregate_type.
CREATE OR REPLACE FUNCTION ipx_delegation_outbox_claim(batch_size INTEGER, lease_seconds INTEGER DEFAULT 60)
RETURNS TABLE(
    event_id UUID, tenant_id UUID, aggregate_type TEXT, aggregate_id UUID,
    event_type TEXT, payload JSONB, occurred_at TIMESTAMPTZ, attempts INTEGER
)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
BEGIN
    RETURN QUERY
    UPDATE outbox_events o
       SET next_attempt_at = now() + make_interval(secs => lease_seconds)
     WHERE o.id IN (
         SELECT c.id
           FROM outbox_events c
          WHERE c.published_at IS NULL
            AND c.dead_lettered_at IS NULL
            AND c.aggregate_type = 'agent_delegation'
            AND (c.next_attempt_at IS NULL OR c.next_attempt_at <= now())
          ORDER BY c.occurred_at
          LIMIT batch_size
          FOR UPDATE SKIP LOCKED
     )
    RETURNING o.id, o.tenant_id, o.aggregate_type::text, o.aggregate_id,
              o.event_type::text, o.payload, o.occurred_at, o.publish_attempts;
END $$;

GRANT EXECUTE ON FUNCTION ipx_delegation_outbox_claim(INTEGER, INTEGER) TO ipx_app;

-- Partial index for delegation event claims.
CREATE INDEX IF NOT EXISTS idx_outbox_delegation_pending
    ON outbox_events(occurred_at)
    WHERE published_at IS NULL AND dead_lettered_at IS NULL AND aggregate_type = 'agent_delegation';
