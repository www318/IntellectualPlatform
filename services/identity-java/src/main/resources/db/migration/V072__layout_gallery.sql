-- 布局画廊：租户内共享的整窗布局。
--
-- 一份记录就是一整扇窗口：并排哪些视图、检查器与终端是否展开。document 只
-- 描述 UI 布局，不携带 Task / Run 等业务 id；读取侧按 schemaVersion 校验。
CREATE TABLE IF NOT EXISTS layout_gallery (
    id UUID PRIMARY KEY,
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    owner_id UUID REFERENCES users(id) ON DELETE SET NULL,
    name VARCHAR(80) NOT NULL,
    summary VARCHAR(240) NOT NULL DEFAULT '',
    document JSONB NOT NULL,
    visibility VARCHAR(16) NOT NULL DEFAULT 'tenant',
    install_count INTEGER NOT NULL DEFAULT 0,
    star_count INTEGER NOT NULL DEFAULT 0,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, id)
);

CREATE INDEX IF NOT EXISTS idx_layout_gallery_recent
    ON layout_gallery(tenant_id, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_layout_gallery_popular
    ON layout_gallery(tenant_id, install_count DESC, star_count DESC, created_at DESC);

ALTER TABLE layout_gallery ENABLE ROW LEVEL SECURITY;
ALTER TABLE layout_gallery FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_isolation ON layout_gallery;
CREATE POLICY tenant_isolation ON layout_gallery
    USING (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid);

GRANT SELECT, INSERT, UPDATE, DELETE ON layout_gallery TO ipx_app;

-- 收藏是用户 × 布局的一条关系；复合主键让重复收藏天然幂等。
CREATE TABLE IF NOT EXISTS layout_gallery_stars (
    tenant_id UUID NOT NULL,
    layout_id UUID NOT NULL,
    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, layout_id, user_id),
    FOREIGN KEY (tenant_id, layout_id) REFERENCES layout_gallery(tenant_id, id) ON DELETE CASCADE
);

ALTER TABLE layout_gallery_stars ENABLE ROW LEVEL SECURITY;
ALTER TABLE layout_gallery_stars FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_isolation ON layout_gallery_stars;
CREATE POLICY tenant_isolation ON layout_gallery_stars
    USING (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid);

GRANT SELECT, INSERT, UPDATE, DELETE ON layout_gallery_stars TO ipx_app;
