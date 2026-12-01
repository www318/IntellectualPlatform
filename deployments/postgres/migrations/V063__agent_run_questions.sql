-- Agent 主动提问：运行暂停、问题持久化与回答恢复。
--
-- 一行对应一个计划步骤的一次提问。UNIQUE(tenant_id, run_id, step_id) 让恢复
-- 重放同一计划时复用同一个问题，而不是重复追问。状态只区分 pending / answered，
-- 运行完成时把残留的 pending 标记为 cancelled。
CREATE TABLE IF NOT EXISTS agent_run_questions (
    id UUID PRIMARY KEY,
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    run_id UUID NOT NULL,
    step_id VARCHAR(64) NOT NULL DEFAULT '',
    question TEXT NOT NULL,
    options_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    status VARCHAR(24) NOT NULL DEFAULT 'pending',
    answer TEXT NOT NULL DEFAULT '',
    answered_by UUID REFERENCES users(id) ON DELETE SET NULL,
    answered_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE(tenant_id, id),
    UNIQUE(tenant_id, run_id, step_id),
    FOREIGN KEY(tenant_id, run_id) REFERENCES agent_runs(tenant_id, id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_agent_run_questions_pending
    ON agent_run_questions(tenant_id, status, created_at DESC) WHERE status='pending';

ALTER TABLE agent_run_questions ENABLE ROW LEVEL SECURITY;
ALTER TABLE agent_run_questions FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_isolation ON agent_run_questions;
CREATE POLICY tenant_isolation ON agent_run_questions
    USING (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid);

GRANT SELECT, INSERT, UPDATE, DELETE ON agent_run_questions TO ipx_app;

-- traces/spans 的 span_type 是白名单；提问与回答需要自己的类型，
-- 否则 span 投影失败会连带回滚同一条 run_event。
ALTER TABLE spans DROP CONSTRAINT IF EXISTS spans_span_type_check;
ALTER TABLE spans ADD CONSTRAINT spans_span_type_check
    CHECK (span_type IN ('run','agent','model','tool','retrieval','workflow',
                         'approval','artifact','message','delegation','question','span'));

-- ask_user 是内置工具：它不执行外部动作，只把运行暂停在问题等待上。
-- 定义常驻；默认绑定到知识助手，由规划器在信息不足时决定是否使用。
INSERT INTO tool_definitions(id,tenant_id,name,version,description,input_schema_json,transport,risk_level)
SELECT gen_random_uuid(), t.id, 'ask_user', '1.0.0',
       'Ask the user a clarifying question and pause the run until they answer. Use only when a required choice cannot be inferred from the request. 向用户提问：缺少关键信息或需要用户选择时先问清楚，运行会暂停等待回答',
       '{"type":"object","properties":{"question":{"type":"string","minLength":2,"maxLength":500},"options":{"type":"array","items":{"type":"string","minLength":1,"maxLength":120},"minItems":2,"maxItems":4}},"required":["question"],"additionalProperties":false}'::jsonb,
       'builtin', 'LOW'
FROM tenants t
ON CONFLICT (tenant_id,name,version) DO NOTHING;

INSERT INTO agent_tool_bindings(id,tenant_id,agent_id,tool_id,enabled)
SELECT gen_random_uuid(), a.tenant_id, a.id, t.id, TRUE
FROM agent_definitions a
JOIN tool_definitions t ON t.tenant_id=a.tenant_id AND t.name='ask_user' AND t.version='1.0.0'
WHERE a.name='Knowledge Assistant'
ON CONFLICT DO NOTHING;
