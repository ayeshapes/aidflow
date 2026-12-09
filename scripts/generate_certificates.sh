#!/usr/bin/env bash
# =============================================================================
#  generate_certificates.sh - AidFlow PKI (tickets W-01, W-03, A-05 finish)
#
#  Two-tier CA built with `openssl ca`:
#
#     AidFlow Root CA            offline: its key is passphrase-protected and is
#       |                        never mounted into any container
#       +-- AidFlow Intermediate CA   issues everything below; the backend gets
#             |                       its cert + key read-only to sign the CRL (D14)
#             +-- server certificate for nginx (localhost)         -> SEC-10
#             +-- one client certificate per field officer (RSA)   -> signing (D4/D7), mTLS (I-03)
#
#  Usage (from anywhere; paths are relative to the repo root):
#    ./scripts/generate_certificates.sh init                 root CA, intermediate CA, empty CRLs
#    ./scripts/generate_certificates.sh server [--force]     nginx certificate -> TLS_CERT_PATH / TLS_KEY_PATH
#    ./scripts/generate_certificates.sh officer <username>   key + certificate + .p12 for one officer
#    ./scripts/generate_certificates.sh sign-csr <username> <file.csr>
#                                                            certificate for a key that stays on the
#                                                            officer's device (Q2 option)
#    ./scripts/generate_certificates.sh root-crl             re-sign the root CRL (yearly)
#    ./scripts/generate_certificates.sh all                  init + server
#    ./scripts/generate_certificates.sh status               what exists, expiry dates
#
#  Passphrases (never put them on the command line, they end up in shell history):
#    ROOT_CA_PASSPHRASE  root key passphrase. If unset, openssl prompts for it.
#    P12_PASSWORD        export password for an officer .p12. If unset, openssl prompts.
#
#  Optional environment:
#    PKI_DIR=./secrets/pki        where everything is written (git-ignored)
#    TLS_CERT_PATH / TLS_KEY_PATH where `server` installs the nginx pair
#                                 (default ./secrets/server.crt, ./secrets/server.key; also read from .env)
#    SERVER_SAN="DNS:localhost,IP:127.0.0.1,IP:::1"   names in the server certificate
#    ROOT_DAYS=3650 INT_DAYS=1825 SERVER_DAYS=365 OFFICER_DAYS=365 ROOT_CRL_DAYS=365 INT_CRL_DAYS=30
#
#  Output (everything under secrets/, which Git ignores; check_no_private_keys.sh
#  skips secrets/ and fails on a key anywhere else):
#    secrets/pki/root_ca.crt                PUBLIC root certificate = the "ca.pem" for check_tls.sh
#    secrets/pki/ca_chain.crt               PUBLIC intermediate + root
#    secrets/pki/root/                      root key (encrypted), openssl database   NEVER share
#    secrets/pki/intermediate/ca.{crt,key}  issuing CA (key unencrypted: the backend signs CRLs)
#    secrets/pki/crl/                       root.crl.pem, intermediate.crl.pem, crl_bundle.pem
#    secrets/pki/server/                    server key, leaf, full chain
#    secrets/pki/officers/<user>/           <user>.key, <user>.crt, <user>.p12
#
#  After `officer`, record the certificate in the database so the API and
#  pki.is_valid know it (PUBLIC certificate only):
#    docker compose run --rm -T backend python -m app.pki_admin register --username <user> \
#        < secrets/pki/officers/<user>/<user>.crt
# =============================================================================
set -euo pipefail
cd "$(dirname "$0")/.."              # repo root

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

PKI="${PKI_DIR:-./secrets/pki}"
ROOT="$PKI/root"; INT="$PKI/intermediate"; CRL="$PKI/crl"
SRV="$PKI/server"; OFF="$PKI/officers"
ROOT_DAYS="${ROOT_DAYS:-3650}"; INT_DAYS="${INT_DAYS:-1825}"
SERVER_DAYS="${SERVER_DAYS:-365}"; OFFICER_DAYS="${OFFICER_DAYS:-365}"
ROOT_CRL_DAYS="${ROOT_CRL_DAYS:-365}"; INT_CRL_DAYS="${INT_CRL_DAYS:-30}"
SERVER_SAN="${SERVER_SAN:-DNS:localhost,IP:127.0.0.1,IP:::1}"
ORG="AidFlow Lab (CS-353)"
# openssl.cnf reads the server SAN from this variable and refuses to load if it is unset.
export AIDFLOW_SAN="DNS:localhost"

