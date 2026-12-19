# Deployment (Phase 7)

## One image, one address

```
Browser ──> https://<app address>/          built React interface (frontend/dist)
        └─> https://<app address>/api/...   FastAPI routes, SSE included
                         │
                         ├─> Supabase PostgreSQL (Session pooler, port 5432)
                         └─> LLM provider (Gemini) with an API key
```

The `Dockerfile` at the repository root builds everything into one image:

1. Stage `frontend` (Node): `npm ci` and `npm run build` make the static files.
2. Final stage (Python 3.12 slim): the backend, its dependencies and the built
   files from stage 1. Node is not in the final image.

FastAPI serves both parts (`backend/app/web.py`):

- `/api/...` is the API. The `/api` prefix is removed before routing, exactly as
  the Vite dev proxy does, so the interface uses the same paths in development
  and in production. The browser talks to one origin: no CORS settings.
- Every other path is the built interface, mounted after the API routes.

Why one service: the free hosting plans give one small instance; one service
means one deploy, one address and one set of environment variables. The API
keeps paused runs (waiting for SQL approval) in its memory, so it runs as one
process (`uvicorn` without `--workers`).

## Configuration

Only environment variables, the same ones as `backend/.env.example`. Nothing
secret is in the image (`.dockerignore` leaves out `.env` files, data and tests).
The host sets `PORT`; the image listens on it (default 8000).

## Run the image locally

```
docker build -t ai-analytics-workflow .
docker run --env-file backend/.env -p 8000:8000 ai-analytics-workflow
```

Then open http://localhost:8000 (interface) or http://localhost:8000/api/docs (API).
Idle memory use is about 130 MB.

## Continuous integration

`.github/workflows/ci.yml` runs on every pull request and push to `main`: the
backend tests against a throwaway PostgreSQL 16 set up with the Phase 1 scripts,
the frontend tests and build, and a build of the Docker image.
