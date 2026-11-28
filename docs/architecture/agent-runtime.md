# WP08 Agent Runtime — first implementation

## Request lifecycle

```mermaid
sequenceDiagram
  participant UI as Web / Client
  participant API as IPX API
  participant DB as PostgreSQL (canonical metadata; SQLite test adapter)
  participant Tool as knowledge_search
  UI->>API: POST /api/knowledge-bases/{id}/agent
  API->>API: Verify bearer, tenant and knowledge base
  API->>DB: Create or validate conversation; insert run and user message
  API->>DB: Persist running tool step
  API->>Tool: Search indexed documents in this tenant + knowledge base
  Tool-->>API: Extractive answer and citations
  API->>DB: Persist step result, answer, citations and completed state
  API-->>UI: run_id, conversation_id, plan, citations
  UI->>API: GET conversation / GET run
  API->>DB: Read only rows owned by tenant and user
```

## Durable records

- `agent_conversations`: owner, tenant, knowledge base, title and timestamps.
- `agent_runs`: question, terminal/current state, answer and owner scope.
- `agent_run_steps`: ordered tool name, arguments, result, status and error.
- `agent_messages`: user/assistant/tool transcript and citation JSON, ordered by a monotonic per-conversation sequence.

PostgreSQL stores Agent metadata and execution history under tenant RLS. V017 adds the conversation/message/step tables and JSON compatibility columns used by the Python runtime. SQLite initialization remains available for isolated tests. Runtime cutover is pending because the existing Docker PostgreSQL volume has no `ipx_app` login role; see [database consolidation](../engineering/database-consolidation.md).

## Tool safety

`ToolRegistry` is an explicit allowlist. Tool input schemas are object schemas; required and unknown arguments are checked before invocation. A tool registered with `requires_approval=True` cannot run unless the caller passes an approval decision. No write-capable tool is registered in this first implementation. Approval request storage, approval endpoints and approval audit lifecycle remain future work.

The current planner is deterministic and runs one read-only knowledge search. There is no LLM planner, LangGraph graph, workflow queue, retry worker, or crash-resume worker yet. Run records are durable for inspection, while execution itself is synchronous in the API request.

## MCP endpoint

`POST /api/mcp` implements stateless Streamable HTTP JSON-RPC messages and returns `application/json`. It handles `initialize`, `ping`, `tools/list`, `tools/call`, and accepted notifications. MCP clients must send `Accept: application/json, text/event-stream`; Bearer authentication is required. `Origin` is checked against `IPX_MCP_ALLOWED_ORIGINS` whenever supplied. The endpoint does not issue a session ID, provide SSE, or support the GET event stream. The only exposed tool is tenant-scoped `knowledge_search`.

## API examples

```bash
curl -H "Authorization: Bearer $IPX_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"question":"What is our deployment procedure?"}' \
  http://localhost:8000/api/knowledge-bases/$IPX_KB_ID/agent

curl -H "Authorization: Bearer $IPX_TOKEN" \
  http://localhost:8000/api/agent/runs/$IPX_RUN_ID

curl -H "Authorization: Bearer $IPX_TOKEN" \
  http://localhost:8000/api/agent/conversations/$IPX_CONVERSATION_ID
```

MCP `tools/call` requires `arguments.knowledge_base_id`, `arguments.query`, and optionally `arguments.limit` (`1..20`). Knowledge-base ownership is rechecked from the authenticated tenant; caller-supplied tenant IDs are never accepted.
