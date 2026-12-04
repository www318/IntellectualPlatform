-- KG-01：统一企业知识图谱数据契约。
--
-- 本迁移只补齐已有表的字段与约束，并新增 Ontology / 关系证据 / 构建任务 /
-- 治理审计四类表；不重复创建第二套实体与关系真源。
--
-- 命名约定沿用现有模型：
--   * 现实时间：valid_from / valid_to
--   * 系统时间：tx_from / tx_to（不新增 recorded_at / superseded_at 同义词）
--   * 业务真源始终是 PostgreSQL；Qdrant / Elasticsearch 只是可重建投影。

-- ---------------------------------------------------------------------------
-- 1. entities：补齐实体治理与本体版本字段
-- ---------------------------------------------------------------------------
ALTER TABLE entities
    ADD COLUMN IF NOT EXISTS description TEXT NOT NULL DEFAULT '',
    ADD COLUMN IF NOT EXISTS properties JSONB NOT NULL DEFAULT '{}'::jsonb,
    ADD COLUMN IF NOT EXISTS status VARCHAR(16) NOT NULL DEFAULT 'ACTIVE'
        CHECK (status IN ('ACTIVE', 'MERGED', 'RETIRED')),
    ADD COLUMN IF NOT EXISTS ontology_version INTEGER NOT NULL DEFAULT 1
        CHECK (ontology_version >= 1),
    ADD COLUMN IF NOT EXISTS version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
    ADD COLUMN IF NOT EXISTS merged_into_id UUID,
    ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ NOT NULL DEFAULT now();

DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'fk_entities_merged_into') THEN
        -- 合并后旧实体保留，不做物理删除；复合外键保证不会指向其他租户的实体。
        ALTER TABLE entities
            ADD CONSTRAINT fk_entities_merged_into
            FOREIGN KEY (tenant_id, merged_into_id)
            REFERENCES entities(tenant_id, id);
    END IF;
END $$;

CREATE INDEX IF NOT EXISTS idx_entities_tenant_status
    ON entities(tenant_id, entity_type, status);

-- ---------------------------------------------------------------------------
-- 2. entity_aliases：规范化别名、语言、来源、置信度与审核状态
-- ---------------------------------------------------------------------------
ALTER TABLE entity_aliases
    ADD COLUMN IF NOT EXISTS normalized_alias VARCHAR(200) NOT NULL DEFAULT '',
    ADD COLUMN IF NOT EXISTS language VARCHAR(16) NOT NULL DEFAULT '',
    ADD COLUMN IF NOT EXISTS source VARCHAR(32) NOT NULL DEFAULT '',
    ADD COLUMN IF NOT EXISTS confidence REAL NOT NULL DEFAULT 1.0
        CHECK (confidence >= 0 AND confidence <= 1),
    ADD COLUMN IF NOT EXISTS status VARCHAR(16) NOT NULL DEFAULT 'APPROVED'
        CHECK (status IN ('PROPOSED', 'APPROVED', 'REJECTED', 'RETIRED')),
    ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ NOT NULL DEFAULT now();

-- 历史别名没有可靠来源，只做保守回填；写入侧必须使用与 Python 侧一致的
-- NFKC/空白折叠规范化，不能把 lower(btrim()) 当成完整实现。
UPDATE entity_aliases
   SET normalized_alias = lower(btrim(alias))
 WHERE normalized_alias = '';

CREATE INDEX IF NOT EXISTS idx_entity_aliases_normalized
    ON entity_aliases(tenant_id, normalized_alias);

