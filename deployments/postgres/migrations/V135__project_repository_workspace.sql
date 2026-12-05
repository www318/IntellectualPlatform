-- 项目 ↔ 代码仓库 ↔ 设备工作区（E2E-04a）
--
-- 目标：让 Project 代表一个真实代码项目，而不是只有名称/描述的分组。
-- 两个概念必须分开：
--   * project_repositories：代码仓库的跨设备逻辑身份（remote URL / 本地 Git）。
--   * project_workspaces：某台设备上经过用户授权的本地目录。
-- 本地绝对路径只存在于设备级 workspace 行，不能当作跨设备共享的仓库身份。
--
-- 安全：两张表都启用 RLS，并在 API 层做 tenant → project → repository → workspace
-- 逐级归属校验；路径合法性由桌面端 Tauri 在绑定前完成 canonicalize 与 Git 校验。

CREATE TABLE IF NOT EXISTS project_repositories (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    project_id UUID NOT NULL,
    provider VARCHAR(32) NOT NULL DEFAULT 'local_git',
    repository_url TEXT,
    repository_identity VARCHAR(512) NOT NULL,
    default_branch VARCHAR(200) NOT NULL DEFAULT 'main',
    status VARCHAR(16) NOT NULL DEFAULT 'active',
    created_by UUID,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE(tenant_id, id),
    UNIQUE(tenant_id, project_id),
    UNIQUE(tenant_id, project_id, id),
    FOREIGN KEY(tenant_id, project_id) REFERENCES projects(tenant_id, id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_project_repositories_tenant_identity
    ON project_repositories(tenant_id, repository_identity);

CREATE TABLE IF NOT EXISTS project_workspaces (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    project_id UUID NOT NULL,
    repository_id UUID NOT NULL,
    device_id VARCHAR(128) NOT NULL,
    local_path TEXT NOT NULL,
    git_root TEXT NOT NULL,
    branch VARCHAR(200),
    status VARCHAR(16) NOT NULL DEFAULT 'active',
    last_verified_at TIMESTAMPTZ,
    created_by UUID,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE(tenant_id, id),
    UNIQUE(tenant_id, project_id, device_id),
    FOREIGN KEY(tenant_id, project_id) REFERENCES projects(tenant_id, id) ON DELETE CASCADE,
    FOREIGN KEY(tenant_id, project_id, repository_id)
        REFERENCES project_repositories(tenant_id, project_id, id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_project_workspaces_tenant_project
    ON project_workspaces(tenant_id, project_id, last_verified_at DESC);

-- 运行上下文：创建 Run / Team Run 时记录当时实际使用的仓库与设备工作区。
-- 只保存标识，不复制路径；workspace 被解除后历史运行仍可通过 ID 追溯。
ALTER TABLE execution_runs ADD COLUMN IF NOT EXISTS repository_id UUID;
ALTER TABLE execution_runs ADD COLUMN IF NOT EXISTS workspace_id UUID;
CREATE INDEX IF NOT EXISTS idx_execution_runs_repository
    ON execution_runs(tenant_id, repository_id) WHERE repository_id IS NOT NULL;

ALTER TABLE agent_team_runs ADD COLUMN IF NOT EXISTS repository_id UUID;
ALTER TABLE agent_team_runs ADD COLUMN IF NOT EXISTS workspace_id UUID;
ALTER TABLE agent_team_runs ADD COLUMN IF NOT EXISTS project_id UUID;
ALTER TABLE agent_team_runs ADD COLUMN IF NOT EXISTS task_id UUID;
CREATE INDEX IF NOT EXISTS idx_agent_team_runs_repository
    ON agent_team_runs(tenant_id, repository_id) WHERE repository_id IS NOT NULL;

-- RLS：与 V001 的既有表保持同一策略表达式；应用使用非 superuser 连接以强制生效。
DO $$
DECLARE t TEXT;
BEGIN
  FOREACH t IN ARRAY ARRAY['project_repositories','project_workspaces'] LOOP
    EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
    EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', t);
    EXECUTE format(
      'CREATE POLICY tenant_isolation ON %I USING (tenant_id = nullif(current_setting(''app.tenant_id'',true),'''')::uuid) WITH CHECK (tenant_id = nullif(current_setting(''app.tenant_id'',true),'''')::uuid)',
      t
    );
  END LOOP;
END $$;

GRANT SELECT, INSERT, UPDATE, DELETE ON project_repositories, project_workspaces TO ipx_app;
