-- A chat-triggered high-risk tool pauses the Agent run and records an approval.
-- The requester was already told to wait, so the platform has to remember which
-- Feishu message to answer once the approval is decided.
CREATE TABLE IF NOT EXISTS feishu_approval_origins (
    approval_id UUID PRIMARY KEY REFERENCES tool_approvals(id) ON DELETE CASCADE,
    tenant_id UUID NOT NULL REFERENCES tenants(id),
    chat_id VARCHAR(160) NOT NULL DEFAULT '',
    message_id VARCHAR(200) NOT NULL,
    requester_open_id VARCHAR(160) NOT NULL DEFAULT '',
    notified_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

ALTER TABLE feishu_approval_origins ENABLE ROW LEVEL SECURITY;
ALTER TABLE feishu_approval_origins FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_isolation ON feishu_approval_origins;
CREATE POLICY tenant_isolation ON feishu_approval_origins
    USING (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid);

GRANT SELECT, INSERT, UPDATE ON feishu_approval_origins TO ipx_app;
CREATE INDEX IF NOT EXISTS idx_feishu_approval_origins_pending
    ON feishu_approval_origins(created_at) WHERE notified_at IS NULL;

-- The worker polls without a tenant context, so the cross-tenant read and the
-- "already answered" write are exposed as narrow SECURITY DEFINER functions
-- instead of weakening row level security.
CREATE OR REPLACE FUNCTION ipx_feishu_pending_approval_results()
RETURNS TABLE(
    approval_id UUID, tenant_id UUID, message_id VARCHAR(200),
    decision TEXT, result_json JSONB, error TEXT
)
LANGUAGE sql SECURITY DEFINER SET search_path = public AS $$
    SELECT o.approval_id, o.tenant_id, o.message_id, a.status::text, e.result_json, e.error
    FROM feishu_approval_origins o
    JOIN tool_approvals a ON a.id = o.approval_id AND a.tenant_id = o.tenant_id
    LEFT JOIN tool_executions e ON e.id = a.execution_id AND e.tenant_id = a.tenant_id
    WHERE o.notified_at IS NULL AND a.status <> 'pending'
    ORDER BY o.created_at
    LIMIT 20
$$;

GRANT EXECUTE ON FUNCTION ipx_feishu_pending_approval_results() TO ipx_app;

-- Align the PostgreSQL nullability with the SQLite DDL the Python code was
-- written against: a document row is created before the object key exists
-- (presign flow) and the worker may insert delivery metadata without a chat id.
ALTER TABLE documents ALTER COLUMN object_key DROP NOT NULL;
ALTER TABLE documents ALTER COLUMN content DROP NOT NULL;
