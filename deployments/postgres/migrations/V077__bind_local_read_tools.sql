-- Let the default Knowledge Assistant inspect the user's explicitly authorized
-- desktop workspace. Runtime filtering still requires an online device and a
-- granted local_read_file/local_list_dir capability; no device grant is added.

DO $$
DECLARE
    tenant RECORD;
    agent RECORD;
    local_tool RECORD;
BEGIN
    FOR tenant IN SELECT id FROM tenants LOOP
        PERFORM set_config('app.tenant_id', tenant.id::text, true);

        FOR agent IN
            SELECT id FROM agent_definitions
            WHERE tenant_id = tenant.id AND name = 'Knowledge Assistant' AND status = 'active'
        LOOP
            FOR local_tool IN
                SELECT id FROM tool_definitions
                WHERE tenant_id = tenant.id AND version = '1.0.0'
                  AND name IN ('local_read_file', 'local_list_dir')
            LOOP
                INSERT INTO agent_tool_bindings(id,tenant_id,agent_id,tool_id,enabled,requires_approval)
                VALUES (gen_random_uuid(), tenant.id, agent.id, local_tool.id, TRUE, FALSE)
                ON CONFLICT (agent_id,tool_id) DO UPDATE
                SET enabled = TRUE, requires_approval = FALSE;
            END LOOP;
        END LOOP;
    END LOOP;

    PERFORM set_config('app.tenant_id', '', true);
END $$;
