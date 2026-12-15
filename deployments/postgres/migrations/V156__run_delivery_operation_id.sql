-- V156: idempotent operation key for delivery attempts.
--
-- A delivery attempt can be committed before the caller receives the response.
-- The caller retries with the same operation_id; the partial unique index and
-- record_run_delivery replay the original row when the immutable content
-- matches. Existing rows and callers that omit operation_id keep the older
-- unique (tenant_id, run_id, attempt_no) semantics.
ALTER TABLE run_delivery_attempts
    ADD COLUMN IF NOT EXISTS operation_id TEXT;

CREATE UNIQUE INDEX IF NOT EXISTS idx_run_delivery_attempts_operation
    ON run_delivery_attempts(tenant_id, run_id, operation_id)
    WHERE operation_id IS NOT NULL;
