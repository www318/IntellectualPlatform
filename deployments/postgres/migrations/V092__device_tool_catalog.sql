-- §6.5 设备目录发布：设备上报本地 MCP 工具，服务端登记工具与路由。
--
-- 设计要点：
-- * 目录按设备保存 revision，旧 revision 的重复上报必须被拒绝，避免乱序覆盖；
-- * 工具定义仍写 tool_definitions，模型只能看到登记后的工具 ID；
-- * 路由单独存 (device_id, local_service_id, remote_name, revision)，执行时据此
--   投递，客户端不能通过上报覆盖租户或设备身份。

CREATE TABLE IF NOT EXISTS device_tool_catalogs (
  device_id UUID PRIMARY KEY,
  tenant_id UUID NOT NULL,
  revision BIGINT NOT NULL DEFAULT 0,
  published_at TIMESTAMPTZ,
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE(tenant_id,device_id),
  FOREIGN KEY(tenant_id,device_id) REFERENCES devices(tenant_id,id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_device_tool_catalogs_tenant
  ON device_tool_catalogs(tenant_id,updated_at DESC);

CREATE TABLE IF NOT EXISTS device_tool_routes (
  tool_id UUID PRIMARY KEY REFERENCES tool_definitions(id) ON DELETE CASCADE,
  tenant_id UUID NOT NULL,
  device_id UUID NOT NULL,
  local_service_id VARCHAR(128) NOT NULL,
  remote_name VARCHAR(200) NOT NULL,
  display_name VARCHAR(200) NOT NULL DEFAULT '',
  revision BIGINT NOT NULL,
  schema_digest CHAR(64) NOT NULL,
  input_schema_json JSONB NOT NULL,
  risk_level VARCHAR(16) NOT NULL DEFAULT 'MEDIUM'
    CHECK (risk_level IN ('LOW','MEDIUM','HIGH','CRITICAL')),
  active BOOLEAN NOT NULL DEFAULT TRUE,
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE(tenant_id,device_id,local_service_id,remote_name),
  FOREIGN KEY(tenant_id,device_id) REFERENCES devices(tenant_id,id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_device_tool_routes_device
  ON device_tool_routes(tenant_id,device_id,active);

DO $$ DECLARE t TEXT; BEGIN
 FOREACH t IN ARRAY ARRAY['device_tool_catalogs','device_tool_routes'] LOOP
  EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY',t);
  EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY',t);
  EXECUTE format('CREATE POLICY tenant_isolation ON %I USING (tenant_id=nullif(current_setting(''app.tenant_id'',true),'''')::uuid) WITH CHECK (tenant_id=nullif(current_setting(''app.tenant_id'',true),'''')::uuid)',t);
 END LOOP; END $$;

GRANT SELECT,INSERT,UPDATE,DELETE ON device_tool_catalogs,device_tool_routes TO ipx_app;
