#!/usr/bin/env bash
# Tests for scripts/check_tls.sh (ticket A-05 follow-up). Run: bash scripts/test_check_tls.sh
#
# Needs: openssl 3.x, curl, python3. The end-to-end part also needs an `nginx`
# binary; without it that part is SKIPPED (reported, not silently passed).
# No Docker and no running AidFlow stack needed: it starts a throwaway nginx on
# high ports with the REAL nginx/aidflow.conf and nginx/snippets/ (only ports,
# upstream addresses and certificate paths are rewritten), plus throwaway FAKE
# certificates created in a temp directory and deleted afterwards.
cd "$(dirname "$0")/.." || exit 1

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
REPO="$PWD"
failed=0; skipped=0
pass() { echo "PASS: $1"; }
fail() { echo "FAIL: $1"; failed=1; }
skip() { echo "SKIP: $1"; skipped=1; }
# has OUTPUT REGEX
has() { printf '%s\n' "$1" | grep -qE -- "$2"; }
assert() { has "$1" "$2" && pass "$3" || { fail "$3"; printf '%s\n' "$1" | sed 's/^/      | /' | head -40; }; }

T="$(mktemp -d)"
PIDS=""
cleanup() { for p in $PIDS; do kill "$p" 2>/dev/null; done; wait 2>/dev/null; rm -rf "$T"; }
trap cleanup EXIT

SCRIPT=scripts/check_tls.sh

# ---------------------------------------------------------------- static ----
[ -x $SCRIPT ] && pass "check_tls.sh is executable" || fail "check_tls.sh missing or not executable"
bash -n $SCRIPT && pass "check_tls.sh has valid bash syntax" || fail "syntax error"
# the private key must never be printed or copied: only `pkey -pubout` may read it
if grep -nE 'cat +"?\$KEY_FILE|cp +"?\$KEY_FILE|-text.*KEY_FILE|-noout.*-in +"?\$KEY_FILE|-in +"?\$KEY_FILE.*(-text|-modulus)' $SCRIPT; then
  fail "script reads the private key other than via pkey -pubout"; else pass "private key only used with pkey -pubout"; fi
grep -q 'pkey -in "\$KEY_FILE" -pubout' $SCRIPT && pass "key match uses public keys (pkey -pubout)" || fail "key match does not use pkey -pubout"

# ---------------------------------------------------------- argument errors --
out="$(bash $SCRIPT 2>&1)"; rc=$?
[ $rc -eq 2 ] && has "$out" 'Usage' && pass "no arguments -> usage, exit 2" || fail "no arguments should exit 2 with usage (rc=$rc)"
out="$(bash $SCRIPT "$T/nope.pem" 2>&1)"; rc=$?
[ $rc -eq 2 ] && has "$out" 'not found' && pass "missing CA file -> exit 2" || fail "missing CA file should exit 2 (rc=$rc)"
printf -- '-----BEGIN %s-----\nZmFrZQ==\n-----END %s-----\n' "PRIVATE KEY" "PRIVATE KEY" > "$T/looks_like_key.pem"
out="$(bash $SCRIPT "$T/looks_like_key.pem" 2>&1)"; rc=$?
[ $rc -eq 2 ] && has "$out" 'private key' && pass "a file containing a private key is refused as <ca.pem>" || fail "private key file must be refused (rc=$rc)"
printf 'not a certificate\n' > "$T/garbage.pem"
out="$(bash $SCRIPT "$T/garbage.pem" 2>&1)"; rc=$?
[ $rc -eq 2 ] && has "$out" 'not a PEM certificate' && pass "garbage CA file -> exit 2" || fail "garbage CA should exit 2 (rc=$rc)"

# ------------------------------------------------ nothing listening -> exit 2
openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -nodes -sha256 -days 2 \
  -keyout "$T/ca.key" -out "$T/ca.pem" -subj "/O=FAKE TEST CA - NOT REAL/CN=fake-test-ca" \
  -addext basicConstraints=critical,CA:TRUE -addext keyUsage=critical,keyCertSign 2>/dev/null
out="$(HTTPS_PORT=19 EVIDENCE_DIR="$T/ev1" bash $SCRIPT "$T/ca.pem" 2>&1)"; rc=$?
[ $rc -eq 2 ] && has "$out" 'no TLS server answering' && pass "no server -> exit 2 with a clear message" || fail "no server should exit 2 (rc=$rc)"

