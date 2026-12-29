# AI Analytics Workflow

![CI](https://github.com/ruslannorucov/ai-analytics-workflow/actions/workflows/ci.yml/badge.svg)

Ask a business question in your own words, in any language. Three AI agents plan the analysis, write
SQL, run it on a real database after **you approve it**, compute the numbers with
Pandas and explain the result. Every step is shown live as a node-based workflow.

**Live demo:** https://ai-analytics-workflow.onrender.com (free hosting: the first
visit after a quiet period takes about a minute to wake up). It needs a login;
an owner invites people as Owner, Member or Viewer.

Example question: *"Analyze why customer delivery delays increased during the last three months."*

![The report of a finished analysis: the answer, key numbers, summary and a chart](docs/images/report.png)

| Agents working, shown live in React Flow | You approve the generated SQL before it runs |
|---|---|
| ![The Insight Agent working while the workflow shows each finished step](docs/images/workflow-running.png) | ![The run paused with the generated SQL, Approve and Reject buttons](docs/images/sql-approval.png) |

*Two real runs from the live demo (Olist data and the restaurant demo), drawn by the app
from their recorded events; the two lower pictures show one run at an earlier moment.*

## What it shows

- **Multi-agent orchestration with LangGraph.** An Orchestrator plans, a SQL & Data
  Analysis agent queries and computes, an Insight agent separates verified findings
  from hypotheses.
- **A live workflow, not an animation.** Every node state, edge and log line in the
  React Flow view comes from a real backend event streamed over Server-Sent Events.
  Finished runs are stored with every event and can be opened again.
- **Human in the loop.** The run pauses before any generated SQL touches the
  database; you approve it, or reject it with feedback and the agent rewrites it.
- **Four security layers for AI-written SQL.** A read-only database role that sees
  only approved views; read-only transactions with a timeout; a SQL guard (sqlglot)
  that parses every query and allows one SELECT on approved views with a forced
  LIMIT; and the human approval above. A test bypasses the guard on purpose and the
  database still refuses the DELETE.
- **Logins and roles.** Viewers look, members ask and approve, owners invite people.
- **Database independence.** Agents talk to a `DataSource` interface, not to
  Supabase. PostgreSQL today; other SQL databases plug in behind the same interface.
- **Provider-independent LLM layer** with a token budget guard (per run and per day).
- **Reports to keep.** Every answered run downloads as a PDF report, answer first:
  key numbers, summary, charts that state their message, findings and
  recommendations; then an appendix with the approach, calculations, data quality,
  the SQL that ran and the run details.
- **Interactive, editable charts.** Every question of an analysis is a tab with
  its own report. Charts (Chart.js) have tooltips, a data table and PNG download;
  people can change a chart's type, columns, title and explanation, add or remove
  charts, undo or reset. The values always come from the stored query results.

- **Dashboards built from results.** "Add to dashboard" puts a chart or key number of a
  finished analysis on a dashboard, next to results from other data sources. "Add chart" on
  the dashboard finds results of all analyses or starts a new one, "Edit" changes how
  they look. Or write what it should show: the Dashboard Agent takes the charts you have, asks
  before it starts analyses for the rest, and arranges the page. Filters by date, branch and other fields work for the
  whole dashboard, for one card, or by a click on a chart. Every day each card is calculated
  again for the newest data and gets a short insight. The chat of a dashboard answers from
  its charts and the analyses behind them, and offers a new analysis when a question needs
  one. See [docs/dashboards.md](docs/dashboards.md).

## Architecture

```mermaid
flowchart LR
    user([User]) --> ui

    subgraph browser [Browser]
        ui["React + React Flow<br/>chat, live workflow, SQL approval, report"]
    end

    subgraph service [FastAPI service: one Docker image]
        routes["REST: /runs, /runs/{id}/approval<br/>SSE: /runs/{id}/events"]
        agents["LangGraph workflow<br/>Orchestrator → SQL & Data Analysis → Insight"]
        llm["LLM layer<br/>budget guard"]
        ds["Data Source Layer<br/>SQL guard, read-only role"]
        history["Run history<br/>runs, steps, events"]
    end

    subgraph store [PostgreSQL on Supabase]
        views[("analytics<br/>approved views")]
        app[("app<br/>run history")]
    end

    ui -- "question, approval (HTTP)" --> routes
    routes -- "live events (SSE)" --> ui
    routes --> agents
    agents --> llm --> gemini[["Gemini API"]]
    agents --> ds --> views
    agents --> history --> app
```

