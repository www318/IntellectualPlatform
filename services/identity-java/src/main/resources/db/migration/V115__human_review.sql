-- B3-08：Human Review 正式领域。
--
-- 边界（不混用既有概念）：
-- * change_review_feedback            —— Finding 级轻量反馈，**不是**人工裁决；
-- * change_review_decisions.stage     —— 仍只表示 PROPOSED / VALIDATED，由 Reviewer
--                                        与 Validator 写入，人工审核不改它；
-- * change_review_human_decisions     —— 追加式人工裁决（V105），本迁移为其补齐
--                                        assignment / verdict / version / request 关联；
-- * 本迁移新增的 assignment 状态机     —— PENDING/IN_REVIEW/APPROVED/REJECTED/
--                                        NEEDS_CHANGES/WITHDRAWN，与 DecisionStage 独立。
--
-- 并发：assignment.version 乐观锁；条件 UPDATE 命中 0 行即 409。
-- 幂等：同一 (tenant,user,idempotency_key) 只允许一条记录，重放返回原响应。
-- 审计：每次状态迁移写一行不可覆盖的 review_audit。

CREATE TABLE IF NOT EXISTS change_review_review_assignments (
  id UUID PRIMARY KEY,
  tenant_id UUID NOT NULL REFERENCES tenants(id),
  session_id UUID NOT NULL,
  decision_id UUID NOT NULL,
  status VARCHAR(16) NOT NULL DEFAULT 'PENDING'
    CHECK (status IN ('PENDING','IN_REVIEW','APPROVED','REJECTED','NEEDS_CHANGES','WITHDRAWN')),
  assigned_user_id UUID,
  version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
  created_by UUID NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (tenant_id, id),
  FOREIGN KEY (tenant_id, session_id)
    REFERENCES change_review_sessions(tenant_id, id) ON DELETE CASCADE,
  FOREIGN KEY (tenant_id, decision_id)
    REFERENCES change_review_decisions(tenant_id, id) ON DELETE CASCADE
);

-- 同一 Decision 同时只允许一个未终结的审核任务；终结后可重新开审。
CREATE UNIQUE INDEX IF NOT EXISTS idx_review_assignments_open
  ON change_review_review_assignments (tenant_id, decision_id)
  WHERE status IN ('PENDING','IN_REVIEW');

CREATE INDEX IF NOT EXISTS idx_review_assignments_session
  ON change_review_review_assignments (tenant_id, session_id, status, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_review_assignments_assignee
  ON change_review_review_assignments (tenant_id, assigned_user_id, status);

-- 为既有追加式人工裁决补齐领域字段（可空，历史行不受影响）。
ALTER TABLE change_review_human_decisions
  ADD COLUMN IF NOT EXISTS assignment_id UUID,
  ADD COLUMN IF NOT EXISTS verdict VARCHAR(16)
    CHECK (verdict IS NULL OR verdict IN ('ACCEPT','REJECT','REQUEST_REVISION')),
  ADD COLUMN IF NOT EXISTS expected_version INTEGER,
  ADD COLUMN IF NOT EXISTS request_id VARCHAR(128);

CREATE INDEX IF NOT EXISTS idx_human_decisions_assignment
  ON change_review_human_decisions (tenant_id, assignment_id, sequence);

-- 裁决版本链：每次提交都追加一行，记录上一次结论 -> 本次结论。
CREATE TABLE IF NOT EXISTS change_review_human_decision_history (
  id UUID PRIMARY KEY,
  tenant_id UUID NOT NULL REFERENCES tenants(id),
  assignment_id UUID NOT NULL,
  human_decision_id UUID NOT NULL,
  previous_version INTEGER,
  new_version INTEGER NOT NULL CHECK (new_version >= 1),
  previous_verdict VARCHAR(16),
  new_verdict VARCHAR(16) NOT NULL
    CHECK (new_verdict IN ('ACCEPT','REJECT','REQUEST_REVISION')),
  changed_by UUID NOT NULL,
  change_reason TEXT NOT NULL DEFAULT '',
  changed_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (tenant_id, id),
  UNIQUE (tenant_id, assignment_id, new_version),
  FOREIGN KEY (tenant_id, assignment_id)
    REFERENCES change_review_review_assignments(tenant_id, id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_human_decision_history_assignment
  ON change_review_human_decision_history (tenant_id, assignment_id, new_version DESC);

-- 幂等重放：同 key 同请求返回原响应；同 key 不同请求 -> 409。
CREATE TABLE IF NOT EXISTS change_review_review_idempotency (
  id UUID PRIMARY KEY,
  tenant_id UUID NOT NULL REFERENCES tenants(id),
  user_id UUID NOT NULL,
  idempotency_key VARCHAR(128) NOT NULL,
  request_hash CHAR(64) NOT NULL,
  status_code INTEGER NOT NULL DEFAULT 200,
  response JSONB NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (tenant_id, user_id, idempotency_key)
);

-- 审核操作审计：只追加，不提供 UPDATE/DELETE 授权。
CREATE TABLE IF NOT EXISTS change_review_review_audit (
  id UUID PRIMARY KEY,
  tenant_id UUID NOT NULL REFERENCES tenants(id),
  assignment_id UUID,
  human_decision_id UUID,
  actor_user_id UUID NOT NULL,
  action VARCHAR(48) NOT NULL,
  previous_status VARCHAR(16),
  new_status VARCHAR(16),
  version INTEGER,
  request_id VARCHAR(128),
  detail JSONB NOT NULL DEFAULT '{}'::jsonb,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (tenant_id, id)
);

CREATE INDEX IF NOT EXISTS idx_review_audit_assignment
  ON change_review_review_audit (tenant_id, assignment_id, created_at DESC);

DO $$
DECLARE t TEXT;
BEGIN
  FOREACH t IN ARRAY ARRAY[
    'change_review_review_assignments',
    'change_review_human_decision_history',
    'change_review_review_idempotency',
    'change_review_review_audit'
  ] LOOP
    EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
    EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', t);
    EXECUTE format(
      'CREATE POLICY tenant_isolation ON %I '
      'USING (tenant_id = nullif(current_setting(''app.tenant_id'',true),'''')::uuid) '
      'WITH CHECK (tenant_id = nullif(current_setting(''app.tenant_id'',true),'''')::uuid)',
      t
    );
  END LOOP;
END $$;

GRANT SELECT, INSERT, UPDATE ON change_review_review_assignments TO ipx_app;
GRANT SELECT, INSERT ON change_review_human_decisions TO ipx_app;
GRANT SELECT, INSERT ON change_review_human_decision_history TO ipx_app;
GRANT SELECT, INSERT ON change_review_review_idempotency TO ipx_app;
GRANT SELECT, INSERT ON change_review_review_audit TO ipx_app;
