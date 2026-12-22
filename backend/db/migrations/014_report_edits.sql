-- 014: Edits of a run's report (M1 PR 7b). The agents' results in app.run_steps never
-- change: the charts a person sets (in the edit panel, later also in the chat) are
-- stored here, one row per save. The report and its exports show the newest version;
-- Undo removes the newest one, "Reset to original" removes them all.

CREATE TABLE app.report_edits (
    run_id      uuid NOT NULL REFERENCES app.runs (id) ON DELETE CASCADE,
    version     integer NOT NULL CHECK (version >= 1),
    charts      jsonb NOT NULL CHECK (jsonb_typeof(charts) = 'array'),
    source      text NOT NULL CHECK (source IN ('panel', 'chat')),
    created_at  timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (run_id, version)
);

COMMENT ON TABLE app.report_edits IS 'Versions of the charts of a run''s report, as people edited them; never the data.';
COMMENT ON COLUMN app.report_edits.charts IS 'The chart specs (query, type, x, y, title, caption), checked by code.';
COMMENT ON COLUMN app.report_edits.source IS 'Where the edit was made: the edit panel or the chat.';

GRANT SELECT, INSERT, DELETE ON app.report_edits TO app_writer;
