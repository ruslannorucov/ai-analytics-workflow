#!/usr/bin/env bash
# Starts a local PostgreSQL for development in a Linux/cloud container.
# Used while Supabase is not reachable from the development environment.
# The password below is for a throwaway local database only, never for Supabase.
set -euo pipefail

VERSION="${PG_VERSION:-16}"
pg_ctlcluster "$VERSION" main start 2>/dev/null || true
until pg_isready -q -h localhost -p 5432; do sleep 1; done
su postgres -c "psql -qc \"ALTER USER postgres PASSWORD 'localdev';\""
echo "Local PostgreSQL $VERSION is running."
echo "DATABASE_ADMIN_URL=postgresql://postgres:localdev@localhost:5432/postgres"
