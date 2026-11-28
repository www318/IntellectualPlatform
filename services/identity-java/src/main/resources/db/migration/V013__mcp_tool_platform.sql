-- WP11.4: MCP tool platform in PostgreSQL.
--
-- The Java Identity service becomes the authoritative registry for enterprise
-- tools. Tool *definitions* live here; tool *implementations* stay in the
-- MCP servers the endpoints point at, which may be written in any language.
--
-- Design rule carried over from the Python adapter: a credential is referenced
-- through an environment variable name, never stored as a secret value.
CREATE TABLE mcp_servers (
 id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
 tenant_id UUID NOT NULL REFERENCES tenants(id),
 name VARCHAR(128) NOT NULL,
 endpoint_url VARCHAR(2048) NOT NULL,
 auth_env VARCHAR(160) NOT NULL DEFAULT '',
 protocol_version VARCHAR(32) NOT NULL DEFAULT '2025-11-25',
 status VARCHAR(24) NOT NULL DEFAULT 'active',
 created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
 UNIQUE(tenant_id,name), UNIQUE(tenant_id,id)
);
CREATE INDEX idx_mcp_servers_tenant ON mcp_servers(tenant_id);

CREATE TABLE tool_definitions (
 id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
 tenant_id UUID NOT NULL REFERENCES tenants(id),
 name VARCHAR(200) NOT NULL,
 version VARCHAR(32) NOT NULL,
 description VARCHAR(1000) NOT NULL DEFAULT '',
 input_schema_json JSONB NOT NULL,
 transport VARCHAR(16) NOT NULL CHECK(transport IN ('builtin','mcp')),
 server_id UUID REFERENCES mcp_servers(id) ON DELETE CASCADE,
 remote_name VARCHAR(200) NOT NULL DEFAULT '',
 execution_mode VARCHAR(16) NOT NULL DEFAULT 'REMOTE' CHECK(execution_mode IN ('REMOTE','BUILTIN')),
 risk_level VARCHAR(16) NOT NULL DEFAULT 'HIGH' CHECK(risk_level IN ('LOW','MEDIUM','HIGH','CRITICAL')),
 enabled BOOLEAN NOT NULL DEFAULT true,
 timeout_ms INTEGER NOT NULL DEFAULT 30000,
 created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
 UNIQUE(tenant_id,name,version), UNIQUE(tenant_id,id)
);
CREATE INDEX idx_tool_definitions_tenant ON tool_definitions(tenant_id,name);
CREATE INDEX idx_tool_definitions_server ON tool_definitions(server_id);

-- Agents and runs are prerequisites of the tool platform: a tool is bound to
-- an Agent, and an execution belongs to a run.
CREATE TABLE agent_definitions (
 id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
 tenant_id UUID NOT NULL REFERENCES tenants(id),
 created_by UUID REFERENCES users(id) ON DELETE SET NULL,
 name VARCHAR(200) NOT NULL,
 description VARCHAR(1000) NOT NULL DEFAULT '',
 status VARCHAR(24) NOT NULL DEFAULT 'active',
 max_steps INTEGER NOT NULL DEFAULT 8,
 created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
 UNIQUE(tenant_id,name), UNIQUE(tenant_id,id)
);
CREATE INDEX idx_agent_definitions_tenant ON agent_definitions(tenant_id);

CREATE TABLE agent_runs (
 id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
 tenant_id UUID NOT NULL REFERENCES tenants(id),
 user_id UUID REFERENCES users(id) ON DELETE SET NULL,
 agent_id UUID REFERENCES agent_definitions(id) ON DELETE SET NULL,
 knowledge_base_id UUID REFERENCES knowledge_bases(id) ON DELETE SET NULL,
 question TEXT NOT NULL,
 status VARCHAR(24) NOT NULL,
 answer TEXT NOT NULL DEFAULT '',
 error VARCHAR(1000) NOT NULL DEFAULT '',
 created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
 updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
 UNIQUE(tenant_id,id)
);
CREATE INDEX idx_agent_runs_tenant_time ON agent_runs(tenant_id,created_at DESC);

