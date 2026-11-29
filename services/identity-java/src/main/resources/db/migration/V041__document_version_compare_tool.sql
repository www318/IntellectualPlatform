-- 文档版本对比：内置工具 compare_versions。
--
-- 已存在的租户不会再跑一次 seed_agent_platform，所以这里为它们补上工具定义，
-- 并绑定到默认知识助手，让「这份文档有什么变化」在存量租户上也能开箱使用。
-- 新建租户由 services/api/database.seed_agent_platform 直接创建，两条路径的
-- 描述与 schema 必须保持一致。
-- 参数全部可选：Agent 常常不知道 document_id，工具会按文件名定位，找不到时再
-- 退化为「知识库内唯一有多版本的那份文件」。
INSERT INTO tool_definitions(id,tenant_id,name,version,description,input_schema_json,transport,risk_level)
SELECT gen_random_uuid(), t.id, 'compare_versions', '1.0.0',
       'Compare two versions of the same document and summarise what changed (added, removed, modified sections). 版本对比：主要变化、修订差异',
       '{"type":"object","properties":{"document_id":{"type":"string"},"filename":{"type":"string"},"from_version":{"type":"integer","minimum":1},"to_version":{"type":"integer","minimum":1}},"additionalProperties":false}'::jsonb,
       'builtin', 'LOW'
FROM tenants t
ON CONFLICT (tenant_id,name,version) DO NOTHING;

INSERT INTO agent_tool_bindings(id,tenant_id,agent_id,tool_id,enabled)
SELECT gen_random_uuid(), a.tenant_id, a.id, d.id, TRUE
FROM agent_definitions a
JOIN tool_definitions d
  ON d.tenant_id=a.tenant_id AND d.name='compare_versions' AND d.version='1.0.0'
WHERE a.name='Knowledge Assistant'
ON CONFLICT (agent_id,tool_id) DO NOTHING;
