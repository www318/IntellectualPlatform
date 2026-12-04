-- V120: A2A Trust Center — 组织信任、Agent 信任、Skill 授权与数据共享策略。
--
-- 信任是三级而不是一级：信任组织不等于信任它的每个 Agent，信任某个 Agent 也
-- 不等于允许它执行所有 Skill。因此一条策略只覆盖「一个组织 + 至多一个 Agent」，
-- Agent 级策略优先于组织级策略，两者都不存在即拒绝。
--
-- 默认拒绝：策略创建后处于 pending，必须显式批准才生效；撤销立即生效。
-- 批准时记录当时的 Card 实质性指纹，远端改过能力或安全声明后策略回到 pending，
-- 重新审核之前不产生任何授权。

CREATE TABLE IF NOT EXISTS a2a_trust_policies (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    organization_id UUID NOT NULL,
    agent_id UUID,
    status VARCHAR(16) NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'active', 'suspended', 'revoked')),
    allowed_skills JSONB NOT NULL DEFAULT '[]'::jsonb,
    data_sharing JSONB NOT NULL DEFAULT '{"public": true, "internal": false, "restricted": false}'::jsonb,
    limits JSONB NOT NULL DEFAULT '{}'::jsonb,
    allow_files BOOLEAN NOT NULL DEFAULT FALSE,
    allow_async BOOLEAN NOT NULL DEFAULT TRUE,
    allow_push BOOLEAN NOT NULL DEFAULT FALSE,
    card_fingerprint CHAR(64) NOT NULL DEFAULT '',
    review_reason TEXT NOT NULL DEFAULT '',
    created_by UUID,
    approved_by UUID,
    approved_at TIMESTAMPTZ,
    revoked_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, id),
    FOREIGN KEY (tenant_id, organization_id)
        REFERENCES a2a_organizations(tenant_id, id) ON DELETE CASCADE,
    FOREIGN KEY (tenant_id, agent_id)
        REFERENCES a2a_agents(tenant_id, id) ON DELETE CASCADE
);

-- agent_id 可空，NULL 不能参与普通唯一约束，用两个部分唯一索引表达
-- 「一个组织一条组织级策略」「一个组织的每个 Agent 一条 Agent 级策略」。
CREATE UNIQUE INDEX IF NOT EXISTS idx_a2a_trust_org_level
    ON a2a_trust_policies(tenant_id, organization_id) WHERE agent_id IS NULL;
CREATE UNIQUE INDEX IF NOT EXISTS idx_a2a_trust_agent_level
    ON a2a_trust_policies(tenant_id, organization_id, agent_id) WHERE agent_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_a2a_trust_agent_review
    ON a2a_trust_policies(tenant_id, agent_id, status);

DO $$ BEGIN
  EXECUTE 'ALTER TABLE a2a_trust_policies ENABLE ROW LEVEL SECURITY';
  EXECUTE 'ALTER TABLE a2a_trust_policies FORCE ROW LEVEL SECURITY';
  EXECUTE 'DROP POLICY IF EXISTS tenant_isolation ON a2a_trust_policies';
  EXECUTE
    'CREATE POLICY tenant_isolation ON a2a_trust_policies USING '
    '(tenant_id = nullif(current_setting(''app.tenant_id'', true), '''')::uuid) '
    'WITH CHECK (tenant_id = nullif(current_setting(''app.tenant_id'', true), '''')::uuid)';
  EXECUTE 'GRANT SELECT, INSERT, UPDATE, DELETE ON a2a_trust_policies TO ipx_app';
END $$;
