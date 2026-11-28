-- OAuth 第三方连接（Nango 式连接记录的 IPX 原生实现）。
--
-- The token is stored only as Fernet ciphertext derived from IPX_SECRET_KEY.
-- Client credentials are referenced through environment variable names, so a
-- database dump never contains a usable secret.

CREATE TABLE IF NOT EXISTS oauth_connections (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    provider VARCHAR(40) NOT NULL,
    name VARCHAR(120) NOT NULL,
    client_id_env VARCHAR(160) NOT NULL,
    client_secret_env VARCHAR(160) NOT NULL,
    scopes TEXT NOT NULL DEFAULT '',
    token_ciphertext TEXT NOT NULL DEFAULT '',
    status VARCHAR(24) NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'connected', 'error', 'revoked')),
    expires_at TIMESTAMPTZ,
    pending_verifier VARCHAR(128) NOT NULL DEFAULT '',
    pending_redirect_uri TEXT NOT NULL DEFAULT '',
    last_error TEXT NOT NULL DEFAULT '',
    created_by UUID NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE(tenant_id, provider, name),
    UNIQUE(tenant_id, id),
    FOREIGN KEY(tenant_id, created_by) REFERENCES users(tenant_id, id)
);
CREATE INDEX IF NOT EXISTS idx_oauth_connections_tenant ON oauth_connections(tenant_id, status);

ALTER TABLE oauth_connections ENABLE ROW LEVEL SECURITY;
ALTER TABLE oauth_connections FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_isolation ON oauth_connections;
CREATE POLICY tenant_isolation ON oauth_connections
    USING (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid);

GRANT SELECT, INSERT, UPDATE, DELETE ON oauth_connections TO ipx_app;
