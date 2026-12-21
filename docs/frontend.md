# Web interface (Phase 6)

A chat for the question and the answer, with the agents' work visible next to it.
Built with React and React Flow; it talks only to the FastAPI backend.

```
+--------------+-------------------------------+--------------------------+
| Sidebar      | Chat                          | Detail panel (closable)  |
| New question | question                      | Workflow | SQL | Report  |
| run history  | status line (agent icons)     |  React Flow graph        |
|  (replay)    | SQL approval card             |  selected step details   |
| data sources | answer + Open report          |  SQL attempts, guard     |
|              | Ask next suggestions          |  full report             |
|              | message box (+ Excel/CSV soon)|                          |
+--------------+-------------------------------+--------------------------+
```

On a phone the sidebar opens from the menu button and the panel opens full screen
from the chat ("Workflow", "Open report").

## How the browser talks to the backend

```
Browser (React)                         Vite dev server              FastAPI
  fetch /api/workflow       ------->    proxy /api -> :8000  ----->  GET /workflow
  fetch /api/datasets       ------->                         ----->  GET /datasets
  fetch /api/runs           ------->                         ----->  GET /runs
  POST  /api/runs           ------->                         ----->  POST /runs
  EventSource /api/runs/{id}/events ->                       ----->  GET /runs/{id}/events (SSE)
  POST  /api/runs/{id}/approval ---->                         ----->  POST /runs/{id}/approval
```

The Vite proxy makes the browser see one origin, so the backend needs no CORS
setup during development. `src/api/client.js` is the only file that knows URLs.

## Where every state comes from

The rule of the project: the picture must reflect real execution. So:

| On screen | Comes from |
|---|---|
| Nodes, edges, edge labels, the "Your review" checkpoint | `GET /workflow` (structure only, no states) |
| Node state (waiting, working, needs you, done, failed, skipped) | `node_started`, `awaiting_approval`, `approval_received`, `node_completed`, `node_failed`, `node_skipped` |
| Skipped node (grey, dashed tile, with the reason) | `node_skipped`: the plan's route leaves the agent out, or the run ended before it |
| A node's line ("Writing SQL (attempt 1 of 3)") | its latest `log` event |
| Moving edge (blue dashes) | `data_passed` for that edge while the target node works |
| Green edge | `data_passed` and the target node finished |
| Plan or SQL approval card ("Start analysis" / "Approve and run") | the last `awaiting_approval` without an `approval_received`; its `kind` picks the card |
| Answer, findings, hypotheses, key numbers | `node_completed` of the Insight and SQL agents |
| Data quality section of the Report tab, "Data quality: N problems" in the answer | `node_completed` of the Data Quality Agent |
| "Not possible yet: ..." above the answer and in the Report tab | `capability_gaps` in the Orchestrator's `node_completed` output |
| Run status, duration, tokens | `run_started`, `run_completed` |

`src/state/runState.js` turns the event list into that state with a pure function
`applyEvent(state, event)`, applied to every event in order (like a reducer, or a
running total in SQL). Nothing depends on timers. The same function serves:

- a live run (events arrive one by one over SSE),
- a reconnect (the browser's `EventSource` sends `Last-Event-ID`; events already
  applied are skipped by their `seq`),
- a past run from the history (the stream replays all recorded events at once),
- "Replay run": the recorded events are fed in again one by one, with the pauses
  shortened (150-900 ms), so a run that took minutes plays in seconds.

Approving or rejecting the SQL sends a POST, but the card stays until the
`approval_received` event comes back: the screen never runs ahead of the backend.

## Files

```
frontend/
  index.html            page shell; applies the saved theme before the first paint
  vite.config.js        dev server, /api proxy to FastAPI, test settings
  src/
    main.jsx            mounts <App/>
    App.jsx             layout and app state: open run, panel, tab, theme, history
    styles.css          all styles; colours per theme as CSS variables
    api/
      client.js         fetch wrappers for every endpoint
      useRunStream.js   one run: record + SSE events (EventSource)
    state/
      runState.js       events -> screen state (+ selectors), tested
      runState.test.js  tests with the events of a real recorded run
      useReplay.js      replays recorded events
      useTheme.js       light/dark, remembered in localStorage
      usePanelWidth.js  width of the right panel, remembered in localStorage
      workflow.js       workflow nodes in display order
    components/
      Sidebar.jsx       new question, history, data sources
      Header.jsx        title, theme switch, panel toggle
      Conversation.jsx  the chat: status line, decisions, final answer
      ApprovalCard.jsx  SQL review in the chat
      Composer.jsx      message box, "+" menu (Excel/CSV: not active yet)
      DetailPanel.jsx   the three tabs
      PanelResizer.jsx  the panel's left edge: drag (or arrow keys) to resize
      WorkflowTab.jsx   React Flow graph + selected step details
      SqlTab.jsx        guard checks, attempts, SQL that ran
      ReportTab.jsx     full report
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
- `InsightReport.follow_up_questions` (up to 3): the "Ask next" buttons. Older runs
  have none, and the UI simply shows no suggestions for them.

## Resizable panel and PDF download

- **Panel width.** On a desktop the left edge of the Workflow / SQL / Report panel
  can be dragged. While dragging, only the panel's CSS variable `--panel-w`
  changes (no React render per mouse move); the final width goes into React
  state and `localStorage`, so it is kept after a reload. Limits: the panel is
  at least 340 px and the chat keeps at least 360 px; in a smaller window the
  panel gives way first. Arrow keys resize it from the keyboard, a double-click
  resets it to 460 px. The workflow graph is fitted again whenever its box
  changes width, so a wider panel shows larger nodes. On a phone the panel is
  full screen and has no resize edge.
- **PDF.** "Download PDF" in the chat answer and "PDF" in the Report tab are
  plain links to `GET /api/runs/{id}/report.pdf`; the browser downloads the file
  the backend builds (see [api.md](api.md#report-pdf)).

## Dataset picker (M1)

**Data sources** in the sidebar lists the datasets of `GET /datasets`, each with
its connection state from `GET /health` (`dataset_<id>`). The selected one
(remembered in the browser, `src/state/useDataset.js`) is sent with every new
question; the welcome screen shows its description and sample questions, and the
message box says which data it asks about. Opening a past run selects that run's
dataset, so a follow-up question asks about the same data. History rows show the
dataset of each run. See [datasets.md](datasets.md).

## Not yet (placeholders only)

- Excel / CSV upload (the "+" menu and the sidebar show it as "soon").
- Charts in the report.
- Several conversations in one chat: today each question is its own run.
