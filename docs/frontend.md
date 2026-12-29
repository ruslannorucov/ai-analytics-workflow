# Web interface (Phase 6, analysis layout M1)

Everything is an **analysis**: a brief (a question, or a few sentences of
requirements) about one dataset, with the agents' work and the result on one
screen. Built with React and React Flow; it talks only to the FastAPI backend.

```
+--------------+---------------------------------------------+------------------+
| Sidebar      | Analysis (middle, scrolls)                  | Chat (opens with |
| New analysis | brief, calculation chips, "from chat" bar   | the robot button)|
| analyses     | workflow canvas: agents left to right,      | your analyst:    |
|              |   reviews below them; click = step details  | answers, asks    |
| data sources | your reviews: plan card, SQL card, decisions| back, starts a   |
|              | result: full report, SQL behind it,         | calculation, may |
|              |   PDF, "Ask your analyst next"              | suggest a new    |
|              |                                     (robot) | analysis         |
+--------------+---------------------------------------------+------------------+
```

With no analysis open, the middle shows **Start a new analysis**: the data to use,
a large brief field, sample briefs and "Start analysis" (`POST /analyses`). The
plan comes back for approval before any data is read.

On a phone the sidebar opens from the menu button, the chat covers the screen, and the workflow canvas turns
to a top-to-bottom layout (the canvas measures its own width: below 640 px).

## How the browser talks to the backend

```
Browser (React)                         Vite dev server              FastAPI
  fetch /api/workflow       ------->    proxy /api -> :8000  ----->  GET /workflow
  fetch /api/datasets       ------->                         ----->  GET /datasets
  fetch /api/analyses       ------->                         ----->  GET /analyses
  POST  /api/analyses       ------->                         ----->  POST /analyses
  fetch /api/analyses/{id}  ------->                         ----->  GET /analyses/{id} (its runs)
  EventSource /api/runs/{id}/events ->                       ----->  GET /runs/{id}/events (SSE)
  POST  /api/runs/{id}/approval ---->                         ----->  POST /runs/{id}/approval
  fetch /api/analyses/{id}/messages ->                       ----->  GET /analyses/{id}/messages
  POST  /api/analyses/{id}/messages ->                       ----->  POST /analyses/{id}/messages
```

The Vite proxy makes the browser see one origin, so the backend needs no CORS
setup during development. `src/api/client.js` is the only file that knows URLs.

## Where every state comes from

The rule of the project: the picture must reflect real execution. So:

| On screen | Comes from |
|---|---|
| Nodes, edges, edge labels, the Plan review and SQL review checkpoints | `GET /workflow` (structure only, no states) |
| Node state (waiting, working, needs you, done, failed, skipped) | `node_started`, `awaiting_approval`, `approval_received`, `node_completed`, `node_failed`, `node_skipped` |
| Skipped node (grey, dashed tile, with the reason) | `node_skipped`: the plan's route leaves the agent out, or the run ended before it |
| A node's line ("Writing SQL (attempt 1 of 3)") | its latest `log` event |
| Moving edge (blue dashes) | `data_passed` for that edge while the target node works |
| Green edge | `data_passed` and the target node finished |
| Plan or SQL approval card ("Start analysis" / "Approve and run") | the last `awaiting_approval` without an `approval_received`; its `kind` picks the card |
| Report: answer, findings, hypotheses, key numbers | `node_completed` of the Insight and SQL agents |
| Data quality section of the report | `node_completed` of the Data Quality Agent |
| "Not possible yet" section of the report | `capability_gaps` in the Orchestrator's `node_completed` output |
| The line under the canvas ("SQL Agent · Writing SQL") | the active node's latest `log`, or `run_completed` |
| Run status, duration, tokens | `run_started`, `run_completed` |

`src/state/runState.js` turns the event list into that state with a pure function
`applyEvent(state, event)`, applied to every event in order (like a reducer, or a
running total in SQL). Nothing depends on timers. The same function serves:

- a live run (events arrive one by one over SSE),
- a reconnect (the browser's `EventSource` sends `Last-Event-ID`; events already
  applied are skipped by their `seq`),
- a past analysis from the list (the stream sends all recorded events at once).

Approving or rejecting the plan or the SQL sends a POST, but the card stays until
the `approval_received` event comes back: the screen never runs ahead of the backend.

An analysis can hold several runs (its calculations: `seq` 1 from the brief, then
chat questions that need new numbers, PR 5). The screen follows one run at a time,
the latest by default; with more than one, chips above the canvas pick another.
The page scrolls to the plan or SQL card when one opens, and to the result when
the run ends, but not when an analysis that had already ended is opened.

