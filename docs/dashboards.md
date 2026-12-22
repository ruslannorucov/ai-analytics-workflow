# Daily dashboard (M1)

The owner opens the app in the morning and sees yesterday: sales, checks, guests, branches
and dishes, compared with a usual day. Code computes every number. No AI writes or changes
the SQL.

Built in three steps: the numbers and the API, the page with its chat, and the AI comment
with the daily job (next).

```
GET /dashboards/restaurant_overview
   |
   |  which days have data?            template.period_sql(), remembered for 5 minutes
   |  is there a good snapshot? --yes--> return it
   v
 approved queries of the template      Data Source Layer: SQL guard, read-only role, timeout
   v
 compute.py                            usual day, change, checks (no database, no AI)
   v
 app.dashboard_snapshots               one row per dashboard and day (migration 018)
```

| File | What it does |
|---|---|
| `app/datasets/templates/restaurant.toml`, `[dashboard]` | The queries, key numbers and charts. |
| `app/datasets/model.py`, `DashboardSpec` | The shape of that section; mistakes are refused at startup. |
| `app/dashboards/compute.py` | From rows to numbers. Pure functions, tested with small hand-made rows. |
| `app/dashboards/service.py` | When a day is computed and where it is kept. |
| `app/dashboards/chat.py` | The chat: what the agent reads, its answers, the offer of a new analysis. |
| `app/dashboards/agent.py` | The chat's LLM call: prompt and `DashboardDecision`. |
| `app/api/dashboards.py` | The endpoints ([api.md](api.md#endpoints)). |

## What "usual" means

A usual day is the average of the **same weekday in the four weeks before**. A Monday is
never compared with a Sunday, and one odd Monday does not decide the comparison.

The comparison is like for like:

- **A branch without any sales on the day** is named in `missing` and is on neither side. A
  data gap does not look like a drop in sales.
- **A usual day without sales** (closed, a POS outage) is left out of that branch's average.
- **A branch with fewer than two usual days** (new) counts in the total, not in the change
  (`not_compared`).

Every measure is a sum, so branches and days can be added. Ratios are divided at the end:
the average check of all branches is all sales / all checks, not an average of averages.

## Approved SQL

The queries are part of the template, so a person approves them once, by reviewing the pull
request. Code puts in only dates, as `DATE '2026-12-21'` literals: `{day}`, `{usual_days}`
(the four earlier weekdays) and `{first_day}`. Nothing a visitor sends reaches the SQL,
except a day that was parsed as a date.

- `[dashboard.daily]` returns one row per day and branch: `day`, `scope` and the measures.
- `[[dashboard.kpis]]` names a measure, or one measure `per` another.
- `[[dashboard.breakdowns]]` returns `scope`, `item`, `value` (the day) and `usual_total`
  (the sum over the usual days; code divides it by the days that have sales).

A query that reaches the row limit stops the calculation: a cut result would give wrong
totals.

## Checks

| Check | When it is not `pass` |
|---|---|
| `scopes_reported`, `day_has_sales` | A branch that normally sells on this weekday, or every branch, has no sales. |
| `usual_days` | Fewer than four earlier weekdays to compare with. |
| `parts_add_up` | The hours or the parts of the day (`total_of`) do not add up to the net sales. |

## Snapshots

The key is (dashboard, day), so computing a day twice changes nothing: a daily job and a
visitor can ask for the same day. A day is computed again when

- the queries or the layout in the template changed (`version` is their fingerprint),
- it is not `complete` and ten minutes passed,
- somebody calls `POST /dashboards/{id}/refresh`, e.g. after a correction in the data.

"Yesterday" is decided in the `timezone` of the dashboard. Today is never shown, because the
day is not over. When yesterday's data has not arrived, the latest day is shown with a
`notice`. When the analytics database cannot be reached, the last saved snapshot is shown
with a `notice`.

## The page

"Dashboards" in the sidebar lists each dashboard by name. It opens on a page of its own
(`#dashboard=<id>`, with `&day=` for an earlier day): the sidebar waits behind the menu
button, and only the dashboard is on screen. See [frontend.md](frontend.md#dashboard-page-m1).

## The chat of a dashboard

The robot button opens "Ask about this dashboard". It answers from the numbers of the open
day. It never starts anything by itself:

```
question --> the numbers of that day (snapshot) --> one LLM call --> DashboardDecision
   answer, clarify   a reply; its numbers are checked against the dashboard
   offer_analysis    "This needs a new analysis. Start it?"   nothing runs yet
        |
        |  the button (no LLM call) or a "yes" in words
        v
   a new analysis with its own page, in the list of analyses; its plan and SQL are
   approved as usual. The dashboard does not change.
```

- **Consent is a rule of the code, not of the prompt.** `start_analysis` works only when the
  last answer was an open offer, and it starts exactly the brief that was offered. Without an
  offer the code turns it into one.
- **No arithmetic by the model.** The differences to a usual day are calculated by code and
  given to the model. A number that is not on the dashboard is listed under the answer
  ("Not found on the dashboard, check before using").
- **A cause needs an analysis.** The dashboard shows what happened, not why.
- **One chat per day.** The chat is a row of `app.analyses` with `kind = 'dashboard'` and no
  runs, for one dashboard and day (migration 019), so an old answer never stands next to new
  numbers. The endpoints of analyses do not see these rows.
- The new analysis keeps `dashboard` and `dashboard_day`: its page says "From dashboard: ..."
  and leads back.

`app/chat/base.py` holds what this chat shares with the analysis chat: recording, editing the
newest question, trying again after an error, the token budget.

## Tests

`python -m pytest tests/test_dashboard_chat.py`: the chat with a fake LLM and the real run
history; no test calls a model.

`python -m pytest tests/test_dashboards.py`: the calculation, the snapshot rules with a fake
database, and the numbers of the demo against independent SQL on another view
(`daily_branch_sales`).
