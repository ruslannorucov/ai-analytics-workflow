-- 004: Least-privilege access for the two application roles.
-- The roles themselves (and their passwords) are created by
-- scripts/setup_database.py from the connection URLs in the environment, so no
-- password ever appears in a migration file.

-- analytics_reader: used by AI agents through the Data Source Layer.
-- Layer 1, privileges: it can only SELECT the approved analytics views.
GRANT USAGE ON SCHEMA analytics TO analytics_reader;
GRANT SELECT ON ALL TABLES IN SCHEMA analytics TO analytics_reader;
ALTER DEFAULT PRIVILEGES IN SCHEMA analytics GRANT SELECT ON TABLES TO analytics_reader;

-- Layer 2, session defaults: read-only transactions, bounded query time, and
-- only the analytics schema on the search path. A session could change these
-- settings, which is why layer 1 (privileges) is what really protects the data.
ALTER ROLE analytics_reader SET default_transaction_read_only = on;
ALTER ROLE analytics_reader SET statement_timeout = '30s';
ALTER ROLE analytics_reader SET idle_in_transaction_session_timeout = '60s';
ALTER ROLE analytics_reader SET search_path = analytics;

-- app_writer: used by the backend to record workflow history.
-- It can read and write run history but cannot delete it or see any company data.
GRANT USAGE ON SCHEMA app TO app_writer;
GRANT SELECT, INSERT, UPDATE ON app.runs, app.run_steps, app.run_events TO app_writer;
ALTER ROLE app_writer SET statement_timeout = '30s';
ALTER ROLE app_writer SET search_path = app;
