#!/usr/bin/env bash
# =============================================================================
#  check_tls.sh - SEC-10 TLS verification against a RUNNING stack (ticket A-05)
#
#  Usage:  ./scripts/check_tls.sh <ca.pem> [host]
#            ca.pem  PUBLIC certificate of the CA that issued the server cert
#                    (never a private key; the script refuses a file with one)
#            host    name the clients use (default: localhost). Must be in the
#                    certificate's SAN.
#
#  Prints PASS or FAIL for each check and saves the RAW openssl/curl output of
#  every check to documentation/evidence/sec10/ (attach it to the report).
#  Exit code: 0 = every check passed, 1 = at least one FAIL / could not be
#  verified, 2 = usage error or stack not reachable.
#
#  Checks
#    1  cert and key at TLS_CERT_PATH / TLS_KEY_PATH match (public keys)
#       1b (extra) the cert nginx SERVES is the cert in that file, i.e. nginx was
#          restarted after the files were swapped
#    2  served cert is NOT self-signed (issuer != subject) and chains to <ca.pem>
#    3a SAN contains the host        3b cert is currently valid
#    4  TLS 1.2 / 1.3 handshake OK;  TLS 1.0 / 1.1 refused
#    5  weak suites AES128-SHA, DES-CBC3-SHA refused (handshake failure)
#    6  http://host answers 301 to https
#    7  backend NOT reachable on host port 8000
#    8  required security headers present on /  and  /api/health
#
#  A check that cannot be carried out (e.g. the local OpenSSL has no TLS 1.0
#  support, so nothing was ever sent to the server) is reported as FAIL with the
#  reason "COULD NOT VERIFY". It is never reported as PASS.
#
#  Optional environment (all have defaults):
#    TLS_CERT_PATH, TLS_KEY_PATH   as in .env / docker-compose.yml
#                                  (default ./secrets/server.crt, ./secrets/server.key)
#    HTTPS_PORT=443  HTTP_PORT=80  BACKEND_PORT=8000
#    EVIDENCE_DIR=documentation/evidence/sec10
#    OPENSSL=openssl               (OpenSSL 3.x required; macOS's LibreSSL is not enough)
#
#  The private key is only read by `openssl pkey -pubout` to derive its PUBLIC
#  key. It is never printed or saved.
# =============================================================================
set -u

# ---- Git Bash / MSYS on Windows -------------------------------------------
# MSYS rewrites arguments that look like POSIX paths before calling a Windows
# program such as openssl.exe. That is wanted for file paths (/c/x -> C:/x) but
# breaks certificate subjects ("/O=AidFlow/CN=x" -> "C:/Program Files/Git/O=...").
# So: keep path conversion ON (do not set MSYS_NO_PATHCONV), and exclude only
# arguments that start like a subject. No effect on Linux or macOS.
case "$(uname -s 2>/dev/null)" in
  MINGW*|MSYS*|CYGWIN*)
    unset MSYS_NO_PATHCONV
    export MSYS2_ARG_CONV_EXCL="/O=;/CN=;/C="
    ;;
esac
# native_path PATH: a path openssl.exe can open (C:/dir/file on Windows, unchanged elsewhere).
native_path() { if command -v cygpath >/dev/null 2>&1; then cygpath -m "$1"; else printf '%s\n' "$1"; fi; }

