CREATE TABLE feishu_user_bindings (
 id UUID PRIMARY KEY DEFAULT gen_random_uuid(), tenant_id UUID NOT NULL REFERENCES tenants(id),
 app_id VARCHAR(128) NOT NULL, open_id VARCHAR(160) NOT NULL,
 user_id UUID NOT NULL, agent_id UUID NOT NULL, enabled BOOLEAN NOT NULL DEFAULT true,
 created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
 UNIQUE(app_id,open_id), UNIQUE(tenant_id,id),
 FOREIGN KEY(tenant_id,user_id) REFERENCES users(tenant_id,id) ON DELETE CASCADE
);
CREATE INDEX idx_feishu_bindings_tenant ON feishu_user_bindings(tenant_id,user_id);
CREATE TABLE feishu_inbox_events (
 event_id VARCHAR(160) PRIMARY KEY, tenant_id UUID NOT NULL REFERENCES tenants(id),
 binding_id UUID NOT NULL, status VARCHAR(24) NOT NULL DEFAULT 'received',
 source_event_id VARCHAR(160) NOT NULL UNIQUE, received_at TIMESTAMPTZ NOT NULL DEFAULT now(),
 processed_at TIMESTAMPTZ, FOREIGN KEY(tenant_id,binding_id) REFERENCES feishu_user_bindings(tenant_id,id)
);
CREATE TABLE feishu_outbox_events (
 id UUID PRIMARY KEY DEFAULT gen_random_uuid(), tenant_id UUID NOT NULL REFERENCES tenants(id),
 inbox_event_id VARCHAR(160) NOT NULL UNIQUE REFERENCES feishu_inbox_events(event_id),
 topic VARCHAR(128) NOT NULL DEFAULT 'ipx.agent.run', payload JSONB NOT NULL,
 published_at TIMESTAMPTZ, created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
INSERT INTO permissions(code,description) VALUES ('agent:manage','Manage tenant agents and Feishu bindings') ON CONFLICT(code) DO NOTHING;
INSERT INTO role_permissions(role_id,permission_id)
 SELECT r.id,p.id FROM roles r CROSS JOIN permissions p WHERE r.is_system AND p.code='agent:manage' ON CONFLICT DO NOTHING;
DO $$ DECLARE t TEXT; BEGIN FOREACH t IN ARRAY ARRAY['feishu_user_bindings','feishu_inbox_events','feishu_outbox_events'] LOOP
 EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY',t);
 EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY',t);
 EXECUTE format('CREATE POLICY tenant_isolation ON %I USING (tenant_id = nullif(current_setting(''app.tenant_id'',true),'''')::uuid) WITH CHECK (tenant_id = nullif(current_setting(''app.tenant_id'',true),'''')::uuid)',t);
 END LOOP; END $$;
