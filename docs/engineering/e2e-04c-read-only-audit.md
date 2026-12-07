# E2E-04c Phase 0 — Read-only audit

Baseline: local `main` at `53c9837` (E2E-04a), one commit ahead of `origin/main`.
This is an implementation audit, not a claim that E2E-04c enforcement is already present.

## Existing capabilities

| Area | Existing capability | Gap for E2E-04c |
| --- | --- | --- |
| Git Worktree | `desktop/src-tauri/src/workspace/git_local.rs` lists, creates and removes Git worktrees. It validates absolute paths, rejects `..`, requires a sibling outside the source repo, and refuses unsafe removal by default. | Tauri-local only. No tenant/project/repository/task/run binding, server authorization, or execution routing. |
| Project tasks | `tasks` models Project tasks and dependencies; `agent_team_tasks` models Team DAG steps and child run IDs. | Neither task type has a server-owned file scope or Worktree binding. |
| Agent runs | `agent_runs` stores parent/root run lineage, sandbox profile and project ID. | No device, Worktree, or file-scope binding. |
| Execution index | `execution_runs` indexes Project/Task and repository/workspace context. | No Worktree linkage. |
| Tool execution | `services/agent_runtime/execution.py::make_executor` is the common planned-tool dispatch point. Device tools route through `device_tools.call_device_tool` and the authenticated device gateway. | No file-scope authorization between plan and dispatch; arbitrary online devices can be selected when the call has no explicit device route. |
| Device identity | Device enrollment uses a tenant/device-bound HMAC token; revoked devices are rejected. The gateway dispatch can target an explicit device ID. | E2E-04a `ProjectsPage` currently writes a random browser `deviceId()` into `project_workspaces`; it is not the registered device identity and the bind API does not require an active device row. |
| Local file boundary | `desktop/runtime/src/workspace.rs::Workspace::resolve` rejects absolute paths and `..`, canonicalizes existing paths, and refuses symlink escapes from its configured root. File writes resolve the target parent before atomic write. | Boundary is the entire configured device workspace, not a per-Run scope. |
| Shell | `local_run_command` runs from the configured workspace. macOS Seatbelt restricts writes to the whole workspace and temporary paths. | It does not enforce subdirectory policy; Linux/Windows currently report no OS sandbox. Snapshotting changes records effects after execution and is not prevention. |
| File mutations | Agent device tools expose read/list/search/write/patch. | No dedicated delete/rename tools. Shell is the only general path to those operations and cannot be safely constrained by string inspection. |
| Scope/glob | No `files_scope`, `allowed_paths`, `denied_paths`, or glob matcher exists in the audited runtime. | Must be introduced as server-generated run context and enforced on the device. |

## Required design decisions

1. Do not infer a machine from the newest Workspace. A run that edits code must name an active registered device and a Worktree bound to that same device. No matching binding means no code-file dispatch.
2. Treat the client-supplied device ID and path as routing hints only. The API must validate tenant, Project, Repository, Task, active device, and stored Worktree binding; the device runtime must canonicalize and revalidate the selected worktree against the configured Git root immediately before execution.
3. Keep absolute paths device-local. They may be stored in the device-bound Worktree record for dispatch, but must not be copied into shared Task/Run summaries, general audit details, or cross-device repository identity.
4. Scope rules are produced from server-owned Task policy. A child scope is an intersection with its parent; it cannot widen paths or permissions.
5. Every device file operation is checked twice: a server-side lexical decision before dispatch and a device-side canonical-path decision before I/O. Unknown or malformed scope fails closed.
6. `local_run_command` is denied for scoped coding runs until an OS sandbox can enforce the requested file policy on that platform. Snapshot/diff detection remains audit evidence only.
7. The binding API accepts the path and branch reported after a local Git Worktree has been created; it validates the stored Project/Repository/Task/Workspace/Device links and path shape. The authenticated device runtime verifies the Git common-dir, branch, base commit, and repository identity before every invocation. Client-reported values alone are never proof that a path is a Worktree.

## E2E-04a issue to correct

`resolve_project_run_context` currently picks the most recently verified active Workspace across devices when none is supplied. This is unsafe as a run execution choice. Change it to return no Workspace unless the caller supplies an exact Workspace/device; if an explicit device is supplied, select only that device's Workspace. Existing project browsing remains unaffected.

## Phase 0 conclusion

The repository has reusable components for device authentication, Git Worktree operations,
run lineage, and safe relative file access. It has no existing Worktree binding or file-scope
enforcement, so E2E-04c must add a small policy and binding layer at those established seams;
it must not replace the Agent Team DAG or run state machines.
