-- Align Python API/worker data contracts with the PostgreSQL business schema.
-- JSONB remains canonical; *_json text columns are temporary compatibility
-- fields for the existing SQLite-era Python queries and are synchronized.

-- Identity and audit compatibility.
ALTER TABLE audit_logs ADD COLUMN user_id UUID;
UPDATE audit_logs SET user_id=actor_user_id WHERE user_id IS NULL;
CREATE OR REPLACE FUNCTION ipx_sync_audit_actor() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF NEW.user_id IS DISTINCT FROM OLD.user_id THEN NEW.actor_user_id := NEW.user_id;
 ELSIF NEW.actor_user_id IS DISTINCT FROM OLD.actor_user_id THEN NEW.user_id := NEW.actor_user_id;
 ELSIF TG_OP = 'INSERT' THEN NEW.actor_user_id := COALESCE(NEW.actor_user_id, NEW.user_id); NEW.user_id := NEW.actor_user_id;
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER trg_ipx_sync_audit_actor BEFORE INSERT OR UPDATE ON audit_logs
 FOR EACH ROW EXECUTE FUNCTION ipx_sync_audit_actor();

-- Python documents retain extracted text and upload metadata in the same row
-- while PostgreSQL remains authoritative for ownership and current version.
ALTER TABLE documents ADD COLUMN IF NOT EXISTS content TEXT NOT NULL DEFAULT '';
ALTER TABLE documents ADD COLUMN IF NOT EXISTS byte_size BIGINT NOT NULL DEFAULT 0;
ALTER TABLE documents ADD COLUMN IF NOT EXISTS version INTEGER NOT NULL DEFAULT 1;
ALTER TABLE documents ADD COLUMN IF NOT EXISTS checksum TEXT NOT NULL DEFAULT '';
UPDATE documents SET version=current_version,checksum=COALESCE((SELECT sha256 FROM document_versions v WHERE v.tenant_id=documents.tenant_id AND v.document_id=documents.id AND v.version=documents.current_version),checksum);
CREATE OR REPLACE FUNCTION ipx_sync_document_version() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF NEW.version IS DISTINCT FROM OLD.version THEN NEW.current_version := NEW.version;
 ELSIF NEW.current_version IS DISTINCT FROM OLD.current_version THEN NEW.version := NEW.current_version;
 ELSIF TG_OP = 'INSERT' THEN NEW.current_version := COALESCE(NEW.current_version, NEW.version); NEW.version := NEW.current_version;
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER trg_ipx_sync_document_version BEFORE INSERT OR UPDATE ON documents
 FOR EACH ROW EXECUTE FUNCTION ipx_sync_document_version();

-- Current Python Agent routes also store conversation and per-step history.
ALTER TABLE agent_runs ADD COLUMN IF NOT EXISTS conversation_id UUID;
CREATE TABLE agent_conversations (
 id UUID PRIMARY KEY, tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
 user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
 knowledge_base_id UUID NOT NULL REFERENCES knowledge_bases(id) ON DELETE CASCADE,
 title TEXT NOT NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT now(), updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
 UNIQUE(tenant_id,id)
);
ALTER TABLE agent_runs ADD CONSTRAINT fk_agent_runs_conversation
 FOREIGN KEY(tenant_id,conversation_id) REFERENCES agent_conversations(tenant_id,id) ON DELETE CASCADE;
CREATE TABLE agent_messages (
 id UUID PRIMARY KEY, tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
 conversation_id UUID NOT NULL REFERENCES agent_conversations(id) ON DELETE CASCADE,
 run_id UUID REFERENCES agent_runs(id) ON DELETE SET NULL,
 role VARCHAR(16) NOT NULL CHECK(role IN ('user','assistant','tool')),
 content TEXT NOT NULL, citations_json JSONB NOT NULL DEFAULT '[]'::jsonb,
 sequence_no INTEGER NOT NULL DEFAULT 0, created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
 UNIQUE(conversation_id,sequence_no)
);
CREATE INDEX idx_agent_messages_conversation ON agent_messages(conversation_id,created_at);
CREATE TABLE agent_run_steps (
 id UUID PRIMARY KEY, tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
 run_id UUID NOT NULL REFERENCES agent_runs(id) ON DELETE CASCADE,
 step_index INTEGER NOT NULL, tool_name VARCHAR(200) NOT NULL, status VARCHAR(24) NOT NULL,
 arguments_json JSONB NOT NULL, result_json JSONB NOT NULL DEFAULT '{}'::jsonb,
 error TEXT NOT NULL DEFAULT '', created_at TIMESTAMPTZ NOT NULL DEFAULT now(), completed_at TIMESTAMPTZ,
 UNIQUE(run_id,step_index)
);

