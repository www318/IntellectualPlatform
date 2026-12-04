-- KG-13-03：Memory 来源（Provenance）关系。
--
-- 1. Provenance 说明“这条 Memory 来自哪里”，与 Graph Evidence（说明证据如何支持
--    某项事实）是两件事，不复用同一张表，也不新建证据主键。
-- 2. source_id 是多态引用（MEMORY / CONVERSATION / RUN / DOCUMENT / GRAPH_EVIDENCE），
--    因此不建外键；对象存在性与租户归属由服务层按 source_type 校验。
-- 3. memory_id 使用复合外键，跨租户写入在数据库层直接拒绝。
-- 4. 历史不可覆盖：来源版本更新时旧行置 SUPERSEDED 并写 superseded_by。
CREATE TABLE IF NOT EXISTS memory_provenance (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    memory_id UUID NOT NULL,
    source_type VARCHAR(24) NOT NULL
        CHECK (source_type IN ('MEMORY', 'CONVERSATION', 'RUN', 'DOCUMENT', 'GRAPH_EVIDENCE')),
    source_id UUID NOT NULL,
    source_version INTEGER,
    relation_type VARCHAR(24) NOT NULL DEFAULT 'EXTRACTED_FROM'
        CHECK (relation_type IN ('EXTRACTED_FROM', 'SUPPORTED_BY', 'DERIVED_FROM', 'REVIEWED_BY')),
    extraction_method VARCHAR(24) NOT NULL DEFAULT 'manual'
        CHECK (extraction_method IN ('rules', 'llm', 'manual', 'import')),
    extraction_run_id UUID,
    excerpt TEXT NOT NULL DEFAULT '',
    status VARCHAR(16) NOT NULL DEFAULT 'ACTIVE'
        CHECK (status IN ('ACTIVE', 'REVOKED', 'SUPERSEDED')),
    created_by UUID,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    superseded_by UUID,
    UNIQUE (tenant_id, id),
    FOREIGN KEY (tenant_id, memory_id)
        REFERENCES agent_memories(tenant_id, id) ON DELETE CASCADE
);

-- 有效来源唯一：同一 Memory 对同一来源对象只能有一条 ACTIVE 记录。
CREATE UNIQUE INDEX IF NOT EXISTS idx_memory_provenance_active
    ON memory_provenance (tenant_id, memory_id, source_type, source_id)
    WHERE status = 'ACTIVE';

CREATE INDEX IF NOT EXISTS idx_memory_provenance_memory
    ON memory_provenance (tenant_id, memory_id, status);
CREATE INDEX IF NOT EXISTS idx_memory_provenance_source
    ON memory_provenance (tenant_id, source_type, source_id);
CREATE INDEX IF NOT EXISTS idx_memory_provenance_status
    ON memory_provenance (tenant_id, status, created_at DESC);

ALTER TABLE memory_provenance ENABLE ROW LEVEL SECURITY;
ALTER TABLE memory_provenance FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_isolation ON memory_provenance;
CREATE POLICY tenant_isolation ON memory_provenance
    USING (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid);

GRANT SELECT, INSERT, UPDATE, DELETE ON memory_provenance TO ipx_app;
