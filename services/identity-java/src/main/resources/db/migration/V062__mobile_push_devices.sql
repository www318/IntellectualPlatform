-- 手机推送设备与投递去重。运行时角色只通过 RLS 访问租户数据。
CREATE TABLE mobile_push_devices (
 id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
 tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
 user_id UUID NOT NULL,
 platform TEXT NOT NULL CHECK (platform IN ('ios','android')),
 provider TEXT NOT NULL DEFAULT 'expo' CHECK (provider IN ('expo','apns','fcm')),
 token TEXT NOT NULL,
 created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
 updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
 revoked_at TIMESTAMPTZ,
 FOREIGN KEY(tenant_id,user_id) REFERENCES users(tenant_id,id) ON DELETE CASCADE,
 UNIQUE(tenant_id,user_id,platform,token)
);
CREATE INDEX idx_mobile_push_devices_user
 ON mobile_push_devices(tenant_id,user_id) WHERE revoked_at IS NULL;
ALTER TABLE mobile_push_devices ENABLE ROW LEVEL SECURITY;
ALTER TABLE mobile_push_devices FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON mobile_push_devices
 USING (tenant_id=nullif(current_setting('app.tenant_id',true),'')::uuid)
 WITH CHECK (tenant_id=nullif(current_setting('app.tenant_id',true),'')::uuid);
GRANT SELECT, INSERT, UPDATE, DELETE ON mobile_push_devices TO ipx_app;

CREATE TABLE mobile_push_deliveries (
 id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
 tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
 user_id UUID NOT NULL,
 kind TEXT NOT NULL CHECK (kind IN ('approval','run_failed')),
 subject_id UUID NOT NULL,
 created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
 UNIQUE(tenant_id,user_id,kind,subject_id)
);
ALTER TABLE mobile_push_deliveries ENABLE ROW LEVEL SECURITY;
ALTER TABLE mobile_push_deliveries FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON mobile_push_deliveries
 USING (tenant_id=nullif(current_setting('app.tenant_id',true),'')::uuid)
 WITH CHECK (tenant_id=nullif(current_setting('app.tenant_id',true),'')::uuid);
GRANT SELECT, INSERT, UPDATE, DELETE ON mobile_push_deliveries TO ipx_app;
