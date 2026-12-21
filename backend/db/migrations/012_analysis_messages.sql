-- 012: The analysis chat (M1). Every analysis has one chat with its analyst (the
-- Analyst Chat Agent). A message is a question of the user or an answer of the
-- agent; an answer that needs new numbers starts a calculation: a new run of
-- the same analysis (runs.trigger = 'chat'), linked here by run_id.
--
--     app.analyses 1 --- n app.analysis_messages   (seq 1, 2, ... within the analysis)
--                  1 --- n app.runs                (a calculation message -> its run)

CREATE TABLE app.analysis_messages (
    id                bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    analysis_id       uuid NOT NULL REFERENCES app.analyses (id) ON DELETE CASCADE,
    seq               integer NOT NULL,
    role              text NOT NULL CHECK (role IN ('user', 'assistant')),
    kind              text NOT NULL CHECK (kind IN (
                          'question', 'answer', 'clarification', 'calculation', 'new_analysis', 'error')),
    content           text NOT NULL CHECK (length(content) >= 1),
    run_id            uuid REFERENCES app.runs (id) ON DELETE SET NULL,
    details           jsonb,
    model             text,
    prompt_tokens     integer NOT NULL DEFAULT 0 CHECK (prompt_tokens >= 0),
    completion_tokens integer NOT NULL DEFAULT 0 CHECK (completion_tokens >= 0),
    total_tokens      integer GENERATED ALWAYS AS (prompt_tokens + completion_tokens) STORED,
    created_at        timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT uq_analysis_messages_seq UNIQUE (analysis_id, seq)
);
CREATE INDEX ix_analysis_messages_created_at ON app.analysis_messages (created_at);

COMMENT ON TABLE app.analysis_messages IS 'The chat of an analysis: questions of the user and answers of the Analyst Chat Agent.';
COMMENT ON COLUMN app.analysis_messages.kind IS
    'question (user); answer, clarification, calculation (started a run), new_analysis (suggests one), error (assistant).';
COMMENT ON COLUMN app.analysis_messages.details IS
    'Assistant only: cited metrics, the number check of the answer, the task of a calculation or the suggested brief.';

-- The backend writes and reads it; no UPDATE or DELETE, like the rest of the history.
GRANT SELECT, INSERT ON app.analysis_messages TO app_writer;
