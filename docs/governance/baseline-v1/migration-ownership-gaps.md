# 迁移归属缺口与待确认清单（v3）

> 本文件只列出缺口，不代为裁决。UNRESOLVED 版本不得被猜测性分配。

## UNRESOLVED（0 个）

- 无

## SHARED（17 个）

- V001 `V001__identity_and_tenant_security.sql` — 依据：共享基础设施（SQL 对象/文件名）
- V002 `V002__identity_sessions_and_security.sql` — 依据：共享基础设施（SQL 对象/文件名）
- V003 `V003__organization_hierarchy_and_members.sql` — 依据：共享基础设施（SQL 对象/文件名）
- V004 `V004__knowledge_documents_acl_and_outbox.sql` — 依据：共享基础设施（SQL 对象/文件名）
- V005 `V005__feishu_identity_and_inbox.sql` — 依据：共享基础设施（SQL 对象/文件名）
- V014 `V014__ipx_mcp_endpoint_health.sql` — 依据：共享基础设施（SQL 对象/文件名）
- V017 `V017__python_runtime_schema_compat.sql` — 依据：共享基础设施（SQL 对象/文件名）
- V018 `V018__feishu_delivery_attempts.sql` — 依据：共享基础设施（SQL 对象/文件名）
- V020 `V020__runtime_role_and_feishu_poll.sql` — 依据：共享基础设施（SQL 对象/文件名）
- V023 `V023__outbox_relay.sql` — 依据：共享基础设施（SQL 对象/文件名）
- V024 `V024__feishu_conversations.sql` — 依据：实现代码路径 services/feishu_connector/worker.py
- V026 `V026__connector_hub.sql` — 依据：共享基础设施（SQL 对象/文件名）
- V027 `V027__oauth_connections.sql` — 依据：实现代码路径 services/connector_hub/oauth_service.py
- V039 `V039__user_profiles.sql` — 依据：实现代码路径 packages/connector_hub/connectors/database.py
- V060 `V060__pairing_grants.sql` — 依据：共享基础设施（SQL 对象/文件名）
- V061 `V061__pairing_grants_privileges.sql` — 依据：共享基础设施（SQL 对象/文件名）
- V071 `V071__web_guidance_tools.sql` — 依据：实现代码路径 packages/connector_hub/connectors/web/connector.py

## 仅按功能语义归类、需负责人复核（85 个）

