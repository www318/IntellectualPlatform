-- BRT-14B: one default fix generation per source QA verdict artifact.
CREATE TABLE browser_fix_loop_claims (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    source_qa_run_id UUID NOT NULL,
    verdict_artifact_id UUID NOT NULL,
    verdict_version INTEGER NOT NULL,
    verdict_sha256 CHAR(64) NOT NULL,
    generation INTEGER NOT NULL DEFAULT 1 CHECK (generation > 0),
    team_run_id UUID NOT NULL,
    created_by UUID NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, source_qa_run_id, verdict_artifact_id, verdict_version, generation),
    UNIQUE (tenant_id, team_run_id),
    FOREIGN KEY (tenant_id, source_qa_run_id) REFERENCES agent_runs(tenant_id,id),
    FOREIGN KEY (tenant_id, verdict_artifact_id) REFERENCES artifacts(tenant_id,id),
    FOREIGN KEY (tenant_id, team_run_id) REFERENCES agent_team_runs(tenant_id,id) DEFERRABLE INITIALLY DEFERRED
);
ALTER TABLE browser_fix_loop_claims ENABLE ROW LEVEL SECURITY;
ALTER TABLE browser_fix_loop_claims FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON browser_fix_loop_claims
    USING (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid);
GRANT SELECT, INSERT ON browser_fix_loop_claims TO ipx_app;
