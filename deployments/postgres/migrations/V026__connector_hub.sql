-- Connector Hub: configured data sources, sync runs and per-resource state.
--
-- Design notes:
-- * config_json stores connector settings only; credentials are referenced by
--   environment variable name, never stored here.
-- * state_json is the connector checkpoint (cursor + per-resource checksums).
--   It is written after every successful record, which is what makes an
--   interrupted sync resumable.
-- * data_source_records is the audit trail the management UI reads: which
--   source object maps to which IPX document, its checksum, ACL and deletion.

CREATE TABLE IF NOT EXISTS data_sources (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    name VARCHAR(200) NOT NULL,
    kind VARCHAR(40) NOT NULL,
    config_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    knowledge_base_id UUID NOT NULL,
    sync_mode VARCHAR(16) NOT NULL DEFAULT 'incremental' CHECK (sync_mode IN ('full', 'incremental')),
    schedule VARCHAR(64) NOT NULL DEFAULT 'manual',
    status VARCHAR(24) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'paused', 'error')),
    state_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    last_sync_at TIMESTAMPTZ,
    last_error TEXT NOT NULL DEFAULT '',
    created_by UUID NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE(tenant_id, name),
    UNIQUE(tenant_id, id),
    FOREIGN KEY(tenant_id, knowledge_base_id) REFERENCES knowledge_bases(tenant_id, id),
    FOREIGN KEY(tenant_id, created_by) REFERENCES users(tenant_id, id)
);
CREATE INDEX IF NOT EXISTS idx_data_sources_tenant ON data_sources(tenant_id, status);

CREATE TABLE IF NOT EXISTS data_source_sync_runs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL,
    data_source_id UUID NOT NULL,
    status VARCHAR(24) NOT NULL DEFAULT 'running'
        CHECK (status IN ('running', 'succeeded', 'partial', 'failed')),
    discovered INTEGER NOT NULL DEFAULT 0,
    added INTEGER NOT NULL DEFAULT 0,
    modified INTEGER NOT NULL DEFAULT 0,
    deleted INTEGER NOT NULL DEFAULT 0,
    skipped INTEGER NOT NULL DEFAULT 0,
    failed INTEGER NOT NULL DEFAULT 0,
    duration_ms INTEGER NOT NULL DEFAULT 0,
    error TEXT NOT NULL DEFAULT '',
    started_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at TIMESTAMPTZ,
    UNIQUE(tenant_id, id),
    FOREIGN KEY(tenant_id, data_source_id) REFERENCES data_sources(tenant_id, id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_data_source_runs ON data_source_sync_runs(tenant_id, data_source_id, started_at DESC);

CREATE TABLE IF NOT EXISTS data_source_records (
    tenant_id UUID NOT NULL,
    data_source_id UUID NOT NULL,
    external_id TEXT NOT NULL,
    document_id UUID,
    checksum CHAR(64) NOT NULL DEFAULT '',
    size BIGINT NOT NULL DEFAULT 0 CHECK (size >= 0),
    modified_at TIMESTAMPTZ,
    acl_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    deleted_at TIMESTAMPTZ,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (data_source_id, external_id),
    FOREIGN KEY(tenant_id, data_source_id) REFERENCES data_sources(tenant_id, id) ON DELETE CASCADE,
    -- 只清空 document_id：复合外键的 SET NULL 默认会连 tenant_id 一起置空。
    FOREIGN KEY(tenant_id, document_id) REFERENCES documents(tenant_id, id) ON DELETE SET NULL (document_id)
);
CREATE INDEX IF NOT EXISTS idx_data_source_records_tenant ON data_source_records(tenant_id, data_source_id);
CREATE INDEX IF NOT EXISTS idx_data_source_records_document ON data_source_records(tenant_id, document_id);

DO $$ DECLARE t TEXT; BEGIN
    FOREACH t IN ARRAY ARRAY['data_sources', 'data_source_sync_runs', 'data_source_records'] LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', t);
        EXECUTE format('DROP POLICY IF EXISTS tenant_isolation ON %I', t);
        EXECUTE format(
            'CREATE POLICY tenant_isolation ON %I USING (tenant_id = nullif(current_setting(''app.tenant_id'',true),'''')::uuid) WITH CHECK (tenant_id = nullif(current_setting(''app.tenant_id'',true),'''')::uuid)',
            t
        );
    END LOOP;
END $$;

GRANT SELECT, INSERT, UPDATE, DELETE ON data_sources TO ipx_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON data_source_sync_runs TO ipx_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON data_source_records TO ipx_app;