die()  { echo "ERROR: $*" >&2; exit 1; }
info() { echo "==> $*"; }

command -v openssl >/dev/null || die "openssl not found"
case "$(openssl version)" in
  "OpenSSL 3."*|"OpenSSL 4."*) ;;
  *) die "OpenSSL 3.x required, found: $(openssl version) (macOS: brew install openssl@3 and put it first in PATH)" ;;
esac

env_value() {   # env_value NAME DEFAULT  (environment, then .env, then default; never sources .env)
  local v="${!1:-}"
  [ -z "$v" ] && v="$(grep -E "^$1=" .env 2>/dev/null | head -1 | cut -d= -f2- || true)"
  echo "${v:-$2}"
}

# Passphrase arguments: env var if set, otherwise openssl asks on the terminal.
root_pass_in()  { if [ -n "${ROOT_CA_PASSPHRASE:-}" ]; then echo "-passin env:ROOT_CA_PASSPHRASE"; fi; }
root_pass_new() { if [ -n "${ROOT_CA_PASSPHRASE:-}" ]; then echo "-pass env:ROOT_CA_PASSPHRASE"; fi; }

# ---------------------------------------------------------------- openssl ca config
write_ca_config() {   # write_ca_config DIR POLICY CRL_DAYS
  local dir="$1" crl_days="$3"
  cat > "$dir/openssl.cnf" <<CNF
# Generated by scripts/generate_certificates.sh. Paths are relative to this folder.
[ ca ]
default_ca = CA_default

[ CA_default ]
dir               = .
certs             = \$dir/certs
new_certs_dir     = \$dir/newcerts
database          = \$dir/index.txt
serial            = \$dir/serial
crlnumber         = \$dir/crlnumber
certificate       = \$dir/ca.crt
private_key       = \$dir/ca.key
default_md        = sha256
default_crl_days  = $crl_days
preserve          = no
policy            = policy_$2
# Extensions come from the request only where we say so (SAN for sign-csr is NOT copied).
copy_extensions   = none
unique_subject    = no
email_in_dn       = no

[ policy_strict ]
organizationName        = match
organizationalUnitName  = optional
commonName              = supplied

[ policy_loose ]
organizationName        = optional
organizationalUnitName  = optional
commonName              = supplied

[ req ]
distinguished_name = req_dn
prompt             = no
[ req_dn ]
CN = placeholder

[ v3_root_ca ]
subjectKeyIdentifier   = hash
authorityKeyIdentifier = keyid:always
basicConstraints       = critical, CA:true, pathlen:1
keyUsage               = critical, keyCertSign, cRLSign

[ v3_intermediate_ca ]
subjectKeyIdentifier   = hash
authorityKeyIdentifier = keyid:always
basicConstraints       = critical, CA:true, pathlen:0
keyUsage               = critical, keyCertSign, cRLSign

[ v3_server ]
subjectKeyIdentifier   = hash
authorityKeyIdentifier = keyid,issuer
basicConstraints       = critical, CA:false
keyUsage               = critical, digitalSignature
extendedKeyUsage       = serverAuth
subjectAltName         = \${ENV::AIDFLOW_SAN}

[ v3_officer ]
subjectKeyIdentifier   = hash
authorityKeyIdentifier = keyid,issuer
basicConstraints       = critical, CA:false
# digitalSignature: TLS client auth (mTLS) and acknowledgment signatures (RSA-PSS, D4).
# nonRepudiation: the officer cannot later deny a signed acknowledgment.
keyUsage               = critical, digitalSignature, nonRepudiation
extendedKeyUsage       = clientAuth

[ crl_ext ]
authorityKeyIdentifier = keyid:always
CNF
}

init_ca_dir() {   # init_ca_dir DIR POLICY CRL_DAYS
  mkdir -p "$1/certs" "$1/newcerts"
  : > "$1/index.txt"
  echo "unique_subject = no" > "$1/index.txt.attr"
  echo 1000 > "$1/crlnumber"
  write_ca_config "$1" "$2" "$3"
}

# A fresh random 128-bit serial for every certificate (RFC 5280: unpredictable,
# positive, at most 20 bytes). A first byte of 0x10-0x7f keeps it positive and 16 bytes long.
next_serial() { printf '%02x%s\n' $(( (RANDOM % 0x70) + 0x10 )) "$(openssl rand -hex 15)" > "$1/serial"; }

