-- E2E-06-05-01：Skill Candidate 领域模型（来源映射 + 项目作用域）。
--
-- 背景见 docs/engineering/e2e-06-05-domain-contract.md：
-- * 候选必须能表达"多个 Run / Delivery 共同贡献一个技能"，原来的
--   UNIQUE(tenant_id, run_id) 与 run_id NOT NULL 都不成立；
-- * 候选必须有结构化字段（purpose/preconditions/steps/required_tools/
--   expected_outputs/failure_handling），不能只有一段自由文本；
-- * 技能增加 project 作用域，与 E2E-06-04 的项目级经验保持一致；
-- * 新表 skill_candidate_sources 承担多来源证据，候选本身不再绑定单个 Run。
--
-- 兼容处理：已有候选的 dedupe_key 由 run_id 回填；run_id 改为可空以支持
-- 无 Run 的 Delivery 来源；历史行行为不变。

-- ---------------------------------------------------------------- 技能身份
ALTER TABLE skill_definitions ADD COLUMN IF NOT EXISTS project_id UUID;

ALTER TABLE skill_definitions DROP CONSTRAINT IF EXISTS skill_definitions_scope_check;
ALTER TABLE skill_definitions ADD CONSTRAINT skill_definitions_scope_check
    CHECK (scope IN ('personal', 'agent', 'department', 'enterprise', 'public', 'project'));

ALTER TABLE skill_definitions DROP CONSTRAINT IF EXISTS skill_definitions_scope_target_check;
ALTER TABLE skill_definitions ADD CONSTRAINT skill_definitions_scope_target_check
    CHECK (
        (scope = 'personal' AND owner_user_id IS NOT NULL) OR
        (scope = 'agent' AND agent_id IS NOT NULL) OR
        (scope = 'department' AND department_id IS NOT NULL) OR
        (scope = 'project' AND project_id IS NOT NULL) OR
        (scope IN ('enterprise', 'public'))
    );

CREATE INDEX IF NOT EXISTS idx_skill_definitions_project
    ON skill_definitions (tenant_id, project_id, status);

-- ---------------------------------------------------------------- 候选字段
ALTER TABLE skill_candidates ADD COLUMN IF NOT EXISTS skill_id UUID;
ALTER TABLE skill_candidates ADD COLUMN IF NOT EXISTS project_id UUID;
ALTER TABLE skill_candidates ADD COLUMN IF NOT EXISTS dedupe_key CHAR(64);
ALTER TABLE skill_candidates ADD COLUMN IF NOT EXISTS purpose VARCHAR(500) NOT NULL DEFAULT '';
ALTER TABLE skill_candidates ADD COLUMN IF NOT EXISTS preconditions JSONB NOT NULL DEFAULT '[]'::jsonb;
ALTER TABLE skill_candidates ADD COLUMN IF NOT EXISTS steps JSONB NOT NULL DEFAULT '[]'::jsonb;
ALTER TABLE skill_candidates ADD COLUMN IF NOT EXISTS required_tools JSONB NOT NULL DEFAULT '[]'::jsonb;
ALTER TABLE skill_candidates ADD COLUMN IF NOT EXISTS expected_outputs JSONB NOT NULL DEFAULT '[]'::jsonb;
ALTER TABLE skill_candidates ADD COLUMN IF NOT EXISTS failure_handling TEXT NOT NULL DEFAULT '';
ALTER TABLE skill_candidates ADD COLUMN IF NOT EXISTS content_hash CHAR(64) NOT NULL DEFAULT '';
ALTER TABLE skill_candidates ADD COLUMN IF NOT EXISTS confidence REAL NOT NULL DEFAULT 0.5;
ALTER TABLE skill_candidates ADD COLUMN IF NOT EXISTS published_version_id UUID;

ALTER TABLE skill_candidates DROP CONSTRAINT IF EXISTS skill_candidates_confidence_check;
ALTER TABLE skill_candidates ADD CONSTRAINT skill_candidates_confidence_check
    CHECK (confidence >= 0 AND confidence <= 1);

ALTER TABLE skill_candidates DROP CONSTRAINT IF EXISTS skill_candidates_scope_check;
ALTER TABLE skill_candidates ADD CONSTRAINT skill_candidates_scope_check
    CHECK (scope IN ('personal', 'agent', 'department', 'enterprise', 'public', 'project'));

ALTER TABLE skill_candidates DROP CONSTRAINT IF EXISTS skill_candidates_status_check;
ALTER TABLE skill_candidates ADD CONSTRAINT skill_candidates_status_check
    CHECK (status IN ('pending', 'evaluated', 'changes_requested', 'published', 'rejected'));

-- ---------------------------------------------------- 多来源：取消单 Run 绑定
ALTER TABLE skill_candidates DROP CONSTRAINT IF EXISTS skill_candidates_tenant_id_run_id_key;
ALTER TABLE skill_candidates DROP CONSTRAINT IF EXISTS skill_candidates_tenant_id_run_id_fkey;
ALTER TABLE skill_candidates ALTER COLUMN run_id DROP NOT NULL;

UPDATE skill_candidates
SET dedupe_key = encode(sha256(convert_to(run_id::text, 'UTF8')), 'hex')
WHERE dedupe_key IS NULL AND run_id IS NOT NULL;

UPDATE skill_candidates
SET dedupe_key = encode(sha256(convert_to(id::text, 'UTF8')), 'hex')
WHERE dedupe_key IS NULL;

ALTER TABLE skill_candidates ALTER COLUMN dedupe_key SET NOT NULL;
ALTER TABLE skill_candidates DROP CONSTRAINT IF EXISTS skill_candidates_tenant_dedupe_key;
ALTER TABLE skill_candidates ADD CONSTRAINT skill_candidates_tenant_dedupe_key
    UNIQUE (tenant_id, dedupe_key);

-- 复合外键目标：来源表按 (tenant_id, candidate_id) 引用候选。
ALTER TABLE skill_candidates DROP CONSTRAINT IF EXISTS skill_candidates_tenant_id_id_key;
ALTER TABLE skill_candidates ADD CONSTRAINT skill_candidates_tenant_id_id_key
    UNIQUE (tenant_id, id);

CREATE INDEX IF NOT EXISTS idx_skill_candidates_project
    ON skill_candidates (tenant_id, project_id, status, created_at DESC);

-- ---------------------------------------------------------------- 来源表
CREATE TABLE IF NOT EXISTS skill_candidate_sources (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    candidate_id UUID NOT NULL,
    source_type VARCHAR(24) NOT NULL
        CHECK (source_type IN ('run', 'team_run', 'delivery', 'experience_session')),
    source_id UUID NOT NULL,
    project_id UUID,
    evidence_ref VARCHAR(200) NOT NULL DEFAULT '',
    contribution VARCHAR(200) NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, candidate_id, source_type, source_id),
    FOREIGN KEY (tenant_id, candidate_id)
        REFERENCES skill_candidates(tenant_id, id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_skill_candidate_sources_source
    ON skill_candidate_sources (tenant_id, source_type, source_id);

ALTER TABLE skill_candidate_sources ENABLE ROW LEVEL SECURITY;
ALTER TABLE skill_candidate_sources FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_isolation ON skill_candidate_sources;
CREATE POLICY tenant_isolation ON skill_candidate_sources
    USING (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid);

GRANT SELECT, INSERT, UPDATE, DELETE ON skill_candidate_sources TO ipx_app;
