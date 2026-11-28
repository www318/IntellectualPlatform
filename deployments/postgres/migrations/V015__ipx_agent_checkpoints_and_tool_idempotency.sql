-- WP11.10 durable run checkpoints and one claim per tool call.
CREATE TABLE agent_run_checkpoints (
 tenant_id UUID NOT NULL REFERENCES tenants(id),
 run_id UUID NOT NULL,
 checkpoint_key VARCHAR(160) NOT NULL,
 checkpoint_type VARCHAR(40) NOT NULL,
 state JSONB NOT NULL,
 updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
 PRIMARY KEY(tenant_id,run_id,checkpoint_key),
 FOREIGN KEY(tenant_id,run_id) REFERENCES agent_runs(tenant_id,id) ON DELETE CASCADE
);
CREATE TABLE agent_tool_executions (
 id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
 tenant_id UUID NOT NULL REFERENCES tenants(id),
 run_id UUID NOT NULL,
 idempotency_key CHAR(64) NOT NULL,
 tool_call_id VARCHAR(160) NOT NULL,
 tool_name VARCHAR(200) NOT NULL,
 arguments_sha256 CHAR(64) NOT NULL,
 status VARCHAR(20) NOT NULL CHECK(status IN ('STARTED','SUCCEEDED','UNCERTAIN')),
 attempt_count INTEGER NOT NULL DEFAULT 1,
 result JSONB NOT NULL DEFAULT '{}'::jsonb,
 error VARCHAR(1000) NOT NULL DEFAULT '',
 created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
 updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
 UNIQUE(tenant_id,idempotency_key),
 UNIQUE(tenant_id,run_id,tool_call_id),
 FOREIGN KEY(tenant_id,run_id) REFERENCES agent_runs(tenant_id,id) ON DELETE CASCADE
);
CREATE INDEX idx_agent_tool_executions_run ON agent_tool_executions(tenant_id,run_id);
CREATE TABLE feishu_message_deliveries (
 event_id VARCHAR(160) PRIMARY KEY,
 tenant_id UUID NOT NULL REFERENCES tenants(id),
 message_id VARCHAR(160) NOT NULL,
 request_uuid VARCHAR(64) NOT NULL UNIQUE,
 status VARCHAR(20) NOT NULL CHECK(status IN ('STARTED','SENT','UNCERTAIN')),
 error VARCHAR(1000) NOT NULL DEFAULT '',
 created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
 updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
DO $$ DECLARE t TEXT; BEGIN FOREACH t IN ARRAY ARRAY['agent_run_checkpoints','agent_tool_executions','feishu_message_deliveries'] LOOP
 EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY',t);
 EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY',t);
 EXECUTE format('CREATE POLICY tenant_isolation ON %I USING (tenant_id = nullif(current_setting(''app.tenant_id'',true),'''')::uuid) WITH CHECK (tenant_id = nullif(current_setting(''app.tenant_id'',true),'''')::uuid)',t);
 END LOOP; END $$;
