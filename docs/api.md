# Backend API (Phase 3)

The FastAPI application is the single entry point of the backend. The browser
(Phase 6) talks only to it; it talks to the databases and, from Phase 4, to the
agents.

```
backend/app/
  main.py            create_app(): settings, logging, shared objects, routers
  config.py          Settings (pydantic-settings), read once from the environment
  logging_config.py  log format and levels
  api/               HTTP layer: routers, request/response schemas, errors
    health.py        GET /health
    auth.py          /auth: session, login, logout, setup, password, one-time links (M2)
    users.py         /users: who has access (owners only) (M2)
    audit.py         /audit: the activity log (owners only)
    teams.py         /teams: who shares work, and with which data (owners only)
    deps.py          shared objects, every permission check, and the entry in the activity log
    datasets.py      GET /datasets, and its personal columns for owners
    dashboards.py    GET, POST /dashboards, GET, PATCH, DELETE /dashboards/{id},
                     POST /dashboards/{id}/cards, DELETE /dashboards/{id}/cards/{card_id},
                     GET /dashboards/{id}/results,
                     POST, GET, DELETE /dashboards/{id}/plan, POST .../plan/build,
                     POST .../plan/items/{item_id}/retry (from a brief),
                     GET, PUT /dashboards/{id}/filters, POST /dashboards/{id}/filtered,
                     POST /dashboards/period, /dashboards/{id}/refresh, /dashboards/{id}/insights,
                     GET and POST /dashboards/{id}/messages (its chat) (M1)
    workflow.py      GET /workflow
    analyses.py      POST /analyses, GET /analyses, GET /analyses/{id}, DELETE /analyses/{id} (M1),
                     GET and POST /analyses/{id}/messages (the analysis chat, M1 PR 5)
    runs.py          POST /runs, GET /runs, GET /runs/{id}, POST /runs/{id}/approval
    reports.py       GET, PUT, DELETE /runs/{id}/report/charts, POST .../undo (chart edits, M1 PR 7b),
                     GET /runs/{id}/report.{pdf,pptx,xlsx}
    events.py        GET /runs/{id}/events (SSE, Phase 5)
  auth/              users, passwords, sessions, invitations (M2)
  teams/             whose rows and data sources a request may see (teams.md)
  audit/             the activity log: which request is which action, and the table (activity-log.md)
  workflow/          workflow definition, LangGraph graph, runner, background executor
  models/            statuses, node ids and structured agent outputs
  chat/              Analyst Chat Agent: the chat of an analysis (M1 PR 5)
  dashboards/        dashboards built from results of analyses: cards, placement, chat (M1)
  history/           run history in the app schema (RunRepository, role app_writer)
  reports/           a run's report: chart edits and the PDF file (ReportLab, embedded Noto Sans fonts)
  datasource/        Data Source Layer (Phase 2, role analytics_reader)
```

Layers only call downwards: `api` -> `workflow` / `history` / `datasource`.
Nothing below `api` knows about HTTP.

## Run it

From `backend/`, with `backend/.env` filled in (see `.env.example`):

```
pip install -r requirements-dev.txt
uvicorn app.main:app --reload
```

Open http://127.0.0.1:8000/docs: FastAPI generates interactive documentation
from the code, where every endpoint can be tried from the browser.

## Endpoints

Everything except `/health` and `/auth` needs a login: without one the answer is 401, and 403 when the
role is not enough. "Needs the role Member" also includes an owner. See [logins.md](logins.md).

