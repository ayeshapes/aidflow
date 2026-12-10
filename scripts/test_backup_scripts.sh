#!/usr/bin/env bash
# Tests for scripts/backup.sh and scripts/restore.sh (ticket W-04).
# Run: bash scripts/test_backup_scripts.sh
#
# No Docker needed: a FAKE `docker` (DOCKER=...) records every call and plays the
# db and backend containers. This checks argument handling, the order of the
# steps, the failure paths and that no host path is handed to a container.
# The real round trip (pg_dump -> encrypt -> pg_restore -> row counts) is run with
# the stack up: see documentation/backup_restore.md and documentation/evidence/W-04/.
cd "$(dirname "$0")/.." || exit 1
REPO="$PWD"
failed=0
pass() { echo "PASS: $1"; }
fail() { echo "FAIL: $1"; failed=1; }
check() { if eval "$1"; then pass "$2"; else fail "$2"; sed 's/^/      | /' "$T/calls" 2>/dev/null | head -20; fi; }

T="$(mktemp -d)"
trap 'rm -rf "$T"' EXIT
mkdir -p "$T/proj/scripts"
cp scripts/backup.sh scripts/restore.sh "$T/proj/scripts/"
touch "$T/proj/.env"

# The fake docker. FAKE_DB_DOWN=1: db not running. FAKE_FAIL=<word>: a call whose
# arguments contain <word> fails (exit 1).
cat > "$T/docker" <<'FAKE'
#!/usr/bin/env bash
printf '%s\n' "$*" >> "$FAKE_LOG"
if [ -n "${FAKE_FAIL:-}" ] && printf "%s" "$*" | grep -q -- "$FAKE_FAIL"; then exit 1; fi
case "$*" in
  "compose ps --status running --services") [ "${FAKE_DB_DOWN:-0}" = 1 ] || printf 'backend\r\ndb\r\n' ;;
  *"app.backup latest"*) printf 'aidflow_20261209T101500Z.pgdump.enc\r\n' ;;
  *"app.backup decrypt"*) printf 'PGDMPfake' ;;
  *"exec -T db sh -c pg_dump"*) printf 'PGDMPfake\nAIDFLOW-PGDUMP-OK\n' ;;
  *) cat >/dev/null 2>&1 ;;
esac
exit 0
FAKE
chmod +x "$T/docker"
export DOCKER="$T/docker" FAKE_LOG="$T/calls"

run() {  # run SCRIPT ARGS... -> sets $out and $code
  : > "$T/calls"
  out="$(cd "$T/proj" && bash "scripts/$1" "${@:2}" 2>&1 </dev/null)"; code=$?
}

# ---- backup.sh ----
run backup.sh
check '[ $code -eq 2 ] && printf "%s" "$out" | grep -q Usage' "backup.sh without arguments shows usage (exit 2)"
run backup.sh --actor 'adm;rm -rf x'
check '[ $code -eq 2 ] && [ ! -s "$T/calls" ]' "backup.sh refuses a username with shell characters"
FAKE_DB_DOWN=1 run backup.sh --actor admin1
check '[ $code -eq 1 ] && printf "%s" "$out" | grep -q "dev.sh up"' "backup.sh stops when the db container is not running"
run backup.sh --actor admin1
check '[ $code -eq 0 ]' "backup.sh --actor admin1 succeeds"
check 'grep -q "^compose exec -T db sh -c pg_dump --format=custom -U \"\$POSTGRES_USER\" -d \"\$POSTGRES_DB\" && printf" "$T/calls"' \
      "pg_dump runs in the db container, variables expanded there"
check 'grep -qx "compose run --rm -T backend python -m app.backup create --actor admin1" "$T/calls"' \
      "the dump is piped to app.backup create in a backend container"
