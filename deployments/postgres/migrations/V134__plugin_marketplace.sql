-- PLG-11：插件市场上架与审核。
--
-- 三张表（不复用注册表，市场是跨插件的发布面）：
--   plugin_listings   —— 目录条目：tenant|public 可见性、published 指针、
--                        latest_version_id 指向可安装版本；
--   plugin_submissions—— 上架提交：submitted|in_review|approved|rejected|
--                        published|withdrawn，状态只经 marketplace.py 推进；
--   plugin_reviews    —— 审核时间线（谁在何时做了什么），审计与回溯用。
--
-- RLS：listings 的 public+published 行对所有租户可见（市场目录的跨租户面）；
-- submissions / reviews 严格租户隔离。

CREATE TABLE IF NOT EXISTS plugin_listings (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    plugin_id UUID NOT NULL REFERENCES plugins(id) ON DELETE CASCADE,
    title VARCHAR(200) NOT NULL,
    summary VARCHAR(2000) NOT NULL DEFAULT '',
    category VARCHAR(64) NOT NULL DEFAULT '',
    visibility VARCHAR(16) NOT NULL DEFAULT 'tenant'
        CHECK (visibility IN ('tenant', 'public')),
    published BOOLEAN NOT NULL DEFAULT false,
    latest_version_id UUID REFERENCES plugin_versions(id) ON DELETE SET NULL,
    publisher VARCHAR(200) NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, plugin_id)
);

CREATE INDEX IF NOT EXISTS idx_plugin_listings_catalog
    ON plugin_listings(published, visibility, category);

CREATE TABLE IF NOT EXISTS plugin_submissions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    plugin_id UUID NOT NULL REFERENCES plugins(id) ON DELETE CASCADE,
    version_id UUID REFERENCES plugin_versions(id) ON DELETE SET NULL,
    status VARCHAR(16) NOT NULL DEFAULT 'submitted'
        CHECK (status IN ('submitted', 'in_review', 'approved',
                          'rejected', 'published', 'withdrawn')),
    note TEXT NOT NULL DEFAULT '',
    decided_by UUID,
    decided_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_plugin_submissions_status
    ON plugin_submissions(tenant_id, status, created_at DESC);

CREATE TABLE IF NOT EXISTS plugin_reviews (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    submission_id UUID NOT NULL REFERENCES plugin_submissions(id) ON DELETE CASCADE,
    actor UUID,
    action VARCHAR(32) NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_plugin_reviews_submission
    ON plugin_reviews(tenant_id, submission_id, created_at);

ALTER TABLE plugin_listings ENABLE ROW LEVEL SECURITY;
ALTER TABLE plugin_listings FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_isolation ON plugin_listings;
CREATE POLICY tenant_isolation ON plugin_listings
    USING (
        tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid
        OR (published AND visibility = 'public')
    )
    WITH CHECK (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid);

ALTER TABLE plugin_submissions ENABLE ROW LEVEL SECURITY;
ALTER TABLE plugin_submissions FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_isolation ON plugin_submissions;
CREATE POLICY tenant_isolation ON plugin_submissions
    USING (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid);

ALTER TABLE plugin_reviews ENABLE ROW LEVEL SECURITY;
ALTER TABLE plugin_reviews FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_isolation ON plugin_reviews;
CREATE POLICY tenant_isolation ON plugin_reviews
    USING (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid);

GRANT SELECT, INSERT, UPDATE, DELETE ON plugin_listings TO ipx_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON plugin_submissions TO ipx_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON plugin_reviews TO ipx_app;
