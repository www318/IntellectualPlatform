-- E2E-05e：交付审计与失败恢复。
--
-- 边界：
-- * 恢复记录是**追加式**的：撤销一次 Apply、还原单个文件、清理一个 Worktree
--   都新增一行，保留完整证据链；不修改 05c/05d 的既有记录。
-- * ROLLBACK_APPLY 只允许撤销**尚未 commit** 的 Apply；已提交的交付必须走
--   git revert，不在本表能力范围内。
-- * CLEANUP 记录保存目录与分支的分别结果：目录移除成功但分支未合并时，
--   状态是 partial，而不是把分支强删。
-- * 设备端执行前一律做全量预检（当前内容 SHA-256、backup 存在、路径在
--   files_scope 内），预检失败不写入任何文件。

CREATE TABLE IF NOT EXISTS change_review_delivery_recoveries (
  id UUID PRIMARY KEY,
  tenant_id UUID NOT NULL REFERENCES tenants(id),
  session_id UUID NOT NULL,
  worktree_id UUID NOT NULL,
  device_id UUID NOT NULL,
  kind VARCHAR(24) NOT NULL
    CHECK (kind IN ('ROLLBACK_APPLY','RESTORE_FILE')),
  apply_id UUID NOT NULL,
  status VARCHAR(16) NOT NULL
    CHECK (status IN ('recovered','partial','failed')),
  files JSONB NOT NULL DEFAULT '[]'::jsonb,
  error TEXT NOT NULL DEFAULT '',
  actor_user_id UUID NOT NULL,
  request_id VARCHAR(128),
  request_hash CHAR(64) NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (tenant_id, id),
  UNIQUE (tenant_id, request_hash),
  FOREIGN KEY (tenant_id, session_id)
    REFERENCES change_review_sessions(tenant_id, id) ON DELETE CASCADE,
  FOREIGN KEY (tenant_id, apply_id)
    REFERENCES change_review_delivery_applies(tenant_id, id) ON DELETE CASCADE,
  FOREIGN KEY (tenant_id, worktree_id)
    REFERENCES agent_worktrees(tenant_id, id) ON DELETE CASCADE,
  FOREIGN KEY (tenant_id, device_id)
    REFERENCES devices(tenant_id, id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_delivery_recoveries_apply
  ON change_review_delivery_recoveries (tenant_id, apply_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_delivery_recoveries_session
  ON change_review_delivery_recoveries (tenant_id, session_id, created_at DESC);

CREATE TABLE IF NOT EXISTS change_review_delivery_cleanups (
  id UUID PRIMARY KEY,
  tenant_id UUID NOT NULL REFERENCES tenants(id),
  session_id UUID NOT NULL,
  worktree_id UUID NOT NULL,
  device_id UUID NOT NULL,
  branch VARCHAR(200) NOT NULL,
  path_removed BOOLEAN NOT NULL DEFAULT false,
  branch_removed BOOLEAN NOT NULL DEFAULT false,
  branch_error TEXT NOT NULL DEFAULT '',
  status VARCHAR(16) NOT NULL
    CHECK (status IN ('removed','partial','failed')),
  error TEXT NOT NULL DEFAULT '',
  actor_user_id UUID NOT NULL,
  request_id VARCHAR(128),
  request_hash CHAR(64) NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (tenant_id, id),
  UNIQUE (tenant_id, request_hash),
  FOREIGN KEY (tenant_id, session_id)
    REFERENCES change_review_sessions(tenant_id, id) ON DELETE CASCADE,
  FOREIGN KEY (tenant_id, worktree_id)
    REFERENCES agent_worktrees(tenant_id, id) ON DELETE CASCADE,
  FOREIGN KEY (tenant_id, device_id)
    REFERENCES devices(tenant_id, id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_delivery_cleanups_session
  ON change_review_delivery_cleanups (tenant_id, session_id, created_at DESC);

DO $$
DECLARE t TEXT;
BEGIN
  FOREACH t IN ARRAY ARRAY[
    'change_review_delivery_recoveries',
    'change_review_delivery_cleanups'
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

GRANT SELECT, INSERT ON change_review_delivery_recoveries TO ipx_app;
GRANT SELECT, INSERT ON change_review_delivery_cleanups TO ipx_app;
