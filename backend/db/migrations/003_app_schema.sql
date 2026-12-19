-- 003: Workflow execution history.
-- The "app" schema belongs to the platform itself, not to the analysed company.
-- It is written by the backend through the app_writer role and is never visible
-- to the analytics_reader role that AI agents use.

CREATE SCHEMA IF NOT EXISTS app;
REVOKE ALL ON SCHEMA app FROM PUBLIC;
COMMENT ON SCHEMA app IS 'Platform data: workflow runs, their steps and their live events.';

-- One row per analytical question submitted by a user.
CREATE TABLE app.runs (
    id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    question          text        NOT NULL,
    model             text        NOT NULL,
    status            text        NOT NULL DEFAULT 'pending'
                      CHECK (status IN ('pending', 'running', 'awaiting_approval', 'needs_review',
                                        'completed', 'failed', 'rejected', 'cancelled')),
    created_at        timestamptz NOT NULL DEFAULT now(),
    started_at        timestamptz,
    finished_at       timestamptz,
    duration_ms       integer CHECK (duration_ms >= 0),
    prompt_tokens     integer NOT NULL DEFAULT 0 CHECK (prompt_tokens >= 0),
    completion_tokens integer NOT NULL DEFAULT 0 CHECK (completion_tokens >= 0),
    total_tokens      integer NOT NULL DEFAULT 0 CHECK (total_tokens >= 0),
    cost_estimate_usd numeric(12,6),
    final_result      jsonb,
    error             text
);
CREATE INDEX ix_runs_created_at ON app.runs (created_at DESC);

COMMENT ON TABLE app.runs IS 'One row per workflow run (one analytical question).';
COMMENT ON COLUMN app.runs.model IS 'LLM model used for the run, recorded for reproducibility and cost.';
COMMENT ON COLUMN app.runs.final_result IS 'Final InsightReport as JSON.';

-- One row per execution of a workflow node. A node can run more than once in a
-- run (for example the SQL agent after a rejected query), hence "attempt".
CREATE TABLE app.run_steps (
    id                bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    run_id            uuid    NOT NULL REFERENCES app.runs (id) ON DELETE CASCADE,
    node_id           text    NOT NULL,
    attempt           integer NOT NULL DEFAULT 1 CHECK (attempt >= 1),
    status            text    NOT NULL DEFAULT 'pending'
                      CHECK (status IN ('pending', 'running', 'awaiting_approval', 'needs_review',
                                        'completed', 'failed', 'rejected', 'skipped')),
    started_at        timestamptz,
    finished_at       timestamptz,
    duration_ms       integer CHECK (duration_ms >= 0),
    prompt_tokens     integer NOT NULL DEFAULT 0 CHECK (prompt_tokens >= 0),
    completion_tokens integer NOT NULL DEFAULT 0 CHECK (completion_tokens >= 0),
    input             jsonb,
    output            jsonb,
    error             text,
    UNIQUE (run_id, node_id, attempt)
);

COMMENT ON TABLE app.run_steps IS 'One row per node execution within a run, with its input and output.';
COMMENT ON COLUMN app.run_steps.node_id IS 'Workflow node identifier, e.g. orchestrator, sql_analysis, insight.';

-- Every event that was streamed to the browser, in order. Lets the UI replay a
-- past run exactly as it happened.
CREATE TABLE app.run_events (
    id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    run_id     uuid        NOT NULL REFERENCES app.runs (id) ON DELETE CASCADE,
    seq        integer     NOT NULL CHECK (seq >= 1),
    event_type text        NOT NULL,
    node_id    text,
    payload    jsonb       NOT NULL DEFAULT '{}'::jsonb,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (run_id, seq)
);

COMMENT ON TABLE app.run_events IS 'Ordered stream of live events of a run (run_started, node_started, ...), used for replay.';
COMMENT ON COLUMN app.run_events.seq IS 'Position of the event within the run, starting at 1.';
