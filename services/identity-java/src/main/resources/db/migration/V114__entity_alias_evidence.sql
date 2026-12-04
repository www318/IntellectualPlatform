-- Alias strings can expose document-derived terminology. Preserve provenance
-- independently from entity identity so document ACLs can filter each alias.
-- Existing aliases intentionally remain without evidence: their origin cannot
-- be reconstructed safely from the historical schema.
CREATE TABLE IF NOT EXISTS entity_alias_evidence (
    tenant_id UUID NOT NULL,
    alias VARCHAR(200) NOT NULL,
    document_id UUID NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, alias, document_id),
    FOREIGN KEY (tenant_id, alias)
        REFERENCES entity_aliases(tenant_id, alias) ON DELETE CASCADE,
    FOREIGN KEY (tenant_id, document_id)
        REFERENCES documents(tenant_id, id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_entity_alias_evidence_document
    ON entity_alias_evidence(tenant_id, document_id);

ALTER TABLE entity_alias_evidence ENABLE ROW LEVEL SECURITY;
ALTER TABLE entity_alias_evidence FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_isolation ON entity_alias_evidence;
CREATE POLICY tenant_isolation ON entity_alias_evidence
    USING (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid);

GRANT SELECT, INSERT, UPDATE, DELETE ON entity_alias_evidence TO ipx_app;
