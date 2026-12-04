-- PLG-02：插件注册表版本化。
--
-- plugins（V052）保持为租户级「实例锚点」：一个 key 在一个租户下一行。
-- plugin_versions 记录不可变的清单快照 + 制品摘要 + 来源 + 签名状态，
-- 安装（PLG-03）、生命周期（PLG-05）、运行时（PLG-06）都以 version 行为准。
-- state/runtime_kind 是实例级三态（安装/授权/运行）的前两维，第三维
-- （runtime_status）由 plugin_runtime_instances（V127）承载。

ALTER TABLE plugins
    ADD COLUMN IF NOT EXISTS state VARCHAR(32) NOT NULL DEFAULT 'registered',
    ADD COLUMN IF NOT EXISTS runtime_kind VARCHAR(16) NOT NULL DEFAULT 'none';

CREATE TABLE IF NOT EXISTS plugin_versions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    plugin_id UUID NOT NULL REFERENCES plugins(id) ON DELETE CASCADE,
    version VARCHAR(64) NOT NULL,
    manifest_json JSONB NOT NULL,
    digest CHAR(64) NOT NULL,
    source VARCHAR(32) NOT NULL DEFAULT 'upload',
    artifact_ref TEXT NOT NULL DEFAULT '',
    signature_json JSONB,
    status VARCHAR(32) NOT NULL DEFAULT 'validated',
    created_by UUID,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE(tenant_id, plugin_id, version)
);

CREATE INDEX IF NOT EXISTS idx_plugin_versions_plugin
    ON plugin_versions(tenant_id, plugin_id, status);

ALTER TABLE plugin_versions ENABLE ROW LEVEL SECURITY;
ALTER TABLE plugin_versions FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_isolation ON plugin_versions;
CREATE POLICY tenant_isolation ON plugin_versions
    USING (tenant_id = nullif(current_setting('app.tenant_id',true),'')::uuid)
    WITH CHECK (tenant_id = nullif(current_setting('app.tenant_id',true),'')::uuid);

GRANT SELECT, INSERT, UPDATE, DELETE ON plugin_versions TO ipx_app;
