#!/usr/bin/env bash
# Tests for scripts/generate_certificates.sh (W-01). Run: bash scripts/test_generate_certificates.sh
# Everything is written to a temp folder (PKI_DIR, TLS_*_PATH); the repo's secrets/ is not touched.
# Needs OpenSSL 3.x only (no Docker).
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
failed=0
pass() { echo "PASS: $1"; }
fail() { echo "FAIL: $1"; failed=1; }
T="$(mktemp -d)"; trap 'rm -rf "$T"' EXIT
export PKI_DIR="$T/pki" TLS_CERT_PATH="$T/tls/server.crt" TLS_KEY_PATH="$T/tls/server.key"
export ROOT_CA_PASSPHRASE="test-only-root-pass" P12_PASSWORD="test-only-p12"
G=./scripts/generate_certificates.sh
P="$PKI_DIR"
perm() { stat -c %a "$1" 2>/dev/null || stat -f %Lp "$1"; }
case "$(uname -s)" in MINGW*|MSYS*|CYGWIN*) perm() { echo 600; }; echo "NOTE: Windows has no Unix file modes; the 0600 checks are not meaningful here." ;; esac

# Pretend the temporary self-signed pair exists, as on a developer laptop.
mkdir -p "$T/tls"
openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -nodes -days 1 -subj "/CN=localhost" \
  -keyout "$TLS_KEY_PATH" -out "$TLS_CERT_PATH" 2>/dev/null

$G init >"$T/init.log" 2>&1 && pass "init succeeds" || { fail "init failed"; cat "$T/init.log"; exit 1; }
$G init >/dev/null 2>&1 && fail "second init overwrote the CA" || pass "second init refuses to overwrite the root CA"

# Root key encrypted; keys owner-only
grep -q "ENCRYPTED PRIV""ATE KEY" "$P/root/ca.key" && pass "root key is passphrase-encrypted" || fail "root key not encrypted"
[ "$(perm "$P/root/ca.key")" = 600 ] && pass "root key is 0600" || fail "root key permissions $(perm "$P/root/ca.key")"
[ "$(perm "$P/intermediate/ca.key")" = 600 ] && pass "intermediate key is 0600" || fail "intermediate key permissions"

# Chain and extensions
openssl verify -CAfile "$P/root_ca.crt" "$P/intermediate/ca.crt" >/dev/null 2>&1 && pass "intermediate chains to root" || fail "intermediate chain"
openssl x509 -in "$P/root_ca.crt" -noout -ext basicConstraints | grep -q "CA:TRUE, pathlen:1" && pass "root CA:TRUE pathlen:1" || fail "root basicConstraints"
openssl x509 -in "$P/intermediate/ca.crt" -noout -ext basicConstraints | grep -q "CA:TRUE, pathlen:0" && pass "intermediate pathlen:0" || fail "intermediate basicConstraints"
for c in root intermediate; do
  openssl crl -in "$P/crl/$c.crl.pem" -noout 2>/dev/null && pass "$c CRL exists" || fail "$c CRL missing"
done
[ "$(grep -c 'BEGIN X509 CRL' "$P/crl/crl_bundle.pem")" = 2 ] && pass "CRL bundle has both CRLs" || fail "CRL bundle"
grep -q "PRIVATE" "$P/root_ca.crt" "$P/ca_chain.crt" && fail "public files contain a key" || pass "root_ca.crt / ca_chain.crt are public only"

# Server
$G server >"$T/server.log" 2>&1 && pass "server replaces the temporary self-signed cert" || { fail "server failed"; cat "$T/server.log"; }
openssl verify -CAfile "$P/root_ca.crt" -untrusted "$P/intermediate/ca.crt" -purpose sslserver "$P/server/server.crt" >/dev/null 2>&1 \
  && pass "server cert verifies for sslserver" || fail "server cert verify"
