-- 本地文件搜索：按文件名递归搜索用户授权的工作区。
--
-- 与 local_read_file / local_list_dir 一样是设备侧只读工具（transport=device）：
-- 服务端只做授权与审计，真正遍历发生在用户自己的电脑上。运行时负责深度、
-- 访问条目与返回条数上限，并跳过 node_modules、target 等依赖/构建目录。
--
-- 定义常驻，绑定给默认知识助手；设备仍需显式授予 local_search_files 能力，
-- 未授权或离线时不会交给规划器。

INSERT INTO tool_definitions(id,tenant_id,name,version,description,input_schema_json,transport,risk_level)
SELECT gen_random_uuid(), t.id, 'local_search_files', '1.0.0',
       'Search files by name recursively inside the user''s authorised local workspace',
       '{"type":"object","properties":{"query":{"type":"string","minLength":1,"maxLength":200},"path":{"type":"string","maxLength":240},"max_results":{"type":"integer","minimum":1,"maximum":100}},"required":["query"],"additionalProperties":false}'::jsonb,
       'device', 'LOW'
FROM tenants t
ON CONFLICT (tenant_id,name,version) DO NOTHING;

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
                  AND name = 'local_search_files'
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
