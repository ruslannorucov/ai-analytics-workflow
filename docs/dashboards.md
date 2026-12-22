# Dashboards (M1)

A dashboard puts results of several analyses side by side. People build it themselves: every
chart and number on it is the result of an analysis they ran, and one dashboard can mix
analyses of different data sources.

Built in five steps. **Done: create a dashboard and add results to it (1), add from the
dashboard and edit it (2), its chat (3).** Next: the daily refresh with a short insight per
chart (4), a whole dashboard from a written brief (5).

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
| `app/dashboards/service.py` | Create, edit, delete; copies a result into a card; lists what can be added. |
| `app/dashboards/layout.py` | The placement rule. A pure function. |
| `app/dashboards/models.py` | What a card holds (`CardContent`), what a person changed on it (`CardEdit`) and what the page gets (`DashboardView`). |
| `app/api/dashboards.py` | The endpoints ([api.md](api.md#endpoints)). |
| `app/dashboards/chat.py` | The chat: answers, offers a new analysis, starts it after a yes. |
| `app/dashboards/context.py` | What the chat knows: the cards and the results of the analyses behind them. |
| `app/dashboards/agent.py` | Its one LLM call: the prompt and `DashboardDecision`. |

## A card is a copy

A card keeps the chart (or number), the SQL that ran and the rows it draws. So

- a dashboard opens without a query and shows the same numbers until step 4 refreshes them;
- editing the chart in the report later does not change the dashboard, and the reverse;
- deleting the analysis leaves the card, which then says "Analysis deleted".

The browser only says **which** result to add. The numbers always come from the stored
results of the run, and a chart that these rows cannot draw is refused. Only a finished run
can be added, the same result only once per dashboard, and at most 24 cards.

## "Add chart"

Opened on the dashboard, it offers two ways:

- **A result that exists.** `GET /dashboards/{id}/results` lists the charts and key numbers of
  finished runs, of every data source, as their reports show them (with people's chart
  edits). The list is read without the query rows and holds the newest 200 runs; the page
  says when there are older ones. Search runs in the browser. A result that is already on the
  dashboard says so.
- **A new analysis.** The normal page with its plan and SQL approval. The analysis remembers
  its dashboard (`app.analyses.for_dashboard_id`), and its finished report shows
  "Add to <dashboard>", which opens the same list with only its own results. Nothing is
  added without a click: which results belong on the dashboard is the person's choice.

## Edit

"Edit" changes the dashboard's name, a chart's title, explanation, type, colours and columns,
a number's title, and takes cards off. The page works on a draft; "Save" sends it as one
`PATCH /dashboards/{id}`, which is stored as a whole or not at all.

An edit is kept **beside** the copy, in `app.dashboard_cards.edit` (`CardEdit`), and laid over it
when the page is read:

```
content   the result as it was added          never changes (app_writer may not update it)
edit      {chart, title, brief}, or NULL      what a person set
```

So an edited card is still known as the same result (it cannot be added twice), and step 4 can
refresh the numbers without losing the edit. An edited chart goes through the same check as a
chart edit in a report: it must be drawable from the rows of its card. The analysis and its
report never change.

`brief` says what the insight of the card should look at. It is only stored for now: step 4
writes the insights.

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

Before an analysis is deleted, the sidebar says which dashboards show its results
(`dashboards` in `GET /analyses/{id}`). The cards stay.

## The chat

The robot button on a dashboard opens its chat. A dashboard has one chat, created by its
first question; an empty dashboard has none, because there is nothing to ask about.

```
question
   |  context.py: the cards (title, day, SQL, rows), then every result of the analyses
   |              behind them, then the data sources a new analysis can use
   v
 agent.py: one LLM call decides
   answer          from what is listed, with its sources
   clarify         one question back, e.g. which chart, or which data source
   offer_analysis  the answer needs new numbers: title, brief and data source. Nothing starts.
   start_analysis  the user said yes to the offer just made
```

- **Where answers come from.** First the cards, then the other stored results of the same
  analyses, and of the analyses started for this dashboard, also when they are not on it. No
  query runs. Each answer lists its sources with their data source and day: a card is shown
  on the page, an analysis opens.
- **Consent is a rule of the code, not of the prompt.** Only the button "Start new analysis"
  or a yes right after the offer starts an analysis, and exactly the one that was offered.
  It opens on its own page, where its plan and SQL are approved as usual. Its report offers
  "Add to <dashboard>", and the chat knows its result once it is finished.
- **An offer names its data source**, one of those on the dashboard. If a question fits
  several, the chat asks; code never picks one. A file that was removed cannot be analysed.
- **Numbers are checked by code.** A number that is neither on a card nor in a result is
  listed under the answer ("Not found on the dashboard or in its analyses").
- **Large dashboards.** The prompt has room for about 25,000 tokens (`MAX_ROWS_TEXT`,
  `MAX_RESULTS_TEXT`). A long chart is then listed with its first and last rows and its highest
  and lowest values; results that do not fit are only named, with a link.

The chat is stored like the chat of an analysis: a row of `app.analyses` with kind
`dashboard`, no runs and no data source, whose `for_dashboard_id` is the dashboard (migration
022). `app/chat/base.py` holds what both chats share: recording, editing the newest question,
trying again, the token budget.

## What was there before

Until December 2026 the app had one fixed daily dashboard for the restaurant demo, defined in
the dataset template. It is gone. Its table `app.dashboard_snapshots` stays unused, and
analyses that were started from it still say "From the daily dashboard". Its chats stay stored
but are not shown.

## Tests

- `tests/test_dashboards.py`: placement, copying, mixed data sources, edits (all or nothing), what
  can be added, refusals, the endpoints.
- `tests/test_dashboard_chat.py`: the chat with a fake LLM: sources, number check, what it reads,
  no analysis without a yes, the data source of an offer, the endpoints.
- `frontend/src/state/dashboard.test.js`: what the browser sends, groups, long lists, the draft
  of the Edit mode, the search of "Add chart".
