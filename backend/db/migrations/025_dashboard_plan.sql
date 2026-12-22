-- 025: A whole dashboard from a written brief (M1, dashboard step 5).
--
-- The user writes what the dashboard should show. The Dashboard Agent answers with a plan: which
-- charts exist already in finished analyses, and which need a new analysis. After a yes the
-- existing ones are added, and the new analyses run one after another; each result lands on the
-- dashboard when its analysis finishes. The plan is stored, so the work goes on when the page is
-- closed or the server restarts.

ALTER TABLE app.dashboards ADD COLUMN plan jsonb CHECK (jsonb_typeof(plan) = 'object');

COMMENT ON COLUMN app.dashboards.plan IS
    'DashboardPlan (app/dashboards/plan.py): the brief, the items the agent proposed and how far each one is. NULL: none.';

-- Where the agent wants a card: the order of the page and the width of a chart. Code still builds
-- the grid (app/dashboards/layout.py); a card without a wish follows the rule of the code.
ALTER TABLE app.dashboard_cards
    ADD COLUMN place integer CHECK (place >= 1),
    ADD COLUMN width text CHECK (width IN ('wide', 'half'));

COMMENT ON COLUMN app.dashboard_cards.place IS 'The place the Dashboard Agent chose, 1 first. NULL: code decides.';
COMMENT ON COLUMN app.dashboard_cards.width IS 'The width the Dashboard Agent chose for a chart. NULL: code decides.';

-- The person said yes to the question of this analysis in the plan of a dashboard, so its run does
-- not ask for the approval of its plan again. The SQL is approved as always.
ALTER TABLE app.analyses ADD COLUMN plan_approved boolean NOT NULL DEFAULT false;

COMMENT ON COLUMN app.analyses.plan_approved IS
    'Its brief was approved in the plan of a dashboard: its runs ask only for the SQL. A changed brief sets it back.';

-- The plan and the choice of results are LLM calls about a dashboard too: counted with the insights.
COMMENT ON TABLE app.dashboard_insight_calls IS
    'The LLM calls about a dashboard outside its chat (insights, plan from a brief), with their tokens.';
