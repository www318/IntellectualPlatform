-- BRT-13：Browser QA 修复闭环。
--
-- 1) Browser QA 预设升级：提示词补充 qa-verdict 结论产物约定（services/agent_runtime/
--    presets.py 同一文案），并绑定 publish_artifact（V044 起存在的 builtin，LOW、
--    无需审批）——verdict 是修复闭环的输入。
-- 2) 为全部现有租户补种内置 Team「Browser QA Fix Loop」：成员 Browser QA +
--    Workspace Coder。修复闭环端点 POST /api/teams/{id}/fix-loops 用它生成
--    确定性任务图（t1 Coder 修复 → t2 QA 回归），子 run 沿用各成员自身的
--    工具绑定与逐次审批链，不放宽任何权限。
DO $$
DECLARE
    tenant RECORD;
    qa_agent UUID;
    coder_agent UUID;
    fix_team UUID;
    pub_tool UUID;
BEGIN
    FOR tenant IN SELECT id FROM tenants LOOP
        PERFORM set_config('app.tenant_id', tenant.id::text, true);

        SELECT id INTO qa_agent FROM agent_definitions
        WHERE tenant_id = tenant.id AND name = 'Browser QA';
        SELECT id INTO coder_agent FROM agent_definitions
        WHERE tenant_id = tenant.id AND name = 'Workspace Coder';
        IF qa_agent IS NULL OR coder_agent IS NULL THEN
            CONTINUE; -- 预设缺失的租户不补种（与 V149 同语义）
        END IF;

        UPDATE agent_definitions SET
            description = 'Verifies web pages in a real browser: creates multi-step browser tasks, reads the redacted evidence artifacts (report.json, screenshot), returns a per-check PASS/FAIL verdict and publishes it as a qa-verdict artifact for the fix-loop team run.',
            system_prompt = '你是浏览器验收 QA Agent：在真实浏览器中执行任务并基于证据给出验收结论，不修改任何文件。
工作方式：
1. 把验收需求拆成浏览器任务步骤（navigate/read_page/click/fill/verify），创建任务时优先使用 provider=chrome_devtools（独立 Chrome，出口代理全量强制，产出截图与网络证据）。
2. browser_task_create 需要用户逐次审批；创建后用 browser_task_get 轮询，终态后用 browser_task_get_result 取步骤结果。
3. 用 artifact_list（按 root run 或前缀 browser-evidence/）找到本次任务的 report.json，再用 artifact_read 读取脱敏后的 Network/Console 记录做交叉验证；截图证据在结论中引用其 artifact id 供人工查看。
4. 结论必须逐条对应验收点：PASS/FAIL + 证据（步骤序号、网络状态码、artifact id）；工具返回成功不等于业务成功，页面文本与网络记录冲突时如实指出。
5. 无法执行（设备离线、审批被拒）时明确说明缺什么，不得编造结果。
6. 给出最终结论前，用 publish_artifact 发布验收结论供修复闭环消费：name 固定为 qa-verdict、filename 为 verdict.json、content 为严格 JSON：{"schemaVersion":"1.0","summary":"总体结论","checks":[{"id":"c1","title":"验收点","verdict":"PASS 或 FAIL","evidence":{"artifact_ids":["证据artifact id"],"status_codes":[200],"steps":[1]},"failure_summary":"FAIL 时必填的失败现象","fix_suggestion":"给编码 Agent 的修复建议","repro":"可复跑的验收指令（URL 与步骤）"}]}。字段缺失或编造证据都不可接受。'
        WHERE id = qa_agent AND tenant_id = tenant.id;

        SELECT id INTO pub_tool FROM tool_definitions
        WHERE tenant_id = tenant.id AND name = 'publish_artifact' AND enabled
        ORDER BY version DESC LIMIT 1;
        IF pub_tool IS NOT NULL THEN
            INSERT INTO agent_tool_bindings(id,tenant_id,agent_id,tool_id,enabled,requires_approval)
            VALUES (gen_random_uuid(), tenant.id, qa_agent, pub_tool, TRUE, FALSE)
            ON CONFLICT (agent_id,tool_id) DO UPDATE
            SET enabled = TRUE, requires_approval = FALSE;
        END IF;

        INSERT INTO agent_teams(id,tenant_id,name,description,supervisor_agent_id,max_parallel,max_tasks,created_by)
        SELECT gen_random_uuid(), tenant.id, 'Browser QA Fix Loop',
         'Browser QA verdict driven fix loop: Workspace Coder repairs the failed checks with per-call approvals, then Browser QA re-verifies in the real browser and links the result back to the source run.',
         qa_agent, 1, 2, NULL
        ON CONFLICT (tenant_id,name) DO NOTHING;

        SELECT id INTO fix_team FROM agent_teams
        WHERE tenant_id = tenant.id AND name = 'Browser QA Fix Loop';

        INSERT INTO agent_team_members(id,tenant_id,team_id,agent_id,role,ordinal)
        VALUES (gen_random_uuid(), tenant.id, fix_team, qa_agent, 'supervisor', 0)
        ON CONFLICT (team_id,agent_id) DO NOTHING;
        INSERT INTO agent_team_members(id,tenant_id,team_id,agent_id,role,ordinal)
        VALUES (gen_random_uuid(), tenant.id, fix_team, coder_agent, 'member', 1)
        ON CONFLICT (team_id,agent_id) DO NOTHING;
    END LOOP;
    PERFORM set_config('app.tenant_id', '', true);
END $$;
