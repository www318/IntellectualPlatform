-- IPX Web Intelligence：互联网搜索、网页读取与带引用的研究。
--
-- 工具定义必须存在，Agent 才能规划到它们；是否真正可用由运行时开关控制
-- （IPX_WEB_SEARCH_ENABLED + 至少一个搜索供应商）。关闭时工具会在执行阶段
-- 明确报错，而不是静默降级，避免"看似联网其实没联网"。
--
-- 新建租户由 services/api/database.seed_agent_platform 创建同一份定义，
-- 两条路径的 schema 必须保持一致。
INSERT INTO tool_definitions(id,tenant_id,name,version,description,input_schema_json,transport,risk_level)
SELECT gen_random_uuid(), t.id, 'web_search', '1.0.0',
       'Search the public web and return ranked results (title, url, snippet). 互联网搜索：返回网页列表与摘要',
       '{"type":"object","properties":{"query":{"type":"string","minLength":2},"limit":{"type":"integer","minimum":1,"maximum":10}},"required":["query"],"additionalProperties":false}'::jsonb,
       'builtin', 'MEDIUM'
FROM tenants t
ON CONFLICT (tenant_id,name,version) DO NOTHING;

INSERT INTO tool_definitions(id,tenant_id,name,version,description,input_schema_json,transport,risk_level)
SELECT gen_random_uuid(), t.id, 'web_fetch', '1.0.0',
       'Fetch a public web page and extract its main text. 网页读取：抓取正文（SSRF 防护、大小与超时限制）',
       '{"type":"object","properties":{"url":{"type":"string","minLength":8,"maxLength":2048}},"required":["url"],"additionalProperties":false}'::jsonb,
       'builtin', 'MEDIUM'
FROM tenants t
ON CONFLICT (tenant_id,name,version) DO NOTHING;

INSERT INTO tool_definitions(id,tenant_id,name,version,description,input_schema_json,transport,risk_level)
SELECT gen_random_uuid(), t.id, 'web_research', '1.0.0',
       'Research a question on the public web: rewrite queries, fetch pages, answer with verified citations. 深度检索：多轮搜索 + 证据引用',
       '{"type":"object","properties":{"question":{"type":"string","minLength":4,"maxLength":2000}},"required":["question"],"additionalProperties":false}'::jsonb,
       'builtin', 'MEDIUM'
FROM tenants t
ON CONFLICT (tenant_id,name,version) DO NOTHING;

-- 默认绑定到租户知识助手；其它 Agent 由管理员按需授权。
INSERT INTO agent_tool_bindings(id,tenant_id,agent_id,tool_id,enabled)
SELECT gen_random_uuid(), a.tenant_id, a.id, d.id, TRUE
FROM agent_definitions a
JOIN tool_definitions d
  ON d.tenant_id=a.tenant_id AND d.name IN ('web_search','web_fetch','web_research') AND d.version='1.0.0'
WHERE a.name='Knowledge Assistant'
ON CONFLICT (agent_id,tool_id) DO NOTHING;
