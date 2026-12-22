-- 020: Dashboards that people build from their analyses (M1, dashboard step 1).
--
-- A dashboard is a named list of cards. A card is one result of an analysis: a chart or a
-- key number of a finished run, copied when it was added. The page therefore opens without
-- a query, and later changes on a dashboard never change the analysis.
--
--     app.dashboards 1 --- n app.dashboard_cards n --- 1 app.runs (n --- 1 app.analyses)
--
-- The data source belongs to the card, not to the dashboard: results from PostgreSQL, an
-- uploaded file or a later source stand side by side.
--
-- The fixed daily dashboard of migration 018 is gone from the app. Its table
-- app.dashboard_snapshots stays, unused, and so do analyses.dashboard and dashboard_day:
-- analyses that were started from it still say so.

CREATE TABLE app.dashboards (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    title       text NOT NULL CHECK (char_length(title) BETWEEN 1 AND 120),
    created_at  timestamptz NOT NULL DEFAULT now(),
    updated_at  timestamptz NOT NULL DEFAULT now(),
    hidden_at   timestamptz
);

COMMENT ON TABLE app.dashboards IS 'Dashboards people build from the results of their analyses.';
COMMENT ON COLUMN app.dashboards.updated_at IS 'When it was renamed or a card was added or removed.';
COMMENT ON COLUMN app.dashboards.hidden_at IS 'Deleted by a person: hidden, not erased, like an analysis.';

CREATE TABLE app.dashboard_cards (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    dashboard_id  uuid NOT NULL REFERENCES app.dashboards (id) ON DELETE CASCADE,
    analysis_id   uuid NOT NULL REFERENCES app.analyses (id) ON DELETE CASCADE,
    run_id        uuid NOT NULL REFERENCES app.runs (id) ON DELETE CASCADE,
    dataset       text NOT NULL,
    kind          text NOT NULL CHECK (kind IN ('chart', 'number')),
    content       jsonb NOT NULL CHECK (jsonb_typeof(content) = 'object'),
    data_at       timestamptz NOT NULL,
    position      integer NOT NULL CHECK (position >= 1),
    created_at    timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT uq_dashboard_cards_position UNIQUE (dashboard_id, position)
);

COMMENT ON TABLE app.dashboard_cards IS 'The cards of a dashboard: results of analyses, copied when they were added.';
COMMENT ON COLUMN app.dashboard_cards.dataset IS 'The data source of this card (the dataset of its run).';
COMMENT ON COLUMN app.dashboard_cards.content IS
    'CardContent (app/dashboards/models.py): the chart or the number, with the SQL that ran and its rows.';
COMMENT ON COLUMN app.dashboard_cards.data_at IS 'When the numbers were calculated.';
COMMENT ON COLUMN app.dashboard_cards.position IS 'The order in which the cards were added; code decides the places on the page.';

GRANT SELECT, INSERT, UPDATE ON app.dashboards TO app_writer;
GRANT SELECT, INSERT, DELETE ON app.dashboard_cards TO app_writer;
