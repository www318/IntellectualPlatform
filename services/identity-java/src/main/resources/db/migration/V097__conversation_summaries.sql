-- IPX Context Engine Phase 5：会话摘要（Working/Episodic 分层的 Episodic 侧）。
--
-- 长对话进上下文的不是逐条消息，而是滚动摘要：``agent_conversations`` 仍是
-- 会话本体，摘要表只存"到某一刻为止的压缩视图"，append-only，多版本可回放。
-- ``content_hash`` 是幂等键：同一会话同一内容的重复摘要不落新行。

CREATE TABLE IF NOT EXISTS conversation_summaries (
    id UUID PRIMARY KEY,
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    conversation_id UUID NOT NULL REFERENCES agent_conversations(id) ON DELETE CASCADE,
    run_id UUID,
    summary TEXT NOT NULL,
    message_count INTEGER NOT NULL DEFAULT 0,
    content_hash CHAR(64) NOT NULL,
    model VARCHAR(120) NOT NULL DEFAULT '',
    created_by UUID,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE(tenant_id, conversation_id, content_hash)
);
CREATE INDEX IF NOT EXISTS idx_conversation_summaries_latest
    ON conversation_summaries(tenant_id, conversation_id, created_at DESC);

ALTER TABLE conversation_summaries ENABLE ROW LEVEL SECURITY;
ALTER TABLE conversation_summaries FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_isolation ON conversation_summaries;
CREATE POLICY tenant_isolation ON conversation_summaries
    USING (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid);

GRANT SELECT, INSERT, UPDATE, DELETE ON conversation_summaries TO ipx_app;
