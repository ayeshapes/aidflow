# AidFlow risk treatment plan

Status: **starting values, team to confirm.** Priorities, costs and owners are proposals.
Owners are project roles and work streams, not named people.

**ISO/IEC 27001:2022 Annex A references are from memory of the 2022 numbering. Verify every
number against the team's copy of the standard before submitting.**

Treatment types: mitigate (reduce L or I with controls), transfer (move the impact to a
third party, e.g. hosting provider or insurer), accept (record and live with the residual
risk), avoid (stop the activity that creates the risk).

Priority: P1 = after-score Critical or High and the control is not built yet; P2 = after-score
High or Medium with a control built but not fully evidenced; P3 = after-score Low or
residual acceptance. Cost: Low (under a day of work, no money), Medium (a few days),
High (a week or more, or needs new tooling).

| # | risk | treatment | action | owner | priority | cost | Annex A | evidence (SEC) |
|---|---|---|---|---|---|---|---|---|
| TP-01 | R01 | mitigate | Keep edit_donations admin-only; build the hash-chained audit log so donation edits and voids are tamper-evident; auditor reviews donation_update and donation_cancel entries weekly | Donations stream owner; Audit and backups stream owner | P2 | Medium | 5.15, 8.2, 8.15 | SEC-01, SEC-02 (pass); SEC-08 (planned) |
| TP-02 | R02 | mitigate | Run SEC-06 on the Docker stack; add a second-person check (auditor) of receipt against purchase before payment; keep receipts volume out of reach of non-admin host users | Procurement stream owner | P2 | Low | 5.33, 8.24, 5.3 | SEC-06 (app-level; Docker run not yet run) |
| TP-03 | R03 | mitigate | Keep apply_movement as the only write path; require a reason on every adjustment; add an auditor report of adjustments per user | Inventory stream owner | P2 | Low | 5.15, 8.3, 8.15 | SEC-01, SEC-02 (pass) |
| TP-04 | R04 | mitigate | Build AES-256-GCM field encryption, role-based redaction and own-only scoping; run SEC-04 | Beneficiaries stream owner | P1 | High | 5.34, 8.11, 8.24, 8.3 | SEC-04 (planned) |
| TP-05 | R04 | avoid | Never load real beneficiary data; seed scripts generate synthetic records only (project rule) | Project lead role | P1 | Low | 5.34, 8.33 | SEC-04 (planned) |
| TP-06 | R05 | mitigate | Build encrypted scheduled pg_dump backups with SHA-256, keep one copy off the laptop, run a timed restore (target 2 h, RPO 24 h) | Audit and backups stream owner | P1 | Medium | 8.13, 8.14, 5.30 | SEC-12 (planned) |
| TP-07 | R05 | transfer | Only if the system ever leaves the lab: use a hosting provider with managed backups under a written agreement. Not applicable to the lab build | Project lead role | P3 | High | 5.19, 5.20, 5.23 | SEC-12 (planned) |
| TP-08 | R06 | mitigate | Keep secrets in .env only and run scripts/check_no_private_keys.sh before every hand-in; one key per purpose; root CA key kept offline; write a key-rotation procedure; store offline copies of FIELD and BACKUP keys | PKI stream owner; Auth and RBAC stream owner | P1 | Medium | 8.24, 5.17, 8.4 | SEC-04, SEC-05 (planned); SEC-10 (temporary self-signed cert) |
| TP-09 | R07 | mitigate | Replace the temporary self-signed cert with one issued by the project CA and re-run SEC-10; build the CRL (D14); record certificate expiry dates and check them weekly | Infrastructure (nginx and Docker) stream owner; PKI stream owner | P1 | Medium | 8.24, 8.20, 5.14 | SEC-10 (temporary self-signed cert); SEC-05 (planned) |
| TP-10 | R08 | mitigate | Keep bcrypt cost 12; run the LAB-HASH comparison and attach results as evidence | Auth and RBAC stream owner | P3 | Low | 8.5, 5.17, 8.24 | SEC-03 (pass); LAB-HASH (not yet run) |
| TP-11 | R08 | accept | Accept residual risk that a very weak admin password could still be cracked; reduce it later with admin TOTP (D15) | Auth and RBAC stream owner | P3 | Low | 5.17, 8.5 | SEC-03 (pass) |
| TP-12 | R09 | mitigate | Keep rate limit and lockout; build admin TOTP (D15) | Auth and RBAC stream owner | P2 | Medium | 8.5, 8.6, 8.16 | SEC-11, SEC-01 (pass) |
| TP-13 | R10 | mitigate | Build RSA-PSS signed acknowledgments with officer-side keys and the hash-chained audit log; run SEC-05, SEC-07, SEC-08 | Distributions stream owner; PKI stream owner; Audit and backups stream owner | P1 | High | 8.24, 8.15, 5.33 | SEC-05, SEC-07, SEC-08 (planned) |

Every risk R01 to R10 has at least one row. When a planned SEC test passes, record the
result in documentation/testing_report.md, lower the after-score in risk_register.csv
with a one-line justification, and re-run `python scripts/risk_heatmap.py`.