# ------------------------------------------------------------ end to end ----
command -v nginx >/dev/null 2>&1 || { skip "nginx binary not installed: end-to-end tests not run"; [ $failed -eq 0 ] && exit 0 || exit 1; }

SP=18443; HP=18080; UB=18001; UF=18002; BP=18999; WP=18444   # https, http, upstreams, closed backend port, weak server
FAKEPW=obviously-fake-test-password-not-real

KEYSPEC="ec -pkeyopt ec_paramgen_curve:prime256v1"
mkleaf() {   # mkleaf NAME DNS-SAN [DAYS]  -> $T/NAME.crt / $T/NAME.key, issued by the fake CA
  openssl req -new -newkey $KEYSPEC -nodes -keyout "$T/$1.key" \
    -out "$T/$1.csr" -subj "/O=FAKE TEST/CN=$2" 2>/dev/null
  printf 'subjectAltName=DNS:%s\nbasicConstraints=CA:FALSE\nkeyUsage=digitalSignature\nextendedKeyUsage=serverAuth\n' "$2" > "$T/$1.ext"
  openssl x509 -req -in "$T/$1.csr" -CA "$T/ca.pem" -CAkey "$T/ca.key" -CAcreateserial -days "${3:-2}" \
    -sha256 -extfile "$T/$1.ext" -out "$T/$1.crt" 2>/dev/null
}
mkleaf good localhost
mkleaf other localhost                       # a second pair, to build a mismatched cert/key combination
mkleaf wronghost not-this-host.example
mkleaf expired localhost 0
KEYSPEC="rsa:2048"; mkleaf rsa localhost; KEYSPEC="ec -pkeyopt ec_paramgen_curve:prime256v1"   # RSA pair: an ECDSA cert cannot use RSA-kex suites, so the insecure test server needs RSA
# Does THIS machine's OpenSSL even offer 3DES? (stock Ubuntu/Debian builds do not)
if openssl ciphers 'DES-CBC3-SHA:@SECLEVEL=0' >/dev/null 2>&1; then HAS3DES=1; else HAS3DES=0; fi
# the REAL temporary-cert script, pointed at temp paths
TLS_CERT_PATH="$T/selfsigned.crt" TLS_KEY_PATH="$T/selfsigned.key" bash scripts/dev_self_signed_cert.sh >/dev/null 2>&1

# Upstream stubs (stand-ins for backend and frontend).
cat > "$T/stub.py" <<'PY'
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer
body = sys.argv[2].encode()
class H(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200); self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
    def log_message(self, *a): pass
HTTPServer(("127.0.0.1", int(sys.argv[1])), H).serve_forever()
PY
python3 "$T/stub.py" $UB '{"status":"ok","db":true}' & PIDS="$PIDS $!"
python3 "$T/stub.py" $UF '<html></html>' & PIDS="$PIDS $!"

# nginx: the real config with only environment-specific values rewritten.
render_conf() {   # render_conf CRT KEY OUTFILE
  sed -e '/^resolver /d' \
      -e "s#listen 80 default_server;#listen 127.0.0.1:$HP default_server;#" \
      -e "s#listen 443 ssl default_server;#listen 127.0.0.1:$SP ssl default_server;#" \
      -e "s#http://backend:8000#http://127.0.0.1:$UB#" -e "s#http://frontend:5173#http://127.0.0.1:$UF#" \
      -e "s#/etc/nginx/certs/server.crt#$1#" -e "s#/etc/nginx/certs/server.key#$2#" \
      -e "s#/etc/nginx/snippets/#$REPO/nginx/snippets/#" nginx/aidflow.conf > "$3"
}
start_nginx() {   # start_nginx CRT KEY
  mkdir -p "$T/nx/logs"; render_conf "$1" "$2" "$T/nx/site.conf"
  cat > "$T/nx/nginx.conf" <<EOF
worker_processes 1; pid $T/nx/nginx.pid; error_log $T/nx/error.log;
events { worker_connections 64; }
http { access_log off; client_body_temp_path $T/nx/b; proxy_temp_path $T/nx/p; fastcgi_temp_path $T/nx/f; uwsgi_temp_path $T/nx/u; scgi_temp_path $T/nx/s;
  include $T/nx/site.conf; }
EOF
  nginx -p "$T/nx" -c "$T/nx/nginx.conf" 2>"$T/nx/start.err" || { cat "$T/nx/start.err"; return 1; }
  sleep 1
}
stop_nginx() { [ -f "$T/nx/nginx.pid" ] && kill "$(cat "$T/nx/nginx.pid")" 2>/dev/null; sleep 0.5; rm -f "$T/nx/nginx.pid"; }