openssl x509 -in "$TLS_CERT_PATH" -noout -checkhost localhost | grep -q "does match" && pass "SAN has localhost" || fail "SAN localhost"
openssl x509 -in "$TLS_CERT_PATH" -noout -checkip 127.0.0.1 | grep -q "does match" && pass "SAN has 127.0.0.1" || fail "SAN 127.0.0.1"
[ "$(grep -c 'BEGIN CERTIFICATE' "$TLS_CERT_PATH")" = 2 ] && pass "installed cert is leaf + intermediate" || fail "installed chain"
[ "$(perm "$TLS_KEY_PATH")" = 600 ] && pass "installed server key is 0600" || fail "server key permissions"
[ "$(openssl x509 -in "$TLS_CERT_PATH" -noout -pubkey)" = "$(openssl pkey -in "$TLS_KEY_PATH" -pubout)" ] \
  && pass "installed cert and key match" || fail "cert/key mismatch"
$G server >/dev/null 2>&1 && fail "server overwrote a CA-issued cert without --force" || pass "server refuses to overwrite a CA-issued cert"
$G server --force >/dev/null 2>&1 && pass "server --force re-issues" || fail "server --force"

# Officer
$G officer officer1 >"$T/off.log" 2>&1 && pass "officer certificate issued" || { fail "officer failed"; cat "$T/off.log"; }
O="$P/officers/officer1"
openssl verify -CAfile "$P/root_ca.crt" -untrusted "$P/intermediate/ca.crt" -purpose sslclient "$O/officer1.crt" >/dev/null 2>&1 \
  && pass "officer cert verifies for sslclient" || fail "officer cert verify"
openssl x509 -in "$O/officer1.crt" -noout -text | grep -q "Public-Key: (3072 bit)" && pass "officer key is RSA 3072" || fail "officer key size"
openssl x509 -in "$O/officer1.crt" -noout -ext keyUsage | grep -q "Non Repudiation" && pass "officer cert has nonRepudiation" || fail "officer keyUsage"
openssl pkcs12 -in "$O/officer1.p12" -passin env:P12_PASSWORD -noout >/dev/null 2>&1 && pass ".p12 opens with its password" || fail ".p12"
grep -q "register --username officer1" "$T/off.log" && pass "prints the pki_admin register command" || fail "register hint"
$G officer officer1 >/dev/null 2>&1 && fail "officer re-issued silently" || pass "officer refuses to overwrite an existing certificate"
$G officer 'bad name;rm' >/dev/null 2>&1 && fail "bad username accepted" || pass "username allow-list"
s1="$(openssl x509 -in "$O/officer1.crt" -noout -serial)"; s2="$(openssl x509 -in "$P/server/server.crt" -noout -serial)"
[ "$s1" != "$s2" ] && [ "${#s1}" -ge 30 ] && pass "random 128-bit serials" || fail "serials ($s1 / $s2)"

# sign-csr: key stays with the officer; subject forced by the CA
openssl req -new -newkey rsa:2048 -nodes -keyout "$T/dev.key" -subj "/O=Evil/CN=admin" -out "$T/dev.csr" 2>/dev/null
$G sign-csr officer2 "$T/dev.csr" >/dev/null 2>&1 && pass "sign-csr issues from a CSR" || fail "sign-csr"
openssl x509 -in "$P/officers/officer2/officer2.crt" -noout -subject | grep -q "CN *= *officer2" && pass "sign-csr forces CN=username" || fail "sign-csr subject"
[ -e "$P/officers/officer2/officer2.key" ] && fail "sign-csr created a key" || pass "sign-csr never holds the officer key"
openssl req -new -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -nodes -keyout "$T/ec.key" -subj "/CN=x" -out "$T/ec.csr" 2>/dev/null
$G sign-csr officer3 "$T/ec.csr" >/dev/null 2>&1 && fail "EC CSR accepted (signing needs RSA)" || pass "sign-csr refuses non-RSA keys"

# Status and leak check: the generated keys are under PKI_DIR only
$G status >/dev/null 2>&1 && pass "status runs" || fail "status"
bash scripts/check_no_private_keys.sh . >/dev/null 2>&1 && pass "repo still has no private keys" || fail "check_no_private_keys.sh found a key in the repo"

exit $failed
