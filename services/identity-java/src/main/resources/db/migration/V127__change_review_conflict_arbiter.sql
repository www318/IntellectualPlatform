-- CR-16：冲突裁决写入闭环（人工 Conflict Resolution）。
--
-- 边界：
-- * change_review_conflict_resolutions（V111）是**确定性 Resolver** 的产物，本迁移不改它；
-- * 本迁移新增 change_review_conflict_arbitrations —— **人工**冲突裁决，追加式，
--   只推进冲突组状态，不改写 Reviewer 的 PROPOSED 决策行；
-- * 冲突组新增 version 乐观锁：并发裁决只有一个生效，输家拿 409 + 最新版本；
-- * 会话新增 idempotency_key：客户端为一次「发起审查」生成的键，重复点击不会
--   产生第二个审查会话。

ALTER TABLE change_review_conflict_groups
  ADD COLUMN IF NOT EXISTS version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1);

ALTER TABLE change_review_sessions
  ADD COLUMN IF NOT EXISTS idempotency_key VARCHAR(128);

CREATE UNIQUE INDEX IF NOT EXISTS idx_change_review_sessions_idempotency
  ON change_review_sessions (tenant_id, idempotency_key)
  WHERE idempotency_key IS NOT NULL;

CREATE TABLE IF NOT EXISTS change_review_conflict_arbitrations (
  id UUID PRIMARY KEY,
  tenant_id UUID NOT NULL REFERENCES tenants(id),
  session_id UUID NOT NULL,
  conflict_group_id UUID NOT NULL,
  action VARCHAR(24) NOT NULL
    CHECK (action IN ('KEEP_MEMBER','KEEP_ALL','REJECT_ALL','ESCALATE','REOPEN')),
  status VARCHAR(24) NOT NULL
    CHECK (status IN ('open','resolved','escalated')),
  canonical_finding_id UUID,
  rationale TEXT NOT NULL DEFAULT '',
  previous_version INTEGER NOT NULL CHECK (previous_version >= 1),
  new_version INTEGER NOT NULL CHECK (new_version >= 1),
  actor_user_id UUID NOT NULL,
  request_id VARCHAR(128),
  request_hash CHAR(64) NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (tenant_id, id),
  UNIQUE (tenant_id, request_hash),
  FOREIGN KEY (tenant_id, session_id)
    REFERENCES change_review_sessions(tenant_id, id) ON DELETE CASCADE,
  FOREIGN KEY (tenant_id, conflict_group_id)
    REFERENCES change_review_conflict_groups(tenant_id, id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_conflict_arbitrations_group
  ON change_review_conflict_arbitrations (tenant_id, conflict_group_id, created_at);

DO $$
BEGIN
  EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', 'change_review_conflict_arbitrations');
  EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', 'change_review_conflict_arbitrations');
  EXECUTE format(
    'CREATE POLICY tenant_isolation ON %I '
    'USING (tenant_id = nullif(current_setting(''app.tenant_id'',true),'''')::uuid) '
    'WITH CHECK (tenant_id = nullif(current_setting(''app.tenant_id'',true),'''')::uuid)',
    'change_review_conflict_arbitrations'
  );
END $$;

GRANT SELECT, INSERT ON change_review_conflict_arbitrations TO ipx_app;
