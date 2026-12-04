-- Agent Team Runtime 2.0 · Batch 1 — parent/child lineage hardening.
--
-- V096 added root_run_id / delegation_step_id / child_sequence and the
-- idempotency index. Three gaps remain, and all three are integrity gaps rather
-- than missing features:
--
-- 1. ``agent_runs.parent_run_id`` had no foreign key at all. Nothing stopped a
--    child from pointing at a parent in another tenant, and nothing stopped a
--    parent from being deleted while children still referenced it.
-- 2. ``agent_runs.agent_id`` referenced ``agent_definitions(id)`` without the
--    tenant, so a run could bind an Agent belonging to a different tenant.
-- 3. A child run did not have to record which immutable Agent version it ran
--    with, so a replayed step could not be shown to have used the same version
--    the first attempt used.
--
-- V096 is already published and followed by V097/V098, so nothing in it is
-- modified here. Everything is additive.

-- ---------------------------------------------------------------------------
-- 1. Tenant-scoped self-reference for the parent/child link.
--    Composite (tenant_id, parent_run_id) matches the UNIQUE(tenant_id, id) on
--    agent_runs, so the database itself rejects a cross-tenant parent.
-- ---------------------------------------------------------------------------
ALTER TABLE agent_runs
    ADD CONSTRAINT fk_agent_runs_parent_tenant
    FOREIGN KEY (tenant_id, parent_run_id) REFERENCES agent_runs(tenant_id, id)
    ON DELETE CASCADE;

-- ---------------------------------------------------------------------------
-- 2. Tenant-scoped reference to the Agent a run belongs to.
--    The old single-column FK stays for the ON DELETE SET NULL behaviour that
--    agent deletion relies on; this one only adds the tenant equality that the
--    old one could not express. NO ACTION rather than SET NULL because a
--    composite SET NULL would null out tenant_id as well.
--
--    DEFERRABLE INITIALLY DEFERRED is required, not cosmetic: the legacy FK
--    nulls agent_id at the end of the DELETE statement, so an immediate check
--    would still see the old value and block every Agent deletion. Deferred,
--    it is evaluated at COMMIT, after SET NULL has already cleared the column.
--    A NULL agent_id makes the composite rule vacuously true, which is what we
--    want for a deleted Agent.
-- ---------------------------------------------------------------------------
ALTER TABLE agent_runs
    ADD CONSTRAINT fk_agent_runs_agent_tenant
    FOREIGN KEY (tenant_id, agent_id) REFERENCES agent_definitions(tenant_id, id)
    ON DELETE NO ACTION
    DEFERRABLE INITIALLY DEFERRED;

-- ---------------------------------------------------------------------------
-- 3. Every child run must record the immutable Agent version it ran with.
--    NOT VALID on purpose: rows created before version binding existed keep
--    their NULL, but every insert and update from now on is checked. That
--    avoids rewriting history while still closing the hole.
-- ---------------------------------------------------------------------------
ALTER TABLE agent_runs
    ADD CONSTRAINT ck_agent_runs_child_has_version
    CHECK (parent_run_id IS NULL OR agent_version_id IS NOT NULL)
    NOT VALID;

-- Supporting index for "list the children of this parent in order".
CREATE INDEX IF NOT EXISTS idx_agent_runs_parent_sequence
    ON agent_runs(tenant_id, parent_run_id, child_sequence)
    WHERE parent_run_id IS NOT NULL;
