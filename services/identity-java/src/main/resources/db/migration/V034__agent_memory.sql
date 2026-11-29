-- IPX Agent Memory v1: owner-scoped long-term memories.
--
-- Memories are deliberately not a second session model: ``agent_conversations``
-- remains the session, while a memory records something worth recalling across
-- sessions. A memory always belongs to one user; ``agent_id`` narrows it to an
-- Agent, and ``NULL`` means user-global. Document snippets are not stored here,
-- so owner-only visibility is sufficient; facts that need document ACL inherit
-- it through ``facts``/``fact_evidence`` instead.

CREATE TABLE IF NOT EXISTS agent_memories (
    id UUID PRIMARY KEY,
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    user_id UUID NOT NULL,
    agent_id UUID,
    conversation_id UUID,
    run_id UUID,
    kind VARCHAR(24) NOT NULL DEFAULT 'preference'
        CHECK (kind IN ('preference', 'instruction', 'fact')),
    content TEXT NOT NULL,
    content_hash CHAR(64) NOT NULL,
    confidence REAL NOT NULL DEFAULT 0.6 CHECK (confidence >= 0 AND confidence <= 1),
    source VARCHAR(24) NOT NULL DEFAULT 'explicit'
        CHECK (source IN ('explicit', 'extracted', 'imported')),
    status VARCHAR(16) NOT NULL DEFAULT 'active'
        CHECK (status IN ('active', 'deleted')),
    expires_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    FOREIGN KEY(tenant_id, user_id) REFERENCES users(tenant_id, id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_agent_memories_owner
    ON agent_memories(tenant_id, user_id, status, expires_at);
CREATE INDEX IF NOT EXISTS idx_agent_memories_agent
    ON agent_memories(tenant_id, user_id, agent_id, status);

ALTER TABLE agent_memories ENABLE ROW LEVEL SECURITY;
ALTER TABLE agent_memories FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_isolation ON agent_memories;
CREATE POLICY tenant_isolation ON agent_memories
    USING (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid);

GRANT SELECT, INSERT, UPDATE, DELETE ON agent_memories TO ipx_app;
