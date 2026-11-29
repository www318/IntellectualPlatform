-- Feishu approval result delivery must wait for the tool execution to finish.
--
-- ``tool_executions.result_json`` defaults to '{}' while the execution is still
-- running, so an empty result cannot distinguish "not finished yet" from a tool
-- that genuinely returned nothing. Expose the execution status and only hand
-- the row to the worker once the approved call reached a terminal state;
-- otherwise the first poll after the approval decision would reply with a
-- generic message and mark the origin as notified.

DROP FUNCTION IF EXISTS ipx_feishu_pending_approval_results();

CREATE OR REPLACE FUNCTION ipx_feishu_pending_approval_results()
RETURNS TABLE(
    approval_id UUID, tenant_id UUID, message_id VARCHAR(200),
    decision TEXT, execution_status TEXT, result_json JSONB, error TEXT
)
LANGUAGE sql SECURITY DEFINER SET search_path = public AS $$
    SELECT o.approval_id, o.tenant_id, o.message_id, a.status::text,
           coalesce(e.status, '')::text, e.result_json, e.error
    FROM feishu_approval_origins o
    JOIN tool_approvals a ON a.id = o.approval_id AND a.tenant_id = o.tenant_id
    LEFT JOIN tool_executions e ON e.id = a.execution_id AND e.tenant_id = a.tenant_id
    WHERE o.notified_at IS NULL
      AND a.status <> 'pending'
      AND (a.status <> 'approved' OR coalesce(e.status, '') IN ('completed', 'failed'))
    ORDER BY o.created_at
    LIMIT 20
$$;

GRANT EXECUTE ON FUNCTION ipx_feishu_pending_approval_results() TO ipx_app;
