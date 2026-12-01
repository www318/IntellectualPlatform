-- IPX AI Operations — Minimal Schema v1 (DRAFT)
-- 状态：契约草案，尚未加入 deployments/postgres/migrations，也未在任何数据库执行。
-- 评审通过后：重命名为 V047__ai_operations_core.sql 并交由 Flyway 执行。
--
-- 范围：
--   1. projects                 项目域根
--   2. harnesses / harness_versions  Harness 注册与不可变版本
--   3. runs                     统一执行索引（canonical run）
--   4. execution_events         追加式执行事件（统一事件信封）
--   5. trace_spans              Trace/Span 查询面
--   6. usage_records            模型用量
--   7. model_prices / cost_records  价格版本与成本账本
--
-- 非目标：
--   - 不重写现有 agent_runs / workflow_runs / collaboration_runs / agent_team_runs
--   - 不在本文件中做历史 Run 回填（回填见文档的 Phase 2）
--   - 不实现 Replay / Benchmark / Experiment 表（后续版本）

BEGIN;

-- ---------------------------------------------------------------------------
-- 0. 权限
-- ---------------------------------------------------------------------------

INSERT INTO permissions(code, description) VALUES
    ('project.read',   'Read projects and project-scoped resources'),
    ('project.write',  'Create, update and archive projects'),
    ('run.read',       'Read runs, run details and events'),
    ('run.create',     'Create and execute runs'),
    ('run.cancel',     'Cancel a running run'),
    ('harness.read',   'Read harnesses and harness versions'),
    ('harness.manage', 'Create and publish harness versions'),
    ('trace.read',     'Read trace spans and execution timelines'),
    ('cost.read',      'Read usage and cost analytics')
ON CONFLICT (code) DO NOTHING;

INSERT INTO role_permissions(role_id, permission_id)
SELECT r.id, p.id
FROM roles r
CROSS JOIN permissions p
WHERE r.is_system
  AND p.code IN (
    'project.read','project.write','run.read','run.create','run.cancel',
    'harness.read','harness.manage','trace.read','cost.read'
  )
ON CONFLICT DO NOTHING;

-- ---------------------------------------------------------------------------
-- 1. Projects
-- ---------------------------------------------------------------------------

CREATE TABLE projects (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    name VARCHAR(160) NOT NULL,
    slug VARCHAR(120) NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    status VARCHAR(24) NOT NULL DEFAULT 'active'
        CHECK (status IN ('active', 'archived')),
    owner_user_id UUID,
    created_by UUID,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, slug),
    UNIQUE (tenant_id, id),
    FOREIGN KEY (tenant_id, owner_user_id) REFERENCES users(tenant_id, id) ON DELETE SET NULL (owner_user_id),
    FOREIGN KEY (tenant_id, created_by) REFERENCES users(tenant_id, id) ON DELETE SET NULL (created_by)
);

CREATE INDEX idx_projects_tenant_updated ON projects(tenant_id, updated_at DESC);
CREATE INDEX idx_projects_tenant_status ON projects(tenant_id, status);

-- 现有实体挂到项目上下文。列可空，存量数据不受影响。
ALTER TABLE agent_conversations ADD COLUMN IF NOT EXISTS project_id UUID;
ALTER TABLE artifacts           ADD COLUMN IF NOT EXISTS project_id UUID;

CREATE INDEX IF NOT EXISTS idx_agent_conversations_project
    ON agent_conversations(tenant_id, project_id, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_artifacts_project
    ON artifacts(tenant_id, project_id, created_at DESC);

-- ---------------------------------------------------------------------------
-- 2. Harness Registry
-- ---------------------------------------------------------------------------
-- Harness = 执行框架/运行环境适配器（OpenHands、Codex、内置 Agent Runtime 等）。
-- 与 Model Provider 分离：一个 Harness 可用多个模型，一个模型可被多个 Harness 使用。
-- config 只允许非敏感配置；密钥一律通过环境变量名或 Secret 引用，不落库。

CREATE TABLE harnesses (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    name VARCHAR(160) NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    status VARCHAR(24) NOT NULL DEFAULT 'active'
        CHECK (status IN ('active', 'disabled')),
    current_version INTEGER NOT NULL DEFAULT 1,
    created_by UUID,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, name),
    UNIQUE (tenant_id, id),
    FOREIGN KEY (tenant_id, created_by) REFERENCES users(tenant_id, id) ON DELETE SET NULL (created_by)
);