## Final report (M1 PR 7d)

With two or more results, "Combine results" appears at the end of the result tabs
(or say it in the chat, in any words). The Report Agent's final report opens in its
own "Final report" tab: the overall answer, key takeaways (each links to the results
it rests on), recommendations, then one section per result (its headline, answer,
figures and findings, with "Open this result"), questions to ask next, and one
appendix with the approach, data quality and SQL of each result. Its figures are the
results' own live charts: an edit here is an edit in that result's tab. When newer
results finish, a note and the button offer "Update final report" (a new version).
"Export" downloads the newest version as PDF, PowerPoint or Excel.

## Analysis chat (M1 PR 5)

A round robot button sits at the bottom right of an open analysis. When a run
finishes while you watch (not when you open a finished analysis), the robot shakes three times; the first time in an analysis a bubble
above it shows the Insight Agent's `chat_invitation`, in the language of the
analysis ("Questions about this result? Ask your analyst." for older reports).
The bubble shows once per analysis (remembered in this browser). With
"reduce motion" set in the system, nothing moves. The button opens the chat on
the right and hides while the chat is open.

| Answer kind | What the chat shows |
|---|---|
| `answer` | The text; numbers our check found nowhere in the results are listed under it |
| `clarification` | The analyst's question back |
| `calculation` | A card with the calculation's number, status and task; when it ends, its result (the report's headline and answer) follows as a new message with "Show the full report". The new run becomes the shown run (the middle follows it; its SQL waits for approval there); "Show this calculation" brings it back later. On a phone the chat steps aside |
| `offer` | New numbers are needed: a card "Not calculated yet: ..." with the task, "Calculate" (starts it with no LLM call, `POST .../messages/{id}/accept`) and "No, thanks". A yes in the chat does the same. Once taken, the card says so and the calculation card follows |
| `chart_edit` | The chat changed a report's charts ("make it a bar chart"): a card "Charts changed · Version n" with the tab's name. The middle switches to that report and reads its charts again (Undo and Reset under the charts work as for a panel edit). Each message sends the open tab (`run_id`), so "this chart" means the chart on screen. A change the code refused is a plain answer that says why |
| `final_report` | The results were combined: a card "Final report · Version n" with its headline and "Show the final report". The middle opens the final report |
| `new_analysis` | A card with the suggested brief: "Start a new analysis" opens the new analysis screen with it filled in, "No, continue here" keeps the chat going |
| `error` | The reason (e.g. the daily token limit), in red. Under the newest message "Try again" asks the same question again. Reset times come from the server in UTC and are shown in the reader's time zone (`localTimes` in `format.js`) |

Above the canvas, each calculation has a chip named after what it calculates
("1 · Main analysis", "2 · SP monthly late rate": the title the chat agent gave it,
or its task). A calculation from the chat shows where it came from above its
workflow: your question, its task, "Back to the main analysis" and "Open the chat".

While a run of the analysis works, the input waits ("The analysis is working");
the server answers 409 then too. The "Ask your analyst next" buttons under the
result, and the same suggestions in an empty chat, send the question to the chat.
A viewer can read the chat but not write in it.

## Logins (M2)

`Root.jsx` asks `GET /auth/session` first and shows the login page or the app. Any request that is
answered with 401 or 403 makes it ask again, so an ended login or a changed role shows at once.
Components call `useCanWork()` to leave out the buttons a viewer cannot use. The token of a one-time
link stands behind the `#` of the address, which browsers do not send to the server. See
[logins.md](logins.md).

## Dashboards (M1)

"Add to dashboard" is under every chart of a report, and a plus beside every key number. It
opens one dialog (`AddToDashboard.jsx`, hosted by `App.jsx`): the list of all dashboards and
"New dashboard", which here asks only for a name. Choosing one adds the result at once; "Undo"
takes it off again. A chart is added as it is shown, with its edits.

"New" in the sidebar asks what the dashboard should show (`NewDashboard.jsx`), or makes an empty
one. The plan of the Dashboard Agent stands above the cards (`PlanPanel.jsx`): a list to untick
and approve, then how far each item is, with the SQL of a new analysis to approve right there.
`useDashboardPlan.js` asks the server every 3 seconds while it is built; the approval
card reads the event stream of its run, like the page of an analysis.

The dashboard page shows the key numbers, then the charts, in the places the server chose
(`size` of a card). Each card names its data source and the day of its numbers, has "Show
data" and "Open analysis", which opens the calculation it came from. The charts are the
`ChartView` of the reports. See [dashboards.md](dashboards.md).

