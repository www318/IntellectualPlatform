# E2E-04c — Agent Worktree Binding and Files Scope

Status: implemented in V136. This milestone adds an execution boundary around
local project files; it does not change Team DAG or Change Review state machines.

## Data and API contract

- `tasks.files_scope` stores the server-owned JSON policy:
  `allowed_paths`, `denied_paths`, `read_permissions`, `write_permissions`, and
  `delete_permissions`.
- `agent_worktrees` binds a tenant, Project, Repository, Task, Workspace,
  registered Device, branch, absolute device-local path, and base commit. The
  absolute path is omitted from API responses and audit events.
- `agent_runs` and `execution_runs` reference the Worktree; Team child task rows
  reference their assigned Worktree. A Worktree is claimed with a conditional
  `ready → reserved → running` update and can be assigned to one Run only.
- `GET /api/projects/{project_id}/worktrees` lists bindings; `POST` creates one
  from an existing registered Git Worktree. The request includes `workspace_id`,
  `task_id`, `device_id`, `path`, `branch`, and `base_commit`. Paths stay on the
  device and are never returned by the list/create response.
- `GET /api/agent/runs/{run_id}/files-scope-audit` exposes that Run's relative
  path decisions to its owner or a tenant admin.
- Team Run requests may include up to twelve distinct `worktree_ids`, one per
  planned child task. A mismatch between planned task count and Worktree count
  is rejected before Team state is written.

## Enforcement and lifecycle

The API checks tenant, project, repository, task, workspace, active device, and
Worktree status before Run creation. The authenticated device runtime then
checks that the server-issued device id matches its own identity; canonicalizes
the bound path; confirms Git's top-level directory, common Git directory,
branch, base commit, and remote identity; and runs file operations with the
Worktree as the filesystem root.

Read, list, search, write, and patch operations pass the same relative-path
scope check on the server and device. Exact paths, recursive directory grants,
`*`, `**`, and `?` are supported. Denials win. Absolute paths, drive-prefixed
paths, NUL, and `..` are rejected. The device's existing canonical-path check
blocks symlink escapes; such denials are returned with an auditable
`files_scope_denied` marker. List/search results are filtered to authorized
children. Scoped Runs cannot use Shell, browser/computer-use, unknown device
tools, or MCP tools because their complete file effects cannot be proven.

Delegated children claim a different ready Worktree for the same Task, Project,
and Device. Their effective scope is the conjunction of parent and Task scope.
If no sibling Worktree is available, file-affecting tools remain denied; the
child never falls back to the parent's directory. Worktree cancellation moves
it to `cleanup_pending`; V136 does not delete local files or perform a Git
cleanup on a device that may be offline. Cleanup is an explicit device-side
operation and the row is retained for audit/history.

Every server-side scope decision records Run, Task, Worktree, Device, operation,
normalized relative path, decision, reason, and timestamp in
`file_scope_audit`. Device-side path/symlink rejections are also recorded by the
API from the structured error marker. Device absolute paths are not written to
the audit log.

## Threat model and boundaries

Protected assets: files outside a Task grant, another Task's Worktree, another
Project/tenant's data, and device-local absolute paths.

The boundary assumes the device runtime and the OS account are not compromised.
An authenticated device may still have broader OS access outside IPX; scoped
Runs do not dispatch Shell or tools with uninspectable file effects. Git branch
and HEAD drift fail closed. Remote Git identities are normalized by host/path;
a repository with no remote uses `local:<FNV-1a-64(canonical git root)>`, which
is deliberately device-local and is not evidence that two machines share a
repository. The checksum is an identifier, not an authentication mechanism.
Device authentication and the gateway's registered connection remain the
identity boundary.

The first release has no automatic Merge, no implicit cross-device Worktree
selection, and no automatic physical Worktree deletion. A Task with code/file
access must have a `files_scope` and a separately bound Worktree for each
concurrent Agent. Runs without one can still use non-file capabilities, but
local file operations fail closed.

## Migration and rollback

V136 is mirrored byte-for-byte in the Python and Java Flyway locations. Do not
delete Flyway history to simulate rollback. Use a reviewed forward corrective
migration, or restore the database from a verified backup. The migration adds
columns/tables, tenant RLS, constraints, indexes, and a trigger that mirrors
terminal Run status into the Worktree lifecycle without changing Run status.

## Verification

Covered by Python policy tests, schema/migration parity checks, Project and
Workspace API tests, Rust file-scope tests, and device-runtime scoped-write/Shell
denial tests. GUI creation/binding for Agent Worktrees is not part of this API
milestone; existing Tauri Git Worktree create/list/remove commands remain the
device-side filesystem controls.
