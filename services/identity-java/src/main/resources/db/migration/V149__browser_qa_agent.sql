-- BRT-12：Browser QA 内置 Agent 与 artifact 读取工具。
--
-- 1) artifact_list / artifact_read 两个 builtin 工具（services/artifacts/tools.py，
--    version 1.0.0）：证据闭环的读取侧，权限模型与 /api/artifacts 一致。
-- 2) 为全部现有租户补种 Browser QA 预设（与 services/agent_runtime/presets.py
--    的 BROWSER_QA 保持同一文案；新建租户由 seed_builtin_agents 写入）。
-- 3) 绑定：browser_task_*（取各租户最新版本，V148 后 create 为 1.1.0，
--    requires_approval 与 V119 语义一致）+ artifact 工具 + ask_user。
DO $$
DECLARE
    tenant RECORD;
    qa_agent UUID;
    wanted TEXT;
    bound_tool UUID;
BEGIN
    FOR tenant IN SELECT id FROM tenants LOOP
        PERFORM set_config('app.tenant_id', tenant.id::text, true);

        INSERT INTO tool_definitions(id,tenant_id,name,version,description,input_schema_json,transport,risk_level)
        VALUES
        (gen_random_uuid(), tenant.id, 'artifact_list', '1.0.0',
         'List deliverable artifacts visible to the current user, optionally filtered by run id and artifact key prefix (e.g. browser-evidence/). 交付物列表：按 run 或 key 前缀查找证据',
         '{"type":"object","properties":{"run_id":{"type":"string","maxLength":64},"artifact_key_prefix":{"type":"string","maxLength":160},"limit":{"type":"integer","minimum":1,"maximum":200}},"additionalProperties":false}'::jsonb,
         'builtin', 'LOW'),
        (gen_random_uuid(), tenant.id, 'artifact_read', '1.0.0',
         'Read the text content of a JSON/Markdown/CSV/HTML artifact (truncated); image artifacts return metadata only. 读取文本交付物正文；图片仅返回元数据',
         '{"type":"object","properties":{"artifact_id":{"type":"string","minLength":8,"maxLength":64}},"required":["artifact_id"],"additionalProperties":false}'::jsonb,
         'builtin', 'LOW')
        ON CONFLICT (tenant_id,name,version) DO NOTHING;

        INSERT INTO agent_definitions(id,tenant_id,created_by,name,description,max_steps,system_prompt,is_builtin)
        SELECT gen_random_uuid(), tenant.id, NULL,
         'Browser QA',
         'Verifies web pages in a real browser: creates multi-step browser tasks, reads the redacted evidence artifacts (report.json, screenshot) and returns a per-check PASS/FAIL verdict with evidence references.',
         12,
         '你是浏览器验收 QA Agent：在真实浏览器中执行任务并基于证据给出验收结论，不修改任何文件。
工作方式：
1. 把验收需求拆成浏览器任务步骤（navigate/read_page/click/fill/verify），创建任务时优先使用 provider=chrome_devtools（独立 Chrome，出口代理全量强制，产出截图与网络证据）。
2. browser_task_create 需要用户逐次审批；创建后用 browser_task_get 轮询，终态后用 browser_task_get_result 取步骤结果。
3. 用 artifact_list（按 root run 或前缀 browser-evidence/）找到本次任务的 report.json，再用 artifact_read 读取脱敏后的 Network/Console 记录做交叉验证；截图证据在结论中引用其 artifact id 供人工查看。
4. 结论必须逐条对应验收点：PASS/FAIL + 证据（步骤序号、网络状态码、artifact id）；工具返回成功不等于业务成功，页面文本与网络记录冲突时如实指出。
5. 无法执行（设备离线、审批被拒）时明确说明缺什么，不得编造结果。',
         TRUE
        ON CONFLICT (tenant_id,name) DO NOTHING;

        SELECT id INTO qa_agent FROM agent_definitions
        WHERE tenant_id = tenant.id AND name = 'Browser QA';

        FOREACH wanted IN ARRAY ARRAY[
            'browser_task_create', 'browser_task_get', 'browser_task_list',
            'browser_task_get_result', 'browser_task_cancel',
            'artifact_list', 'artifact_read', 'ask_user'
        ] LOOP
            SELECT id INTO bound_tool FROM tool_definitions
            WHERE tenant_id = tenant.id AND name = wanted AND enabled
            ORDER BY version DESC LIMIT 1;
            IF bound_tool IS NULL THEN
                CONTINUE; -- 预设从不虚构工具绑定
            END IF;
            INSERT INTO agent_tool_bindings(id,tenant_id,agent_id,tool_id,enabled,requires_approval)
            VALUES (gen_random_uuid(), tenant.id, qa_agent, bound_tool, TRUE,
                    wanted = 'browser_task_create')
            ON CONFLICT (agent_id,tool_id) DO UPDATE
            SET enabled = TRUE, requires_approval = EXCLUDED.requires_approval;
        END LOOP;
    END LOOP;
    PERFORM set_config('app.tenant_id', '', true);
END $$;
