-- Document Intelligence IR, parent-child chunks and unified document ACL.
--
-- * documents.ir_json keeps the parsed IPXDocumentIR so re-chunking and
--   inspection do not require re-parsing the source file.
-- * document_chunks.chunk_kind distinguishes parent context chunks from
--   embedded children; parent_chunk_index points a child at its parent.
-- * document_acl is the unified ACL table for manual uploads and connector
--   documents. No rows means "tenant-visible" (backward compatible).

ALTER TABLE documents ADD COLUMN IF NOT EXISTS ir_json JSONB;

ALTER TABLE document_chunks ADD COLUMN IF NOT EXISTS chunk_kind VARCHAR(16) NOT NULL DEFAULT 'text';
ALTER TABLE document_chunks ADD COLUMN IF NOT EXISTS parent_chunk_index INTEGER;
CREATE INDEX IF NOT EXISTS idx_document_chunks_kind ON document_chunks(tenant_id, document_id, version, chunk_kind);

CREATE TABLE IF NOT EXISTS document_acl (
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    document_id UUID NOT NULL,
    subject_type VARCHAR(16) NOT NULL CHECK (subject_type IN ('user', 'group')),
    subject_id VARCHAR(200) NOT NULL,
    permission VARCHAR(16) NOT NULL DEFAULT 'read' CHECK (permission IN ('read', 'write', 'admin')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (document_id, subject_type, subject_id),
    FOREIGN KEY(tenant_id, document_id) REFERENCES documents(tenant_id, id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_document_acl_subject ON document_acl(tenant_id, subject_type, subject_id);

ALTER TABLE document_acl ENABLE ROW LEVEL SECURITY;
ALTER TABLE document_acl FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_isolation ON document_acl;
CREATE POLICY tenant_isolation ON document_acl
    USING (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid);

GRANT SELECT, INSERT, UPDATE, DELETE ON document_acl TO ipx_app;
