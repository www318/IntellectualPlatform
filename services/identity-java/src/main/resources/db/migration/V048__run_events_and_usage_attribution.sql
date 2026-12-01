-- V048：执行事件存储与 Token 用量归因。
--
-- 目的：
--   1. 执行事件先落库，再广播；客户端用 (run_id, sequence) 续订。
--   2. Token 用量可以归因到 Run / Agent 执行 / 步骤。
--   3. 现有表只加可空列，不重命名、不删除。

-- ---------------------------------------------------------------------------
-- 项目与版本归因（可空，兼容历史数据）
-- ---------------------------------------------------------------------------
ALTER TABLE agent_conversations ADD COLUMN IF NOT EXISTS project_id UUID;
ALTER TABLE agent_conversations ADD CONSTRAINT fk_agent_conversations_project
    FOREIGN KEY(tenant_id, project_id) REFERENCES projects(tenant_id, id) ON DELETE SET NULL;

ALTER TABLE agent_runs ADD COLUMN IF NOT EXISTS project_id UUID;
ALTER TABLE agent_runs ADD COLUMN IF NOT EXISTS agent_version_id UUID;
ALTER TABLE agent_runs ADD COLUMN IF NOT EXISTS definition_snapshot JSONB NOT NULL DEFAULT '{}'::jsonb;
ALTER TABLE agent_runs ADD CONSTRAINT fk_agent_runs_project
    FOREIGN KEY(tenant_id, project_id) REFERENCES projects(tenant_id, id) ON DELETE SET NULL;
ALTER TABLE agent_runs ADD CONSTRAINT fk_agent_runs_agent_version
    FOREIGN KEY(tenant_id, agent_version_id) REFERENCES agent_versions(tenant_id, id) ON DELETE SET NULL;

ALTER TABLE workflow_runs ADD COLUMN IF NOT EXISTS project_id UUID;
ALTER TABLE workflow_runs ADD CONSTRAINT fk_workflow_runs_project
    FOREIGN KEY(tenant_id, project_id) REFERENCES projects(tenant_id, id) ON DELETE SET NULL;

ALTER TABLE artifacts ADD COLUMN IF NOT EXISTS project_id UUID;
ALTER TABLE artifacts ADD CONSTRAINT fk_artifacts_project
    FOREIGN KEY(tenant_id, project_id) REFERENCES projects(tenant_id, id) ON DELETE SET NULL;

-- ---------------------------------------------------------------------------
-- 执行事件存储
-- (tenant_id, run_id, sequence) 唯一；不存完整提示词/密钥/文档全文。
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS run_events (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    run_id UUID NOT NULL,
    sequence BIGINT NOT NULL CHECK (sequence >= 1),
    event_type VARCHAR(64) NOT NULL,
    payload JSONB NOT NULL DEFAULT '{}'::jsonb,
    trace_id VARCHAR(64) NOT NULL DEFAULT '',
    span_id VARCHAR(64) NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE(tenant_id, run_id, sequence),
    FOREIGN KEY(tenant_id, run_id) REFERENCES execution_runs(tenant_id, id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_run_events_run_seq ON run_events(tenant_id, run_id, sequence);
CREATE INDEX IF NOT EXISTS idx_run_events_trace
    ON run_events(tenant_id, trace_id) WHERE trace_id <> '';

-- ---------------------------------------------------------------------------
-- 用量归因
-- ---------------------------------------------------------------------------
ALTER TABLE model_usage ADD COLUMN IF NOT EXISTS run_id UUID;
ALTER TABLE model_usage ADD COLUMN IF NOT EXISTS agent_execution_id UUID;
ALTER TABLE model_usage ADD COLUMN IF NOT EXISTS step_id VARCHAR(64);
ALTER TABLE model_usage ADD COLUMN IF NOT EXISTS provider VARCHAR(80) NOT NULL DEFAULT '';
ALTER TABLE model_usage ADD COLUMN IF NOT EXISTS price_version_id UUID;
ALTER TABLE model_usage ADD COLUMN IF NOT EXISTS cost_usd NUMERIC(18, 8) NOT NULL DEFAULT 0;

ALTER TABLE model_usage ADD CONSTRAINT fk_model_usage_run
    FOREIGN KEY(tenant_id, run_id) REFERENCES execution_runs(tenant_id, id) ON DELETE SET NULL;

CREATE INDEX IF NOT EXISTS idx_model_usage_run ON model_usage(tenant_id, run_id);

-- 历史数据不 guessing：run_id 保持 NULL，报表按“未归因”单列。
-- UPDATE model_usage SET run_id = ... WHERE ...; 需要可靠关联后再执行。

DO $$ DECLARE t TEXT; BEGIN
  FOREACH t IN ARRAY ARRAY['run_events'] LOOP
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
