-- 024: Filters of a dashboard.
--
-- A filter is a period, or some values of a field such as branch. One for the whole dashboard is
-- kept here; those of a single card are a part of its edit (021). Both are only the saved
-- ones: what somebody filters by while looking at the page is not stored.
--
-- A card keeps its approved SQL (content). The refresh puts the filters into a copy of it and
-- stores the filtered numbers, together with the filters they belong to, in result (023).

ALTER TABLE app.dashboards ADD COLUMN filters jsonb CHECK (jsonb_typeof(filters) = 'object');

COMMENT ON COLUMN app.dashboards.filters IS
    'Filters (app/dashboards/models.py) that everybody sees when the dashboard opens. NULL: none.';
