-- V056：成本账本。
--
-- ``model_usage`` 记录的是「用了多少」（事实）；本迁移建立「花了多少」的
-- 核算层：价格目录（版本化）、成本明细、预算与预算分配。
--
-- 原则：
--   * 价格版本化——历史账单必须引用当时生效的 price 版本，不得用最新价格重算；
--   * 实际费用与估算分开——calculation_status 显式区分；
--   * 成本可归属——每条成本可关联 Tenant → Project → Task → Execution → Agent Run；
--   * 凭证只存引用，不落明文（沿用 model_providers.auth_ref 约定）。
--
-- 依赖 V055 的 tasks 表；只新增表、只加可空列。

-- ---------------------------------------------------------------------------
-- model_usage 补 UNIQUE(tenant_id, id)，供 cost_entries 做复合外键。
-- id 本身是主键（全局唯一），此约束不会冲突，只是补齐「复合外键目标」。
-- ---------------------------------------------------------------------------
DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname='uq_model_usage_tenant_id') THEN
    ALTER TABLE model_usage ADD CONSTRAINT uq_model_usage_tenant_id UNIQUE(tenant_id, id);
  END IF;
END $$;

-- ---------------------------------------------------------------------------
-- model_prices：价格目录，按 provider/model/price_version 版本化。
-- 单价单位：每 100 万 token 的金额（与报价口径一致）。
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS model_prices (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    provider VARCHAR(80) NOT NULL DEFAULT '',
    model VARCHAR(160) NOT NULL,
    price_version INTEGER NOT NULL,
    currency CHAR(3) NOT NULL DEFAULT 'USD',
    input_price_per_million NUMERIC(18, 8) NOT NULL DEFAULT 0,
    output_price_per_million NUMERIC(18, 8) NOT NULL DEFAULT 0,
    cached_input_price_per_million NUMERIC(18, 8) NOT NULL DEFAULT 0,
    cache_write_price_per_million NUMERIC(18, 8) NOT NULL DEFAULT 0,
    effective_from TIMESTAMPTZ NOT NULL DEFAULT now(),
    effective_to TIMESTAMPTZ,
    created_by UUID,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE(tenant_id, id),
    UNIQUE(tenant_id, provider, model, price_version)
);
CREATE INDEX IF NOT EXISTS idx_model_prices_effective
    ON model_prices(tenant_id, provider, model, effective_from);

-- 把 V048 留下的孤儿列 price_version_id 接到价格目录。
DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname='fk_model_usage_price') THEN
    ALTER TABLE model_usage ADD CONSTRAINT fk_model_usage_price
      FOREIGN KEY(tenant_id, price_version_id) REFERENCES model_prices(tenant_id, id) ON DELETE SET NULL;
  END IF;
END $$;

-- ---------------------------------------------------------------------------
-- cost_entries：成本明细账本。quantity/unit_price 供审计，amount 为核算结果。
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS cost_entries (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    execution_id UUID NOT NULL,
    agent_run_id UUID,
    usage_record_id UUID,
    price_id UUID,
    cost_type VARCHAR(32) NOT NULL
        CHECK (cost_type IN (
            'input_tokens', 'output_tokens', 'cached_input_tokens',
            'cache_write_tokens', 'reasoning_tokens', 'tool_usage', 'subscription'
        )),
    quantity NUMERIC(24, 4) NOT NULL DEFAULT 0,
    unit_price NUMERIC(18, 8) NOT NULL DEFAULT 0,
    amount NUMERIC(18, 8) NOT NULL DEFAULT 0,
    currency CHAR(3) NOT NULL DEFAULT 'USD',
    calculation_status VARCHAR(16) NOT NULL DEFAULT 'estimated'
        CHECK (calculation_status IN ('actual', 'estimated', 'reconciled', 'unknown')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE(tenant_id, id),
    FOREIGN KEY(tenant_id, execution_id) REFERENCES execution_runs(tenant_id, id) ON DELETE CASCADE,
    FOREIGN KEY(tenant_id, usage_record_id) REFERENCES model_usage(tenant_id, id) ON DELETE SET NULL,
    FOREIGN KEY(tenant_id, price_id) REFERENCES model_prices(tenant_id, id) ON DELETE SET NULL
);
CREATE INDEX IF NOT EXISTS idx_cost_entries_execution
    ON cost_entries(tenant_id, execution_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_cost_entries_status
    ON cost_entries(tenant_id, calculation_status);

-- ---------------------------------------------------------------------------
-- budgets：租户/项目预算。limit_amount 语义由 budget_type 决定（金额或 token）。
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS budgets (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    project_id UUID,
    budget_type VARCHAR(24) NOT NULL DEFAULT 'cost' CHECK (budget_type IN ('cost', 'tokens')),
    limit_amount NUMERIC(18, 8) NOT NULL,
    currency CHAR(3) NOT NULL DEFAULT 'USD',
    period VARCHAR(16) NOT NULL DEFAULT 'monthly'
        CHECK (period IN ('daily', 'weekly', 'monthly', 'quarterly', 'yearly')),
    warning_threshold NUMERIC(5, 4) NOT NULL DEFAULT 0.8
        CHECK (warning_threshold > 0 AND warning_threshold <= 1),
    status VARCHAR(16) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'paused', 'closed')),
    created_by UUID,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE(tenant_id, id),
    FOREIGN KEY(tenant_id, project_id) REFERENCES projects(tenant_id, id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_budgets_project ON budgets(tenant_id, project_id, status);

-- ---------------------------------------------------------------------------
-- budget_allocations：把预算额度切分到项目/任务。
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS budget_allocations (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    budget_id UUID NOT NULL,
    project_id UUID,
    task_id UUID,
    allocated_amount NUMERIC(18, 8) NOT NULL DEFAULT 0,
    currency CHAR(3) NOT NULL DEFAULT 'USD',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE(tenant_id, id),
    FOREIGN KEY(tenant_id, budget_id) REFERENCES budgets(tenant_id, id) ON DELETE CASCADE,
    FOREIGN KEY(tenant_id, project_id) REFERENCES projects(tenant_id, id) ON DELETE CASCADE,
    FOREIGN KEY(tenant_id, task_id) REFERENCES tasks(tenant_id, id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_budget_allocations_budget
    ON budget_allocations(tenant_id, budget_id);

-- ---------------------------------------------------------------------------
-- RLS：所有新租户表启用行级安全，授予 ipx_app。
-- ---------------------------------------------------------------------------
DO $$ DECLARE t TEXT; BEGIN
  FOREACH t IN ARRAY ARRAY[
    'model_prices', 'cost_entries', 'budgets', 'budget_allocations'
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
