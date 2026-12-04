-- Agent Team Runtime 2.0 · Batch 2 — Delegation Policy & Budget data model.
--
-- Two separate concerns land here, deliberately kept apart:
--
--   Policy  = what a delegation is allowed to do. (limits, allowlists, risk)
--   Budget  = how much resource is left to do it with. (tokens, cost, slots)
--
-- Mixing them is how a system ends up unable to answer "may I?" and "can I
-- afford it?" independently. Policy lives in ``agent_delegation_policies``;
-- Budget lives in the three tables below.
--
-- Nothing here duplicates ``cost_entries`` or ``model_usage``. Those remain the
-- authoritative record of what a model call actually cost and used. The budget
-- tables track what has been *committed but not yet spent* — the gap a pure
-- spend-to-date ledger cannot express.

-- ===========================================================================
-- 1. Policy: the dimensions V096 did not have.
--    NULL on the numeric columns means "inherit the default", never "unlimited",
--    except for the two budget columns where NULL does mean unlimited (an
--    operator who set no token ceiling did not intend one).
-- ===========================================================================
ALTER TABLE agent_delegation_policies
    ADD COLUMN IF NOT EXISTS max_concurrent_children INTEGER NOT NULL DEFAULT 4
        CHECK (max_concurrent_children BETWEEN 1 AND 64),
    ADD COLUMN IF NOT EXISTS max_token_budget BIGINT
        CHECK (max_token_budget IS NULL OR max_token_budget >= 0),
    ADD COLUMN IF NOT EXISTS max_cost_budget_usd NUMERIC(20, 10)
        CHECK (max_cost_budget_usd IS NULL OR max_cost_budget_usd >= 0),
    ADD COLUMN IF NOT EXISTS max_execution_seconds INTEGER NOT NULL DEFAULT 600
        CHECK (max_execution_seconds BETWEEN 10 AND 86400),
    ADD COLUMN IF NOT EXISTS allow_recursive_delegation BOOLEAN NOT NULL DEFAULT TRUE,
    ADD COLUMN IF NOT EXISTS allowed_team_ids UUID[];

-- ===========================================================================
-- 2. Budget accounts — the running total for one delegation scope.
--
--    A root account belongs to a root run. Child accounts are sub-quotas of
--    their parent, NOT independent budgets: ``token_limit`` on a child is a
--    ceiling carved out of the parent, and reserving against the child also
--    reserves against every ancestor. That is what stops five children each
--    believing they own the whole root budget.
--
--    The counters are a materialisation, not the source of truth:
--    ``delegation_budget_ledger`` holds every delta, so the counters can be
--    rebuilt and reconciled.
-- ===========================================================================
CREATE TABLE IF NOT EXISTS delegation_budget_accounts (
    id UUID PRIMARY KEY,
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,

    root_run_id UUID NOT NULL,
    parent_account_id UUID REFERENCES delegation_budget_accounts(id) ON DELETE CASCADE,
    owner_run_id UUID NOT NULL,

    token_limit BIGINT NOT NULL DEFAULT 0,
    token_used BIGINT NOT NULL DEFAULT 0,
    token_reserved BIGINT NOT NULL DEFAULT 0,

    cost_limit_usd NUMERIC(20, 10) NOT NULL DEFAULT 0,
    cost_used_usd NUMERIC(20, 10) NOT NULL DEFAULT 0,
    cost_reserved_usd NUMERIC(20, 10) NOT NULL DEFAULT 0,

    status TEXT NOT NULL DEFAULT 'active'
        CHECK (status IN ('active', 'suspended', 'closed')),

    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),

    -- Invariants the engine relies on and can never be talked out of.
    CHECK (token_limit >= 0),
    CHECK (token_used >= 0),
    CHECK (token_reserved >= 0),
    CHECK (cost_limit_usd >= 0),
    CHECK (cost_used_usd >= 0),
    CHECK (cost_reserved_usd >= 0),
    -- A scope cannot spend more than it was given, even transiently. This is
    -- the last line of defence behind the atomic UPDATE; it is not a
    -- substitute for it.
    CHECK (token_used + token_reserved <= token_limit),
    CHECK (cost_used_usd + cost_reserved_usd <= cost_limit_usd)
);

-- One account per delegation scope. A root run has exactly one root account.
CREATE UNIQUE INDEX IF NOT EXISTS uq_delegation_budget_account_owner
    ON delegation_budget_accounts(tenant_id, owner_run_id, COALESCE(parent_account_id, '00000000-0000-0000-0000-000000000000'::uuid));

CREATE INDEX IF NOT EXISTS idx_delegation_budget_accounts_root
    ON delegation_budget_accounts(tenant_id, root_run_id);

CREATE INDEX IF NOT EXISTS idx_delegation_budget_accounts_parent
    ON delegation_budget_accounts(parent_account_id)
    WHERE parent_account_id IS NOT NULL;