CREATE TABLE harness_versions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    harness_id UUID NOT NULL,
    version INTEGER NOT NULL CHECK (version > 0),
    adapter VARCHAR(64) NOT NULL,
    capabilities JSONB NOT NULL DEFAULT '{}'::jsonb,
    config JSONB NOT NULL DEFAULT '{}'::jsonb,
    status VARCHAR(24) NOT NULL DEFAULT 'published'
        CHECK (status IN ('draft', 'published', 'retired')),
    created_by UUID,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, harness_id, version),
    UNIQUE (tenant_id, id),
    FOREIGN KEY (tenant_id, harness_id) REFERENCES harnesses(tenant_id, id) ON DELETE CASCADE,
    FOREIGN KEY (tenant_id, created_by) REFERENCES users(tenant_id, id) ON DELETE SET NULL (created_by)
);

CREATE INDEX idx_harness_versions_harness
    ON harness_versions(tenant_id, harness_id, version DESC);
CREATE INDEX idx_harness_versions_adapter
    ON harness_versions(tenant_id, adapter, status);

-- ---------------------------------------------------------------------------
-- 3. Runs — 统一执行索引
-- ---------------------------------------------------------------------------
-- 现有执行明细仍保留在 agent_runs / workflow_runs / collaboration_runs /
-- agent_team_runs；runs 是新执行的权威索引，也是事件、用量、成本的锚点。
-- 存量 Run 通过 run_id 回填建立映射（Phase 2），不复制明细。

CREATE TABLE runs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    project_id UUID,
    kind VARCHAR(24) NOT NULL
        CHECK (kind IN ('agent', 'workflow', 'collaboration', 'team', 'harness')),
    source_table VARCHAR(64),
    source_id UUID,
    parent_run_id UUID REFERENCES runs(id) ON DELETE SET NULL,
    harness_version_id UUID,
    agent_id UUID,
    workflow_version_id UUID,
    status VARCHAR(24) NOT NULL DEFAULT 'queued'
        CHECK (status IN ('queued', 'running', 'waiting_approval', 'succeeded', 'failed', 'cancelled')),
    input JSONB NOT NULL DEFAULT '{}'::jsonb,
    result JSONB NOT NULL DEFAULT '{}'::jsonb,
    error TEXT NOT NULL DEFAULT '',
    trace_id VARCHAR(64),
    created_by UUID,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    started_at TIMESTAMPTZ,
    completed_at TIMESTAMPTZ,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, id),
    FOREIGN KEY (tenant_id, project_id) REFERENCES projects(tenant_id, id),
    FOREIGN KEY (tenant_id, harness_version_id) REFERENCES harness_versions(tenant_id, id),
    FOREIGN KEY (tenant_id, agent_id) REFERENCES agent_definitions(tenant_id, id),
    FOREIGN KEY (tenant_id, workflow_version_id) REFERENCES workflow_definition_versions(tenant_id, id),
    FOREIGN KEY (tenant_id, created_by) REFERENCES users(tenant_id, id) ON DELETE SET NULL (created_by)
);

CREATE INDEX idx_runs_tenant_created ON runs(tenant_id, created_at DESC);
CREATE INDEX idx_runs_project_created ON runs(tenant_id, project_id, created_at DESC);
CREATE INDEX idx_runs_status ON runs(tenant_id, status, created_at DESC);
CREATE INDEX idx_runs_trace ON runs(tenant_id, trace_id) WHERE trace_id IS NOT NULL;
CREATE INDEX idx_runs_source ON runs(tenant_id, source_table, source_id);

