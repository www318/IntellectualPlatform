-- V119: A2A Organization Identity — 合作组织、OAuth 客户端、凭证引用与轮换记录。
--
-- 跨组织身份的四层（组织 / Agent / 用户委托上下文 / 单次任务）在本迁移里只落
-- 持久部分：组织、Agent 归属、OAuth 客户端与凭证引用。用户委托上下文与任务身份
-- 随 A2A Server / Task Runtime 一起落地，不在这里预留无消费者的列。
--
-- 两条硬约束：
--   * 凭证只存引用。secret_ref 必须是大写环境变量名（由 secrets.secret() 解析），
--     CHECK 约束让「顺手把真实 Client Secret 贴进来」在数据库层直接失败。
--   * 内部 JWT 与跨组织令牌不通用：入站令牌一律按组织的 issuer + JWKS 验签，
--     HS256 的内部令牌在这一层无法通过。

CREATE TABLE IF NOT EXISTS a2a_organizations (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    slug TEXT NOT NULL,
    kind VARCHAR(16) NOT NULL DEFAULT 'partner'
        CHECK (kind IN ('partner', 'external')),
    issuer TEXT NOT NULL,
    jwks_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    allowed_audiences JSONB NOT NULL DEFAULT '[]'::jsonb,
    status VARCHAR(16) NOT NULL DEFAULT 'active'
        CHECK (status IN ('active', 'suspended', 'revoked')),
    created_by UUID,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, id),
    UNIQUE (tenant_id, slug),
    UNIQUE (tenant_id, issuer)
);

-- Agent 归属组织：没有归属就没有「这个 Agent 属于谁」可校验。
-- 外键不设级联动作：复合外键的 SET NULL 会连带 tenant_id，而它是非空列。
-- 组织下仍有 Agent 时不允许删除组织，必须先解除归属。
ALTER TABLE a2a_agents
    ADD COLUMN IF NOT EXISTS organization_id UUID;
DO $$ BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint WHERE conname = 'fk_a2a_agents_organization'
  ) THEN
    ALTER TABLE a2a_agents
      ADD CONSTRAINT fk_a2a_agents_organization
      FOREIGN KEY (tenant_id, organization_id)
      REFERENCES a2a_organizations(tenant_id, id);
  END IF;
END $$;

-- Card 版本记录「实质性内容指纹」，用于判断远端是否改过技能、安全声明、
-- 协议版本或端点——只比较 URL 会漏掉能力与安全声明的变化。
ALTER TABLE a2a_agent_card_versions
    ADD COLUMN IF NOT EXISTS material_fingerprint CHAR(64) NOT NULL DEFAULT '';

CREATE TABLE IF NOT EXISTS a2a_oauth_clients (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    organization_id UUID NOT NULL,
    client_id TEXT NOT NULL,
    token_endpoint TEXT NOT NULL,
    scopes JSONB NOT NULL DEFAULT '[]'::jsonb,
    status VARCHAR(16) NOT NULL DEFAULT 'active'
        CHECK (status IN ('active', 'disabled')),
    created_by UUID,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, id),
    UNIQUE (tenant_id, client_id),
    FOREIGN KEY (tenant_id, organization_id)
        REFERENCES a2a_organizations(tenant_id, id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS a2a_credentials (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    organization_id UUID NOT NULL,
    oauth_client_id UUID NOT NULL,
    secret_ref TEXT NOT NULL CHECK (secret_ref ~ '^[A-Z][A-Z0-9_]*$'),
    secret_version INTEGER NOT NULL DEFAULT 1,
    status VARCHAR(16) NOT NULL DEFAULT 'active'
        CHECK (status IN ('active', 'rotating', 'revoked')),
    created_by UUID,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    revoked_at TIMESTAMPTZ,
    UNIQUE (tenant_id, id),
    FOREIGN KEY (tenant_id, organization_id)
        REFERENCES a2a_organizations(tenant_id, id) ON DELETE CASCADE,
    FOREIGN KEY (tenant_id, oauth_client_id)
        REFERENCES a2a_oauth_clients(tenant_id, id) ON DELETE CASCADE
);
-- 同一客户端同时只能有一份可用凭证，轮换期间新旧并存由应用层保证。
CREATE UNIQUE INDEX IF NOT EXISTS idx_a2a_credentials_active
    ON a2a_credentials(oauth_client_id) WHERE status = 'active';

CREATE TABLE IF NOT EXISTS a2a_credential_rotations (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    credential_id UUID NOT NULL,
    previous_credential_id UUID,
    reason TEXT NOT NULL DEFAULT '',
    rotated_by UUID,
    rotated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, id),
    FOREIGN KEY (tenant_id, credential_id)
        REFERENCES a2a_credentials(tenant_id, id) ON DELETE CASCADE
);

DO $$ DECLARE t TEXT; BEGIN
  FOREACH t IN ARRAY ARRAY[
    'a2a_organizations', 'a2a_oauth_clients', 'a2a_credentials', 'a2a_credential_rotations'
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
