-- IPX Workspace 与 Artifact：Agent 的独立工作区，以及可交付成果的版本台账。
--
-- Workspace 让 Agent 有"自己的工作目录"，而不是把中间文件塞进知识库；
-- Artifact 记录最终交付物（报告、表格、演示文稿）的版本、校验和与下载审计。
-- 文件内容本身在对象存储，这里只保存元数据，因此表可以按租户 RLS 隔离。

CREATE TABLE IF NOT EXISTS agent_workspaces (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    owner_user_id UUID,
    agent_id UUID,
    name VARCHAR(120) NOT NULL DEFAULT 'workspace',
    status VARCHAR(16) NOT NULL DEFAULT 'active',
    file_count INTEGER NOT NULL DEFAULT 0,
    byte_count BIGINT NOT NULL DEFAULT 0,
    quota_files INTEGER NOT NULL DEFAULT 200,
    quota_bytes BIGINT NOT NULL DEFAULT 67108864,
    run_id UUID,
    snapshot_key TEXT,
    last_activity_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE(tenant_id, id),
    UNIQUE(tenant_id, agent_id, owner_user_id),
    FOREIGN KEY(tenant_id, agent_id) REFERENCES agent_definitions(tenant_id, id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_agent_workspaces_tenant_owner
    ON agent_workspaces(tenant_id, owner_user_id, last_activity_at DESC);
CREATE INDEX IF NOT EXISTS idx_agent_workspaces_expiry
    ON agent_workspaces(expires_at) WHERE status = 'active';

CREATE TABLE IF NOT EXISTS artifacts (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    workspace_id UUID,
    agent_id UUID,
    run_id UUID,
    created_by UUID,
    artifact_key VARCHAR(160) NOT NULL,
    name VARCHAR(200) NOT NULL,
    filename VARCHAR(255) NOT NULL,
    media_type VARCHAR(160) NOT NULL,
    size_bytes BIGINT NOT NULL,
    sha256 CHAR(64) NOT NULL,
    object_key TEXT NOT NULL,
    version INTEGER NOT NULL DEFAULT 1,
    parent_id UUID,
    status VARCHAR(16) NOT NULL DEFAULT 'ready',
    metadata_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE(tenant_id, id),
    UNIQUE(tenant_id, artifact_key, version)
);

CREATE INDEX IF NOT EXISTS idx_artifacts_tenant_created ON artifacts(tenant_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_artifacts_tenant_key ON artifacts(tenant_id, artifact_key, version DESC);

-- 下载是敏感动作：谁在什么时候取走了哪一版交付物，必须可追溯。
CREATE TABLE IF NOT EXISTS artifact_events (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    artifact_id UUID NOT NULL,
    actor_user_id UUID,
    event VARCHAR(40) NOT NULL,
    detail_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE(tenant_id, id),
    FOREIGN KEY(tenant_id, artifact_id) REFERENCES artifacts(tenant_id, id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_artifact_events_artifact ON artifact_events(artifact_id, created_at DESC);

ALTER TABLE agent_workspaces ENABLE ROW LEVEL SECURITY;
ALTER TABLE agent_workspaces FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_isolation ON agent_workspaces;
CREATE POLICY tenant_isolation ON agent_workspaces
    USING (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid);

ALTER TABLE artifacts ENABLE ROW LEVEL SECURITY;
ALTER TABLE artifacts FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_isolation ON artifacts;
CREATE POLICY tenant_isolation ON artifacts
    USING (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid);

ALTER TABLE artifact_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE artifact_events FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_isolation ON artifact_events;
CREATE POLICY tenant_isolation ON artifact_events
    USING (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid);

GRANT SELECT, INSERT, UPDATE, DELETE ON agent_workspaces TO ipx_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON artifacts TO ipx_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON artifact_events TO ipx_app;

-- 工作区与交付物是本地能力（目录隔离 + 对象存储），不依赖任何第三方服务，
-- 因此工具定义随迁移常驻，新建租户由 database.seed_agent_platform 写入同一份。
--
-- 但这些工具会写文件、产生可下载成果，属于"动作"而不是"问答"：不默认绑定到
-- 知识助手，由管理员按数字员工的职责显式授权。默认绑定会让确定性规划器在
-- 普通问答里匹配到写入工具（CJK 单字重合即可命中），把纯问答变成写操作。
INSERT INTO tool_definitions(id,tenant_id,name,version,description,input_schema_json,transport,risk_level)
SELECT gen_random_uuid(), t.id, 'workspace_write', '1.0.0',
       'Write or append a file inside the Agent workspace. 工作区写入：中间结果、草稿与产物文件',
       '{"type":"object","properties":{"path":{"type":"string","minLength":1,"maxLength":240},"content":{"type":"string"},"encoding":{"type":"string","enum":["utf8","base64"]},"append":{"type":"boolean"}},"required":["path","content"],"additionalProperties":false}'::jsonb,
       'builtin', 'LOW'
FROM tenants t
ON CONFLICT (tenant_id,name,version) DO NOTHING;

INSERT INTO tool_definitions(id,tenant_id,name,version,description,input_schema_json,transport,risk_level)
SELECT gen_random_uuid(), t.id, 'workspace_read', '1.0.0',
       'Read a file from the Agent workspace. 工作区读取：按相对路径取回内容',
       '{"type":"object","properties":{"path":{"type":"string","minLength":1,"maxLength":240},"max_bytes":{"type":"integer","minimum":1,"maximum":1048576}},"required":["path"],"additionalProperties":false}'::jsonb,
       'builtin', 'LOW'
FROM tenants t
ON CONFLICT (tenant_id,name,version) DO NOTHING;

INSERT INTO tool_definitions(id,tenant_id,name,version,description,input_schema_json,transport,risk_level)
SELECT gen_random_uuid(), t.id, 'workspace_list', '1.0.0',
       'List files in the Agent workspace. 工作区目录：查看已有文件与用量',
       '{"type":"object","properties":{"path":{"type":"string","maxLength":240}},"additionalProperties":false}'::jsonb,
       'builtin', 'LOW'
FROM tenants t
ON CONFLICT (tenant_id,name,version) DO NOTHING;

INSERT INTO tool_definitions(id,tenant_id,name,version,description,input_schema_json,transport,risk_level)
SELECT gen_random_uuid(), t.id, 'publish_artifact', '1.0.0',
       'Publish a deliverable (report, spreadsheet, deck) as a versioned artifact with a download link. 交付物发布：生成带版本与校验和的成果',
       '{"type":"object","properties":{"name":{"type":"string","minLength":2,"maxLength":200},"filename":{"type":"string","maxLength":255},"media_type":{"type":"string","maxLength":160},"path":{"type":"string","maxLength":240},"content":{"type":"string"}},"required":["name"],"additionalProperties":false}'::jsonb,
       'builtin', 'LOW'
FROM tenants t
ON CONFLICT (tenant_id,name,version) DO NOTHING;