| Layer | Technology |
|---|---|
| Database | PostgreSQL (Supabase), Olist Brazilian E-Commerce dataset |
| Backend | Python, FastAPI |
| Agents | LangGraph, provider-independent LLM layer (Gemini first) |
| Data processing | SQL, Pandas |
| Real-time | Server-Sent Events (SSE) |
| Frontend | React, React Flow |
| Delivery | Docker, GitHub Actions (CI, database setup), Render |

More detail: [architecture](docs/architecture.md), [agents](docs/agents.md),
[live events](docs/live-events.md), [Data Source Layer](docs/data-source-layer.md),
[database](docs/database.md), [restaurant demo](docs/restaurant-demo.md), [trial bank](docs/trial-bank.md), [datasets and templates](docs/datasets.md), [API](docs/api.md), [web interface](docs/frontend.md), [logins](docs/logins.md), [teams](docs/teams.md), [AI model](docs/models.md), [Oracle](docs/oracle.md), [activity log](docs/activity-log.md),
[packages](docs/packages.md), [deployment](docs/deployment.md), [quality evaluation](docs/evaluation.md).

## Repository layout

```
backend/    FastAPI app, LangGraph agents, Data Source Layer; modules/ holds the optional parts (demo data)
packages/   What the bank and the commercial package contain, and the script that builds them
install/    What a customer gets to run it on an own server: one command, settings template, backups
frontend/   React + React Flow workflow interface
docs/       Architecture notes and diagrams
.github/    CI, database setup and keep-alive workflows
```

## Status

