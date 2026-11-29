-- IPX 多 Agent 团队（v1）：Supervisor 分解目标，成员在受限子运行中执行。
-- 只新增团队配置、团队运行与任务台账；子运行仍然落在 agent_runs，便于沿用现有审计与权限。

CREATE TABLE IF NOT EXISTS agent_teams (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    name VARCHAR(120) NOT NULL,
    description VARCHAR(500) NOT NULL DEFAULT '',
    supervisor_agent_id UUID,
    max_parallel INTEGER NOT NULL DEFAULT 3,
    max_tasks INTEGER NOT NULL DEFAULT 6,
    created_by UUID,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE(tenant_id, name),
    UNIQUE(tenant_id, id),
    FOREIGN KEY(tenant_id, supervisor_agent_id) REFERENCES agent_definitions(tenant_id, id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS agent_team_members (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    team_id UUID NOT NULL,
    agent_id UUID NOT NULL,
    role VARCHAR(40) NOT NULL DEFAULT 'member',
    ordinal INTEGER NOT NULL DEFAULT 0,
    enabled BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE(team_id, agent_id),
    UNIQUE(tenant_id, id),
    FOREIGN KEY(tenant_id, team_id) REFERENCES agent_teams(tenant_id, id) ON DELETE CASCADE,
    FOREIGN KEY(tenant_id, agent_id) REFERENCES agent_definitions(tenant_id, id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS agent_team_runs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    team_id UUID NOT NULL,
    knowledge_base_id UUID NOT NULL REFERENCES knowledge_bases(id) ON DELETE CASCADE,
    objective TEXT NOT NULL,
    status VARCHAR(24) NOT NULL DEFAULT 'RUNNING',
    supervisor_run_id UUID,
    final_answer TEXT NOT NULL DEFAULT '',
    error VARCHAR(1000) NOT NULL DEFAULT '',
    created_by UUID,
    started_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    completed_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE(tenant_id, id),
    FOREIGN KEY(tenant_id, team_id) REFERENCES agent_teams(tenant_id, id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS agent_team_tasks (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    team_run_id UUID NOT NULL,
    task_key VARCHAR(64) NOT NULL,
    title VARCHAR(200) NOT NULL DEFAULT '',
    instruction TEXT NOT NULL,
    agent_id UUID,
    depends_on JSONB NOT NULL DEFAULT '[]'::jsonb,
    status VARCHAR(24) NOT NULL DEFAULT 'PENDING',
    child_run_id UUID,
    result_summary TEXT NOT NULL DEFAULT '',
    error VARCHAR(1000) NOT NULL DEFAULT '',
    started_at TIMESTAMPTZ,
    completed_at TIMESTAMPTZ,
    UNIQUE(team_run_id, task_key),
    FOREIGN KEY(tenant_id, team_run_id) REFERENCES agent_team_runs(tenant_id, id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_agent_team_runs_tenant_time ON agent_team_runs(tenant_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_agent_team_tasks_run ON agent_team_tasks(team_run_id, task_key);

ALTER TABLE agent_teams ENABLE ROW LEVEL SECURITY;
ALTER TABLE agent_teams FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_isolation ON agent_teams;
CREATE POLICY tenant_isolation ON agent_teams
    USING (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid);

ALTER TABLE agent_team_members ENABLE ROW LEVEL SECURITY;
ALTER TABLE agent_team_members FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_isolation ON agent_team_members;
CREATE POLICY tenant_isolation ON agent_team_members
    USING (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid);

ALTER TABLE agent_team_runs ENABLE ROW LEVEL SECURITY;
ALTER TABLE agent_team_runs FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_isolation ON agent_team_runs;
CREATE POLICY tenant_isolation ON agent_team_runs
    USING (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid);

ALTER TABLE agent_team_tasks ENABLE ROW LEVEL SECURITY;
ALTER TABLE agent_team_tasks FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_isolation ON agent_team_tasks;
CREATE POLICY tenant_isolation ON agent_team_tasks
    USING (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid);

GRANT SELECT, INSERT, UPDATE, DELETE ON agent_teams TO ipx_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON agent_team_members TO ipx_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON agent_team_runs TO ipx_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON agent_team_tasks TO ipx_app;