-- 存量执行表增加可空 run_id；不立即加 FK，待回填与清理后再约束。
ALTER TABLE agent_runs         ADD COLUMN IF NOT EXISTS run_id UUID;
ALTER TABLE workflow_runs      ADD COLUMN IF NOT EXISTS run_id UUID;
ALTER TABLE collaboration_runs ADD COLUMN IF NOT EXISTS run_id UUID;
ALTER TABLE agent_team_runs    ADD COLUMN IF NOT EXISTS run_id UUID;

CREATE INDEX IF NOT EXISTS idx_agent_runs_run_id ON agent_runs(run_id);
CREATE INDEX IF NOT EXISTS idx_workflow_runs_run_id ON workflow_runs(run_id);
CREATE INDEX IF NOT EXISTS idx_collaboration_runs_run_id ON collaboration_runs(run_id);
CREATE INDEX IF NOT EXISTS idx_agent_team_runs_run_id ON agent_team_runs(run_id);

-- ---------------------------------------------------------------------------
-- 4. Execution Events — 追加式事件
-- ---------------------------------------------------------------------------
-- seq 由生产者在单个 run 内单调递增；DB 以 UNIQUE(run_id, seq) 去重。
-- Desktop 断线重连用 after_seq / Last-Event-ID 续读。

CREATE TABLE execution_events (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    run_id UUID NOT NULL,
    seq BIGINT NOT NULL CHECK (seq > 0),
    event_type VARCHAR(80) NOT NULL,
    schema_version VARCHAR(16) NOT NULL DEFAULT '1.0',
    trace_id VARCHAR(64),
    span_id VARCHAR(64),
    parent_span_id VARCHAR(64),
    actor_type VARCHAR(24) NOT NULL DEFAULT 'system'
        CHECK (actor_type IN ('user', 'agent', 'tool', 'system')),
    actor_id VARCHAR(160),
    payload JSONB NOT NULL DEFAULT '{}'::jsonb,
    occurred_at TIMESTAMPTZ NOT NULL,
    ingested_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (run_id, seq),
    UNIQUE (tenant_id, id),
    FOREIGN KEY (tenant_id, run_id) REFERENCES runs(tenant_id, id) ON DELETE CASCADE
);

CREATE INDEX idx_execution_events_run_seq
    ON execution_events(tenant_id, run_id, seq);
CREATE INDEX idx_execution_events_type_time
    ON execution_events(tenant_id, event_type, occurred_at DESC);

-- ---------------------------------------------------------------------------
-- 5. Trace Spans
-- ---------------------------------------------------------------------------

CREATE TABLE trace_spans (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    run_id UUID NOT NULL,
    trace_id VARCHAR(64) NOT NULL,
    span_id VARCHAR(64) NOT NULL,
    parent_span_id VARCHAR(64),
    name VARCHAR(200) NOT NULL,
    kind VARCHAR(24) NOT NULL
        CHECK (kind IN ('run', 'agent', 'model', 'tool', 'workflow_node', 'harness', 'approval')),
    status VARCHAR(24) NOT NULL DEFAULT 'running'
        CHECK (status IN ('running', 'succeeded', 'failed', 'cancelled')),
    start_time TIMESTAMPTZ NOT NULL,
    end_time TIMESTAMPTZ,
    duration_ms INTEGER CHECK (duration_ms IS NULL OR duration_ms >= 0),
    attributes JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, run_id, span_id),
    UNIQUE (tenant_id, id),
    FOREIGN KEY (tenant_id, run_id) REFERENCES runs(tenant_id, id) ON DELETE CASCADE
);

CREATE INDEX idx_trace_spans_run_start
    ON trace_spans(tenant_id, run_id, start_time);
CREATE INDEX idx_trace_spans_trace
    ON trace_spans(tenant_id, trace_id, start_time);

-- ---------------------------------------------------------------------------
-- 6. Usage Records
-- ---------------------------------------------------------------------------

