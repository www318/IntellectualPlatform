-- 一次性配对码：已登录的桌面端签发，手机扫码后兑换为正常的 token 会话。
-- 只存哈希与租户/用户归属，兑换成功即消费；过期与已消费的码都不再可用。
CREATE TABLE pairing_grants (
 id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
 tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
 user_id UUID NOT NULL,
 code_hash CHAR(64) NOT NULL UNIQUE,
 expires_at TIMESTAMPTZ NOT NULL,
 consumed_at TIMESTAMPTZ,
 created_ip INET,
 consumed_ip INET,
 created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
 FOREIGN KEY(tenant_id,user_id) REFERENCES users(tenant_id,id) ON DELETE CASCADE
);
CREATE INDEX idx_pairing_grants_user ON pairing_grants(tenant_id,user_id,created_at DESC);
ALTER TABLE pairing_grants ENABLE ROW LEVEL SECURITY;
ALTER TABLE pairing_grants FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON pairing_grants
 USING (tenant_id=nullif(current_setting('app.tenant_id',true),'')::uuid)
 WITH CHECK (tenant_id=nullif(current_setting('app.tenant_id',true),'')::uuid);
