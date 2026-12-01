-- DRAFT ONLY — 未纳入 Flyway。
--
-- 目的：把“Token 数”升级为可复算的“费用”。价格按版本快照，不把单价写死在代码里。
-- 币种默认 USD，按租户可配置；金额使用 NUMERIC，避免浮点误差。

CREATE TABLE IF NOT EXISTS pricing_versions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    provider VARCHAR(80) NOT NULL,
    model VARCHAR(160) NOT NULL,
    currency CHAR(3) NOT NULL DEFAULT 'USD',
    input_per_1k NUMERIC(18, 8) NOT NULL DEFAULT 0,
    output_per_1k NUMERIC(18, 8) NOT NULL DEFAULT 0,
    cached_input_per_1k NUMERIC(18, 8) NOT NULL DEFAULT 0,
    effective_from TIMESTAMPTZ NOT NULL DEFAULT now(),
    effective_to TIMESTAMPTZ,
    created_by UUID,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE(tenant_id, id)
);
CREATE INDEX IF NOT EXISTS idx_pricing_lookup
    ON pricing_versions(tenant_id, provider, model, effective_from DESC);

-- model_usage 的价格引用在 V048 已加列，这里补外键。
ALTER TABLE model_usage ADD CONSTRAINT fk_model_usage_price_version
    FOREIGN KEY(tenant_id, price_version_id) REFERENCES pricing_versions(tenant_id, id)
    ON DELETE SET NULL;

CREATE TABLE IF NOT EXISTS cost_records (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    run_id UUID,
    model_usage_id UUID NOT NULL,
    price_version_id UUID,
    currency CHAR(3) NOT NULL DEFAULT 'USD',
    prompt_tokens INTEGER NOT NULL DEFAULT 0,
    completion_tokens INTEGER NOT NULL DEFAULT 0,
    cached_input_tokens INTEGER NOT NULL DEFAULT 0,
    amount NUMERIC(18, 8) NOT NULL DEFAULT 0,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE(tenant_id, model_usage_id),
    FOREIGN KEY(tenant_id, run_id) REFERENCES execution_runs(tenant_id, id) ON DELETE SET NULL,
    FOREIGN KEY(tenant_id, price_version_id) REFERENCES pricing_versions(tenant_id, id) ON DELETE SET NULL
);
CREATE INDEX IF NOT EXISTS idx_cost_records_run ON cost_records(tenant_id, run_id);

CREATE TABLE IF NOT EXISTS budgets (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    project_id UUID,
    period VARCHAR(16) NOT NULL CHECK (period IN ('day', 'week', 'month')),
    currency CHAR(3) NOT NULL DEFAULT 'USD',
    limit_amount NUMERIC(18, 8) NOT NULL CHECK (limit_amount >= 0),
    enabled BOOLEAN NOT NULL DEFAULT true,
    created_by UUID,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE NULLS NOT DISTINCT (tenant_id, project_id, period),
    UNIQUE(tenant_id, id),
    FOREIGN KEY(tenant_id, project_id) REFERENCES projects(tenant_id, id) ON DELETE CASCADE
);

DO $$ DECLARE t TEXT; BEGIN
  FOREACH t IN ARRAY ARRAY['pricing_versions', 'cost_records', 'budgets'] LOOP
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
