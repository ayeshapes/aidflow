#!/usr/bin/env bash
# Static checks for ticket A-05 (nginx + HTTPS). Run: bash scripts/test_a05_config.sh
# Reads the config files only; it does not need Docker or a running stack.
cd "$(dirname "$0")/.." || exit 1
failed=0
pass() { echo "PASS: $1"; }
fail() { echo "FAIL: $1"; failed=1; }
has()  { grep -qE -- "$2" "$1"; }

CONF=nginx/aidflow.conf
SEC=nginx/snippets/security_headers.conf
PRX=nginx/snippets/proxy_common.conf
ALL="$CONF $SEC $PRX"

# 1. compose: nginx service, 80/443, backend not published
has docker-compose.yml '^  nginx:'            && pass "nginx service exists" || fail "nginx service missing"
has docker-compose.yml '"443:443"'            && pass "443 published"        || fail "443 not published"
has docker-compose.yml '"80:80"'              && pass "80 published"         || fail "80 not published"
if awk '/^  backend:/{b=1;next} /^  [a-z]+:/{b=0} b&&/^    ports:/{f=1} END{exit !f}' docker-compose.yml; then
  fail "backend still publishes a host port"; else pass "backend publishes no host port"; fi
grep -q "8000:8000" docker-compose.yml && fail "8000:8000 still in compose" || pass "no 8000:8000 mapping"

# 2. cert and key: read-only, paths from env, created only if present
for v in TLS_CERT_PATH TLS_KEY_PATH; do
  has docker-compose.yml "\\\$\\{$v:-" && pass "$v used in compose" || fail "$v not used in compose"
  has .env.example "^$v=" && pass "$v in .env.example" || fail "$v missing from .env.example"
done
n=$(grep -c 'read_only: true' docker-compose.yml); [ "$n" -ge 2 ] && pass "cert and key mounts are read_only" || fail "cert/key not both read_only"
has docker-compose.yml 'create_host_path: false' && pass "missing cert fails loudly" || fail "create_host_path: false missing"
has docker-compose.yml './secrets:' && fail "whole secrets/ folder mounted" || pass "secrets/ folder is not mounted as a whole"

# 3. TLS
has $CONF 'ssl_protocols +TLSv1\.2 TLSv1\.3;' && pass "TLS 1.2 and 1.3 only" || fail "ssl_protocols"
has $CONF 'listen 443 ssl' && pass "listens on 443 ssl" || fail "443 listener"
has $CONF 'return 301 https://' && pass "80 redirects to https" || fail "redirect"
if grep -E '^ *ssl_ciphers' $CONF | grep -qiE 'CBC|3DES|RC4|NULL|EXPORT|MD5|aRSA|:AES[0-9]|!?kRSA|DES'; then
  fail "weak cipher in ssl_ciphers"; else pass "ssl_ciphers has only ECDHE + AEAD suites"; fi
grep -E '^ *ssl_ciphers' $CONF | grep -qvE 'ECDHE' && fail "non-ECDHE suite" || pass "all suites are ECDHE"

# 4. Security headers (set 'always')
has $SEC 'Strict-Transport-Security.*always'   && pass "HSTS"                    || fail "HSTS"
has $SEC 'X-Content-Type-Options "nosniff".*always' && pass "X-Content-Type-Options" || fail "X-Content-Type-Options"
has $SEC 'X-Frame-Options.*always'             && pass "X-Frame-Options"         || fail "X-Frame-Options"
has $SEC 'Referrer-Policy.*always'             && pass "Referrer-Policy"         || fail "Referrer-Policy"
n=$(grep -c 'add_header Content-Security-Policy' $CONF); [ "$n" -ge 3 ] && pass "CSP on every location" || fail "CSP missing on a location"

# 5. Routing
has $CONF 'location /api/ ' && pass "/api/ location" || fail "/api/ location"
has $CONF 'http://backend:8000'  && pass "/api/ -> backend:8000" || fail "backend upstream"
has $CONF 'http://frontend:5173' && pass "/ -> frontend"         || fail "frontend upstream"