-- The Python checkpoint API uses *_json aliases; the canonical migration fields
-- remain JSONB for other service clients.
ALTER TABLE agent_run_checkpoints ADD COLUMN state_json TEXT;
UPDATE agent_run_checkpoints SET state_json=state::text;
ALTER TABLE agent_tool_executions ADD COLUMN result_json TEXT;
UPDATE agent_tool_executions SET result_json=result::text;
CREATE OR REPLACE FUNCTION ipx_sync_agent_json() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF TG_TABLE_NAME='agent_run_checkpoints' THEN
  IF TG_OP='INSERT' AND NEW.state_json IS NOT NULL THEN NEW.state := NEW.state_json::jsonb;
  ELSIF TG_OP='INSERT' THEN NEW.state_json := NEW.state::text;
  ELSIF NEW.state_json IS DISTINCT FROM OLD.state_json THEN NEW.state := NEW.state_json::jsonb;
  ELSE NEW.state_json := NEW.state::text; END IF;
 ELSE
  IF TG_OP='INSERT' AND NEW.result_json IS NOT NULL THEN NEW.result := NEW.result_json::jsonb;
  ELSIF TG_OP='INSERT' THEN NEW.result_json := NEW.result::text;
  ELSIF NEW.result_json IS DISTINCT FROM OLD.result_json THEN NEW.result := NEW.result_json::jsonb;
  ELSE NEW.result_json := NEW.result::text; END IF;
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER trg_ipx_agent_checkpoint_json BEFORE INSERT OR UPDATE ON agent_run_checkpoints
 FOR EACH ROW EXECUTE FUNCTION ipx_sync_agent_json();
CREATE TRIGGER trg_ipx_agent_tool_result_json BEFORE INSERT OR UPDATE ON agent_tool_executions
 FOR EACH ROW EXECUTE FUNCTION ipx_sync_agent_json();

