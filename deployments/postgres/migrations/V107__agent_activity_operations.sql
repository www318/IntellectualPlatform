-- Activity-level idempotency for Temporal activity retries.
--
-- ``agent_tool_executions`` (V015) guards tool calls within a run. This table
-- guards *activity* calls: when Temporal retries an activity after a worker
-- crash, the activity must not repeat side effects it already committed.
--
-- The ``operation_key`` is deterministic (derived from the logical identity of
-- the work), and ``request_hash`` catches the dangerous case of the same key
-- being reused with *different* parameters — a bug, not a retry.

CREATE TABLE agent_activity_operations (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id),
    operation_key VARCHAR(300) NOT NULL,
    request_hash CHAR(64) NOT NULL,
    status VARCHAR(20) NOT NULL DEFAULT 'PENDING'
        CHECK (status IN ('PENDING','IN_PROGRESS','SUCCEEDED','FAILED','UNKNOWN')),
    result_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    error TEXT NOT NULL DEFAULT '',
    attempt_count INTEGER NOT NULL DEFAULT 0,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE(tenant_id, operation_key)
);

CREATE INDEX idx_activity_operations_status
    ON agent_activity_operations(tenant_id, status, updated_at)
    WHERE status IN ('PENDING','IN_PROGRESS','UNKNOWN');

DO $$
BEGIN
    EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', 'agent_activity_operations');
    EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', 'agent_activity_operations');
    EXECUTE format(
        'CREATE POLICY tenant_isolation ON %I '
        'USING (tenant_id = nullif(current_setting(''app.tenant_id'',true),'''')::uuid) '
        'WITH CHECK (tenant_id = nullif(current_setting(''app.tenant_id'',true),'''')::uuid)',
        'agent_activity_operations'
    );
END $$;

GRANT SELECT, INSERT, UPDATE ON agent_activity_operations TO ipx_app;
