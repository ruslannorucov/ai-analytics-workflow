# AI Analytics Workflow

An AI-powered analytics platform where multiple AI agents collaborate to answer a
business question in natural language, and every step of the execution is shown live
in an interactive node-based workflow.

Example question: *"Analyze why customer delivery delays increased during the last three months."*

## Stack

| Layer | Technology |
|---|---|
| Database | PostgreSQL (Supabase), Olist Brazilian E-Commerce dataset |
| Backend | Python, FastAPI |
| Agents | LangGraph, provider-independent LLM layer (Gemini first) |
| Data processing | SQL, Pandas |
| Real-time | Server-Sent Events (SSE) |
| Frontend | React, React Flow |

## Repository layout

```
backend/    FastAPI app, LangGraph agents, Data Source Layer
frontend/   React + React Flow workflow interface
docs/       Architecture notes and diagrams
```

## Status

- Phase 0: environment setup. See [docs/architecture.md](docs/architecture.md).
- Phase 1: database. Olist data, analytical views, read-only agent role and run history schema. See [docs/database.md](docs/database.md).
- Phase 2: Data Source Layer. `DataSource` interface, PostgreSQL implementation and SQL guard. See [docs/data-source-layer.md](docs/data-source-layer.md).
- Phase 3: FastAPI backend skeleton. Settings, logging, `GET /health`, `GET /workflow`, `POST /runs`, `GET /runs`, `GET /runs/{id}`, structured agent output models and run history storage. See [docs/api.md](docs/api.md).
- Phase 4: LangGraph agents. Orchestrator, SQL & Data Analysis (with human approval of the SQL) and Insight agents, Pandas metrics, budget guard, run history events. See [docs/agents.md](docs/agents.md).
- Phase 5: live events. `POST /runs` runs the agents in the background, `GET /runs/{id}/events` streams every event over SSE (live, replay, reconnect), `POST /runs/{id}/approval` answers the SQL approval. See [docs/live-events.md](docs/live-events.md).
- Phase 6: web interface. A chat for the question and the answer, a React Flow workflow of the agents driven only by real SSE events, SQL approval in the chat, a report panel, run history with replay, light and dark mode. See [docs/frontend.md](docs/frontend.md).
- Phase 7: integration and deployment. Database setup and all tests on GitHub Actions, one Docker image that serves the interface and the API. See [docs/deployment.md](docs/deployment.md).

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
python scripts/download_olist.py
python scripts/setup_database.py
python scripts/load_olist.py
python scripts/verify_database.py
```

Without a computer, the same steps run on GitHub Actions: add the three database
URLs as repository secrets, then **Actions > Set up database > Run workflow**.

Details in [docs/database.md](docs/database.md).

## Data Source Layer and tests

From `backend/`:

```
python scripts/try_data_source.py   # what the agents see, a real query, refused queries
python -m pytest                    # all tests
```

## Run the API

From `backend/`:

```
uvicorn app.main:app --reload
```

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

Then open http://localhost:8000. Details in [docs/deployment.md](docs/deployment.md).

## Deploy

`render.yaml` deploys the image to Render's free plan as a Blueprint
(**New > Blueprint** in Render, then fill in the three secrets). Steps and limits
in [docs/deployment.md](docs/deployment.md).
