-- V154: per-run external model call authorizations.
--
-- A run must not be able to make an unbounded number of paid model requests.
-- Before the run starts we record what it may spend (allowed purposes, request
-- cap, expiry, fallback policy). Every outbound attempt must atomically claim
-- one request against that authorization in its own short transaction, so two
-- concurrent tasks cannot both spend the same last request. Retries, fallbacks
-- and background memory extraction all claim against the same authorization.
CREATE TABLE IF NOT EXISTS model_call_authorizations (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL,
    user_id UUID,
    run_id UUID NOT NULL,
    conversation_id UUID,
    allowed_purposes TEXT NOT NULL DEFAULT 'answer,planner,memory,tool',
    max_requests INTEGER NOT NULL CHECK (max_requests BETWEEN 1 AND 100),
    used_requests INTEGER NOT NULL DEFAULT 0 CHECK (used_requests >= 0 AND used_requests <= max_requests),
    allow_fallback BOOLEAN NOT NULL DEFAULT FALSE,
    expires_at TIMESTAMPTZ NOT NULL,
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'exhausted', 'expired', 'revoked')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_model_call_authorizations_run
    ON model_call_authorizations(tenant_id, run_id, created_at DESC);

CREATE TABLE IF NOT EXISTS model_call_requests (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL,
    authorization_id UUID NOT NULL REFERENCES model_call_authorizations(id) ON DELETE CASCADE,
    request_key TEXT NOT NULL,
    purpose TEXT NOT NULL DEFAULT 'answer',
    model TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'authorized'
        CHECK (status IN ('authorized', 'completed', 'failed', 'unknown', 'denied')),
    reason TEXT NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at TIMESTAMPTZ,
    UNIQUE (authorization_id, request_key)
);

CREATE INDEX IF NOT EXISTS idx_model_call_requests_authorization
    ON model_call_requests(authorization_id, created_at DESC);

-- Optional grouping on the existing billing rows. Older rows stay NULL.
ALTER TABLE model_usage ADD COLUMN IF NOT EXISTS authorization_id UUID;
CREATE INDEX IF NOT EXISTS idx_model_usage_authorization
    ON model_usage(authorization_id) WHERE authorization_id IS NOT NULL;

DO $$ DECLARE t TEXT; BEGIN
  FOREACH t IN ARRAY ARRAY['model_call_authorizations', 'model_call_requests'] LOOP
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
