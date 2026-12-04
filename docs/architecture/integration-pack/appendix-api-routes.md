# Appendix A · HTTP 路由清单

由 `services/api/routers/*.py` 中的 `@router` 装饰器生成，共 **195** 个声明；FastAPI OpenAPI 快照中为 **148** 个路径 / **193** 个操作（部分端点不在 schema 中，另有 `/api/health` 等主应用路由）。
`/v1/...` 与 `/api/v1/...` 是同一处理函数的双前缀别名。

| 路由文件 | 端点 |
| --- | --- |
| `agent.py` | 21 |
| `knowledge.py` | 18 |
| `auth.py` | 12 |
| `workflow.py` | 11 |
| `mcp.py` | 10 |
| `skills.py` | 10 |
| `workspace.py` | 10 |
| `context.py` | 9 |
| `data_sources.py` | 9 |
| `collaboration.py` | 7 |
| `collaboration_temporal.py` | 7 |
| `devices.py` | 7 |
| `harnesses.py` | 7 |
| `team.py` | 7 |
| `autonomy.py` | 6 |
| `feishu.py` | 6 |
| `oauth.py` | 6 |
| `artifacts.py` | 5 |
| `learning.py` | 5 |
| `model_providers.py` | 5 |
| `memory.py` | 4 |
| `projects.py` | 3 |
| `runs.py` | 3 |
| `delegation.py` | 2 |
| `evaluation.py` | 2 |
| `agent_stream.py` | 1 |
| `inbox.py` | 1 |
| `tool_contracts.py` | 1 |

## 明细

