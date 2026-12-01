-- Bringing another app to the foreground interrupts the user's active desktop.
-- It must remain an explicit per-call approval, including in auto permission mode.
DO $$
DECLARE
    tenant RECORD;
BEGIN
    FOR tenant IN SELECT id FROM tenants LOOP
        PERFORM set_config('app.tenant_id', tenant.id::text, true);

        UPDATE tool_definitions
        SET risk_level = 'HIGH',
            description = 'Bring a macOS application to the foreground by pid before interacting with it. This changes the user active window and always requires approval. 聚焦应用窗口（会切换前台，逐次审批）'
        WHERE tenant_id = tenant.id
          AND name = 'computer_focus_app'
          AND version = '1.0.0';

        UPDATE agent_tool_bindings b
        SET enabled = TRUE, requires_approval = TRUE
        FROM tool_definitions t
        WHERE b.tenant_id = tenant.id
          AND b.tool_id = t.id
          AND t.tenant_id = tenant.id
          AND t.name = 'computer_focus_app'
          AND t.version = '1.0.0';
    END LOOP;
    PERFORM set_config('app.tenant_id', '', true);
END $$;
