-- 021: Managing a dashboard from its own page (M1, dashboard step 2).
--
-- "Edit" on a dashboard changes how a card looks, never its result: app.dashboard_cards.content
-- stays the copy made when it was added, and what a person changed is kept beside it. So
-- the same result is still recognised after an edit, and a later refresh of the numbers
-- does not touch the edit.
--
-- "Add chart" > "New analysis" starts a normal analysis that remembers the dashboard it was
-- started for, so that its results can be offered to it when it finishes. (analyses.dashboard
-- is something else: the name of the fixed daily dashboard of December 2026.)

ALTER TABLE app.dashboard_cards ADD COLUMN edit jsonb CHECK (jsonb_typeof(edit) = 'object');

COMMENT ON COLUMN app.dashboard_cards.edit IS
    'CardEdit (app/dashboards/models.py): the chart or name a person set, and the brief for its insight. NULL: as added.';
COMMENT ON COLUMN app.dashboards.updated_at IS 'When it was renamed or edited, or a card was added or removed.';

GRANT UPDATE (edit) ON app.dashboard_cards TO app_writer;

ALTER TABLE app.analyses ADD COLUMN for_dashboard_id uuid REFERENCES app.dashboards (id) ON DELETE SET NULL;

COMMENT ON COLUMN app.analyses.for_dashboard_id IS
    'The dashboard whose "Add chart" started this analysis: its results are offered to it.';

-- "Which dashboards use this analysis?", asked before it is deleted.
CREATE INDEX ix_dashboard_cards_analysis ON app.dashboard_cards (analysis_id);