-- ---------------------------------------------------------------------------
-- 3. entity_relations：升级为可治理的关系记录
-- ---------------------------------------------------------------------------
ALTER TABLE entity_relations
    ADD COLUMN IF NOT EXISTS status VARCHAR(16) NOT NULL DEFAULT 'ACTIVE'
        CHECK (status IN ('ACTIVE', 'SUPERSEDED', 'RETRACTED')),
    ADD COLUMN IF NOT EXISTS confidence REAL NOT NULL DEFAULT 1.0
        CHECK (confidence >= 0 AND confidence <= 1),
    ADD COLUMN IF NOT EXISTS properties JSONB NOT NULL DEFAULT '{}'::jsonb,
    ADD COLUMN IF NOT EXISTS ontology_version INTEGER NOT NULL DEFAULT 1
        CHECK (ontology_version >= 1),
    ADD COLUMN IF NOT EXISTS version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
    ADD COLUMN IF NOT EXISTS valid_from TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS valid_to TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS tx_from TIMESTAMPTZ NOT NULL DEFAULT now(),
    ADD COLUMN IF NOT EXISTS tx_to TIMESTAMPTZ;

DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'ck_entity_relations_valid_window') THEN
        ALTER TABLE entity_relations
            ADD CONSTRAINT ck_entity_relations_valid_window
            CHECK (valid_to IS NULL OR valid_from IS NULL OR valid_to >= valid_from);
    END IF;
    -- 关系证据需要 (tenant_id, id) 作为复合外键目标。
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'uq_entity_relations_tenant_id_id') THEN
        ALTER TABLE entity_relations
            ADD CONSTRAINT uq_entity_relations_tenant_id_id UNIQUE (tenant_id, id);
    END IF;
    -- 两端实体必须属于同一租户。
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'fk_entity_relations_source_tenant') THEN
        ALTER TABLE entity_relations
            ADD CONSTRAINT fk_entity_relations_source_tenant
            FOREIGN KEY (tenant_id, source_entity_id)
            REFERENCES entities(tenant_id, id) ON DELETE CASCADE;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'fk_entity_relations_target_tenant') THEN
        ALTER TABLE entity_relations
            ADD CONSTRAINT fk_entity_relations_target_tenant
            FOREIGN KEY (tenant_id, target_entity_id)
            REFERENCES entities(tenant_id, id) ON DELETE CASCADE;
    END IF;
END $$;

-- 文档删除只清空关系的直接来源列；关系是否失效由证据集合重新计算。
-- 单列外键是因为 documents.id 本身全局唯一；租户一致性由写入路径与
-- entity_relation_evidence 的复合外键共同保证。
DO $$
DECLARE
    constraint_name TEXT;
BEGIN
    SELECT c.conname INTO constraint_name
      FROM pg_constraint c
      JOIN pg_attribute a
        ON a.attrelid = c.conrelid AND a.attnum = ANY (c.conkey)
     WHERE c.conrelid = 'entity_relations'::regclass
       AND c.contype = 'f'
       AND a.attname = 'document_id'
     LIMIT 1;
    IF constraint_name IS NOT NULL THEN
        EXECUTE format('ALTER TABLE entity_relations DROP CONSTRAINT %I', constraint_name);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'fk_entity_relations_document') THEN
        ALTER TABLE entity_relations
            ADD CONSTRAINT fk_entity_relations_document
            FOREIGN KEY (document_id) REFERENCES documents(id) ON DELETE SET NULL;
    END IF;
END $$;

CREATE INDEX IF NOT EXISTS idx_entity_relations_status
    ON entity_relations(tenant_id, status, relation);

