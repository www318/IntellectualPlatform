-- E2E-06-04：经验注入需要项目作用域与可信度标注。
--
-- context_conventions 原本只有 tenant / department / agent 三种作用域，经验
-- 只能"全租户常驻"；本次增加：
--   * scope='project' + project_id：项目级经验只注入到该项目的运行；
--   * trust_level：由模型归纳/历史执行提取的经验标为 low，注入时必须与
--     "系统指令"隔离（见 services/context_engine/bundle.py）；
--   * source_ref：回指来源 Memory（memory:<id>），撤销时据此归档。
--
-- 标题唯一性从"全租户"改为"同一作用域内唯一"：不同项目可以有同名经验，
-- 未设置 project_id 的历史行语义保持不变。

ALTER TABLE context_conventions ADD COLUMN IF NOT EXISTS project_id UUID;
ALTER TABLE context_conventions ADD COLUMN IF NOT EXISTS trust_level VARCHAR(16) NOT NULL DEFAULT 'trusted';
ALTER TABLE context_conventions ADD COLUMN IF NOT EXISTS source_ref VARCHAR(200) NOT NULL DEFAULT '';

ALTER TABLE context_conventions DROP CONSTRAINT IF EXISTS context_conventions_scope_check;
ALTER TABLE context_conventions ADD CONSTRAINT context_conventions_scope_check
  CHECK (scope IN ('tenant', 'department', 'agent', 'project'));

ALTER TABLE context_conventions DROP CONSTRAINT IF EXISTS context_conventions_trust_level_check;
ALTER TABLE context_conventions ADD CONSTRAINT context_conventions_trust_level_check
  CHECK (trust_level IN ('trusted', 'low'));

ALTER TABLE context_conventions DROP CONSTRAINT IF EXISTS context_conventions_project_scope_check;
ALTER TABLE context_conventions ADD CONSTRAINT context_conventions_project_scope_check
  CHECK (scope <> 'project' OR project_id IS NOT NULL);

ALTER TABLE context_conventions DROP CONSTRAINT IF EXISTS context_conventions_tenant_id_kind_title_key;
CREATE UNIQUE INDEX IF NOT EXISTS uq_context_conventions_tenant_title
  ON context_conventions (tenant_id, kind, title) WHERE project_id IS NULL;
CREATE UNIQUE INDEX IF NOT EXISTS uq_context_conventions_project_title
  ON context_conventions (tenant_id, kind, title, project_id) WHERE project_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_context_conventions_project
  ON context_conventions (tenant_id, project_id, kind, status, priority DESC);
