-- V055：Project/Task 域。
--
-- Project 已在 V047 建立（薄聚合根）。本迁移补齐成员、任务、任务依赖与
-- Agent 分配，并把 execution_runs 接到任务上，形成
-- 「Project → Task → Execution」的闭环。
--
-- 只新增表、只加可空列，不删除、不改名现有表。身份以 Python auth 的
-- ``users`` 为唯一权威，member/owner 外键一律指向 users(tenant_id, id)。

-- ---------------------------------------------------------------------------
-- projects.owner_id：冗余的快速访问字段；权威成员关系在 project_members。
-- ---------------------------------------------------------------------------
ALTER TABLE projects ADD COLUMN IF NOT EXISTS owner_id UUID;
DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname='fk_projects_owner') THEN
    ALTER TABLE projects ADD CONSTRAINT fk_projects_owner
      FOREIGN KEY(tenant_id, owner_id) REFERENCES users(tenant_id, id) ON DELETE SET NULL;
  END IF;
END $$;

-- ---------------------------------------------------------------------------
-- project_members：项目成员与角色。
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS project_members (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    project_id UUID NOT NULL,
    user_id UUID NOT NULL,
    role VARCHAR(24) NOT NULL DEFAULT 'member' CHECK (role IN ('owner', 'member', 'viewer')),
    created_by UUID,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE(tenant_id, project_id, user_id),
    UNIQUE(tenant_id, id),
    FOREIGN KEY(tenant_id, project_id) REFERENCES projects(tenant_id, id) ON DELETE CASCADE,
    FOREIGN KEY(tenant_id, user_id) REFERENCES users(tenant_id, id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_project_members_user ON project_members(tenant_id, user_id);

-- ---------------------------------------------------------------------------
-- tasks：可分配、可执行、可追踪、可验收的业务目标，不等同于 Run。
-- parent_task_id 支持子任务拆分。
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS tasks (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    project_id UUID NOT NULL,
    parent_task_id UUID,
    title VARCHAR(200) NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    status VARCHAR(24) NOT NULL DEFAULT 'open'
        CHECK (status IN ('open', 'in_progress', 'blocked', 'done', 'cancelled')),
    priority VARCHAR(16) NOT NULL DEFAULT 'medium'
        CHECK (priority IN ('low', 'medium', 'high', 'critical')),
    assigned_user_id UUID,
    due_at TIMESTAMPTZ,
    created_by UUID,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE(tenant_id, id),
    FOREIGN KEY(tenant_id, project_id) REFERENCES projects(tenant_id, id) ON DELETE CASCADE,
    FOREIGN KEY(tenant_id, parent_task_id) REFERENCES tasks(tenant_id, id) ON DELETE SET NULL,
    FOREIGN KEY(tenant_id, assigned_user_id) REFERENCES users(tenant_id, id) ON DELETE SET NULL
);
CREATE INDEX IF NOT EXISTS idx_tasks_project_status ON tasks(tenant_id, project_id, status, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_tasks_parent ON tasks(tenant_id, parent_task_id);

-- ---------------------------------------------------------------------------
-- task_dependencies：任务前置关系，避免环由应用层校验。
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS task_dependencies (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    task_id UUID NOT NULL,
    depends_on_task_id UUID NOT NULL,
    dependency_type VARCHAR(24) NOT NULL DEFAULT 'blocked_by'
        CHECK (dependency_type IN ('blocked_by', 'related_to', 'duplicates')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE(tenant_id, task_id, depends_on_task_id),
    UNIQUE(tenant_id, id),
    FOREIGN KEY(tenant_id, task_id) REFERENCES tasks(tenant_id, id) ON DELETE CASCADE,
    FOREIGN KEY(tenant_id, depends_on_task_id) REFERENCES tasks(tenant_id, id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_task_dependencies_depends ON task_dependencies(tenant_id, depends_on_task_id);

-- ---------------------------------------------------------------------------
-- task_assignments：把 Agent（绑定明确版本）指派到任务上的角色。
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS task_assignments (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    task_id UUID NOT NULL,
    agent_id UUID NOT NULL,
    agent_version_id UUID,
    assignment_type VARCHAR(24) NOT NULL DEFAULT 'executor'
        CHECK (assignment_type IN ('executor', 'reviewer', 'approver')),
    created_by UUID,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE(tenant_id, task_id, agent_id, assignment_type),
    UNIQUE(tenant_id, id),
    FOREIGN KEY(tenant_id, task_id) REFERENCES tasks(tenant_id, id) ON DELETE CASCADE,
    FOREIGN KEY(tenant_id, agent_id) REFERENCES agent_definitions(tenant_id, id) ON DELETE CASCADE,
    FOREIGN KEY(tenant_id, agent_version_id) REFERENCES agent_versions(tenant_id, id) ON DELETE SET NULL
);
CREATE INDEX IF NOT EXISTS idx_task_assignments_agent ON task_assignments(tenant_id, agent_id);

-- ---------------------------------------------------------------------------
-- execution_runs.task_id：一个 Task 可以有多次执行（失败重试、人工修改、复跑）。
-- 可空：历史 Run 保持 NULL，不猜测归属。
-- ---------------------------------------------------------------------------
ALTER TABLE execution_runs ADD COLUMN IF NOT EXISTS task_id UUID;
DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname='fk_execution_runs_task') THEN
    ALTER TABLE execution_runs ADD CONSTRAINT fk_execution_runs_task
      FOREIGN KEY(tenant_id, task_id) REFERENCES tasks(tenant_id, id) ON DELETE SET NULL;
  END IF;
END $$;
CREATE INDEX IF NOT EXISTS idx_execution_runs_task
    ON execution_runs(tenant_id, task_id, created_at DESC) WHERE task_id IS NOT NULL;

-- ---------------------------------------------------------------------------
-- RLS：所有新租户表启用行级安全，授予 ipx_app。
-- ---------------------------------------------------------------------------
DO $$ DECLARE t TEXT; BEGIN
  FOREACH t IN ARRAY ARRAY[
    'project_members', 'tasks', 'task_dependencies', 'task_assignments'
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