- **Add chart** (`AddChart.jsx`) lists the results of finished analyses with a search, and leads
  to a new analysis. The window stays open to add several; each has "Undo". A new analysis
  started here says for which dashboard it is, and its report offers "Add to <dashboard>".
- **Edit** puts a pencil and a bin on every card, and the name with "Save" and "Cancel" on
  top, in reach while scrolling. Changes show at once but are only a draft
  (`state/dashboard.js`): leaving the page without "Save" drops them. The form of a chart is the
  `ChartEditor` of the reports.
- **New numbers.** The page shows what is stored at once. When the server says that numbers or
  insights are due, it asks for them in the background and replaces the cards. The arrow next to
  "Updated ..." does it now. "Add to dashboard" and "Edit" show the choice "Keep up to date" or
  "Keep as it is" (`PeriodChoice.jsx`) for a result whose period can move.
- **Date slicer** (`DateSlicer.jsx`). A line with two handles for the period of all cards, in days, months or
  years. The handles are two native range inputs, so the keyboard works too. While a handle moves
  only the slicer follows; the charts are calculated when it rests.
- **Filters** (`FilterBar.jsx`, `FilterMenu.jsx`, `CardFilter.jsx`). "Filter" above the cards counts
  for all, the button on a card for that card, a click on a bar or point for the other cards
  (dashed chip; the chosen one stays strong, the rest go pale). A choice acts at once and stays in the
  tab (`sessionStorage`) until "Reset" or "Save for everyone". A card that a filter does not fit says
  so under its title. While "Edit" is open the saved filters are shown.
- **Deleting an analysis** first says which dashboards show its results.
- **Chat.** The robot button opens the same `ChatPanel` as in an analysis, with its own words.
  Under an answer are its sources: a card scrolls into view and is marked for a moment, an
  analysis opens. "Start new analysis" on an offer, or a yes in words, opens the new analysis
  at once, unless you left the dashboard while waiting. The button is hidden on an empty
  dashboard and while you edit.

## Sidebar

- **Dashboards** and **Analyses** are two sections, each with its own "New". A long list ends
  with "Show all (n)"; the open item is always in the short list.
- **Data sources** is folded by default and says which source the next analysis uses. The
  arrow opens the list; the browser remembers it (`useStoredFlag`). The upload button is there
  in both states.

## Stop and run again

- The **status of a run that has not ended is also its stop button**: a turning ring,
  "Working" (or "Queued", "Needs you") and a stop square, above the workflow and on the
  calculation card in the chat. Pressing it stops the run: it shows "Stopping…" for a
  moment, then the step and the run show "Stopped". A run that ended has a plain status.
- **Run again** starts the same question as a new run in its own tab; the old tab stays
  and says "Stopped", "Failed" or "Rejected" when it has no result. For a finished
  analysis the button is next to its "Done" status; for a run that failed, was stopped
  or was rejected it is under the run, and in the chat under such a calculation. "Not
  possible with this data" has none: the same data gives the same answer.
- **Continue from SQL Agent** (or another step) appears next to it when the backend kept
  the finished steps (`continue_from` in `run_completed`). In the new run those steps are
  done from the start; their details say that they come from the earlier run and used no
  tokens, and a kept review says "Approved earlier".

## Edit, copy, rename

- **Edit a question.** The pencil beside your newest chat question opens it for editing;
  "Send" asks it again. The replaced question and answer fold into "Replaced by your edit".
- **Edit the brief.** The pencil beside "Brief" opens it; "Plan again" starts a new run
  whose plan you approve. The tabs of runs before the edit show their "Earlier brief".
- **Copy** the SQL (in the approval card and in the SQL details), the report's answer with
  its key findings, or a chat answer. The button shows a tick for a moment.
- **Rename** with the pencil beside the title. Enter saves, Escape cancels.

## Status in the sidebar

A row shows how the **main result** is, not the last thing that happened: an analysis with
a finished report stays "Done" when a later chat calculation fails, and a small line under
it says "Last calculation failed" (or stopped, rejected, "Last question not possible").
While a run works the row shows that run. The status comes from `GET /analyses`.

## Files

