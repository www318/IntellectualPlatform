-- Transactional outbox delivery.
--
-- Writers (Java identity, Python workers) only ever INSERT into an outbox table
-- inside their business transaction. A separate relay process owns delivery:
-- it leases a batch, publishes to RabbitMQ with publisher confirms, and only
-- then marks the row published. A crash between publish and mark yields a
-- duplicate, which every consumer tolerates through its idempotency key.
--
-- Leasing (next_attempt_at) rather than a long-lived FOR UPDATE lock is what
-- makes several relay replicas safe: two replicas never claim the same row.

ALTER TABLE outbox_events
    ADD COLUMN IF NOT EXISTS publish_attempts INTEGER NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS last_error TEXT NOT NULL DEFAULT '',
    ADD COLUMN IF NOT EXISTS next_attempt_at TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS dead_lettered_at TIMESTAMPTZ;

ALTER TABLE feishu_outbox_events
    ADD COLUMN IF NOT EXISTS publish_attempts INTEGER NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS last_error TEXT NOT NULL DEFAULT '',
    ADD COLUMN IF NOT EXISTS next_attempt_at TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS dead_lettered_at TIMESTAMPTZ;

DROP INDEX IF EXISTS idx_outbox_pending;
CREATE INDEX IF NOT EXISTS idx_outbox_pending
    ON outbox_events(next_attempt_at) WHERE published_at IS NULL AND dead_lettered_at IS NULL;
CREATE INDEX IF NOT EXISTS idx_feishu_outbox_pending
    ON feishu_outbox_events(next_attempt_at) WHERE published_at IS NULL AND dead_lettered_at IS NULL;

GRANT SELECT, UPDATE ON outbox_events TO ipx_app;
GRANT SELECT, UPDATE ON feishu_outbox_events TO ipx_app;

-- The relay runs without a tenant context and must see every tenant. Instead of
-- weakening row level security, the claim/ack pair is exposed as SECURITY
-- DEFINER functions that only ever touch the outbox tables.
CREATE OR REPLACE FUNCTION ipx_outbox_claim(batch_size INTEGER, lease_seconds INTEGER DEFAULT 60)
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
            AND (c.next_attempt_at IS NULL OR c.next_attempt_at <= now())
          ORDER BY c.occurred_at
          LIMIT batch_size
          FOR UPDATE SKIP LOCKED
     )
    RETURNING o.id, o.tenant_id, o.aggregate_type::text, o.aggregate_id,
              o.event_type::text, o.payload, o.occurred_at, o.publish_attempts;
END $$;

CREATE OR REPLACE FUNCTION ipx_outbox_mark_published(event_id UUID)
RETURNS void LANGUAGE sql SECURITY DEFINER SET search_path = public AS $$
    UPDATE outbox_events
       SET published_at = now(), last_error = '', next_attempt_at = NULL
     WHERE id = event_id AND published_at IS NULL;
$$;

CREATE OR REPLACE FUNCTION ipx_outbox_mark_failed(event_id UUID, error TEXT, retry_after_seconds INTEGER)
RETURNS void LANGUAGE sql SECURITY DEFINER SET search_path = public AS $$
    UPDATE outbox_events
       SET publish_attempts = publish_attempts + 1,
           last_error = left(coalesce(error, ''), 1000),
           next_attempt_at = CASE
               WHEN retry_after_seconds IS NULL THEN NULL
               ELSE now() + make_interval(secs => retry_after_seconds)
           END,
           dead_lettered_at = CASE
               WHEN retry_after_seconds IS NULL THEN now()
               ELSE dead_lettered_at
           END
     WHERE id = event_id AND published_at IS NULL;
$$;

CREATE OR REPLACE FUNCTION ipx_feishu_outbox_claim(batch_size INTEGER, lease_seconds INTEGER DEFAULT 60)
RETURNS TABLE(
    event_id UUID, tenant_id UUID, topic TEXT, inbox_event_id TEXT,
    payload JSONB, occurred_at TIMESTAMPTZ, attempts INTEGER
)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
BEGIN
    RETURN QUERY
    UPDATE feishu_outbox_events o
       SET next_attempt_at = now() + make_interval(secs => lease_seconds)
     WHERE o.id IN (
         SELECT c.id
           FROM feishu_outbox_events c
          WHERE c.published_at IS NULL
            AND c.dead_lettered_at IS NULL
            AND (c.next_attempt_at IS NULL OR c.next_attempt_at <= now())
          ORDER BY c.created_at
          LIMIT batch_size
          FOR UPDATE SKIP LOCKED
     )
    RETURNING o.id, o.tenant_id, o.topic::text, o.inbox_event_id::text,
              o.payload, o.created_at, o.publish_attempts;
END $$;

CREATE OR REPLACE FUNCTION ipx_feishu_outbox_mark_published(event_id UUID)
RETURNS void LANGUAGE sql SECURITY DEFINER SET search_path = public AS $$
    UPDATE feishu_outbox_events
       SET published_at = now(), last_error = '', next_attempt_at = NULL
     WHERE id = event_id AND published_at IS NULL;
$$;

CREATE OR REPLACE FUNCTION ipx_feishu_outbox_mark_failed(event_id UUID, error TEXT, retry_after_seconds INTEGER)
RETURNS void LANGUAGE sql SECURITY DEFINER SET search_path = public AS $$
    UPDATE feishu_outbox_events
       SET publish_attempts = publish_attempts + 1,
           last_error = left(coalesce(error, ''), 1000),
           next_attempt_at = CASE
               WHEN retry_after_seconds IS NULL THEN NULL
               ELSE now() + make_interval(secs => retry_after_seconds)
           END,
           dead_lettered_at = CASE
               WHEN retry_after_seconds IS NULL THEN now()
               ELSE dead_lettered_at
           END
     WHERE id = event_id AND published_at IS NULL;
$$;

GRANT EXECUTE ON FUNCTION ipx_outbox_claim(INTEGER, INTEGER) TO ipx_app;
GRANT EXECUTE ON FUNCTION ipx_outbox_mark_published(UUID) TO ipx_app;
GRANT EXECUTE ON FUNCTION ipx_outbox_mark_failed(UUID, TEXT, INTEGER) TO ipx_app;
GRANT EXECUTE ON FUNCTION ipx_feishu_outbox_claim(INTEGER, INTEGER) TO ipx_app;
GRANT EXECUTE ON FUNCTION ipx_feishu_outbox_mark_published(UUID) TO ipx_app;
GRANT EXECUTE ON FUNCTION ipx_feishu_outbox_mark_failed(UUID, TEXT, INTEGER) TO ipx_app;
