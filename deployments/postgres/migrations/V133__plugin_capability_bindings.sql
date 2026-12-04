-- PLG-07：插件能力出口接入既有工具目录。
--
-- tool_definitions 增加来源归属：source='plugin' 的行由 Capability Gateway
-- 从插件清单同步而来（其余保持 mcp/builtin 语义不变）。agent_tool_bindings
-- 直接复用（引用 tool_definitions.id），不新建绑定表。
--
-- tool_executions 增加 plugin_id 归属列（PLG-12 用量聚合的唯一新增列，
-- 不新建观测表）；risk_level/side_effects 已由 V130 提供。

ALTER TABLE tool_definitions
    ADD COLUMN IF NOT EXISTS source VARCHAR(16) NOT NULL DEFAULT 'mcp',
    ADD COLUMN IF NOT EXISTS plugin_id UUID,
    ADD COLUMN IF NOT EXISTS plugin_version_id UUID;

CREATE INDEX IF NOT EXISTS idx_tool_definitions_plugin
    ON tool_definitions(tenant_id, plugin_id)
    WHERE plugin_id IS NOT NULL;

ALTER TABLE tool_executions
    ADD COLUMN IF NOT EXISTS plugin_id UUID;

CREATE INDEX IF NOT EXISTS idx_tool_executions_plugin
    ON tool_executions(tenant_id, plugin_id, created_at)
    WHERE plugin_id IS NOT NULL;

-- transport 约束演进：V013 (builtin,mcp) → V046 (+device) → 本迁移 (+plugin)。
ALTER TABLE tool_definitions DROP CONSTRAINT IF EXISTS tool_definitions_transport_check;
ALTER TABLE tool_definitions ADD CONSTRAINT tool_definitions_transport_check
    CHECK (transport IN ('builtin', 'mcp', 'device', 'plugin'));
