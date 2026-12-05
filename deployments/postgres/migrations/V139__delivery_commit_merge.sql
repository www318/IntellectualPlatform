-- E2E-05d：受控 Commit / CI 门禁 / Merge。
--
-- 边界：
-- * 只消费 05c 的成功 Apply（status='applied'）；commit / merge 都必须能追溯到
--   一条仍然有效的交付授权（gate_fingerprint 重新校验）。
-- * 三张表都是**追加式**：成功一次记一行；同一请求（tenant + request_hash）
--   只允许一行，重放返回原记录。失败不落行，以 409 + 设备错误文本返回，
--   失败恢复留给 E2E-05e。
-- * CI 是本地受控校验门禁：commit 后服务端通过设备只读工具逐文件比对
--   HEAD 内容 SHA-256 与 Apply 计划的 afterSha256；merge 必须引用一条
--   result='verified' 的 CI 记录。
-- * 不 push 远端、不触发外部 CI。

CREATE TABLE IF NOT EXISTS change_review_delivery_commits (
  id UUID PRIMARY KEY,
  tenant_id UUID NOT NULL REFERENCES tenants(id),
  session_id UUID NOT NULL,
  digest_id UUID NOT NULL,
  apply_id UUID NOT NULL,
  authorization_id UUID NOT NULL,
  gate_fingerprint CHAR(64) NOT NULL,
  worktree_id UUID NOT NULL,
  device_id UUID NOT NULL,
  branch VARCHAR(200) NOT NULL,
  parent_head CHAR(64) NOT NULL,
  commit_hash CHAR(64) NOT NULL,
  message TEXT NOT NULL,
  file_count INTEGER NOT NULL DEFAULT 0,
  status VARCHAR(16) NOT NULL DEFAULT 'committed'
    CHECK (status IN ('committed')),
  actor_user_id UUID NOT NULL,
  request_id VARCHAR(128),
  request_hash CHAR(64) NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (tenant_id, id),
  UNIQUE (tenant_id, request_hash),
  FOREIGN KEY (tenant_id, session_id)
    REFERENCES change_review_sessions(tenant_id, id) ON DELETE CASCADE,
  FOREIGN KEY (tenant_id, digest_id)
    REFERENCES change_digests(tenant_id, id) ON DELETE CASCADE,
  FOREIGN KEY (tenant_id, apply_id)
    REFERENCES change_review_delivery_applies(tenant_id, id) ON DELETE CASCADE,
  FOREIGN KEY (tenant_id, authorization_id)
    REFERENCES change_review_delivery_authorizations(tenant_id, id) ON DELETE CASCADE,
  FOREIGN KEY (tenant_id, worktree_id)
    REFERENCES agent_worktrees(tenant_id, id) ON DELETE CASCADE,
  FOREIGN KEY (tenant_id, device_id)
    REFERENCES devices(tenant_id, id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_delivery_commits_session
  ON change_review_delivery_commits (tenant_id, session_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_delivery_commits_apply
  ON change_review_delivery_commits (tenant_id, apply_id);

CREATE TABLE IF NOT EXISTS change_review_delivery_ci_runs (
  id UUID PRIMARY KEY,
  tenant_id UUID NOT NULL REFERENCES tenants(id),
  session_id UUID NOT NULL,
  commit_id UUID NOT NULL,
  worktree_id UUID NOT NULL,
  device_id UUID NOT NULL,
  result VARCHAR(16) NOT NULL CHECK (result IN ('verified','failed')),
  checks JSONB NOT NULL DEFAULT '[]'::jsonb,
  error TEXT NOT NULL DEFAULT '',
  actor_user_id UUID NOT NULL,
  request_id VARCHAR(128),
  request_hash CHAR(64) NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (tenant_id, id),
  UNIQUE (tenant_id, request_hash),
  FOREIGN KEY (tenant_id, session_id)
    REFERENCES change_review_sessions(tenant_id, id) ON DELETE CASCADE,
  FOREIGN KEY (tenant_id, commit_id)
    REFERENCES change_review_delivery_commits(tenant_id, id) ON DELETE CASCADE,
  FOREIGN KEY (tenant_id, worktree_id)
    REFERENCES agent_worktrees(tenant_id, id) ON DELETE CASCADE,
  FOREIGN KEY (tenant_id, device_id)
    REFERENCES devices(tenant_id, id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_delivery_ci_runs_commit
  ON change_review_delivery_ci_runs (tenant_id, commit_id, created_at DESC);

CREATE TABLE IF NOT EXISTS change_review_delivery_merges (
  id UUID PRIMARY KEY,
  tenant_id UUID NOT NULL REFERENCES tenants(id),
  session_id UUID NOT NULL,
  commit_id UUID NOT NULL,
  ci_run_id UUID NOT NULL,
  worktree_id UUID NOT NULL,
  device_id UUID NOT NULL,
  target_branch VARCHAR(200) NOT NULL,
  branch VARCHAR(200) NOT NULL,
  merged_commit CHAR(64) NOT NULL,
  head_after CHAR(64) NOT NULL,
  message TEXT NOT NULL,
  status VARCHAR(16) NOT NULL DEFAULT 'merged'
    CHECK (status IN ('merged')),
  actor_user_id UUID NOT NULL,
  request_id VARCHAR(128),
  request_hash CHAR(64) NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (tenant_id, id),
  UNIQUE (tenant_id, request_hash),
  FOREIGN KEY (tenant_id, session_id)
    REFERENCES change_review_sessions(tenant_id, id) ON DELETE CASCADE,
  FOREIGN KEY (tenant_id, commit_id)
    REFERENCES change_review_delivery_commits(tenant_id, id) ON DELETE CASCADE,
  FOREIGN KEY (tenant_id, ci_run_id)
    REFERENCES change_review_delivery_ci_runs(tenant_id, id) ON DELETE CASCADE,
  FOREIGN KEY (tenant_id, worktree_id)
    REFERENCES agent_worktrees(tenant_id, id) ON DELETE CASCADE,
  FOREIGN KEY (tenant_id, device_id)
    REFERENCES devices(tenant_id, id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_delivery_merges_session
  ON change_review_delivery_merges (tenant_id, session_id, created_at DESC);

DO $$
DECLARE t TEXT;
BEGIN
  FOREACH t IN ARRAY ARRAY[
    'change_review_delivery_commits',
    'change_review_delivery_ci_runs',
    'change_review_delivery_merges'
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

GRANT SELECT, INSERT, UPDATE ON change_review_delivery_commits TO ipx_app;
GRANT SELECT, INSERT, UPDATE ON change_review_delivery_ci_runs TO ipx_app;
GRANT SELECT, INSERT, UPDATE ON change_review_delivery_merges TO ipx_app;
