-- 逐文件变更审阅：一轮 Agent 本地改写形成一条 change set。
--
-- 为什么单独存：git 工作区只能回答「现在有哪些改动」，回答不了
-- 「这一轮 Agent 改了哪些文件、当时的新建/覆盖状态、修改前备份在哪、
--  人是否接受」。工具调用账本里有结果，但没有审阅结论，也没有把
-- 同一路径的多次写入收敛成一条可决策的记录。
--
-- 决策只记录人工结论；文件内容的还原仍由设备端用 backup 完成，
-- 服务端不假定自己能看到用户磁盘。

CREATE TABLE IF NOT EXISTS change_sets (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    run_id UUID NOT NULL,
    created_by UUID REFERENCES users(id) ON DELETE SET NULL,
    status VARCHAR(16) NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'accepted', 'rejected', 'partial')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    decided_at TIMESTAMPTZ,
    decided_by UUID REFERENCES users(id) ON DELETE SET NULL,
    UNIQUE (tenant_id, run_id)
);

CREATE INDEX IF NOT EXISTS idx_change_sets_run ON change_sets(tenant_id, run_id);

CREATE TABLE IF NOT EXISTS change_set_files (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    change_set_id UUID NOT NULL REFERENCES change_sets(id) ON DELETE CASCADE,
    path TEXT NOT NULL,
    created BOOLEAN NOT NULL DEFAULT FALSE,
    bytes BIGINT NOT NULL DEFAULT 0,
    backup TEXT NOT NULL DEFAULT '',
    decision VARCHAR(16) NOT NULL DEFAULT 'pending'
        CHECK (decision IN ('pending', 'accepted', 'rejected')),
    note TEXT NOT NULL DEFAULT '',
    decided_at TIMESTAMPTZ,
    decided_by UUID REFERENCES users(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (change_set_id, path)
);

CREATE INDEX IF NOT EXISTS idx_change_set_files_set ON change_set_files(tenant_id, change_set_id);

DO $$
DECLARE t TEXT;
BEGIN
    FOREACH t IN ARRAY ARRAY['change_sets', 'change_set_files'] LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', t);
        EXECUTE format(
            'CREATE POLICY tenant_isolation ON %I '
            'USING (tenant_id = nullif(current_setting(''app.tenant_id'', true), '''')::uuid) '
            'WITH CHECK (tenant_id = nullif(current_setting(''app.tenant_id'', true), '''')::uuid)',
            t
        );
        EXECUTE format('GRANT SELECT, INSERT, UPDATE, DELETE ON %I TO ipx_app', t);
    END LOOP;
END $$;
