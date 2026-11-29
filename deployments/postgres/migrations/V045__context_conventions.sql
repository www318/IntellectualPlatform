-- IPX Context：企业规范与历史经验（Context Engine 的"常驻"上下文）。
--
-- 上下文的其余来源已经各有归属：用户偏好存在 agent_memories（按人、按 Agent），
-- 项目事实存在 facts（时序 + 文档 ACL），企业技能存在 skill_definitions（按问题
-- 关键词匹配后注入）。缺的是与具体问题无关、但每次规划与回答都必须遵守的规则
-- （开发规范）和可复用的排障/交付经验。
--
-- 不复用 skill_definitions 是因为语义相反：技能需要"匹配到才注入"，规范需要
-- "常驻注入"。混在一起会让技能选择器把规范当成候选技能打分，也可能因为关键词
-- 不重合而漏掉必须遵守的规则。

CREATE TABLE IF NOT EXISTS context_conventions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    kind VARCHAR(16) NOT NULL DEFAULT 'convention'
        CHECK (kind IN ('convention', 'experience')),
    scope VARCHAR(16) NOT NULL DEFAULT 'tenant'
        CHECK (scope IN ('tenant', 'department', 'agent')),
    department_id UUID,
    agent_id UUID,
    title VARCHAR(200) NOT NULL,
    content TEXT NOT NULL,
    priority INTEGER NOT NULL DEFAULT 50 CHECK (priority BETWEEN 0 AND 100),
    status VARCHAR(16) NOT NULL DEFAULT 'active'
        CHECK (status IN ('active', 'archived')),
    created_by UUID,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE(tenant_id, id),
    UNIQUE(tenant_id, kind, title),
    CHECK (scope <> 'department' OR department_id IS NOT NULL),
    CHECK (scope <> 'agent' OR agent_id IS NOT NULL),
    FOREIGN KEY(tenant_id, agent_id) REFERENCES agent_definitions(tenant_id, id) ON DELETE CASCADE,
    FOREIGN KEY(tenant_id, department_id) REFERENCES departments(tenant_id, id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_context_conventions_tenant_kind
    ON context_conventions(tenant_id, kind, priority DESC);

ALTER TABLE context_conventions ENABLE ROW LEVEL SECURITY;
ALTER TABLE context_conventions FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_isolation ON context_conventions;
CREATE POLICY tenant_isolation ON context_conventions
    USING (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid);

GRANT SELECT, INSERT, UPDATE, DELETE ON context_conventions TO ipx_app;
