-- 工具调用人工核对：UNCERTAIN 的调用必须能被人核对后解除阻塞。
--
-- 执行器把中断的调用标成 UNCERTAIN，避免自动重放产生第二次外部副作用；
-- 但在核对之前这类运行既不能重试也不能恢复。这里补两件事：
--   1) arguments_json —— 把「调用时到底传了什么」留在账本里，核对时才有证据；
--   2) reconciliation_* —— 谁在什么时候、依据什么把这次调用判成
--      succeeded（远端已生效）或 no_side_effect（确认没有发出）。
ALTER TABLE agent_tool_executions
    ADD COLUMN IF NOT EXISTS arguments_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    ADD COLUMN IF NOT EXISTS reconciliation_outcome VARCHAR(24),
    ADD COLUMN IF NOT EXISTS reconciliation_note TEXT NOT NULL DEFAULT '',
    ADD COLUMN IF NOT EXISTS reconciled_by UUID REFERENCES users(id) ON DELETE SET NULL,
    ADD COLUMN IF NOT EXISTS reconciled_at TIMESTAMPTZ;

-- no_side_effect 的核对会删除调用行，让恢复后的运行可以重新声明这次调用；
-- 该删除留下的证据在 audit_logs 里。
ALTER TABLE agent_tool_executions
    ADD CONSTRAINT agent_tool_executions_reconciliation_outcome_check
    CHECK (
        reconciliation_outcome IS NULL
        OR reconciliation_outcome IN ('succeeded', 'no_side_effect')
    );
