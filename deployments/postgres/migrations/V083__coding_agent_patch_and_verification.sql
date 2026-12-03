-- Coding agent 能力：补丁式编辑工具 + 验证闭环 + 撤销依据。
--
-- local_apply_patch 与 local_write_file 同为设备侧写工具（transport=device）：
-- 服务端只做授权、审批与审计，真正的匹配与写入发生在用户电脑上。补丁工具
-- 风险等级同样按 HIGH 处理，走"本人审批"路径。
--
-- 新增步骤字段让运行记录能显式表达：
--   purpose              这一步是编辑还是验证
--   verification_status  passed / failed / not_run
--   changed_files        [{path, backup_id, undo_basis, diff_ref}]
-- 运行级 verification_summary 汇总本轮验证结果，避免前端逐步骤推导。

INSERT INTO tool_definitions(id,tenant_id,name,version,description,input_schema_json,transport,risk_level)
SELECT gen_random_uuid(), t.id, 'local_apply_patch', '1.0.0',
       'Apply ordered old/new text replacements to an existing file inside the user''s authorised local workspace. All edits apply or none do; a failed match returns NO_MATCH with the file head and nearest lines.',
       '{"type":"object","properties":{"path":{"type":"string","minLength":1,"maxLength":240},"edits":{"type":"array","minItems":1,"maxItems":50,"items":{"type":"object","properties":{"old":{"type":"string","minLength":1},"new":{"type":"string"},"replace_all":{"type":"boolean"}},"required":["old","new"],"additionalProperties":false}},"expected_sha256":{"type":"string","pattern":"^[a-fA-F0-9]{64}$"}},"required":["path","edits"],"additionalProperties":false}'::jsonb,
       'device', 'HIGH'
FROM tenants t
ON CONFLICT (tenant_id,name,version) DO NOTHING;

ALTER TABLE agent_run_steps
    ADD COLUMN IF NOT EXISTS purpose text,
    ADD COLUMN IF NOT EXISTS verification_status text,
    ADD COLUMN IF NOT EXISTS changed_files jsonb;

-- 让模型能显式标记一条命令是验证步骤；服务端仍会按候选命令兜底识别，
-- 不依赖模型一定填写。
UPDATE tool_definitions
SET input_schema_json = jsonb_set(
        input_schema_json,
        '{properties,purpose}',
        '{"type":"string","enum":["verification","other"]}'::jsonb,
        true
    )
WHERE name = 'local_run_command' AND version = '1.0.0';

ALTER TABLE agent_runs
    ADD COLUMN IF NOT EXISTS verification_summary text;

CREATE INDEX IF NOT EXISTS idx_agent_run_steps_run_purpose
    ON agent_run_steps(run_id, purpose);
