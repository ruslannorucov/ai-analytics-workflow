-- 015: Two new kinds of chat answers (M1 PR 7c).
--   chart_edit  the analyst changed the charts of a report (the change itself is a row
--               of app.report_edits with source 'chat'; details: run_id, version)
--   offer       new numbers are needed: the analyst offers a calculation and waits for
--               a yes (details: task, title); a later 'calculation' answer names the
--               offer it carries out in details.offer

ALTER TABLE app.analysis_messages DROP CONSTRAINT analysis_messages_kind_check;
ALTER TABLE app.analysis_messages ADD CONSTRAINT analysis_messages_kind_check CHECK (kind IN (
    'question', 'answer', 'clarification', 'calculation', 'new_analysis', 'error', 'chart_edit', 'offer'));

COMMENT ON COLUMN app.analysis_messages.kind IS
    'question (user); answer, clarification, calculation (started a run), new_analysis (suggests one), '
    'chart_edit (changed a report''s charts), offer (offers a calculation), error (assistant).';
