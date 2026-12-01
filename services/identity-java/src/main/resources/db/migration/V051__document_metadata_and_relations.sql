-- V051：文档元数据与文档级关系。
--
-- `documents.metadata` 把原先半隐藏在 `ir_json.metadata` 里的元数据提升为
-- 一等、可查询、随版本（每行 documents 即一个版本）存储的 JSONB 列。
-- `document_relations` 保存显式的「源文档 → 目标文档」关系，配合
-- 反向索引即可回答「谁引用了当前文档」（backlinks），无需引入图数据库。
-- 结构对齐 entity_relations（V025）；关系类型默认 'references'。
--
-- 注意：documents 表本身在 V004 已启用 RLS；这里只为新表补 RLS 与授权。

ALTER TABLE documents
    ADD COLUMN IF NOT EXISTS metadata JSONB NOT NULL DEFAULT '{}'::jsonb;

CREATE INDEX IF NOT EXISTS idx_documents_metadata_gin
    ON documents USING GIN (metadata);

CREATE TABLE IF NOT EXISTS document_relations (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    source_document_id UUID NOT NULL,
    target_document_id UUID NOT NULL,
    relation_type VARCHAR(64) NOT NULL DEFAULT 'references',
    context TEXT NOT NULL DEFAULT '',
    weight REAL NOT NULL DEFAULT 1.0 CHECK(weight > 0),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE(tenant_id, source_document_id, target_document_id, relation_type),
    FOREIGN KEY(tenant_id, source_document_id) REFERENCES documents(tenant_id, id) ON DELETE CASCADE,
    FOREIGN KEY(tenant_id, target_document_id) REFERENCES documents(tenant_id, id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_document_relations_source
    ON document_relations(tenant_id, source_document_id);
CREATE INDEX IF NOT EXISTS idx_document_relations_target
    ON document_relations(tenant_id, target_document_id);

DO $$ DECLARE t TEXT; BEGIN
    FOREACH t IN ARRAY ARRAY['document_relations'] LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', t);
        EXECUTE format('DROP POLICY IF EXISTS tenant_isolation ON %I', t);
        EXECUTE format(
            'CREATE POLICY tenant_isolation ON %I USING (tenant_id = nullif(current_setting(''app.tenant_id'',true),'''')::uuid) WITH CHECK (tenant_id = nullif(current_setting(''app.tenant_id'',true),'''')::uuid)',
            t
        );
    END LOOP;
END $$;

GRANT SELECT, INSERT, UPDATE, DELETE ON document_relations TO ipx_app;
