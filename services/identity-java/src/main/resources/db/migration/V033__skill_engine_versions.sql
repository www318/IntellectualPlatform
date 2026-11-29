-- IPX Skill Engine v1: scoped skills with an append-only version history.
--
-- ``skill_definitions`` remains the current head row so runtime selection does
-- not change shape. Every create/update/rollback/import also appends a snapshot
-- to ``skill_versions``; rollback creates a new version instead of overwriting
-- history.
--
-- Scope semantics (v1, all tenant-local):
--   personal   owned by one user
--   agent      bound to one Agent definition
--   department visible to members of one department
--   enterprise visible to the whole tenant
--   public     tenant-published and reviewed; reserved for a future marketplace

ALTER TABLE skill_definitions
    ADD COLUMN IF NOT EXISTS scope VARCHAR(24) NOT NULL DEFAULT 'enterprise',
    ADD COLUMN IF NOT EXISTS owner_user_id UUID,
    ADD COLUMN IF NOT EXISTS agent_id UUID,
    ADD COLUMN IF NOT EXISTS department_id UUID,
    ADD COLUMN IF NOT EXISTS status VARCHAR(20) NOT NULL DEFAULT 'published',
    ADD COLUMN IF NOT EXISTS source VARCHAR(24) NOT NULL DEFAULT 'manual',
    ADD COLUMN IF NOT EXISTS reviewed_at TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS reviewed_by UUID;

DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'skill_definitions_scope_check') THEN
        ALTER TABLE skill_definitions ADD CONSTRAINT skill_definitions_scope_check
            CHECK (scope IN ('personal', 'agent', 'department', 'enterprise', 'public'));
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'skill_definitions_status_check') THEN
        ALTER TABLE skill_definitions ADD CONSTRAINT skill_definitions_status_check
            CHECK (status IN ('draft', 'published', 'archived'));
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'skill_definitions_source_check') THEN
        ALTER TABLE skill_definitions ADD CONSTRAINT skill_definitions_source_check
            CHECK (source IN ('manual', 'imported', 'learned'));
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'skill_definitions_scope_target_check') THEN
        ALTER TABLE skill_definitions ADD CONSTRAINT skill_definitions_scope_target_check
            CHECK (
                (scope = 'personal' AND owner_user_id IS NOT NULL) OR
                (scope = 'agent' AND agent_id IS NOT NULL) OR
                (scope = 'department' AND department_id IS NOT NULL) OR
                (scope IN ('enterprise', 'public'))
            );
    END IF;
END $$;

CREATE INDEX IF NOT EXISTS idx_skill_definitions_scope
    ON skill_definitions(tenant_id, status, scope);

CREATE TABLE IF NOT EXISTS skill_versions (
    id UUID PRIMARY KEY,
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    skill_id UUID NOT NULL,
    version INTEGER NOT NULL,
    name VARCHAR(120) NOT NULL,
    description VARCHAR(500) NOT NULL DEFAULT '',
    content TEXT NOT NULL,
    enabled BOOLEAN NOT NULL DEFAULT TRUE,
    scope VARCHAR(24) NOT NULL,
    owner_user_id UUID,
    agent_id UUID,
    department_id UUID,
    status VARCHAR(20) NOT NULL,
    source VARCHAR(24) NOT NULL DEFAULT 'manual',
    change_note VARCHAR(500) NOT NULL DEFAULT '',
    created_by UUID,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE(tenant_id, skill_id, version),
    FOREIGN KEY(tenant_id, skill_id) REFERENCES skill_definitions(tenant_id, id) ON DELETE CASCADE,
    FOREIGN KEY(tenant_id, created_by) REFERENCES users(tenant_id, id) ON DELETE SET NULL
);
CREATE INDEX IF NOT EXISTS idx_skill_versions_skill
    ON skill_versions(tenant_id, skill_id, version DESC);

ALTER TABLE skill_versions ENABLE ROW LEVEL SECURITY;
ALTER TABLE skill_versions FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_isolation ON skill_versions;
CREATE POLICY tenant_isolation ON skill_versions
    USING (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid);

GRANT SELECT, INSERT, UPDATE, DELETE ON skill_versions TO ipx_app;

-- Existing skills become version 1 snapshots so history starts from a known row.
INSERT INTO skill_versions (
    id, tenant_id, skill_id, version, name, description, content, enabled,
    scope, owner_user_id, agent_id, department_id, status, source, change_note,
    created_by, created_at
)
SELECT gen_random_uuid(), d.tenant_id, d.id, d.version, d.name, d.description, d.content, d.enabled,
       d.scope, d.owner_user_id, d.agent_id, d.department_id, d.status, d.source, 'backfill from skill_definitions',
       d.created_by, d.created_at
FROM skill_definitions d
WHERE NOT EXISTS (
    SELECT 1 FROM skill_versions v
    WHERE v.tenant_id = d.tenant_id AND v.skill_id = d.id AND v.version = d.version
);