usage() { echo "Usage: $0 <ca.pem> [host]" >&2; exit 2; }
[ $# -ge 1 ] && [ $# -le 2 ] || usage
CA_ARG="$1"
HOST="${2:-localhost}"

# Resolve the CA path BEFORE changing directory (the user's cwd may differ).
[ -f "$CA_ARG" ] || { echo "ERROR: CA file not found: $CA_ARG" >&2; exit 2; }
CA="$(native_path "$(cd "$(dirname "$CA_ARG")" && pwd)/$(basename "$CA_ARG")")"
if grep -q "PRIVATE KEY" "$CA"; then
  echo "ERROR: $CA_ARG contains a private key. Pass the CA's PUBLIC certificate only." >&2
  exit 2
fi

cd "$(dirname "$0")/.." || exit 2          # repo root

OSSL="${OPENSSL:-openssl}"
HTTPS_PORT="${HTTPS_PORT:-443}"
HTTP_PORT="${HTTP_PORT:-80}"
BACKEND_PORT="${BACKEND_PORT:-8000}"
EVID="${EVIDENCE_DIR:-documentation/evidence/sec10}"

command -v "$OSSL" >/dev/null 2>&1 || { echo "ERROR: openssl not found" >&2; exit 2; }
command -v curl   >/dev/null 2>&1 || { echo "ERROR: curl not found" >&2; exit 2; }
OSSL_VER="$("$OSSL" version)"
case "$OSSL_VER" in
  "OpenSSL 3."*|"OpenSSL 4."*) ;;
  *) echo "ERROR: OpenSSL 3.x required, found: $OSSL_VER (set OPENSSL=/path/to/openssl)" >&2; exit 2 ;;
esac
"$OSSL" x509 -in "$CA" -noout 2>/dev/null || { echo "ERROR: $CA_ARG is not a PEM certificate" >&2; exit 2; }

# ---- certificate / key paths: environment, then .env, then default ---------
env_value() {   # env_value NAME DEFAULT   (reads .env like scripts/dev.sh; never sources it)
  local v="${!1:-}"
  [ -z "$v" ] && v="$(grep -E "^$1=" .env 2>/dev/null | head -1 | cut -d= -f2- || true)"
  echo "${v:-$2}"
}
CERT_FILE="$(env_value TLS_CERT_PATH ./secrets/server.crt)"
KEY_FILE="$(env_value TLS_KEY_PATH ./secrets/server.key)"

# ---- helpers ---------------------------------------------------------------
TMO=()
if command -v timeout >/dev/null 2>&1; then TMO=(timeout 25)
elif command -v gtimeout >/dev/null 2>&1; then TMO=(gtimeout 25); fi

WORK="$(mktemp -d)"; trap 'rm -rf "$WORK"' EXIT
mkdir -p "$EVID"
# Remove this script's own files from an earlier run so stale evidence cannot linger.
rm -f "$EVID"/[0-9][0-9]_*.txt "$EVID"/served_*.crt "$EVID"/summary.txt

NPASS=0; NFAIL=0; SUMMARY=""
say() { echo "$1"; SUMMARY="${SUMMARY}$1"$'\n'; }
pass() { NPASS=$((NPASS+1)); say "PASS  [$1] $2"; }
fail() { NFAIL=$((NFAIL+1)); say "FAIL  [$1] $2"; }
note() { say "        $1"; }

# run LOGFILE CMD...  -> appends "$ cmd", raw output and exit code to LOGFILE;
# leaves the output in $OUT and the exit code in $RC. stdin is always /dev/null.
OUT=""; RC=0
run() {
  local f="$1"; shift
  printf '$ %s\n' "$*" >> "$f"
  if [ "${FEED:-0}" -gt 0 ]; then
    # openssl s_client quits on stdin EOF, which can happen BEFORE a TLS 1.3 handshake
    # has finished (about 1 run in 3 in testing): truncated output. Keep stdin open
    # for a moment, then let it close.
    OUT="$( { sleep "$FEED"; } | ${TMO[@]+"${TMO[@]}"} "$@" 2>&1 )"; RC=$?
  else
    OUT="$(${TMO[@]+"${TMO[@]}"} "$@" 2>&1 </dev/null)"; RC=$?
  fi
  printf '%s\n[exit code %s]\n\n' "$OUT" "$RC" >> "$f"
}
epoch() { date -u -d "$1" +%s 2>/dev/null || date -j -u -f "%b %e %T %Y %Z" "$1" +%s 2>/dev/null; }

