-- E2E-06-05-04：Skill Version 不可变契约。
--
-- 目标（见 docs/engineering/e2e-06-05-domain-contract.md §1.4）：
-- * 每个版本带规范内容指纹 content_hash 与父版本 parent_version_id；
-- * validation_status 记录发布前验证结果；
-- * 已发布版本不允许 UPDATE/DELETE（数据库触发器，不只靠代码约定）；
-- * 删除技能身份时，其历史版本随身份级联删除，但任何直接改写仍被拒绝。
--
-- 回填：旧版本没有指纹，按与 Python domain.content_hash 相同的字段集合
-- （name/description/content/scope/project_id/required_tools=[]）计算；
-- 历史版本没有 required_tools 快照，因此空数组是唯一诚实的选择。

ALTER TABLE skill_versions ADD COLUMN IF NOT EXISTS project_id UUID;
ALTER TABLE skill_versions ADD COLUMN IF NOT EXISTS content_hash CHAR(64) NOT NULL DEFAULT '';
ALTER TABLE skill_versions ADD COLUMN IF NOT EXISTS parent_version_id UUID;
ALTER TABLE skill_versions
    ADD COLUMN IF NOT EXISTS validation_status VARCHAR(16) NOT NULL DEFAULT 'pending';

UPDATE skill_versions v
SET project_id = d.project_id
FROM skill_definitions d
WHERE v.tenant_id = d.tenant_id AND v.skill_id = d.id AND v.project_id IS NULL;

UPDATE skill_versions
SET content_hash = encode(
    sha256(convert_to(
        format(
            '{"content":%s,"description":%s,"name":%s,"project_id":%s,"required_tools":[],"scope":%s}',
            to_json(content)::text,
            to_json(description)::text,
            to_json(name)::text,
            COALESCE(to_json(project_id::text)::text, 'null'),
            to_json(scope)::text
        ),
        'UTF8'
    )),
    'hex'
)
WHERE content_hash = '';

UPDATE skill_versions
SET validation_status = 'passed'
WHERE validation_status = 'pending' AND status = 'published';

ALTER TABLE skill_versions DROP CONSTRAINT IF EXISTS skill_versions_validation_status_check;
ALTER TABLE skill_versions ADD CONSTRAINT skill_versions_validation_status_check
    CHECK (validation_status IN ('pending', 'passed', 'failed'));

CREATE INDEX IF NOT EXISTS idx_skill_versions_parent
    ON skill_versions (tenant_id, skill_id, parent_version_id);

CREATE OR REPLACE FUNCTION skill_versions_append_only() RETURNS trigger AS $$
BEGIN
    IF TG_OP = 'UPDATE' THEN
        RAISE EXCEPTION 'skill_versions rows are immutable';
    END IF;
    -- 只有技能身份本身被删除时才允许级联删除历史；直接删除版本被拒绝。
    IF EXISTS (
        SELECT 1 FROM skill_definitions
        WHERE tenant_id = OLD.tenant_id AND id = OLD.skill_id
    ) THEN
        RAISE EXCEPTION 'skill_versions rows can only be removed with their skill';
    END IF;
    RETURN OLD;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS skill_versions_append_only_trigger ON skill_versions;
CREATE TRIGGER skill_versions_append_only_trigger
    BEFORE UPDATE OR DELETE ON skill_versions
    FOR EACH ROW EXECUTE FUNCTION skill_versions_append_only();
