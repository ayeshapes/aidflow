#!/usr/bin/env bash
# =============================================================================
#  restore.sh - restore an encrypted backup into a SCRATCH database and check it
#               (ticket W-04: "restore reproduces row counts")
#
#  Usage (the stack must be running: ./scripts/dev.sh up):
#    ./scripts/restore.sh --actor <admin username>                 newest completed backup
#    ./scripts/restore.sh --actor <admin username> <backup file>   a named one (see backup.sh list)
#  Options:
#    --scratch-db NAME   scratch database (default aidflow_restore_check; never the live one)
#    --keep              keep the scratch database afterwards for inspection
#    --json              print the final check result as one JSON line (R-05 harness)
#
#  Steps (each one is timed; the times go into the backup_restore audit entry):
#    1 verify      file SHA-256 against the backups row, full AES-GCM decryption and
#                  tag check, SHA-256 of the decrypted dump against the manifest
#    2 create_db   drop and re-create the scratch database (db container)
#    3 pg_restore  decrypt in a backend container | pg_restore in the db container
#    4 check       row count and highest id of every table against the manifest,
#                  audit chain intact and ending at the head recorded at backup
#                  time, one beneficiary field decrypts; writes backup_restore
#    5 drop        drop the scratch database (skipped with --keep)
#  The LIVE database is never changed (apart from the audit entries). Swapping a
#  restored database in for the live one is ticket I-04 (Rabia).
#  Design and decisions: documentation/backup_restore.md
# =============================================================================
set -euo pipefail
cd "$(dirname "$0")/.."              # repo root

# ---- Git Bash / MSYS on Windows: no host paths are passed, so no conversion ----
case "$(uname -s 2>/dev/null)" in
  MINGW*|MSYS*|CYGWIN*) export MSYS2_ARG_CONV_EXCL="*" ;;
esac

DOCKER="${DOCKER:-docker}"           # tests put a fake docker here

usage() {
  echo "Usage: ./scripts/restore.sh --actor <admin username> [--scratch-db NAME] [--keep] [--json] [backup file | latest]"
  exit 2
}

ACTOR=""; SCRATCH="aidflow_restore_check"; KEEP=0; JSON=""; FILE="latest"
while [ $# -gt 0 ]; do
  case "$1" in
    --actor)      [ $# -ge 2 ] || usage; ACTOR="$2"; shift 2 ;;
    --scratch-db) [ $# -ge 2 ] || usage; SCRATCH="$2"; shift 2 ;;
    --keep)       KEEP=1; shift ;;
    --json)       JSON="--json"; shift ;;
    -*)           usage ;;
    *)            FILE="$1"; shift ;;
  esac
done
[ -n "$ACTOR" ] || usage
case "$ACTOR" in
  *[!A-Za-z0-9._@-]*) echo "ERROR: --actor must be a plain username." >&2; exit 2 ;;
esac
# The scratch name goes into a shell command in the db container: allow-list it.
if ! printf '%s' "$SCRATCH" | grep -qE '^[a-z][a-z0-9_]{2,62}$'; then
  echo "ERROR: --scratch-db must be 3-63 characters: a-z, 0-9, _ (starting with a letter)." >&2
  exit 2
fi
if [ "$FILE" != "latest" ] && ! printf '%s' "$FILE" | grep -qE '^aidflow_[0-9]{8}T[0-9]{6}Z(-[0-9]{1,3})?\.pgdump\.enc$'; then
  echo "ERROR: not a backup file name. List them with:  ./scripts/backup.sh list" >&2
  exit 2
fi

if [ ! -f .env ]; then
  echo "ERROR: .env not found. Run:  cp .env.example .env   then edit it." >&2
  exit 1
fi
if ! "$DOCKER" compose ps --status running --services 2>/dev/null | tr -d '\r' | grep -qx db; then
  echo "ERROR: the database container is not running. Start the stack first:  ./scripts/dev.sh up" >&2
  exit 1
fi

# Seconds with decimals (GNU date, also in Git Bash); whole seconds elsewhere.
now() { local t; t="$(date +%s.%N)"; case "$t" in *N*) date +%s ;; *) echo "$t" ;; esac; }
since() { awk -v a="$1" -v b="$(now)" 'BEGIN { printf "%.3f", b - a }'; }

APP=("$DOCKER" compose run --rm -T backend python -m app.backup)
DB=("$DOCKER" compose exec -T db sh -c)

if [ "$FILE" = "latest" ]; then
  FILE="$("${APP[@]}" latest | tr -d '\r')"
fi
echo "Backup        : $FILE" >&2
echo "Scratch db    : $SCRATCH" >&2

drop_scratch() {
  "${DB[@]}" "dropdb -U \"\$POSTGRES_USER\" --if-exists --force $SCRATCH" >&2 || true
}

echo "[1/5] verify (hash, decryption, dump hash)" >&2
t=$(now)
"${APP[@]}" verify --actor "$ACTOR" "$FILE" >&2
S_VERIFY=$(since "$t")

echo "[2/5] create scratch database" >&2
t=$(now)
"${DB[@]}" "dropdb -U \"\$POSTGRES_USER\" --if-exists --force $SCRATCH && createdb -U \"\$POSTGRES_USER\" $SCRATCH" >&2
S_CREATE=$(since "$t")

echo "[3/5] decrypt | pg_restore into $SCRATCH" >&2
t=$(now)
if ! "${APP[@]}" decrypt "$FILE" \
     | "${DB[@]}" "pg_restore --no-owner --no-privileges --exit-on-error -U \"\$POSTGRES_USER\" -d $SCRATCH" >&2; then
  S_RESTORE=$(since "$t")
  echo "ERROR: decrypt or pg_restore failed; recording the failure." >&2
  "${APP[@]}" check --actor "$ACTOR" --scratch-db "$SCRATCH" --failed pg_restore \
      --step "verify=$S_VERIFY" --step "create_db=$S_CREATE" --step "pg_restore=$S_RESTORE" $JSON "$FILE" || true
  drop_scratch
  exit 1
fi
S_RESTORE=$(since "$t")

echo "[4/5] compare with the manifest" >&2
status=0
"${APP[@]}" check --actor "$ACTOR" --scratch-db "$SCRATCH" \
    --step "verify=$S_VERIFY" --step "create_db=$S_CREATE" --step "pg_restore=$S_RESTORE" $JSON "$FILE" || status=$?

if [ "$KEEP" -eq 1 ]; then
  echo "[5/5] keeping $SCRATCH. Drop it later with:" >&2
  echo "      docker compose exec db sh -c 'dropdb -U \"\$POSTGRES_USER\" --force $SCRATCH'" >&2
else
  echo "[5/5] drop scratch database" >&2
  drop_scratch
fi
exit "$status"
