-- Retrieval and ingestion: persistent chunks, model usage accounting and job leases.
ALTER TABLE documents ADD COLUMN IF NOT EXISTS chunk_count INTEGER NOT NULL DEFAULT 0;
ALTER TABLE documents ADD COLUMN IF NOT EXISTS index_error TEXT NOT NULL DEFAULT '';
ALTER TABLE ingestion_jobs ADD COLUMN IF NOT EXISTS lease_until BIGINT NOT NULL DEFAULT 0;
ALTER TABLE ingestion_jobs ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ NOT NULL DEFAULT now();

CREATE TABLE IF NOT EXISTS document_chunks (
 id UUID PRIMARY KEY DEFAULT gen_random_uuid(), tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
 knowledge_base_id UUID NOT NULL, document_id UUID NOT NULL, version INTEGER NOT NULL,
 chunk_index INTEGER NOT NULL, text TEXT NOT NULL, start_offset INTEGER NOT NULL DEFAULT 0,
 end_offset INTEGER NOT NULL DEFAULT 0, token_count INTEGER NOT NULL DEFAULT 0,
 embedding_model VARCHAR(160) NOT NULL DEFAULT '', embedding_dim INTEGER NOT NULL DEFAULT 0,
 content_hash CHAR(64) NOT NULL DEFAULT '', indexed_at TIMESTAMPTZ NOT NULL DEFAULT now(),
 UNIQUE(document_id, version, chunk_index),
 FOREIGN KEY(tenant_id,knowledge_base_id) REFERENCES knowledge_bases(tenant_id,id) ON DELETE CASCADE,
 FOREIGN KEY(tenant_id,document_id) REFERENCES documents(tenant_id,id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_document_chunks_kb ON document_chunks(tenant_id,knowledge_base_id);
CREATE INDEX IF NOT EXISTS idx_document_chunks_doc ON document_chunks(tenant_id,document_id,version);

CREATE TABLE IF NOT EXISTS model_usage (
 id UUID PRIMARY KEY DEFAULT gen_random_uuid(), tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
 purpose VARCHAR(32) NOT NULL, model VARCHAR(160) NOT NULL DEFAULT '',
 prompt_tokens INTEGER NOT NULL DEFAULT 0, completion_tokens INTEGER NOT NULL DEFAULT 0,
 latency_ms INTEGER NOT NULL DEFAULT 0, status VARCHAR(24) NOT NULL DEFAULT 'ok',
 created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_model_usage_tenant_time ON model_usage(tenant_id,created_at DESC);

DO $$ DECLARE t TEXT; BEGIN
 FOREACH t IN ARRAY ARRAY['document_chunks','model_usage'] LOOP
  EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY',t);
  EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY',t);
  EXECUTE format('CREATE POLICY tenant_isolation ON %I USING (tenant_id=nullif(current_setting(''app.tenant_id'',true),'''')::uuid) WITH CHECK (tenant_id=nullif(current_setting(''app.tenant_id'',true),'''')::uuid)',t);
 END LOOP; END $$;