-- ---------------------------------------------------------------------------
-- 4. entity_relation_evidence：多来源关系证据
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS entity_relation_evidence (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    relation_id UUID NOT NULL,
    document_id UUID NOT NULL,
    source_type VARCHAR(32) NOT NULL DEFAULT 'document',
    source_id UUID,
    source_version INTEGER,
    chunk_id UUID,
    extraction_run_id UUID,
    excerpt TEXT NOT NULL DEFAULT '',
    excerpt_hash VARCHAR(64) NOT NULL DEFAULT '',
    page_start INTEGER,
    page_end INTEGER,
    confidence REAL NOT NULL DEFAULT 1.0 CHECK (confidence >= 0 AND confidence <= 1),
    status VARCHAR(16) NOT NULL DEFAULT 'ACTIVE'
        CHECK (status IN ('ACTIVE', 'RETRACTED')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, relation_id, document_id),
    FOREIGN KEY (tenant_id, relation_id)
        REFERENCES entity_relations(tenant_id, id) ON DELETE CASCADE,
    FOREIGN KEY (tenant_id, document_id)
        REFERENCES documents(tenant_id, id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_relation_evidence_relation
    ON entity_relation_evidence(tenant_id, relation_id);
CREATE INDEX IF NOT EXISTS idx_relation_evidence_document
    ON entity_relation_evidence(tenant_id, document_id);

-- ---------------------------------------------------------------------------
-- 5. kg_ontologies：本体与版本
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS kg_ontologies (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    name VARCHAR(120) NOT NULL,
    version INTEGER NOT NULL CHECK (version >= 1),
    schema_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    status VARCHAR(16) NOT NULL DEFAULT 'ACTIVE'
        CHECK (status IN ('DRAFT', 'ACTIVE', 'RETIRED')),
    created_by UUID,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, name, version),
    UNIQUE (tenant_id, id)
);
-- 同一本体名只允许一个 ACTIVE 版本，历史版本保留用于追溯。
CREATE UNIQUE INDEX IF NOT EXISTS idx_kg_ontologies_active
    ON kg_ontologies(tenant_id, name) WHERE status = 'ACTIVE';

-- ---------------------------------------------------------------------------
-- 6. kg_build_jobs：增量构建任务与幂等
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS kg_build_jobs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    document_id UUID NOT NULL,
    document_version INTEGER,
    ontology_version INTEGER NOT NULL DEFAULT 1,
    status VARCHAR(16) NOT NULL DEFAULT 'PENDING'
        CHECK (status IN ('PENDING', 'RUNNING', 'COMPLETED', 'FAILED')),
    idempotency_key TEXT NOT NULL,
    processed_count INTEGER NOT NULL DEFAULT 0,
    error_count INTEGER NOT NULL DEFAULT 0,
    last_error TEXT NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    started_at TIMESTAMPTZ,
    completed_at TIMESTAMPTZ,
    UNIQUE (tenant_id, idempotency_key),
    FOREIGN KEY (tenant_id, document_id)
        REFERENCES documents(tenant_id, id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_kg_build_jobs_pending
    ON kg_build_jobs(tenant_id, status, created_at);

-- ---------------------------------------------------------------------------
-- 7. kg_governance_audit：合并 / 撤销 / 本体变更审计
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS kg_governance_audit (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    action VARCHAR(64) NOT NULL,
    target_type VARCHAR(32) NOT NULL,
    target_id UUID NOT NULL,
    actor_id UUID,
    before_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    after_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    reason TEXT NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_kg_governance_audit_target
    ON kg_governance_audit(tenant_id, target_type, target_id, created_at DESC);

-- ---------------------------------------------------------------------------
-- 8. 租户隔离与授权
-- ---------------------------------------------------------------------------
DO $$ DECLARE t TEXT; BEGIN
    FOREACH t IN ARRAY ARRAY[
        'entity_relation_evidence', 'kg_ontologies', 'kg_build_jobs', 'kg_governance_audit'
    ] LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', t);
        EXECUTE format('DROP POLICY IF EXISTS tenant_isolation ON %I', t);
        EXECUTE format(
            'CREATE POLICY tenant_isolation ON %I USING (tenant_id = nullif(current_setting(''app.tenant_id'', true), '''')::uuid) WITH CHECK (tenant_id = nullif(current_setting(''app.tenant_id'', true), '''')::uuid)',
            t
        );
    END LOOP;
END $$;

GRANT SELECT, INSERT, UPDATE, DELETE ON entity_relation_evidence TO ipx_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON kg_ontologies TO ipx_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON kg_build_jobs TO ipx_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON kg_governance_audit TO ipx_app;
