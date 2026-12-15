#!/usr/bin/env bash
# =============================================================================
#  backup.sh - encrypted database backup (ticket W-04)
#
#  Usage (from anywhere; the stack must be running: ./scripts/dev.sh up):
#    ./scripts/backup.sh --actor <admin username>     make one encrypted backup
#    ./scripts/backup.sh list                         list backups (newest first)
#
#  What happens:
#    1. pg_dump --format=custom runs INSIDE the db container (postgres:16, so the
#       client always matches the server). It prints a short "OK" marker only if
#       it finished, so a dump that stops half way is refused, not stored.
#    2. The dump is piped straight into `python -m app.backup create` in a
#       one-off backend container, which encrypts it with AES-256-GCM (BACKUP_KEY),
#       stores SHA-256 hashes, counts every table's rows, writes the file and a
#       manifest to the aidflow_backups volume (/data/backups), inserts a
#       `backups` row and a hash-chained backup_create audit entry.
#  The plaintext dump never touches a disk, and no host path is passed to any
#  container, so Git Bash path conversion cannot break it.
#
#  Restore check: ./scripts/restore.sh --actor <admin username>
#  Design and decisions: documentation/backup_restore.md
# =============================================================================
set -euo pipefail
cd "$(dirname "$0")/.."              # repo root (docker compose reads docker-compose.yml here)

# ---- Git Bash / MSYS on Windows -------------------------------------------
# Nothing below passes a host path to docker, so switch MSYS argument
# conversion off for every argument (a "/" inside a container command must reach
# the container unchanged). No effect on Linux or macOS.
case "$(uname -s 2>/dev/null)" in
  MINGW*|MSYS*|CYGWIN*) export MSYS2_ARG_CONV_EXCL="*" ;;
esac

DOCKER="${DOCKER:-docker}"           # tests put a fake docker here

usage() {
  echo "Usage: ./scripts/backup.sh --actor <admin username>"
  echo "       ./scripts/backup.sh list"
  exit 2
}

need_stack() {
  if [ ! -f .env ]; then
    echo "ERROR: .env not found. Run:  cp .env.example .env   then edit it." >&2
    exit 1
  fi
  if ! "$DOCKER" compose ps --status running --services 2>/dev/null | tr -d '\r' | grep -qx db; then
    echo "ERROR: the database container is not running. Start the stack first:  ./scripts/dev.sh up" >&2
    exit 1
  fi
}

ACTOR=""
case "${1:-}" in
  list)
    need_stack
    "$DOCKER" compose run --rm -T backend python -m app.backup list
    exit $?
    ;;
  --actor)
    [ $# -eq 2 ] && [ -n "$2" ] || usage
    ACTOR="$2"
    ;;
  *) usage ;;
esac
case "$ACTOR" in
  *[!A-Za-z0-9._@-]*) echo "ERROR: --actor must be a plain username." >&2; exit 2 ;;
esac

need_stack
echo "Backing up the database (pg_dump in the db container -> encrypt in the backend container)..." >&2
# Single quotes: $POSTGRES_USER and $POSTGRES_DB are expanded INSIDE the db container.
"$DOCKER" compose exec -T db sh -c \
  'pg_dump --format=custom -U "$POSTGRES_USER" -d "$POSTGRES_DB" && printf "\nAIDFLOW-PGDUMP-OK\n"' \
  | "$DOCKER" compose run --rm -T backend python -m app.backup create --actor "$ACTOR"
