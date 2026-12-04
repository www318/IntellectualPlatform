-- KG-03：实体治理（合并事件、撤销合并与候选队列）。
--
-- 合并采用软合并：source 实体保留，状态置为 MERGED 并写入 merged_into_id，
-- 事实、关系、别名与文档来源迁移到 target。这样撤销合并只需按事件快照
-- 回滚，而不是从零重建已删除的实体。

CREATE TABLE IF NOT EXISTS kg_entity_merge_events (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    action VARCHAR(16) NOT NULL CHECK (action IN ('MERGE', 'UNDO')),
    target_entity_id UUID NOT NULL,
    source_entity_id UUID NOT NULL,
    -- UNDO 事件指回被撤销的 MERGE 事件；MERGE 事件该列为空。
    merge_event_id UUID,
    actor_id UUID,
    reason TEXT NOT NULL DEFAULT '',
    -- 撤销所需的完整快照：事实端点、别名归属、文档来源与关系端点。
    payload_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    undone_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, id),
    FOREIGN KEY (tenant_id, source_entity_id)
        REFERENCES entities(tenant_id, id) ON DELETE CASCADE,
    FOREIGN KEY (tenant_id, target_entity_id)
        REFERENCES entities(tenant_id, id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_kg_merge_events_source
    ON kg_entity_merge_events(tenant_id, source_entity_id, created_at DESC);
CREATE UNIQUE INDEX IF NOT EXISTS idx_kg_merge_events_live
    ON kg_entity_merge_events(tenant_id, source_entity_id)
    WHERE action = 'MERGE' AND undone_at IS NULL;

CREATE TABLE IF NOT EXISTS kg_entity_merge_candidates (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    source_entity_id UUID NOT NULL,
    target_entity_id UUID NOT NULL,
    score REAL NOT NULL DEFAULT 0 CHECK (score >= 0 AND score <= 1),
    reason TEXT NOT NULL DEFAULT '',
    status VARCHAR(16) NOT NULL DEFAULT 'PENDING'
        CHECK (status IN ('PENDING', 'APPROVED', 'REJECTED')),
    created_by UUID,
    decided_by UUID,
    decided_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, id),
    UNIQUE (tenant_id, source_entity_id, target_entity_id),
    CHECK (source_entity_id <> target_entity_id),
    FOREIGN KEY (tenant_id, source_entity_id)
        REFERENCES entities(tenant_id, id) ON DELETE CASCADE,
    FOREIGN KEY (tenant_id, target_entity_id)
        REFERENCES entities(tenant_id, id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_kg_merge_candidates_pending
    ON kg_entity_merge_candidates(tenant_id, status, created_at DESC);

DO $$ DECLARE t TEXT; BEGIN
    FOREACH t IN ARRAY ARRAY['kg_entity_merge_events', 'kg_entity_merge_candidates'] LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', t);
        EXECUTE format('DROP POLICY IF EXISTS tenant_isolation ON %I', t);
        EXECUTE format(
            'CREATE POLICY tenant_isolation ON %I USING (tenant_id = nullif(current_setting(''app.tenant_id'', true), '''')::uuid) WITH CHECK (tenant_id = nullif(current_setting(''app.tenant_id'', true), '''')::uuid)',
            t
        );
    END LOOP;
END $$;

GRANT SELECT, INSERT, UPDATE, DELETE ON kg_entity_merge_events TO ipx_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON kg_entity_merge_candidates TO ipx_app;
