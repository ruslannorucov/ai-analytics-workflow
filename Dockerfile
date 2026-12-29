# One image for the whole platform (Phase 7): FastAPI serves the API under /api
# and the built React interface at /. Hosting-neutral: Render, Railway, Fly.io or
# any server that runs a container. Configuration comes only from environment
# variables (see backend/.env.example); no secret is baked into the image.
#
# PACKAGE says which package it holds (packages/*.toml, docs/packages.md). The hosting
# builds without it and gets the commercial one.
#
#   docker build -t ai-analytics-workflow .
#   docker build --build-arg PACKAGE=bank -t analytics-bank .
#   docker run --env-file backend/.env -p 8000:8000 ai-analytics-workflow

# --- Stage 1: build the web interface (Node is needed only here) ---
FROM node:24-slim AS frontend
WORKDIR /app/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

# --- Stage 2: the backend of one package. Only its result reaches the image, so a module that
# is not in the package is not in any layer of the image either. ---
FROM python:3.12-slim AS package
ARG PACKAGE=commercial
WORKDIR /src
COPY packages/ packages/
COPY backend/ backend/
RUN python packages/build.py "$PACKAGE" /package

# --- Stage 3: the image that runs: Python, the package and the built interface ---
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /app/backend
COPY --from=package /package/requirements.txt ./
# pip is not needed afterwards. Without it, nobody can install anything into the running image.
RUN pip install -r requirements.txt && pip uninstall --yes pip
COPY --from=package /package/ ./
COPY --from=frontend /app/frontend/dist /app/frontend/dist

# Run as an unprivileged user, not root.
RUN useradd --create-home --uid 10001 app
USER app

EXPOSE 8000
# One process (startup marks runs the previous process was executing as failed). Hosts set PORT.
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --proxy-headers --forwarded-allow-ips '*'"]