# Run openssl ca inside the CA folder (its config uses relative paths).
ca_sign() {   # ca_sign CADIR EXT DAYS IN_CSR OUT_CRT [extra args...]
  local dir="$1" ext="$2" days="$3" csr out
  # Absolute paths (openssl runs inside the CA folder), in the form openssl can open on Windows too.
  csr="$(native_path "$(cd "$(dirname "$4")" && pwd)/$(basename "$4")")"
  out="$(native_path "$(cd "$(dirname "$5")" && pwd)/$(basename "$5")")"
  shift 5
  next_serial "$dir"
  ( cd "$dir" && openssl ca -batch -notext \
      -config openssl.cnf -extensions "$ext" -days "$days" -in "$csr" -out "$out" "$@" ) >/dev/null 2>"$dir/last_error.log" \
    || { cat "$dir/last_error.log" >&2; die "openssl ca failed (see above)"; }
  rm -f "$dir/last_error.log"
}

gen_int_crl() {
  ( cd "$INT" && openssl ca -batch -config openssl.cnf -gencrl -crldays "$INT_CRL_DAYS" -crlexts crl_ext \
      -out "../crl/intermediate.crl.pem" ) 2>/dev/null || die "could not create the intermediate CRL"
}
gen_root_crl() {
  # shellcheck disable=SC2046
  ( cd "$ROOT" && openssl ca -batch -config openssl.cnf -gencrl -crldays "$ROOT_CRL_DAYS" -crlexts crl_ext \
      $(root_pass_in) -out "../crl/root.crl.pem" ) || die "could not create the root CRL (wrong passphrase?)"
}
write_bundle() { cat "$CRL/intermediate.crl.pem" "$CRL/root.crl.pem" > "$CRL/crl_bundle.pem"; chmod 644 "$CRL"/*.pem; }

need_ca() { [ -f "$INT/ca.crt" ] && [ -f "$INT/ca.key" ] || die "no CA yet. Run: $0 init"; }

check_username() {
  [[ "$1" =~ ^[A-Za-z0-9._-]{1,64}$ ]] || die "username may contain only letters, digits, . _ - (max 64)"
}

# ---------------------------------------------------------------- commands
cmd_init() {
  # Refuse only once the CA is complete. A half-finished earlier run (root made, intermediate
  # failed) has issued nothing, so it is simply redone.
  [ -e "$INT/ca.crt" ] && die "a CA already exists in $PKI. Delete $PKI yourself to start over (this invalidates every certificate)."
  [ -e "$ROOT/ca.key" ] && info "Earlier init did not finish; starting the CA again from scratch"
  umask 077
  mkdir -p "$PKI" "$CRL" "$OFF" "$SRV" "$INT" || die "cannot create $PKI (if Docker created it as root: sudo chown -R \$USER $PKI)"
  # `docker compose up` before `init` makes Docker create the mounted folders, owned by root on Linux.
  local d; for d in "$PKI" "$CRL" "$INT"; do
    [ -w "$d" ] || die "$d is not writable (Docker probably created it). Run: sudo chown -R \$USER $PKI"
  done

  info "Root CA (RSA 4096, ${ROOT_DAYS} days, key encrypted with AES-256)"
  init_ca_dir "$ROOT" strict "$ROOT_CRL_DAYS"
  # shellcheck disable=SC2046
  openssl genpkey -quiet -algorithm RSA -pkeyopt rsa_keygen_bits:4096 -aes-256-cbc $(root_pass_new) \
      -out "$ROOT/ca.key" || die "root key generation failed"
  # shellcheck disable=SC2046
  ( cd "$ROOT" && openssl req -new -x509 -config openssl.cnf -extensions v3_root_ca -days "$ROOT_DAYS" \
      -key ca.key $(root_pass_in) -subj "/O=$ORG/OU=Certificate Authority/CN=AidFlow Root CA" -out ca.crt ) \
      || die "root certificate failed (wrong passphrase?)"

  info "Intermediate CA (RSA 3072, ${INT_DAYS} days), signed by the root"
  init_ca_dir "$INT" loose "$INT_CRL_DAYS"
  openssl genpkey -quiet -algorithm RSA -pkeyopt rsa_keygen_bits:3072 -out "$INT/ca.key"
  openssl req -new -key "$INT/ca.key" -subj "/O=$ORG/OU=Certificate Authority/CN=AidFlow Intermediate CA" \
      -out "$INT/ca.csr"
  # shellcheck disable=SC2046
  ca_sign "$ROOT" v3_intermediate_ca "$INT_DAYS" "$INT/ca.csr" "$INT/ca.crt" $(root_pass_in)
  openssl verify -CAfile "$ROOT/ca.crt" "$INT/ca.crt" >/dev/null || die "intermediate does not verify against the root"

  cp "$ROOT/ca.crt" "$PKI/root_ca.crt"
  cat "$INT/ca.crt" "$ROOT/ca.crt" > "$PKI/ca_chain.crt"
  chmod 644 "$PKI/root_ca.crt" "$PKI/ca_chain.crt" "$ROOT/ca.crt" "$INT/ca.crt"

  info "CRLs: root (${ROOT_CRL_DAYS} days) and intermediate (${INT_CRL_DAYS} days), both empty"
  gen_root_crl; gen_int_crl; write_bundle

  cat <<MSG

Root CA and intermediate CA created in $PKI
  PUBLIC root certificate (give this to clients / check_tls.sh): $PKI/root_ca.crt
  Root key: $ROOT/ca.key  (encrypted; keep the passphrase off this machine's history and out of chat)
Next: $0 server
MSG
}

cmd_server() {
  need_ca
  local force="${1:-}" cert key
  cert="$(env_value TLS_CERT_PATH ./secrets/server.crt)"
  key="$(env_value TLS_KEY_PATH ./secrets/server.key)"
  if [ -f "$cert" ] && [ "$force" != "--force" ]; then
    local s i
    s="$(openssl x509 -in "$cert" -noout -subject -nameopt RFC2253 2>/dev/null | sed 's/^subject= *//')"
    i="$(openssl x509 -in "$cert" -noout -issuer  -nameopt RFC2253 2>/dev/null | sed 's/^issuer= *//')"
    if [ "$s" != "$i" ]; then
      die "$cert is already a CA-issued certificate ($i). Use: $0 server --force"
    fi
    info "Replacing the TEMPORARY self-signed certificate at $cert"
  fi
  umask 077
  mkdir -p "$SRV"
  info "Server certificate (EC P-256, ${SERVER_DAYS} days), SAN: $SERVER_SAN"
  openssl genpkey -quiet -algorithm EC -pkeyopt ec_paramgen_curve:P-256 -out "$SRV/server.key"
  openssl req -new -key "$SRV/server.key" -subj "/O=$ORG/OU=AidFlow Web/CN=localhost" -out "$SRV/server.csr"
  AIDFLOW_SAN="$SERVER_SAN" ca_sign "$INT" v3_server "$SERVER_DAYS" "$SRV/server.csr" "$SRV/server.crt"
  cat "$SRV/server.crt" "$INT/ca.crt" > "$SRV/server_fullchain.crt"   # nginx sends leaf + intermediate
  openssl verify -CAfile "$PKI/root_ca.crt" -untrusted "$INT/ca.crt" -purpose sslserver "$SRV/server.crt" >/dev/null \
    || die "server certificate does not verify"

  mkdir -p "$(dirname "$cert")" "$(dirname "$key")"
  cp "$SRV/server_fullchain.crt" "$cert"; chmod 644 "$cert"
  cp "$SRV/server.key" "$key";            chmod 600 "$key"
  cat <<MSG

Server certificate installed for nginx:
  $cert   (leaf + intermediate)
  $key
Restart nginx to load it:   docker compose restart nginx
Then collect SEC-10 evidence: ./scripts/check_tls.sh $PKI/root_ca.crt
MSG
}

