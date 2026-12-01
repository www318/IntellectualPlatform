-- 受控命令执行：高风险设备工具，默认不授权。
--
-- 1. 给所有现有租户补上工具定义；新租户由 `seed_agent_platform` 写入。
-- 2. 绑定到所有现有 Agent，并强制 requires_approval：即使权限模式是 auto，
--    每次命令也必须由用户在手机或桌面审批。
--
-- tool_definitions / agent_tool_bindings 启用了 FORCE RLS，而 Flyway 使用的
-- ipx_app 不是表 owner。逐租户设置 app.tenant_id 后再写入，避免跨租户插入被
-- RLS 拒绝；不要改成一条不带租户上下文的 INSERT ... SELECT FROM tenants。
--
-- 设备是否真的能执行由 `device_capabilities` 控制；迁移不会自动授权任何设备。

DO $$
DECLARE
    tenant RECORD;
    command_tool_id UUID;
BEGIN
    FOR tenant IN SELECT id FROM tenants LOOP
        PERFORM set_config('app.tenant_id', tenant.id::text, true);
        INSERT INTO tool_definitions(id,tenant_id,name,version,description,input_schema_json,transport,risk_level)
        VALUES (
            gen_random_uuid(), tenant.id, 'local_run_command', '1.0.0',
            'Run a shell command inside the authorised workspace on the user computer. The command runs with the user OS permissions and must be approved for every call. 在用户电脑上运行命令：工作区内执行，逐次审批',
            '{"type":"object","properties":{"command":{"type":"string","minLength":1,"maxLength":8192},"timeout_ms":{"type":"integer","minimum":1000,"maximum":300000}},"required":["command"],"additionalProperties":false}'::jsonb,
            'device', 'HIGH'
        )
        ON CONFLICT (tenant_id,name,version) DO NOTHING;

        SELECT id INTO command_tool_id
        FROM tool_definitions
        WHERE tenant_id = tenant.id AND name = 'local_run_command' AND version = '1.0.0';

        IF command_tool_id IS NOT NULL THEN
            INSERT INTO agent_tool_bindings(id,tenant_id,agent_id,tool_id,enabled,requires_approval)
            SELECT gen_random_uuid(), a.tenant_id, a.id, command_tool_id, TRUE, TRUE
            FROM agent_definitions a
            WHERE a.tenant_id = tenant.id AND a.status = 'active'
            ON CONFLICT (agent_id,tool_id) DO UPDATE
            SET enabled = TRUE, requires_approval = TRUE;
        END IF;
    END LOOP;
    PERFORM set_config('app.tenant_id', '', true);
END $$;
