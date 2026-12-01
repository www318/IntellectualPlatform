-- 运行时角色只通过 RLS 访问租户数据，表级权限必须显式授予。
GRANT SELECT, INSERT, UPDATE, DELETE ON pairing_grants TO ipx_app;
