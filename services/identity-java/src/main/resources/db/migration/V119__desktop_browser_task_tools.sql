-- BW-06-02：Browser Task Runtime 工具契约。
-- 8 个 browser_task_* 工具与桌面端 task_tools.rs（schema 1.0.0）保持一致：
-- 参数一律 snake_case（root_run_id / task_id / accept_uncertain），
-- budget 对象内部字段为 camelCase（与 Rust TaskBudget serde 一致）。
-- 任务动作最终仍经桌面端 Action Engine 派发，网关侧不为任务工具开安全旁路。
DO $$
DECLARE
    tenant RECORD;
    agent RECORD;
    task_tool RECORD;
    requires_approval BOOLEAN;
BEGIN
    FOR tenant IN SELECT id FROM tenants LOOP
        PERFORM set_config('app.tenant_id', tenant.id::text, true);

        INSERT INTO tool_definitions(id,tenant_id,name,version,description,input_schema_json,transport,risk_level)
        VALUES
        (gen_random_uuid(), tenant.id, 'browser_task_create', '1.0.0',
         'Create a multi-step browser task on the IPX desktop browser. The desktop validates the plan, enforces budgets and routes every page action through the action-safety engine. Steps use actions navigate/read_page/click/fill/wait/verify; click/fill/verify require a preceding read_page. Irreversible operations (payment, account deletion) are rejected. Requires user approval. 创建多步浏览器任务（计划校验+预算强制，逐次审批）',
         '{"type":"object","properties":{"goal":{"type":"string","minLength":1,"maxLength":2000},"root_run_id":{"type":"string","minLength":1,"maxLength":128},"parent_run_id":{"type":"string","maxLength":128},"steps":{"type":"array","minItems":1,"maxItems":100,"items":{"type":"object","properties":{"action":{"type":"string","enum":["navigate","read_page","click","fill","wait","verify"]},"input":{"type":"object"}},"required":["action"],"additionalProperties":false}},"budget":{"type":"object","properties":{"maxSteps":{"type":"integer","minimum":1,"maximum":100},"maxRuntimeSeconds":{"type":"integer","minimum":1,"maximum":3600},"maxTabs":{"type":"integer","minimum":1,"maximum":10},"maxSnapshotBytes":{"type":"integer","minimum":1024},"maxRetriesPerStep":{"type":"integer","minimum":0,"maximum":5},"approvalWaitSeconds":{"type":"integer","minimum":10,"maximum":3600},"maxConsecutiveFailures":{"type":"integer","minimum":1},"maxPageReadBytes":{"type":"integer","minimum":1024},"maxDownloadBytes":{"type":"integer","minimum":0},"maxModelTokens":{"type":"integer","minimum":0},"maxCostMicrousd":{"type":"integer","minimum":0}},"additionalProperties":false}},"required":["goal","root_run_id","steps"],"additionalProperties":false}'::jsonb, 'device', 'MEDIUM'),
        (gen_random_uuid(), tenant.id, 'browser_task_get', '1.0.0',
         'Get one browser task with its steps, status, budget usage and pending approval. 查询单个浏览器任务',
         '{"type":"object","properties":{"task_id":{"type":"string","minLength":1,"maxLength":128}},"required":["task_id"],"additionalProperties":false}'::jsonb, 'device', 'LOW'),
        (gen_random_uuid(), tenant.id, 'browser_task_list', '1.0.0',
         'List browser tasks, optionally filtered by status. 列出浏览器任务',
         '{"type":"object","properties":{"status":{"type":"string","enum":["created","planning","ready","running","paused","waitingApproval","recovering","needsUserInput","completed","failed","cancelled"]},"limit":{"type":"integer","minimum":1,"maximum":100}},"additionalProperties":false}'::jsonb, 'device', 'LOW'),
        (gen_random_uuid(), tenant.id, 'browser_task_pause', '1.0.0',
         'Pause a running browser task. In-flight steps finish; the task resumes from the next checkpoint. 暂停浏览器任务',
         '{"type":"object","properties":{"task_id":{"type":"string","minLength":1,"maxLength":128}},"required":["task_id"],"additionalProperties":false}'::jsonb, 'device', 'LOW'),
        (gen_random_uuid(), tenant.id, 'browser_task_resume', '1.0.0',
         'Resume a paused browser task after recovery checks (tab/webview/URL/snapshot validity). Set accept_uncertain=true only to acknowledge a step whose side-effect result is unknown; it will never be blindly replayed. 恢复浏览器任务',
         '{"type":"object","properties":{"task_id":{"type":"string","minLength":1,"maxLength":128},"accept_uncertain":{"type":"boolean"}},"required":["task_id"],"additionalProperties":false}'::jsonb, 'device', 'LOW'),
        (gen_random_uuid(), tenant.id, 'browser_task_cancel', '1.0.0',
         'Cancel a browser task. Unsettled steps are skipped and the task reaches the cancelled terminal state. 取消浏览器任务',
         '{"type":"object","properties":{"task_id":{"type":"string","minLength":1,"maxLength":128}},"required":["task_id"],"additionalProperties":false}'::jsonb, 'device', 'LOW'),
        (gen_random_uuid(), tenant.id, 'browser_task_approve', '1.0.0',
         'Decide a pending human approval for one high-risk step of a browser task. decision is approve or deny; approving issues a one-time action token consumed by the action engine. 审批浏览器任务的高风险步骤',
         '{"type":"object","properties":{"task_id":{"type":"string","minLength":1,"maxLength":128},"decision":{"type":"string","enum":["approve","deny"]}},"required":["task_id","decision"],"additionalProperties":false}'::jsonb, 'device', 'HIGH'),
        (gen_random_uuid(), tenant.id, 'browser_task_get_result', '1.0.0',
         'Get the final result of a browser task: status, result payload, error, step outcomes and budget usage. 获取浏览器任务最终结果',
         '{"type":"object","properties":{"task_id":{"type":"string","minLength":1,"maxLength":128}},"required":["task_id"],"additionalProperties":false}'::jsonb, 'device', 'LOW')
        ON CONFLICT (tenant_id,name,version) DO NOTHING;

        FOR agent IN
            SELECT id FROM agent_definitions
            WHERE tenant_id = tenant.id AND status = 'active'
        LOOP
            FOR task_tool IN
                SELECT id, name FROM tool_definitions
                WHERE tenant_id = tenant.id AND version = '1.0.0'
                  AND name IN ('browser_task_create','browser_task_get','browser_task_list',
                               'browser_task_pause','browser_task_resume','browser_task_cancel',
                               'browser_task_approve','browser_task_get_result')
            LOOP
                -- 创建任务会驱动一整段多步执行，必须逐次审批；
                -- 查询/暂停/恢复/取消是任务控制，不触达页面；
                -- approve 本身就是人工决定，不再叠加网关审批。
                requires_approval := task_tool.name = 'browser_task_create';
                INSERT INTO agent_tool_bindings(id,tenant_id,agent_id,tool_id,enabled,requires_approval)
                VALUES (gen_random_uuid(), tenant.id, agent.id, task_tool.id, TRUE, requires_approval)
                ON CONFLICT (agent_id,tool_id) DO UPDATE
                SET enabled = TRUE, requires_approval = EXCLUDED.requires_approval;
            END LOOP;
        END LOOP;
    END LOOP;
    PERFORM set_config('app.tenant_id', '', true);
END $$;
