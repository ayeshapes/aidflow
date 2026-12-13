# AidFlow database schema

Status: **draft for the schema workshop**. `users` and `token_denylist` exist (migrations
0001, 0002). Every other table is planned and will be created only through Alembic
migrations (0003 onwards). Design decisions and open questions live in
[api_contracts.md](api_contracts.md#decisions); this file records the tables they produce.

## Conventions (apply to every table)

- Primary key `id INTEGER` (autoincrement) unless stated otherwise.
- Money is `NUMERIC(12,2)` (Python `Decimal`); quantities are `INTEGER`. Never float.
- Timestamps are `DateTime(timezone=True)`, stored in UTC, set by the server.
- Enumerations are `VARCHAR` with a named `CHECK` constraint (same pattern as `ck_users_role`),
  not database ENUM types, so tests on SQLite and production on PostgreSQL behave the same.
- Only portable types: `INTEGER`, `BIGINT`, `VARCHAR(n)`, `TEXT`, `NUMERIC(12,2)`, `BOOLEAN`,
  `DATE`, `DateTime(timezone=True)`, `JSON`. Hashes are `VARCHAR(64)` lower-case hex.
- No hard deletes. Rows are switched off with a `status` (or `is_active`) column.
- Append-only tables (`stock_movements`, `audit_logs`, `acknowledgments`, `receipts`) are
  only ever INSERTed. No code path issues UPDATE or DELETE on them.
- `created_by` / `user_id` / `actor_id` columns are FKs to `users.id`. Users are never deleted,
  so these always resolve.
- No real personal data anywhere. Seed and test data are synthetic.

**Owner** = the work stream (and its service module) that is the only writer of the table.
Other streams read it or call the owner's service. Names of the people in each stream are an
open question (see api_contracts.md).

| Stream | Service module(s) | Tables owned |
|---|---|---|
| Auth & RBAC | services/auth.py, services/users.py | users, token_denylist |
| Donations | services/donations.py | donors, donations |
| Procurement | services/procurement.py, services/integrity.py | suppliers, purchases, purchase_items, receipts |
| Inventory | services/stock.py | inventory_items, stock_movements |
| Beneficiaries & distributions | services/beneficiaries.py, services/crypto.py, services/distributions.py, services/signing.py | beneficiaries, distributions, distribution_items, acknowledgments |
| PKI | services/pki.py | certificates |
| Audit & backups | services/audit.py, services/backups.py | audit_logs, backups |

## ER diagram

```mermaid
erDiagram
    users ||--o{ donations : "records"
    users ||--o{ stock_movements : "performs"
    users ||--o{ beneficiaries : "assigned officer"
    users ||--o{ distributions : "officer"
    users ||--o{ certificates : "holds"
    users ||--o{ audit_logs : "actor"
    users ||--o{ backups : "creates"
    donors ||--o{ donations : "gives"
    suppliers ||--o{ purchases : "supplies"
    purchases ||--|{ purchase_items : "contains"
    inventory_items ||--o{ purchase_items : "ordered as"
    purchases ||--o{ receipts : "evidenced by"
    inventory_items ||--o{ stock_movements : "moved by"
    beneficiaries ||--o{ distributions : "receives"
    distributions ||--|{ distribution_items : "contains"
    inventory_items ||--o{ distribution_items : "given as"
    distributions ||--o{ acknowledgments : "acknowledged by"
    certificates ||--o{ acknowledgments : "signs"
    acknowledgments |o--o| acknowledgments : "supersedes"

    users {
        int id PK
        string username UK "lower-case, max 50"
        string password_hash "bcrypt only"
        string role "CHECK admin warehouse field auditor"
        bool is_active
        datetime created_at
        int failed_login_count
        datetime locked_until "nullable"
        text totp_secret_enc "planned, AES-GCM v1 token, nullable"
        bool totp_enabled "planned"
        int totp_last_step "planned, replay guard, nullable"
    }
    token_denylist {
        string jti PK "max 64"
        datetime expires_at
    }
    donors {
        int id PK
        string donor_type "CHECK individual organization"
        string display_name "synthetic"
        string email "nullable, synthetic"
        string phone "nullable, synthetic"
        string status "CHECK active inactive"
        int created_by FK
        datetime created_at
        datetime updated_at
    }
    donations {
        int id PK
        int donor_id FK
        string donation_type "CHECK cash in_kind"
        numeric amount "NUMERIC 12,2, cash only"
        string currency "3 chars, default PKR"
        string description "nullable"
        date received_on
        string status "CHECK recorded void"
        string void_reason "nullable"
        int created_by FK
        datetime created_at
        datetime updated_at
    }
    suppliers {
        int id PK
        string name UK
        string contact_name "nullable, synthetic"
        string contact_phone "nullable, synthetic"
        string address "nullable, synthetic"
        string status "CHECK active inactive"
        int created_by FK
        datetime created_at
        datetime updated_at
    }
    purchases {
        int id PK
        int supplier_id FK
        string reference_no UK
        string status "CHECK draft ordered received cancelled"
        numeric total_amount "NUMERIC 12,2, server computed"
        date ordered_on "nullable"
        datetime received_at "nullable"
        int received_by FK "nullable"
        int created_by FK
        datetime created_at
        datetime updated_at
    }
    purchase_items {
        int id PK
        int purchase_id FK
        int item_id FK
        int quantity "CHECK gt 0"
        numeric unit_price "NUMERIC 12,2, CHECK ge 0"
    }
    receipts {
        int id PK
        int purchase_id FK
        string stored_filename UK "server generated"
        string original_filename "sanitised, display only"
        string content_type "CHECK pdf png jpeg"
        int size_bytes "CHECK le 5 MB"
        string sha256 "64 hex"
        int uploaded_by FK
        datetime uploaded_at
    }
    inventory_items {
        int id PK
        string sku UK
        string name
        string unit "e.g. kg, box"
        int quantity_on_hand "CHECK ge 0"
        int reorder_level "CHECK ge 0"
        string status "CHECK active inactive"
        datetime created_at
        datetime updated_at
    }
    stock_movements {
        int id PK
        int item_id FK
        string movement_type "CHECK IN OUT"
        int quantity "CHECK gt 0"
        string reason "CHECK see table"
        int reference_id "nullable, meaning set by reason"
        string note "nullable"
        int user_id FK
        datetime created_at
    }
    beneficiaries {
        int id PK
        text full_name_enc "AES-GCM v1 token"
        text national_id_enc "AES-GCM v1 token, nullable"
        text phone_enc "AES-GCM v1 token, nullable"
        text address_enc "AES-GCM v1 token, nullable"
        int household_size "CHECK ge 1"
        string region "not PII"
        string status "CHECK active inactive"
        int assigned_officer_id FK "nullable"
        int registered_by FK
        datetime created_at
        datetime updated_at
    }
    distributions {
        int id PK
        int beneficiary_id FK
        int officer_id FK
        string status "CHECK draft completed signed cancelled"
        datetime created_at
        datetime completed_at "nullable"
        datetime signed_at "nullable"
        datetime cancelled_at "nullable"
        string cancel_reason "nullable"
    }
    distribution_items {
        int id PK
        int distribution_id FK
        int item_id FK
        int quantity "CHECK gt 0"
    }
    acknowledgments {
        int id PK
        int distribution_id FK
        int version "starts at 1"
        int supersedes_id FK "nullable, self"
        text payload "canonical JSON"
        string payload_sha256 "64 hex"
        text signature "base64 RSA-PSS"
        int certificate_id FK
        int signed_by FK
        string correction_reason "nullable, required if version gt 1"
        datetime signed_at
    }
    certificates {
        int id PK
        string serial UK "hex"
        int user_id FK
        string subject_cn
        text certificate_pem
        string fingerprint_sha256 UK "64 hex"
        string status "CHECK active revoked"
        datetime not_before
        datetime not_after
        datetime issued_at
        datetime revoked_at "nullable"
        int revoked_by FK "nullable"
        string revocation_reason "nullable"
    }
    audit_logs {
        int id PK
        datetime created_at
        int actor_id FK "nullable, unknown user"
        string action "snake_case"
        string target "e.g. donation:42"
        string outcome "CHECK success failure denied"
        json details "never PII or secrets"
        string prev_hash "64 hex"
        string entry_hash UK "64 hex"
    }
    backups {
        int id PK
        string filename UK "server generated"
        string sha256 "64 hex, of encrypted file"
        bigint size_bytes
        string key_version "e.g. v1"
        string status "CHECK running completed failed"
        string error "nullable"
        int created_by FK
        datetime created_at
        datetime completed_at "nullable"
    }
```

The diagram omits some FKs to `users` (for example `created_by`, `registered_by`,
`revoked_by`, `received_by`, `uploaded_by`, `signed_by`) to stay readable; the tables below
are complete.

## Tables

### users (exists; TOTP columns planned)

Owner: Auth & RBAC. Append-only: **no** (accounts are deactivated, never deleted).

| Column | Type | Constraints |
|---|---|---|
| id | INTEGER | PK |
| username | VARCHAR(50) | NOT NULL, UNIQUE, indexed, stored lower-case |
| password_hash | VARCHAR(100) | NOT NULL, bcrypt hash only |
| role | VARCHAR(20) | NOT NULL, `ck_users_role`: admin, warehouse, field, auditor |
| is_active | BOOLEAN | NOT NULL, default true |
| created_at | DateTime(tz) | NOT NULL, default now |
| failed_login_count | INTEGER | NOT NULL, default 0 (changed only by services/auth.py) |
| locked_until | DateTime(tz) | NULL |
| totp_secret_enc | TEXT | NULL. *Planned.* `encrypt_field(secret, context="users.totp_secret")` |
| totp_enabled | BOOLEAN | NOT NULL, default false. *Planned* |
| totp_last_step | INTEGER | NULL. *Planned.* Last accepted 30 s step, refuses code replay |

### token_denylist (exists)

Owner: Auth & RBAC. Append-only: **no** (rows past `expires_at` may be purged; see open question Q9).

| Column | Type | Constraints |
|---|---|---|
| jti | VARCHAR(64) | PK |
| expires_at | DateTime(tz) | NOT NULL, indexed |

### donors

Owner: Donations. Append-only: **no**.

| Column | Type | Constraints |
|---|---|---|
| id | INTEGER | PK |
| donor_type | VARCHAR(20) | NOT NULL, CHECK in (individual, organization) |
| display_name | VARCHAR(120) | NOT NULL |
| email | VARCHAR(254) | NULL, validated format |
| phone | VARCHAR(30) | NULL |
| status | VARCHAR(10) | NOT NULL, default active, CHECK in (active, inactive) |
| created_by | INTEGER | NOT NULL, FK users.id |
| created_at | DateTime(tz) | NOT NULL |
| updated_at | DateTime(tz) | NOT NULL |

### donations

Owner: Donations. Append-only: **no** (editable while `recorded`; voided, never deleted).

| Column | Type | Constraints |
|---|---|---|
| id | INTEGER | PK |
| donor_id | INTEGER | NOT NULL, FK donors.id, indexed |
| donation_type | VARCHAR(10) | NOT NULL, CHECK in (cash, in_kind) |
| amount | NUMERIC(12,2) | NULL; CHECK `(donation_type = 'cash' AND amount > 0) OR (donation_type = 'in_kind' AND amount IS NULL)` |
| currency | VARCHAR(3) | NOT NULL, default 'PKR' |
| description | VARCHAR(500) | NULL; required by the API for in_kind |
| received_on | DATE | NOT NULL, not in the future (API check) |
| status | VARCHAR(10) | NOT NULL, default recorded, CHECK in (recorded, void) |
| void_reason | VARCHAR(255) | NULL; required when status = void |
| created_by | INTEGER | NOT NULL, FK users.id |
| created_at | DateTime(tz) | NOT NULL |
| updated_at | DateTime(tz) | NOT NULL |

In-kind goods enter stock only when the warehouse records an IN movement with
`reason = donation_receipt` and `reference_id = donations.id`.

### suppliers

Owner: Procurement. Append-only: **no**.

| Column | Type | Constraints |
|---|---|---|
| id | INTEGER | PK |
| name | VARCHAR(120) | NOT NULL, UNIQUE |
| contact_name | VARCHAR(120) | NULL |
| contact_phone | VARCHAR(30) | NULL |
| address | VARCHAR(255) | NULL |
| status | VARCHAR(10) | NOT NULL, default active, CHECK in (active, inactive) |
| created_by | INTEGER | NOT NULL, FK users.id |
| created_at | DateTime(tz) | NOT NULL |
| updated_at | DateTime(tz) | NOT NULL |

### purchases

Owner: Procurement. Append-only: **no** (status moves draft → ordered → received, or → cancelled).

| Column | Type | Constraints |
|---|---|---|
| id | INTEGER | PK |
| supplier_id | INTEGER | NOT NULL, FK suppliers.id (must be active when created) |
| donation_id | INTEGER | NULL, FK donations.id ON DELETE RESTRICT, indexed (migration 0005); the donation must not be void when linked |
| reference_no | VARCHAR(40) | NOT NULL, UNIQUE |
| status | VARCHAR(10) | NOT NULL, default draft, CHECK in (draft, ordered, received, cancelled) |
| total_amount | NUMERIC(12,2) | NOT NULL, default 0, CHECK >= 0; server sums quantity × unit_price |
| ordered_on | DATE | NULL |
| received_at | DateTime(tz) | NULL |
| received_by | INTEGER | NULL, FK users.id |
| created_by | INTEGER | NOT NULL, FK users.id |
| created_at | DateTime(tz) | NOT NULL |
| updated_at | DateTime(tz) | NOT NULL |

### purchase_items

Owner: Procurement. Append-only: **no** (lines can change only while the purchase is `draft`).

| Column | Type | Constraints |
|---|---|---|
| id | INTEGER | PK |
| purchase_id | INTEGER | NOT NULL, FK purchases.id |
| item_id | INTEGER | NOT NULL, FK inventory_items.id |
| quantity | INTEGER | NOT NULL, CHECK > 0 |
| unit_price | NUMERIC(12,2) | NOT NULL, CHECK >= 0 |
| | | UNIQUE (purchase_id, item_id) |

### receipts

Owner: Procurement (hashing via services/integrity.py). Append-only: **yes** (a replacement
file is a new row; the newest row for a purchase is the current one).

| Column | Type | Constraints |
|---|---|---|
| id | INTEGER | PK |
| purchase_id | INTEGER | NOT NULL, FK purchases.id, indexed |
| stored_filename | VARCHAR(64) | NOT NULL, UNIQUE; server-generated (random hex + extension) under `receipt_dir` |
| original_filename | VARCHAR(255) | NOT NULL; sanitised, shown only, never used as a path |
| content_type | VARCHAR(30) | NOT NULL, CHECK in (application/pdf, image/png, image/jpeg) |
| size_bytes | INTEGER | NOT NULL, CHECK > 0 AND <= 5242880 |
| sha256 | VARCHAR(64) | NOT NULL; computed at upload with `sha256_file` |
| uploaded_by | INTEGER | NOT NULL, FK users.id |
| uploaded_at | DateTime(tz) | NOT NULL |

### inventory_items

Owner: Inventory. Append-only: **no** (`quantity_on_hand` changes only through
`services/stock.apply_movement`).

| Column | Type | Constraints |
|---|---|---|
| id | INTEGER | PK |
| sku | VARCHAR(40) | NOT NULL, UNIQUE |
| name | VARCHAR(120) | NOT NULL |
| unit | VARCHAR(20) | NOT NULL |
| quantity_on_hand | INTEGER | NOT NULL, default 0, CHECK >= 0 |
| reorder_level | INTEGER | NOT NULL, default 0, CHECK >= 0 |
| status | VARCHAR(10) | NOT NULL, default active, CHECK in (active, inactive) |
| created_at | DateTime(tz) | NOT NULL |
| updated_at | DateTime(tz) | NOT NULL |

### stock_movements

Owner: Inventory. Append-only: **yes**. Written only by `apply_movement`, in the caller's transaction.

| Column | Type | Constraints |
|---|---|---|
| id | INTEGER | PK |
| item_id | INTEGER | NOT NULL, FK inventory_items.id, indexed |
| movement_type | VARCHAR(3) | NOT NULL, CHECK in (IN, OUT) |
| quantity | INTEGER | NOT NULL, CHECK > 0 (direction is in movement_type) |
| reason | VARCHAR(30) | NOT NULL, CHECK in the reason list below |
| reference_id | INTEGER | NULL; which table it points to is fixed by `reason` |
| note | VARCHAR(255) | NULL; required for adjustments (API check) |
| user_id | INTEGER | NOT NULL, FK users.id |
| created_at | DateTime(tz) | NOT NULL, indexed |

| reason | movement_type | reference_id points to |
|---|---|---|
| purchase_receipt | IN | purchases.id |
| donation_receipt | IN | donations.id |
| distribution | OUT | distributions.id |
| distribution_correction | IN or OUT | distributions.id |
| adjustment_count | IN or OUT | NULL |
| adjustment_damage | OUT | NULL |

### beneficiaries

Owner: Beneficiaries & distributions. Append-only: **no** (deactivated, never deleted).
PII columns hold `encrypt_field(value, context="beneficiaries.<column without _enc>")` tokens
(`v1:` + base64). The API names (`full_name`, `national_id`, `phone`, `address`) match
`BENEFICIARY_PII_FIELDS` in permissions.py, so `redact_beneficiary` applies unchanged.

| Column | Type | Constraints |
|---|---|---|
| id | INTEGER | PK |
| full_name_enc | TEXT | NOT NULL |
| national_id_enc | TEXT | NULL |
| phone_enc | TEXT | NULL |
| address_enc | TEXT | NULL |
| household_size | INTEGER | NOT NULL, default 1, CHECK >= 1 |
| region | VARCHAR(60) | NOT NULL (not PII; used for filtering) |
| status | VARCHAR(10) | NOT NULL, default active, CHECK in (active, inactive) |
| assigned_officer_id | INTEGER | NULL, FK users.id (must be an active field user; API check), indexed |
| registered_by | INTEGER | NOT NULL, FK users.id |
| created_at | DateTime(tz) | NOT NULL |
| updated_at | DateTime(tz) | NOT NULL |

### distributions

Owner: Beneficiaries & distributions. Append-only: **no** (status draft → completed → signed, or draft → cancelled; `completed` and the two new columns come from migration 0004, ticket S-02).

| Column | Type | Constraints |
|---|---|---|
| id | INTEGER | PK |
| beneficiary_id | INTEGER | NOT NULL, FK beneficiaries.id, indexed |
| officer_id | INTEGER | NOT NULL, FK users.id, indexed (= creator; used by `can_sign_distribution`) |
| status | VARCHAR(10) | NOT NULL, default draft, CHECK in (draft, completed, signed, cancelled) |
| created_at | DateTime(tz) | NOT NULL |
| completed_at | DateTime(tz) | NULL (set when the OUT movements are written) |
| signed_at | DateTime(tz) | NULL |
| cancelled_at | DateTime(tz) | NULL |
| cancel_reason | VARCHAR(255) | NULL (free text; never copied into audit_logs) |

### distribution_items

Owner: Beneficiaries & distributions. Append-only: **no** (lines change only while `draft`).

| Column | Type | Constraints |
|---|---|---|
| id | INTEGER | PK |
| distribution_id | INTEGER | NOT NULL, FK distributions.id |
| item_id | INTEGER | NOT NULL, FK inventory_items.id |
| quantity | INTEGER | NOT NULL, CHECK > 0 |
| | | UNIQUE (distribution_id, item_id) |

### acknowledgments

Owner: Beneficiaries & distributions (signing via services/signing.py). Append-only: **yes**
(a correction inserts version n+1 that points at version n).

| Column | Type | Constraints |
|---|---|---|
| id | INTEGER | PK |
| distribution_id | INTEGER | NOT NULL, FK distributions.id |
| version | INTEGER | NOT NULL, CHECK >= 1; UNIQUE (distribution_id, version) |
| supersedes_id | INTEGER | NULL, FK acknowledgments.id; NULL only for version 1 |
| payload | TEXT | NOT NULL; canonical JSON (sorted keys, no spaces, UTF-8). No PII: beneficiary by id only |
| payload_sha256 | VARCHAR(64) | NOT NULL |
| signature | TEXT | NOT NULL; base64 of RSA-PSS (SHA-256) signature over `payload` bytes |
| certificate_id | INTEGER | NOT NULL, FK certificates.id (must be valid per `pki.is_valid` at signing) |
| signed_by | INTEGER | NOT NULL, FK users.id |
| correction_reason | VARCHAR(255) | NULL; NOT NULL when version > 1 |
| signed_at | DateTime(tz) | NOT NULL |

Payload fields: `distribution_id`, `version`, `beneficiary_id`, `officer_id`,
`items` (list of `{item_id, quantity}` sorted by item_id), `signed_at` (ISO 8601 UTC),
`certificate_serial`, `previous_payload_sha256` (null for version 1).

### certificates

Owner: PKI. Append-only: **no** (status active → revoked; never deleted).

| Column | Type | Constraints |
|---|---|---|
| id | INTEGER | PK |
| serial | VARCHAR(64) | NOT NULL, UNIQUE (hex) |
| user_id | INTEGER | NOT NULL, FK users.id, indexed |
| subject_cn | VARCHAR(120) | NOT NULL |
| certificate_pem | TEXT | NOT NULL (public certificate only, never a private key) |
| fingerprint_sha256 | VARCHAR(64) | NOT NULL, UNIQUE |
| status | VARCHAR(10) | NOT NULL, default active, CHECK in (active, revoked) |
| not_before | DateTime(tz) | NOT NULL |
| not_after | DateTime(tz) | NOT NULL, CHECK not_after > not_before |
| issued_at | DateTime(tz) | NOT NULL |
| revoked_at | DateTime(tz) | NULL |
| revoked_by | INTEGER | NULL, FK users.id |
| revocation_reason | VARCHAR(40) | NULL; NOT NULL when status = revoked |

### audit_logs

Owner: Audit & backups. Append-only: **yes**. Written only by `services/audit.record`.

| Column | Type | Constraints |
|---|---|---|
| id | INTEGER | PK (chain order) |
| created_at | DateTime(tz) | NOT NULL |
| actor_id | INTEGER | NULL, FK users.id (NULL for unknown users, e.g. failed login with a bad username) |
| action | VARCHAR(50) | NOT NULL, snake_case (list in api_contracts.md) |
| target | VARCHAR(100) | NOT NULL, `<entity>:<id>` |
| outcome | VARCHAR(10) | NOT NULL, CHECK in (success, failure, denied) |
| details | JSON | NULL; never PII, passwords, tokens, keys or TOTP codes |
| prev_hash | VARCHAR(64) | NOT NULL; 64 zeros for the first row |
| entry_hash | VARCHAR(64) | NOT NULL, UNIQUE; SHA-256(prev_hash + canonical entry) |

### backups

Owner: Audit & backups. Append-only: **no** (status running → completed or failed).

| Column | Type | Constraints |
|---|---|---|
| id | INTEGER | PK |
| filename | VARCHAR(100) | NOT NULL, UNIQUE, server-generated |
| sha256 | VARCHAR(64) | NULL until completed; hash of the encrypted file |
| size_bytes | BIGINT | NULL until completed |
| key_version | VARCHAR(10) | NOT NULL (which backup key encrypted it) |
| status | VARCHAR(10) | NOT NULL, default running, CHECK in (running, completed, failed) |
| error | VARCHAR(255) | NULL |
| created_by | INTEGER | NOT NULL, FK users.id |
| created_at | DateTime(tz) | NOT NULL |
| completed_at | DateTime(tz) | NULL |

Restores are not rows here; each restore is an `audit_logs` entry (`backup_restore`).

As built in W-04 (2026-12-09, no migration): a backup row is inserted once, as `completed` or
`failed`. The plan's `backup_records.duration_seconds`, the SHA-256 of the plaintext dump and the
per-table row counts are kept in the manifest file next to the backup and in the `backup_create`
audit entry (decision B4 in [backup_restore.md](backup_restore.md)).
