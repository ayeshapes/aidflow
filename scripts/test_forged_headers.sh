#!/usr/bin/env bash
# SEC-10 / forged-header check: a client that sends X-SSL-Client-Verify: SUCCESS (with no client certificate)
# must NOT be authenticated. mTLS is not built; nginx blanks these headers and the backend never reads them.
# Usage: ./scripts/test_forged_headers.sh     (stack running on https://127.0.0.1)
set -u
cd "$(dirname "$0")/.."
BASE=${BASE:-https://127.0.0.1}
if [ -f secrets/pki/root_ca.crt ]; then TLS=(--cacert secrets/pki/root_ca.crt); else TLS=(-k); fi
dir=documentation/evidence/SEC-10; mkdir -p "$dir"; out="$dir/forged_headers_$(date -u +%Y%m%dT%H%M%SZ).txt"
pass=0; fail=0
t() { # name expected curl-args...
  local name=$1 exp=$2; shift 2
  local code; code=$(curl -s -o /dev/null -w '%{http_code}' "${TLS[@]}" "$@")
  if [ "$code" = "$exp" ]; then echo "PASS: $name (expected $exp, got $code)"; pass=$((pass+1)); else echo "FAIL: $name (expected $exp, got $code)"; fail=$((fail+1)); fi
}
{
  echo "Forged-header test, $(date -u +%FT%TZ), $BASE, commit $(git rev-parse --short HEAD)"
  FORGE=(-H "X-SSL-Client-Verify: SUCCESS" -H "X-SSL-Client-S-DN: CN=admin1" -H "X-SSL-Client-Serial: 01")
  t "health reachable with forged headers" 200 "${FORGE[@]}" "$BASE/api/health"
  t "/api/auth/me, forged headers, no token -> not authenticated" 401 "${FORGE[@]}" "$BASE/api/auth/me"
  t "/api/users, forged headers, no token -> not authenticated" 401 "${FORGE[@]}" "$BASE/api/users"
  t "/api/audit-logs, forged headers, no token -> not authenticated" 401 "${FORGE[@]}" "$BASE/api/audit-logs"
  t "/api/auth/me, no headers (control)" 401 "$BASE/api/auth/me"
  echo "RESULT forged-header: $pass passed, $fail failed -> $([ $fail -eq 0 ] && echo PASS || echo FAIL)"
} | tee "$out"
echo "saved $out"; [ $fail -eq 0 ]
