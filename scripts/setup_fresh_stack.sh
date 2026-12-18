#!/usr/bin/env bash
# One-time setup of a FRESH local AidFlow database + backend for the live evidence runs.
# Creates .env with random values if you have none (never overwrites an existing .env, never prints secrets),
# starts only the db and backend, and runs the migrations as the owner (creates the aidflow_app role).
# Usage (Git Bash, repo root, Docker Desktop running):  ./scripts/setup_fresh_stack.sh
set -euo pipefail
cd "$(dirname "$0")/.."
docker info >/dev/null 2>&1 || { echo "ERROR: Docker is not running. Start Docker Desktop and wait for 'Engine running'." >&2; exit 1; }
if [ -f .env ]; then
  echo "== .env exists, keeping it"
else
  echo "== creating .env with random values (not printed)"
  PG=$(openssl rand -hex 24); APPPG=$(openssl rand -hex 24)
  cat > .env <<ENV
POSTGRES_USER=aidflow
POSTGRES_PASSWORD=$PG
POSTGRES_DB=aidflow
DATABASE_URL=postgresql+psycopg2://aidflow:$PG@db:5432/aidflow
APP_DATABASE_URL=postgresql+psycopg2://aidflow_app:$APPPG@db:5432/aidflow
JWT_SECRET=$(openssl rand -hex 32)
JWT_ALGORITHM=HS256
ACCESS_TOKEN_EXPIRE_MINUTES=30
FIELD_ENCRYPTION_KEY=$(openssl rand -base64 32)
BACKUP_KEY=$(openssl rand -hex 32)
TLS_CERT_PATH=./secrets/server.crt
TLS_KEY_PATH=./secrets/server.key
ENV
fi
echo "== starting the database"
docker compose up -d --wait db
echo "== migrations (as the database owner)"
./scripts/dev.sh migrate
echo "== building the backend image"
docker compose build backend
echo "== setup done. Next: ./scripts/run_live_evidence.sh"
