-- IPX Context: temporal facts and their evidence.
--
-- ``facts`` is append-only. A fact carries two timelines:
--   * valid_from / valid_to     — when the fact is true in the real world;
--   * tx_from / tx_to           — when IPX recorded or retired it.
-- Superseding a fact closes its valid window and marks it ``superseded``;
-- rows are never overwritten, so "who was responsible in 2025-06" stays
-- answerable after the fact changed.
--
-- ``fact_evidence`` ties every fact back to the document (and optionally the
-- chunk/page/quote) it was extracted from. Fact visibility is derived from
-- the ACL of its evidence documents, never from the fact row alone.

CREATE TABLE IF NOT EXISTS facts (
    id UUID PRIMARY KEY,
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    subject_entity_id UUID NOT NULL REFERENCES entities(id) ON DELETE CASCADE,
    predicate VARCHAR(64) NOT NULL,
    object_entity_id UUID REFERENCES entities(id) ON DELETE SET NULL,
    object_literal VARCHAR(500) NOT NULL DEFAULT '',
    valid_from TIMESTAMPTZ NOT NULL,
    valid_to TIMESTAMPTZ,
    tx_from TIMESTAMPTZ NOT NULL DEFAULT now(),
    tx_to TIMESTAMPTZ,
    status VARCHAR(16) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'superseded', 'retracted')),
    confidence REAL NOT NULL DEFAULT 0.6 CHECK (confidence >= 0 AND confidence <= 1),
    extractor VARCHAR(64) NOT NULL DEFAULT 'rules-v1',
    model VARCHAR(120) NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK (valid_to IS NULL OR valid_to >= valid_from),
    UNIQUE(tenant_id, id)
);
CREATE INDEX IF NOT EXISTS idx_facts_subject
    ON facts(tenant_id, subject_entity_id, predicate, valid_from DESC);
CREATE INDEX IF NOT EXISTS idx_facts_active
    ON facts(tenant_id, status, valid_from DESC);

CREATE TABLE IF NOT EXISTS fact_evidence (
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    fact_id UUID NOT NULL REFERENCES facts(id) ON DELETE CASCADE,
    document_id UUID NOT NULL,
    chunk_index INTEGER,
    page_start INTEGER,
    page_end INTEGER,
    quote VARCHAR(1000) NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (fact_id, document_id),
    FOREIGN KEY(tenant_id, document_id) REFERENCES documents(tenant_id, id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_fact_evidence_document
    ON fact_evidence(tenant_id, document_id);

DO $$ DECLARE t TEXT; BEGIN
    FOREACH t IN ARRAY ARRAY['facts', 'fact_evidence'] LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', t);
        EXECUTE format('DROP POLICY IF EXISTS tenant_isolation ON %I', t);
        EXECUTE format(
            'CREATE POLICY tenant_isolation ON %I USING (tenant_id = nullif(current_setting(''app.tenant_id'',true),'''')::uuid) WITH CHECK (tenant_id = nullif(current_setting(''app.tenant_id'',true),'''')::uuid)',
            t
        );
    END LOOP;
END $$;

GRANT SELECT, INSERT, UPDATE, DELETE ON facts TO ipx_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON fact_evidence TO ipx_app;