FAKE_FAIL="pg_dump" run backup.sh --actor admin1
check '[ $code -ne 0 ]' "backup.sh fails when pg_dump fails (pipefail)"
run backup.sh list
check '[ $code -eq 0 ] && grep -qx "compose run --rm -T backend python -m app.backup list" "$T/calls"' "backup.sh list"
( cd "$T/proj" && mv .env .env.off ); run backup.sh --actor admin1; ( cd "$T/proj" && mv .env.off .env )
check '[ $code -eq 1 ] && printf "%s" "$out" | grep -q ".env not found"' "backup.sh needs .env"

# ---- restore.sh ----
run restore.sh
check '[ $code -eq 2 ]' "restore.sh without --actor shows usage (exit 2)"
run restore.sh --actor admin1 --scratch-db 'x;dropdb aidflow'
check '[ $code -eq 2 ] && [ ! -s "$T/calls" ]' "restore.sh refuses an unsafe scratch database name"
run restore.sh --actor admin1 ../../etc/passwd
check '[ $code -eq 2 ] && [ ! -s "$T/calls" ]' "restore.sh refuses a path instead of a backup name"
run restore.sh --actor admin1
check '[ $code -eq 0 ]' "restore.sh (latest) succeeds"
check 'grep -q "app.backup verify --actor admin1 aidflow_20261209T101500Z.pgdump.enc$" "$T/calls"' \
      "latest is resolved (CR stripped) and verified first"
check 'grep -q "createdb -U \"\$POSTGRES_USER\" aidflow_restore_check" "$T/calls"' "scratch database is created"
check 'grep -q "pg_restore --no-owner --no-privileges --exit-on-error -U \"\$POSTGRES_USER\" -d aidflow_restore_check" "$T/calls"' \
      "pg_restore runs in the db container into the scratch database"
check 'grep -E -q "app.backup check --actor admin1 --scratch-db aidflow_restore_check --step verify=[0-9.]+ --step create_db=[0-9.]+ --step pg_restore=[0-9.]+ aidflow_20261209T101500Z.pgdump.enc" "$T/calls"' \
      "check gets the timed steps"
check '[ "$(grep -n "" "$T/calls" | grep -E "app.backup (latest|verify|decrypt|check)|createdb|pg_restore|dropdb" | sed -E "s/^[0-9]+://" | sed -E "s/.*app.backup (latest|verify|decrypt|check).*/\1/; s/.*createdb.*/createdb/; s/.*pg_restore.*/pg_restore/; s/.*dropdb.*/dropdb/" | tr "\n" " ")" = "latest verify createdb decrypt pg_restore check dropdb " ]' \
      "steps run in order: latest, verify, create, decrypt|pg_restore, check, drop"
check '! grep -q -- "--keep\|/c/\|C:/" "$T/calls"' "no host path is passed to a container"
run restore.sh --actor admin1 --keep --json aidflow_20261209T101500Z-2.pgdump.enc
check '[ $code -eq 0 ] && [ "$(grep -c dropdb "$T/calls")" -eq 1 ] && grep -q "check .*--json aidflow_20261209T101500Z-2.pgdump.enc" "$T/calls"' \
      "--keep leaves the scratch database; --json and a named backup are passed on"
FAKE_FAIL="app.backup verify" run restore.sh --actor admin1
check '[ $code -ne 0 ] && ! grep -q createdb "$T/calls"' "a failed verify stops before anything is restored"
FAKE_FAIL="pg_restore" run restore.sh --actor admin1
check '[ $code -eq 1 ] && grep -q "app.backup check .*--failed pg_restore" "$T/calls" && tail -1 "$T/calls" | grep -q dropdb' \
      "a failed pg_restore is recorded (check --failed) and the scratch database dropped"
FAKE_FAIL="app.backup check" run restore.sh --actor admin1
check '[ $code -eq 1 ] && tail -1 "$T/calls" | grep -q dropdb' "a failed check exits 1 (and still drops the scratch database)"

echo
if [ "$failed" -eq 0 ]; then echo "ALL BACKUP SCRIPT TESTS PASSED"; else echo "SOME BACKUP SCRIPT TESTS FAILED"; fi
exit "$failed"
