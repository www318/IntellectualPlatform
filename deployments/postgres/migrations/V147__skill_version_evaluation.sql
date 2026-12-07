-- E2E-06-06-01：Skill Version 评估记录与工具快照。
--
-- 06-05 已保证版本不可变，但 validation_status 只是创建时的结论，无法承载
-- 后续复验（工具注册变化、作用域目标删除、人工复核）。本迁移新增：
-- * skill_versions.required_tools：版本自己的工具声明快照，指纹复算不再依赖
--   当前 skill_definitions.manifest_json；
-- * skill_versions.parent_version_id 历史回填：06-05 之前缺失父链的版本按
--   version-1 补齐；
-- * skill_version_evaluations：只追加的验证记录，每次复验都留痕。
--
-- 注意：pre-V147 版本没有工具快照，required_tools 保持空数组，以匹配 V146
-- 回填的内容指纹；验证器会对这类历史版本回退到当前 manifest 复算。

ALTER TABLE skill_versions
    ADD COLUMN IF NOT EXISTS required_tools JSONB NOT NULL DEFAULT '[]'::jsonb;

-- V146 让 skill_versions 变为 append-only（BEFORE UPDATE 直接 RAISE）。
-- 这里只做一次受控的父链回填，因此必须在该 UPDATE 期间临时关闭触发器，
-- 回填后立刻恢复；否则新装库与升级库都会在 V147 失败。
ALTER TABLE skill_versions DISABLE TRIGGER skill_versions_append_only_trigger;

UPDATE skill_versions v
SET parent_version_id = p.id
FROM skill_versions p
WHERE v.parent_version_id IS NULL
  AND v.version > 1
  AND p.tenant_id = v.tenant_id
  AND p.skill_id = v.skill_id
  AND p.version = v.version - 1;

ALTER TABLE skill_versions ENABLE TRIGGER skill_versions_append_only_trigger;

ALTER TABLE skill_versions DROP CONSTRAINT IF EXISTS skill_versions_tenant_id_id_key;
ALTER TABLE skill_versions ADD CONSTRAINT skill_versions_tenant_id_id_key UNIQUE (tenant_id, id);

CREATE TABLE IF NOT EXISTS skill_version_evaluations (
    id UUID PRIMARY KEY,
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    skill_id UUID NOT NULL,
    version_id UUID NOT NULL,
    version INTEGER NOT NULL,
    content_hash CHAR(64) NOT NULL,
    verdict VARCHAR(16) NOT NULL CHECK (verdict IN ('passed', 'failed')),
    score NUMERIC(4,3) NOT NULL CHECK (score >= 0 AND score <= 1),
    checks JSONB NOT NULL DEFAULT '{}'::jsonb,
    evaluator_id UUID,
    note VARCHAR(500) NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    FOREIGN KEY (tenant_id, skill_id)
        REFERENCES skill_definitions(tenant_id, id) ON DELETE CASCADE,
    FOREIGN KEY (tenant_id, version_id)
        REFERENCES skill_versions(tenant_id, id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_skill_version_evaluations_version
    ON skill_version_evaluations (tenant_id, skill_id, version DESC, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_skill_version_evaluations_verdict
    ON skill_version_evaluations (tenant_id, verdict, created_at DESC);

ALTER TABLE skill_version_evaluations ENABLE ROW LEVEL SECURITY;
ALTER TABLE skill_version_evaluations FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_isolation ON skill_version_evaluations;
CREATE POLICY tenant_isolation ON skill_version_evaluations
    USING (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid);

GRANT SELECT, INSERT, UPDATE, DELETE ON skill_version_evaluations TO ipx_app;

CREATE OR REPLACE FUNCTION skill_version_evaluations_append_only() RETURNS trigger AS $$
BEGIN
    IF TG_OP = 'UPDATE' THEN
        RAISE EXCEPTION 'skill_version_evaluations rows are append-only';
    END IF;
    IF EXISTS (
        SELECT 1 FROM skill_versions
        WHERE tenant_id = OLD.tenant_id AND id = OLD.version_id
    ) THEN
        RAISE EXCEPTION 'evaluations can only be removed with their version';
    END IF;
    RETURN OLD;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS skill_version_evaluations_append_only_trigger
    ON skill_version_evaluations;
CREATE TRIGGER skill_version_evaluations_append_only_trigger
    BEFORE UPDATE OR DELETE ON skill_version_evaluations
    FOR EACH ROW EXECUTE FUNCTION skill_version_evaluations_append_only();