```
frontend/
  index.html            page shell; applies the saved theme before the first paint
  vite.config.js        dev server, /api proxy to FastAPI, test settings
  src/
    main.jsx            mounts <App/>
    App.jsx             layout and app state: open analysis and run, theme, list
    styles.css          all styles; colours per theme as CSS variables
    api/
      client.js         fetch wrappers for every endpoint
      useRunStream.js   one run: record + SSE events (EventSource)
    state/
      session.js        who is logged in and what they may do, one-time links, tested
      runState.js       events -> screen state (+ selectors), tested
      runState.test.js  tests with the events of a real recorded run
      location.js       #analysis=<id> or #dashboard=<id> in the URL (older #run=<id> links still open), tested
      dashboard.js      a dashboard without React: what is added, groups of cards, long lists,
                        the draft of the Edit mode, the search of "Add chart", tested
      chat.js           chat rules without React: busy, invitation, message order, tested
      useChat.js        any recorded chat: messages, send, try again
      useAnalysisChat.js the chat of the open analysis
      useDashboardChat.js the chat of the open dashboard
      filters.js        filters without React: chips, menus, clicks, what is sent, tested
      slicer.js         the date slicer without React: cells, edges, relative periods, tested
      useDashboardFilters.js the filters of the open dashboard and the cards they give
      plan.js           the plan from a brief without React: what each item says, tested
      useDashboardPlan.js the plan of the open dashboard and how far it is
      personalData.js   hidden and undecided personal columns in words, tested
      teams.js          teams and their data sources in words, tested
      useStoredFlag.js  a yes/no choice, remembered in localStorage
      useTheme.js       light/dark, remembered in localStorage
      useDataset.js     the dataset of the next analysis, remembered in localStorage
      workflow.js       workflow nodes in display order; the picture of one run (file or database), tested
      uploads.js        uploaded files as datasets, profile summary, file checks, tested
      charts.js         chart data from query rows, as in the PDF; edit helpers, tested
      chartColors.js    a chart's colour rule -> series and bar colours, as in the PDF; tested
    components/
      AccessPages.jsx   the pages before a login: log in, first owner, one-time link
      AccountMenu.jsx   the person at the top right: password, log out, Users, Activity log
      UsersDialog.jsx   who has access: invite, role, new link, switch off (owners)
      ActivityPage.jsx  the activity log: filters, entries, export to Excel (owners)
      ViewerHome.jsx    the first page of a viewer
      Sidebar.jsx       dashboards, analyses, data sources (folded)
      Header.jsx        title with rename, theme switch
      NewAnalysis.jsx   brief, dataset cards, file upload, sample briefs
      FilePreview.jsx   an uploaded file: sheets, period, masked columns, remove
      AnalysisView.jsx  one analysis: brief, canvas, reviews, result
      NewDashboard.jsx  a new dashboard: from a brief, or empty
      BriefForm.jsx     the field for the brief of a dashboard
      PlanPanel.jsx     what the agent plans from it, the yes, and the progress
      DashboardPage.jsx an open dashboard: its cards, the Edit mode and its chat
      FilterBar.jsx     the filters of the whole dashboard and of a click
      DateSlicer.jsx    the line with two handles for the period of the dashboard
      FilterMenu.jsx    the menu: what to filter by, then its values or dates
      CardFilter.jsx    the filter button of a card, and what a card says about filters
      AddToDashboard.jsx the buttons on a report and the dialog with the dashboards
      AddChart.jsx      the dialog with the results of all analyses, or of one
      PeriodChoice.jsx  does the period of a card move or stay
      ChartEditor.jsx   the edit form of one chart (report and dashboard)
      Dialog.jsx        a modal window
      DataTable.jsx     the rows behind a chart
      WorkflowCanvas.jsx React Flow graph, the line on what happens now, step details
      RunButtons.jsx    status with stop, Run again, Continue from a step
      CopyButton.jsx    copies a text, shows a tick
      QueryBlock.jsx    one SQL query with its copy button
      ApprovalCard.jsx  plan review and SQL review cards
      Report.jsx        the full report
      ReportCharts.jsx  figures of a report: draw, PNG, table view, edit panel, save, undo, reset
      ChartView.jsx     one Chart.js chart of a report
      chartTheme.js     Chart.js setup and the chart colours (light and dark)
      SqlDetails.jsx    guard checks, attempts, SQL that ran
      Notice.jsx        one-line messages
      ChatLauncher.jsx  the robot button and its invitation bubble
      ChatPanel.jsx     the chat of an analysis: messages, offer, calculation, chart change, final report and new analysis cards, input
      FinalReport.jsx   the final report: overall answer, takeaways, one section per result (live charts), appendix
```

## Run it

Backend first (from `backend/`, see the main README):

```
uvicorn app.main:app --reload
```

Then, from `frontend/`:

```
npm install
npm run dev        # http://localhost:5173
npm test           # tests of the event -> state logic
npm run build      # production files in frontend/dist
```

