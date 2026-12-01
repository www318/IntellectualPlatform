-- V047：Workspace 项目、Harness/模型注册、Agent 版本与统一执行索引。
--
-- 只新增表，不删除、不改名现有表；历史 Run 的回填与双写由应用层分阶段完成。

-- ---------------------------------------------------------------------------
-- projects
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS projects (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    name VARCHAR(160) NOT NULL,
    slug VARCHAR(80) NOT NULL,
    description VARCHAR(1000) NOT NULL DEFAULT '',
    status VARCHAR(16) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'archived')),
    created_by UUID,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE(tenant_id, slug),
    UNIQUE(tenant_id, id)
);
CREATE INDEX IF NOT EXISTS idx_projects_tenant_status ON projects(tenant_id, status, updated_at DESC);

-- ---------------------------------------------------------------------------
-- model providers / profiles
-- 凭证只存引用（环境变量名或 secret manager key），不存明文。
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS model_providers (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    name VARCHAR(120) NOT NULL,
    kind VARCHAR(32) NOT NULL DEFAULT 'openai-compatible',
    base_url VARCHAR(1024) NOT NULL DEFAULT '',
    auth_ref VARCHAR(200) NOT NULL DEFAULT '',
    status VARCHAR(16) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'disabled')),
    created_by UUID,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE(tenant_id, name),
    UNIQUE(tenant_id, id)
);

CREATE TABLE IF NOT EXISTS model_profiles (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    provider_id UUID NOT NULL,
    name VARCHAR(120) NOT NULL,
    model VARCHAR(160) NOT NULL,
    params_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    context_window INTEGER NOT NULL DEFAULT 0,
    enabled BOOLEAN NOT NULL DEFAULT true,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE(tenant_id, name),
    UNIQUE(tenant_id, id),
    FOREIGN KEY(tenant_id, provider_id) REFERENCES model_providers(tenant_id, id) ON DELETE CASCADE
);

-- ---------------------------------------------------------------------------
-- harness registry
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS harnesses (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    name VARCHAR(120) NOT NULL,
    kind VARCHAR(40) NOT NULL,
    version VARCHAR(32) NOT NULL DEFAULT '1',
    description VARCHAR(1000) NOT NULL DEFAULT '',
    default_model_profile_id UUID,
    config_schema_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    enabled BOOLEAN NOT NULL DEFAULT true,
    created_by UUID,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE(tenant_id, name, version),
    UNIQUE(tenant_id, id),
    FOREIGN KEY(tenant_id, default_model_profile_id)
        REFERENCES model_profiles(tenant_id, id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS harness_capabilities (
    tenant_id UUID NOT NULL,
    harness_id UUID NOT NULL,
    capability VARCHAR(80) NOT NULL,
    enabled BOOLEAN NOT NULL DEFAULT true,
    PRIMARY KEY(harness_id, capability),
    FOREIGN KEY(tenant_id, harness_id) REFERENCES harnesses(tenant_id, id) ON DELETE CASCADE
);

-- ---------------------------------------------------------------------------
-- immutable agent versions
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS agent_versions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    agent_id UUID NOT NULL,
    version INTEGER NOT NULL,
    name VARCHAR(200) NOT NULL,
    description VARCHAR(1000) NOT NULL DEFAULT '',
    system_prompt TEXT NOT NULL DEFAULT '',
    model_profile_id UUID,
    harness_id UUID,
    tool_ids_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    policy_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_by UUID,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE(tenant_id, agent_id, version),
    UNIQUE(tenant_id, id),
    FOREIGN KEY(tenant_id, agent_id) REFERENCES agent_definitions(tenant_id, id) ON DELETE CASCADE,
    FOREIGN KEY(tenant_id, model_profile_id) REFERENCES model_profiles(tenant_id, id) ON DELETE SET NULL,
    FOREIGN KEY(tenant_id, harness_id) REFERENCES harnesses(tenant_id, id) ON DELETE SET NULL
);

-- ---------------------------------------------------------------------------
-- unified run index
-- id 与子类型 run id 相同；子表保持为明细。
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS execution_runs (
    id UUID PRIMARY KEY,
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    project_id UUID,
    kind VARCHAR(24) NOT NULL
        CHECK (kind IN ('agent', 'workflow', 'team', 'collaboration', 'autonomy')),
    status VARCHAR(24) NOT NULL,
    subject_id UUID NOT NULL,
    parent_run_id UUID,
    trace_id VARCHAR(64) NOT NULL DEFAULT '',
    created_by UUID,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    started_at TIMESTAMPTZ,
    completed_at TIMESTAMPTZ,
    next_sequence BIGINT NOT NULL DEFAULT 0,
    total_prompt_tokens BIGINT NOT NULL DEFAULT 0,
    total_completion_tokens BIGINT NOT NULL DEFAULT 0,
    total_cost_usd NUMERIC(18, 8) NOT NULL DEFAULT 0,
    UNIQUE(tenant_id, id),
    UNIQUE(tenant_id, kind, subject_id),
    FOREIGN KEY(tenant_id, project_id) REFERENCES projects(tenant_id, id) ON DELETE SET NULL
);
CREATE INDEX IF NOT EXISTS idx_execution_runs_tenant_time
    ON execution_runs(tenant_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_execution_runs_project
    ON execution_runs(tenant_id, project_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_execution_runs_status
    ON execution_runs(tenant_id, status) WHERE status IN ('queued', 'running', 'waiting_approval');

-- 回填（评审后再执行）：
-- INSERT INTO execution_runs(id, tenant_id, kind, status, subject_id, created_by, created_at)
-- SELECT id, tenant_id, 'agent', status, id, user_id, created_at FROM agent_runs
-- ON CONFLICT DO NOTHING;
-- workflow / team / collaboration 同理；project_id 先留空。

DO $$ DECLARE t TEXT; BEGIN
  FOREACH t IN ARRAY ARRAY[
    'projects', 'model_providers', 'model_profiles', 'harnesses',
    'harness_capabilities', 'agent_versions', 'execution_runs'
  ] LOOP
    EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
    EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', t);
    EXECUTE format('DROP POLICY IF EXISTS tenant_isolation ON %I', t);
    EXECUTE format(
      'CREATE POLICY tenant_isolation ON %I USING '
      '(tenant_id = nullif(current_setting(''app.tenant_id'', true), '''')::uuid) '
      'WITH CHECK (tenant_id = nullif(current_setting(''app.tenant_id'', true), '''')::uuid)',
      t
    );
    EXECUTE format('GRANT SELECT, INSERT, UPDATE, DELETE ON %I TO ipx_app', t);
  END LOOP;
END $$;