| 方法 | 路径 | 文件 |
| --- | --- | --- |
| GET | `/api/agent/conversations` | `agent.py` |
| GET | `/api/agent/conversations/{conversation_id}` | `agent.py` |
| DELETE | `/api/agent/conversations/{conversation_id}` | `agent.py` |
| GET | `/api/agent/runs` | `agent.py` |
| POST | `/api/agent/runs` | `agent.py` |
| GET | `/api/agent/runs/{run_id}` | `agent.py` |
| POST | `/api/agent/runs/{run_id}/resume` | `agent.py` |
| GET | `/api/agent/tools` | `agent.py` |
| GET | `/api/agents` | `agent.py` |
| POST | `/api/agents` | `agent.py` |
| GET | `/api/agents/directory` | `agent.py` |
| PATCH | `/api/agents/{agent_id}` | `agent.py` |
| GET | `/api/agents/{agent_id}/tools` | `agent.py` |
| PUT | `/api/agents/{agent_id}/tools/{tool_id}` | `agent.py` |
| GET | `/api/agents/{agent_id}/versions` | `agent.py` |
| POST | `/api/knowledge-bases/{kb_id}/agent` | `agent.py` |
| GET | `/api/model-usage` | `agent.py` |
| GET | `/api/tool-approvals` | `agent.py` |
| POST | `/api/tool-approvals/{approval_id}/decision` | `agent.py` |
| GET | `/api/tool-executions` | `agent.py` |
| GET | `/api/tool-registry` | `agent.py` |
| GET | `/api/tools` | `agent.py` |
| POST | `/api/knowledge-bases/{kb_id}/agent/stream` | `agent_stream.py` |
| GET | `/api/artifacts` | `artifacts.py` |
| POST | `/api/artifacts` | `artifacts.py` |
| GET | `/api/artifacts/{artifact_id}` | `artifacts.py` |
| GET | `/api/artifacts/{artifact_id}/download` | `artifacts.py` |
| POST | `/api/artifacts/{artifact_id}/versions` | `artifacts.py` |
| GET | `/api/audit-logs` | `auth.py` |
| POST | `/api/auth/login` | `auth.py` |
| GET | `/api/auth/me` | `auth.py` |
| PATCH | `/api/auth/me` | `auth.py` |
| DELETE | `/api/auth/me/avatar` | `auth.py` |
| POST | `/api/auth/me/avatar` | `auth.py` |
| POST | `/api/auth/refresh` | `auth.py` |
| POST | `/api/auth/register` | `auth.py` |
| GET | `/api/departments` | `auth.py` |
| GET | `/api/organizations` | `auth.py` |
| POST | `/api/organizations` | `auth.py` |
| GET | `/api/users` | `auth.py` |
| GET | `/api/autonomy/schedules` | `autonomy.py` |
| POST | `/api/autonomy/schedules` | `autonomy.py` |
| DELETE | `/api/autonomy/schedules/{schedule_id}` | `autonomy.py` |
| GET | `/api/autonomy/schedules/{schedule_id}` | `autonomy.py` |
| PATCH | `/api/autonomy/schedules/{schedule_id}` | `autonomy.py` |
| POST | `/api/autonomy/schedules/{schedule_id}/run` | `autonomy.py` |
| GET | `/api/collaborations` | `collaboration.py` |
| POST | `/api/collaborations` | `collaboration.py` |
| GET | `/api/collaborations/{run_id}` | `collaboration.py` |
| POST | `/api/collaborations/{run_id}/review` | `collaboration.py` |
| POST | `/api/collaborations/{run_id}/tasks/{task_id}/complete` | `collaboration.py` |
| POST | `/api/collaborations/{run_id}/tasks/{task_id}/fail` | `collaboration.py` |
| POST | `/api/collaborations/{run_id}/tasks/{task_id}/start` | `collaboration.py` |
| GET | `/api/collaborations` | `collaboration_temporal.py` |
| POST | `/api/collaborations` | `collaboration_temporal.py` |
| GET | `/api/collaborations/{run_id}` | `collaboration_temporal.py` |
| POST | `/api/collaborations/{run_id}/review` | `collaboration_temporal.py` |
| POST | `/api/collaborations/{run_id}/tasks/{task_id}/complete` | `collaboration_temporal.py` |
| POST | `/api/collaborations/{run_id}/tasks/{task_id}/fail` | `collaboration_temporal.py` |
| POST | `/api/collaborations/{run_id}/tasks/{task_id}/start` | `collaboration_temporal.py` |
| GET | `/api/context/bundle` | `context.py` |
| GET | `/api/context/conventions` | `context.py` |
| POST | `/api/context/conventions` | `context.py` |
| DELETE | `/api/context/conventions/{convention_id}` | `context.py` |
| PATCH | `/api/context/conventions/{convention_id}` | `context.py` |
| GET | `/api/context/entities` | `context.py` |
| POST | `/api/context/entities/{entity_id}/aliases` | `context.py` |
| POST | `/api/context/entities/{entity_id}/merge` | `context.py` |
| GET | `/api/context/facts` | `context.py` |
| GET | `/api/data-sources` | `data_sources.py` |
| POST | `/api/data-sources` | `data_sources.py` |
| DELETE | `/api/data-sources/{data_source_id}` | `data_sources.py` |
| GET | `/api/data-sources/{data_source_id}` | `data_sources.py` |
| PATCH | `/api/data-sources/{data_source_id}` | `data_sources.py` |
| GET | `/api/data-sources/{data_source_id}/records` | `data_sources.py` |
| GET | `/api/data-sources/{data_source_id}/runs` | `data_sources.py` |
| POST | `/api/data-sources/{data_source_id}/sync` | `data_sources.py` |
| POST | `/api/data-sources/{data_source_id}/sync-async` | `data_sources.py` |
| GET | `/api/agent/delegations` | `delegation.py` |
| POST | `/api/agents/{parent_agent_id}/delegate` | `delegation.py` |
| GET | `/api/devices` | `devices.py` |
| POST | `/api/devices` | `devices.py` |
| DELETE | `/api/devices/{device_id}` | `devices.py` |
| PATCH | `/api/devices/{device_id}` | `devices.py` |
| PUT | `/api/devices/{device_id}/capabilities` | `devices.py` |
| GET | `/api/devices/{device_id}/requests` | `devices.py` |
| POST | `/api/devices/{device_id}/token` | `devices.py` |
| POST | `/api/evaluations/compare` | `evaluation.py` |
| POST | `/api/evaluations/run` | `evaluation.py` |
| GET | `/api/feishu/chat-bindings` | `feishu.py` |
| POST | `/api/feishu/chat-bindings` | `feishu.py` |
| DELETE | `/api/feishu/chat-bindings/{chat_id}` | `feishu.py` |
| GET | `/api/feishu/user-mappings` | `feishu.py` |
| POST | `/api/feishu/user-mappings` | `feishu.py` |
| DELETE | `/api/feishu/user-mappings/{open_id}` | `feishu.py` |
| GET | `/api/harnesses` | `harnesses.py` |
| POST | `/api/harnesses` | `harnesses.py` |
| PATCH | `/api/harnesses/{harness_id}` | `harnesses.py` |
| GET | `/api/model-profiles` | `harnesses.py` |
| POST | `/api/model-profiles` | `harnesses.py` |
| GET | `/api/model-providers` | `harnesses.py` |
| POST | `/api/model-providers` | `harnesses.py` |
| GET | `/api/inbox` | `inbox.py` |
| DELETE | `/api/documents/{doc_id}` | `knowledge.py` |
| GET | `/api/documents/{doc_id}` | `knowledge.py` |
| GET | `/api/documents/{doc_id}/acl` | `knowledge.py` |
| PUT | `/api/documents/{doc_id}/acl` | `knowledge.py` |
| POST | `/api/documents/{doc_id}/complete` | `knowledge.py` |
| GET | `/api/documents/{doc_id}/content` | `knowledge.py` |
| GET | `/api/documents/{doc_id}/download-url` | `knowledge.py` |
| POST | `/api/documents/{doc_id}/reindex` | `knowledge.py` |
| GET | `/api/documents/{doc_id}/source-link` | `knowledge.py` |
| GET | `/api/documents/{doc_id}/versions` | `knowledge.py` |
| GET | `/api/documents/{doc_id}/versions/{from_version}/diff/{to_version}` | `knowledge.py` |
| GET | `/api/knowledge-bases` | `knowledge.py` |
| POST | `/api/knowledge-bases` | `knowledge.py` |
| DELETE | `/api/knowledge-bases/{kb_id}` | `knowledge.py` |
| GET | `/api/knowledge-bases/{kb_id}/documents` | `knowledge.py` |
| POST | `/api/knowledge-bases/{kb_id}/documents` | `knowledge.py` |
| POST | `/api/knowledge-bases/{kb_id}/query` | `knowledge.py` |
| POST | `/api/knowledge-bases/{kb_id}/uploads/presign` | `knowledge.py` |
| GET | `/api/learning/candidates` | `learning.py` |
| POST | `/api/learning/candidates` | `learning.py` |
| GET | `/api/learning/candidates/{candidate_id}` | `learning.py` |
| POST | `/api/learning/candidates/{candidate_id}/decision` | `learning.py` |
| POST | `/api/learning/candidates/{candidate_id}/evaluate` | `learning.py` |
| GET | `/api/mcp` | `mcp.py` |
| POST | `/api/mcp` | `mcp.py` |
| GET | `/api/mcp/endpoints` | `mcp.py` |
| POST | `/api/mcp/endpoints` | `mcp.py` |
| POST | `/api/mcp/endpoints/{endpoint_id}/probe` | `mcp.py` |
| POST | `/api/mcp/endpoints/{endpoint_id}/sync` | `mcp.py` |
| POST | `/api/mcp/manifests` | `mcp.py` |
| GET | `/api/mcp/servers` | `mcp.py` |
| POST | `/api/mcp/servers` | `mcp.py` |
| POST | `/api/mcp/servers/{server_id}/sync` | `mcp.py` |
| GET | `/api/memories` | `memory.py` |
| POST | `/api/memories` | `memory.py` |
| GET | `/api/memories/me` | `memory.py` |
| DELETE | `/api/memories/{memory_id}` | `memory.py` |
| DELETE | `/api/model-profiles/{profile_id}` | `model_providers.py` |
| PATCH | `/api/model-profiles/{profile_id}` | `model_providers.py` |
| DELETE | `/api/model-providers/{provider_id}` | `model_providers.py` |
| PATCH | `/api/model-providers/{provider_id}` | `model_providers.py` |
| POST | `/api/model-providers/{provider_id}/profiles` | `model_providers.py` |
| GET | `/api/oauth/callback` | `oauth.py` |
| GET | `/api/oauth/connections` | `oauth.py` |
| POST | `/api/oauth/connections` | `oauth.py` |
| DELETE | `/api/oauth/connections/{connection_id}` | `oauth.py` |
| GET | `/api/oauth/connections/{connection_id}/authorize-url` | `oauth.py` |
| POST | `/api/oauth/connections/{connection_id}/refresh` | `oauth.py` |
| GET | `/api/projects` | `projects.py` |
| POST | `/api/projects` | `projects.py` |
| GET | `/api/projects/{project_id}` | `projects.py` |
| GET | `/api/runs` | `runs.py` |
| GET | `/api/runs/{run_id}` | `runs.py` |
| GET | `/api/runs/{run_id}/events` | `runs.py` |
| GET | `/api/skills` | `skills.py` |
| POST | `/api/skills` | `skills.py` |
| GET | `/api/skills/export` | `skills.py` |
| POST | `/api/skills/import` | `skills.py` |
| POST | `/api/skills/preview` | `skills.py` |
| DELETE | `/api/skills/{skill_id}` | `skills.py` |
| GET | `/api/skills/{skill_id}` | `skills.py` |
| PATCH | `/api/skills/{skill_id}` | `skills.py` |
| POST | `/api/skills/{skill_id}/rollback` | `skills.py` |
| GET | `/api/skills/{skill_id}/versions` | `skills.py` |
| GET | `/api/team-runs` | `team.py` |
| GET | `/api/team-runs/{run_id}` | `team.py` |
| GET | `/api/team-runs/{run_id}/board` | `team.py` |
| GET | `/api/teams` | `team.py` |
| POST | `/api/teams` | `team.py` |
| DELETE | `/api/teams/{team_id}` | `team.py` |
| POST | `/api/teams/{team_id}/runs` | `team.py` |
| POST | `/api/tools/contracts/validate` | `tool_contracts.py` |
| GET | `/api/v1/workflows` | `workflow.py` |
| POST | `/api/v1/workflows` | `workflow.py` |
| GET | `/api/v1/workflows/runs/{run_id}` | `workflow.py` |
| GET | `/api/v1/workflows/{workflow_id}/runs` | `workflow.py` |
| POST | `/api/v1/workflows/{workflow_id}/runs` | `workflow.py` |
| POST | `/api/v1/workflows/{workflow_id}/versions` | `workflow.py` |
| GET | `/v1/workflows` | `workflow.py` |
| POST | `/v1/workflows` | `workflow.py` |
| GET | `/v1/workflows/runs/{run_id}` | `workflow.py` |
| POST | `/v1/workflows/{workflow_id}/runs` | `workflow.py` |
| POST | `/v1/workflows/{workflow_id}/versions` | `workflow.py` |
| GET | `/api/workspaces` | `workspace.py` |
| POST | `/api/workspaces` | `workspace.py` |
| POST | `/api/workspaces/gc` | `workspace.py` |
| DELETE | `/api/workspaces/{workspace_id}` | `workspace.py` |
| GET | `/api/workspaces/{workspace_id}` | `workspace.py` |
| GET | `/api/workspaces/{workspace_id}/files` | `workspace.py` |
| POST | `/api/workspaces/{workspace_id}/files` | `workspace.py` |
| GET | `/api/workspaces/{workspace_id}/files/content` | `workspace.py` |
| POST | `/api/workspaces/{workspace_id}/restore` | `workspace.py` |
| POST | `/api/workspaces/{workspace_id}/snapshot` | `workspace.py` |
