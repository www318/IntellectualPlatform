-- PLG-04：插件配置版本。
--
-- 配置是 Schema 驱动的（manifest.config_schema 校验），带版本、可回滚。
-- values_json 只存已校验的原值；凭证一律是 {"$secret":"<NAME>"} 引用，
-- 真实值由 <NAME>_FILE 文件注入（services/api/secrets.py），绝不明文落库。
-- plugins.active_config_version_id 指向当前激活版本。

CREATE TABLE IF NOT EXISTS plugin_config_versions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    plugin_id UUID NOT NULL REFERENCES plugins(id) ON DELETE CASCADE,
    config_version INT NOT NULL,
    schema_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    values_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_by UUID,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    activated_at TIMESTAMPTZ,
    UNIQUE(tenant_id, plugin_id, config_version)
);

ALTER TABLE plugins
    ADD COLUMN IF NOT EXISTS active_config_version_id UUID
        REFERENCES plugin_config_versions(id) ON DELETE SET NULL;

CREATE INDEX IF NOT EXISTS idx_plugin_config_versions_plugin
    ON plugin_config_versions(tenant_id, plugin_id, config_version DESC);

ALTER TABLE plugin_config_versions ENABLE ROW LEVEL SECURITY;
ALTER TABLE plugin_config_versions FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_isolation ON plugin_config_versions;
CREATE POLICY tenant_isolation ON plugin_config_versions
    USING (tenant_id = nullif(current_setting('app.tenant_id',true),'')::uuid)
    WITH CHECK (tenant_id = nullif(current_setting('app.tenant_id',true),'')::uuid);

GRANT SELECT, INSERT, UPDATE, DELETE ON plugin_config_versions TO ipx_app;
