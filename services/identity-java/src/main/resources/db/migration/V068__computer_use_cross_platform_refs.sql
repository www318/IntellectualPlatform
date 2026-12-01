-- Add accessibility refs used by the Windows/Linux agent-desktop adapter.
DO $$
DECLARE tenant RECORD;
BEGIN
    FOR tenant IN SELECT id FROM tenants LOOP
        PERFORM set_config('app.tenant_id', tenant.id::text, true);

        UPDATE tool_definitions SET
            description = 'Read the Accessibility tree of a desktop window, including qualified element refs, role, title, value, bounds and actions. Available natively on macOS and through agent-desktop on Windows/Linux.',
            input_schema_json = '{"type":"object","properties":{"pid":{"type":"integer","minimum":1},"window_index":{"type":"integer","minimum":0},"max_depth":{"type":"integer","minimum":1,"maximum":10},"max_nodes":{"type":"integer","minimum":1,"maximum":600}},"additionalProperties":false}'::jsonb
        WHERE tenant_id = tenant.id AND name = 'computer_ui_tree' AND version = '1.0.0';

        UPDATE tool_definitions SET
            description = 'Click on macOS by unique role/title or coordinates; on Windows/Linux use a fresh Accessibility ref or coordinates. Coordinate and multi-click actions use visible input.',
            input_schema_json = '{"type":"object","properties":{"ref":{"type":"string","minLength":4},"x":{"type":"number"},"y":{"type":"number"},"button":{"type":"string","enum":["left","right"]},"click_count":{"type":"integer","minimum":1,"maximum":3},"pid":{"type":"integer","minimum":1},"window_index":{"type":"integer","minimum":0},"role":{"type":"string"},"title":{"type":"string"},"description":{"type":"string"},"occurrence":{"type":"integer","minimum":0}},"additionalProperties":false}'::jsonb
        WHERE tenant_id = tenant.id AND name = 'computer_click' AND version = '1.0.0';

        UPDATE tool_definitions SET
            description = 'Type text into a focused control on macOS. On Windows/Linux pass a fresh ref from computer_ui_tree; replace=true overwrites through Accessibility.',
            input_schema_json = '{"type":"object","properties":{"ref":{"type":"string","minLength":4},"text":{"type":"string","minLength":1,"maxLength":4000},"replace":{"type":"boolean"}},"required":["text"],"additionalProperties":false}'::jsonb
        WHERE tenant_id = tenant.id AND name = 'computer_type' AND version = '1.0.0';

        UPDATE tool_definitions SET
            description = 'Scroll on macOS at screen coordinates. On Windows/Linux use a fresh Accessibility scroll-area ref or screen coordinates. Positive dy scrolls up, negative down.',
            input_schema_json = '{"type":"object","properties":{"ref":{"type":"string","minLength":4},"x":{"type":"number"},"y":{"type":"number"},"dx":{"type":"integer","minimum":-200,"maximum":200},"dy":{"type":"integer","minimum":-200,"maximum":200}},"additionalProperties":false}'::jsonb
        WHERE tenant_id = tenant.id AND name = 'computer_scroll' AND version = '1.0.0';

        UPDATE tool_definitions SET
            description = 'List desktop windows on macOS, Windows and Linux. Windows/Linux use agent-desktop.',
            input_schema_json = '{"type":"object","properties":{"include_system":{"type":"boolean"},"limit":{"type":"integer","minimum":1,"maximum":500}},"additionalProperties":false}'::jsonb
        WHERE tenant_id = tenant.id AND name = 'computer_list_windows' AND version = '1.0.0';

        UPDATE tool_definitions SET
            description = 'Bring the window for a process to the foreground before interacting with it. This changes the active desktop window and always requires approval.',
            risk_level = 'HIGH'
        WHERE tenant_id = tenant.id AND name = 'computer_focus_app' AND version = '1.0.0';

        UPDATE tool_definitions SET
            description = 'Press an approved key combination on the user desktop. High-risk input always requires per-call approval.'
        WHERE tenant_id = tenant.id AND name = 'computer_key' AND version = '1.0.0';
    END LOOP;
    PERFORM set_config('app.tenant_id', '', true);
END $$;
