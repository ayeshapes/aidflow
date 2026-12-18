# AidFlow final report: skeleton

Written 2026-12-15 against `main` at merge `2fed6a3`. Headings, what goes under each, and the repository files to
draw from. Nothing here is the report text itself. **The proposal and the rubric were not attached**, so the
order below follows `AGENTS.md` section 1 (CIA controls, risk assessment, two policies); reorder it to match the
rubric's marking headings once you have it. Submission date: **[date]**. All data is synthetic; say so on the title
page and in every screenshot caption.

---

## Title page
- AidFlow: securing an NGO donation supply chain (CS-353 Information Security, NUST SEECS)
- Team, roles, date **[date]**, repository commit (`2fed6a3` or later)

## Abstract (150 to 200 words)
- Problem, what was built, the CIA controls, how they were tested (SEC index), the main limitations.

## 1. Introduction
- 1.1 Problem and context: donation, procurement, warehouse, distribution. Source: AGENTS.md §1.
- 1.2 Objectives: one sentence per CIA property. Source: AGENTS.md §1.
- 1.3 Scope and assumptions: lab only, synthetic data, one laptop, Docker. Source: AGENTS.md §1, §2; limitations.md.
- 1.4 Changes from the proposal: what was dropped or changed and why (TOTP, mTLS, device-held keys). Source:
  api_contracts.md decisions D7, D14, D15 and "Plan questions decided".

## 2. System overview
- 2.1 Architecture diagram and request flow. Source: README.md "Architecture overview"; docker-compose.yml.
- 2.2 Roles and the capability matrix (17 capabilities x 4 roles). Source: AGENTS.md §4; backend/app/core/permissions.py.
- 2.3 Data model (ER diagram, migrations 0001 to 0006). Source: database_schema.md.
- 2.4 Main workflows: donation, purchase and receipt, stock, beneficiary, distribution and signing. Source:
  api_contracts.md.
- Screenshots: one per main page, per role where it differs. Source: frontend_walkthrough.md once filled in.

## 3. Security requirements
- Requirement list from the proposal, each with an ID. Source: traceability.md (replace its provisional rows).

## 4. Confidentiality controls
- 4.1 Authentication: bcrypt cost 12, JWT, denylist, lockout, rate limit. Source: README.md "Authentication",
  "Login protection"; SEC-03, SEC-11.
- 4.2 Authorization: capability RBAC, own-only rows, 404 for others' rows, permission sweep. Source:
  access_control_policy.md; how_to_guard_endpoints.md; evidence/permission_sweep.md; SEC-01, SEC-02.
- 4.3 Field encryption (AES-256-GCM, AAD, redaction per role). Source: cryptography.md; SEC-04, SEC-05.
- 4.4 Transport security (TLS 1.2/1.3, CA-issued certificate, headers). Source: pki.md; sec10_tls_evidence.md; SEC-10.

## 5. Integrity controls
- 5.1 Receipt hashing and verification. Source: api_contracts.md "Receipts"; SEC-06.
- 5.2 Signed acknowledgments and corrections (RSA-PSS, canonical JSON, server-held keys). Source: signing.md;
  cryptography.md; SEC-07.
- 5.3 PKI: two-tier CA, registration, revocation, CRL. Source: pki.md; evidence/SEC-07/revoke_*.png.
- 5.4 Hash-chained audit log and the append-only database role. Source: audit_chain.md; database_schema.md
  (migration 0006); SEC-08; evidence/P1-07/update_denied.txt.
- 5.5 Stock ledger integrity (conditional update, no negative stock). Source: evidence/stock_concurrency.md,
  distribution_concurrency.md.

## 6. Availability controls
- 6.1 Encrypted backups, verify, timed test restore. Source: backup_restore.md; SEC-12.
- 6.2 Rate limiting and lockout as availability controls. Source: README.md; SEC-11.
- 6.3 Targets (4 h downtime, 24 h RPO, 2 h restore) and how far they are shown. Source: backup_recovery_policy.md;
  traceability.md rows A2, A5, A6.

## 7. Key management
- Where every key lives, who can read it, rotation. Source: cryptography.md §5; pki.md §2; secrets/README.md.

## 8. Risk assessment (NIST SP 800-30 Rev. 1)
- 8.1 Method, scales and bands. Source: risk/README.md.
- 8.2 Assets (31). Source: risk/asset_register.md.
- 8.3 Threats (T01 to T23). Source: risk/threat_matrix.md.
- 8.4 Risk register R01 to R14 with before and after scores and the evidence behind each lowered score; both
  heatmaps. Source: risk/risk_register.csv; risk/README.md "Score changes"; heatmap_before.png, heatmap_after.png.
- 8.5 Treatment plan and ISO/IEC 27001 Annex A mapping (state that the numbers were checked against the standard,
  only after you have checked them). Source: risk/treatment_plan.md.

## 9. Policies
- 9.1 Access Control Policy (summary; full text in an appendix). Source: access_control_policy.md.
- 9.2 Backup and Recovery Policy (summary; full text in an appendix). Source: backup_recovery_policy.md.

## 10. Testing and evaluation
- 10.1 Test approach: TDD, in-process pytest on SQLite, live-stack runs, permission sweep. Source: AGENTS.md §2, §12.
- 10.2 Security test results: the index table (SEC-01 to SEC-12, LAB-HASH) with status and evidence. Source:
  testing_report.md "Index".
- 10.3 One worked example per CIA property, in the template (ID, objective, preconditions, steps, expected, actual,
  pass/fail, evidence, log lines). Suggested: SEC-04 (C), SEC-07 (I), SEC-12 (A).
- 10.4 Password-cracking lab (LAB-HASH): results table. Source: evidence/password_cracking.md. **Not yet run.**
- 10.5 Frontend walk-through and defects found. Source: frontend_walkthrough.md.

## 11. Limitations and future work
- Not built: admin TOTP, mTLS and certificate login, scheduled backups, restore over the live database, some UI
  controls. Pending runs: SEC-04/05/06 live, SEC-08 live tamper step, LAB-HASH. Source: limitations.md;
  HANDOFF.md "Not built"; testing_report.md index; traceability.md flagged rows.

## 12. Conclusion
- What the controls achieve against the objectives in 1.2, in a few sentences each.

## References
- NIST SP 800-30 Rev. 1; ISO/IEC 27001:2022 (if the Annex A references are kept); RFC 5280 (certificates and CRLs);
  RFC 6238 (TOTP, design only); NIST SP 800-38D (GCM); RFC 8017 (RSA-PSS). Add the course material and anything
  the proposal cites.

## Appendices
- A. Traceability table. Source: traceability.md.
- B. Evidence index. Source: traceability.md "Evidence index".
- C. Full test entries. Source: testing_report.md.
- D. How to reproduce (set-up, PKI, tests). Source: README.md; pki.md §3; run_on_your_stack.md.
- E. API summary. Source: api_contracts.md.
- F. Team contributions (if the rubric asks for it).
