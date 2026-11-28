-- Multi-turn Feishu conversations.
--
-- Every chat message used to start a brand-new Agent conversation, so the bot
-- had no memory of the previous question ("那第二季度呢?" was meaningless).
-- This maps a (tenant, chat, user) triple to the conversation the API keeps
-- for it, with a TTL decided by the worker.
CREATE TABLE IF NOT EXISTS feishu_conversations (
    tenant_id UUID NOT NULL REFERENCES tenants(id),
    chat_id VARCHAR(128) NOT NULL,
    open_id VARCHAR(128) NOT NULL,
    conversation_id UUID NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, chat_id, open_id)
);

ALTER TABLE feishu_conversations ENABLE ROW LEVEL SECURITY;
ALTER TABLE feishu_conversations FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS feishu_conversations_tenant_isolation ON feishu_conversations;
CREATE POLICY feishu_conversations_tenant_isolation ON feishu_conversations
    USING (tenant_id = current_setting('app.tenant_id', true)::uuid)
    WITH CHECK (tenant_id = current_setting('app.tenant_id', true)::uuid);

GRANT SELECT, INSERT, UPDATE, DELETE ON feishu_conversations TO ipx_app;
