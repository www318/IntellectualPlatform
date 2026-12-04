-- PLG-03：插件安装任务（异步 job）。
--
-- 安装/升级/卸载/启停是可能耗时且必须幂等的操作，HTTP 只入队（202），
-- 由 services.plugin_platform.worker 认领执行。租约（lease_until/worker_id）
-- 保证 worker 崩溃后任务可被重新认领；idempotency_key 保证重复提交幂等。

CREATE TABLE IF NOT EXISTS plugin_install_jobs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    plugin_id UUID NOT NULL REFERENCES plugins(id) ON DELETE CASCADE,
    version_id UUID REFERENCES plugin_versions(id) ON DELETE SET NULL,
    action VARCHAR(32) NOT NULL,
    status VARCHAR(32) NOT NULL DEFAULT 'queued',
    attempts INT NOT NULL DEFAULT 0,
    max_attempts INT NOT NULL DEFAULT 3,
    lease_until TIMESTAMPTZ,
    worker_id VARCHAR(64),
    progress JSONB NOT NULL DEFAULT '{}'::jsonb,
    error TEXT,
    idempotency_key VARCHAR(200) NOT NULL,
    requested_by UUID,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE(tenant_id, idempotency_key)
);

CREATE INDEX IF NOT EXISTS idx_plugin_install_jobs_claim
    ON plugin_install_jobs(status, lease_until, created_at);
CREATE INDEX IF NOT EXISTS idx_plugin_install_jobs_plugin
    ON plugin_install_jobs(tenant_id, plugin_id, created_at DESC);

ALTER TABLE plugin_install_jobs ENABLE ROW LEVEL SECURITY;
ALTER TABLE plugin_install_jobs FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_isolation ON plugin_install_jobs;
CREATE POLICY tenant_isolation ON plugin_install_jobs
    USING (tenant_id = nullif(current_setting('app.tenant_id',true),'')::uuid)
    WITH CHECK (tenant_id = nullif(current_setting('app.tenant_id',true),'')::uuid);

GRANT SELECT, INSERT, UPDATE, DELETE ON plugin_install_jobs TO ipx_app;