ENVV() { echo "HTTPS_PORT=$SP HTTP_PORT=$HP BACKEND_PORT=$BP"; }
run_check() {   # run_check CA CERTFILE KEYFILE [HOST]   -> $out, $rc
  out="$(env $(ENVV) TLS_CERT_PATH="$2" TLS_KEY_PATH="$3" EVIDENCE_DIR="$T/evidence" bash $SCRIPT "$1" ${4:-localhost} 2>&1)"; rc=$?
}

# ---- A. CA-issued cert, correct key: everything passes ----------------------
echo "--- A. CA-issued certificate (fake CA), good config"
start_nginx "$T/good.crt" "$T/good.key" || { fail "could not start nginx with the real config"; exit 1; }
run_check "$T/ca.pem" "$T/good.crt" "$T/good.key"
for id in 1 1b 2 3a 3b 4a 4b 4c 4d 5a 6 7 8a 8b; do
  assert "$out" "^PASS  \[$id\] " "A: check $id PASS"
done
if [ $HAS3DES -eq 1 ]; then
  assert "$out" '^PASS  \[5b\] ' "A: check 5b PASS (3DES offered by the client, refused by nginx)"
  [ $rc -eq 0 ] && pass "A: exit code 0" || fail "A: expected exit 0, got $rc"
else
  skip "this OpenSSL has no 3DES: 5b cannot be exercised here; it must be reported as FAIL/COULD NOT VERIFY, never PASS"
  assert "$out" '^FAIL  \[5b\] .*COULD NOT VERIFY' "A: check 5b is FAIL (COULD NOT VERIFY) when the client has no 3DES"
  [ $rc -eq 1 ] && pass "A: exit code 1 (5b unverifiable)" || fail "A: expected exit 1, got $rc"
fi
has "$out" '^FAIL' && [ $HAS3DES -eq 1 ] && { fail "A: no FAIL line expected"; echo "$out" | sed 's/^/      | /'; } || pass "A: no FAIL line"
has "$out" 'NOT SEC-10 evidence' && fail "A: must not print the not-evidence note" || pass "A: no 'not evidence' note for a good run"

# evidence files
ls "$T/evidence"/01_cert_key_match.txt "$T/evidence"/02_issuer_and_chain.txt "$T/evidence"/04c_tls10.txt \
   "$T/evidence"/05b_des_cbc3_sha.txt "$T/evidence"/08b_headers_api_health.txt "$T/evidence"/summary.txt >/dev/null 2>&1 \
  && pass "A: raw evidence files written" || fail "A: evidence files missing"
has "$(cat "$T/evidence/04c_tls10.txt")" '^\$ openssl s_client .*-tls1 .*SECLEVEL=0' && pass "A: evidence records the exact openssl command" || fail "A: evidence lacks the command"
has "$(cat "$T/evidence/04c_tls10.txt")" 'alert protocol version|alert' && pass "A: evidence shows the server's alert for TLS 1.0" || fail "A: no alert in TLS 1.0 evidence"
has "$(cat "$T/evidence"/*.txt)" 'PRIVATE KEY' && fail "A: evidence contains private-key material" || pass "A: evidence contains no private key"
has "$(cat "$T/evidence/summary.txt")" '[0-9]+ passed, [0-9]+ failed' && pass "A: summary file written" || fail "A: summary missing"

# relative CA path and a different cwd still work
rel="$( cd "$T" && env $(ENVV) TLS_CERT_PATH="$T/good.crt" TLS_KEY_PATH="$T/good.key" EVIDENCE_DIR="$T/evidence" bash "$REPO/$SCRIPT" ca.pem localhost 2>&1 )"
assert "$rel" '^PASS  \[2\] ' "A: relative ca.pem from another cwd works"

# stale evidence from an earlier run is removed
echo stale > "$T/evidence/04c_tls10.txt.bak"; touch "$T/evidence/09_old.txt"
run_check "$T/ca.pem" "$T/good.crt" "$T/good.key"
[ ! -e "$T/evidence/09_old.txt" ] && pass "A: stale numbered evidence files are cleared on each run" || fail "A: stale evidence left behind"

