# Architecture

```
Browser (React + React Flow)
   |  HTTP (POST /runs, approvals)      ^  SSE (live execution events)
   v                                    |
FastAPI backend ------------------------+
   |
   +-- LangGraph workflow: Orchestrator -> SQL & Data Analysis -> Insight
   |        |
   |        +-- LLM layer (provider-independent, budget guard) --> Gemini API
   |
   +-- Data Source Layer (DataSource interface, SQL guard, read-only role)
            |
            v
        PostgreSQL (Supabase): analytics tables/views + "app" schema (run history)
```

Key rules:
- Agents never talk to the database directly; they go through the Data Source Layer.
- Analytical queries use a read-only role, allowlisted tables/views, forced LIMIT and timeout.
- Credentials come only from environment variables; the frontend never sees them.
- The UI shows only real backend execution events.
