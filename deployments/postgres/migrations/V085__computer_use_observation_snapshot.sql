-- Computer Use 观察快照。
--
-- computer_ui_tree 每次观察都会生成 snapshot_id；动作可以把它一起传回来，
-- 运行时据此判断这条观察是否仍然最新：界面在观察之后变过，动作会被拒绝并要求
-- 重新观察（stale_target），而不是拿旧目标盲目重放第二次。
--
-- 参数是可选的。不传 snapshot_id 时保持原有行为，所以升级期间旧的计划和
-- 已保存的审批参数仍能执行；只有显式带了快照的动作才受"失效即拒绝"约束。
DO $$
DECLARE tenant RECORD;
BEGIN
    FOR tenant IN SELECT id FROM tenants LOOP
        PERFORM set_config('app.tenant_id', tenant.id::text, true);

        UPDATE tool_definitions SET
            description = 'Read the Accessibility tree of a desktop window: role, title, value, bounds, actions and any qualified element refs. Returns snapshot_id; pass it to the next action so a changed UI is rejected instead of replayed.',
            input_schema_json = '{"type":"object","properties":{"pid":{"type":"integer","minimum":1},"window_index":{"type":"integer","minimum":0},"max_depth":{"type":"integer","minimum":1,"maximum":10},"max_nodes":{"type":"integer","minimum":1,"maximum":600}},"additionalProperties":false}'::jsonb
        WHERE tenant_id = tenant.id AND name = 'computer_ui_tree' AND version = '1.0.0';

        UPDATE tool_definitions SET
            description = 'Click on macOS by unique role/title or coordinates; on Windows/Linux use a fresh Accessibility ref or coordinates. Multiple matches without occurrence are rejected as ambiguous. Pass snapshot_id from the latest computer_ui_tree so a stale target is rejected instead of replayed.',
            input_schema_json = '{"type":"object","properties":{"snapshot_id":{"type":"string","maxLength":64},"ref":{"type":"string","minLength":4},"x":{"type":"number"},"y":{"type":"number"},"button":{"type":"string","enum":["left","right"]},"click_count":{"type":"integer","minimum":1,"maximum":3},"pid":{"type":"integer","minimum":1},"window_index":{"type":"integer","minimum":0},"role":{"type":"string"},"title":{"type":"string"},"description":{"type":"string"},"occurrence":{"type":"integer","minimum":0}},"additionalProperties":false}'::jsonb
        WHERE tenant_id = tenant.id AND name = 'computer_click' AND version = '1.0.0';

        UPDATE tool_definitions SET
            description = 'Type text into a focused control on macOS. On Windows/Linux pass a fresh ref from computer_ui_tree; replace=true overwrites through Accessibility. Pass snapshot_id to reject typing into a window that changed after the observation.',
            input_schema_json = '{"type":"object","properties":{"snapshot_id":{"type":"string","maxLength":64},"ref":{"type":"string","minLength":4},"text":{"type":"string","minLength":1,"maxLength":4000},"replace":{"type":"boolean"}},"required":["text"],"additionalProperties":false}'::jsonb
        WHERE tenant_id = tenant.id AND name = 'computer_type' AND version = '1.0.0';

        UPDATE tool_definitions SET
            description = 'Press an approved key combination on the user desktop. High-risk input always requires per-call approval. Pass snapshot_id to reject keys aimed at a window that changed after the observation.',
            input_schema_json = '{"type":"object","properties":{"snapshot_id":{"type":"string","maxLength":64},"keys":{"type":"array","minItems":1,"maxItems":5,"items":{"type":"string"}}},"required":["keys"],"additionalProperties":false}'::jsonb
        WHERE tenant_id = tenant.id AND name = 'computer_key' AND version = '1.0.0';

        UPDATE tool_definitions SET
            description = 'Scroll on macOS at screen coordinates. On Windows/Linux use a fresh Accessibility scroll-area ref or screen coordinates. Positive dy scrolls up, negative down. Pass snapshot_id to reject scrolling a window that changed after the observation.',
            input_schema_json = '{"type":"object","properties":{"snapshot_id":{"type":"string","maxLength":64},"ref":{"type":"string","minLength":4},"x":{"type":"number"},"y":{"type":"number"},"dx":{"type":"integer","minimum":-200,"maximum":200},"dy":{"type":"integer","minimum":-200,"maximum":200}},"additionalProperties":false}'::jsonb
        WHERE tenant_id = tenant.id AND name = 'computer_scroll' AND version = '1.0.0';
    END LOOP;
    PERFORM set_config('app.tenant_id', '', true);
END $$;
