-- 预算策略与成本完整性。
--
-- 之前的预算只是一条配置记录：没有任何执行路径读它，超额也不会阻止模型调用。
-- 现在预算带显式策略，并且在模型调用前检查：
--   warn     —— 只记录告警，不阻止调用（默认，保持既有行为）；
--   pause    —— 超额后拒绝新的模型调用；
--   approval —— 超额后拒绝，并要求管理员调整预算后再继续。
--
-- ``model_usage.cost_status`` 把「这条用量是否已被定价」变成可查询的事实，
-- 而不是只在日志里。取值：
--   priced   —— 已按某个价格版本计价；
--   unpriced —— 没有可用的价格（报表缺口）；
--   error    —— 计价过程失败（需要排查）；
--   unknown  —— 历史行或尚未处理。
ALTER TABLE budgets
    ADD COLUMN IF NOT EXISTS policy VARCHAR(16) NOT NULL DEFAULT 'warn';

ALTER TABLE budgets
    ADD CONSTRAINT budgets_policy_check
    CHECK (policy IN ('warn', 'pause', 'approval'));

-- 代码评审、记忆抽取等模型调用不属于任何 execution。此前 cost_entries 的
-- execution_id NOT NULL 让这些用量永远无法计价，而 best-effort 只把它记进日志：
-- 账本看起来完整，实际漏账。允许 NULL 后它们仍会被计价，只是在按项目汇总时
-- 不属于任何项目。
ALTER TABLE cost_entries ALTER COLUMN execution_id DROP NOT NULL;

ALTER TABLE model_usage
    ADD COLUMN IF NOT EXISTS cost_status VARCHAR(16) NOT NULL DEFAULT 'unknown';

ALTER TABLE model_usage
    ADD CONSTRAINT model_usage_cost_status_check
    CHECK (cost_status IN ('priced', 'unpriced', 'error', 'unknown'));

-- 历史行按「是否引用过价格版本」回填，不做金额猜测。
UPDATE model_usage
   SET cost_status = CASE WHEN price_version_id IS NOT NULL THEN 'priced' ELSE 'unpriced' END
 WHERE cost_status = 'unknown';

CREATE INDEX IF NOT EXISTS idx_model_usage_cost_status
    ON model_usage(tenant_id, cost_status, created_at DESC);
