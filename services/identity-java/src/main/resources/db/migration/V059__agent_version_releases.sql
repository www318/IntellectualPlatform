-- V059：Agent 版本发布与推广。
--
-- ``agent_versions`` 是不可变配置快照；本表记录「哪个版本被发布到了哪个环境」。
-- 每个 (agent, environment) 同时只有一个活跃发布：发布新版本时旧发布被标记为
-- superseded，回滚即把某个历史版本重新提升为活跃发布。

CREATE TABLE IF NOT EXISTS agent_version_releases (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    agent_id UUID NOT NULL,
    agent_version_id UUID NOT NULL,
    environment VARCHAR(24) NOT NULL DEFAULT 'production'
        CHECK (environment IN ('dev', 'staging', 'production')),
    release_status VARCHAR(24) NOT NULL DEFAULT 'promoted'
        CHECK (release_status IN ('pending', 'promoted', 'rolled_back', 'superseded')),
    released_by UUID,
    released_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE(tenant_id, id),
    UNIQUE(tenant_id, agent_id, environment),
    FOREIGN KEY(tenant_id, agent_id) REFERENCES agent_definitions(tenant_id, id) ON DELETE CASCADE,
    FOREIGN KEY(tenant_id, agent_version_id) REFERENCES agent_versions(tenant_id, id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_agent_version_releases_version
    ON agent_version_releases(tenant_id, agent_version_id);

-- ---------------------------------------------------------------------------
-- RLS：启用行级安全，授予 ipx_app。
-- ---------------------------------------------------------------------------
DO $$ DECLARE t TEXT; BEGIN
  FOREACH t IN ARRAY ARRAY['agent_version_releases'] LOOP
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
