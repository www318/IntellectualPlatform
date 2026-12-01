-- Computer Use：macOS 语义桌面控制（窗口/控件树/点击/输入/按键/滚动/聚焦）。
--
-- 1. 给所有现有租户补上 7 个设备工具定义；新租户由 `seed_agent_platform` 写入。
-- 2. 绑定到所有现有 Agent：读窗口与控件树不打断流程，输入类动作强制逐次审批。
--
-- 与 V064 相同，tool_definitions / agent_tool_bindings 启用了 FORCE RLS，
-- 逐租户设置 app.tenant_id 后再写入；迁移不会自动给任何设备授权这些能力，
-- 是否启用由管理员在设备页显式勾选。

DO $$
DECLARE
    tenant RECORD;
    agent RECORD;
    computer_tool RECORD;
    requires_approval BOOLEAN;
BEGIN
    FOR tenant IN SELECT id FROM tenants LOOP
        PERFORM set_config('app.tenant_id', tenant.id::text, true);

        INSERT INTO tool_definitions(id,tenant_id,name,version,description,input_schema_json,transport,risk_level)
        VALUES
        (gen_random_uuid(), tenant.id, 'computer_list_windows', '1.0.0',
         'List on-screen windows on the user macOS desktop with app name, title, pid and bounds. 列出电脑上的窗口',
         '{"type":"object","properties":{"include_system":{"type":"boolean"},"limit":{"type":"integer","minimum":1,"maximum":500}},"additionalProperties":false}'::jsonb,
         'device', 'LOW'),
        (gen_random_uuid(), tenant.id, 'computer_ui_tree', '1.0.0',
         'Read the Accessibility tree of a macOS window as structured text: role, title, value, position, size and actions. 读取界面控件树',
         '{"type":"object","properties":{"pid":{"type":"integer","minimum":1},"window_index":{"type":"integer","minimum":0},"max_depth":{"type":"integer","minimum":1,"maximum":10},"max_nodes":{"type":"integer","minimum":1,"maximum":600}},"additionalProperties":false}'::jsonb,
         'device', 'MEDIUM'),
        (gen_random_uuid(), tenant.id, 'computer_click', '1.0.0',
         'Click on the user macOS desktop at global screen coordinates or on an Accessibility element matched by role/title. 点击屏幕坐标或界面元素',
         '{"type":"object","properties":{"x":{"type":"number"},"y":{"type":"number"},"button":{"type":"string","enum":["left","right"]},"click_count":{"type":"integer","minimum":1,"maximum":3},"pid":{"type":"integer","minimum":1},"window_index":{"type":"integer","minimum":0},"role":{"type":"string"},"title":{"type":"string"},"description":{"type":"string"},"occurrence":{"type":"integer","minimum":0}},"additionalProperties":false}'::jsonb,
         'device', 'HIGH'),
        (gen_random_uuid(), tenant.id, 'computer_type', '1.0.0',
         'Type text into the focused control on the user macOS desktop. Set replace=true to overwrite through Accessibility. 输入文本',
         '{"type":"object","properties":{"text":{"type":"string","minLength":1,"maxLength":4000},"replace":{"type":"boolean"}},"required":["text"],"additionalProperties":false}'::jsonb,
         'device', 'HIGH'),
        (gen_random_uuid(), tenant.id, 'computer_key', '1.0.0',
         'Press a key combination on the user macOS desktop, e.g. keys=["cmd","shift","t"]. 按下快捷键',
         '{"type":"object","properties":{"keys":{"type":"array","minItems":1,"maxItems":5,"items":{"type":"string"}}},"required":["keys"],"additionalProperties":false}'::jsonb,
         'device', 'HIGH'),
        (gen_random_uuid(), tenant.id, 'computer_scroll', '1.0.0',
         'Scroll at a position on the user macOS desktop. Positive dy scrolls up, negative down. 滚动界面',
         '{"type":"object","properties":{"x":{"type":"number"},"y":{"type":"number"},"dx":{"type":"integer","minimum":-200,"maximum":200},"dy":{"type":"integer","minimum":-200,"maximum":200}},"additionalProperties":false}'::jsonb,
         'device', 'HIGH'),
        (gen_random_uuid(), tenant.id, 'computer_focus_app', '1.0.0',
         'Bring a macOS application to the foreground by pid before interacting with it. 聚焦应用窗口',
         '{"type":"object","properties":{"pid":{"type":"integer","minimum":1}},"required":["pid"],"additionalProperties":false}'::jsonb,
         'device', 'MEDIUM')
        ON CONFLICT (tenant_id,name,version) DO NOTHING;

        FOR agent IN
            SELECT id FROM agent_definitions
            WHERE tenant_id = tenant.id AND status = 'active'
        LOOP
            FOR computer_tool IN
                SELECT id, name FROM tool_definitions
                WHERE tenant_id = tenant.id AND version = '1.0.0'
                  AND name IN ('computer_list_windows','computer_ui_tree','computer_click',
                               'computer_type','computer_key','computer_scroll','computer_focus_app')
            LOOP
                requires_approval := computer_tool.name IN
                    ('computer_click','computer_type','computer_key','computer_scroll');
                INSERT INTO agent_tool_bindings(id,tenant_id,agent_id,tool_id,enabled,requires_approval)
                VALUES (gen_random_uuid(), tenant.id, agent.id, computer_tool.id, TRUE, requires_approval)
                ON CONFLICT (agent_id,tool_id) DO UPDATE
                SET enabled = TRUE, requires_approval = EXCLUDED.requires_approval;
            END LOOP;
        END LOOP;
    END LOOP;
    PERFORM set_config('app.tenant_id', '', true);
END $$;