# ---- A2. wrong CA given: chain must FAIL ------------------------------------
echo "--- A2. certificate not issued by the given CA"
openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -nodes -sha256 -days 2 \
  -keyout "$T/ca2.key" -out "$T/ca2.pem" -subj "/O=FAKE OTHER CA/CN=fake-other-ca" \
  -addext basicConstraints=critical,CA:TRUE -addext keyUsage=critical,keyCertSign 2>/dev/null
run_check "$T/ca2.pem" "$T/good.crt" "$T/good.key"
assert "$out" '^FAIL  \[2\] .*chains to the given CA' "A2: wrong CA -> check 2 FAIL (chain)"
[ $rc -eq 1 ] && pass "A2: exit code 1" || fail "A2: expected exit 1, got $rc"

# ---- B. cert and key mismatch ------------------------------------------------
echo "--- B. cert/key files that do not match (nginx still serves the good pair)"
run_check "$T/ca.pem" "$T/good.crt" "$T/other.key"
assert "$out" '^FAIL  \[1\] .*DO NOT match' "B: mismatched key -> check 1 FAIL"
assert "$out" '^PASS  \[1b\] ' "B: served cert still equals the cert file (1b PASS)"
run_check "$T/ca.pem" "$T/other.crt" "$T/other.key"
assert "$out" '^PASS  \[1\] ' "B2: matching other pair -> check 1 PASS"
assert "$out" '^FAIL  \[1b\] .*DIFFERENT certificate' "B2: files swapped but nginx not restarted -> 1b FAIL"
run_check "$T/ca.pem" "$T/missing.crt" "$T/missing.key"
assert "$out" '^FAIL  \[1\] .*file not found' "B3: missing files -> check 1 FAIL"
echo "garbage" > "$T/garbage.key"
run_check "$T/ca.pem" "$T/good.crt" "$T/garbage.key"
assert "$out" '^FAIL  \[1\] .*COULD NOT VERIFY' "B4: unreadable key -> FAIL, not PASS"

# ---- C. host not in SAN -------------------------------------------------------
echo "--- C. host not in the certificate SAN"
run_check "$T/ca.pem" "$T/good.crt" "$T/good.key" 127.0.0.1
assert "$out" '^FAIL  \[3a\] .*does NOT contain the host "127.0.0.1"' "C: IP not in SAN -> check 3a FAIL"
stop_nginx

# ---- D. the TEMPORARY self-signed cert: check 2 must FAIL ----------------------
echo "--- D. TEMPORARY self-signed certificate (from scripts/dev_self_signed_cert.sh)"
start_nginx "$T/selfsigned.crt" "$T/selfsigned.key"
cp "$T/selfsigned.crt" "$T/selfsigned_as_ca.pem"      # the documented dev workflow: cp server.crt ca.pem
run_check "$T/selfsigned_as_ca.pem" "$T/selfsigned.crt" "$T/selfsigned.key"
assert "$out" '^FAIL  \[2\] .*self-signed' "D: self-signed cert -> check 2 FAIL"
assert "$out" 'NOT SEC-10 evidence' "D: output says this run is not SEC-10 evidence"
[ $rc -eq 1 ] && pass "D: exit code 1" || fail "D: expected exit 1, got $rc"
for id in 1 1b 3a 3b 4a 4b 4c 4d 5a 6 7 8a 8b; do
  assert "$out" "^PASS  \[$id\] " "D: check $id still PASS"
done
stop_nginx

# ---- E. expired certificate ------------------------------------------------------
echo "--- E. expired certificate"
sleep 2
start_nginx "$T/expired.crt" "$T/expired.key"
run_check "$T/ca.pem" "$T/expired.crt" "$T/expired.key"
assert "$out" '^FAIL  \[3b\] .*EXPIRED' "E: expired cert -> check 3b FAIL"
stop_nginx

# ---- G. CA-issued via an INTERMEDIATE: nginx serves leaf+intermediate --------------
echo "--- G. certificate issued by an intermediate CA, served as a chain"
openssl req -new -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -nodes -keyout "$T/int.key" -out "$T/int.csr" \
  -subj "/O=FAKE TEST CA - NOT REAL/CN=fake-intermediate" 2>/dev/null
