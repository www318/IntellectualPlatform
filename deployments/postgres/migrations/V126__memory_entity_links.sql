-- KG-13-02：Memory 与 Graph Entity 的统一身份映射。
--
-- 1. memory_entity_links 只是映射关系表，不是新的实体表；企业实体身份仍然
--    只存在于 entities。
-- 2. 跨租户安全由复合外键保证：(tenant_id, memory_id) 与 (tenant_id, entity_id)
--    必须落在同一租户，数据库层面直接拒绝跨租户写入。
-- 3. evidence_ref 指向真实证据表 entity_relation_evidence，不新建证据主键；
--    证据被删除时只把 evidence_ref 置空，映射历史保留。
-- 4. 历史不可覆盖：拒绝/撤销只改 status，不删除行。

-- 跨租户安全外键需要 (tenant_id, id) 唯一键；这两张表原本只有主键 id，
-- 因此必须先补唯一索引，再建表并声明复合外键。
CREATE UNIQUE INDEX IF NOT EXISTS uq_agent_memories_tenant_id
    ON agent_memories (tenant_id, id);
CREATE UNIQUE INDEX IF NOT EXISTS uq_relation_evidence_tenant_id
    ON entity_relation_evidence (tenant_id, id);

CREATE TABLE IF NOT EXISTS memory_entity_links (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    memory_id UUID NOT NULL,
    entity_id UUID NOT NULL,
    link_type VARCHAR(16) NOT NULL DEFAULT 'EXACT'
        CHECK (link_type IN ('EXACT', 'ALIAS', 'SEMANTIC', 'CONTEXTUAL', 'MANUAL')),
    confidence NUMERIC(5,4) NOT NULL DEFAULT 1.0
        CHECK (confidence >= 0 AND confidence <= 1),
    status VARCHAR(16) NOT NULL DEFAULT 'PENDING'
        CHECK (status IN ('PENDING', 'CONFIRMED', 'REJECTED', 'SUPERSEDED', 'REVOKED')),
    match_basis VARCHAR(32) NOT NULL DEFAULT 'manual'
        CHECK (match_basis IN ('name', 'alias', 'ontology', 'semantic', 'context', 'manual')),
    matched_value VARCHAR(200) NOT NULL DEFAULT '',
    evidence_ref UUID,
    created_by UUID,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    superseded_by UUID,
    UNIQUE (tenant_id, id),
    FOREIGN KEY (tenant_id, memory_id)
        REFERENCES agent_memories(tenant_id, id) ON DELETE CASCADE,
    FOREIGN KEY (tenant_id, entity_id)
        REFERENCES entities(tenant_id, id) ON DELETE CASCADE
);

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint WHERE conname = 'fk_memory_entity_links_evidence'
    ) THEN
        ALTER TABLE memory_entity_links
            ADD CONSTRAINT fk_memory_entity_links_evidence
            FOREIGN KEY (tenant_id, evidence_ref)
            REFERENCES entity_relation_evidence (tenant_id, id)
            ON DELETE SET NULL (evidence_ref);
    END IF;
END $$;

-- 有效映射唯一：PENDING 与 CONFIRMED 都算有效，保证重复请求幂等且不产生多条待审映射。
CREATE UNIQUE INDEX IF NOT EXISTS idx_memory_entity_links_active
    ON memory_entity_links (tenant_id, memory_id, entity_id)
    WHERE status IN ('PENDING', 'CONFIRMED');

CREATE INDEX IF NOT EXISTS idx_memory_entity_links_memory
    ON memory_entity_links (tenant_id, memory_id, status);
CREATE INDEX IF NOT EXISTS idx_memory_entity_links_entity
    ON memory_entity_links (tenant_id, entity_id, status);
CREATE INDEX IF NOT EXISTS idx_memory_entity_links_status
    ON memory_entity_links (tenant_id, status, created_at DESC);

ALTER TABLE memory_entity_links ENABLE ROW LEVEL SECURITY;
ALTER TABLE memory_entity_links FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_isolation ON memory_entity_links;
CREATE POLICY tenant_isolation ON memory_entity_links
    USING (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid);

GRANT SELECT, INSERT, UPDATE, DELETE ON memory_entity_links TO ipx_app;
