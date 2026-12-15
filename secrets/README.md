# secrets/

This folder is git-ignored. Only this README is tracked.

It will hold local, sensitive material that must NEVER be committed:
- Root CA private key and certificate (Warisha, PKI)
- Server certificate and key for nginx
- Client certificates (.p12) issued to users
- Field-encryption key and signing keys
- Backup encryption passphrases

Share these with teammates only through a secure channel, never through Git.
Real configuration values belong in `.env` (also git-ignored).

Layout written by `scripts/generate_certificates.sh` (see documentation/pki.md):

    server.crt, server.key        nginx pair (TLS_CERT_PATH / TLS_KEY_PATH)
    pki/root_ca.crt               PUBLIC root certificate (safe to share)
    pki/root/                     root CA key (encrypted) + openssl database: never share, never mount
    pki/intermediate/             issuing CA; mounted read-only into the backend
    pki/crl/                      CRLs; the backend rewrites intermediate.crl.pem on revocation
    pki/server/, pki/officers/    issued keys, certificates and .p12 files
