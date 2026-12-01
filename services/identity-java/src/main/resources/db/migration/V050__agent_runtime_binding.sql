-- V050：Agent 的执行配置。
--
-- Agent Definition 只描述“怎么运行”：执行框架、默认模型 Profile、系统提示词。
-- 具体某次运行仍然绑定不可变的 agent_version 与 Run 快照。
-- 两列都可空：历史 Agent 继续使用内置默认值。

ALTER TABLE agent_definitions
    ADD COLUMN IF NOT EXISTS harness_id UUID;

ALTER TABLE agent_definitions
    ADD COLUMN IF NOT EXISTS model_profile_id UUID;

ALTER TABLE agent_definitions
    ADD COLUMN IF NOT EXISTS system_prompt TEXT NOT NULL DEFAULT '';

ALTER TABLE agent_definitions
    DROP CONSTRAINT IF EXISTS fk_agent_definitions_harness;
ALTER TABLE agent_definitions
    ADD CONSTRAINT fk_agent_definitions_harness
    FOREIGN KEY(tenant_id, harness_id) REFERENCES harnesses(tenant_id, id)
    ON DELETE SET NULL;

ALTER TABLE agent_definitions
    DROP CONSTRAINT IF EXISTS fk_agent_definitions_model_profile;
ALTER TABLE agent_definitions
    ADD CONSTRAINT fk_agent_definitions_model_profile
    FOREIGN KEY(tenant_id, model_profile_id) REFERENCES model_profiles(tenant_id, id)
    ON DELETE SET NULL;
