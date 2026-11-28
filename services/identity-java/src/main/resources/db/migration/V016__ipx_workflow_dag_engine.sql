CREATE TABLE workflow_definitions (
 id UUID PRIMARY KEY DEFAULT gen_random_uuid(), tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
 name VARCHAR(160) NOT NULL, description VARCHAR(1000) NOT NULL DEFAULT '', active_version INTEGER NOT NULL DEFAULT 0,
 created_by UUID REFERENCES users(id), created_at TIMESTAMPTZ NOT NULL DEFAULT now(), updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
 UNIQUE(tenant_id,name), UNIQUE(tenant_id,id)
);
CREATE TABLE workflow_definition_versions (
 id UUID PRIMARY KEY DEFAULT gen_random_uuid(), tenant_id UUID NOT NULL REFERENCES tenants(id), workflow_id UUID NOT NULL,
 version INTEGER NOT NULL, definition JSONB NOT NULL, definition_sha256 CHAR(64) NOT NULL,
 status VARCHAR(24) NOT NULL DEFAULT 'published', created_by UUID REFERENCES users(id), created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
 UNIQUE(tenant_id,workflow_id,version), UNIQUE(tenant_id,id),
 FOREIGN KEY(tenant_id,workflow_id) REFERENCES workflow_definitions(tenant_id,id) ON DELETE CASCADE
);
CREATE TABLE workflow_runs (
 id UUID PRIMARY KEY DEFAULT gen_random_uuid(), tenant_id UUID NOT NULL REFERENCES tenants(id), workflow_id UUID NOT NULL,
 version_id UUID NOT NULL, version INTEGER NOT NULL, started_by UUID REFERENCES users(id), temporal_workflow_id VARCHAR(200) NOT NULL UNIQUE,
 status VARCHAR(24) NOT NULL, input JSONB NOT NULL DEFAULT '{}'::jsonb, result JSONB NOT NULL DEFAULT '{}'::jsonb,
 error VARCHAR(1000) NOT NULL DEFAULT '', created_at TIMESTAMPTZ NOT NULL DEFAULT now(), started_at TIMESTAMPTZ, completed_at TIMESTAMPTZ,
 FOREIGN KEY(tenant_id,workflow_id) REFERENCES workflow_definitions(tenant_id,id),
 FOREIGN KEY(tenant_id,version_id) REFERENCES workflow_definition_versions(tenant_id,id), UNIQUE(tenant_id,id)
);
CREATE TABLE workflow_node_runs (
 id UUID PRIMARY KEY DEFAULT gen_random_uuid(), tenant_id UUID NOT NULL, workflow_run_id UUID NOT NULL,
 node_id VARCHAR(128) NOT NULL, node_type VARCHAR(32) NOT NULL, status VARCHAR(24) NOT NULL,
 input JSONB NOT NULL DEFAULT '{}'::jsonb, output JSONB NOT NULL DEFAULT '{}'::jsonb, error VARCHAR(1000) NOT NULL DEFAULT '',
 attempt_count INTEGER NOT NULL DEFAULT 0, started_at TIMESTAMPTZ, completed_at TIMESTAMPTZ,
 UNIQUE(workflow_run_id,node_id), FOREIGN KEY(tenant_id,workflow_run_id) REFERENCES workflow_runs(tenant_id,id) ON DELETE CASCADE
);
DO $$ DECLARE t TEXT; BEGIN FOREACH t IN ARRAY ARRAY['workflow_definitions','workflow_definition_versions','workflow_runs','workflow_node_runs'] LOOP
 EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY',t);
 EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY',t);
 EXECUTE format('CREATE POLICY tenant_isolation ON %I USING (tenant_id = nullif(current_setting(''app.tenant_id'',true),'''')::uuid) WITH CHECK (tenant_id = nullif(current_setting(''app.tenant_id'',true),'''')::uuid)',t);
 END LOOP; END $$;
