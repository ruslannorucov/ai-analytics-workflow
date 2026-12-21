# Web interface (Phase 6, analysis layout M1)

Everything is an **analysis**: a brief (a question, or a few sentences of
requirements) about one dataset, with the agents' work and the result on one
screen. Built with React and React Flow; it talks only to the FastAPI backend.

```
+--------------+---------------------------------------------+------------------+
| Sidebar      | Analysis (middle, scrolls)                  | Chat (M1 PR 5)   |
| New analysis | brief                                       | kept free for    |
| analyses     | workflow canvas: agents left to right,      | the analysis     |
|  (replay)    |   reviews below them; click = step details  | chat             |
| data sources | your reviews: plan card, SQL card, decisions|                  |
|              | result: full report, SQL behind it,         |                  |
|              |   PDF, Replay, "Analyse next"               |                  |
+--------------+---------------------------------------------+------------------+
```

With no analysis open, the middle shows **Start a new analysis**: the data to use,
a large brief field, sample briefs and "Start analysis" (`POST /analyses`). The
plan comes back for approval before any data is read.

On a phone the sidebar opens from the menu button, and the workflow canvas turns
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
- a past analysis from the list (the stream replays all recorded events at once),
- "Replay run": the recorded events are fed in again one by one, with the pauses
  shortened (150-900 ms), so a run that took minutes plays in seconds.

Approving or rejecting the plan or the SQL sends a POST, but the card stays until
the `approval_received` event comes back: the screen never runs ahead of the backend.

An analysis can hold several runs (its calculations: `seq` 1 from the brief, then
chat questions that need new numbers, PR 5). The screen follows one run at a time,
the latest by default; with more than one, chips above the canvas pick another.
The page scrolls to the plan or SQL card when one opens, and to the result when
the run ends, but not when an analysis that had already ended is opened.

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
      runState.js       events -> screen state (+ selectors), tested
      runState.test.js  tests with the events of a real recorded run
      location.js       #analysis=<id> in the URL (older #run=<id> links still open), tested
      useReplay.js      replays recorded events
      useTheme.js       light/dark, remembered in localStorage
      useDataset.js     the dataset of the next analysis, remembered in localStorage
      workflow.js       workflow nodes in display order
    components/
      Sidebar.jsx       new analysis, analyses, data sources
      Header.jsx        title, theme switch
      NewAnalysis.jsx   brief, dataset cards, sample briefs, access code
      AnalysisView.jsx  one analysis: brief, canvas, reviews, result
      WorkflowCanvas.jsx React Flow graph, the line on what happens now, step details
      ApprovalCard.jsx  plan review and SQL review cards
      Report.jsx        the full report
      SqlDetails.jsx    guard checks, attempts, SQL that ran
      Notice.jsx        one-line messages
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
- `InsightReport.follow_up_questions` (up to 3): the "Analyse next" buttons. Older runs
  have none, and the UI simply shows no suggestions for them.

## PDF download

"PDF" in the report is a plain link to `GET /api/runs/{id}/report.pdf`; the
browser downloads the file the backend builds (see [api.md](api.md#report-pdf)).
The workflow graph is fitted again whenever its box changes width.

## Dataset picker (M1)

**Data sources** in the sidebar lists the datasets of `GET /datasets`, each with
its connection state from `GET /health` (`dataset_<id>`). The selected one
(remembered in the browser, `src/state/useDataset.js`) is sent with every new
analysis; the new analysis screen shows the datasets as cards with their
descriptions, and the sample briefs of the selected one. Opening an analysis
selects its dataset, so the next analysis starts on the same data. Rows in the
list show the dataset of each analysis. See [datasets.md](datasets.md).

## Not yet (placeholders only)

- Excel / CSV upload (the "+" menu and the sidebar show it as "soon").
- Charts in the report.
- The analysis chat on the right (M1 PR 5). Until then "Analyse next" opens a new
  analysis with that brief filled in.
