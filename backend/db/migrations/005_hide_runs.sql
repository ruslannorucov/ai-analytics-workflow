-- 005: Hide a run from the history instead of deleting it.
-- app_writer still cannot DELETE run history (004): a hidden run keeps counting
-- toward the daily token budget and stays available for audit; it only
-- disappears from GET /runs and its detail and event endpoints.

ALTER TABLE app.runs ADD COLUMN hidden_at timestamptz;
COMMENT ON COLUMN app.runs.hidden_at IS 'When the user removed the run from the history; NULL = visible.';

CREATE INDEX ix_runs_visible_created_at ON app.runs (created_at DESC) WHERE hidden_at IS NULL;
