-- Batch 2：Finding 冲突组与成员关系。
--
-- 冲突组不是新的报告实体，而是「同一问题在多个 Agent 之间的一致性视图」：
-- * conflict_type 标记冲突类别（重复、严重度、判定、证据、分类）；
-- * 成员表保留每个原始 Finding 的角色（lead / duplicate / disputed）；
-- * resolution 只记录确定性结论，语义裁决留给 Batch 3 的 Reviewer。

CREATE TABLE IF NOT EXISTS change_review_conflict_groups (
  id UUID PRIMARY KEY,
  tenant_id UUID NOT NULL REFERENCES tenants(id),
  session_id UUID NOT NULL REFERENCES change_review_sessions(id) ON DELETE CASCADE,
  conflict_type VARCHAR(32) NOT NULL,
  canonical_finding_id UUID,
  status VARCHAR(24) NOT NULL DEFAULT 'open',
  resolution VARCHAR(32) NOT NULL DEFAULT '',
  resolution_reason TEXT NOT NULL DEFAULT '',
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  resolved_at TIMESTAMPTZ,
  UNIQUE (tenant_id, id)
);

CREATE INDEX IF NOT EXISTS idx_change_review_conflict_groups_session
  ON change_review_conflict_groups (tenant_id, session_id, conflict_type);

CREATE TABLE IF NOT EXISTS change_review_conflict_members (
  id UUID PRIMARY KEY,
  tenant_id UUID NOT NULL REFERENCES tenants(id),
  conflict_group_id UUID NOT NULL
    REFERENCES change_review_conflict_groups(id) ON DELETE CASCADE,
  finding_id UUID NOT NULL
    REFERENCES change_review_findings(id) ON DELETE CASCADE,
  role VARCHAR(24) NOT NULL DEFAULT 'member',
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (tenant_id, id),
  UNIQUE (tenant_id, conflict_group_id, finding_id)
);

CREATE INDEX IF NOT EXISTS idx_change_review_conflict_members_group
  ON change_review_conflict_members (tenant_id, conflict_group_id);

DO $$
DECLARE t TEXT;
BEGIN
  FOREACH t IN ARRAY ARRAY['change_review_conflict_groups', 'change_review_conflict_members'] LOOP
    EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
    EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', t);
    EXECUTE format('DROP POLICY IF EXISTS tenant_isolation ON %I', t);
    EXECUTE format(
      'CREATE POLICY tenant_isolation ON %I '
      'USING (tenant_id = nullif(current_setting(''app.tenant_id'', true), '''')::uuid) '
      'WITH CHECK (tenant_id = nullif(current_setting(''app.tenant_id'', true), '''')::uuid)',
      t
    );
    EXECUTE format('GRANT SELECT, INSERT, UPDATE, DELETE ON %I TO ipx_app', t);
  END LOOP;
END $$;