is_ip() { printf '%s' "$1" | grep -Eq '^[0-9]{1,3}(\.[0-9]{1,3}){3}$|^[0-9a-fA-F:]+:[0-9a-fA-F:]*$'; }
SNI=(-servername "$HOST"); is_ip "$HOST" && SNI=()     # SNI must not be an IP literal

say "check_tls.sh  host=$HOST  https=$HTTPS_PORT  http=$HTTP_PORT  backend-port=$BACKEND_PORT"
say "run at $(date -u '+%Y-%m-%d %H:%M:%S UTC')  |  $OSSL_VER  |  $(curl --version | head -1 | cut -d' ' -f1-2)"
say ""

# ---- fetch the certificate nginx actually serves ----------------------------
F0="$EVID/00_served_certificate.txt"
FEED=1 run "$F0" "$OSSL" s_client -connect "$HOST:$HTTPS_PORT" ${SNI[@]+"${SNI[@]}"} -showcerts
if ! printf '%s' "$OUT" | grep -q 'BEGIN CERTIFICATE'; then
  say "ERROR: no TLS server answering on $HOST:$HTTPS_PORT. Is the stack up (./scripts/dev.sh up)?"
  say "       Output saved in $F0"
  exit 2
fi
# Only the "Certificate chain" section: leaf first, then any intermediates the
# server sends. (-showcerts repeats the leaf afterwards; that copy is skipped.)
printf '%s\n' "$OUT" | awk -v d="$WORK" '
  /^Certificate chain/ {inch=1; next}
  /^Server certificate/ {inch=0}
  inch && /-----BEGIN CERTIFICATE-----/ {n++; f=sprintf("%s/c%d.pem", d, n)}
  inch && n {print > f}'
[ -s "$WORK/c1.pem" ] || { say "ERROR: could not parse the served certificate"; exit 2; }
# Public certificates only. Saved under the evidence folder (as .crt: *.pem is git-ignored)
# and used from there, so the logged commands show a stable path.
cp "$WORK/c1.pem" "$EVID/served_leaf.crt"; LEAF="$EVID/served_leaf.crt"
cat "$WORK"/c[2-9].pem > "$WORK/extra.pem" 2>/dev/null || : > "$WORK/extra.pem"
EXTRA=""
if [ -s "$WORK/extra.pem" ]; then cp "$WORK/extra.pem" "$EVID/served_intermediates.crt"; EXTRA="$EVID/served_intermediates.crt"; fi

# ============================================================================
# 1  cert and key match
# ============================================================================
F="$EVID/01_cert_key_match.txt"
if [ ! -f "$CERT_FILE" ] || [ ! -f "$KEY_FILE" ]; then
  fail 1 "cert and key match: file not found (cert=$CERT_FILE key=$KEY_FILE)"
else
  printf 'cert file: %s\nkey file:  %s\n(only PUBLIC keys are shown below; the private key is never printed)\n\n' "$CERT_FILE" "$KEY_FILE" > "$F"
  run "$F" "$OSSL" x509 -in "$CERT_FILE" -noout -pubkey;                CERT_PUB="$OUT"; R1=$RC
  run "$F" "$OSSL" pkey -in "$KEY_FILE" -pubout -passin pass:;           KEY_PUB="$OUT";  R2=$RC
  CH="$(printf '%s\n' "$CERT_PUB" | "$OSSL" dgst -sha256 | sed 's/^.*= //')"
  KH="$(printf '%s\n' "$KEY_PUB"  | "$OSSL" dgst -sha256 | sed 's/^.*= //')"
  printf 'sha256(public key of cert) = %s\nsha256(public key of key)  = %s\n' "$CH" "$KH" >> "$F"
  if [ $R1 -ne 0 ] || [ $R2 -ne 0 ]; then
    fail 1 "cert and key match: COULD NOT VERIFY (openssl could not read the cert or key; see $F)"
  elif [ "$CERT_PUB" = "$KEY_PUB" ]; then
    pass 1 "cert and key match (public key sha256 $(printf '%s' "$CH" | cut -c1-16)...)"
  else
    fail 1 "cert and key DO NOT match"
  fi
