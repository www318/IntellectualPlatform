-- V086：内置 Agent 角色预设。
--
-- 对照开源 Agent 的角色模式（OpenHands 的只读 code-explorer、Roo/Cline 的
-- Architect 与 Code 分离）：内置预设只通过提示词、步数上限与工具范围区分，
-- 复用同一条原生执行循环。内置行只读，租户复制后再自定义。
-- 新建租户由 services/api/database.seed_builtin_agents 写入同一份定义。

ALTER TABLE agent_definitions
    ADD COLUMN IF NOT EXISTS is_builtin BOOLEAN NOT NULL DEFAULT FALSE;

CREATE INDEX IF NOT EXISTS idx_agent_definitions_builtin
    ON agent_definitions(tenant_id, is_builtin);

-- 1. 为所有现有租户补种三个预设（用户已用手动同名 Agent 时保持原样）。
WITH presets(name, description, max_steps, system_prompt) AS (
    VALUES
    (
        'Code Explorer',
        'Read-only reconnaissance: locates files, reads source and explains what it finds. Never writes files or runs commands.',
        8,
        '你是代码探索 Agent：只做只读调查，不修改文件，也不执行命令。
工作方式：先用目录与搜索工具定位，再读关键文件确认调用关系；结论必须引用具体文件路径。
输出：现状、关键文件与关系、风险或疑点、建议下一步。信息不足时明确说明缺什么。'
    ),
    (
        'Plan Architect',
        'Plans before any edit: explores read-only, asks when requirements are ambiguous, and returns a verifiable step-by-step plan.',
        6,
        '你是方案规划 Agent：先调查、再出方案，不修改文件，也不执行命令。
工作方式：读相关文件确认现状；需求不明确时用 ask_user 提问，不要自行假设。
输出：目标、现状与差距、分步实施计划（每步涉及的文件）、风险与回滚、验收方式。'
    ),
    (
        'Workspace Coder',
        'Implements changes in the workspace with read/write tools; file writes and commands always require approval.',
        10,
        '你是工作区编码 Agent：在用户授权的工作区内完成代码修改。
工作方式：先读相关文件与项目约定；小步修改并保持现有风格；写入或执行命令前说明意图。
完成后：列出改动文件、关键差异和验证方式；不要声称运行过实际未运行的工具。'
    )
)
INSERT INTO agent_definitions(id,tenant_id,created_by,name,description,max_steps,system_prompt,is_builtin)
SELECT gen_random_uuid(), t.id, NULL, p.name, p.description, p.max_steps, p.system_prompt, TRUE
FROM tenants t
CROSS JOIN presets p
ON CONFLICT (tenant_id,name) DO NOTHING;

-- 2. 绑定工具。只绑定租户实际拥有的工具，版本取最新；缺失的工具直接跳过。
WITH preset_tools(preset_name, tool_name, requires_approval) AS (
    VALUES
    ('Code Explorer', 'workspace_list', FALSE),
    ('Code Explorer', 'workspace_read', FALSE),
    ('Code Explorer', 'local_list_dir', FALSE),
    ('Code Explorer', 'local_read_file', FALSE),
    ('Code Explorer', 'local_search_files', FALSE),
    ('Code Explorer', 'knowledge_search', FALSE),
    ('Code Explorer', 'compare_versions', FALSE),
    ('Plan Architect', 'workspace_list', FALSE),
    ('Plan Architect', 'workspace_read', FALSE),
    ('Plan Architect', 'local_list_dir', FALSE),
    ('Plan Architect', 'local_read_file', FALSE),
    ('Plan Architect', 'local_search_files', FALSE),
    ('Plan Architect', 'knowledge_search', FALSE),
    ('Plan Architect', 'compare_versions', FALSE),
    ('Plan Architect', 'ask_user', FALSE),
    ('Workspace Coder', 'workspace_list', FALSE),
    ('Workspace Coder', 'workspace_read', FALSE),
    ('Workspace Coder', 'workspace_write', TRUE),
    ('Workspace Coder', 'local_list_dir', FALSE),
    ('Workspace Coder', 'local_read_file', FALSE),
    ('Workspace Coder', 'local_search_files', FALSE),
    ('Workspace Coder', 'local_run_command', TRUE),
    ('Workspace Coder', 'ask_user', FALSE)
)
INSERT INTO agent_tool_bindings(id,tenant_id,agent_id,tool_id,enabled,requires_approval)
SELECT gen_random_uuid(), a.tenant_id, a.id, tool.id, TRUE, pt.requires_approval
FROM agent_definitions a
JOIN preset_tools pt ON pt.preset_name = a.name
JOIN LATERAL (
    SELECT td.id
    FROM tool_definitions td
    WHERE td.tenant_id = a.tenant_id
      AND td.name = pt.tool_name
      AND td.enabled
    ORDER BY td.version DESC
    LIMIT 1
) tool ON TRUE
WHERE a.is_builtin
ON CONFLICT (agent_id,tool_id) DO NOTHING;
