-- 027: The access rules of the two application roles, without any data source.
-- Until now they came with the first data sources (migration 004, now part of a module). A
-- package without that module needs them too; where 004 was applied, this changes nothing.
-- The roles themselves (and their passwords) are created by scripts/setup_database.py.

-- analytics_reader: every session starts read-only and with bounded query time.
-- It gets no privileges here: each data source grants SELECT on its own approved views.
ALTER ROLE analytics_reader SET default_transaction_read_only = on;
ALTER ROLE analytics_reader SET statement_timeout = '30s';
ALTER ROLE analytics_reader SET idle_in_transaction_session_timeout = '60s';

-- app_writer: records the workflow history. It cannot delete it or see any company data.
GRANT USAGE ON SCHEMA app TO app_writer;
GRANT SELECT, INSERT, UPDATE ON app.runs, app.run_steps, app.run_events TO app_writer;
ALTER ROLE app_writer SET statement_timeout = '30s';
ALTER ROLE app_writer SET search_path = app;

-- Every run names its data source; the default was for the runs from before migration 009.
ALTER TABLE app.runs ALTER COLUMN dataset DROP DEFAULT;
COMMENT ON COLUMN app.runs.dataset IS 'The data source the run analysed: the id of a dataset template or of an uploaded file.';
