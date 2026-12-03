-- 本地文件写入：设备在用户授权的工作区内新建或覆盖文本文件。
--
-- 与 local_read_file / local_list_dir 一样，这是设备侧工具（transport=device）：
-- 真正执行发生在用户自己的电脑上，服务端只做授权、审批与审计。默认不绑定到
-- 任何 Agent，避免设备离线时把普通问答路由到它。
--
-- 风险等级按 HIGH 处理：写文件可能覆盖源码。设备类工具使用"本人审批"路径
-- （见 services/agent_runtime/approval_gate.py 的 is_self_approvable_device_tool），
-- 不需要第二名管理员；对话框切到"自动执行"时会直接执行。

INSERT INTO tool_definitions(id,tenant_id,name,version,description,input_schema_json,transport,risk_level)
SELECT gen_random_uuid(), t.id, 'local_write_file', '1.0.0',
       'Create or overwrite a text file inside the user''s authorised local workspace',
       '{"type":"object","properties":{"path":{"type":"string","minLength":1},"content":{"type":"string"}},"required":["path","content"],"additionalProperties":false}'::jsonb,
       'device', 'HIGH'
FROM tenants t
ON CONFLICT (tenant_id,name,version) DO NOTHING;
