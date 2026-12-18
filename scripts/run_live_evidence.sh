#!/usr/bin/env bash
# Runs SEC-04, SEC-05, SEC-06 inside the backend container against the real PostgreSQL and saves
# documentation/evidence/SEC-0N/live_<UTC time>.txt. Synthetic data only; throwaway users are deactivated.
# Usage (Git Bash, repo root, stack running):  ./scripts/run_live_evidence.sh
set -u
cd "$(dirname "$0")/.."
TS=$(date -u +%Y%m%dT%H%M%SZ)
for n in 04 05 06; do
  dir="documentation/evidence/SEC-$n"; mkdir -p "$dir"; out="$dir/live_$TS.txt"
  {
    echo "SEC-$n live run, $TS UTC, host $(hostname), commit $(git rev-parse --short HEAD)"
    cat scripts/live/sec_common.py scripts/live/sec${n}_live.py | docker compose run --rm -T backend python - 2>&1
  } | tee "$out"
  echo "---- saved $out"; echo
done
grep -h "^RESULT" documentation/evidence/SEC-0[456]/live_$TS.txt