CREATE TABLE agent_tool_bindings (
 id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
 tenant_id UUID NOT NULL REFERENCES tenants(id),
 agent_id UUID NOT NULL,
 tool_id UUID NOT NULL,
 enabled BOOLEAN NOT NULL DEFAULT true,
 requires_approval BOOLEAN NOT NULL DEFAULT false,
 created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
 UNIQUE(agent_id,tool_id), UNIQUE(tenant_id,id),
 FOREIGN KEY(tenant_id,agent_id) REFERENCES agent_definitions(tenant_id,id) ON DELETE CASCADE,
 FOREIGN KEY(tenant_id,tool_id) REFERENCES tool_definitions(tenant_id,id) ON DELETE CASCADE
);
CREATE INDEX idx_agent_tool_bindings_tenant ON agent_tool_bindings(tenant_id,agent_id);

CREATE TABLE tool_executions (
 id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
 tenant_id UUID NOT NULL REFERENCES tenants(id),
 agent_id UUID REFERENCES agent_definitions(id) ON DELETE SET NULL,
 run_id UUID REFERENCES agent_runs(id) ON DELETE SET NULL,
 tool_id UUID REFERENCES tool_definitions(id) ON DELETE SET NULL,
 requested_by UUID REFERENCES users(id) ON DELETE SET NULL,
 tool_name VARCHAR(200) NOT NULL,
 status VARCHAR(24) NOT NULL,
 tool_version VARCHAR(32) NOT NULL DEFAULT '',
 endpoint_url VARCHAR(2048) NOT NULL DEFAULT '',
 arguments_json JSONB NOT NULL,
 result_json JSONB NOT NULL DEFAULT '{}'::jsonb,
 error VARCHAR(1000) NOT NULL DEFAULT '',
 duration_ms INTEGER NOT NULL DEFAULT 0,
 created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
 completed_at TIMESTAMPTZ,
 UNIQUE(tenant_id,id)
);
CREATE INDEX idx_tool_executions_tenant_time ON tool_executions(tenant_id,created_at DESC);

CREATE TABLE tool_approvals (
 id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
 tenant_id UUID NOT NULL REFERENCES tenants(id),
 execution_id UUID NOT NULL UNIQUE,
 requested_by UUID NOT NULL REFERENCES users(id),
 resolved_by UUID REFERENCES users(id),
 approver_user_id UUID REFERENCES users(id),
 status VARCHAR(24) NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','approved','rejected','expired')),
 reason VARCHAR(1000) NOT NULL DEFAULT '',
 expires_at TIMESTAMPTZ NOT NULL,
 arguments_sha256 CHAR(64) NOT NULL DEFAULT '',
 created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
 resolved_at TIMESTAMPTZ,
 FOREIGN KEY(tenant_id,execution_id) REFERENCES tool_executions(tenant_id,id) ON DELETE CASCADE
);
CREATE INDEX idx_tool_approvals_tenant_status ON tool_approvals(tenant_id,status,created_at DESC);

INSERT INTO permissions(code,description) VALUES
 ('tool:manage','Register enterprise tools and manage tool bindings'),
 ('tool:invoke','Execute registered enterprise tools')
ON CONFLICT(code) DO NOTHING;
INSERT INTO role_permissions(role_id,permission_id)
 SELECT r.id,p.id FROM roles r CROSS JOIN permissions p WHERE r.is_system AND p.code IN ('tool:manage','tool:invoke')
 ON CONFLICT DO NOTHING;

DO $$ DECLARE t TEXT; BEGIN FOREACH t IN ARRAY ARRAY['agent_definitions','agent_runs','mcp_servers','tool_definitions','agent_tool_bindings','tool_executions','tool_approvals'] LOOP
 EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY',t);
 EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY',t);
 EXECUTE format('CREATE POLICY tenant_isolation ON %I USING (tenant_id = nullif(current_setting(''app.tenant_id'',true),'''')::uuid) WITH CHECK (tenant_id = nullif(current_setting(''app.tenant_id'',true),'''')::uuid)',t);
 END LOOP; END $$;
