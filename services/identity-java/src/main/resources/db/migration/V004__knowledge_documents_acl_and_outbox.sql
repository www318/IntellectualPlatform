CREATE TABLE knowledge_bases (
 id UUID PRIMARY KEY DEFAULT gen_random_uuid(), tenant_id UUID NOT NULL REFERENCES tenants(id),
 name VARCHAR(200) NOT NULL, description TEXT NOT NULL DEFAULT '', created_by UUID NOT NULL,
 deleted_at TIMESTAMPTZ, created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
 FOREIGN KEY(tenant_id,created_by) REFERENCES users(tenant_id,id), UNIQUE(tenant_id,id)
);
CREATE TABLE knowledge_base_members (
 tenant_id UUID NOT NULL, knowledge_base_id UUID NOT NULL, user_id UUID NOT NULL,
 access_level VARCHAR(16) NOT NULL CHECK(access_level IN ('viewer','editor','admin')),
 created_at TIMESTAMPTZ NOT NULL DEFAULT now(), PRIMARY KEY(knowledge_base_id,user_id),
 FOREIGN KEY(tenant_id,knowledge_base_id) REFERENCES knowledge_bases(tenant_id,id) ON DELETE CASCADE,
 FOREIGN KEY(tenant_id,user_id) REFERENCES users(tenant_id,id) ON DELETE CASCADE
);
CREATE TABLE documents (
 id UUID PRIMARY KEY DEFAULT gen_random_uuid(), tenant_id UUID NOT NULL, knowledge_base_id UUID NOT NULL,
 filename VARCHAR(512) NOT NULL, media_type VARCHAR(160) NOT NULL, object_key TEXT NOT NULL,
 current_version INTEGER NOT NULL DEFAULT 1, status VARCHAR(24) NOT NULL DEFAULT 'pending',
 created_by UUID NOT NULL, deleted_at TIMESTAMPTZ, created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
 FOREIGN KEY(tenant_id,knowledge_base_id) REFERENCES knowledge_bases(tenant_id,id),
 FOREIGN KEY(tenant_id,created_by) REFERENCES users(tenant_id,id), UNIQUE(tenant_id,id)
);
CREATE TABLE document_versions (
 tenant_id UUID NOT NULL, document_id UUID NOT NULL, version INTEGER NOT NULL, object_key TEXT NOT NULL,
 sha256 CHAR(64) NOT NULL, byte_size BIGINT NOT NULL CHECK(byte_size>=0), created_by UUID NOT NULL,
 created_at TIMESTAMPTZ NOT NULL DEFAULT now(), PRIMARY KEY(document_id,version),
 FOREIGN KEY(tenant_id,document_id) REFERENCES documents(tenant_id,id) ON DELETE CASCADE,
 FOREIGN KEY(tenant_id,created_by) REFERENCES users(tenant_id,id)
);
CREATE TABLE ingestion_jobs (
 id UUID PRIMARY KEY DEFAULT gen_random_uuid(), tenant_id UUID NOT NULL, document_id UUID NOT NULL,
 version INTEGER NOT NULL, status VARCHAR(24) NOT NULL DEFAULT 'queued', attempts INTEGER NOT NULL DEFAULT 0,
 last_error TEXT, idempotency_key VARCHAR(200) NOT NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
 FOREIGN KEY(tenant_id,document_id) REFERENCES documents(tenant_id,id) ON DELETE CASCADE,
 UNIQUE(tenant_id,idempotency_key)
);
CREATE TABLE outbox_events (
 id UUID PRIMARY KEY DEFAULT gen_random_uuid(), tenant_id UUID NOT NULL REFERENCES tenants(id),
 aggregate_type VARCHAR(100) NOT NULL, aggregate_id UUID NOT NULL, event_type VARCHAR(160) NOT NULL,
 payload JSONB NOT NULL, occurred_at TIMESTAMPTZ NOT NULL DEFAULT now(), published_at TIMESTAMPTZ
);
CREATE INDEX idx_kb_tenant ON knowledge_bases(tenant_id,created_at DESC);
CREATE INDEX idx_documents_kb ON documents(tenant_id,knowledge_base_id,created_at DESC);
CREATE INDEX idx_outbox_pending ON outbox_events(occurred_at) WHERE published_at IS NULL;
DO $$ DECLARE t TEXT; BEGIN
 FOREACH t IN ARRAY ARRAY['knowledge_bases','knowledge_base_members','documents','document_versions','ingestion_jobs','outbox_events'] LOOP
  EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY',t);
  EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY',t);
  EXECUTE format('CREATE POLICY tenant_isolation ON %I USING (tenant_id=nullif(current_setting(''app.tenant_id'',true),'''')::uuid) WITH CHECK (tenant_id=nullif(current_setting(''app.tenant_id'',true),'''')::uuid)',t);
 END LOOP;
END $$;
INSERT INTO permissions(code,description) VALUES ('knowledge:read','Read knowledge bases'),('knowledge:write','Manage knowledge bases and documents') ON CONFLICT(code) DO NOTHING;
INSERT INTO role_permissions(role_id,permission_id) SELECT r.id,p.id FROM roles r CROSS JOIN permissions p WHERE r.is_system AND p.code IN ('knowledge:read','knowledge:write') ON CONFLICT DO NOTHING;
