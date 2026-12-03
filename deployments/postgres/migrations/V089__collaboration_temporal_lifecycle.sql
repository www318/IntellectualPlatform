-- Associate collaboration aggregates with their durable Temporal execution.
-- The database queue remains the default and leaves these fields NULL.
ALTER TABLE collaboration_runs
    ADD COLUMN IF NOT EXISTS temporal_workflow_id VARCHAR(200),
    ADD COLUMN IF NOT EXISTS temporal_status VARCHAR(16),
    ADD COLUMN IF NOT EXISTS temporal_started_at TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS temporal_closed_at TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS temporal_error TEXT;

ALTER TABLE collaboration_runs
    DROP CONSTRAINT IF EXISTS collaboration_runs_temporal_status_check;
ALTER TABLE collaboration_runs
    ADD CONSTRAINT collaboration_runs_temporal_status_check
    CHECK (temporal_status IS NULL OR temporal_status IN
        ('STARTING', 'START_UNKNOWN', 'RUNNING', 'COMPLETED', 'FAILED', 'CANCELLED', 'START_FAILED'));

CREATE UNIQUE INDEX IF NOT EXISTS collaboration_runs_temporal_workflow_id
    ON collaboration_runs(temporal_workflow_id)
    WHERE temporal_workflow_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS collaboration_runs_temporal_status
    ON collaboration_runs(tenant_id, temporal_status, updated_at DESC)
    WHERE temporal_workflow_id IS NOT NULL;
