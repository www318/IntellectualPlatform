# Workflow Studio: backend connected

The tenant admin console connects to the workflow API instead of remaining a standalone editor.

## Available from the UI

1. Edit a DAG definition on a visual canvas: nodes are added from a type palette and dragged
   into position; the definition is still edited as JSON underneath.
2. Validate JSON locally; server-side validation checks node types, dependencies, cycles, conditions, retry limits, and compensation declarations.
3. Create a workflow and publish a new immutable version.
4. Start the active version through Temporal.
5. Poll a newly started run and inspect its status, nodes, output, errors, and recent run history.

The API supports `DATA_SET`, `DATA_COPY`, `DATA_MERGE`, and `DATA_SUM` nodes. The canvas
additionally offers `AGENT_QUERY` (knowledge question) nodes. The UI still does not offer
editing or deletion of existing workflow metadata, pause/resume/cancel, or arbitrary
MCP/Agent side-effect nodes.

## Routes

- `GET /api/v1/workflows`
- `POST /api/v1/workflows`
- `POST /api/v1/workflows/{workflow_id}/versions`
- `POST /api/v1/workflows/{workflow_id}/runs`
- `GET /api/v1/workflows/{workflow_id}/runs?limit=20`
- `GET /api/v1/workflows/runs/{run_id}`

All endpoints require a Bearer access token. Listing, publishing, starting, and history listing require a tenant administrator. Run detail is visible to the run creator or an administrator in the same tenant.

## Local run

Start API + Temporal + workflow worker using the existing Compose `core` and `workflow` profiles. Open the Web Console at `http://localhost:18000`, register or log in as a tenant administrator, open **企业管理**, then use **工作流 Studio**. The sample definition runs two independent values in parallel, sums them, and evaluates a condition.

## Limits

Workflow definitions and execution state live in the shared PostgreSQL database
(`workflow_definitions`, `workflow_definition_versions`, `workflow_runs`, `workflow_node_runs`
— V016) with RLS, alongside the Java Identity service; there is no separate SQLite path.
Remaining gaps are the ones listed above: no metadata edit/delete, no run
pause/resume/cancel, and no arbitrary MCP/Agent side-effect nodes.