cmd_officer() {
  [ $# -eq 1 ] || die "usage: $0 officer <username>"
  check_username "$1"; need_ca
  local u="$1" d="$OFF/$1"
  [ -e "$d/$u.crt" ] && die "$d/$u.crt exists. Revoke the old one through the API first, then delete $d to re-issue."
  umask 077
  mkdir -p "$d"
  info "Officer certificate for '$u' (RSA 3072, ${OFFICER_DAYS} days, clientAuth + signing)"
  # RSA because acknowledgments are signed with RSA-PSS using this key (D4).
  openssl genpkey -quiet -algorithm RSA -pkeyopt rsa_keygen_bits:3072 -out "$d/$u.key"
  openssl req -new -key "$d/$u.key" -subj "/O=$ORG/OU=Field Officers/CN=$u" -out "$d/$u.csr"
  ca_sign "$INT" v3_officer "$OFFICER_DAYS" "$d/$u.csr" "$d/$u.crt"
  chmod 644 "$d/$u.crt"
  info "Packing $u.p12 (key + certificate + chain) for the officer's device / browser"
  local passout=()
  [ -n "${P12_PASSWORD:-}" ] && passout=(-passout env:P12_PASSWORD)
  openssl pkcs12 -export -inkey "$d/$u.key" -in "$d/$u.crt" -certfile "$PKI/ca_chain.crt" \
      -name "AidFlow $u" ${passout[@]+"${passout[@]}"} -out "$d/$u.p12" || die "p12 export failed"
  print_officer_next "$u"
}

cmd_sign_csr() {
  [ $# -eq 2 ] || die "usage: $0 sign-csr <username> <file.csr>"
  check_username "$1"; need_ca
  local u="$1" csr="$2" d="$OFF/$1"
  [ -f "$csr" ] || die "CSR not found: $csr"
  grep -q "PRIVATE KEY" "$csr" && die "$csr contains a private key; send only the CSR"
  openssl req -in "$csr" -noout -verify 2>/dev/null || die "CSR signature does not verify"
  local alg bits
  alg="$(openssl req -in "$csr" -noout -text | sed -n 's/^ *Public Key Algorithm: *//p' | head -1)"
  bits="$(openssl req -in "$csr" -noout -text | sed -n 's/.*Public-Key: (\([0-9]*\) bit).*/\1/p' | head -1)"
  [ "$alg" = "rsaEncryption" ] && [ "${bits:-0}" -ge 2048 ] || die "officer keys must be RSA >= 2048 bits (found: $alg ${bits:-?})"
  mkdir -p "$d"
  # The subject is set here, not taken from the CSR, so an officer cannot ask for someone else's name.
  ca_sign "$INT" v3_officer "$OFFICER_DAYS" "$csr" "$d/$u.crt" -subj "/O=$ORG/OU=Field Officers/CN=$u"
  chmod 644 "$d/$u.crt"
  print_officer_next "$u"
}

print_officer_next() {
  local u="$1"
  cat <<MSG

Issued: $OFF/$u/$u.crt  serial $(openssl x509 -in "$OFF/$u/$u.crt" -noout -serial | cut -d= -f2 | tr 'A-F' 'a-f' | sed 's/^0*//')
Record it in the database (public certificate only):
  docker compose run --rm -T backend python -m app.pki_admin register --username $u < $OFF/$u/$u.crt
MSG
  [ -f "$OFF/$u/$u.p12" ] && echo "Give $OFF/$u/$u.p12 to the officer over a secure channel; tell them the password separately."
  return 0
}

cmd_root_crl() { need_ca; gen_root_crl; [ -f "$CRL/intermediate.crl.pem" ] && write_bundle; info "root CRL re-signed"; }

cmd_status() {
  local f
  for f in "$PKI/root_ca.crt" "$INT/ca.crt" "$SRV/server.crt" "$OFF"/*/*.crt; do
    [ -f "$f" ] || continue
    printf '%-45s %s | %s\n' "$f" "$(openssl x509 -in "$f" -noout -subject -nameopt RFC2253 | sed 's/^subject= *//')" \
      "$(openssl x509 -in "$f" -noout -enddate)"
  done
  for f in "$CRL"/root.crl.pem "$CRL"/intermediate.crl.pem; do
    [ -f "$f" ] && printf '%-45s %s\n' "$f" "$(openssl crl -in "$f" -noout -nextupdate)"
  done
  return 0
}

case "${1:-help}" in
  init)      cmd_init ;;
  server)    shift; cmd_server "$@" ;;
  officer)   shift; cmd_officer "$@" ;;
  sign-csr)  shift; cmd_sign_csr "$@" ;;
  root-crl)  cmd_root_crl ;;
  all)       cmd_init; cmd_server --force ;;
  status)    cmd_status ;;
  *) sed -n '2,/^# =====/p' "$0" | sed 's/^# \{0,1\}//' | head -40; exit 2 ;;
esac