printf 'basicConstraints=critical,CA:TRUE,pathlen:0\nkeyUsage=critical,keyCertSign\n' > "$T/int.ext"
openssl x509 -req -in "$T/int.csr" -CA "$T/ca.pem" -CAkey "$T/ca.key" -CAcreateserial -days 2 -sha256 -extfile "$T/int.ext" -out "$T/int.crt" 2>/dev/null
openssl req -new -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -nodes -keyout "$T/chained.key" -out "$T/chained.csr" -subj "/O=FAKE TEST/CN=localhost" 2>/dev/null
printf 'subjectAltName=DNS:localhost\nbasicConstraints=CA:FALSE\nkeyUsage=digitalSignature\nextendedKeyUsage=serverAuth\n' > "$T/chained.ext"
openssl x509 -req -in "$T/chained.csr" -CA "$T/int.crt" -CAkey "$T/int.key" -CAcreateserial -days 2 -sha256 -extfile "$T/chained.ext" -out "$T/chained_leaf.crt" 2>/dev/null
cat "$T/chained_leaf.crt" "$T/int.crt" > "$T/chained.crt"
start_nginx "$T/chained.crt" "$T/chained.key"
run_check "$T/ca.pem" "$T/chained.crt" "$T/chained.key"
assert "$out" '^PASS  \[2\] .*chains to the given CA' "G: leaf -> intermediate -> root verifies using the served chain"
assert "$out" '^PASS  \[1\] ' "G: check 1 works with a fullchain cert file"
assert "$out" '^PASS  \[1b\] ' "G: check 1b compares the leaf, not the whole chain"
[ -s "$T/evidence/served_intermediates.crt" ] && pass "G: served intermediate saved as evidence" || fail "G: intermediate not saved"
stop_nginx

# ---- F. checks must be able to FAIL: a deliberately bad server -------------------
echo "--- F. insecure server: weak protocols/suites, no headers, http not redirected, backend port open"
python3 - "$HP" "$BP" > /dev/null 2>&1 <<'PY' &
import sys, threading
from http.server import BaseHTTPRequestHandler, HTTPServer
class H(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200); self.send_header("Content-Length","2"); self.end_headers(); self.wfile.write(b"ok")
    def log_message(self,*a): pass
for p in sys.argv[1:]:
    threading.Thread(target=HTTPServer(("127.0.0.1",int(p)),H).serve_forever, daemon=True).start()
threading.Event().wait()
PY
PIDS="$PIDS $!"
openssl s_server -accept $WP -cert "$T/rsa.crt" -key "$T/rsa.key" -www -quiet \
  -min_protocol TLSv1 -cipher 'ALL:@SECLEVEL=0' >/dev/null 2>&1 & PIDS="$PIDS $!"
sleep 1
out="$(HTTPS_PORT=$WP HTTP_PORT=$HP BACKEND_PORT=$BP TLS_CERT_PATH="$T/rsa.crt" TLS_KEY_PATH="$T/rsa.key" EVIDENCE_DIR="$T/evidence_bad" bash $SCRIPT "$T/ca.pem" localhost 2>&1)"; rc=$?
[ $rc -eq 1 ] && pass "F: exit code 1" || fail "F: expected exit 1, got $rc"
assert "$out" '^FAIL  \[6\] .*answered 200 instead of 301' "F: http not redirected -> check 6 FAIL"
assert "$out" '^FAIL  \[7\] .*backend IS reachable' "F: backend port open -> check 7 FAIL"
assert "$out" '^FAIL  \[8a\] .*MISSING' "F: no security headers -> check 8a FAIL"
assert "$out" '^FAIL  \[5a\] .*ACCEPTED' "F: weak suite AES128-SHA accepted -> check 5a FAIL"
if has "$out" '^FAIL  \[4c\] .*COULD NOT VERIFY'; then
  skip "F: this OpenSSL build cannot run a TLS 1.0 server, so 4c/4d negative case not exercised"
else
  assert "$out" '^FAIL  \[4c\] .*ACCEPTED' "F: TLS 1.0 accepted -> check 4c FAIL"
  assert "$out" '^FAIL  \[4d\] .*ACCEPTED' "F: TLS 1.1 accepted -> check 4d FAIL"
fi

echo
[ $failed -eq 0 ] && echo "All check_tls tests passed${skipped:+ (some SKIPPED, see above)}." || echo "Some check_tls tests FAILED."
exit $failed
