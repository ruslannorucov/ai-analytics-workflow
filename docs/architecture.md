# Architecture

```
Browser (React + React Flow)
   |  HTTP (POST /runs, approvals)      ^  SSE (live execution events)
   v                                    |
FastAPI backend ------------------------+
   |  every request: session cookie -> user -> role (see logins.md)
   |  /health  /workflow  /runs  /runs/{id}/events  /runs/{id}/approval  (see api.md)
   |
   +-- RunExecutor: runs execute in background threads (see live-events.md)
   |
   +-- Run history (RunRepository, role app_writer, schema app)
   |
   +-- LangGraph workflow: Orchestrator -> SQL & Data Analysis -> Insight  (see agents.md)
   |        |   pauses for human approval before any generated SQL runs
   |        |
   |        +-- LLM layer (provider-independent, budget guard) --> Gemini API, or an own model (models.md)
   |
   +-- Data Source Layer (DataSource interface, SQL guard, read-only role)
   |        see data-source-layer.md
            |
            v
        PostgreSQL (Supabase)
          olist      raw tables (admin only)
          analytics  approved views (analytics_reader, read-only)
          app        run history, users and sessions (app_writer)
```

Key rules:
- Agents never talk to the database directly; they go through the Data Source Layer.
- Analytical queries use a read-only role, allowlisted tables/views, forced LIMIT and timeout.
- Agents see only the documented `analytics` views, never the raw tables (see [database.md](database.md)).
- Every permission of a person is decided in one place, `app/api/deps.py`.
- Credentials come only from environment variables; the frontend never sees them.
- The UI shows only real backend execution events.

In production (Phase 7) the built browser app and the FastAPI backend are one Docker
image: FastAPI serves the interface at `/` and the API at `/api`, so the browser
talks to one address. See [deployment.md](deployment.md).
