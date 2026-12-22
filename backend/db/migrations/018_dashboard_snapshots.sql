-- 018: Snapshots of the daily dashboards (M1). One row per dashboard and day: the
-- numbers code computed from the approved queries of the dataset template. The page
-- reads the snapshot instead of running the queries at every visit, and earlier days
-- can be opened again. Like a materialized view that keeps every day.
--
-- The key makes the daily job idempotent: computing a day again replaces its row.
-- version tells which queries made the numbers; when the template changes, the day is
-- computed again. complete = false (a branch had no sales yet) is tried again later.

CREATE TABLE app.dashboard_snapshots (
    dashboard   text NOT NULL CHECK (char_length(dashboard) BETWEEN 1 AND 60),
    day         date NOT NULL,
    dataset     text NOT NULL,
    version     text NOT NULL,
    content     jsonb NOT NULL CHECK (jsonb_typeof(content) = 'object'),
    complete    boolean NOT NULL,
    created_at  timestamptz NOT NULL DEFAULT now(),
    updated_at  timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (dashboard, day)
);

COMMENT ON TABLE app.dashboard_snapshots IS 'The computed numbers of a daily dashboard, one row per dashboard and day.';
COMMENT ON COLUMN app.dashboard_snapshots.dashboard IS 'Id of the dashboard in its dataset template.';
COMMENT ON COLUMN app.dashboard_snapshots.day IS 'The day shown (local time of the business), not the day it was computed.';
COMMENT ON COLUMN app.dashboard_snapshots.version IS 'Fingerprint of the queries and layout that made the numbers.';
COMMENT ON COLUMN app.dashboard_snapshots.content IS 'DashboardNumbers (app/dashboards/models.py).';
COMMENT ON COLUMN app.dashboard_snapshots.complete IS 'False: some data was missing, so the day is computed again later.';

GRANT SELECT, INSERT, UPDATE ON app.dashboard_snapshots TO app_writer;
