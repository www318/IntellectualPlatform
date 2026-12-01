-- IPX Web Guidance：P1 内置检索与检查工具。
--
-- 三个工具只读、低风险、不需要审批。定义必须存在，Agent 才能规划到；默认
-- 不绑定任何 Agent——管理员按需授权，未绑定时上下文预取路径完全不受影响。
--
-- 新建租户由 services/api/database.seed_agent_platform 创建同一份定义，
-- 两条路径的 description 与 input schema 必须保持一致。
INSERT INTO tool_definitions(id,tenant_id,name,version,description,input_schema_json,transport,risk_level)
SELECT gen_random_uuid(), t.id, 'web_guidance_search', '1.0.0',
       'Search the bundled modern Web guidance corpus and return ranked, snippet-only matches. 现代 Web 规范检索：返回命中指南摘要，不含正文',
       '{"type":"object","properties":{"query":{"type":"string","minLength":2,"maxLength":500},"technologies":{"type":"array","items":{"type":"string"},"maxItems":10},"environment":{"type":"string","enum":["web","tauri-macos","tauri-windows","tauri-linux","unknown"]},"limit":{"type":"integer","minimum":1,"maximum":10}},"required":["query"],"additionalProperties":false}'::jsonb,
       'builtin', 'LOW'
FROM tenants t
ON CONFLICT (tenant_id,name,version) DO NOTHING;

INSERT INTO tool_definitions(id,tenant_id,name,version,description,input_schema_json,transport,risk_level)
SELECT gen_random_uuid(), t.id, 'web_guidance_retrieve', '1.0.0',
       'Retrieve one modern Web guidance guide with its full body and source reference. 现代 Web 规范取文：返回单篇指南正文与来源',
       '{"type":"object","properties":{"slug":{"type":"string","minLength":1,"maxLength":160},"release_id":{"type":"string"},"max_chars":{"type":"integer","minimum":1,"maximum":20000}},"required":["slug"],"additionalProperties":false}'::jsonb,
       'builtin', 'LOW'
FROM tenants t
ON CONFLICT (tenant_id,name,version) DO NOTHING;

INSERT INTO tool_definitions(id,tenant_id,name,version,description,input_schema_json,transport,risk_level)
SELECT gen_random_uuid(), t.id, 'web_guidance_verify', '1.0.0',
       'Run deterministic checks over provided web files and return findings. 现代 Web 规范检查：对代码做 legacy、无障碍与安全模式检查',
       '{"type":"object","properties":{"files":{"type":"array","minItems":1,"maxItems":10,"items":{"type":"object","properties":{"path":{"type":"string","minLength":1,"maxLength":240},"content":{"type":"string","maxLength":200000}},"required":["path","content"],"additionalProperties":false}},"environment":{"type":"string","enum":["web","tauri-macos","tauri-windows","tauri-linux","unknown"]}},"required":["files"],"additionalProperties":false}'::jsonb,
       'builtin', 'LOW'
FROM tenants t
ON CONFLICT (tenant_id,name,version) DO NOTHING;
