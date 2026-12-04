-- IPX AI Change Review：Multi-Agent 审查会话、参与 Agent、统一 Finding 与反馈。
--
-- 与 V094 的边界：V094.change_reviews 是「单批模型调用记录」，本迁移记录一次完整的
-- 多 Agent 审查会话。一个 Digest 可以发起多次会话，用于比较策略/模型/Agent 版本。
-- 所有模型调用仍复用 model_usage / cost_entries，所有执行仍复用 execution_runs / run_events。

CREATE TABLE IF NOT EXISTS change_review_sessions (
  id UUID PRIMARY KEY,
  tenant_id UUID NOT NULL REFERENCES tenants(id),
  digest_id UUID NOT NULL REFERENCES change_digests(id) ON DELETE CASCADE,
  root_run_id UUID,
  created_by UUID REFERENCES users(id) ON DELETE SET NULL,
  team_id UUID,
  strategy VARCHAR(32) NOT NULL DEFAULT 'full',
  status VARCHAR(32) NOT NULL DEFAULT 'pending',
  options JSONB NOT NULL DEFAULT '{}'::jsonb,
  summary JSONB NOT NULL DEFAULT '{}'::jsonb,
  total_files INTEGER NOT NULL DEFAULT 0,
  reviewed_files INTEGER NOT NULL DEFAULT 0,
  finding_count INTEGER NOT NULL DEFAULT 0,
  estimated_cost_usd NUMERIC(18, 6) NOT NULL DEFAULT 0,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  completed_at TIMESTAMPTZ,
  UNIQUE (tenant_id, id)
);

CREATE INDEX IF NOT EXISTS idx_change_review_sessions_tenant
  ON change_review_sessions (tenant_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_change_review_sessions_digest
  ON change_review_sessions (tenant_id, digest_id);

CREATE TABLE IF NOT EXISTS change_review_agents (
  id UUID PRIMARY KEY,
  tenant_id UUID NOT NULL REFERENCES tenants(id),
  session_id UUID NOT NULL REFERENCES change_review_sessions(id) ON DELETE CASCADE,
  run_id UUID,
  role VARCHAR(32) NOT NULL,
  agent_id UUID,
  agent_version_id UUID,
  harness_id UUID,
  model_profile_id VARCHAR(64) NOT NULL DEFAULT '',
  status VARCHAR(32) NOT NULL DEFAULT 'pending',
  files_count INTEGER NOT NULL DEFAULT 0,
  findings_count INTEGER NOT NULL DEFAULT 0,
  prompt_tokens INTEGER NOT NULL DEFAULT 0,
  completion_tokens INTEGER NOT NULL DEFAULT 0,
  latency_ms INTEGER NOT NULL DEFAULT 0,
  cost_usd NUMERIC(18, 6) NOT NULL DEFAULT 0,
  error TEXT NOT NULL DEFAULT '',
  skip_reason TEXT NOT NULL DEFAULT '',
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  completed_at TIMESTAMPTZ,
  UNIQUE (tenant_id, id)
);

CREATE INDEX IF NOT EXISTS idx_change_review_agents_session
  ON change_review_agents (tenant_id, session_id, role);

CREATE TABLE IF NOT EXISTS change_review_findings (
  id UUID PRIMARY KEY,
  tenant_id UUID NOT NULL REFERENCES tenants(id),
  session_id UUID NOT NULL REFERENCES change_review_sessions(id) ON DELETE CASCADE,
  source_agent_id UUID REFERENCES change_review_agents(id) ON DELETE SET NULL,
  canonical_finding_id UUID,
  finding_key VARCHAR(128) NOT NULL DEFAULT '',
  category VARCHAR(32) NOT NULL,
  severity VARCHAR(16) NOT NULL,
  title TEXT NOT NULL,
  description TEXT NOT NULL DEFAULT '',
  file_path TEXT NOT NULL DEFAULT '',
  start_line INTEGER,
  end_line INTEGER,
  quote TEXT NOT NULL DEFAULT '',
  confidence NUMERIC(4, 3) NOT NULL DEFAULT 0,
  verification_status VARCHAR(32) NOT NULL DEFAULT 'UNVERIFIED',
  reasoning TEXT NOT NULL DEFAULT '',
  recommendation TEXT NOT NULL DEFAULT '',
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (tenant_id, id)
);

CREATE INDEX IF NOT EXISTS idx_change_review_findings_session
  ON change_review_findings (tenant_id, session_id, severity);
CREATE INDEX IF NOT EXISTS idx_change_review_findings_key
  ON change_review_findings (tenant_id, session_id, finding_key);

CREATE TABLE IF NOT EXISTS change_review_feedback (
  id UUID PRIMARY KEY,
  tenant_id UUID NOT NULL REFERENCES tenants(id),
  finding_id UUID NOT NULL REFERENCES change_review_findings(id) ON DELETE CASCADE,
  created_by UUID REFERENCES users(id) ON DELETE SET NULL,
  decision VARCHAR(24) NOT NULL,
  note TEXT NOT NULL DEFAULT '',
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (tenant_id, id)
);

CREATE INDEX IF NOT EXISTS idx_change_review_feedback_finding
  ON change_review_feedback (tenant_id, finding_id, created_at DESC);

DO $$
DECLARE t TEXT;
BEGIN
  FOREACH t IN ARRAY ARRAY[
    'change_review_sessions', 'change_review_agents',
    'change_review_findings', 'change_review_feedback'
  ] LOOP
    EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
    EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', t);
    EXECUTE format('DROP POLICY IF EXISTS tenant_isolation ON %I', t);
    EXECUTE format(
      'CREATE POLICY tenant_isolation ON %I '
      'USING (tenant_id = nullif(current_setting(''app.tenant_id'', true), '''')::uuid) '
      'WITH CHECK (tenant_id = nullif(current_setting(''app.tenant_id'', true), '''')::uuid)',
      t
    );
    EXECUTE format('GRANT SELECT, INSERT, UPDATE, DELETE ON %I TO ipx_app', t);
  END LOOP;
END $$;
