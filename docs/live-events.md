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
| `awaiting_approval` | `orchestrator` | `kind` = `plan_approval`, `attempt`, `max_attempts`, `plan` (objective, steps, required_views, assumptions), `route`, `cannot_do` |
| `awaiting_approval` | `sql_analysis` | `kind` = `sql_approval`, `attempt`, `max_attempts`, `approach`, `validation`, `queries` (guarded SQL) |
| `approval_received` | `orchestrator` or `sql_analysis` | `approved`, `feedback` |
| `node_completed` | node | `status` (`completed` or `needs_review`), `summary`, `tokens`, `output`; a step kept from an earlier run also has `reused_from` (that run's id), `input`, `approved` and 0 tokens |
| `node_failed` | node | `status` (`failed`, `rejected` or `cancelled`), `error`, `summary`, `tokens`, `output` |
| `node_skipped` | node | `label`, `status` (`skipped`), `summary` (why: not in the plan's route, or the run ended before it) |
| `data_passed` | source node | `edge_id`, `source`, `target`, `label`, `summary` |
| `cancel_requested` | none | empty: someone pressed Stop on a working run; the step in progress still has to end |
| `run_completed` | none | `status`, `error`, `duration_ms`, `total_tokens`, `continue_from` (the step a run without a result can continue from, or null); the stream ends after it |

## Background execution

`app/workflow/executor.py` (`RunExecutor`) runs workflows in a thread pool of
`MAX_CONCURRENT_RUNS` workers (default 2). Further runs wait with status `pending`
until a worker is free, which also limits LLM spending at any moment. A paused run
holds no thread.

Approving is split in two so the HTTP answer is honest and fast:
`accept_decision` checks that the run is paused in this process, claims it under a
lock (a second approval gets 409) and records `approval_received`; `continue_run`
then does the slow work in a worker.

## Stopping a run

`POST /runs/{id}/cancel` ends a run with status `cancelled`. How fast depends on what
the run does at that moment:

| The run is | What happens |
|---|---|
| queued (`pending`) | Ends at once; its worker finds it cancelled and does nothing |
| waiting for approval | Ends at once (no thread works on it), also when it was paused before a restart |
| running SQL | The query is interrupted in the database, then the run ends (well under a second) |
| waiting for the LLM | The run ends at once, without waiting for the answer. The call cannot be taken back: it ends by itself in the background, its answer is dropped, and its tokens are added to the run when it returns, because the provider bills them |
| starting up (loading its tools) | Ends at once |

Python cannot safely kill a thread, so the stop is cooperative (`app/cancellation.py`):
each run has a `CancelToken`, a flag that is checked before every node, LLM call and
query. Slow work (an LLM call, a query, the start-up) goes through `token.wait_for(work)`:
the work runs in a thread of its own while the run waits for its result **or** for the
stop, whichever comes first. So the run never waits for a slow provider or a database
that is slow to react to the cancel. A stop raises `RunCancelledError`, which leaves the
graph; the runner then ends the run: the open step becomes `cancelled`, the steps after
it `skipped`. All of this is written in one transaction.

For a working run `cancel_requested` comes first, so the browser can say "Stopping"
because the backend said so, and `run_completed` with status `cancelled` ends the stream.
A stop that arrives when the last step has already finished comes too late: the run
completes normally.

## Continue from the failed step

LangGraph saves a checkpoint after every step. When a run fails or is stopped after
at least one agent finished, its checkpoints are kept and `run_completed` names the
step to continue from (`continue_from`). `POST /runs/{id}/retry` with
`{"from_failed_step": true}` then:

1. records a new run (history is append-only, the old run stays as it ended);
2. copies the state from the checkpoint before that step into the new run
   (`WorkflowRunner.copy_progress`);
3. records the finished steps again as `node_completed` with `reused_from`, so the
   workflow shows them as done and says where they come from;
4. starts the graph at the step that did not finish.

The kept steps cost no tokens and are not approved again: the plan or SQL is exactly
the one a person approved. A step that was stopped halfway starts from its beginning,
so SQL that was written but not finished is written, and approved, again.
The kept checkpoints are deleted when the next run of the analysis starts, or after 14
days (`CONTINUE_DAYS`, checked when the API starts). After that only "Run again" from the
start is left.

## Server restarts

Since M0 the API saves checkpoints in PostgreSQL (`app.checkpoints`, migration
006), so a run that waits for SQL approval survives a restart, a deploy or a
sleeping free instance. When the decision arrives, the new process rebuilds the
run's tools (LLM client, recorder, token budget) from the run history and
continues from the checkpoint; the browser sees the same events as without a
restart. Checkpoints are deleted when the run ends with a
result; those of a run that failed or was stopped are kept for a while (above).

At startup the API still marks runs left `pending` or `running` as `failed` with
`node_failed` / `run_completed` events (they were executing in the stopped
process), so no browser waits forever. This assumes one API process.

## Try it

From `backend/`, with the API running (`uvicorn app.main:app`):

```
python scripts/follow_run.py "Analyze why customer delivery delays increased during the last three months."
python scripts/follow_run.py --run-id <uuid>          # watch or replay a run
curl -N http://127.0.0.1:8000/runs/<uuid>/events      # the raw stream (curl.exe on Windows)
```

Or in http://127.0.0.1:8000/docs: `POST /runs`, then `POST /runs/{id}/approval`.
