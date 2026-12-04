-- PLG-06：插件运行时实例。
--
-- 一个插件版本在同一租户下至多一个活动实例（partial unique index）。
-- mode: process（默认，Unix Socket RPC 子进程）| container（Docker CLI）。
-- state 对齐 desktop local-mcp 的状态语义：starting|ready|degraded|stopping|
-- stopped|error|backoff。socket_path 是宿主与插件通信的唯一通道。
--
-- 注意：本表只记录「运行时视图」；生命周期三态中的 install/authorization
-- 由 plugins.state（V124）承载，二者不可互相替代。

CREATE TABLE IF NOT EXISTS plugin_runtime_instances (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    plugin_id UUID NOT NULL REFERENCES plugins(id) ON DELETE CASCADE,
    version_id UUID NOT NULL REFERENCES plugin_versions(id) ON DELETE CASCADE,
    mode VARCHAR(16) NOT NULL,
    state VARCHAR(32) NOT NULL DEFAULT 'starting',
    socket_path TEXT NOT NULL DEFAULT '',
    pid INT,
    container_ref VARCHAR(255),
    restarts INT NOT NULL DEFAULT 0,
    last_error TEXT,
    started_at TIMESTAMPTZ,
    last_health_at TIMESTAMPTZ,
    stopped_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_plugin_runtime_active
    ON plugin_runtime_instances(tenant_id, plugin_id)
    WHERE state NOT IN ('stopped', 'error');
CREATE INDEX IF NOT EXISTS idx_plugin_runtime_state
    ON plugin_runtime_instances(tenant_id, plugin_id, state);

ALTER TABLE plugin_runtime_instances ENABLE ROW LEVEL SECURITY;
ALTER TABLE plugin_runtime_instances FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_isolation ON plugin_runtime_instances;
CREATE POLICY tenant_isolation ON plugin_runtime_instances
    USING (tenant_id = nullif(current_setting('app.tenant_id',true),'')::uuid)
    WITH CHECK (tenant_id = nullif(current_setting('app.tenant_id',true),'')::uuid);

GRANT SELECT, INSERT, UPDATE, DELETE ON plugin_runtime_instances TO ipx_app;