-- ===========================================================================
-- 3. Reservations — committed-but-unspent budget, with a lifecycle of its own.
--
--    Run status and reservation status are different things and are never
--    stored in the same column: a run can be RUNNING while its reservation is
--    SETTLED, or FAILED while a reservation is still UNKNOWN waiting on the
--    provider to tell us whether it billed us.
-- ===========================================================================
CREATE TABLE IF NOT EXISTS delegation_budget_reservations (
    id UUID PRIMARY KEY,
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,

    account_id UUID NOT NULL REFERENCES delegation_budget_accounts(id) ON DELETE CASCADE,
    run_id UUID,

    -- The delegation idempotency key: (tenant, parent_run, step, sequence) is
    -- what makes one child run, so the reservation for it must be unique on the
    -- same key or a replay would double-reserve.
    idempotency_key TEXT NOT NULL,

    reserved_tokens BIGINT NOT NULL DEFAULT 0,
    reserved_cost_usd NUMERIC(20, 10) NOT NULL DEFAULT 0,

    actual_tokens BIGINT,
    actual_cost_usd NUMERIC(20, 10),

    status TEXT NOT NULL DEFAULT 'RESERVED'
        CHECK (status IN ('RESERVED', 'SETTLED', 'RELEASED', 'EXPIRED', 'UNKNOWN')),

    -- A hash of the request parameters. Reusing an idempotency key with
    -- different parameters is a bug, not a retry, and is rejected instead of
    -- silently returning the old reservation.
    request_fingerprint TEXT NOT NULL DEFAULT '',

    expires_at TIMESTAMPTZ NOT NULL,
    settled_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),

    CHECK (reserved_tokens >= 0),
    CHECK (reserved_cost_usd >= 0),
    CHECK (actual_tokens IS NULL OR actual_tokens >= 0),
    CHECK (actual_cost_usd IS NULL OR actual_cost_usd >= 0)
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_delegation_budget_reservation_key
    ON delegation_budget_reservations(tenant_id, account_id, idempotency_key);

-- The recovery scan looks for expired reservations without blocking writers.
CREATE INDEX IF NOT EXISTS idx_delegation_budget_reservations_expiry
    ON delegation_budget_reservations(expires_at)
    WHERE status = 'RESERVED';

CREATE INDEX IF NOT EXISTS idx_delegation_budget_reservations_run
    ON delegation_budget_reservations(tenant_id, run_id)
    WHERE run_id IS NOT NULL;

-- ===========================================================================
-- 4. Ledger — every delta against an account, append-only.
--
--    The account counters can be rebuilt from here. This ledger governs budget
--    allocation only and deliberately does not replace ``cost_entries``, which
--    stays the record of real model spend.
-- ===========================================================================
CREATE TABLE IF NOT EXISTS delegation_budget_ledger (
    id UUID PRIMARY KEY,
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,

    account_id UUID NOT NULL REFERENCES delegation_budget_accounts(id) ON DELETE CASCADE,
    reservation_id UUID REFERENCES delegation_budget_reservations(id) ON DELETE SET NULL,

    entry_type TEXT NOT NULL
        CHECK (entry_type IN ('reserve', 'settle', 'release', 'expire', 'adjust', 'overage')),

    token_delta BIGINT NOT NULL,
    cost_delta_usd NUMERIC(20, 10) NOT NULL,

    reference_id TEXT,
    idempotency_key TEXT NOT NULL,

    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- One ledger write per operation. This is what makes settle/release idempotent
-- even if the caller retries after a connection drop.
CREATE UNIQUE INDEX IF NOT EXISTS uq_delegation_budget_ledger_key
    ON delegation_budget_ledger(tenant_id, idempotency_key);

CREATE INDEX IF NOT EXISTS idx_delegation_budget_ledger_account
    ON delegation_budget_ledger(tenant_id, account_id, created_at);

-- ===========================================================================
-- 5. Tenant isolation. Every table is FORCE RLS; a budget cannot be read or
--    written from another tenant even by a direct SQL client.
-- ===========================================================================
ALTER TABLE delegation_budget_accounts ENABLE ROW LEVEL SECURITY;
ALTER TABLE delegation_budget_accounts FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_isolation ON delegation_budget_accounts;
CREATE POLICY tenant_isolation ON delegation_budget_accounts
    USING (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid);

ALTER TABLE delegation_budget_reservations ENABLE ROW LEVEL SECURITY;
ALTER TABLE delegation_budget_reservations FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_isolation ON delegation_budget_reservations;
CREATE POLICY tenant_isolation ON delegation_budget_reservations
    USING (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid);

ALTER TABLE delegation_budget_ledger ENABLE ROW LEVEL SECURITY;
ALTER TABLE delegation_budget_ledger FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_isolation ON delegation_budget_ledger;
CREATE POLICY tenant_isolation ON delegation_budget_ledger
    USING (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid);

GRANT SELECT, INSERT, UPDATE, DELETE ON delegation_budget_accounts TO ipx_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON delegation_budget_reservations TO ipx_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON delegation_budget_ledger TO ipx_app;

-- ===========================================================================
-- 6. Historical child runs that predate Agent version binding.
--
--    Batch 1 added ``ck_agent_runs_child_has_version`` as NOT VALID because
--    forcing it then would have failed on rows created before version binding
--    existed. The safe repair is to take the version from the run's own
--    immutable snapshot where it is recorded there. Anything the snapshot does
--    not answer stays unknown: binding it to whatever version is newest today
--    would be inventing history. The constraint therefore stays NOT VALID.
-- ===========================================================================
UPDATE agent_runs r
   SET agent_version_id = (r.definition_snapshot::jsonb ->> 'agent_version_id')::uuid
  FROM agent_versions v
 WHERE r.parent_run_id IS NOT NULL
   AND r.agent_version_id IS NULL
   AND r.definition_snapshot IS NOT NULL
   AND (r.definition_snapshot::jsonb ->> 'agent_version_id') IS NOT NULL
   AND v.id = (r.definition_snapshot::jsonb ->> 'agent_version_id')::uuid
   AND v.tenant_id = r.tenant_id;
