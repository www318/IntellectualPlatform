-- Workspace Coder can persist requested edits to the user's local project.
-- The device must still be online and grant each capability independently;
-- both write tools remain approval-required.
DO $$
DECLARE
    tenant RECORD;
    coder_id UUID;
    local_tool RECORD;
BEGIN
    FOR tenant IN SELECT id FROM tenants LOOP
        PERFORM set_config('app.tenant_id', tenant.id::text, true);

        SELECT id INTO coder_id
        FROM agent_definitions
        WHERE tenant_id = tenant.id AND name = 'Workspace Coder' AND status = 'active';

        IF coder_id IS NOT NULL THEN
            FOR local_tool IN
                SELECT id FROM tool_definitions
                WHERE tenant_id = tenant.id AND version = '1.0.0'
                  AND name IN ('local_write_file', 'local_apply_patch')
            LOOP
                INSERT INTO agent_tool_bindings(
                    id,tenant_id,agent_id,tool_id,enabled,requires_approval
                ) VALUES (
                    gen_random_uuid(),tenant.id,coder_id,local_tool.id,TRUE,TRUE
                )
                ON CONFLICT (agent_id,tool_id) DO UPDATE
                SET enabled = TRUE, requires_approval = TRUE;
            END LOOP;
        END IF;
    END LOOP;

    PERFORM set_config('app.tenant_id', '', true);
END $$;
