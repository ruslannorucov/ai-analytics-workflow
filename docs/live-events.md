# Live run events (Phase 5)

A run executes in the background; the browser follows it over Server-Sent Events
(SSE) and answers the SQL approval with a normal POST.

```
Browser                                   FastAPI                               worker thread
  |  POST /runs {"question": ...}    -->   create run (pending)
  |  <-- 201 {id, status: pending}         executor.start(id)  ----------------> runner.start(id)
  |                                                                               agents run, RunRecorder
  |  GET /runs/{id}/events (SSE)     -->   reads app.run_events every 0.5 s  <--  writes app.run_events
  |  <-- event: run_started                                                       ...
  |  <-- event: awaiting_approval          (stream stays open, ": ping" every 15 s; run paused, no thread used)
  |  POST /runs/{id}/approval        -->   runner.accept_decision()  (checks, claims, approval_received)
  |  <-- 202 {status: running}             executor  -------------------------> runner.continue_run(id)
  |  <-- event: approval_received ... event: run_completed   (the server ends the stream)
```

## Why SSE, and why the database is the source

- SSE is one-way, server to browser, over plain HTTP. The browser's built-in
  `EventSource` reconnects by itself and sends `Last-Event-ID`. The only message the
  browser sends during a run (the approval) is an ordinary POST, so WebSockets are
  not needed.
- The stream reads `app.run_events`, the same table the recorder writes. A live run,
  a finished run (replay) and a reconnect are therefore the same code path, and
  what the UI shows is exactly what was recorded.
- Reading the table every `SSE_POLL_INTERVAL_SECONDS` (0.5 s) is simple and works
  with any number of API processes. Upgrade path if it ever matters: PostgreSQL
  `LISTEN/NOTIFY` to wake the stream instead of polling.

## Wire format

```
retry: 3000

event: node_completed
data: {"run_id": "...", "seq": 6, "event_type": "node_completed", "node_id": "orchestrator", "payload": {...}, "created_at": "..."}
id: 6
```

`id` is the event's `seq` within the run (1, 2, 3, ...). Reconnect from a position
with the `Last-Event-ID` header or `?after=<seq>`.

## Events

| Event | node_id | Payload |
|---|---|---|
| `run_started` | none | `question`, `model` |
| `node_started` | node | `label`, `attempt`, `input` |
| `log` | node | `level`, `message`; LLM calls add `model`, `input_tokens`, `output_tokens`, `duration_ms` |
| `awaiting_approval` | `sql_analysis` | `kind`, `attempt`, `max_attempts`, `approach`, `validation`, `queries` (guarded SQL) |
| `approval_received` | `sql_analysis` | `approved`, `feedback` |
| `node_completed` | node | `status` (`completed` or `needs_review`), `summary`, `tokens`, `output` |
| `node_failed` | node | `status` (`failed` or `rejected`), `error`, `summary`, `tokens`, `output` |
| `data_passed` | source node | `edge_id`, `source`, `target`, `label`, `summary` |
| `run_completed` | none | `status`, `error`, `duration_ms`, `total_tokens`; the stream ends after it |

## Background execution

`app/workflow/executor.py` (`RunExecutor`) runs workflows in a thread pool of
`MAX_CONCURRENT_RUNS` workers (default 2). Further runs wait with status `pending`
until a worker is free, which also limits LLM spending at any moment. A paused run
holds no thread.

Approving is split in two so the HTTP answer is honest and fast:
`accept_decision` checks that the run is paused in this process, claims it under a
lock (a second approval gets 409) and records `approval_received`; `continue_run`
then does the slow work in a worker.

## Server restarts

Paused runs live in the process memory (`InMemorySaver`). At startup the API marks
every run left `pending`, `running` or `awaiting_approval` as `failed` with
`node_failed` / `run_completed` events, so no browser waits forever. This assumes
one API process; a database checkpointer would remove the limitation later.

## Try it

From `backend/`, with the API running (`uvicorn app.main:app`):

```
python scripts/follow_run.py "Analyze why customer delivery delays increased during the last three months."
python scripts/follow_run.py --run-id <uuid>          # watch or replay a run
curl -N http://127.0.0.1:8000/runs/<uuid>/events      # the raw stream (curl.exe on Windows)
```

Or in http://127.0.0.1:8000/docs: `POST /runs`, then `POST /runs/{id}/approval`.