| Method and path | What it does | Status codes |
|---|---|---|
| `GET /health` | Checks every dataset (`dataset_<id>`: a real guarded query as `analytics_reader` in its schema) and the run history (a read of `app.runs` as `app_writer`). | 200 ok, 503 degraded |
| `GET /auth/session` | Who is logged in (`user` or null), what they may do (`can_view`, `can_work`, `can_manage`), whether this server has logins (`login`) and its first owner (`setup`: `done`, `needed` or `no_code`). | 200 |
| `POST /auth/login` | `{"email": "...", "password": "..."}`. Sets the session cookie. | 200, 401, 429 too many wrong passwords |
| `POST /auth/logout` | Ends this session. | 204 |
| `POST /auth/setup` | The first owner: `{"code": "...", "email": "...", "name": "...", "password": "..."}`, with the `SETUP_CODE` of the server. Logs in. | 201, 401, 422, 429 |
| `POST /auth/password` | A new password of your own: `{"current": "...", "password": "..."}`. Ends your other sessions. | 200, 401, 422, 429 |
| `POST /auth/link` | Whose one-time link this is: `{"token": "..."}`. | 200, 404 used or too old |
| `POST /auth/link/accept` | Uses the link: `{"token": "...", "password": "..."}`. Logs in. | 200, 404, 422 |
| `GET /users` | Everybody with access. Owners only, like the next three. | 200, 401, 403 |
| `POST /users` | Invites a person: `{"email": "...", "name": "...", "role": "member"}`. Returns `user` and, only this time, the `token` of the link. | 201, 409, 422 |
| `PATCH /users/{id}` | `{"name": "...", "role": "viewer", "active": false}`, every field optional. | 200, 404, 409 the last owner, 422 |
| `POST /users/{id}/link` | A new link (forgotten password, lost invitation); the earlier one stops working. | 201, 404, 409 switched off |
| `GET /teams` | The [teams](teams.md) with their data sources (`datasets`; null: all) and the number of people, and every data source of the server. Owners only. | 200, 401, 403 |
| `POST /teams`, `PUT /teams/{id}` | Makes a team or changes it: `name` and `datasets`. Owners only. Who is in a team: `team_id` of `POST /users` and `PATCH /users/{id}`. | 201 or 200, 401, 403, 404, 409 the name is taken, 422 unknown data source |
| `GET /audit` | The [activity log](activity-log.md), newest first: `items` and `more`. Filters: `since`, `until` (with a time zone), `user_id`, `area`, `text`; `limit`, and `before_id` for the next page. Owners only. | 200, 401, 403, 422 |
| `GET /audit/export.xlsx` | The entries of the same filters as an Excel file, the newest 20,000 at most; `time_zone` for its times. Owners only. | 200, 401, 403, 422 |
| `GET /datasets` | The datasets a question can be asked about, with sample questions, and the default. From the templates only. See [datasets.md](datasets.md). | 200 |
| `GET /datasets/personal-data` | Per dataset: the hidden columns (`hidden`), and those that look like personal data and nobody decided about (`suspicious`: `column`, `kind`, `found_in`). Names of columns, never values. Owners only. See [datasets.md](datasets.md#personal-data). | 200, 401, 403 |
| `GET /dashboards` | The dashboards, last changed first: `id`, `title`, `card_count`, `updated_at`. See [dashboards.md](dashboards.md). | 200 |
| `POST /dashboards` | A new dashboard: `{"title": "Branch sales"}`, optionally with its first `card` (as below). Needs the role Member. | 201, 401, 404, 409, 422 |
| `GET /dashboards/{id}` | The dashboard with its cards in page order. A card has its `size` (`number`, `wide`, `half`), the chart or metric, the SQL with its rows, its data source and the analysis it came from. Reads only stored copies. | 200, 404 |
| `PATCH /dashboards/{id}` | A save of the Edit mode, all of it or nothing: `{"title": "...", "cards": [{"id": "...", "chart": {...}, "brief": "..."}, {"id": "...", "title": "..."}], "remove": ["card id"]}`. Every field is optional: `chart` is for a chart card, `title` for a number card. Returns the dashboard. Needs the role Member. | 200, 401, 404 no such dashboard or card, 422 empty name or a chart its rows cannot draw |
| `GET /dashboards/{id}/results?analysis_id=` | What can be added: per finished run its analysis, data source, day, `charts` and key `numbers`, each with `added` (already on this dashboard). Without rows. The newest 200 runs; `more` says that there are older ones. `analysis_id`: only the runs of this analysis. | 200, 404 |
| `POST /dashboards/{id}/plan` | Plans the dashboard from a brief (one LLM call): `{"brief": "...", "name_it": false}`. Nothing starts. Returns the plan: `status` (`proposed`, `building`, `done`, `failed` with `error`), `items` (`kind` `existing` or `new`, `title`, `brief`, `status`, `run_status`, ...) and `missing`. Needs the role Member. | 201, 401, 404, 409 one is being built, 422 |
| `GET /dashboards/{id}/plan` | The plan and how far each item is, or `null`. The page asks every 3 seconds while it is built. | 200, 404 |
| `POST /dashboards/{id}/plan/build` | The yes: `{"items": [1, 3]}`. Adds the existing results and starts the first new analysis; the others follow. Their SQL is approved as always. Needs the role Member. | 200, 401, 404, 409, 422 |
| `POST /dashboards/{id}/plan/items/{item_id}/retry` | "Try again" of a failed item. Needs the role Member. | 200, 401, 404, 409 |
| `DELETE /dashboards/{id}/plan` | Forgets the plan and stops the analysis that runs for it. The cards stay. Needs the role Member. | 204, 401, 404 |
| `DELETE /dashboards/{id}` | Hides it from the list. The analyses stay. Needs the role Member. | 204, 401, 404 |
| `POST /dashboards/{id}/cards` | Copies a result of a finished run: `{"run_id": "...", "chart": {...}}` or `{"run_id": "...", "metric": "q1_net_sales"}`. Needs the role Member. | 201, 401, 404, 409 already there, full or not finished, 422 |
| `POST /dashboards/period` | How the period of a result would move, before it is added. Body: like a new card. | 200, 404, 409, 422 |
| `POST /dashboards/{id}/refresh?force=` | New numbers for the cards that are due, without AI. Returns the dashboard. `force=true` (all rolling cards now) needs the role Member. | 200, 401, 403, 404 |
| `POST /dashboards/{id}/insights?force=` | One LLM call for the cards whose numbers or brief changed. Returns `dashboard`, and `error` when it did not work. `force=true` needs the role Member. | 200, 401, 403, 404 |
| `GET /dashboards/{id}/filters` | What it can be filtered by: `fields` with their values, and which cards each fits, the cards the date fits, the first and last day of their data, and what a click on each chart means. | 200, 404 |
| `POST /dashboards/{id}/filtered` | The dashboard with these filters in place of the saved ones: `{"filters": {"date": {"preset": "last_month"}, "fields": [{"field": "branch", "values": ["Khatai"]}]}, "cards": {"card id": {...}}, "click": ...}`. A date is `{"preset": "last_month"}`, `{"last": 4, "unit": "week"}` or `{"start": "2026-09-01", "end": "2026-09-30"}`. Stores nothing, no AI. Each card says in `filtered` what was applied and what was `skipped`, with the reason. | 200, 404, 422 |
| `PUT /dashboards/{id}/filters` | Keeps `filters` and `cards` (as above) for everybody and calculates the cards again. Returns the dashboard. Needs the role Member. | 200, 401, 404, 422 |
| `DELETE /dashboards/{id}/cards/{card_id}` | Takes a card off. Needs the role Member. | 204, 401, 404 |
| `GET /dashboards/{id}/messages` | The chat of the dashboard, oldest first (`items`, the same shape as the chat of an analysis). | 200, 404 |
| `POST /dashboards/{id}/messages` | Asks about the dashboard (one LLM call). Body: `{"text": "...", "edit_of": null}`. Returns the question and the answer, whose `kind` is `answer`, `clarification`, `offer` (`details.title`, `brief`, `dataset`, `dataset_name`: nothing has started), `new_analysis` (you said yes: `details.analysis_id`) or `error`. `details.sources` lists the cards and analyses it rests on. Needs the role Member. | 201, 401, 404, 409 empty dashboard or not the newest question, 422 |
| `POST /dashboards/{id}/messages/{message_id}/accept` | The "Start new analysis" button of an `offer`, without an LLM call. The analysis waits for the approval of its plan. Needs the role Member. | 201, 401, 404, 409 taken already, or its data source was removed |
| `POST /dashboards/{id}/messages/{message_id}/retry` | "Try again" under the newest `error`. Returns only the new answer. Needs the role Member. | 201, 401, 404, 409 |
| `GET /workflow` | The workflow graph: nodes (agents), edges (what travels between them), entry node, start nodes, human checkpoints inside a node (the plan review and the SQL review) and `only_for` (the Excel Agent runs only for uploaded files). No states. | 200 |
| `POST /analyses` | Starts an analysis (M1): records it with its first run and starts the run in the background. Body: `{"brief": "...", "model": null, "dataset": null, "dashboard_id": null}`; the brief is a question or a few sentences of requirements, `dashboard_id` the dashboard its results are meant for. Returns the analysis with `run` (status `pending`) and a `Location` header. The run first shows its plan for approval. | 201, 404 no such dashboard, 422 invalid input, 503 database down |
| `GET /analyses?limit=20&offset=0` | Most recently active analyses first, each with `run_count` and its `status`: the status of its newest result, whatever happened in the chat after it; that of the latest run while one works or when there is no result yet. `not_possible` says the data could not answer the question. `last_problem` (`failed`, `cancelled`, `rejected`, `not_possible` or null) says how the latest run ended when it came after the result and has none itself. | 200 |
| `PATCH /analyses/{id}` | Renames an analysis. Body: `{"title": "..."}`. The brief does not change. Needs the role Member. | 200, 401, 404, 422 empty or too long |
| `PUT /analyses/{id}/brief` | Changes the brief and plans again: records a new run (`trigger: initial`) with the new brief, whose plan waits for approval. Earlier runs keep the question they answered. The title follows the brief unless somebody renamed the analysis. Body: `{"brief": "..."}`. Needs the role Member. | 201 the run, 401, 404, 409 a run still working, 422 |
| `GET /analyses/{id}` | One analysis with all its runs (`runs`, oldest first) and the `dashboards` that show a result of it (`id`, `title`). | 200, 404 |
| `GET /analyses/{id}/messages` | The chat of the analysis, oldest first (`items`). Each message has `role` (`user` or `assistant`), `kind` (`question`, `answer`, `clarification`, `offer`, `calculation`, `chart_edit`, `final_report`, `new_analysis` or `error`), `content`, `run_id` (calculations and chart edits), `details` and `total_tokens`. | 200, 404 |
| `POST /analyses/{id}/messages` | Asks the Analyst Chat Agent (one LLM call, a few seconds). Body: `{"text": "...", "run_id": "..."}` (`run_id` optional: the result tab open on screen, what "this chart" means; `edit_of` optional: the id of the newest question, which this text replaces). Returns the recorded question and answer (`items`). An edited question is a new message with `details.edit_of`; the old one stays recorded, and the agent no longer reads it. An `offer` answer proposes a calculation (`details.task`, `details.title`) and starts nothing. A `calculation` answer started a new run of the analysis (`trigger: chat`): follow it at `/runs/{run_id}/events` and approve its SQL; `details.offer` names the offer it carries out, if any. A `chart_edit` answer saved a new chart version of a report (`details.run_id`, `details.version`; reload `/runs/{run_id}/report/charts`) or says why not (`details.error`). A `final_report` answer combined the results (`details.version`, `details.headline`; read it with `GET /analyses/{id}/final-report`). A `new_analysis` answer has a ready brief in `details.brief`. See [agents.md](agents.md#analyst-chat-agent-m1-pr-5). Needs the role Member like `POST /analyses`. | 201, 401, 404, 409 a run of the analysis still working or the question cannot be edited, 422 empty or too long |
| `POST /analyses/{id}/messages/{message_id}/accept` | The "Calculate" button of an `offer`: starts the offered calculation without an LLM call. Returns the user's yes and the `calculation` answer. Needs the role Member. | 201, 401, 404, 409 a run still working or the offer was taken already |
| `POST /analyses/{id}/messages/{message_id}/retry` | "Try again" under an `error`: answers the question behind it again. Only the newest message can be tried again. Body: `{"run_id": null}` as above. Returns only the new answer: the question is not recorded twice and the error stays. Needs the role Member. | 201, 401, 404, 409 a run still working, or not the newest error |
| `GET /analyses/{id}/final-report` | The newest final report: `version`, `source` (`button` or `chat`), `model`, `content` (the Report Agent's `headline`, `summary`, `takeaways` with the calculations they rest on, `recommendations`, `next_questions` and the `number_check` of each), `sections` (one per result: `run_id`, `seq`, `question`, `status`, its `report`, `analysis`, `plan` and `quality` as they are now; charts from `/runs/{run_id}/report/charts`) and `new_results` (results newer than this version). See [agents.md](agents.md#report-agent-the-final-report-m1-pr-7d). | 200, 404 none yet |
| `POST /analyses/{id}/final-report` | The "Combine results" button: the Report Agent writes a new version (one LLM call). Returns the request and the `final_report` answer as chat messages. Needs the role Member. | 201, 401, 404, 409 a run still working or fewer than two results |
| `GET /analyses/{id}/final-report.{format}` | The newest final report as a `pdf`, `pptx` or `xlsx` file, each result as it is now. No LLM call. | 200, 404 none yet, 422 another format |
| `DELETE /analyses/{id}` | Removes the analysis and its runs from the history (hidden, like `DELETE /runs/{id}`). | 204, 404, 409 a run still working |
| `POST /runs` | Records a new run and starts it in the background. The run gets an analysis of its own, with the question as the brief (same as `POST /analyses`). Body: `{"question": "...", "model": null, "dataset": null}` (empty = the default). An unknown model or dataset is a 422. Returns the run with status `pending` and a `Location` header at once. | 201, 422 invalid input, 503 database down |
| `GET /runs?limit=20&offset=0` | Most recent runs first (limit 1 to 100). | 200 |
| `GET /runs/{id}` | One run with its steps (`steps` fills as agents run). | 200, 404, 422 not a UUID |
| `GET /runs/{id}/events` | Live events of the run over SSE, from the start (or after `Last-Event-ID` / `?after=`) to `run_completed`. A finished run is replayed. See [live-events.md](live-events.md). | 200 `text/event-stream`, 404 |
| `GET /runs/{id}/report.{format}` | The run's report as a file, with the edited charts: `pdf`, `pptx` (PowerPoint) or `xlsx` (Excel). See "Report exports" below. | 200, 404, 409 no report, 422 another format |
| `GET /runs/{id}/report/charts` | The charts the report shows (`charts`), the agents' charts (`original`) and the saved edit shown (`version`, 0 = none). See "Report chart edits" below. | 200, 404, 409 no report |
| `PUT /runs/{id}/report/charts` | Saves edited charts as a new version. Body: `{"charts": [...], "base_version": 0, "source": "panel"}`, at most 4 charts. Needs the role Member. | 200, 401, 404, 409 no report or changed since `base_version`, 422 a chart cannot be drawn (reason in `detail`) |
| `POST /runs/{id}/report/charts/undo` | Back to the version before the newest one. Needs the role Member. | 200, 401, 404, 409 |
| `DELETE /runs/{id}/report/charts` | Back to the agents' charts (every saved version is removed). Needs the role Member. | 200, 401, 404, 409 |
| `GET /capability-gaps?limit=50&offset=0` | The "I can't do this" log: parts of questions the platform could not do (`kind`: `capability`, `data` or `not_allowed`), with the run's question and dataset, most recent first (limit 1 to 200). Runs removed from the history are left out. See [agents.md](agents.md#i-cant-do-this-log). | 200 |
| `POST /uploads?filename=Sales.xlsx&name=` | Uploads an Excel (`.xlsx`, `.xlsm`) or CSV (`.csv`, `.txt`) file (M1 PR 6). The body is the file's bytes (`application/octet-stream`), not a form. The file is read, its personal data is masked and its sheets are stored as tables; the original file is not kept. Returns the upload with its `profile` (tables, columns with type and period, masked columns) and a `Location` header. Its `id` (`file_...`) is the `dataset` of an analysis. See [datasets.md](datasets.md#uploaded-files-m1-pr-6). Needs the role Member. | 201, 401, 413 larger than `UPLOAD_MAX_BYTES`, 422 empty or unreadable (the reason is in `detail`) |
| `GET /uploads?limit=50` | Uploaded files, newest first (never their data). | 200 |
| `GET /uploads/{id}` | One upload with its profile. | 200, 404 |
| `DELETE /uploads/{id}` | Removes the file from the list; analyses about it keep their results but cannot calculate again. Needs the role Member. | 204, 401, 404 |
| `POST /runs/{id}/approval` | Answers the approval the run waits for: its plan (`kind: plan_approval`) or its SQL (`sql_approval`). Body: `{"approved": true}` or `{"approved": false, "feedback": "..."}` (feedback = plan again / write new SQL with it; no feedback = reject and stop). The run continues in the background. | 202, 404, 409 not awaiting approval, 422 |
| `POST /runs/{id}/cancel` | Stops a run. A queued or waiting run is `cancelled` in the answer; a working one is still `running` and ends a moment later (see [live-events.md](live-events.md#stopping-a-run)). Asking twice is fine. Needs the role Member. | 202, 401, 404, 409 already ended |
| `POST /runs/{id}/retry` | Runs an ended run again, with or without a result: a new run of the same analysis with the same task and the same approvals. The old run stays. Optional body: `{"from_failed_step": true}` keeps the finished steps of a run without a result and starts at the step that did not finish (see [live-events.md](live-events.md#continue-from-the-failed-step)). A chat calculation is announced in the chat. Needs the role Member. | 201 with `Location`, 401, 404, 409 another run still working, or nothing to continue from |

Errors always have the shape `{"detail": "..."}` and never contain SQL,
connection URLs or stack traces; those go to the server log only.

`POST /runs` starts the agents of Phase 4 ([agents.md](agents.md)) in a background
thread; Phase 5 added the live events and the approval endpoint
([live-events.md](live-events.md)). `scripts/run_question.py` still runs the agents
without the API.

## Settings

`app/config.py` defines one `Settings` class. pydantic-settings reads each field
from the environment variable with the same name in upper case, falling back to
`backend/.env`, converts it to the declared type and validates it. The API does
not start with a missing or invalid value, and the error names the variable
without showing any secret.

| Variable | Default | Meaning |
|---|---|---|
| `ANALYTICS_DATABASE_URL` | required | Read-only role for the agents (Data Source Layer). |
| `APP_DATABASE_URL` | required | Writer role for run history (schema `app`). |
| `DATASETS`, `DEFAULT_DATASET` | every template, `restaurant` | Datasets the server offers. See [datasets.md](datasets.md). |
| `DATASETS_DIR`, `CONNECTIONS__<NAME>` | none | More templates, and more databases. See [datasets.md](datasets.md#settings). |
| `SQL_MAX_ROWS`, `SQL_TIMEOUT_SECONDS` | `1000`, `30` | Query limits (also for uploaded files). |
| `UPLOAD_MAX_BYTES` | `10485760` (10 MB) | Largest file `POST /uploads` accepts. |
| `PLAN_APPROVAL` | `true` | A new analysis shows its plan and waits for approval before any SQL is written (M1). Runs started from the analysis chat skip it. |
| `PLAN_MAX_ATTEMPTS` | `3` | Plans per analysis (each change request writes one more). |
| `SQL_APPROVAL_MODE` | `always` | Human approval of generated SQL (Phase 4). |
| `SQL_MAX_ATTEMPTS` | `3` | SQL generations per run (guard errors, rejections with feedback, failed queries). |
| `LLM_PROVIDER`, `LLM_MODEL` | `google_genai`, `gemini-flash-latest` | Default model of a run. |
| `LLM_ALLOWED_MODELS` | only `LLM_MODEL` | Comma-separated models `POST /runs` accepts in `model`. |
| `GEMINI_API_KEY` | none | LLM key (Phase 4). |
| `LLM_BASE_URL`, `LLM_API_KEY`, `LLM_ANSWER_FORMAT`, `LLM_EXTRA_BODY`, `LLM_CA_FILE` | none | A model of your own, with `LLM_PROVIDER=openai_format`. See [models.md](models.md). |
| `LLM_MAX_TOKENS_PER_RUN`, `LLM_DAILY_TOKEN_LIMIT` | `50000`, `500000` | Budget guard (Phase 4). |
| `LLM_PRICES` | see `app/llm/pricing.py` | JSON, USD per 1M tokens `[input, output]` per model, for `cost_estimate_usd`. A model without a price gets no estimate. |
| `LLM_TEMPERATURE`, `LLM_MAX_OUTPUT_TOKENS` | `0`, `8192` | Per call; output includes thinking tokens. |
| `LLM_THINKING_BUDGET` | `1024` | Gemini thinking tokens per call (`0` off where allowed, `-1` model decides). |
| `LLM_TIMEOUT_SECONDS`, `LLM_MAX_RETRIES` | `180`, `4` | Provider call timeout and retries on 429/503. |
| `LLM_FALLBACK_MODELS` | the other models of `LLM_ALLOWED_MODELS` | Models a call moves to when a model is overloaded (503) or out of quota (429); `none` turns it off. See [agents.md](agents.md#llm-layer-and-budget-guard). |
| `LLM_RETRIES_BEFORE_FALLBACK` | `1` | Retries on a model that has a fallback before the switch. |
| `ACCESS_MODE` | `private` | Who may look without a login: `private`, `public_view` or `open`. See [logins.md](logins.md). |
| `SETUP_CODE` | none | Creates the first owner. Its old name `DEMO_ACCESS_CODE` works too. |
| `SESSION_IDLE_HOURS`, `SESSION_MAX_HOURS` | `168`, `720` | A browser is logged out after 7 days without use, and after 30 days in any case. |
| `AUDIT_KEEP_MONTHS` | empty | The nightly job removes older entries of the [activity log](activity-log.md); 12 at least. Empty: they are kept for ever. |
| `CLIENT_IP_HEADER` | none | Header with the visitor's address, set by the proxy (`CF-Connecting-IP` on Render). |
| `LOG_LEVEL` | `INFO` | `DEBUG`, `INFO`, `WARNING` or `ERROR`. |
| `LOG_FORMAT` | `text` | `json` writes one JSON object per line (time, level, logger, message, `run_id`, exception); set on Render. |
| `MAX_QUESTION_LENGTH` | `2000` | Longest question `POST /runs` accepts. |
| `MAX_CONCURRENT_RUNS` | `2` | Runs executing at once (worker threads); more wait as `pending`. |
| `SSE_POLL_INTERVAL_SECONDS` | `0.5` | How often a live stream reads new events. |

## Structured agent outputs

`app/models/agent_outputs.py` defines what each agent returns (roadmap addition B).
Every agent returns the same envelope with a typed payload:

| Field | Type | Meaning |
|---|---|---|
| `agent` | node id | Fixed per output type. |
| `status` | `completed`, `needs_review`, `failed` | Not free text: anything else fails validation. |
| `summary` | text | One or two sentences for the workflow UI. |
| `next_action` | `continue`, `retry`, `await_human`, `stop` | What the workflow does next. |
| `error` | text | Required when `status` is `failed`. |
| `payload` | per agent | Required unless `status` is `failed`. |

Errors users see (run `error`, step `error`, `/health` details) never contain
exception names, stack traces, host names or provider answers (`app/public_errors.py`).
Messages written for users (SQL guard refusals, query errors, budget and quota
limits) are shown as they are; anything else becomes "... internal error (ref
3f9a1c2b)." and the server log has the full error under `[ref 3f9a1c2b]`.

| Agent | Output | Payload |
|---|---|---|
| Orchestrator | `OrchestratorOutput` | `AnalysisPlan`: objective, ordered steps (each for `sql_analysis` or `insight`, with `depends_on`), views to read, assumptions. |
| SQL & Data Analysis | `SqlAnalysisOutput` | `SqlAnalysisResult`: executed queries (SQL after the guard, columns, row count, up to 10 sample rows), computed metrics, data notes. |
| Insight | `InsightOutput` | `InsightReport`: headline, answer, verified findings (each with evidence), hypotheses (rationale, how to verify, confidence), recommendations, limitations, up to 3 follow-up questions (shown as "Ask your analyst next" in the UI; they go to the analysis chat). |

Agents never pass raw DataFrames or full result sets: `QueryOutput.from_query_result`
keeps the row count, the columns and a few sample rows, with database values
(Decimal, dates, UUIDs) converted to JSON values. Unknown fields are rejected, so
a malformed LLM answer fails loudly instead of losing data.

## Run history

`app/history/repository.py` (`RunRepository`) is the only code that writes the
`app` schema, as the `app_writer` role. It cannot read company data, and it
cannot delete history (tests prove both).

```
create_analysis (= analysis + run 1) | create_run(analysis_id=...) (run 2, 3, ...)
create_run -> start_run -> [start_step -> (set_step_status) -> finish_step]* -> finish_run
append_event at every step (numbered 1, 2, 3, ... per run, for replay)
```

- An analysis (`app.analyses`, M1) is what the user asked for; its runs are the
  calculations made for it, numbered by `seq` (1 = from the brief). `trigger`
  says why a run started: `initial`, `chat` (a question in the analysis chat that
  needs new numbers, PR 5) or `refresh` (not used: a dashboard refresh is no run). A run created without
  an analysis gets one of its own.
- The chat of an analysis (`app.analysis_messages`, PR 5) is numbered by `seq`
  per analysis; the analysis row is locked while a message is added, so two
  messages never take the same number. Chat answers record their tokens, and
  `tokens_used_today` counts them in the daily token limit.
- A node that runs again (e.g. SQL regenerated after a rejection) gets the next
  `attempt` number.
- `finish_step` adds the step's tokens to the run totals in the same transaction.
- Finished runs and steps cannot be changed again.
- Event numbers are assigned while the run row is locked, so two writers never
  take the same number.

## Tests

From `backend/`:

```
python -m pytest
```

| File | Needs the database | What it checks |
|---|---|---|
| `test_config.py` | no | Types, defaults, comma lists, secret-free errors |
| `test_models.py` | no | Statuses match the SQL CHECK constraints, agent output rules, workflow graph |
| `test_sql_guard.py` | no | SQL guard (Phase 2) |
| `test_run_history.py` | yes | Run lifecycle, attempts, token totals, event order, app_writer limits |
| `test_api.py` | yes (one test no) | Every endpoint, input validation, 404/422/503 |
| `test_chat.py` | yes | Analyst Chat Agent with a fake LLM: answer with number check, clarify, calculation run, new analysis suggestion, errors, busy analysis, token budget (M1 PR 5) |
| `test_postgres_datasource.py` | yes | Data Source Layer (Phase 2) |
| `test_llm.py`, `test_analysis.py`, `test_workflow.py` | see [agents.md](agents.md) | Agents (Phase 4) |
| `test_live_runs.py` | yes | Background runs, SSE stream (live, replay, reconnect), approval endpoint, double approvals, restart recovery (Phase 5) |
| `test_number_check.py` | no | Numbers in verified findings against their evidence (M0) |
| `test_evals.py`, `test_logging.py` | yes | Evaluation harness with a fake LLM, every reference query; JSON logs with run ids (M0) |
| `test_cancel.py` | yes | Stopping a run while queued, paused, in an LLM call and in SQL (PostgreSQL and DuckDB); running it again |
| `test_continue.py` | yes | Continuing from the failed step: which steps are kept, approvals, chat calculations, restarts, clean-up of old checkpoints |
| `test_dashboard_builder.py` | yes | A dashboard from a brief with a fake LLM: the plan, one analysis after another, failures, restart, the endpoints (M1) |
| `test_dashboard_filter_sql.py` | no | Dashboards: which SQL a filter fits, and what it becomes (M1) |
| `test_dashboard_filters.py` | yes | Dashboards: filters of the dashboard, of a card and by a click, saving them (M1) |
| `test_dashboards.py` | most | Dashboards: placement, copying a chart or number, mixed data sources, edits, what can be added, refusals, the endpoints (M1) |
| `test_dashboard_period.py` | no | Moving the dates of a stored SQL (M1) |
| `test_dashboard_refresh.py` | yes | The daily refresh and its insights with a fake LLM (M1) |
| `test_dashboard_chat.py` | yes | The chat of a dashboard with a fake LLM: its sources and number check, what it reads, no analysis without a yes, the data source of an offer, the endpoints (M1) |
| `test_checkpoints.py` | yes | Paused runs in PostgreSQL continue after a restart; migration 006 matches the library (M0) |

Database tests are skipped when the URLs are not configured. Test runs stay in
`app.runs` with questions starting with `[test]`.


## DELETE /runs/{id} (Phase 7)

Removes a finished run from the history: `204 No Content`. The run is hidden
(`app.runs.hidden_at`), not erased: it disappears from `GET /runs`,
`GET /runs/{id}` and its event stream (404), but still counts toward the daily
token budget, and the writer role keeps having no DELETE privilege. A run that is
still working answers `409`. It needs the role Member,
like asking a question.

## Report exports

The Export menu offers three files, each a snapshot of the report as it is now
(with edited charts), built from the run history only (no LLM call, no new query;
`app/reports/exports.py`):

| Format | What it holds | Built with |
|---|---|---|
| `pdf` | The report to read, share and print (below) | ReportLab |
| `pptx` | 16:9 slides in the same order: title, summary with key numbers, one slide per figure (the slide title is the chart's message; the chart is a native PowerPoint chart, editable there), findings, recommendations, possible causes, how it was made | python-pptx (`app/reports/slides.py`) |
| `xlsx` | Report sheet (the text), Metrics (values as numbers), one sheet per query with its rows as an Excel table and the report's figures for it as native Excel charts, SQL, Data quality, About | openpyxl (`app/reports/workbook.py`) |

The Excel data sheets hold the rows the run kept (up to 400 per query, the rows it
charted), not every row of a large result; each sheet says "first N of M rows" and
the SQL sheet has the query to get them all. Text that starts with `=`, `+`, `-` or
`@` is stored as text, never as a formula (no formula injection from the data).

A final report (`GET /analyses/{id}/final-report.{format}`) has the same three
formats: the Report Agent's summary, takeaways and recommendations first, then
each result (in PowerPoint after a divider slide; in Excel as `R1 ...`, `R2 ...`
sheets with a Result column in Metrics, SQL and Data quality), then the appendix.
Figures are numbered across the results.

### The PDF

`GET /runs/{id}/report.pdf` returns the Insight Agent's report as a file
(`Content-Disposition: attachment`, named `analytics-report-<date>-<run>.pdf`).
The layout follows the "answer first" convention of business reports (BLUF, the
pyramid principle; also how Power BI and Tableau exports lead with the summary
and the visuals), and the report on screen shows the same sections in the same
order:

1. **The report.** Title (the headline), the question as subtitle, data source
   and date; key numbers with what each one is; a short summary; up to 2 figures,
   each titled with its message, one sentence to read it by and a source line
   (query, rows shown); key findings with the metrics they were calculated from;
   recommendations; parts that were not possible; possible causes to check.
2. **Appendix "How this report was made"** on a new page, sections A, B, C ...:
   approach (objective, steps, assumptions), calculations (every metric with its
   value), data quality and limitations, the SQL queries with sample rows,
   questions to ask next, run details (data, run id, model, duration, tokens).

Charts are ReportLab vector graphics (`app/reports/charts.py`) drawn from the
stored query rows (see the Insight Agent in [agents.md](agents.md)); runs from
before charts get a chart suggested from their stored rows. Titles state the
message (IBCS "say"), value axes start at zero on round steps, a legend appears
only for 2-3 series, and colour is never the only cue (legend and axis labels;
palette checked for colour-blind separation). A chart's own colours
(`ChartSpec.colors`, set in the chat: one hue, shading by value, highlights,
positive/negative; see [agents.md](agents.md)) are drawn the same way in the PDF,
the PowerPoint deck (per-bar fills of the native chart) and the Excel workbook
(per-bar data points). The PDF carries its title, author
and subject as metadata.

- Built only from the recorded run history (`app/reports/content.py` reads the
  latest successful step of each agent). No LLM call, so a download costs no
  tokens, is open to every role, and always matches what the interface showed.
- A run without an Insight Agent result (still working, failed earlier, SQL
  rejected) answers `409` with the reason.
- Layout with ReportLab (`app/reports/pdf.py`), a pure Python PDF library: no
  browser or system packages in the Docker image. Answers can be in any
  language the agents answer in (Azerbaijani letters like ə, ş, ğ), so the PDF
  embeds Noto Sans (SIL Open Font License, `app/reports/fonts/OFL.txt`); the
  built-in PDF fonts have only Western European letters.

## Report chart edits

A person can change how a report shows its results, never the results
(M1 PR 7b). The edit panel in the Report (and, from PR 7c, the chat) saves
the charts through `PUT /runs/{id}/report/charts`:

- What can change: the chart type (`line`, `bar`, `hbar`), the query it draws,
  the x column, up to 3 y columns, the title, the explanation (`caption`), the
  order, and which charts appear (at most 4). Every chart is checked like the
  Insight Agent's charts (`app/reports/edits.py`, `app/agents/charts.py`): the
  query and columns exist, y holds numbers and at least 2 rows have a value.
  The values are always the stored query rows.
- Versions: each save is a row of `app.report_edits` (migration 014). The
  agents' outputs in `app.run_steps` never change. `base_version` makes a save
  fail with 409 when another save came first, so no edit is lost silently. Undo
  removes the newest version; reset removes them all.
- The PDF and later exports show the newest version; its "Run details" say that
  the charts were edited.