If the API runs elsewhere, start Vite with `API_TARGET=http://host:port` (PowerShell:
`$env:API_TARGET="http://host:port"; npm run dev`).

## Backend additions in this phase

- `GET /workflow` nodes may carry a `checkpoint` (the SQL review), so the UI draws
  the human step from the backend's definition instead of inventing it.
- `InsightReport.follow_up_questions` (up to 3): the "Ask your analyst next" buttons. Older runs
  have none, and the UI simply shows no suggestions for them.

## PDF download

The report on screen has the PDF's order (see [api.md](api.md#the-pdf)): the
answer first (title, question, key numbers, summary, figures, key findings,
recommendations, possible causes), then "How this report was made" with
disclosures for the approach, calculations, data quality and limitations, the
SQL and the run details.

**Questions as tabs.** An analysis with more than one run shows a tab per
question above the canvas: the brief first, then each calculation from the chat,
named by its short title. Each tab has its own report and PDF.

**Figures (M1 PR 7b).** `ReportCharts.jsx` reads the charts from
`GET /runs/{id}/report/charts` (the agents' charts with people's edits) and draws
each with Chart.js (`ChartView.jsx`) from the run's stored query rows in the run
state; `state/charts.js` holds the rules shared with the PDF (labels, bar limit,
short numbers, source line). Each figure has a tooltip on hover, a legend only for
2-3 series, "Show data" (its table view), "Download as PNG" (title, explanation
and source drawn into the picture) and an edit button.

**Editing.** The edit button opens a form under the figure: title, explanation,
data (query), chart type, x column, values (number columns only), move up/down,
remove; "Add chart" adds one from the results. Changes are a draft until Save,
which stores a new version (the server checks every chart); "Edited" marks charts
that differ from the agents'. Undo and "Reset to original" go back. Colours:
the PDF's green, orange and blue, with their own dark-mode steps, both checked
with the dataviz palette validator. "Colour" in the form sets one hue for the
chart; shading by value, highlights and positive/negative colours are asked for in
the chat (the form shows them as "(from the chat)" and keeps them). An edit that
the colours no longer fit (a line, a second value column, other categories for a
named highlight) puts the chart back to the default colours, so Save is accepted.

"Export" in the report head (and in the final report) opens a small menu: PDF,
PowerPoint, Excel. Each is a plain link to `GET /api/runs/{id}/report.{format}`
(`/api/analyses/{id}/final-report.{format}`); the browser downloads the file the
backend builds (see [api.md](api.md#report-exports)). The menu closes on Escape,
on a click outside and after a choice. Each figure also has its own PNG download.
The workflow graph is fitted again whenever its box changes width.

## Dataset picker (M1)

**Data sources** in the sidebar lists the datasets of `GET /datasets`, each with
its connection state from `GET /health` (`dataset_<id>`). The selected one
(remembered in the browser, `src/state/useDataset.js`) is sent with every new
analysis; the new analysis screen shows the datasets as cards with their
descriptions, and the sample briefs of the selected one. Opening an analysis
selects its dataset, so the next analysis starts on the same data. Rows in the
list show the dataset of each analysis. See [datasets.md](datasets.md).

An owner also sees a warning there when the selected dataset has columns that look like personal
data and nobody decided about them. **Personal data** in the account menu lists the hidden and the
undecided columns of every dataset (`components/PersonalData.jsx`, [datasets.md](datasets.md#personal-data)).

## Excel / CSV files (M1 PR 6)

"Upload Excel / CSV" (a card on the new analysis screen and the last row of
**Data sources**) sends the chosen file to `POST /uploads` as it is (the body is
the file, `application/octet-stream`). The browser checks the type and the
10 MB limit first, so an obviously wrong file gets its message at once. While the
server reads the file, masks its personal data and stores its sheets, the card
says so. Then the file is a data source like the databases (`src/state/uploads.js`
turns an upload into the shape of a dataset) and is selected for the next
analysis.

With a file selected, the new analysis screen shows what the server found
(`FilePreview.jsx`): each sheet with its rows, columns and period, and which
columns were masked, by their original headers ("Names (Müştəri adı); E-mail
addresses (Email)"). "Remove file" calls `DELETE /uploads/{id}`; analyses about
the file keep their results and show it as "Removed file". A file has no sample
questions of its own, so two briefs that fit any file are offered. Uploading and
removing need the role Member.

The workflow picture of a run depends on its data (`workflowFor` in
`state/workflow.js`): nodes marked `only_for` in `GET /workflow` are left out of
the other runs. A run about a file starts with the **Excel Agent** (its output is
the file profile); a database run, and every run from before, has no Excel node.