fi

# 1b  the served certificate is the one in the file (nginx restarted after a swap?)
F="$EVID/01b_served_equals_file.txt"
if [ -f "$CERT_FILE" ]; then
  run "$F" "$OSSL" x509 -in "$CERT_FILE" -noout -fingerprint -sha256;  FILE_FP="$OUT"
  run "$F" "$OSSL" x509 -in "$LEAF"      -noout -fingerprint -sha256;  SERVED_FP="$OUT"
  if [ "$FILE_FP" = "$SERVED_FP" ] && [ -n "$FILE_FP" ]; then
    pass 1b "nginx serves the certificate in $CERT_FILE"
  else
    fail 1b "nginx serves a DIFFERENT certificate than $CERT_FILE (run: docker compose restart nginx)"
  fi
else
  fail 1b "served-vs-file: COULD NOT VERIFY ($CERT_FILE not found)"
fi

# ============================================================================
# 2  not self-signed, chains to the given CA
# ============================================================================
F="$EVID/02_issuer_and_chain.txt"
run "$F" "$OSSL" x509 -in "$LEAF" -noout -subject -issuer -nameopt RFC2253
SUBJ="$("$OSSL" x509 -in "$LEAF" -noout -subject -nameopt RFC2253 | sed 's/^subject= *//')"
ISSR="$("$OSSL" x509 -in "$LEAF" -noout -issuer  -nameopt RFC2253 | sed 's/^issuer= *//')"
VARGS=(-CAfile "$CA" -no-CApath -no-CAstore -purpose sslserver)
[ -n "$EXTRA" ] && VARGS+=(-untrusted "$EXTRA")
run "$F" "$OSSL" verify "${VARGS[@]}" "$LEAF"
VERIFY_RC=$RC; VERIFY_OUT="$OUT"
if [ "$SUBJ" = "$ISSR" ]; then
  fail 2 "NOT self-signed: FAILED, the certificate IS self-signed (issuer == subject: $SUBJ)"
  note "this is the TEMPORARY dev certificate, or a certificate that was not issued by the CA"
elif [ $VERIFY_RC -ne 0 ]; then
  fail 2 "chains to the given CA: FAILED ($(printf '%s' "$VERIFY_OUT" | grep -m1 -E 'error|unable' | sed 's/^[^:]*: *//'))"
else
  pass 2 "not self-signed and chains to the given CA (issuer: $ISSR)"
fi

# ============================================================================
# 3  SAN contains host; currently valid
# ============================================================================
F="$EVID/03_san_and_validity.txt"
run "$F" "$OSSL" x509 -in "$LEAF" -noout -ext subjectAltName;  SAN_OUT="$OUT"; SAN_RC=$RC
if is_ip "$HOST"; then run "$F" "$OSSL" x509 -in "$LEAF" -noout -checkip "$HOST"
else                   run "$F" "$OSSL" x509 -in "$LEAF" -noout -checkhost "$HOST"; fi
if [ $SAN_RC -ne 0 ] || ! printf '%s' "$SAN_OUT" | grep -Eq 'DNS:|IP Address:'; then
  fail 3a "SAN contains host: certificate has no subjectAltName (clients reject CN-only certificates)"
elif printf '%s' "$OUT" | grep -q 'does match certificate'; then
  pass 3a "SAN contains the host \"$HOST\""
else
  fail 3a "SAN does NOT contain the host \"$HOST\" ($(printf '%s' "$SAN_OUT" | tail -1 | sed 's/^ *//'))"
fi