CREATE TABLE usage_records (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    run_id UUID,
    project_id UUID,
    provider VARCHAR(64) NOT NULL,
    model VARCHAR(160) NOT NULL,
    purpose VARCHAR(32) NOT NULL DEFAULT 'answer',
    prompt_tokens INTEGER NOT NULL DEFAULT 0 CHECK (prompt_tokens >= 0),
    completion_tokens INTEGER NOT NULL DEFAULT 0 CHECK (completion_tokens >= 0),
    total_tokens INTEGER NOT NULL DEFAULT 0 CHECK (total_tokens >= 0),
    latency_ms INTEGER CHECK (latency_ms IS NULL OR latency_ms >= 0),
    status VARCHAR(24) NOT NULL DEFAULT 'ok',
    source VARCHAR(32) NOT NULL DEFAULT 'gateway',
    occurred_at TIMESTAMPTZ NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, id),
    FOREIGN KEY (tenant_id, run_id) REFERENCES runs(tenant_id, id) ON DELETE SET NULL (run_id),
    FOREIGN KEY (tenant_id, project_id) REFERENCES projects(tenant_id, id)
);

CREATE INDEX idx_usage_tenant_time
    ON usage_records(tenant_id, occurred_at DESC);
CREATE INDEX idx_usage_project_time
    ON usage_records(tenant_id, project_id, occurred_at DESC);
CREATE INDEX idx_usage_run
    ON usage_records(tenant_id, run_id);

-- ---------------------------------------------------------------------------
-- 7. Pricing & Cost Ledger
-- ---------------------------------------------------------------------------
-- 价格按 (provider, model, effective_from) 版本化；成本由 usage × price 计算，
-- 一条 usage 只产生一条 cost，避免 Workspace / Professional 各算一份。

CREATE TABLE model_prices (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    provider VARCHAR(64) NOT NULL,
    model VARCHAR(160) NOT NULL,
    currency CHAR(3) NOT NULL DEFAULT 'USD',
    input_per_1k_tokens NUMERIC(12, 6) NOT NULL CHECK (input_per_1k_tokens >= 0),
    output_per_1k_tokens NUMERIC(12, 6) NOT NULL CHECK (output_per_1k_tokens >= 0),
    effective_from TIMESTAMPTZ NOT NULL,
    effective_to TIMESTAMPTZ,
    created_by UUID,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, provider, model, currency, effective_from),
    UNIQUE (tenant_id, id),
    FOREIGN KEY (tenant_id, created_by) REFERENCES users(tenant_id, id) ON DELETE SET NULL (created_by)
);

CREATE INDEX idx_model_prices_lookup
    ON model_prices(tenant_id, provider, model, effective_from DESC);

CREATE TABLE cost_records (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    usage_id UUID NOT NULL,
    run_id UUID,
    project_id UUID,
    price_id UUID,
    currency CHAR(3) NOT NULL,
    input_cost NUMERIC(14, 6) NOT NULL DEFAULT 0 CHECK (input_cost >= 0),
    output_cost NUMERIC(14, 6) NOT NULL DEFAULT 0 CHECK (output_cost >= 0),
    total_cost NUMERIC(14, 6) NOT NULL DEFAULT 0 CHECK (total_cost >= 0),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (usage_id),
    UNIQUE (tenant_id, id),
    FOREIGN KEY (tenant_id, usage_id) REFERENCES usage_records(tenant_id, id) ON DELETE CASCADE,
    FOREIGN KEY (tenant_id, run_id) REFERENCES runs(tenant_id, id) ON DELETE SET NULL (run_id),
    FOREIGN KEY (tenant_id, project_id) REFERENCES projects(tenant_id, id),
    FOREIGN KEY (tenant_id, price_id) REFERENCES model_prices(tenant_id, id)
);

CREATE INDEX idx_cost_tenant_time
    ON cost_records(tenant_id, created_at DESC);
CREATE INDEX idx_cost_project_time
    ON cost_records(tenant_id, project_id, created_at DESC);
CREATE INDEX idx_cost_run
    ON cost_records(tenant_id, run_id);

-- ---------------------------------------------------------------------------
-- 8. RLS
-- ---------------------------------------------------------------------------

DO $$
DECLARE
    t TEXT;
BEGIN
    FOREACH t IN ARRAY ARRAY[
        'projects',
        'harnesses',
        'harness_versions',
        'runs',
        'execution_events',
        'trace_spans',
        'usage_records',
        'model_prices',
        'cost_records'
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
    END LOOP;
END $$;

COMMIT;
