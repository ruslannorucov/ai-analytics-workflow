-- 032: Teams. Every team has its own analyses, dashboards and uploaded files, and its own list of data sources.
--
--     app.teams 1 --- n app.users, app.analyses, app.dashboards, app.uploads
--
-- Whose rows a transaction sees is decided here, by row-level security, and not by the WHERE of every query: a query
-- that forgets the team shows nothing of another one. The application says for whom it works at the start of a
-- transaction (app/teams/scope.py):
--
--     set_config('app.team_id', '<id>', true)   the rows of this team; new rows belong to it
--     not set                                   the first team: an installation without teams needs nothing
--     set_config('app.team_id', '*', true)      every team, for the work of the platform itself; adds no rows
--
-- This protects against mistakes of the application, not against somebody who has its password.
-- The owner of the tables (setup, backups) is not limited.

CREATE TABLE app.teams (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    name        text NOT NULL CHECK (char_length(name) BETWEEN 1 AND 80),
    datasets    text[],
    created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX uq_teams_name ON app.teams (lower(name));

COMMENT ON TABLE app.teams IS 'Groups of people who share their work. Everybody is in one team.';
COMMENT ON COLUMN app.teams.datasets IS 'Ids of the data sources this team may use. NULL: all of them, later ones too.';

-- Everything that exists belongs to the first team.
INSERT INTO app.teams (id, name) VALUES ('00000000-0000-0000-0000-000000000001', 'General');

GRANT SELECT, INSERT, UPDATE ON app.teams TO app_writer;

CREATE FUNCTION app.current_team() RETURNS uuid LANGUAGE sql STABLE
    RETURN CASE coalesce(current_setting('app.team_id', true), '')
        WHEN '' THEN '00000000-0000-0000-0000-000000000001'::uuid
        WHEN '*' THEN NULL
        ELSE current_setting('app.team_id', true)::uuid
    END;
COMMENT ON FUNCTION app.current_team() IS 'The team this transaction works for. NULL: for every team.';

CREATE FUNCTION app.for_every_team() RETURNS boolean LANGUAGE sql STABLE
    RETURN coalesce(current_setting('app.team_id', true), '') = '*';

ALTER TABLE app.users ADD COLUMN team_id uuid NOT NULL DEFAULT '00000000-0000-0000-0000-000000000001'
    REFERENCES app.teams (id);
CREATE INDEX ix_users_team_id ON app.users (team_id);

-- A constant default fills the existing rows without rewriting the tables; new rows take the team of the transaction.
ALTER TABLE app.analyses ADD COLUMN team_id uuid NOT NULL DEFAULT '00000000-0000-0000-0000-000000000001'
    REFERENCES app.teams (id);
ALTER TABLE app.dashboards ADD COLUMN team_id uuid NOT NULL DEFAULT '00000000-0000-0000-0000-000000000001'
    REFERENCES app.teams (id);
ALTER TABLE app.uploads ADD COLUMN team_id uuid NOT NULL DEFAULT '00000000-0000-0000-0000-000000000001'
    REFERENCES app.teams (id);
ALTER TABLE app.analyses ALTER COLUMN team_id SET DEFAULT app.current_team();
ALTER TABLE app.dashboards ALTER COLUMN team_id SET DEFAULT app.current_team();
ALTER TABLE app.uploads ALTER COLUMN team_id SET DEFAULT app.current_team();
CREATE INDEX ix_analyses_team_id ON app.analyses (team_id, created_at DESC);
CREATE INDEX ix_dashboards_team_id ON app.dashboards (team_id);
CREATE INDEX ix_uploads_team_id ON app.uploads (team_id);

-- (SELECT ...): asked once per query, not for every row.
ALTER TABLE app.analyses ENABLE ROW LEVEL SECURITY;
CREATE POLICY team ON app.analyses TO app_writer
    USING ((SELECT app.for_every_team()) OR team_id = (SELECT app.current_team()));
ALTER TABLE app.dashboards ENABLE ROW LEVEL SECURITY;
CREATE POLICY team ON app.dashboards TO app_writer
    USING ((SELECT app.for_every_team()) OR team_id = (SELECT app.current_team()));
ALTER TABLE app.uploads ENABLE ROW LEVEL SECURITY;
CREATE POLICY team ON app.uploads TO app_writer
    USING ((SELECT app.for_every_team()) OR team_id = (SELECT app.current_team()));

-- The rest belongs to an analysis, a run or a dashboard, and is seen when that is seen (its policy applies here too).
ALTER TABLE app.runs ENABLE ROW LEVEL SECURITY;
CREATE POLICY team ON app.runs TO app_writer USING ((SELECT app.for_every_team())
    OR EXISTS (SELECT 1 FROM app.analyses a WHERE a.id = analysis_id));
ALTER TABLE app.analysis_messages ENABLE ROW LEVEL SECURITY;
CREATE POLICY team ON app.analysis_messages TO app_writer USING ((SELECT app.for_every_team())
    OR EXISTS (SELECT 1 FROM app.analyses a WHERE a.id = analysis_id));
ALTER TABLE app.final_reports ENABLE ROW LEVEL SECURITY;
CREATE POLICY team ON app.final_reports TO app_writer USING ((SELECT app.for_every_team())
    OR EXISTS (SELECT 1 FROM app.analyses a WHERE a.id = analysis_id));

ALTER TABLE app.run_steps ENABLE ROW LEVEL SECURITY;
CREATE POLICY team ON app.run_steps TO app_writer USING ((SELECT app.for_every_team())
    OR EXISTS (SELECT 1 FROM app.runs r WHERE r.id = run_id));
ALTER TABLE app.run_events ENABLE ROW LEVEL SECURITY;
CREATE POLICY team ON app.run_events TO app_writer USING ((SELECT app.for_every_team())
    OR EXISTS (SELECT 1 FROM app.runs r WHERE r.id = run_id));
ALTER TABLE app.capability_gaps ENABLE ROW LEVEL SECURITY;
CREATE POLICY team ON app.capability_gaps TO app_writer USING ((SELECT app.for_every_team())
    OR EXISTS (SELECT 1 FROM app.runs r WHERE r.id = run_id));
ALTER TABLE app.report_edits ENABLE ROW LEVEL SECURITY;
CREATE POLICY team ON app.report_edits TO app_writer USING ((SELECT app.for_every_team())
    OR EXISTS (SELECT 1 FROM app.runs r WHERE r.id = run_id));

-- A card joins a dashboard with a result: both have to be of the team.
ALTER TABLE app.dashboard_cards ENABLE ROW LEVEL SECURITY;
CREATE POLICY team ON app.dashboard_cards TO app_writer
    USING ((SELECT app.for_every_team()) OR EXISTS (SELECT 1 FROM app.dashboards d WHERE d.id = dashboard_id))
    WITH CHECK ((SELECT app.for_every_team())
        OR (EXISTS (SELECT 1 FROM app.dashboards d WHERE d.id = dashboard_id)
            AND EXISTS (SELECT 1 FROM app.runs r WHERE r.id = run_id AND r.analysis_id = dashboard_cards.analysis_id)));
ALTER TABLE app.dashboard_insight_calls ENABLE ROW LEVEL SECURITY;
CREATE POLICY team ON app.dashboard_insight_calls TO app_writer USING ((SELECT app.for_every_team())
    OR EXISTS (SELECT 1 FROM app.dashboards d WHERE d.id = dashboard_id));

-- Not limited: app.checkpoints* (only the workflow engine reads them, by the id of a run it was given), app.audit_log
-- and the tables of the people (for owners, who look after every team).
