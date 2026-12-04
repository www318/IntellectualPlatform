-- Batch 1：固定 Finding 数据契约并引入不可覆盖的版本历史。
--
-- 边界语义：
-- * change_review_findings 仍保存「当前记录」，原有查询接口不变；
-- * source_agent_id = 谁发现；canonical_finding_id = 属于哪个去重组；
-- * reviewer_decision = 独立裁决（Batch 3 使用），不覆盖原始 Finding；
-- * change_review_finding_versions 保存每次写入的完整快照，原始 Agent 输出永不丢失。
-- 并发写入用 findings.version 做乐观锁，并在事务内 SELECT ... FOR UPDATE 序列化。

ALTER TABLE change_review_findings
  ADD COLUMN IF NOT EXISTS status VARCHAR(32) NOT NULL DEFAULT 'raw',
  ADD COLUMN IF NOT EXISTS evidence JSONB NOT NULL DEFAULT '{}'::jsonb,
  ADD COLUMN IF NOT EXISTS raw_payload JSONB NOT NULL DEFAULT '{}'::jsonb,
  ADD COLUMN IF NOT EXISTS reviewer_decision VARCHAR(32) NOT NULL DEFAULT '',
  ADD COLUMN IF NOT EXISTS version INTEGER NOT NULL DEFAULT 1,
  ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ NOT NULL DEFAULT now();

DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint
    WHERE conname = 'change_review_findings_status_check'
      AND conrelid = 'change_review_findings'::regclass
  ) THEN
    ALTER TABLE change_review_findings ADD CONSTRAINT change_review_findings_status_check
      CHECK (status IN ('raw', 'validated', 'reviewed'));
  END IF;
  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint
    WHERE conname = 'change_review_findings_version_check'
      AND conrelid = 'change_review_findings'::regclass
  ) THEN
    ALTER TABLE change_review_findings ADD CONSTRAINT change_review_findings_version_check
      CHECK (version >= 1);
  END IF;
END $$;

CREATE TABLE IF NOT EXISTS change_review_finding_versions (
  id UUID PRIMARY KEY,
  tenant_id UUID NOT NULL REFERENCES tenants(id),
  finding_id UUID NOT NULL,
  version INTEGER NOT NULL CHECK (version >= 1),
  snapshot JSONB NOT NULL DEFAULT '{}'::jsonb,
  reason TEXT NOT NULL DEFAULT '',
  created_by UUID REFERENCES users(id) ON DELETE SET NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (tenant_id, id),
  UNIQUE (tenant_id, finding_id, version),
  FOREIGN KEY (tenant_id, finding_id)
    REFERENCES change_review_findings(tenant_id, id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_change_review_finding_versions_finding
  ON change_review_finding_versions (tenant_id, finding_id, version);

DO $$
BEGIN
  ALTER TABLE change_review_finding_versions ENABLE ROW LEVEL SECURITY;
  ALTER TABLE change_review_finding_versions FORCE ROW LEVEL SECURITY;
  DROP POLICY IF EXISTS tenant_isolation ON change_review_finding_versions;
  CREATE POLICY tenant_isolation ON change_review_finding_versions
    USING (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid);
  GRANT SELECT, INSERT, UPDATE, DELETE ON change_review_finding_versions TO ipx_app;
END $$;