run "$F" "$OSSL" x509 -in "$LEAF" -noout -startdate -enddate
NB="$(printf '%s\n' "$OUT" | sed -n 's/^notBefore=//p')"; NA="$(printf '%s\n' "$OUT" | sed -n 's/^notAfter=//p')"
run "$F" "$OSSL" x509 -in "$LEAF" -noout -checkend 0
NOT_EXPIRED=$RC
NB_E="$(epoch "$NB")"; NOW="$(date -u +%s)"
if [ -z "$NB_E" ]; then
  fail 3b "currently valid: COULD NOT VERIFY (cannot parse notBefore: $NB)"
elif [ "$NB_E" -gt "$NOW" ]; then
  fail 3b "NOT yet valid (notBefore $NB)"
elif [ $NOT_EXPIRED -ne 0 ]; then
  fail 3b "EXPIRED (notAfter $NA)"
else
  NA_E="$(epoch "$NA")"
  if [ -n "$NA_E" ]; then pass 3b "currently valid ($NB to $NA, $(( (NA_E-NOW)/86400 )) days left)"
  else pass 3b "currently valid ($NB to $NA)"; fi
fi

# ============================================================================
# 4 / 5  protocol versions and weak suites
# ============================================================================
# attempt LOGFILE LABEL args...   Sets: ATT_PROTO ATT_CIPHER ATT_VERDICT
#   ATT_VERDICT = accepted | refused | unverifiable
#   refused only when the client really sent a ClientHello (written > 0), had no
#   local limitation, and the server (not the local OpenSSL) ended the handshake.
ATT_PROTO=""; ATT_CIPHER=""; ATT_VERDICT=""; ATT_DETAIL=""
attempt() {
  local f="$1"; shift
  FEED=1 run "$f" "$OSSL" s_client -connect "$HOST:$HTTPS_PORT" ${SNI[@]+"${SNI[@]}"} "$@"
  local nc wr
  # The "New, <ver>, Cipher is" line shows the cipher's MINIMUM version in OpenSSL 3
  # (a CBC suite over TLS 1.2 says TLSv1.0), so the negotiated protocol and suite
  # are read from the SSL-Session "Protocol" / "Cipher" lines instead.
  # A failed handshake prints "Cipher is (NONE)" and "Cipher : 0000".
  nc="$(printf '%s\n' "$OUT" | sed -n 's/^New, .*, Cipher is \(.*\)$/\1/p' | head -1)"
  ATT_PROTO="$(printf '%s\n' "$OUT" | sed -n 's/^ *Protocol *: *//p' | head -1)"
  ATT_CIPHER="$(printf '%s\n' "$OUT" | sed -n 's/^ *Cipher *: *//p' | head -1)"
  [ "$nc" = "(NONE)" ] && ATT_CIPHER="0000"
  wr="$(printf '%s\n' "$OUT" | sed -n 's/.*SSL handshake has read [0-9]* bytes and written \([0-9]*\) bytes.*/\1/p' | head -1)"
  ATT_DETAIL="$(printf '%s\n' "$OUT" | grep -Eo 'alert [a-z]+( [a-z]+)*|unexpected eof[a-z ]*|[Cc]onnection reset[a-z ]*' | head -1 | sed 's/ *$//')"
  if [ -n "$ATT_PROTO" ] && [ -n "$ATT_CIPHER" ] && [ "$ATT_CIPHER" != "0000" ] && [ "$ATT_CIPHER" != "(NONE)" ]; then
    ATT_VERDICT=accepted
  elif printf '%s' "$OUT" | grep -Eqi 'no protocols available|no cipher match|no ciphers available|unknown option|unrecognized flag|usage: s_client|invalid option|unsupported protocol'; then
    ATT_VERDICT=unverifiable; ATT_DETAIL="the local OpenSSL refused to try this"
  elif printf '%s' "$OUT" | grep -Eqi 'connection refused|connect:errno|getaddrinfo|timed out'; then
    ATT_VERDICT=unverifiable; ATT_DETAIL="could not connect"
  elif [ -z "$wr" ] || [ "$wr" = "0" ]; then
    ATT_VERDICT=unverifiable; ATT_DETAIL="nothing was sent to the server"
  elif [ -z "$ATT_DETAIL" ]; then
    # No server alert / close in the output: cannot tell a refusal from truncated output.
    ATT_VERDICT=unverifiable; ATT_DETAIL="no server alert or close seen in the output"
  else
    ATT_VERDICT=refused
  fi
}

