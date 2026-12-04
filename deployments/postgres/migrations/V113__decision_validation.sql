-- B3-05：Decision Validator 验证记录与 VALIDATED 决策追加。
--
-- 四层产物严格分离（全部追加式，互不覆盖）：
-- * PROPOSED   —— B3-03 Reviewer 建议（change_review_decisions.stage='PROPOSED'）；
-- * 冲突裁决   —— B3-04（change_review_conflict_resolutions）；
-- * 人工历史   —— change_review_human_decisions；
-- * VALIDATED  —— 本批次：验证通过后**追加** stage='VALIDATED' 行，
--   绝不 UPDATE/DELETE PROPOSED 行。
--
-- VALIDATED ≠ 代码安全：仅表示审查结论通过了证据与一致性验证。
--
-- 幂等：request_hash = SHA256(tenant|session|decision|input_fingerprint|version)。
-- * 同键同输入 -> 复用原验证结果（唯一约束兜底，并发输家重读）；
-- * 输入指纹变化（人工追加动作等）-> 新 hash 追加新验证运行，旧行保留；
-- * FAILED 行不阻塞重试（部分唯一索引排除），但必须保留原执行记录。

-- 证据内容指纹（§4.4）：防止内容变化后静默复用旧证据。
ALTER TABLE change_review_decision_evidence
  ADD COLUMN IF NOT EXISTS excerpt_hash CHAR(64) NOT NULL DEFAULT '',
  ADD COLUMN IF NOT EXISTS source_fingerprint TEXT NOT NULL DEFAULT '';

COMMENT ON COLUMN change_review_decision_evidence.excerpt_hash IS
  'H_e = SHA256(file_path ‖ start_line ‖ end_line ‖ excerpt)；空串=未计算。';
COMMENT ON COLUMN change_review_decision_evidence.source_fingerprint IS
  '证据来源指纹（digest/上下文快照身份）；变化后旧证据不得复用。';

CREATE TABLE IF NOT EXISTS change_review_validation_runs (
  id UUID PRIMARY KEY,
  tenant_id UUID NOT NULL REFERENCES tenants(id),
  session_id UUID NOT NULL,
  decision_run_id UUID NOT NULL,
  decision_id UUID NOT NULL,
  request_hash CHAR(64) NOT NULL,
  input_fingerprint TEXT NOT NULL DEFAULT '',
  status VARCHAR(16) NOT NULL DEFAULT 'QUEUED'
    CHECK (status IN ('QUEUED','RUNNING','SUCCEEDED','REJECTED','NEEDS_HUMAN','FAILED')),
  result VARCHAR(16)
    CHECK (result IS NULL OR result IN ('VALIDATED','REJECTED','NEEDS_HUMAN')),
  validator_version VARCHAR(32) NOT NULL DEFAULT '',
  error TEXT NOT NULL DEFAULT '',
  started_at TIMESTAMPTZ,
  completed_at TIMESTAMPTZ,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (tenant_id, id),
  FOREIGN KEY (tenant_id, session_id)
    REFERENCES change_review_sessions(tenant_id, id) ON DELETE CASCADE,
  FOREIGN KEY (tenant_id, decision_run_id)
    REFERENCES change_review_decision_runs(tenant_id, id) ON DELETE CASCADE,
  FOREIGN KEY (tenant_id, decision_id)
    REFERENCES change_review_decisions(tenant_id, id) ON DELETE CASCADE
);

-- 同幂等键只允许一个「非 FAILED」运行：并发验证只有一个有效结果；
-- FAILED 不占键（可重试），但历史行保留。
CREATE UNIQUE INDEX IF NOT EXISTS idx_validation_runs_request
  ON change_review_validation_runs (tenant_id, request_hash)
  WHERE status <> 'FAILED';

CREATE INDEX IF NOT EXISTS idx_validation_runs_decision
  ON change_review_validation_runs (tenant_id, decision_id, created_at DESC);

CREATE TABLE IF NOT EXISTS change_review_validation_checks (
  id UUID PRIMARY KEY,
  tenant_id UUID NOT NULL REFERENCES tenants(id),
  validation_run_id UUID NOT NULL,
  check_code VARCHAR(48) NOT NULL,
  status VARCHAR(16) NOT NULL DEFAULT 'PASS'
    CHECK (status IN ('PASS','FAIL','WARN','SKIPPED')),
  evidence_ref TEXT NOT NULL DEFAULT '',
  failure_code VARCHAR(48) NOT NULL DEFAULT '',
  details TEXT NOT NULL DEFAULT '',
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (tenant_id, id),
  FOREIGN KEY (tenant_id, validation_run_id)
    REFERENCES change_review_validation_runs(tenant_id, id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_validation_checks_run
  ON change_review_validation_checks (tenant_id, validation_run_id, created_at);

DO $$
BEGIN
    EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', 'change_review_validation_runs');
    EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', 'change_review_validation_runs');
    EXECUTE format(
        'CREATE POLICY tenant_isolation ON %I '
        'USING (tenant_id = nullif(current_setting(''app.tenant_id'',true),'''')::uuid) '
        'WITH CHECK (tenant_id = nullif(current_setting(''app.tenant_id'',true),'''')::uuid)',
        'change_review_validation_runs'
    );
    EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', 'change_review_validation_checks');
    EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', 'change_review_validation_checks');
    EXECUTE format(
        'CREATE POLICY tenant_isolation ON %I '
        'USING (tenant_id = nullif(current_setting(''app.tenant_id'',true),'''')::uuid) '
        'WITH CHECK (tenant_id = nullif(current_setting(''app.tenant_id'',true),'''')::uuid)',
        'change_review_validation_checks'
    );
END $$;

GRANT SELECT, INSERT, UPDATE ON change_review_validation_runs TO ipx_app;
GRANT SELECT, INSERT, UPDATE ON change_review_validation_checks TO ipx_app;
