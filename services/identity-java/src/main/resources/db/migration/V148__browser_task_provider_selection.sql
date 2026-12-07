-- BRT-04：browser_task_create 1.1.0 —— 任务级浏览器后端选择。
-- 新增可选 provider 参数（tauri_webview | chrome_devtools，默认 tauri_webview），
-- 与桌面端 task_tools.rs（schema 1.1.0）保持一致。
-- 动作最终仍经桌面端 Action Engine 与安全编排派发，网关侧不为任何后端开安全旁路；
-- chrome_devtools 的可用性（本机 Chrome + chrome-devtools-mcp）由桌面端创建时校验。
DO $$
DECLARE
    tenant RECORD;
    old_tool UUID;
    new_tool UUID;
    agent RECORD;
BEGIN
    FOR tenant IN SELECT id FROM tenants LOOP
        PERFORM set_config('app.tenant_id', tenant.id::text, true);

        SELECT id INTO old_tool FROM tool_definitions
        WHERE tenant_id = tenant.id AND name = 'browser_task_create' AND version = '1.0.0';

        INSERT INTO tool_definitions(id,tenant_id,name,version,description,input_schema_json,transport,risk_level)
        VALUES
        (gen_random_uuid(), tenant.id, 'browser_task_create', '1.1.0',
         'Create a multi-step browser task on the IPX desktop browser. The desktop validates the plan, enforces budgets and routes every page action through the action-safety engine. Steps use actions navigate/read_page/click/fill/wait/verify; click/fill/verify require a preceding read_page. Optional provider selects the browser backend: tauri_webview (default, embedded WKWebView) or chrome_devtools (isolated Chrome via Chrome DevTools MCP, enforces the controlled egress proxy for all subresources; requires local Chrome availability, validated at creation). Irreversible operations (payment, account deletion) are rejected. Requires user approval. 创建多步浏览器任务（计划校验+预算强制+后端选择，逐次审批）',
         '{"type":"object","properties":{"goal":{"type":"string","minLength":1,"maxLength":2000},"root_run_id":{"type":"string","minLength":1,"maxLength":128},"parent_run_id":{"type":"string","maxLength":128},"provider":{"type":"string","enum":["tauri_webview","chrome_devtools"],"default":"tauri_webview"},"steps":{"type":"array","minItems":1,"maxItems":100,"items":{"type":"object","properties":{"action":{"type":"string","enum":["navigate","read_page","click","fill","wait","verify"]},"input":{"type":"object"}},"required":["action"],"additionalProperties":false}},"budget":{"type":"object","properties":{"maxSteps":{"type":"integer","minimum":1,"maximum":100},"maxRuntimeSeconds":{"type":"integer","minimum":1,"maximum":3600},"maxTabs":{"type":"integer","minimum":1,"maximum":10},"maxSnapshotBytes":{"type":"integer","minimum":1024},"maxRetriesPerStep":{"type":"integer","minimum":0,"maximum":5},"approvalWaitSeconds":{"type":"integer","minimum":10,"maximum":3600},"maxConsecutiveFailures":{"type":"integer","minimum":1},"maxPageReadBytes":{"type":"integer","minimum":1024},"maxDownloadBytes":{"type":"integer","minimum":0},"maxModelTokens":{"type":"integer","minimum":0},"maxCostMicrousd":{"type":"integer","minimum":0}},"additionalProperties":false}},"required":["goal","root_run_id","steps"],"additionalProperties":false}'::jsonb, 'device', 'MEDIUM')
        ON CONFLICT (tenant_id,name,version) DO NOTHING;

        SELECT id INTO new_tool FROM tool_definitions
        WHERE tenant_id = tenant.id AND name = 'browser_task_create' AND version = '1.1.0';

        -- 把指向 1.0.0 的绑定整体迁移到 1.1.0（保持 enabled/requires_approval 不变），
        -- 然后删除 1.0.0 行，避免设备工具清单出现同名双版本。
        IF old_tool IS NOT NULL AND new_tool IS NOT NULL THEN
            UPDATE agent_tool_bindings
            SET tool_id = new_tool
            WHERE tenant_id = tenant.id AND tool_id = old_tool;

            DELETE FROM tool_definitions
            WHERE tenant_id = tenant.id AND id = old_tool;
        END IF;
    END LOOP;
    PERFORM set_config('app.tenant_id', '', true);
END $$;
