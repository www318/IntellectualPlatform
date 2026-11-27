CREATE TABLE refresh_sessions (
 id UUID PRIMARY KEY DEFAULT gen_random_uuid(), tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
 user_id UUID NOT NULL, token_hash CHAR(64) NOT NULL UNIQUE, family_id UUID NOT NULL,
 expires_at TIMESTAMPTZ NOT NULL, consumed_at TIMESTAMPTZ, revoked_at TIMESTAMPTZ,
 created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
 FOREIGN KEY(tenant_id,user_id) REFERENCES users(tenant_id,id) ON DELETE CASCADE
);
CREATE INDEX idx_refresh_family ON refresh_sessions(family_id);
CREATE INDEX idx_refresh_user ON refresh_sessions(tenant_id,user_id);
CREATE TABLE login_attempts (
 id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY, tenant_slug VARCHAR(120) NOT NULL,
 email VARCHAR(254) NOT NULL, succeeded BOOLEAN NOT NULL, source_ip INET,
 attempted_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX idx_login_attempts_lookup ON login_attempts(tenant_slug,email,attempted_at DESC);
ALTER TABLE refresh_sessions ENABLE ROW LEVEL SECURITY;
ALTER TABLE refresh_sessions FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON refresh_sessions
 USING (tenant_id=nullif(current_setting('app.tenant_id',true),'')::uuid)
 WITH CHECK (tenant_id=nullif(current_setting('app.tenant_id',true),'')::uuid);
