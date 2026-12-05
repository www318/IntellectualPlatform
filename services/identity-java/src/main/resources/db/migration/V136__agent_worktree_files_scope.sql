-- E2E-04c: bind each coding Agent Run to one device-local Git Worktree and
-- enforce server-owned file scopes in both the API and the device runtime.

ALTER TABLE tasks ADD COLUMN IF NOT EXISTS files_scope JSONB;
ALTER TABLE tasks ADD CONSTRAINT tasks_tenant_project_id_unique UNIQUE(tenant_id,project_id,id);

CREATE TABLE IF NOT EXISTS agent_worktrees (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    project_id UUID NOT NULL,
    repository_id UUID NOT NULL,
    workspace_id UUID NOT NULL,
    task_id UUID NOT NULL,
    device_id UUID NOT NULL,
    branch VARCHAR(200) NOT NULL,
    path TEXT NOT NULL,
    base_commit VARCHAR(80) NOT NULL,
    status VARCHAR(20) NOT NULL DEFAULT 'ready'
        CHECK (status IN ('ready','reserved','running','completed','failed','cleanup_pending','removed')),
    assigned_run_id UUID,
    created_by UUID,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE(tenant_id,id),
    UNIQUE(tenant_id,assigned_run_id),
    FOREIGN KEY(tenant_id,project_id,repository_id)
        REFERENCES project_repositories(tenant_id,project_id,id) ON DELETE CASCADE,
    FOREIGN KEY(tenant_id,project_id,task_id)
        REFERENCES tasks(tenant_id,project_id,id) ON DELETE CASCADE,
    FOREIGN KEY(tenant_id,workspace_id)
        REFERENCES project_workspaces(tenant_id,id) ON DELETE CASCADE,
    FOREIGN KEY(tenant_id,device_id)
        REFERENCES devices(tenant_id,id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_agent_worktrees_task_status
    ON agent_worktrees(tenant_id,task_id,status,created_at);
CREATE UNIQUE INDEX IF NOT EXISTS idx_agent_worktrees_device_path
    ON agent_worktrees(tenant_id,device_id,path) WHERE status <> 'removed';

ALTER TABLE agent_runs ADD COLUMN IF NOT EXISTS task_id UUID;
ALTER TABLE agent_runs ADD COLUMN IF NOT EXISTS device_id UUID;
ALTER TABLE agent_runs ADD COLUMN IF NOT EXISTS worktree_id UUID;
ALTER TABLE agent_runs ADD COLUMN IF NOT EXISTS files_scope JSONB;
ALTER TABLE agent_runs ADD CONSTRAINT agent_runs_tenant_worktree_unique UNIQUE(tenant_id,worktree_id);
ALTER TABLE agent_runs ADD CONSTRAINT agent_runs_worktree_fk
    FOREIGN KEY(tenant_id,worktree_id) REFERENCES agent_worktrees(tenant_id,id);
ALTER TABLE agent_runs ADD CONSTRAINT agent_runs_task_fk
    FOREIGN KEY(tenant_id,task_id) REFERENCES tasks(tenant_id,id);
ALTER TABLE agent_runs ADD CONSTRAINT agent_runs_device_fk
    FOREIGN KEY(tenant_id,device_id) REFERENCES devices(tenant_id,id);

ALTER TABLE execution_runs ADD COLUMN IF NOT EXISTS worktree_id UUID;
ALTER TABLE execution_runs ADD CONSTRAINT execution_runs_worktree_fk
    FOREIGN KEY(tenant_id,worktree_id) REFERENCES agent_worktrees(tenant_id,id);
ALTER TABLE agent_team_tasks ADD COLUMN IF NOT EXISTS worktree_id UUID;
ALTER TABLE agent_team_tasks ADD CONSTRAINT agent_team_tasks_worktree_fk
    FOREIGN KEY(tenant_id,worktree_id) REFERENCES agent_worktrees(tenant_id,id);

CREATE TABLE IF NOT EXISTS file_scope_audit (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    agent_run_id UUID,
    task_id UUID,
    worktree_id UUID,
    device_id UUID,
    operation VARCHAR(64) NOT NULL,
    normalized_path VARCHAR(4096) NOT NULL DEFAULT '',
    decision VARCHAR(12) NOT NULL CHECK (decision IN ('allow','deny')),
    rejection_reason VARCHAR(500) NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
    -- Audit identifiers intentionally have no cascading FKs: evidence survives
    -- when an operational Run or Worktree is later removed.
);
CREATE INDEX IF NOT EXISTS idx_file_scope_audit_run_time
    ON file_scope_audit(tenant_id,agent_run_id,created_at DESC);

DO $$ DECLARE t TEXT;
BEGIN
  FOREACH t IN ARRAY ARRAY['agent_worktrees','file_scope_audit'] LOOP
    EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
    EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', t);
    EXECUTE format(
      'CREATE POLICY tenant_isolation ON %I USING (tenant_id = nullif(current_setting(''app.tenant_id'',true),'''')::uuid) WITH CHECK (tenant_id = nullif(current_setting(''app.tenant_id'',true),'''')::uuid)',
      t
    );
  END LOOP;
END $$;

GRANT SELECT, INSERT, UPDATE, DELETE ON agent_worktrees, file_scope_audit TO ipx_app;

-- Keep the Worktree lifecycle observable without altering Agent Run transitions.
-- Cancellation requests cleanup; physical deletion is always device-local and explicit.
CREATE OR REPLACE FUNCTION ipx_sync_agent_worktree_status() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.worktree_id IS NOT NULL AND NEW.status IS DISTINCT FROM OLD.status THEN
    UPDATE agent_worktrees
       SET status = CASE
         WHEN NEW.status = 'completed' THEN 'completed'
         WHEN NEW.status = 'cancelled' THEN 'cleanup_pending'
         WHEN NEW.status IN ('failed','error','dispatch_failed') THEN 'failed'
         ELSE status
       END,
           updated_at = now()
     WHERE tenant_id = NEW.tenant_id AND id = NEW.worktree_id
       AND assigned_run_id = NEW.id
       AND status IN ('reserved','running');
  END IF;
  RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS trg_agent_run_worktree_status ON agent_runs;
CREATE TRIGGER trg_agent_run_worktree_status
AFTER UPDATE OF status ON agent_runs
FOR EACH ROW EXECUTE FUNCTION ipx_sync_agent_worktree_status();
