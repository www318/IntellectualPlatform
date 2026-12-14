-- V155: immutable per-run programming delivery attempts.
--
-- A run can have several delivery attempts. A failed verification attempt keeps
-- its evidence; the next attempt points at it through parent_attempt_id and
-- gets a new attempt_no. The bundle records the pre-agreed plan, the build
-- version/digest, changed files, checks with expected/actual values, remaining
-- problems and evidence locations without rewriting the run's own tables.
CREATE TABLE IF NOT EXISTS run_delivery_attempts (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL,
    run_id UUID NOT NULL REFERENCES execution_runs(id) ON DELETE CASCADE,
    attempt_no INTEGER NOT NULL CHECK (attempt_no BETWEEN 1 AND 1000),
    parent_attempt_id UUID REFERENCES run_delivery_attempts(id) ON DELETE SET NULL,
    status TEXT NOT NULL CHECK (status IN ('passed', 'failed')),
    goal TEXT NOT NULL,
    summary TEXT NOT NULL DEFAULT '',
    plan_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    build_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    changes_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    checks_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    unresolved_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    evidence_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    digest TEXT NOT NULL,
    created_by UUID,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, run_id, attempt_no)
);

CREATE INDEX IF NOT EXISTS idx_run_delivery_attempts_run
    ON run_delivery_attempts(tenant_id, run_id, attempt_no);
CREATE INDEX IF NOT EXISTS idx_run_delivery_attempts_parent
    ON run_delivery_attempts(parent_attempt_id)
    WHERE parent_attempt_id IS NOT NULL;

DO $$ BEGIN
  ALTER TABLE run_delivery_attempts ENABLE ROW LEVEL SECURITY;
  ALTER TABLE run_delivery_attempts FORCE ROW LEVEL SECURITY;
  DROP POLICY IF EXISTS tenant_isolation ON run_delivery_attempts;
  CREATE POLICY tenant_isolation ON run_delivery_attempts USING
    (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid);
  GRANT SELECT, INSERT, UPDATE, DELETE ON run_delivery_attempts TO ipx_app;
END $$;
