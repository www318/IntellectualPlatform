-- IPX Desktop：设备注册表、能力授权与本地工具调用记录。
--
-- 设备由用户主动出站连接到 device-gateway，服务端从不反向拨号；因此这里的
-- 表只保存"这台设备是谁、被授权做什么、最近一次在什么时候出现"，不保存任何
-- 可用于连入用户电脑的地址。

-- V013 的约束只允许 builtin / mcp；本地工具的 transport 是 device。不放开这条
-- 约束，下面两条 INSERT 在已有租户的库上会直接失败（新库因为还没有租户而看不
-- 出问题，等到注册第一个租户时才炸）。
ALTER TABLE tool_definitions DROP CONSTRAINT IF EXISTS tool_definitions_transport_check;
ALTER TABLE tool_definitions ADD CONSTRAINT tool_definitions_transport_check
  CHECK (transport IN ('builtin','mcp','device'));

CREATE TABLE IF NOT EXISTS devices (
  id UUID PRIMARY KEY,
  tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  name VARCHAR(120) NOT NULL,
  platform VARCHAR(40) NOT NULL DEFAULT '',
  -- active 才能连接；revoked 立即失效，用于丢失设备后的吊销。
  status VARCHAR(16) NOT NULL DEFAULT 'active' CHECK (status IN ('active','revoked')),
  -- 用户在本机授权的工作区根目录；设备侧仍会独立校验一次。
  workspace TEXT NOT NULL DEFAULT '',
  fingerprint CHAR(64) NOT NULL DEFAULT '',
  last_seen_at TIMESTAMPTZ,
  created_by UUID NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE(tenant_id,id),
  FOREIGN KEY(tenant_id,created_by) REFERENCES users(tenant_id,id)
);
CREATE INDEX IF NOT EXISTS idx_devices_tenant ON devices(tenant_id,status);

CREATE TABLE IF NOT EXISTS device_capabilities (
  tenant_id UUID NOT NULL,
  device_id UUID NOT NULL,
  tool_name VARCHAR(120) NOT NULL,
  granted BOOLEAN NOT NULL DEFAULT TRUE,
  -- 额外约束，例如只允许某个子目录；空串表示按设备工作区。
  scope TEXT NOT NULL DEFAULT '',
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY(device_id,tool_name),
  FOREIGN KEY(tenant_id,device_id) REFERENCES devices(tenant_id,id) ON DELETE CASCADE
);

-- 每次下发到设备的调用都留一行，便于事后追溯"哪台机器被要求做了什么"。
-- device_id 允许为空：没有在线设备时（status='offline'）没有可归属的机器，
-- 但"这次调用没人接"同样需要留痕，所以不能强制指向一个不存在的 UUID。
CREATE TABLE IF NOT EXISTS device_requests (
  id UUID PRIMARY KEY,
  tenant_id UUID NOT NULL,
  device_id UUID,
  tool_name VARCHAR(120) NOT NULL,
  status VARCHAR(20) NOT NULL CHECK (status IN ('pending','ok','failed','timeout','offline')),
  arguments_json JSONB NOT NULL DEFAULT '{}'::jsonb,
  result_bytes BIGINT NOT NULL DEFAULT 0,
  error TEXT,
  run_id UUID,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  completed_at TIMESTAMPTZ,
  FOREIGN KEY(tenant_id,device_id) REFERENCES devices(tenant_id,id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_device_requests_device ON device_requests(tenant_id,device_id,created_at DESC);

DO $$ DECLARE t TEXT; BEGIN
 FOREACH t IN ARRAY ARRAY['devices','device_capabilities','device_requests'] LOOP
  EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY',t);
  EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY',t);
  EXECUTE format('CREATE POLICY tenant_isolation ON %I USING (tenant_id=nullif(current_setting(''app.tenant_id'',true),'''')::uuid) WITH CHECK (tenant_id=nullif(current_setting(''app.tenant_id'',true),'''')::uuid)',t);
 END LOOP; END $$;

GRANT SELECT,INSERT,UPDATE,DELETE ON devices,device_capabilities,device_requests TO ipx_app;

-- 本地工具定义。transport='device' 由服务端执行器路由到用户设备；这里不默认
-- 绑定到任何 Agent，避免在设备离线时把普通问答路由到它。
INSERT INTO tool_definitions(id,tenant_id,name,version,description,input_schema_json,transport,risk_level)
SELECT gen_random_uuid(), t.id, 'local_read_file', '1.0.0',
       'Read a text file from the user''s authorised local workspace on their own computer',
       '{"type":"object","properties":{"path":{"type":"string","minLength":1}},"required":["path"],"additionalProperties":false}'::jsonb,
       'device', 'LOW'
FROM tenants t
ON CONFLICT (tenant_id,name,version) DO NOTHING;

INSERT INTO tool_definitions(id,tenant_id,name,version,description,input_schema_json,transport,risk_level)
SELECT gen_random_uuid(), t.id, 'local_list_dir', '1.0.0',
       'List files and directories inside the user''s authorised local workspace',
       '{"type":"object","properties":{"path":{"type":"string"}},"additionalProperties":false}'::jsonb,
       'device', 'LOW'
FROM tenants t
ON CONFLICT (tenant_id,name,version) DO NOTHING;
