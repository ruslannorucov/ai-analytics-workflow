-- 011: Analyses (M1). An analysis is what the user asks for: a brief, a dataset
-- and, later, its chat. Its runs are the calculations made for it: the first one
-- from the brief, then one for every chat question that needs new numbers.
--
--     app.analyses 1 --- n app.runs      (seq 1, 2, ... within the analysis)
--
-- Every run recorded before this migration becomes an analysis of its own, with
-- the same id, so links to old runs keep working.

CREATE TABLE app.analyses (
    id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    title      text NOT NULL CHECK (length(title) BETWEEN 1 AND 200),
    brief      text NOT NULL CHECK (length(brief) >= 3),
    dataset    text NOT NULL CHECK (dataset ~ '^[a-z][a-z0-9_]*$'),
    kind       text NOT NULL DEFAULT 'analysis' CHECK (kind IN ('analysis', 'dashboard')),
    created_at timestamptz NOT NULL DEFAULT now(),
    hidden_at  timestamptz
);
CREATE INDEX ix_analyses_created_at ON app.analyses (created_at DESC) WHERE hidden_at IS NULL;

COMMENT ON TABLE app.analyses IS 'What a user asked for: a brief about one dataset; its runs are the calculations made for it.';
COMMENT ON COLUMN app.analyses.brief IS 'The request as the user wrote it: a question, or several questions and the outputs wanted.';
COMMENT ON COLUMN app.analyses.kind IS 'analysis: a question answered with a report; dashboard: a dashboard kept up to date (later).';

ALTER TABLE app.runs
    ADD COLUMN analysis_id uuid REFERENCES app.analyses (id) ON DELETE CASCADE,
    ADD COLUMN seq         integer,
    ADD COLUMN trigger     text NOT NULL DEFAULT 'initial' CHECK (trigger IN ('initial', 'chat', 'refresh'));

INSERT INTO app.analyses (id, title, brief, dataset, created_at, hidden_at)
SELECT id, left(regexp_replace(question, '\s+', ' ', 'g'), 200), question, dataset, created_at, hidden_at
FROM app.runs;
UPDATE app.runs SET analysis_id = id, seq = 1;

ALTER TABLE app.runs
    ALTER COLUMN analysis_id SET NOT NULL,
    ALTER COLUMN seq SET NOT NULL,
    ADD CONSTRAINT uq_runs_analysis_seq UNIQUE (analysis_id, seq);

COMMENT ON COLUMN app.runs.analysis_id IS 'The analysis this run calculates for.';
COMMENT ON COLUMN app.runs.seq IS 'Order of the run within its analysis: 1 is the run started from the brief.';
COMMENT ON COLUMN app.runs.trigger IS 'initial: from the brief; chat: a chat question that needed new numbers; refresh: the same plan on newer data.';

-- Like the rest of the run history: written and read by the backend, never deleted
-- (removing an analysis from the history sets hidden_at).
GRANT SELECT, INSERT, UPDATE ON app.analyses TO app_writer;
