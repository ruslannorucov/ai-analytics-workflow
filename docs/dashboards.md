# Dashboards (M1)

A dashboard puts results of several analyses side by side. People build it themselves: every
chart and number on it is the result of an analysis they ran, and one dashboard can mix
analyses of different data sources.

Built in five steps, all done: create a dashboard and add results to it (1), add from the
dashboard and edit it (2), its chat (3), the daily refresh with a short insight per card (4),
filters, and a whole dashboard from a written brief (5).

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
| `app/dashboards/builder.py` | A dashboard from a brief: plans it, adds what exists, runs the new analyses one by one. |
| `app/dashboards/planner.py` | The two LLM calls of that: the plan, and which results of a new analysis to take. |
| `app/dashboards/plan.py` | What is stored of a plan (`DashboardPlan`) and how the page reads it. |
| `app/api/dashboards.py` | The endpoints ([api.md](api.md#endpoints)). |
| `app/dashboards/chat.py` | The chat: answers, offers a new analysis, starts it after a yes. |
| `app/dashboards/context.py` | What the chat knows: the cards and the results of the analyses behind them. |
| `app/dashboards/agent.py` | Its one LLM call: the prompt and `DashboardDecision`. |
| `app/dashboards/period.py` | Finds the dates in a stored SQL and moves them. Pure functions. |
| `app/dashboards/cards.py` | One card with all its layers, and what is due. |
| `app/dashboards/filter_sql.py` | Puts a filter into a stored SQL, or says why it does not fit. Pure functions. |
| `app/dashboards/fields.py` | What the data sources can be filtered by: fields, their values, the newest day. |
| `app/dashboards/calculate.py` | Runs the SQL of a card with its filters; equal queries run once. |
| `app/dashboards/filtering.py` | The page through filters that are not stored. |
| `app/dashboards/refresh.py` | The daily refresh: new numbers, then the insights. |
| `app/dashboards/insights.py` | The one LLM call that writes the insights, and the check of their numbers. |
| `scripts/refresh_dashboards.py` | The same for all dashboards, for the daily job. |

## A card is a copy

A card keeps the chart (or number), the SQL that ran and the rows it draws. So

- a dashboard opens without a query and shows the same numbers until the next refresh;
- editing the chart in the report later does not change the dashboard, and the reverse;
- deleting the analysis leaves the card, which then says "Analysis deleted".

The browser only says **which** result to add. The numbers always come from the stored
results of the run, and a chart that these rows cannot draw is refused. Only a finished run
can be added, the same result only once per dashboard, and at most 24 cards.

## From a brief

"New dashboard" asks what the dashboard should show. "Describe what you need" in "Add chart"
does the same for a dashboard that has cards already.

```
brief: "Sales by branch and month, the average check of each channel, the weather"
   |  planner.py, one LLM call: the brief + the results of finished analyses + the data sources
   v
plan       existing  "Net sales by branch", from an analysis you have
           new       "Average check by channel": the question of the analysis and its data source
           missing   "Weather: no data source has it."
   |  the user unticks what they do not want, and says yes. Until then nothing starts.
   v
existing results are added at once; the new analyses run one after another
   |  the SQL of each is approved on the dashboard, or on the page of the analysis
   v
its result lands on the dashboard, and the next analysis starts
```

- **What the yes covers.** The question of each new analysis is in the list, so its run does not
  ask for the approval of its plan again (`app.analyses.plan_approved`; changing the brief of the
  analysis sets it back). **A person still approves the SQL of every analysis.**
- **The model names, code checks.** It can only point at listed results and data sources; what
  does not exist is dropped. A title that states a period or a new number is refused, since the
  numbers move every day. It is told what is on the dashboard, and code refuses a result twice.
- **An analysis with several results** gets one more LLM call that picks what the brief needs
  (at most 3). When the model is busy, code takes the first chart, else the first number.
- **When one fails** (its SQL is rejected, no result, stopped), the others go on. The page says
  why and offers "Try again".
- **The work goes on without the page.** The plan is stored in `app.dashboards.plan`. The end of a
  run moves it on (`RunExecutor.on_finished`), and a restarted server continues it. Every
  change locks the dashboard, so an analysis cannot start twice.
- **Limits.** At most 12 items and 5 new analyses per plan. One plan at a time per dashboard. The
  agent reads the results in `Add chart` (newest first) up to about 13,000 tokens; the page
  says when there are older ones. The tokens count toward `LLM_DAILY_TOKEN_LIMIT`.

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
result    the newest refresh, or NULL         see "The daily refresh"
edit      {chart, title, brief, period, filters}, or NULL   what a person set
```

So an edited card is still known as the same result (it cannot be added twice), and a refresh
changes the numbers without losing the edit. An edited chart goes through the same check as a
chart edit in a report: it must be drawable from the rows of its card. The analysis and its
report never change.

`brief` says what the insight of the card should look at. A new brief gets a new insight.

## The daily refresh

```
GitHub Actions, every night          somebody opens the page and the numbers are older than 12 hours
        \                                /
         refresh   SQL only, no AI: each card's approved SQL, its dates moved, through the
            |      Data Source Layer (SQL guard, read-only role, limits)
         insights  one LLM call for all cards whose numbers or brief changed
```

**Two callers.** `.github/workflows/daily-refresh.yml` first loads yesterday's sales into the
restaurant demo, then refreshes every dashboard. GitHub starts scheduled jobs late, sometimes by
hours, so the page also asks: it shows the stored numbers at once and replaces them when the new
ones are there. A claim in the database (`dashboards.refresh_started_at`, `insights_at`) lets only
one of two callers work, so ten open pages still cost one refresh and one LLM call.

**Moving the period.** The SQL of "sales of the last 3 months" holds fixed dates. `period.py`
parses it (sqlglot), finds the dates that limit a date column and moves all of them by the same
step, so that the period ends at the newest data. The step follows what the SQL groups by:

| The SQL groups by | The period moves |
|---|---|
| day, or nothing | day by day: 1–30 Nov becomes 22 Nov – 21 Dec when the data reaches 21 December |
| week, month, quarter, year | by whole units, once the next one is complete: June–November stays until December is over |

**Which cards move.** The system decides when a card is added, and a person can change it there
or in "Edit" (`period`: `rolling` or `fixed`):

- the period ends where the data of the analysis ended, or the SQL has no end: *Keep up to date*;
- it ends earlier, like "why did sales fall in October": *Keep as it is*;
- the SQL names a period in a label or compares `EXTRACT(year ...)` with a number: it cannot move
  without becoming wrong, so it stays, and the form says why. The same for uploaded files, which
  do not change.

**Insights.** The model gets the rows and figures computed by code (change against the period
before, average, highest, lowest). Code checks every number it writes; a text with a number that
is not in the data is not shown. An insight belongs to exactly the numbers it was written about:
when they change, it disappears until the next one is there. When nothing changed, there is no LLM
call. A chart title that states a finding ("Sabail sells the most") is replaced by a neutral one,
since it may be wrong tomorrow; a title that a person wrote stays.

**When something fails.** A card that cannot be refreshed keeps its numbers with their period and
says why ("Not updated: ..."); the others go on. The next try is after an hour. When the LLM is
busy or out of quota, the numbers are new and the insights follow at a later opening.

**Limits.** The daily job reads all dashboards one after another. The insights count toward
`LLM_DAILY_TOKEN_LIMIT` (`app.dashboard_insight_calls`). A visitor without the access code can
cause a refresh that is due anyway, but not force one.

## Filters

There are three levels, and each narrows the one before it:

| Level | Where | It counts for |
|---|---|---|
| Dashboard | the date slicer, and "Filter": branch, channel, ... | every card it fits |
| Click | a bar or a point of a chart; a second click clears it | the other cards |
| Card | the filter button of a card | this card; its date and its fields win over the dashboard |

**The date slicer** is a line with two handles above the cards. Its steps are days, months or years; a
click on a month or year takes only that one. Its steps are saved with the filters
(`filters.slicer`), so a dashboard can open with years only. The whole line means "All dates" and grows with
the data. Without a date filter it is grey: every card shows its own period. A click on the date opens
the menu:

| Choice | Days |
|---|---|
| Last [4] [days, weeks, months, years] | counted back from the newest day of the data; the last 3 months of data up to 15 March start on 16 December |
| Last 7, 30, 90 days, this month, last month, this year | the usual ones, one click |
| All dates | everything the data source has |
| Custom dates | from and to, both included |

`daysOf` in `slicer.js` repeats the rules of `days_of` in `fields.py`, only to draw the handles; the tests of both
have the same cases.

**The filter goes into the SQL, before it aggregates.** Filtering the stored rows would be wrong:
the average check of one branch cannot be read from the averages of all. So code changes a copy of
the approved SQL and runs it like any other query (SQL guard, read-only role, limits). No AI call.

```sql
FROM orders AS o           becomes   FROM (SELECT * FROM orders WHERE branch IN ('Khatai')) AS o
WHERE order_date >= ...    becomes   the chosen days, in place of the card's own period
```

**All or nothing.** `filter_sql.py` checks that every part of the result reads filtered rows: every
CTE, join and part of a UNION. If one part would stay unfiltered, a share or a comparison would mix
two populations, so the whole card is left as it is. The page then says "Not filtered by channel",
and a click on that shows the reason. The usual reasons:

- the view of the card does not have the field, such as the channel of a reservation;
- the SQL compares two fixed periods ("October against September"), so a new date has no clear meaning;
- the view has no date in the dataset's `[[dates]]` ([datasets.md](datasets.md#what-a-template-holds)).

**Comparing with an earlier period.** The analysis makes the comparison; there are two kinds of it:

- *Each month next to the same month a year before* (a line and its dashed benchmark). Ask for it in the
  analysis, such as "late delivery rate by month, with the same month of the year before as the benchmark, as
  a line chart", and add that chart to the dashboard. The dates of the refresh move
  both, so a new month comes with its benchmark. A date filter must not take the year before out of the
  data, so for such SQL (`lag()`, or a join with `month - INTERVAL '1 year'`) it reads all days and chooses
  among the finished rows. They are whole months, so the card shows whole months, also when the slicer
  starts in the middle of one.
- *Two fixed periods*, such as August 2017 with August 2018 as two columns. It keeps its periods, whatever the
  slicer says, and the card says so.

A card set to "Keep as it is" ignores the date of the dashboard, but can have a date of its own.

**Several data sources.** A field has one name everywhere, so "Branch" filters the restaurant and an
Excel file with a branch column. Relative periods such as "Last 30 days" count from the newest day of each
source. Masked columns of an uploaded file are never offered.

**Whose filters.** A filter is a way of looking: it lives in the browser tab and changes nothing for
others. "Save for everyone" (access code) stores it (`dashboards.filters`, and `edit.filters` of a
card; migration 024). From then on the stored numbers, the daily refresh and the insights are about
the filtered data. With other filters than the saved ones a card shows no insight, because its text
describes other numbers. The chat gets the filtered numbers and is told which filters are on.

**Limits.**

- A visitor without the access code can filter. Three worker threads serve all of them, and a
  result is reused for five minutes.
- The menu lists at most 200 values of a field.
- A title that names a period ("last three months") is replaced under a date filter. A title that
  states a finding may no longer be true under a filter; the numbers are.
- A click works on values that come straight from a column, or from its day, week, month, quarter or
  year; not on calculated labels.

## The data source belongs to the card

There is no data source on a dashboard. Every card names its own (`dataset`), with the day
of its numbers, so results from PostgreSQL, an Excel file or a later connector stand next to
each other. Each query still runs in its own source; a dashboard never joins data of two.

## Placement

People do not drag cards. A dashboard from a brief has an order and a width for each chart from
the Dashboard Agent (`place` and `width` of a card). `arrange()` keeps
that order and closes the holes: key numbers stay in a row at the top, and a half chart without a
neighbour gets the full width. Cards without such a wish come after them, placed by code:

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
- `tests/test_dashboard_builder.py`: a dashboard from a brief with a fake LLM: what is dropped, one analysis
  after another, failures and "Try again", restart, order and width, a real run from brief to card,
  the endpoints.
- `tests/test_dashboard_period.py`: which dates are found, how they move, what must stay.
- `tests/test_dashboard_refresh.py`: the refresh with a fake LLM: moved numbers, edits that stay, one
  failing card, insights and their number check, claims, the endpoints.
- `tests/test_dashboard_filter_sql.py`: which SQL a filter fits, and what it becomes; no database.
- `tests/test_dashboard_filters.py`: the three levels against the database, compared with direct
  queries; what is skipped, saving, two data sources, the chat, the endpoints.
- `frontend/src/state/slicer.test.js`: the line, its handles, relative periods.
- `frontend/src/state/filters.test.js`: chips, menus, clicks, what is sent.
- `frontend/src/state/plan.test.js`: what the page says about a plan and its items.
- `frontend/src/state/dashboard.test.js`: what the browser sends, groups, long lists, the draft
  of the Edit mode, the search of "Add chart".