expect_accept() {   # expect_accept ID LABEL LOG PROTO FLAG
  attempt "$3" "$5"
  if [ "$ATT_VERDICT" = accepted ] && [ "$ATT_PROTO" = "$4" ]; then pass "$1" "$2 accepted ($ATT_PROTO, $ATT_CIPHER)"
  elif [ "$ATT_VERDICT" = accepted ]; then fail "$1" "$2: negotiated $ATT_PROTO instead of $4"
  elif [ "$ATT_VERDICT" = unverifiable ]; then fail "$1" "$2: COULD NOT VERIFY ($ATT_DETAIL)"
  else fail "$1" "$2 REFUSED by the server (${ATT_DETAIL:-no detail}); clients need it"; fi
}
expect_refuse() {   # expect_refuse ID LABEL LOG [s_client args...]
  local id="$1" label="$2" log="$3"; shift 3
  attempt "$log" "$@"
  if [ "$ATT_VERDICT" = refused ]; then pass "$id" "$label refused by the server (${ATT_DETAIL:-connection closed})"
  elif [ "$ATT_VERDICT" = accepted ]; then fail "$id" "$label ACCEPTED by the server ($ATT_PROTO, $ATT_CIPHER)"
  else
    fail "$id" "$label: COULD NOT VERIFY ($ATT_DETAIL)"
    if [ "$ATT_DETAIL" = "the local OpenSSL refused to try this" ]; then
      note "your OpenSSL cannot offer this protocol/suite, so nothing was sent to the server."
      note "re-run with OPENSSL=/path/to/openssl built with 'enable-weak-ssl-ciphers' (and TLS 1.0/1.1 enabled)"
    fi
  fi
}

expect_accept 4a "TLS 1.2 handshake" "$EVID/04a_tls12.txt" TLSv1.2 -tls1_2
expect_accept 4b "TLS 1.3 handshake" "$EVID/04b_tls13.txt" TLSv1.3 -tls1_3
# -cipher 'ALL:@SECLEVEL=0' lowers only the CLIENT's own limits so OpenSSL 3 really
# attempts the old protocol; otherwise it refuses locally and proves nothing.
expect_refuse 4c "TLS 1.0 handshake" "$EVID/04c_tls10.txt" -tls1   -cipher 'ALL:@SECLEVEL=0'
expect_refuse 4d "TLS 1.1 handshake" "$EVID/04d_tls11.txt" -tls1_1 -cipher 'ALL:@SECLEVEL=0'
# Weak suites: offer ONLY that suite over TLS 1.2, so a failure can only be the server's.
expect_refuse 5a "suite AES128-SHA"    "$EVID/05a_aes128_sha.txt"    -tls1_2 -cipher 'AES128-SHA:@SECLEVEL=0'
expect_refuse 5b "suite DES-CBC3-SHA"  "$EVID/05b_des_cbc3_sha.txt"  -tls1_2 -cipher 'DES-CBC3-SHA:@SECLEVEL=0'

# ============================================================================
# 6  http -> https, 301
# ============================================================================
F="$EVID/06_http_redirect.txt"
run "$F" curl -sS --max-time 10 -o /dev/null -D - -w 'HTTP_CODE:%{http_code}\n' "http://$HOST:$HTTP_PORT/api/health"
CODE="$(printf '%s\n' "$OUT" | sed -n 's/^HTTP_CODE://p')"
LOC="$(printf '%s\n' "$OUT" | tr -d '\r' | sed -n 's/^[Ll]ocation: *//p' | head -1)"
if [ "$CODE" = "301" ] && printf '%s' "$LOC" | grep -q '^https://'; then
  pass 6 "http://$HOST:$HTTP_PORT redirects with 301 to $LOC"
