-- V118: A2A Agent Registry — 外部 Agent 的登记、Agent Card 版本与健康状态。
--
-- 范围只覆盖「发现与登记」：跨组织身份、连接凭证、信任策略、任务委派与
-- Artifact 由后续迁移落地，本迁移不预留没有消费者的列。
--
-- 两条不可让步的规则：
--   * 自动发现不等于自动信任。任何来源登记的 Agent 初始 status='discovered'，
--     只有 Trust Center 能把它提升为 'active'，登记本身不产生任何授权。
--   * 远端 Agent Card 的原文与哈希都留档。端点或能力被远端悄悄改写时，
--     新版本会与旧版本并存，变化可被检出而不是被覆盖。

CREATE TABLE IF NOT EXISTS a2a_agents (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    agent_name TEXT NOT NULL,
    agent_description TEXT NOT NULL DEFAULT '',
    agent_version TEXT NOT NULL DEFAULT '',
    agent_type VARCHAR(16) NOT NULL DEFAULT 'external'
        CHECK (agent_type IN ('internal', 'external')),
    registration_source VARCHAR(16) NOT NULL
        CHECK (registration_source IN ('manual', 'admin', 'partner', 'registry', 'discovery')),
    status VARCHAR(16) NOT NULL DEFAULT 'discovered'
        CHECK (status IN ('discovered', 'active', 'disabled')),
    created_by UUID,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, id)
);
CREATE INDEX IF NOT EXISTS idx_a2a_agents_tenant_status
    ON a2a_agents(tenant_id, status, created_at DESC);

CREATE TABLE IF NOT EXISTS a2a_agent_interfaces (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    agent_id UUID NOT NULL,
    endpoint_url TEXT NOT NULL,
    protocol_binding VARCHAR(32) NOT NULL,
    protocol_version VARCHAR(16) NOT NULL,
    transport_config JSONB NOT NULL DEFAULT '{}'::jsonb,
    priority INTEGER NOT NULL DEFAULT 0,
    status VARCHAR(16) NOT NULL DEFAULT 'active'
        CHECK (status IN ('active', 'disabled')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, id),
    UNIQUE (agent_id, endpoint_url, protocol_binding),
    FOREIGN KEY (tenant_id, agent_id) REFERENCES a2a_agents(tenant_id, id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_a2a_agent_interfaces_endpoint
    ON a2a_agent_interfaces(tenant_id, endpoint_url);

CREATE TABLE IF NOT EXISTS a2a_agent_skills (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    agent_id UUID NOT NULL,
    skill_id TEXT NOT NULL,
    name TEXT NOT NULL DEFAULT '',
    description TEXT NOT NULL DEFAULT '',
    tags JSONB NOT NULL DEFAULT '[]'::jsonb,
    input_modes JSONB NOT NULL DEFAULT '[]'::jsonb,
    output_modes JSONB NOT NULL DEFAULT '[]'::jsonb,
    UNIQUE (tenant_id, id),
    UNIQUE (agent_id, skill_id),
    FOREIGN KEY (tenant_id, agent_id) REFERENCES a2a_agents(tenant_id, id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_a2a_agent_skills_lookup
    ON a2a_agent_skills(tenant_id, skill_id);

CREATE TABLE IF NOT EXISTS a2a_agent_card_versions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    agent_id UUID NOT NULL,
    card_json JSONB NOT NULL,
    card_hash CHAR(64) NOT NULL,
    version TEXT NOT NULL DEFAULT '',
    source_url TEXT NOT NULL DEFAULT '',
    fetched_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at TIMESTAMPTZ,
    UNIQUE (tenant_id, id),
    UNIQUE (agent_id, card_hash),
    FOREIGN KEY (tenant_id, agent_id) REFERENCES a2a_agents(tenant_id, id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_a2a_agent_card_versions_latest
    ON a2a_agent_card_versions(agent_id, fetched_at DESC);

CREATE TABLE IF NOT EXISTS a2a_agent_health (
    agent_id UUID PRIMARY KEY,
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    health_status VARCHAR(16) NOT NULL DEFAULT 'unknown'
        CHECK (health_status IN ('unknown', 'healthy', 'unhealthy')),
    last_checked_at TIMESTAMPTZ,
    latency_ms INTEGER,
    last_error TEXT NOT NULL DEFAULT '',
    FOREIGN KEY (tenant_id, agent_id) REFERENCES a2a_agents(tenant_id, id) ON DELETE CASCADE
);

DO $$ DECLARE t TEXT; BEGIN
  FOREACH t IN ARRAY ARRAY[
    'a2a_agents', 'a2a_agent_interfaces', 'a2a_agent_skills',
    'a2a_agent_card_versions', 'a2a_agent_health'
  ] LOOP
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