-- Feishu integration uses tenant mappings and chat bindings; the delivery
-- outbox already exists as V015, while these three operational tables did not.
CREATE TABLE feishu_user_mappings (
 id UUID PRIMARY KEY, tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
 user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE, open_id VARCHAR(160) NOT NULL,
 default_knowledge_base_id UUID REFERENCES knowledge_bases(id) ON DELETE SET NULL,
 enabled BOOLEAN NOT NULL DEFAULT true, created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
 UNIQUE(tenant_id,open_id)
);
CREATE TABLE feishu_chat_bindings (
 id UUID PRIMARY KEY, tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
 chat_id VARCHAR(160) NOT NULL, knowledge_base_id UUID NOT NULL REFERENCES knowledge_bases(id) ON DELETE CASCADE,
 enabled BOOLEAN NOT NULL DEFAULT true, created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
 UNIQUE(tenant_id,chat_id)
);
CREATE TABLE feishu_processed_events (
 event_id VARCHAR(200) PRIMARY KEY, status VARCHAR(24) NOT NULL,
 lease_until BIGINT NOT NULL DEFAULT 0, error TEXT NOT NULL DEFAULT '',
 updated_at TIMESTAMPTZ NOT NULL DEFAULT now(), completed_at TIMESTAMPTZ
);
CREATE TABLE mcp_request_nonces (
 nonce VARCHAR(200) PRIMARY KEY, expires_at BIGINT NOT NULL
);
CREATE TABLE feishu_approval_cards (
 approval_id UUID PRIMARY KEY REFERENCES tool_approvals(id) ON DELETE CASCADE,
 tenant_id UUID NOT NULL REFERENCES tenants(id), approver_open_id VARCHAR(160) NOT NULL,
 message_id VARCHAR(200) NOT NULL, delivered_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Python Workflow code expects text-suffixed JSON columns. Keep canonical JSONB
-- fields for Java/Postgres clients and mirror both directions on writes.
ALTER TABLE workflow_definition_versions ADD COLUMN definition_json TEXT;
UPDATE workflow_definition_versions SET definition_json=definition::text;
ALTER TABLE workflow_runs ADD COLUMN input_json TEXT;
ALTER TABLE workflow_runs ADD COLUMN result_json TEXT;
UPDATE workflow_runs SET input_json=input::text,result_json=result::text;
ALTER TABLE workflow_node_runs ADD COLUMN input_json TEXT;
ALTER TABLE workflow_node_runs ADD COLUMN output_json TEXT;
ALTER TABLE workflow_node_runs ADD COLUMN compensation_json JSONB NOT NULL DEFAULT '{}'::jsonb;
UPDATE workflow_node_runs SET input_json=input::text,output_json=output::text;
CREATE OR REPLACE FUNCTION ipx_sync_workflow_json() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF TG_TABLE_NAME='workflow_definition_versions' THEN
  IF TG_OP='INSERT' AND NEW.definition_json IS NOT NULL THEN NEW.definition := NEW.definition_json::jsonb;
  ELSIF TG_OP='INSERT' THEN NEW.definition_json := NEW.definition::text;
  ELSIF NEW.definition_json IS DISTINCT FROM OLD.definition_json THEN NEW.definition := NEW.definition_json::jsonb;
  ELSE NEW.definition_json := NEW.definition::text; END IF;
 ELSIF TG_TABLE_NAME='workflow_runs' THEN
  IF TG_OP='INSERT' AND NEW.input_json IS NOT NULL THEN NEW.input := NEW.input_json::jsonb;
  ELSIF TG_OP='INSERT' THEN NEW.input_json := NEW.input::text;
  ELSIF NEW.input_json IS DISTINCT FROM OLD.input_json THEN NEW.input := NEW.input_json::jsonb;
  ELSE NEW.input_json := NEW.input::text; END IF;
  IF TG_OP='INSERT' AND NEW.result_json IS NOT NULL THEN NEW.result := NEW.result_json::jsonb;
  ELSIF TG_OP='INSERT' THEN NEW.result_json := NEW.result::text;
  ELSIF NEW.result_json IS DISTINCT FROM OLD.result_json THEN NEW.result := NEW.result_json::jsonb;
  ELSE NEW.result_json := NEW.result::text; END IF;
 ELSE
  IF TG_OP='INSERT' AND NEW.input_json IS NOT NULL THEN NEW.input := NEW.input_json::jsonb;
  ELSIF TG_OP='INSERT' THEN NEW.input_json := NEW.input::text;
  ELSIF NEW.input_json IS DISTINCT FROM OLD.input_json THEN NEW.input := NEW.input_json::jsonb;
  ELSE NEW.input_json := NEW.input::text; END IF;
  IF TG_OP='INSERT' AND NEW.output_json IS NOT NULL THEN NEW.output := NEW.output_json::jsonb;
  ELSIF TG_OP='INSERT' THEN NEW.output_json := NEW.output::text;
  ELSIF NEW.output_json IS DISTINCT FROM OLD.output_json THEN NEW.output := NEW.output_json::jsonb;
  ELSE NEW.output_json := NEW.output::text; END IF;
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER trg_ipx_workflow_version_json BEFORE INSERT OR UPDATE ON workflow_definition_versions
 FOR EACH ROW EXECUTE FUNCTION ipx_sync_workflow_json();
CREATE TRIGGER trg_ipx_workflow_run_json BEFORE INSERT OR UPDATE ON workflow_runs
 FOR EACH ROW EXECUTE FUNCTION ipx_sync_workflow_json();
CREATE TRIGGER trg_ipx_workflow_node_json BEFORE INSERT OR UPDATE ON workflow_node_runs
 FOR EACH ROW EXECUTE FUNCTION ipx_sync_workflow_json();

-- Apply the same forced tenant policy to newly added tenant-owned records.
DO $$ DECLARE t TEXT; BEGIN
 FOREACH t IN ARRAY ARRAY['agent_conversations','agent_messages','agent_run_steps','feishu_user_mappings','feishu_chat_bindings','feishu_approval_cards'] LOOP
  EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY',t);
  EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY',t);
  EXECUTE format('CREATE POLICY tenant_isolation ON %I USING (tenant_id = nullif(current_setting(''app.tenant_id'',true),'''')::uuid) WITH CHECK (tenant_id = nullif(current_setting(''app.tenant_id'',true),'''')::uuid)',t);
 END LOOP;
END $$;

CREATE INDEX idx_feishu_user_mapping_open ON feishu_user_mappings(open_id,enabled);
CREATE INDEX idx_feishu_chat_binding_chat ON feishu_chat_bindings(chat_id,enabled);

-- Trusted Feishu workers need to resolve an unscoped external Open ID to one
-- tenant before they can set RLS context. Expose only the minimum records.
CREATE OR REPLACE FUNCTION ipx_feishu_resolve_scope(p_open_id TEXT,p_chat_id TEXT,p_is_group BOOLEAN)
RETURNS TABLE(tenant_id UUID,user_id UUID,knowledge_base_id UUID)
LANGUAGE sql SECURITY DEFINER SET search_path=public AS $$
 SELECT m.tenant_id,m.user_id,
        CASE WHEN p_is_group THEN c.knowledge_base_id ELSE m.default_knowledge_base_id END
 FROM feishu_user_mappings m
 LEFT JOIN feishu_chat_bindings c ON c.tenant_id=m.tenant_id AND c.chat_id=p_chat_id AND c.enabled
 JOIN knowledge_bases k ON k.tenant_id=m.tenant_id
      AND k.id=CASE WHEN p_is_group THEN c.knowledge_base_id ELSE m.default_knowledge_base_id END
 WHERE m.open_id=p_open_id AND m.enabled AND
       (NOT p_is_group OR c.knowledge_base_id IS NOT NULL)
 LIMIT 1
$$;
CREATE OR REPLACE FUNCTION ipx_feishu_approval_identity(p_open_id TEXT,p_approval_id UUID)
RETURNS TABLE(tenant_id UUID,user_id UUID)
LANGUAGE sql SECURITY DEFINER SET search_path=public AS $$
 SELECT a.tenant_id,m.user_id
 FROM tool_approvals a
 JOIN feishu_approval_cards c ON c.approval_id=a.id AND c.tenant_id=a.tenant_id
 JOIN feishu_user_mappings m ON m.tenant_id=a.tenant_id AND m.open_id=p_open_id AND m.enabled
 WHERE a.id=p_approval_id AND a.status='pending' AND c.approver_open_id=p_open_id
   AND m.user_id=a.approver_user_id
 LIMIT 1
$$;
CREATE OR REPLACE FUNCTION ipx_feishu_pending_approval_cards()
RETURNS TABLE(id UUID,tenant_id UUID,expires_at TIMESTAMPTZ,tool_name TEXT,arguments_json JSONB,risk_level TEXT,open_id TEXT)
LANGUAGE sql SECURITY DEFINER SET search_path=public AS $$
 SELECT a.id,a.tenant_id,a.expires_at,e.tool_name,e.arguments_json,t.risk_level,m.open_id
 FROM tool_approvals a
 JOIN tool_executions e ON e.id=a.execution_id AND e.tenant_id=a.tenant_id
 JOIN tool_definitions t ON t.id=e.tool_id AND t.tenant_id=a.tenant_id
 JOIN feishu_user_mappings m ON m.tenant_id=a.tenant_id AND m.user_id=a.approver_user_id AND m.enabled
 LEFT JOIN feishu_approval_cards c ON c.approval_id=a.id
 WHERE a.status='pending' AND c.approval_id IS NULL
 ORDER BY a.created_at LIMIT 20
$$;
GRANT EXECUTE ON FUNCTION ipx_feishu_resolve_scope(TEXT,TEXT,BOOLEAN) TO ipx_app;
GRANT EXECUTE ON FUNCTION ipx_feishu_approval_identity(TEXT,UUID) TO ipx_app;
GRANT EXECUTE ON FUNCTION ipx_feishu_pending_approval_cards() TO ipx_app;