- Phase 0: environment setup. See [docs/architecture.md](docs/architecture.md).
- Phase 1: database. Olist data, analytical views, read-only agent role and run history schema. See [docs/database.md](docs/database.md).
- Phase 2: Data Source Layer. `DataSource` interface, PostgreSQL implementation and SQL guard. See [docs/data-source-layer.md](docs/data-source-layer.md).
- Phase 3: FastAPI backend skeleton. Settings, logging, `GET /health`, `GET /workflow`, `POST /runs`, `GET /runs`, `GET /runs/{id}`, structured agent output models and run history storage. See [docs/api.md](docs/api.md).
- Phase 4: LangGraph agents. Orchestrator, SQL & Data Analysis (with human approval of the SQL) and Insight agents, Pandas metrics, budget guard, run history events. See [docs/agents.md](docs/agents.md).
- Phase 5: live events. `POST /runs` runs the agents in the background, `GET /runs/{id}/events` streams every event over SSE (live, replay, reconnect), `POST /runs/{id}/approval` answers the SQL approval. See [docs/live-events.md](docs/live-events.md).
- Phase 6: web interface. A chat for the question and the answer, a React Flow workflow of the agents driven only by real SSE events, SQL approval in the chat, a report panel, run history, light and dark mode. See [docs/frontend.md](docs/frontend.md).
- Phase 7: integration and deployment. Database setup and all tests on GitHub Actions, one Docker image that serves the interface and the API, deployed on Render. See [docs/deployment.md](docs/deployment.md).
- Platform improvements: report exports from the Export menu, as PDF, PowerPoint (native, editable charts) or Excel (data, metrics, SQL, native charts), for one result (`GET /runs/{id}/report.{pdf,pptx,xlsx}`) or the final report (`GET /analyses/{id}/final-report.{pdf,pptx,xlsx}`); see [docs/api.md](docs/api.md#report-exports).
- M0, a stronger base: cost estimate per run, runs waiting for SQL approval survive restarts (PostgreSQL checkpoints), numbers in verified findings checked against the analysis, errors without internal details, JSON logs, an hourly health monitor and a 25-question quality evaluation. See [docs/evaluation.md](docs/evaluation.md) and [docs/deployment.md](docs/deployment.md#logs-and-alerts).
- Run controls: stop a run at once from its status button (a running SQL query is interrupted in the database, an LLM call in flight is not waited for), run any ended one again, continue a failed or stopped one from the step that did not finish, edit the brief or the last chat question and send it again, try an unanswered chat question again, and Gemini limit messages that say when to come back. See [docs/live-events.md](docs/live-events.md#stopping-a-run).
- M1, restaurant demo (in progress): a second data set, the synthetic POS data of three restaurants in Baku with stories to find and planted data quality issues. See [docs/restaurant-demo.md](docs/restaurant-demo.md). Datasets with templates: the user picks the data under Data sources, and the agents get its business rules, metric definitions, example queries and data period. See [docs/datasets.md](docs/datasets.md). The plan decides which agents run (the others show as skipped); a Data Quality Agent checks the data behind every answer (code only: gaps, duplicates, negative amounts, outliers, the template's known problems, freshness); what the platform cannot do yet is said in the answer and stored in an "I can't do this" log (`GET /capability-gaps`). See [docs/agents.md](docs/agents.md). Analyses: a brief starts an analysis, its plan is approved before any SQL (`POST /analyses`), and the screen is built around the analysis: brief, workflow canvas, reviews and result in the middle, the analysis chat on the right. See [docs/frontend.md](docs/frontend.md). Analyst Chat Agent: every analysis has one chat, opened with the round robot button at the bottom right (it shakes when a result is ready and invites you to ask); the agent answers from the stored results with a number check, asks back when a question is unclear, changes a report's charts when asked in words, colours included (one colour, shading by value, highlights, positive/negative; checked by code and saved as a new report version, like an edit in the panel), offers a new calculation of the same analysis when new numbers are needed and starts it on "Calculate" or a yes (its SQL is approved as usual), combines all results into a final report written by the Report Agent when asked in any words or with "Combine results" (its own tab: overall answer first, one section per result, a shared appendix), and suggests a separate analysis only for an unrelated subject (`/analyses/{id}/messages`). See [docs/agents.md](docs/agents.md#analyst-chat-agent-m1-pr-5). Excel Agent: upload an Excel or CSV file under Data sources (`POST /uploads`); its personal data is masked, its sheets become tables read with DuckDB, the new analysis screen shows what was found and masked, and an analysis about it starts at the Excel Agent. See [docs/agents.md](docs/agents.md#excel-agent-m1-pr-6). Chat evaluation: 31 messages (chart colours and "combine" in four languages, answers, offers) sent to the real chat agent and checked; see [docs/evaluation.md](docs/evaluation.md#chat-evaluation-m1).
- M2, first customers (in progress): logins with the roles Owner, Member and Viewer, and invitations by link. See [docs/logins.md](docs/logins.md). Two packages from one code base: the core alone for a bank's own server, the core with the demos for our own service. See [docs/packages.md](docs/packages.md). An install package for a customer's own server, with its own database, nightly backups and one command for everything. See [install/README.md](install/README.md). A trial package with a fictional bank (loans and debt collection) to show it. See [docs/trial-bank.md](docs/trial-bank.md). An activity log for owners: who asked, approved, opened and exported what. See [docs/activity-log.md](docs/activity-log.md).

## Configuration

Copy `backend/.env.example` to `backend/.env` and fill in the values, or set them as
environment variables. Never commit real credentials.

## Local development database

During early development the backend runs against a local PostgreSQL (same engine as
Supabase). `backend/scripts/start_local_postgres.sh` starts it in a Linux container.
Switching to Supabase only changes the connection URLs in the configuration.

## Database setup

From `backend/`:

```
python modules/demos/scripts/download_olist.py
python scripts/setup_database.py
python modules/demos/scripts/load_olist.py
python scripts/verify_database.py
python modules/demos/scripts/verify_olist.py
python modules/demos/scripts/load_restaurant.py     # restaurant demo (M1), synthetic POS data
python modules/demos/scripts/verify_restaurant.py
python modules/trial_bank/scripts/load_bank.py       # trial bank, synthetic loans and debt collection
python modules/trial_bank/scripts/verify_bank.py
```

Without a computer, the same steps run on GitHub Actions: add the three database
URLs as repository secrets, then **Actions > Set up database > Run workflow**.

Details in [docs/database.md](docs/database.md).

## Data Source Layer and tests

From `backend/`:

```
python modules/demos/scripts/try_data_source.py   # what the agents see, a real query, refused queries
python -m pytest                    # all tests
```

## Run the API

From `backend/`:

```
uvicorn app.main:app --reload
```

Set `ACCESS_MODE=open` in `backend/.env` to work on your own machine without a login.

Then open http://127.0.0.1:8000/docs. Details in [docs/api.md](docs/api.md).

## Ask the agents a question (terminal)

From `backend/`:

```
python scripts/run_question.py "Analyze why customer delivery delays increased during the last three months."
```

The run pauses to show you the generated SQL; approve it, reject it, or type
feedback. Details in [docs/agents.md](docs/agents.md).

## Run the web interface

With the API running (above), from `frontend/` (Node.js LTS):

```
npm install
npm run dev
```

Then open http://localhost:5173. Details in [docs/frontend.md](docs/frontend.md).

## Run everything in one container

The `Dockerfile` builds the interface and the API into one image; FastAPI serves
both at one address (the interface at `/`, the API at `/api`):

```
docker build -t ai-analytics-workflow .
docker run --env-file backend/.env -p 8000:8000 ai-analytics-workflow
```

Add `--build-arg PACKAGE=bank` for the package without the demo data.

Then open http://localhost:8000. Details in [docs/deployment.md](docs/deployment.md).

## Deploy

`render.yaml` deploys the image to Render's free plan as a Blueprint
(**New > Blueprint** in Render, then fill in the three secrets). Steps and limits
in [docs/deployment.md](docs/deployment.md).
