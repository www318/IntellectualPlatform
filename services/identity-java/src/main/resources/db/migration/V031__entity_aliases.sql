-- IPX Context: entity aliases.
--
-- An alias maps an alternative surface form ("IPX"、"IPX 平台") to one canonical
-- entity, so facts extracted from different documents land on the same node.
-- Merging two entities moves their facts and aliases to the target and records
-- the source name as an alias, which keeps future extraction consistent.

CREATE TABLE IF NOT EXISTS entity_aliases (
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    alias VARCHAR(200) NOT NULL,
    entity_id UUID NOT NULL REFERENCES entities(id) ON DELETE CASCADE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, alias)
);
CREATE INDEX IF NOT EXISTS idx_entity_aliases_entity ON entity_aliases(tenant_id, entity_id);

ALTER TABLE entity_aliases ENABLE ROW LEVEL SECURITY;
ALTER TABLE entity_aliases FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_isolation ON entity_aliases;
CREATE POLICY tenant_isolation ON entity_aliases
    USING (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid);

GRANT SELECT, INSERT, UPDATE, DELETE ON entity_aliases TO ipx_app;
