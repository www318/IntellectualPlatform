-- B3-04：Conflict Resolver（冲突裁决引擎）追加式存储。
--
-- 三层产物严格分离、互不覆盖：
-- * PROPOSED  —— B3-03 Reviewer 模型建议（change_review_decisions，只读输入）；
-- * 冲突裁决  —— 本迁移（change_review_conflict_resolutions，第三份独立产物）；
-- * VALIDATED —— B3-05 确定性验证（未来写入，不在本轮）。
--
-- 幂等语义：
-- * request_hash 覆盖 decision_run + conflict_group + 成员内容 + 建议 + 版本；
-- * 同 request_hash 重复执行 -> 复用既有裁决行（UNIQUE 兜底，并发输家重读）；
-- * 同组不同输入（建议变化/成员变化/版本变化）-> 新 hash 追加新行，
--   旧行保留，历史不覆盖。

CREATE TABLE IF NOT EXISTS change_review_conflict_resolutions (
  id UUID PRIMARY KEY,
  tenant_id UUID NOT NULL REFERENCES tenants(id),
  session_id UUID NOT NULL,
  decision_run_id UUID NOT NULL,
  conflict_group_id UUID NOT NULL,
  conflict_type VARCHAR(32) NOT NULL,
  resolution VARCHAR(32) NOT NULL
    CHECK (resolution IN ('duplicate_merged','severity_adopted',
                          'evidence_arbitrated','needs_human')),
  status VARCHAR(16) NOT NULL DEFAULT 'RESOLVED'
    CHECK (status IN ('RESOLVED','NEEDS_HUMAN')),
  canonical_finding_id UUID,
  rationale TEXT NOT NULL DEFAULT '',
  -- 引用的证据（evidenceId + quote + 状态），引用必须存在于冻结快照。
  evidence_snapshot JSONB NOT NULL DEFAULT '[]'::jsonb,
  resolver_version VARCHAR(32) NOT NULL DEFAULT '',
  request_hash CHAR(64) NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (tenant_id, id),
  UNIQUE (tenant_id, request_hash),
  FOREIGN KEY (tenant_id, session_id)
    REFERENCES change_review_sessions(tenant_id, id) ON DELETE CASCADE,
  FOREIGN KEY (tenant_id, decision_run_id)
    REFERENCES change_review_decision_runs(tenant_id, id) ON DELETE CASCADE,
  FOREIGN KEY (tenant_id, conflict_group_id)
    REFERENCES change_review_conflict_groups(tenant_id, id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_conflict_resolutions_run
  ON change_review_conflict_resolutions (tenant_id, decision_run_id, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_conflict_resolutions_status
  ON change_review_conflict_resolutions (tenant_id, status, created_at DESC);

CREATE TABLE IF NOT EXISTS change_review_conflict_resolution_members (
  id UUID PRIMARY KEY,
  tenant_id UUID NOT NULL REFERENCES tenants(id),
  resolution_id UUID NOT NULL,
  finding_id UUID NOT NULL,
  suggested_verdict VARCHAR(32)
    CHECK (suggested_verdict IS NULL OR suggested_verdict IN
           ('CONFIRMED','REJECTED','DUPLICATE','NEEDS_HUMAN','INSUFFICIENT_EVIDENCE')),
  suggested_severity VARCHAR(16)
    CHECK (suggested_severity IS NULL OR suggested_severity IN
           ('CRITICAL','HIGH','MEDIUM','LOW','INFO')),
  reason TEXT NOT NULL DEFAULT '',
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (tenant_id, id),
  UNIQUE (tenant_id, resolution_id, finding_id),
  FOREIGN KEY (tenant_id, resolution_id)
    REFERENCES change_review_conflict_resolutions(tenant_id, id) ON DELETE CASCADE,
  FOREIGN KEY (tenant_id, finding_id)
    REFERENCES change_review_findings(tenant_id, id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_conflict_resolution_members_finding
  ON change_review_conflict_resolution_members (tenant_id, finding_id);

DO $$
BEGIN
    EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', 'change_review_conflict_resolutions');
    EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', 'change_review_conflict_resolutions');
    EXECUTE format(
        'CREATE POLICY tenant_isolation ON %I '
        'USING (tenant_id = nullif(current_setting(''app.tenant_id'',true),'''')::uuid) '
        'WITH CHECK (tenant_id = nullif(current_setting(''app.tenant_id'',true),'''')::uuid)',
        'change_review_conflict_resolutions'
    );
    EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', 'change_review_conflict_resolution_members');
    EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', 'change_review_conflict_resolution_members');
    EXECUTE format(
        'CREATE POLICY tenant_isolation ON %I '
        'USING (tenant_id = nullif(current_setting(''app.tenant_id'',true),'''')::uuid) '
        'WITH CHECK (tenant_id = nullif(current_setting(''app.tenant_id'',true),'''')::uuid)',
        'change_review_conflict_resolution_members'
    );
END $$;

GRANT SELECT, INSERT, UPDATE ON change_review_conflict_resolutions TO ipx_app;
GRANT SELECT, INSERT, UPDATE ON change_review_conflict_resolution_members TO ipx_app;
