# E2E-04b Desktop Multi-Agent Development Orchestration

**Status: implementation complete for source/API flow; real GUI and connected-device acceptance remains pending.**

## Phase 0 audit

- `TeamsPage` previously listed and replayed Team Runs but could not create them.
- Team execution planned tasks inside the execution request, so a Desktop preview could not guarantee the user-confirmed DAG was the DAG that ran.
- Tauri Worktree commands operated only on the globally open editor Workspace, not an explicitly selected Project Workspace.
- Team runs already reused `agent_team_runs`, `agent_team_tasks`, child `agent_runs`, and `run_events`; this implementation keeps those models and adds no parallel state machine.
- Team Run events are indexed by the Team Run ID. Agent Command Center uses the Supervisor Agent Run ID. A durable Supervisor execution index is now created so the existing Run Tree can open Team children.

## Implemented

1. **Desktop creation flow** — select a Project, its bound Repository, the current registered device, a Workspace on that device, and a local Git branch. Enter an objective and relative Files Scope patterns, choose read/write/delete permissions, preview the Team plan, and explicitly confirm before launch.
2. **Plan contract** — `POST /api/teams/{team_id}/plan` previews the existing planner without persisting a run. `POST /api/teams/{team_id}/runs` accepts that normalized `planned_tasks` list and a client run ID; the server validates it again and executes that exact DAG. Same-key retries return the existing run, with submissions serialized on the Team row.
3. **Native Worktree preflight** — new Tauri commands list branches and create/list/remove Worktrees against the selected root. Each child Worktree starts from the selected local branch and is bound to the same Project Task, Workspace, registered Device, Repository, and Files Scope. Before Team submission, Desktop verifies repository identity, branch availability, base commit consistency, unique Worktree IDs and binding fields. Cleanup is non-forced and only attempted for unused rejected bindings.
4. **Execution visibility** — Team board data now includes the read-only Files Scope, Worktree branch/status/device, aggregate token/cost usage, and Supervisor Run ID. The Team page polls the board while active, reconnects SSE from event sequence IDs, links child runs to their details, and opens the existing Agent Command Center on the Supervisor Run.
5. **Cancellation** — `POST /api/team-runs/{run_id}/cancel` marks the existing Team records and pending child tasks cancelled, signals active child Agent Runs through their existing cancellation fields, and expires pending approvals. Team execution checks the existing execution index between DAG levels and retains partial results and Worktree history.

## API and desktop surface

- `POST /api/teams/{team_id}/plan`
- `POST /api/teams/{team_id}/runs` (`run_id`, `planned_tasks` additions)
- `POST /api/team-runs/{run_id}/cancel`
- `GET /api/team-runs/{run_id}/board` (Worktree, Files Scope, usage, Supervisor Run fields)
- `DELETE /api/projects/{project_id}/worktrees/{worktree_id}` (only unused `ready` bindings)
- Tauri: `project_git_branch_list`, `project_git_worktree_list`, `project_git_worktree_create`, `project_git_worktree_remove`

## Verification

- `desktop`: `npm run typecheck` passed; `npm run build` passed; Vitest **402 passed**.
- Python runtime unit tests: **10 passed**.
- Team API integration tests against an isolated PID-suffixed PostgreSQL test database: **3 passed**, including exact plan reuse/idempotency, Supervisor Run Tree linkage, board usage fields, and active-child/pending-task cancellation.
- Tauri: `cargo check` passed; targeted Worktree create/list/remove test passed, including creation from a selected base branch.
- `git diff --check` and Python compile checks passed.

## Acceptance still pending

The open local Pegasus Desktop page was at its sign-in screen. No credentials were entered or read. Consequently, this change has **not** been exercised against the user's authenticated Desktop session, a connected registered device, the live IPX repository, or a real model-backed multi-Agent code run. No dark/light GUI screenshots or live execution record are claimed. Those checks require the user to sign in and have the target device online; the Desktop flow then needs the requested real Worktree, SSE reconnect, cancellation, and failure walkthrough.

The build reports the repository's existing large JavaScript chunk warning. No Shell access, automatic merge, or Change Review state changes were added.
