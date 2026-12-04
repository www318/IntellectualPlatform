-- KG-12：Agent 图谱工具契约。
-- 7 个只读工具全部复用 services.api.graph_query 与 graph_acl，运行态以
-- tenant_id + user_id 做文档 ACL，不存在管理员旁路。定义与
-- services/knowledge_graph/tools.py 保持一致（version 1.0.0）。
DO $$
DECLARE
    tenant RECORD;
    agent RECORD;
    kg_tool RECORD;
BEGIN
    FOR tenant IN SELECT id FROM tenants LOOP
        PERFORM set_config('app.tenant_id', tenant.id::text, true);

        INSERT INTO tool_definitions(id,tenant_id,name,version,description,input_schema_json,transport,risk_level)
        VALUES
        (gen_random_uuid(), tenant.id, 'kg_search_entities', '1.0.0',
         'Search enterprise knowledge-graph entities visible to the current user, optionally filtered by entity type. 实体检索：按名称/别名搜索企业实体',
         '{"type":"object","properties":{"query":{"type":"string","minLength":1,"maxLength":200},"entity_type":{"type":"array","items":{"type":"string","minLength":1,"maxLength":80},"maxItems":10},"limit":{"type":"integer","minimum":1,"maximum":50},"offset":{"type":"integer","minimum":0}},"additionalProperties":false}'::jsonb,
         'builtin', 'LOW'),
        (gen_random_uuid(), tenant.id, 'kg_get_entity', '1.0.0',
         'Get one entity''s attributes, aliases, visible sources and relationship count. 实体详情：属性、别名与可见来源',
         '{"type":"object","properties":{"entity_id":{"type":"string","minLength":8,"maxLength":64}},"required":["entity_id"],"additionalProperties":false}'::jsonb,
         'builtin', 'LOW'),
        (gen_random_uuid(), tenant.id, 'kg_get_neighbors', '1.0.0',
         'List one-hop neighbours of an entity with relation type, direction and evidence count. 相邻实体：查看一跳关系',
         '{"type":"object","properties":{"entity_id":{"type":"string","minLength":8,"maxLength":64},"direction":{"type":"string","enum":["both","out","in"]},"relation_type":{"type":"array","items":{"type":"string","minLength":1,"maxLength":80},"maxItems":10},"limit":{"type":"integer","minimum":1,"maximum":100}},"required":["entity_id"],"additionalProperties":false}'::jsonb,
         'builtin', 'LOW'),
        (gen_random_uuid(), tenant.id, 'kg_query_relationships', '1.0.0',
         'Query relationships by entity, relation type, status or valid time. 关系检索：按实体/类型/时间过滤',
         '{"type":"object","properties":{"entity_id":{"type":"string","minLength":8,"maxLength":64},"relation_type":{"type":"array","items":{"type":"string","minLength":1,"maxLength":80},"maxItems":10},"status":{"type":"string","enum":["ACTIVE","SUPERSEDED","RETRACTED","ALL"]},"limit":{"type":"integer","minimum":1,"maximum":100},"offset":{"type":"integer","minimum":0}},"additionalProperties":false}'::jsonb,
         'builtin', 'LOW'),
        (gen_random_uuid(), tenant.id, 'kg_find_paths', '1.0.0',
         'Find bounded multi-hop paths between two entities, with relation path for each hop. 多跳路径：解释实体之间如何关联',
         '{"type":"object","properties":{"from_entity_id":{"type":"string","minLength":8,"maxLength":64},"to_entity_id":{"type":"string","minLength":8,"maxLength":64},"max_depth":{"type":"integer","minimum":1,"maximum":5},"max_paths":{"type":"integer","minimum":1,"maximum":10},"relation_type":{"type":"array","items":{"type":"string","minLength":1,"maxLength":80},"maxItems":10}},"required":["from_entity_id","to_entity_id"],"additionalProperties":false}'::jsonb,
         'builtin', 'LOW'),
        (gen_random_uuid(), tenant.id, 'kg_get_evidence', '1.0.0',
         'Get one relation evidence record with its source document, page and excerpt. 证据查询：返回来源文档、页码与原文摘录',
         '{"type":"object","properties":{"evidence_id":{"type":"string","minLength":8,"maxLength":64}},"required":["evidence_id"],"additionalProperties":false}'::jsonb,
         'builtin', 'LOW'),
        (gen_random_uuid(), tenant.id, 'kg_graph_retrieve', '1.0.0',
         'GraphRAG retrieval across the current knowledge base: passages, citations and a local community summary. 图谱增强检索：多跳关系 + 证据引用 + 社区摘要',
         '{"type":"object","properties":{"query":{"type":"string","minLength":2,"maxLength":2000},"limit":{"type":"integer","minimum":1,"maximum":20}},"required":["query"],"additionalProperties":false}'::jsonb,
         'builtin', 'LOW')
        ON CONFLICT (tenant_id,name,version) DO NOTHING;

        FOR agent IN
            SELECT id FROM agent_definitions
            WHERE tenant_id = tenant.id AND status = 'active'
        LOOP
            FOR kg_tool IN
                SELECT id FROM tool_definitions
                WHERE tenant_id = tenant.id AND version = '1.0.0'
                  AND name IN ('kg_search_entities','kg_get_entity','kg_get_neighbors',
                               'kg_query_relationships','kg_find_paths','kg_get_evidence',
                               'kg_graph_retrieve')
            LOOP
                INSERT INTO agent_tool_bindings(id,tenant_id,agent_id,tool_id,enabled)
                VALUES (gen_random_uuid(), tenant.id, agent.id, kg_tool.id, TRUE)
                ON CONFLICT (agent_id,tool_id) DO UPDATE SET enabled = TRUE;
            END LOOP;
        END LOOP;
    END LOOP;
    PERFORM set_config('app.tenant_id', '', true);
END $$;
