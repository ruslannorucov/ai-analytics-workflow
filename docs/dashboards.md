# Dashboards (M1)

A dashboard puts results of several analyses side by side. People build it themselves: every
chart and number on it is the result of an analysis they ran, and one dashboard can mix
analyses of different data sources.

Built in five steps. **Step 1 (this page): create a dashboard and add results to it.** Next:
adding from the dashboard and editing (2), the chat (3), the daily refresh with a short
insight per chart (4), a whole dashboard from a written brief (5).

```
finished analysis: "Add to dashboard" under a chart, + beside a key number
   |
   |  POST /dashboards/{id}/cards   {run_id, chart} or {run_id, metric: "q1_net_sales"}
   v
 service.py    reads the recorded results of that run, checks the chart against them,
   |           copies chart or number + SQL + rows into a card
   v
 app.dashboards 1 --- n app.dashboard_cards        (migration 020)
   |
   |  GET /dashboards/{id}          no company database, no AI call
   v
 layout.py     decides the place of every card
```

| File | What it does |
|---|---|
| `app/dashboards/service.py` | Create, rename, delete; copies a result into a card. |
| `app/dashboards/layout.py` | The placement rule. A pure function. |
| `app/dashboards/models.py` | What a card holds (`CardContent`) and what the page gets (`DashboardView`). |
| `app/api/dashboards.py` | The endpoints ([api.md](api.md#endpoints)). |
| `app/dashboards/chat.py`, `agent.py` | The chat of a dashboard, kept for step 3. No page uses it yet. |

## A card is a copy

A card keeps the chart (or number), the SQL that ran and the rows it draws. So

- a dashboard opens without a query and shows the same numbers until step 4 refreshes them;
- editing the chart in the report later does not change the dashboard, and the reverse;
- deleting the analysis leaves the card, which then says "Analysis deleted".

The browser only says **which** result to add. The numbers always come from the stored
results of the run, and a chart that these rows cannot draw is refused. Only a finished run
can be added, the same result only once per dashboard, and at most 24 cards.

## The data source belongs to the card

There is no data source on a dashboard. Every card names its own (`dataset`), with the day
of its numbers, so results from PostgreSQL, an Excel file or a later connector stand next to
each other. Each query still runs in its own source; a dashboard never joins data of two.

## Placement

People do not drag cards. `arrange()` places them:

1. key numbers in a row at the top,
2. time series (line charts) over the full width,
3. all other charts two in a row; the last one gets the full width when it is alone.

Within a group the order of adding stays. On a narrow page the charts stand in one column.

## Deleting

A deleted dashboard is hidden (`hidden_at`), like an analysis. A removed card is deleted: it
is only a copy, and the analysis still has the result.

## What was there before

Until December 2026 the app had one fixed daily dashboard for the restaurant demo, defined in
the dataset template. It is gone. Its table `app.dashboard_snapshots` stays unused, and
analyses that were started from it still say "From the daily dashboard".

## The chat, kept for step 3

`DashboardChat` answers from the content of a dashboard and never starts anything by itself:
when a question needs new numbers it offers a new analysis, and starts exactly that brief
after a "yes". Consent is a rule of the code, not of the prompt. Numbers in an answer that
are not on the dashboard are listed under it. `app/chat/base.py` holds what it shares with
the analysis chat.

## Tests

- `tests/test_dashboards.py`: placement, copying, mixed data sources, refusals, the endpoints.
- `tests/test_dashboard_chat.py`: the chat with a fake LLM.
- `frontend/src/state/dashboard.test.js`: what the browser sends, groups and long lists.
