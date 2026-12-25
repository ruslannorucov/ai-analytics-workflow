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
2. Stage `package`: `packages/build.py` takes the core and the modules of one package
   (`--build-arg PACKAGE=bank`; without it `commercial`, which is what Render builds).
   See [packages.md](packages.md).
3. Final stage (Python 3.12 slim): that package, its dependencies and the built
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
the frontend tests and build, and a build of the Docker image of each package.

## On a customer's own server

The install package has its own guide: [install/README.md](../install/README.md). How it is made:
[packages.md](packages.md#hand-it-over-the-install-package).

## Hosting: Render (free plan)

`render.yaml` is a Render Blueprint: it describes the service so it can be
created from the browser (a phone works) without typing settings by hand.

| | Render Free |
|---|---|
| Size | 0.1 CPU, 512 MB RAM (the app idles at about 130 MB) |
| Sleep | after 15 minutes without visitors; the first visit then takes about a minute |
| Hours | 750 instance hours a month per workspace (enough for one service all month) |
| Card | not needed; past the limits a free service stops until next month |

Steps:

1. Sign in at render.com with GitHub and give Render access to this repository.
2. **New > Blueprint**, pick the repository. Render reads `render.yaml` and asks
   for the secrets: `ANALYTICS_DATABASE_URL`, `APP_DATABASE_URL` (the same
   values as the GitHub secrets), `GEMINI_API_KEY` and `SETUP_CODE` (a long random
   text that creates the first owner, see below).
3. **Apply**. Render builds the Dockerfile and starts the service. The deploy
   finishes when `/api/health` answers 200, so the database must be set up first.
4. Open the `https://<name>.onrender.com` address it shows and create the owner account.

After that, every commit on `main` whose CI passes is deployed automatically
(`autoDeployTrigger: checksPass`). `DATABASE_ADMIN_URL` is not given to Render:
the running app never uses the owner role.

Settings chosen for the small instance: one run at a time (`MAX_CONCURRENT_RUNS=1`),
`gemini-flash-lite-latest` as the default model (fast, and within the free Gemini
quota), a daily token limit of 300,000.

A run that waits for SQL approval is saved in the database, so it can still be
approved after the service slept or restarted. A run that was executing a step
when the service stopped is marked failed and the question has to be asked again.

## Who can open it

Without a login the site shows only the login page, so nobody else can read analyses or use up the
Gemini quota. The first owner is created with `SETUP_CODE` and invites the others. See
[logins.md](logins.md), also for a forgotten password and for `ACCESS_MODE=public_view`, which lets
visitors look without a login.

A service that was created before the logins keeps its `DEMO_ACCESS_CODE`: the value is now the setup
code. (Render does not ask for a new `sync: false` value on an existing service.)

## Keeping the free database awake

Supabase pauses a free project after a week without activity.
`.github/workflows/keep-database-awake.yml` runs one read-only query (as
`analytics_reader`) every three days. It does nothing until the
`ANALYTICS_DATABASE_URL` secret exists, and can also be run by hand.

## Logs and alerts

On Render the API writes JSON logs (`LOG_FORMAT=json`): one object per line with
`time`, `level`, `logger`, `message`, the `run_id` of the run it belongs to, and
the traceback in `exception`. In the Render dashboard (Logs) search for a run id
to see everything one run did, or for `"level":"ERROR"` to see failures. An error
a user saw as "... (ref 3f9a1c2b)" is found by searching for `ref 3f9a1c2b`.

`.github/workflows/daily-refresh.yml` runs every night: it adds yesterday's sales to the restaurant
demo and refreshes the dashboards ([dashboards.md](dashboards.md#the-daily-refresh)). It uses the
three database secrets. The secret `GEMINI_API_KEY` is optional: without it the short insights are
written when somebody opens a dashboard. By hand: Actions > Daily refresh > Run workflow.

`.github/workflows/monitor.yml` checks `GET /api/health` every hour (three tries,
up to 90 s each, because a sleeping free instance needs time to wake). When the
service or a database does not answer, the job fails and GitHub emails the
repository owner. It can also be run by hand: Actions > Monitor > Run workflow.
Set a repository variable `MONITOR_URL` to watch another address. The hourly
check also counts as activity for Supabase, and wakes the Render instance for
about 15 minutes each hour (within the free plan's monthly hours).
