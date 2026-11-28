-- Minimal knowledge graph: entities, document mentions and explicit relations.
--
-- Purpose: give retrieval an optional one-hop expansion without introducing a
-- graph database. An entity is any extracted term (Chinese n-gram or Latin
-- model code); two documents are "neighbours" when they mention the same
-- entity. `entity_relations` stores explicit edges and stays empty until an
-- extractor produces them, so the table is forward compatible.
--
-- All three tables are tenant scoped and protected by the same RLS policy as
-- the rest of the schema.

CREATE TABLE IF NOT EXISTS entities (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    name VARCHAR(200) NOT NULL,
    entity_type VARCHAR(32) NOT NULL DEFAULT 'term',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE(tenant_id, name, entity_type),
    UNIQUE(tenant_id, id)
);
CREATE INDEX IF NOT EXISTS idx_entities_tenant_name ON entities(tenant_id, name);

CREATE TABLE IF NOT EXISTS document_entities (
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    document_id UUID NOT NULL,
    entity_id UUID NOT NULL REFERENCES entities(id) ON DELETE CASCADE,
    weight REAL NOT NULL DEFAULT 1.0 CHECK(weight > 0),
    PRIMARY KEY(document_id, entity_id),
    FOREIGN KEY(tenant_id, document_id) REFERENCES documents(tenant_id, id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_document_entities_entity ON document_entities(tenant_id, entity_id);
CREATE INDEX IF NOT EXISTS idx_document_entities_document ON document_entities(tenant_id, document_id);

CREATE TABLE IF NOT EXISTS entity_relations (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    source_entity_id UUID NOT NULL REFERENCES entities(id) ON DELETE CASCADE,
    target_entity_id UUID NOT NULL REFERENCES entities(id) ON DELETE CASCADE,
    relation VARCHAR(64) NOT NULL DEFAULT 'related',
    document_id UUID,
    weight REAL NOT NULL DEFAULT 1.0 CHECK(weight > 0),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE(tenant_id, source_entity_id, target_entity_id, relation),
    FOREIGN KEY(tenant_id, document_id) REFERENCES documents(tenant_id, id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_entity_relations_source ON entity_relations(tenant_id, source_entity_id);
CREATE INDEX IF NOT EXISTS idx_entity_relations_target ON entity_relations(tenant_id, target_entity_id);

DO $$ DECLARE t TEXT; BEGIN
    FOREACH t IN ARRAY ARRAY['entities', 'document_entities', 'entity_relations'] LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', t);
        EXECUTE format('DROP POLICY IF EXISTS tenant_isolation ON %I', t);
        EXECUTE format(
            'CREATE POLICY tenant_isolation ON %I USING (tenant_id = nullif(current_setting(''app.tenant_id'',true),'''')::uuid) WITH CHECK (tenant_id = nullif(current_setting(''app.tenant_id'',true),'''')::uuid)',
            t
        );
    END LOOP;
END $$;

GRANT SELECT, INSERT, UPDATE, DELETE ON entities TO ipx_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON document_entities TO ipx_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON entity_relations TO ipx_app;
