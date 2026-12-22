-- 019: The chat of a daily dashboard, and the analyses it starts (M1, dashboard part 2).
--
-- A dashboard day has one chat, stored like the chat of an analysis: a row of
-- app.analyses with kind 'dashboard' and no runs, whose messages are in
-- app.analysis_messages. The chat answers from the numbers of that day. A question that
-- needs other numbers becomes, after a person says yes, an analysis of its own
-- (kind 'analysis'), which remembers the dashboard and the day it came from.

ALTER TABLE app.analyses
    ADD COLUMN dashboard     text CHECK (char_length(dashboard) BETWEEN 1 AND 60),
    ADD COLUMN dashboard_day date,
    ADD CONSTRAINT analyses_dashboard_day_check CHECK ((dashboard IS NULL) = (dashboard_day IS NULL)),
    ADD CONSTRAINT analyses_dashboard_kind_check CHECK (kind <> 'dashboard' OR dashboard IS NOT NULL);

CREATE UNIQUE INDEX uq_analyses_dashboard_chat ON app.analyses (dashboard, dashboard_day) WHERE kind = 'dashboard';

COMMENT ON COLUMN app.analyses.kind IS
    'analysis: a question answered with a report; dashboard: the chat of one day of a daily dashboard (no runs).';
COMMENT ON COLUMN app.analyses.dashboard IS
    'kind dashboard: the dashboard this chat is about; kind analysis: the dashboard whose chat started it, or NULL.';
COMMENT ON COLUMN app.analyses.dashboard_day IS 'The day of the dashboard that was open.';
