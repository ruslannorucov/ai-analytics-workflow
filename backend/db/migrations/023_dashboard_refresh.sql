-- 023: The daily refresh of dashboards, with a short insight per card (M1, dashboard step 4).
--
-- A card has three layers, each written by one side only:
--     content   the result as it was added                          (never changes, 020)
--     edit      what a person set, now also the period choice       (021)
--     result    the same SQL run again later, with moved dates      (new, written by the refresh)
-- So a refresh cannot lose an edit, and the dates are always moved from the original SQL.
--
-- insight is the one sentence the LLM wrote about the newest numbers of the card.

ALTER TABLE app.dashboard_cards
    ADD COLUMN result  jsonb CHECK (jsonb_typeof(result) = 'object'),
    ADD COLUMN insight jsonb CHECK (jsonb_typeof(insight) = 'object');

COMMENT ON COLUMN app.dashboard_cards.result IS
    'CardResult (app/dashboards/models.py): the newest refresh of the numbers, or why it failed. NULL: never refreshed.';
COMMENT ON COLUMN app.dashboard_cards.insight IS
    'CardInsight (app/dashboards/models.py): the sentence about the newest numbers. NULL: none written yet.';

GRANT UPDATE (result, insight) ON app.dashboard_cards TO app_writer;

ALTER TABLE app.dashboards
    ADD COLUMN refresh_started_at timestamptz,
    ADD COLUMN insights_at        timestamptz;

COMMENT ON COLUMN app.dashboards.refresh_started_at IS
    'A refresh is running since then, so that two pages do not run the same queries. NULL: none is running.';
COMMENT ON COLUMN app.dashboards.insights_at IS
    'When its insights were last asked for: one LLM call per dashboard and day.';

-- The tokens of these LLM calls count towards the daily limit, like those of runs and chats.
CREATE TABLE app.dashboard_insight_calls (
    id                 bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    dashboard_id       uuid NOT NULL REFERENCES app.dashboards (id) ON DELETE CASCADE,
    model              text NOT NULL,
    prompt_tokens      integer NOT NULL CHECK (prompt_tokens >= 0),
    completion_tokens  integer NOT NULL CHECK (completion_tokens >= 0),
    total_tokens       integer GENERATED ALWAYS AS (prompt_tokens + completion_tokens) STORED,
    created_at         timestamptz NOT NULL DEFAULT now()
);

COMMENT ON TABLE app.dashboard_insight_calls IS 'The LLM calls that wrote the insights of a dashboard, with their tokens.';

CREATE INDEX ix_dashboard_insight_calls_created ON app.dashboard_insight_calls (created_at);

GRANT SELECT, INSERT ON app.dashboard_insight_calls TO app_writer;