elif [ "$CODE" = "301" ]; then
  fail 6 "301 but Location is not https (Location: ${LOC:-none})"
elif [ -z "$CODE" ] || [ "$CODE" = "000" ]; then
  fail 6 "COULD NOT VERIFY (no HTTP answer on $HOST:$HTTP_PORT; curl exit $RC)"
else
  fail 6 "http://$HOST:$HTTP_PORT answered $CODE instead of 301"
fi

# ============================================================================
# 7  backend not reachable on the host's port 8000
# ============================================================================
F="$EVID/07_backend_port.txt"
run "$F" curl -sS --connect-timeout 5 --max-time 8 -o /dev/null -w 'time_connect=%{time_connect} http_code=%{http_code}\n' "http://$HOST:$BACKEND_PORT/api/health"
TC="$(printf '%s\n' "$OUT" | sed -n 's/.*time_connect=\([0-9.]*\).*/\1/p' | tail -1)"
CONNECTED=0; [ -n "$TC" ] && [ "$TC" != "0.000000" ] && [ "$TC" != "0" ] && CONNECTED=1
if [ $CONNECTED -eq 1 ] || [ $RC -eq 0 ]; then
  fail 7 "backend IS reachable on $HOST:$BACKEND_PORT (it must only be reachable through nginx)"
elif [ $RC -eq 7 ]; then
  pass 7 "backend not reachable on $HOST:$BACKEND_PORT (connection refused)"
elif [ $RC -eq 28 ]; then
  pass 7 "backend not reachable on $HOST:$BACKEND_PORT (connect timed out, filtered)"
else
  fail 7 "COULD NOT VERIFY (curl exit $RC; see $F)"
fi

# ============================================================================
# 8  security headers on / and /api/health
# ============================================================================
REQUIRED="Strict-Transport-Security X-Content-Type-Options X-Frame-Options Referrer-Policy Content-Security-Policy"
check_headers() {   # check_headers ID PATH LOGFILE
  # -k on purpose: this check is about response headers only. Trust is judged by
  # check 2, so a certificate problem must not hide a header problem here.
  run "$3" curl -sk --max-time 15 -o /dev/null -D - -w 'HTTP_CODE:%{http_code}\n' "https://$HOST:$HTTPS_PORT$2"
  local code hdrs missing="" h
  code="$(printf '%s\n' "$OUT" | sed -n 's/^HTTP_CODE://p')"
  if [ -z "$code" ] || [ "$code" = "000" ]; then fail "$1" "headers on $2: COULD NOT VERIFY (no answer; curl exit $RC)"; return; fi
  hdrs="$(printf '%s\n' "$OUT" | tr -d '\r')"
  for h in $REQUIRED; do
    printf '%s\n' "$hdrs" | grep -Eiq "^$h: *[^ ]" || missing="$missing $h"
  done
  if [ -z "$missing" ]; then pass "$1" "all 5 security headers present on $2 (HTTP $code)"
  else fail "$1" "headers on $2 (HTTP $code) MISSING:$missing"; fi
}
check_headers 8a /           "$EVID/08a_headers_root.txt"
check_headers 8b /api/health "$EVID/08b_headers_api_health.txt"

# ============================================================================
# summary
# ============================================================================
say ""
say "$NPASS passed, $NFAIL failed.   Raw output: $EVID/"
if printf '%s' "$SUMMARY" | grep -q '^FAIL  \[2\]'; then
  say "NOTE: check 2 failed, so this run is NOT SEC-10 evidence (self-signed or untrusted certificate)."
fi
SERVED_FPR="$("$OSSL" x509 -in "$LEAF" -noout -fingerprint -sha256 2>/dev/null)"
{ printf '%s\n' "$SUMMARY"; echo "served certificate: $SERVED_FPR"; } > "$EVID/summary.txt"

[ "$NFAIL" -eq 0 ] && exit 0 || exit 1
