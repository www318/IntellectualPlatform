-- Runtime role is intentionally non-superuser. Grant only the business tables
-- used by IPX services; new tables require an explicit later migration grant.
GRANT USAGE ON SCHEMA public TO ipx_app;
GRANT SELECT ON flyway_schema_history TO ipx_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON
 tenants, users, organizations, departments, roles, user_roles, permissions,
 role_permissions, department_members, api_keys, audit_logs, login_attempts,
 refresh_sessions, knowledge_bases, knowledge_base_members, documents,
 document_versions, document_chunks, ingestion_jobs, model_usage, outbox_events,
 mcp_servers, tool_definitions, agent_definitions, agent_runs,
 agent_tool_bindings, tool_executions, tool_approvals,
 agent_conversations, agent_messages, agent_run_steps,
 agent_run_checkpoints, agent_tool_executions,
 feishu_user_bindings, feishu_user_mappings, feishu_chat_bindings,
 feishu_processed_events, feishu_inbox_events, feishu_outbox_events,
 feishu_approval_cards, feishu_message_deliveries, mcp_request_nonces,
 workflow_definitions, workflow_definition_versions, workflow_runs,
 workflow_node_runs
 TO ipx_app;

-- Polling needs to discover a bound chat before it knows the tenant. Keep
-- this cross-tenant lookup in one narrow, owner-run function.
CREATE OR REPLACE FUNCTION ipx_feishu_poll_chats()
RETURNS TABLE(chat_id VARCHAR(160))
LANGUAGE sql SECURITY DEFINER SET search_path=public AS $$
 SELECT DISTINCT b.chat_id FROM feishu_chat_bindings b WHERE b.enabled = true
$$;
GRANT EXECUTE ON FUNCTION ipx_feishu_poll_chats() TO ipx_app;
