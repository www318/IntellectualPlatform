-- E2E-05b：人工审批与交付授权。
--
-- 边界：
-- * 人工裁决仍写 change_review_human_decisions（追加式），本迁移只补两类信息：
--   1. resolution_id —— 该人工动作针对的冲突裁决（NEEDS_HUMAN 闭环），
--      供交付门禁判断“冲突是否已被人工处理”；
--   2. 交付授权表 —— 人工对「本次 Diff 可否进入受控 Apply/Commit」的显式决定。
-- * 授权是**追加式**记录：APPROVE / WAIVE / REJECT 都新增一行，永不改写历史；
--   当前有效授权 = 最新一行，且 gate_fingerprint 必须与重新评估的当前门禁一致。
-- * 同一请求（tenant + request_hash）只允许一行，重放返回原记录，不重复授权。
-- * 门禁快照随授权冻结，05c 的 worktree apply 以授权 ID + 指纹为准，
--   不能只凭“曾经批准过”跨越后续新增决策。

ALTER TABLE change_review_human_decisions
  ADD COLUMN IF NOT EXISTS resolution_id UUID;

DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint WHERE conname = 'fk_human_decisions_resolution'
  ) THEN
    ALTER TABLE change_review_human_decisions
      ADD CONSTRAINT fk_human_decisions_resolution
      FOREIGN KEY (tenant_id, resolution_id)
      REFERENCES change_review_conflict_resolutions(tenant_id, id) ON DELETE CASCADE;
  END IF;
END $$;

CREATE INDEX IF NOT EXISTS idx_human_decisions_resolution
  ON change_review_human_decisions (tenant_id, resolution_id, sequence);

CREATE TABLE IF NOT EXISTS change_review_delivery_authorizations (
  id UUID PRIMARY KEY,
  tenant_id UUID NOT NULL REFERENCES tenants(id),
  session_id UUID NOT NULL,
  digest_id UUID NOT NULL,
  decision_run_id UUID,
  action VARCHAR(16) NOT NULL
    CHECK (action IN ('APPROVE','WAIVE','REJECT')),
  -- 授权时的门禁评估指纹：后续任何决策 / 验证 / 冲突变化都会改变指纹，
  -- 从而使旧授权自动失效，必须重新确认。
  gate_fingerprint CHAR(64) NOT NULL,
  gate_snapshot JSONB NOT NULL DEFAULT '{}'::jsonb,
  waived_blockers JSONB NOT NULL DEFAULT '[]'::jsonb,
  reason TEXT NOT NULL DEFAULT '',
  actor_user_id UUID NOT NULL,
  request_id VARCHAR(128),
  request_hash CHAR(64) NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (tenant_id, id),
  UNIQUE (tenant_id, request_hash),
  FOREIGN KEY (tenant_id, session_id)
    REFERENCES change_review_sessions(tenant_id, id) ON DELETE CASCADE,
  FOREIGN KEY (tenant_id, digest_id)
    REFERENCES change_digests(tenant_id, id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_delivery_authorizations_session
  ON change_review_delivery_authorizations (tenant_id, session_id, created_at DESC);

DO $$
BEGIN
  EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', 'change_review_delivery_authorizations');
  EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', 'change_review_delivery_authorizations');
  EXECUTE format(
    'CREATE POLICY tenant_isolation ON %I '
    'USING (tenant_id = nullif(current_setting(''app.tenant_id'',true),'''')::uuid) '
    'WITH CHECK (tenant_id = nullif(current_setting(''app.tenant_id'',true),'''')::uuid)',
    'change_review_delivery_authorizations'
  );
END $$;

GRANT SELECT, INSERT ON change_review_delivery_authorizations TO ipx_app;
