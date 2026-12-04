-- V129: Trust Center 的 Deny Override 与 Skill 级策略作用域。
--
-- 一、Deny Override —— 显式拒绝不能被更宽松的授权覆盖。
--    原先 Agent 级策略「替换」组织级策略：只要有一条 Agent 级策略允许，组织级
--    策略就不再看。这在跨组织场景里是危险的默认值——组织说「这家合作方的所有
--    Agent 都不许碰 restricted 数据」，Agent 级策略可以悄悄把它绕过去。
--
--    改成 Deny Override 之后：
--      * 作用域内的所有策略都必须同意，缺一即拒绝。
--      * 任何一条策略里的显式拒绝（denied_skills）都不能被别的策略覆盖。
--      * data_sharing 取最严格交集：只要有一条策略不允许该级别，就不允许。
--      * 被撤销 / 停用 / 回到待审核的策略是拒绝，不能被另一条更宽松的策略覆盖。
--      * 过期策略一律拒绝并要求重新审批：过期是「授权到期」，不是「从未存在过」。
--        把过期策略当成不存在，会让一条收窄的 Agent 级限制在到期之后悄悄变成
--        更宽的组织级权限。
--
-- 二、Skill 级作用域 —— 策略可以只针对某一个技能。
--    原来的策略只有组织级与 Agent 级两种作用域，技能授权只是策略里的列表，
--    无法单独对某个技能设限或设期。增加 skill_id 之后作用域有三个维度：
--    组织（agent_id 与 skill_id 均为空）、Agent（agent_id 非空）、Skill（skill_id
--    非空，可再叠加 agent_id）。
--
--    唯一索引必须按三个维度重排：原来「一个组织一条组织级策略」的部分唯一索引
--    会把 Skill 级策略也挡掉。

ALTER TABLE a2a_trust_policies
    ADD COLUMN IF NOT EXISTS denied_skills JSONB NOT NULL DEFAULT '[]'::jsonb,
    ADD COLUMN IF NOT EXISTS expires_at TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS skill_id TEXT;

DROP INDEX IF EXISTS idx_a2a_trust_org_level;
DROP INDEX IF EXISTS idx_a2a_trust_agent_level;

CREATE UNIQUE INDEX IF NOT EXISTS idx_a2a_trust_org_level
    ON a2a_trust_policies(tenant_id, organization_id)
    WHERE agent_id IS NULL AND skill_id IS NULL;
CREATE UNIQUE INDEX IF NOT EXISTS idx_a2a_trust_agent_level
    ON a2a_trust_policies(tenant_id, organization_id, agent_id)
    WHERE agent_id IS NOT NULL AND skill_id IS NULL;
CREATE UNIQUE INDEX IF NOT EXISTS idx_a2a_trust_skill_level
    ON a2a_trust_policies(tenant_id, organization_id, skill_id)
    WHERE skill_id IS NOT NULL AND agent_id IS NULL;
CREATE UNIQUE INDEX IF NOT EXISTS idx_a2a_trust_agent_skill_level
    ON a2a_trust_policies(tenant_id, organization_id, agent_id, skill_id)
    WHERE skill_id IS NOT NULL AND agent_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_a2a_trust_policies_expiry
    ON a2a_trust_policies(tenant_id, expires_at) WHERE expires_at IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_a2a_trust_policies_skill
    ON a2a_trust_policies(tenant_id, organization_id, skill_id) WHERE skill_id IS NOT NULL;
