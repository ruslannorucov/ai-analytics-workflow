-- 016: The final report of an analysis (M1 PR 7d). When an analysis has several
-- results (its first run and the calculations from the chat), the Report Agent writes
-- one report over all of them: the overall answer first, then one section per result,
-- then a shared appendix. Each "combine" adds a version; the newest is shown.
--
-- Only the Report Agent's own text is stored here (content). The sections are each
-- result's report as it is now (with chart edits), read from app.run_steps and
-- app.report_edits when the report is shown, so a chart edit shows in both places.
-- The tokens of the Report Agent are on the chat message that announced the report
-- (kind final_report), so the daily budget counts them like every chat answer.

CREATE TABLE app.final_reports (
    analysis_id uuid NOT NULL REFERENCES app.analyses (id) ON DELETE CASCADE,
    version     integer NOT NULL CHECK (version >= 1),
    run_ids     uuid[] NOT NULL CHECK (cardinality(run_ids) >= 1),
    content     jsonb NOT NULL CHECK (jsonb_typeof(content) = 'object'),
    source      text NOT NULL CHECK (source IN ('button', 'chat')),
    model       text NOT NULL,
    created_at  timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (analysis_id, version)
);

COMMENT ON TABLE app.final_reports IS 'Versions of the final report of an analysis: the Report Agent''s summary over its results.';
COMMENT ON COLUMN app.final_reports.run_ids IS 'The results it combines, in the order of the sections.';
COMMENT ON COLUMN app.final_reports.content IS 'The Report Agent''s text (headline, summary, takeaways, recommendations) and its number check.';
COMMENT ON COLUMN app.final_reports.source IS 'What asked for it: the Combine results button or the chat.';

GRANT SELECT, INSERT ON app.final_reports TO app_writer;

ALTER TABLE app.analysis_messages DROP CONSTRAINT analysis_messages_kind_check;
ALTER TABLE app.analysis_messages ADD CONSTRAINT analysis_messages_kind_check CHECK (kind IN (
    'question', 'answer', 'clarification', 'calculation', 'new_analysis', 'error', 'chart_edit', 'offer',
    'final_report'));
COMMENT ON COLUMN app.analysis_messages.kind IS
    'question (user); answer, clarification, offer (proposes a calculation), calculation (started a run), '
    'chart_edit (changed a report''s charts), final_report (combined the results), new_analysis, error (assistant).';
