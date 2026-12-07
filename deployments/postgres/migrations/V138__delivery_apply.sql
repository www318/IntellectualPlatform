-- E2E-05c：受控 Worktree Apply。
--
-- 边界：
-- * 只消费 05b 的交付授权（authorization_id + gate_fingerprint），任何授权漂移
--   都必须在 API 层被拒绝；本表不做门禁判断，只固化“发生了什么”。
-- * Apply 记录是**追加式**：每次真正尝试写入 Worktree 都新增一行；status 只做
--   applying -> applied / partial / failed 的生命周期迁移，不覆盖历史结果。
-- * plan_snapshot 在写入任何文件之前落库：进程中断后，重试可以据此把已经写入
--   的文件识别为 already_applied，而不是靠重新推断 Diff 的旧文本。
-- * 同一请求（tenant + request_hash）只允许一行，重放返回原记录。
-- * 不执行 git commit / CI：05d 才允许推进提交与合并。

CREATE TABLE IF NOT EXISTS change_review_delivery_applies (
  id UUID PRIMARY KEY,
  tenant_id UUID NOT NULL REFERENCES tenants(id),
  session_id UUID NOT NULL,
  digest_id UUID NOT NULL,
  authorization_id UUID NOT NULL,
  gate_fingerprint CHAR(64) NOT NULL,
  worktree_id UUID NOT NULL,
  device_id UUID NOT NULL,
  plan_hash CHAR(64) NOT NULL,
  plan_snapshot JSONB NOT NULL DEFAULT '{}'::jsonb,
  status VARCHAR(16) NOT NULL
    CHECK (status IN ('applying','applied','partial','failed')),
  file_count INTEGER NOT NULL DEFAULT 0,
  applied_count INTEGER NOT NULL DEFAULT 0,
  already_applied_count INTEGER NOT NULL DEFAULT 0,
  failed_count INTEGER NOT NULL DEFAULT 0,
  error TEXT NOT NULL DEFAULT '',
  actor_user_id UUID NOT NULL,
  request_id VARCHAR(128),
  request_hash CHAR(64) NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  completed_at TIMESTAMPTZ,
  UNIQUE (tenant_id, id),
  UNIQUE (tenant_id, request_hash),
  FOREIGN KEY (tenant_id, session_id)
    REFERENCES change_review_sessions(tenant_id, id) ON DELETE CASCADE,
  FOREIGN KEY (tenant_id, digest_id)
    REFERENCES change_digests(tenant_id, id) ON DELETE CASCADE,
  FOREIGN KEY (tenant_id, authorization_id)
    REFERENCES change_review_delivery_authorizations(tenant_id, id) ON DELETE CASCADE,
  FOREIGN KEY (tenant_id, worktree_id)
    REFERENCES agent_worktrees(tenant_id, id) ON DELETE CASCADE,
  FOREIGN KEY (tenant_id, device_id)
    REFERENCES devices(tenant_id, id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_delivery_applies_session
  ON change_review_delivery_applies (tenant_id, session_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_delivery_applies_worktree
  ON change_review_delivery_applies (tenant_id, worktree_id, created_at DESC);

CREATE TABLE IF NOT EXISTS change_review_delivery_apply_files (
  id UUID PRIMARY KEY,
  tenant_id UUID NOT NULL REFERENCES tenants(id),
  apply_id UUID NOT NULL,
  path VARCHAR(4096) NOT NULL,
  change_kind VARCHAR(16) NOT NULL,
  status VARCHAR(20) NOT NULL
    CHECK (status IN ('applied','already_applied','failed')),
  before_sha256 CHAR(64) NOT NULL DEFAULT '',
  after_sha256 CHAR(64) NOT NULL DEFAULT '',
  backup VARCHAR(500) NOT NULL DEFAULT '',
  error TEXT NOT NULL DEFAULT '',
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (tenant_id, id),
  UNIQUE (tenant_id, apply_id, path),
  FOREIGN KEY (tenant_id, apply_id)
    REFERENCES change_review_delivery_applies(tenant_id, id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_delivery_apply_files_apply
  ON change_review_delivery_apply_files (tenant_id, apply_id);

DO $$
DECLARE t TEXT;
BEGIN
  FOREACH t IN ARRAY ARRAY[
    'change_review_delivery_applies', 'change_review_delivery_apply_files'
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

GRANT SELECT, INSERT, UPDATE ON change_review_delivery_applies TO ipx_app;
GRANT SELECT, INSERT ON change_review_delivery_apply_files TO ipx_app;
