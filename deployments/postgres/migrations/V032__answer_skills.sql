-- IPX Answer Skills: tenant-managed prompt fragments.
--
-- A skill is a tenant-scoped instruction block. The lexical selector in
-- services/agent_runtime/skills.py matches a question against name+description
-- and injects the matching content into the answer prompt. Rows replace the
-- former process-wide SKILL.md directory, so every replica reads the same
-- source of truth and each tenant owns its own skill set.

CREATE TABLE IF NOT EXISTS skill_definitions (
    id UUID PRIMARY KEY,
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    name VARCHAR(120) NOT NULL,
    description VARCHAR(500) NOT NULL DEFAULT '',
    content TEXT NOT NULL,
    enabled BOOLEAN NOT NULL DEFAULT TRUE,
    version INTEGER NOT NULL DEFAULT 1,
    created_by UUID,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE(tenant_id, name),
    UNIQUE(tenant_id, id),
    FOREIGN KEY(tenant_id, created_by) REFERENCES users(tenant_id, id) ON DELETE SET NULL
);
CREATE INDEX IF NOT EXISTS idx_skill_definitions_tenant
    ON skill_definitions(tenant_id, enabled);

ALTER TABLE skill_definitions ENABLE ROW LEVEL SECURITY;
ALTER TABLE skill_definitions FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_isolation ON skill_definitions;
CREATE POLICY tenant_isolation ON skill_definitions
    USING (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid);

GRANT SELECT, INSERT, UPDATE, DELETE ON skill_definitions TO ipx_app;
