# IPX Collaboration Temporal — Stage 2

## Scope

Stage 2 records the durable association between a collaboration run and its
Temporal Workflow, and exposes Temporal lifecycle state through the existing
collaboration API. The database execution engine remains the default and is not
changed by this stage.

## Persistence

Migration `V089__collaboration_temporal_lifecycle.sql` adds these nullable
columns to `collaboration_runs`:

- `temporal_workflow_id`: deterministic ID, `collaboration-{run_id}`.
- `temporal_status`: `STARTING`, `START_UNKNOWN`, `RUNNING`, `COMPLETED`,
  `FAILED`, `CANCELLED`, or `START_FAILED`.
- `temporal_started_at`, `temporal_closed_at`, and `temporal_error`.

The API writes the initial aggregate and `STARTING` association before calling
Temporal. A successful start advances to `RUNNING`. Snapshot Activities keep the
aggregate projection current and mark normal terminal outcomes. A workflow
exception records `FAILED`. If the Temporal start RPC returns an error, the
state is `START_UNKNOWN`: the server may have accepted the request before the
connection failed, so operators must inspect Temporal before retrying.

## API and isolation

The collaboration list and detail responses expose Workflow ID, lifecycle
status, and timestamps. The Temporal detail and command routes verify that the
Workflow snapshot belongs to the authenticated tenant; unknown and cross-tenant
run IDs return 404. If a start failed before a Workflow exists, detail can still
return the persisted aggregate and lifecycle error.

## Deployment

Apply V089 to PostgreSQL before deploying this API/Worker version. The same
migration is mirrored under the Java Flyway resource directory. Database mode
continues to use `collaboration-dispatch`; Temporal mode remains opt-in with
`IPX_COLLABORATION_ENGINE=temporal` and the `workflow` profile.

## Validation status

Python syntax compilation, targeted `git diff --check`, and migration-copy
comparison were run during implementation. PostgreSQL migration execution,
Temporal workflow lifecycle integration, API-level tests, and container
recreation have not yet been run for Stage 2 and remain deployment acceptance
items.
