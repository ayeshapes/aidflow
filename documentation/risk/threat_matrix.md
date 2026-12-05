# AidFlow threat matrix (NIST SP 800-30 steps 2b to 2d)

Status: **starting values, team to confirm.** Threat source types follow NIST SP 800-30
Rev. 1 Appendix D (adversarial, accidental, structural, environmental). Asset ids are from
[asset_register.md](asset_register.md); risk ids are from [risk_register.csv](risk_register.csv).
CIA property: C confidentiality, I integrity, A availability.

| # | threat source | threat event | vulnerability | asset | CIA | risk |
|---|---|---|---|---|---|---|
| T01 | Adversarial: privileged insider (admin) | Alters a donation amount or donor, or voids a valid donation, to hide diversion | Admin may edit donations by design; audit chain (SEC-08) not built, so audit rows could be edited in the database | A10, A16 | I | R01 |
| T02 | Adversarial: outsider or lower-privilege insider | Calls PATCH/POST /donations without the edit capability or with a stolen token | Missing or wrong route guard; long-lived token | A10, A04 | I | R01 |
| T03 | Adversarial: insider (warehouse) or supplier | Uploads a fabricated receipt to justify an inflated purchase | Hash proves a file is unchanged since upload, not that it is genuine | A12, A11 | I | R02 |
| T04 | Adversarial: anyone with host or volume access | Replaces a stored receipt file after upload | Receipts are files on a Docker volume outside the database | A12, A01 | I | R02 |
| T05 | Adversarial: insider (any role) | Posts stock adjustments or OUT movements to change quantities without authority | Capability misassigned; adjustment without a reason; ledger rows editable in the database | A13 | I | R03 |
| T06 | Structural: software (concurrent requests) | Two OUT movements race and drive stock negative | Read-then-write update without a conditional check | A13 | I | R03 |
| T07 | Adversarial: outsider or curious insider | Reads beneficiary names, ids and addresses through the API, a database dump or a backup | Fields not yet encrypted (SEC-04 not built); over-broad list endpoint; admin not masked | A14, A17, A07 | C | R04 |
| T08 | Accidental: user (field officer) | Exports or screenshots beneficiary data to an unsafe place | No data-handling training; PII visible on screen | A14, A20 | C | R04 |
| T09 | Structural: hardware (laptop disk failure) | Database and volumes lost | Single laptop; no scheduled backup yet (SEC-12 not built) | A07, A01, A13 to A16 | A | R05 |
| T10 | Accidental: administrator | Runs a destructive migration or restores the wrong backup | No restore drill; restore confirmation not built | A07, A17 | A, I | R05 |
| T11 | Adversarial: outsider (ransomware on the laptop) | Encrypts or deletes the database and local backups | Backups on the same machine as the database | A07, A17, A03 | A | R05 |
| T12 | Accidental: developer | Commits .env, a private key or the JWT secret to Git, or pastes it in a chat | Secrets in plain files on many laptops; no rotation procedure | A26, A27, A28, A23 | C, I | R06 |
| T13 | Adversarial: outsider with a stolen key | Forges a JWT for any role, decrypts beneficiary fields or backups, or issues certificates | One secret protects all tokens; root CA key kept online | A26, A27, A28, A23 | C, I | R06 |
| T14 | Adversarial: outsider on the network | Presents a rogue certificate (man-in-the-middle) and captures tokens | Temporary self-signed cert trains users to click through warnings | A24, A09 | C, I | R07 |
| T15 | Structural: expired or revoked certificate | Server or officer certificate expires, or a revoked one is still accepted | No expiry monitoring; CRL not built (D14) | A24, A25, A29 | A, I | R07 |
| T16 | Adversarial: outsider with a database or backup copy | Cracks password hashes offline | Weak or fast hashes (MD5, SHA-1, unsalted SHA-256) | A09, A17 | C | R08 |
| T17 | Adversarial: outsider | Guesses passwords online or floods the API | No rate limit or lockout | A09, A04, A06 | C, A | R09 |
| T18 | Adversarial: insider (field officer) | Denies having signed a distribution, or signs with another officer's key | Officer key copied; signature not checked against a valid certificate | A15, A25 | I | R10 |
| T19 | Adversarial: privileged insider (DB access) | Edits or deletes audit rows to hide actions | Audit log not hash-chained yet (SEC-08 not built) | A16 | I | R10 |

Coverage check against the task's required threats:

| required threat | rows |
|---|---|
| Altered donation records | T01, T02 |
| Fake receipts | T03, T04 |
| Unauthorized quantity changes | T05, T06 |
| Disclosure of beneficiary information | T07, T08 |
| Data loss | T09, T10, T11 |
| Key compromise | T12, T13 |
| Expired or rogue certificates | T14, T15 |
| Weak hashes | T16 |
