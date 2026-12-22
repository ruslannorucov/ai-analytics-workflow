-- 022: The chat of a dashboard that people built (M1, dashboard step 3).
--
-- Every dashboard has one chat. It is stored like the chat of an analysis: a row of
-- app.analyses with kind 'dashboard' and no runs, whose messages are in
-- app.analysis_messages. for_dashboard_id says which dashboard it is about.
--
-- It has no data source of its own, because the cards of a dashboard can come from
-- several: an offered analysis names the one it needs.
--
-- The chats of the fixed daily dashboard (migration 019: dashboard, dashboard_day) stay
-- stored; the app does not show them any more.

ALTER TABLE app.analyses
    DROP CONSTRAINT analyses_dashboard_kind_check,
    ALTER COLUMN dataset DROP NOT NULL,
    ADD CONSTRAINT analyses_dataset_kind_check CHECK (dataset IS NOT NULL OR kind = 'dashboard');

CREATE UNIQUE INDEX uq_analyses_chat_of_dashboard ON app.analyses (for_dashboard_id) WHERE kind = 'dashboard';

-- The analyses that were started for a dashboard: its chat knows their results too.
CREATE INDEX ix_analyses_for_dashboard ON app.analyses (for_dashboard_id) WHERE for_dashboard_id IS NOT NULL;

COMMENT ON COLUMN app.analyses.kind IS
    'analysis: a question answered with a report; dashboard: the chat of a dashboard (no runs).';
COMMENT ON COLUMN app.analyses.dataset IS
    'The data source it analyses. NULL only for the chat of a dashboard, whose cards name their own.';
COMMENT ON COLUMN app.analyses.for_dashboard_id IS
    'kind analysis: the dashboard it was started for ("Add chart" or its chat): its results are offered to it. '
    'kind dashboard: the dashboard this chat is about.';