> 这些版本没有 SQL 注释需求编号，也没有可直接定性的服务路径；分类依据为 SQL 对象与功能语义，不视为已确认归属。
- V015 `V015__ipx_agent_checkpoints_and_tool_idempotency.sql` — 暂定 Agent Runtime；负责人：Agent Runtime 负责人（待确认）
- V016 `V016__ipx_workflow_dag_engine.sql` — 暂定 Agent Runtime；负责人：Agent Runtime 负责人（待确认）
- V019 `V019__ipx_retrieval_and_ingestion.sql` — 暂定 Knowledge & Context；负责人：Knowledge & Context 负责人（待确认）
- V021 `V021__document_chunk_pages.sql` — 暂定 Knowledge & Context；负责人：Knowledge & Context 负责人（待确认）
- V022 `V022__feishu_approval_results.sql` — 暂定 Enterprise Guard；负责人：Enterprise Guard 负责人（待确认）
- V025 `V025__knowledge_graph.sql` — 暂定 Knowledge Graph / Memory-KG；负责人：Knowledge Graph / Memory-KG 负责人（待确认）
- V028 `V028__document_ir_and_acl.sql` — 暂定 Knowledge & Context；负责人：Knowledge & Context 负责人（待确认）
- V029 `V029__feishu_approval_result_status.sql` — 暂定 Enterprise Guard；负责人：Enterprise Guard 负责人（待确认）
- V030 `V030__context_facts.sql` — 暂定 Knowledge & Context；负责人：Knowledge & Context 负责人（待确认）
- V031 `V031__entity_aliases.sql` — 暂定 Knowledge Graph / Memory-KG；负责人：Knowledge Graph / Memory-KG 负责人（待确认）
- V032 `V032__answer_skills.sql` — 暂定 Knowledge & Context；负责人：Knowledge & Context 负责人（待确认）
- V033 `V033__skill_engine_versions.sql` — 暂定 Knowledge & Context；负责人：Knowledge & Context 负责人（待确认）
- V034 `V034__agent_memory.sql` — 暂定 Memory Integration；负责人：Memory Integration 负责人（待确认）
- V035 `V035__skill_candidates.sql` — 暂定 Knowledge & Context；负责人：Knowledge & Context 负责人（待确认）
- V036 `V036__autonomy_schedules.sql` — 暂定 Agent Runtime；负责人：Agent Runtime 负责人（待确认）
- V037 `V037__autonomy_tool_policy.sql` — 暂定 Enterprise Guard；负责人：Enterprise Guard 负责人（待确认）
- V038 `V038__agent_delegation.sql` — 暂定 Agent Runtime；负责人：Agent Runtime 负责人（待确认）
- V040 `V040__collaboration_runs.sql` — 暂定 Collaboration；负责人：Collaboration 负责人（待确认）
- V041 `V041__document_version_compare_tool.sql` — 暂定 Knowledge & Context；负责人：Knowledge & Context 负责人（待确认）
- V042 `V042__agent_teams.sql` — 暂定 Collaboration；负责人：Collaboration 负责人（待确认）
- V043 `V043__web_intelligence_tools.sql` — 暂定 Browser / Desktop；负责人：Browser / Desktop 负责人（待确认）
- V044 `V044__workspace_and_artifacts.sql` — 暂定 Project & Workspace；负责人：Project & Workspace 负责人（待确认）
- V045 `V045__context_conventions.sql` — 暂定 Knowledge & Context；负责人：Knowledge & Context 负责人（待确认）
- V046 `V046__devices_and_local_tools.sql` — 暂定 Browser / Desktop；负责人：Browser / Desktop 负责人（待确认）
- V047 `V047__projects_and_execution_core.sql` — 暂定 Agent Runtime；负责人：Agent Runtime 负责人（待确认）
- V048 `V048__run_events_and_usage_attribution.sql` — 暂定 Observability & Cost；负责人：Observability & Cost 负责人（待确认）
- V049 `V049__run_permission_mode.sql` — 暂定 Agent Runtime；负责人：Agent Runtime 负责人（待确认）
- V050 `V050__agent_runtime_binding.sql` — 暂定 Agent Runtime；负责人：Agent Runtime 负责人（待确认）
- V051 `V051__document_metadata_and_relations.sql` — 暂定 Knowledge & Context；负责人：Knowledge & Context 负责人（待确认）
- V052 `V052__templates_and_plugins.sql` — 暂定 Plugin Platform；负责人：Plugin Platform 负责人（待确认）
- V053 `V053__harness_external_config.sql` — 暂定 Agent Runtime；负责人：Agent Runtime 负责人（待确认）
- V054 `V054__plugin_runtime_declarations.sql` — 暂定 Plugin Platform；负责人：Plugin Platform 负责人（待确认）
- V055 `V055__project_tasks.sql` — 暂定 Project & Workspace；负责人：Project & Workspace 负责人（待确认）
- V056 `V056__cost_ledger.sql` — 暂定 Observability & Cost；负责人：Observability & Cost 负责人（待确认）
- V057 `V057__traces_and_spans.sql` — 暂定 Observability & Cost；负责人：Observability & Cost 负责人（待确认）
- V058 `V058__usage_token_dimensions.sql` — 暂定 Observability & Cost；负责人：Observability & Cost 负责人（待确认）
- V059 `V059__agent_version_releases.sql` — 暂定 Agent Runtime；负责人：Agent Runtime 负责人（待确认）
- V062 `V062__mobile_push_devices.sql` — 暂定 Browser / Desktop；负责人：Browser / Desktop 负责人（待确认）
- V063 `V063__agent_run_questions.sql` — 暂定 Agent Runtime；负责人：Agent Runtime 负责人（待确认）
- V064 `V064__local_run_command.sql` — 暂定 Browser / Desktop；负责人：Browser / Desktop 负责人（待确认）
- V065 `V065__computer_use.sql` — 暂定 Browser / Desktop；负责人：Browser / Desktop 负责人（待确认）
- V066 `V066__agent_chat_without_knowledge_base.sql` — 暂定 Knowledge & Context；负责人：Knowledge & Context 负责人（待确认）
- V067 `V067__computer_focus_requires_approval.sql` — 暂定 Enterprise Guard；负责人：Enterprise Guard 负责人（待确认）
- V068 `V068__computer_use_cross_platform_refs.sql` — 暂定 Browser / Desktop；负责人：Browser / Desktop 负责人（待确认）
- V069 `V069__agent_memory_taxonomy.sql` — 暂定 Memory Integration；负责人：Memory Integration 负责人（待确认）
- V073 `V073__agent_tool_reconciliation.sql` — 暂定 Agent Runtime；负责人：Agent Runtime 负责人（待确认）
- V074 `V074__budget_policy_and_cost_integrity.sql` — 暂定 Observability & Cost；负责人：Observability & Cost 负责人（待确认）
- V075 `V075__local_write_file.sql` — 暂定 Browser / Desktop；负责人：Browser / Desktop 负责人（待确认）
- V077 `V077__bind_local_read_tools.sql` — 暂定 Browser / Desktop；负责人：Browser / Desktop 负责人（待确认）
- V078 `V078__device_pairing_approval.sql` — 暂定 Browser / Desktop；负责人：Browser / Desktop 负责人（待确认）
- V079 `V079__approval_resume.sql` — 暂定 Enterprise Guard；负责人：Enterprise Guard 负责人（待确认）
- V080 `V080__approval_resume_lease.sql` — 暂定 Enterprise Guard；负责人：Enterprise Guard 负责人（待确认）
- V082 `V082__local_search_files.sql` — 暂定 Browser / Desktop；负责人：Browser / Desktop 负责人（待确认）
- V083 `V083__coding_agent_patch_and_verification.sql` — 暂定 Agent Runtime；负责人：Agent Runtime 负责人（待确认）
- V084 `V084__task_control_and_schedule_history.sql` — 暂定 Agent Runtime；负责人：Agent Runtime 负责人（待确认）
- V085 `V085__computer_use_observation_snapshot.sql` — 暂定 Browser / Desktop；负责人：Browser / Desktop 负责人（待确认）
- V086 `V086__builtin_agent_presets.sql` — 暂定 Agent Runtime；负责人：Agent Runtime 负责人（待确认）
- V087 `V087__collaboration_task_executions.sql` — 暂定 Collaboration；负责人：Collaboration 负责人（待确认）
- V088 `V088__collaboration_reconcile.sql` — 暂定 Collaboration；负责人：Collaboration 负责人（待确认）
- V089 `V089__collaboration_temporal_lifecycle.sql` — 暂定 Collaboration；负责人：Collaboration 负责人（待确认）
- V090 `V090__coding_agent_local_write_tools.sql` — 暂定 Browser / Desktop；负责人：Browser / Desktop 负责人（待确认）
- V091 `V091__desktop_browser_tools.sql` — 暂定 Browser / Desktop；负责人：Browser / Desktop 负责人（待确认）
- V092 `V092__device_tool_catalog.sql` — 暂定 Browser / Desktop；负责人：Browser / Desktop 负责人（待确认）
- V093 `V093__context_snapshots.sql` — 暂定 Knowledge & Context；负责人：Knowledge & Context 负责人（待确认）
- V095 `V095__memory_governance.sql` — 暂定 Memory Integration；负责人：Memory Integration 负责人（待确认）
- V096 `V096__agent_delegation_lineage_and_policy.sql` — 暂定 Enterprise Guard；负责人：Enterprise Guard 负责人（待确认）
- V098 `V098__change_review_sessions.sql` — 暂定 Change Review；负责人：Change Review 负责人（待确认）
- V099 `V099__agent_run_lineage_integrity.sql` — 暂定 Agent Runtime；负责人：Agent Runtime 负责人（待确认）
- V101 `V101__change_review_finding_versions.sql` — 暂定 Change Review；负责人：Change Review 负责人（待确认）
- V103 `V103__delegation_policy_and_budget.sql` — 暂定 Observability & Cost；负责人：Observability & Cost 负责人（待确认）
- V104 `V104__change_review_conflicts.sql` — 暂定 Change Review；负责人：Change Review 负责人（待确认）
- V105 `V105__change_review_decisions.sql` — 暂定 Change Review；负责人：Change Review 负责人（待确认）
- V106 `V106__delegation_outbox_dispatcher.sql` — 暂定 Agent Runtime；负责人：Agent Runtime 负责人（待确认）
- V107 `V107__agent_activity_operations.sql` — 暂定 Agent Runtime；负责人：Agent Runtime 负责人（待确认）
- V108 `V108__change_review_context_snapshot.sql` — 暂定 Change Review；负责人：Change Review 负责人（待确认）
- V109 `V109__server_browser_tools.sql` — 暂定 Browser / Desktop；负责人：Browser / Desktop 负责人（待确认）
- V110 `V110__reviewer_llm_executions.sql` — 暂定 Agent Runtime；负责人：Agent Runtime 负责人（待确认）
- V111 `V111__conflict_resolutions.sql` — 暂定 Change Review；负责人：Change Review 负责人（待确认）
- V112 `V112__team_control_plane.sql` — 暂定 Collaboration；负责人：Collaboration 负责人（待确认）
- V114 `V114__entity_alias_evidence.sql` — 暂定 Knowledge Graph / Memory-KG；负责人：Knowledge Graph / Memory-KG 负责人（待确认）
- V118 `V118__a2a_registry.sql` — 暂定 A2A；负责人：A2A 负责人（待确认）
- V121 `V121__a2a_identity.sql` — 暂定 A2A；负责人：A2A 负责人（待确认）
- V122 `V122__a2a_trust.sql` — 暂定 A2A；负责人：A2A 负责人（待确认）
- V124 `V124__a2a_server_tasks.sql` — 暂定 A2A；负责人：A2A 负责人（待确认）
- V129 `V129__a2a_trust_deny_override.sql` — 暂定 A2A；负责人：A2A 负责人（待确认）

## 无直接实现文件证据（按文件名/文档归类，需复核）


## 无测试文件证据


## 需负责人签字的显式需求编号

- V116 — KG-01 — KG 工作流负责人（待签字）
- V117 — KG-03 — KG 工作流负责人（待签字）
- V119 — BW-06-02 — Browser 工作流负责人（待签字）
- V123 — KG-12 — KG 工作流负责人（待签字）
- V125 — PLG-02 — Plugin 工作流负责人（待签字）
- V126 — KG-13-02 — KG 工作流负责人（待签字）
- V127 — CR-16 — Change Review 工作流负责人（待签字）
- V128 — PLG-03 — Plugin 工作流负责人（待签字）
- V130 — KG-13-03 — KG 工作流负责人（待签字）
- V131 — PLG-04 — Plugin 工作流负责人（待签字）
- V132 — PLG-06 — Plugin 工作流负责人（待签字）
- V133 — PLG-07 — Plugin 工作流负责人（待签字）
- V134 — PLG-11 — Plugin 工作流负责人（待签字）
