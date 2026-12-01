-- V057：Trace / Span。
--
-- ``run_events`` 的 trace_id / span_id 目前只是字符串列；本迁移为它们建立
-- 可查询的因果结构（一棵 Trace 含多个 Span），支撑 Trace Explorer、火焰图、
-- 跨 Agent 父子关系与失败定位。
--
-- 语义采用 OpenTelemetry Trace Context（trace_id / span_id 为 16/8 字节十六
-- 进制，以字符串保存），不自造一套不兼容的链路格式。跨服务、异步消息可产生
-- 多个 Trace，通过 span 的 parent_span_id / attributes 关联，因此不假设所有
-- 执行都严格是单棵树。
--
-- 只新增表，不修改 run_events 现有列。

-- ---------------------------------------------------------------------------
-- traces：一条完整因果执行链，与 execution_runs 多对一。
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS traces (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    execution_id UUID NOT NULL,
    trace_id VARCHAR(64) NOT NULL,
    root_span_id VARCHAR(64) NOT NULL DEFAULT '',
    status VARCHAR(24) NOT NULL DEFAULT 'running'
        CHECK (status IN ('running', 'succeeded', 'failed', 'cancelled')),
    started_at TIMESTAMPTZ,
    completed_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE(tenant_id, id),
    UNIQUE(tenant_id, trace_id),
    FOREIGN KEY(tenant_id, execution_id) REFERENCES execution_runs(tenant_id, id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_traces_execution ON traces(tenant_id, execution_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_traces_status
    ON traces(tenant_id, status) WHERE status IN ('running', 'failed');

-- ---------------------------------------------------------------------------
-- spans：Trace 内的一段操作（模型调用、工具执行、检索、审批等）。
-- parent_span_id 为软引用（父 span 可能跨 Trace / 根 span 为空）。
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS spans (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    trace_id VARCHAR(64) NOT NULL,
    span_id VARCHAR(64) NOT NULL,
    parent_span_id VARCHAR(64) NOT NULL DEFAULT '',
    run_id UUID,
    span_type VARCHAR(40) NOT NULL DEFAULT 'span'
        CHECK (span_type IN (
            'run', 'agent', 'model', 'tool', 'retrieval', 'workflow',
            'approval', 'artifact', 'message', 'delegation', 'span'
        )),
    name VARCHAR(200) NOT NULL DEFAULT '',
    status VARCHAR(24) NOT NULL DEFAULT 'running'
        CHECK (status IN ('running', 'succeeded', 'failed', 'cancelled')),
    attributes JSONB NOT NULL DEFAULT '{}'::jsonb,
    started_at TIMESTAMPTZ,
    ended_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE(tenant_id, id),
    UNIQUE(tenant_id, span_id),
    FOREIGN KEY(tenant_id, trace_id) REFERENCES traces(tenant_id, trace_id) ON DELETE CASCADE,
    FOREIGN KEY(tenant_id, run_id) REFERENCES execution_runs(tenant_id, id) ON DELETE SET NULL
);
CREATE INDEX IF NOT EXISTS idx_spans_trace ON spans(tenant_id, trace_id, started_at);
CREATE INDEX IF NOT EXISTS idx_spans_run ON spans(tenant_id, run_id) WHERE run_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_spans_parent ON spans(tenant_id, parent_span_id) WHERE parent_span_id <> '';

-- ---------------------------------------------------------------------------
-- RLS：启用行级安全，授予 ipx_app。
-- ---------------------------------------------------------------------------
DO $$ DECLARE t TEXT; BEGIN
  FOREACH t IN ARRAY ARRAY['traces', 'spans'] LOOP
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
