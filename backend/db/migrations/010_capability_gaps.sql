-- 010: What the platform could not do (M1, "I can't do this" log).
-- When the Orchestrator finds a part of a request the platform cannot do (a
-- missing feature, data that is not in the approved views, or something not
-- allowed), it is stored here. The most frequent gaps become the product backlog.

CREATE TABLE app.capability_gaps (
    id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    run_id     uuid NOT NULL REFERENCES app.runs (id) ON DELETE CASCADE,
    node_id    text NOT NULL,
    kind       text NOT NULL CHECK (kind IN ('capability', 'data', 'not_allowed')),
    request    text NOT NULL,
    reason     text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ix_capability_gaps_created_at ON app.capability_gaps (created_at DESC);
CREATE INDEX ix_capability_gaps_run_id ON app.capability_gaps (run_id);

COMMENT ON TABLE app.capability_gaps IS 'Parts of requests the platform could not do, one row per gap.';
COMMENT ON COLUMN app.capability_gaps.kind IS 'capability: missing feature; data: not in the approved views; not_allowed: writes or personal data.';

-- The backend writes and reads it; it has no UPDATE or DELETE, like the rest of the run history.
GRANT SELECT, INSERT ON app.capability_gaps TO app_writer;