# 6. Anti-spoofing: EVERY location with proxy_pass includes proxy_common.conf,
#    and that file blanks both headers. (A location that sets its own
#    proxy_set_header loses inherited ones, so this must be per location.)
#    Since Phase 6 (mTLS) the headers are OVERWRITTEN from nginx's own handshake
#    variables instead of blanked; either way a client value never passes through.
has $PRX 'proxy_set_header X-SSL-Client-Verify +\$ssl_client_verify;' && pass "X-SSL-Client-Verify set from \$ssl_client_verify" || fail "X-SSL-Client-Verify not overwritten"
has $PRX 'proxy_set_header X-SSL-Client-S-DN +\$ssl_client_s_dn;'     && pass "X-SSL-Client-S-DN set from \$ssl_client_s_dn"     || fail "X-SSL-Client-S-DN not overwritten"
has $PRX 'proxy_set_header X-SSL-Client-Serial +\$ssl_client_serial;' && pass "X-SSL-Client-Serial set from \$ssl_client_serial" || fail "X-SSL-Client-Serial not overwritten"
grep -E 'X-SSL' $ALL | grep -qiE '\$http_' && fail "an X-SSL header is copied from the client" || pass "no X-SSL header copied from the client"
bad=$(awk '/^ *location /{inloc=1; inc=0; pp=0} inloc&&/proxy_common\.conf/{inc=1} inloc&&/proxy_pass/{pp=1} inloc&&/^    }/{ if(pp&&!inc) print "x"; inloc=0 }' $CONF)
[ -z "$bad" ] && pass "every proxy_pass location includes proxy_common.conf" || fail "a proxy_pass location lacks proxy_common.conf"
grep -n 'proxy_set_header X-SSL' $CONF | grep -q . && fail "aidflow.conf sets an X-SSL header itself (only proxy_common.conf may)" || pass "X-SSL headers set only in proxy_common.conf"

# 6b. mTLS (Phase 6): optional client certificates, our chain, both CRLs, public files read-only
has $CONF 'ssl_verify_client +optional;'                          && pass "ssl_verify_client optional"   || fail "ssl_verify_client optional missing"
has $CONF 'ssl_client_certificate +/etc/nginx/pki/ca_chain.crt;'   && pass "client CA = ca_chain.crt"     || fail "ssl_client_certificate missing"
has $CONF 'ssl_crl +/etc/nginx/pki/crl/crl_bundle.pem;'           && pass "ssl_crl = crl_bundle.pem"     || fail "ssl_crl missing"
has docker-compose.yml 'source: \./secrets/pki/ca_chain\.crt'     && pass "ca_chain.crt mounted"          || fail "ca_chain.crt not mounted"
has docker-compose.yml 'source: \./secrets/pki/crl$'              && pass "CRL folder mounted"            || fail "CRL folder not mounted into nginx"
awk '/^  nginx:/{n=1;next} /^  [a-z]+:/{n=0} n&&/source: .\/secrets\/pki\//{s=1;next} n&&s&&/read_only: true/{c++;s=0} END{exit !(c>=2)}' docker-compose.yml \
  && pass "nginx PKI mounts are read_only" || fail "an nginx PKI mount is not read_only"
awk '/^  nginx:/{n=1;next} /^  [a-z]+:/{n=0} n&&/secrets\/pki\/(intermediate|officers|root)/{f=1} END{exit !f}' docker-compose.yml \
  && fail "nginx mounts a CA key or officer folder" || pass "nginx gets no CA key or officer key folder"

# 5b. Upload size: receipts are up to 5 MB, nginx's default is 1 MB
awk '/location \/api\/ /{f=1} f&&/client_max_body_size +6m;/{ok=1} f&&/^    }/{f=0} END{exit !ok}' $CONF \
  && pass "/api/ allows 6m request bodies" || fail "client_max_body_size 6m missing in /api/"

# 5c. PKI mounts (W-03): intermediate read-only, root CA never mounted
has docker-compose.yml '\./secrets/pki/intermediate:/run/pki/intermediate:ro' && pass "intermediate CA mounted read-only" || fail "intermediate CA mount"
has docker-compose.yml 'secrets/pki/root' && fail "root CA folder is mounted" || pass "root CA folder is never mounted"
has docker-compose.yml '\./secrets/pki:' && fail "whole PKI folder mounted" || pass "PKI folder is not mounted as a whole"

# 7. Temporary cert script
[ -x scripts/dev_self_signed_cert.sh ] && pass "dev_self_signed_cert.sh is executable" || fail "cert script missing/not executable"
grep -q "TEMPORARY" scripts/dev_self_signed_cert.sh && pass "cert script says TEMPORARY" || fail "cert script not labelled TEMPORARY"
grep -qx "secrets/\*" .gitignore && pass "secrets/* is git-ignored" || fail "secrets/* not git-ignored"

exit $failed
