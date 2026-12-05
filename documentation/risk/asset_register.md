# AidFlow asset register (NIST SP 800-30 step 2a input)

Status: **starting values, team to confirm.** No rating here is final. Owners are project
roles and work streams, not named people. All data in AidFlow is synthetic.

Scale for C, I and A (how much harm a loss of that property would cause):
1 negligible, 2 minor, 3 moderate, 4 major, 5 severe (harm to beneficiaries, or the
project's security claim fails).

Assets are taken from AGENTS.md sections 1 and 4 and documentation/api_contracts.md.
Risk ids in [risk_register.csv](risk_register.csv); threats in
[threat_matrix.md](threat_matrix.md).

## Hardware

| id | asset | category | owner | C | I | A |
|---|---|---|---|---|---|---|
| A01 | Developer laptop running the Docker stack (database, backend, nginx, volumes) | Hardware | Infrastructure (nginx and Docker) stream owner | 4 | 4 | 4 |
| A02 | Field officer device holding the officer signing key (D7) | Hardware | Distributions stream owner | 4 | 4 | 3 |
| A03 | Backup storage (Docker volume or external disk holding encrypted dumps) | Hardware | Audit and backups stream owner | 3 | 4 | 4 |

## Software

| id | asset | category | owner | C | I | A |
|---|---|---|---|---|---|---|
| A04 | FastAPI backend (auth, capability RBAC, services, audit.record) | Software | Auth and RBAC stream owner | 3 | 5 | 4 |
| A05 | React frontend (role-aware UI; permissions mirror) | Software | Auth and RBAC stream owner | 2 | 3 | 3 |
| A06 | nginx reverse proxy (HTTPS/TLS, planned mTLS and CRL check, upload size limit) | Software | Infrastructure (nginx and Docker) stream owner | 4 | 4 | 5 |
| A07 | PostgreSQL 16 database server and Alembic migrations | Software | Infrastructure (nginx and Docker) stream owner | 4 | 5 | 5 |
| A08 | Docker images and Python/npm dependencies | Software | Infrastructure (nginx and Docker) stream owner | 2 | 4 | 3 |

## Data

| id | asset | category | owner | C | I | A |
|---|---|---|---|---|---|---|
| A09 | User accounts, bcrypt password hashes, token denylist, lockout state | Data | Auth and RBAC stream owner | 4 | 5 | 4 |
| A10 | Donor and donation records (amounts as NUMERIC(12,2), void reasons) | Data | Donations stream owner | 3 | 5 | 3 |
| A11 | Supplier, item catalogue and purchase records | Data | Procurement stream owner | 2 | 4 | 3 |
| A12 | Supplier receipt files and their stored SHA-256 hashes | Data | Procurement stream owner | 2 | 5 | 3 |
| A13 | Inventory quantities and the append-only stock_movements ledger | Data | Inventory stream owner | 2 | 5 | 4 |
| A14 | Beneficiary records (names, national id, phone, address: encrypted fields) | Data | Beneficiaries stream owner | 5 | 4 | 3 |
| A15 | Distributions and signed acknowledgments (all versions) | Data | Distributions stream owner | 3 | 5 | 3 |
| A16 | Hash-chained append-only audit log | Data | Audit and backups stream owner | 3 | 5 | 3 |
| A17 | Encrypted database backups and their SHA-256 hashes | Data | Audit and backups stream owner | 5 | 5 | 5 |

## People

| id | asset | category | owner | C | I | A |
|---|---|---|---|---|---|---|
| A18 | Admin users (manage users, edit donations, revoke certificates, backups) | People | Auth and RBAC stream owner | 4 | 5 | 3 |
| A19 | Warehouse users (procurement, receipts, stock movements) | People | Inventory stream owner | 3 | 4 | 3 |
| A20 | Field officers (register beneficiaries, sign distributions) | People | Distributions stream owner | 5 | 4 | 3 |
| A21 | Auditors (read-only verification) | People | Audit and backups stream owner | 3 | 3 | 2 |
| A22 | Development team (repository and .env access) | People | Project lead role | 4 | 4 | 3 |

## Keys and certificates

| id | asset | category | owner | C | I | A |
|---|---|---|---|---|---|---|
| A23 | Root CA private key (signs server and officer certificates) | Key/certificate | PKI stream owner | 5 | 5 | 3 |
| A24 | TLS server certificate and private key used by nginx (currently a TEMPORARY self-signed cert) | Key/certificate | Infrastructure (nginx and Docker) stream owner | 5 | 4 | 4 |
| A25 | Officer signing keys and certificates (RSA-PSS, D4) | Key/certificate | PKI stream owner | 5 | 5 | 3 |
| A26 | JWT signing secret | Key/certificate | Auth and RBAC stream owner | 5 | 5 | 4 |
| A27 | FIELD_ENCRYPTION_KEY (AES-256-GCM, beneficiary fields and TOTP secrets) | Key/certificate | Beneficiaries stream owner | 5 | 4 | 5 |
| A28 | BACKUP_ENCRYPTION_KEY (AES-256-GCM, backups, D16) | Key/certificate | Audit and backups stream owner | 5 | 4 | 5 |
| A29 | Certificate revocation list file (D14) | Key/certificate | PKI stream owner | 1 | 5 | 4 |

Notes on ratings that may look surprising:

- A27 and A28 have A = 5 because losing the key makes every encrypted field or backup
  unreadable for good; store an offline copy (see treatment plan TP-06).
- A29 has C = 1 because a CRL is public by design; its value is integrity and freshness.
- A14 is rated as if the data were real, because the project must show the controls would
  protect real beneficiaries. The lab itself holds only synthetic records.
