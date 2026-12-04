-- IPX Context Engine Phase 1：双时态记忆/事实数据模型补全。
--
-- 1. ``facts.status`` 增加 ``disputed``：冲突待裁决期间，事实不再作为确定
--    事实注入，但保留可回放的历史；
-- 2. ``agent_memories`` 补双时态与版本链（``valid_*/tx_*``、``superseded_by``），
--    与 ``facts`` 的 ``tx_from/tx_to`` 命名一致；编辑/取代只收口 ``tx_to``，
--    旧版本内容永不覆盖，审计回放沿 ``superseded_by`` 链前进；
-- 3. ``fact_candidates`` / ``memory_candidates``：任何抽取通道（rules/llm/user）
--    只产生候选，pending → approved/rejected，审批通过才进入 ``facts`` /
--    ``agent_memories``；``dedupe_hash`` 是跨通道幂等键；
-- 4. ``fact_conflicts``：同一冲突键下现实区间重叠的不同取值，open → resolved，
--    记录人工裁决（keep_a/keep_b/keep_both/retracted）。

-- 1) 状态枚举扩展。
ALTER TABLE facts DROP CONSTRAINT IF EXISTS facts_status_check;
ALTER TABLE facts ADD CONSTRAINT facts_status_check
    CHECK (status IN ('active', 'superseded', 'retracted', 'disputed'));

ALTER TABLE agent_memories DROP CONSTRAINT IF EXISTS agent_memories_status_check;
ALTER TABLE agent_memories ADD CONSTRAINT agent_memories_status_check
    CHECK (status IN ('active', 'deleted', 'superseded'));

-- 2) agent_memories 双时态字段与版本链。
ALTER TABLE agent_memories
    ADD COLUMN IF NOT EXISTS valid_from TIMESTAMPTZ NOT NULL DEFAULT now(),
    ADD COLUMN IF NOT EXISTS valid_to TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS tx_from TIMESTAMPTZ NOT NULL DEFAULT now(),
    ADD COLUMN IF NOT EXISTS tx_to TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS superseded_by UUID;
ALTER TABLE agent_memories DROP CONSTRAINT IF EXISTS agent_memories_valid_window;
ALTER TABLE agent_memories
    ADD CONSTRAINT agent_memories_valid_window CHECK (valid_to IS NULL OR valid_to >= valid_from);
CREATE INDEX IF NOT EXISTS idx_agent_memories_current
    ON agent_memories(tenant_id, user_id, tx_to);

-- 3a) 事实候选：抽取通道先落候选，审批后才进 facts。
CREATE TABLE IF NOT EXISTS fact_candidates (
    id UUID PRIMARY KEY,
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    subject VARCHAR(200) NOT NULL,
    predicate VARCHAR(64) NOT NULL,
    object VARCHAR(500) NOT NULL DEFAULT '',
    valid_from TIMESTAMPTZ NOT NULL,
    valid_to TIMESTAMPTZ,
    confidence REAL NOT NULL DEFAULT 0.5 CHECK (confidence >= 0 AND confidence <= 1),
    extractor VARCHAR(64) NOT NULL DEFAULT 'rules-v1',
    model VARCHAR(120) NOT NULL DEFAULT '',
    source_document_id UUID,
    source_conversation_id UUID,
    source_run_id UUID,
    quote VARCHAR(1000) NOT NULL DEFAULT '',
    dedupe_hash CHAR(64) NOT NULL,
    status VARCHAR(16) NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'approved', 'rejected')),
    decided_by UUID,
    decided_at TIMESTAMPTZ,
    decision_note VARCHAR(500) NOT NULL DEFAULT '',
    promoted_fact_id UUID REFERENCES facts(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE(tenant_id, dedupe_hash)
);
CREATE INDEX IF NOT EXISTS idx_fact_candidates_status
    ON fact_candidates(tenant_id, status, created_at DESC);

-- 3b) 记忆候选：同上，审批后进 agent_memories。
CREATE TABLE IF NOT EXISTS memory_candidates (
    id UUID PRIMARY KEY,
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    user_id UUID NOT NULL,
    agent_id UUID,
    conversation_id UUID,
    run_id UUID,
    kind VARCHAR(24) NOT NULL DEFAULT 'user'
        CHECK (kind IN ('user', 'feedback', 'project', 'reference', 'preference', 'instruction', 'fact')),
    content TEXT NOT NULL,
    content_hash CHAR(64) NOT NULL,
    confidence REAL NOT NULL DEFAULT 0.5 CHECK (confidence >= 0 AND confidence <= 1),
    extractor VARCHAR(64) NOT NULL DEFAULT 'rules-v1',
    model VARCHAR(120) NOT NULL DEFAULT '',
    dedupe_hash CHAR(64) NOT NULL,
    status VARCHAR(16) NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'approved', 'rejected')),
    decided_by UUID,
    decided_at TIMESTAMPTZ,
    decision_note VARCHAR(500) NOT NULL DEFAULT '',
    promoted_memory_id UUID REFERENCES agent_memories(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE(tenant_id, dedupe_hash),
    FOREIGN KEY(tenant_id, user_id) REFERENCES users(tenant_id, id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_memory_candidates_owner
    ON memory_candidates(tenant_id, user_id, status, created_at DESC);

-- 4) 事实冲突与人工裁决。fact_a_id < fact_b_id 规范化存储，避免对称重复。
CREATE TABLE IF NOT EXISTS fact_conflicts (
    id UUID PRIMARY KEY,
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    fact_a_id UUID NOT NULL REFERENCES facts(id) ON DELETE CASCADE,
    fact_b_id UUID NOT NULL REFERENCES facts(id) ON DELETE CASCADE,
    conflict_key VARCHAR(200) NOT NULL DEFAULT '',
    conflict_type VARCHAR(32) NOT NULL DEFAULT 'value'
        CHECK (conflict_type IN ('value')),
    status VARCHAR(16) NOT NULL DEFAULT 'open'
        CHECK (status IN ('open', 'resolved', 'ignored')),
    resolution VARCHAR(24) NOT NULL DEFAULT ''
        CHECK (resolution IN ('', 'keep_a', 'keep_b', 'keep_both', 'retracted')),
    resolved_by UUID,
    resolved_at TIMESTAMPTZ,
    note VARCHAR(500) NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE(fact_a_id, fact_b_id),
    CHECK (fact_a_id <> fact_b_id)
);
CREATE INDEX IF NOT EXISTS idx_fact_conflicts_status
    ON fact_conflicts(tenant_id, status, created_at DESC);

-- 租户隔离：与 facts/fact_evidence 相同的 RLS 姿势。
DO $$ DECLARE t TEXT; BEGIN
    FOREACH t IN ARRAY ARRAY['fact_candidates', 'memory_candidates', 'fact_conflicts'] LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', t);
        EXECUTE format('DROP POLICY IF EXISTS tenant_isolation ON %I', t);
        EXECUTE format(
            'CREATE POLICY tenant_isolation ON %I USING (tenant_id = nullif(current_setting(''app.tenant_id'',true),'''')::uuid) WITH CHECK (tenant_id = nullif(current_setting(''app.tenant_id'',true),'''')::uuid)',
            t
        );
    END LOOP;
END $$;

GRANT SELECT, INSERT, UPDATE, DELETE ON fact_candidates TO ipx_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON memory_candidates TO ipx_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON fact_conflicts TO ipx_app;
