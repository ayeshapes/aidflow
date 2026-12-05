# AidFlow risk assessment (NIST SP 800-30 Rev. 1)

Status: **draft. Every score, rating, owner, priority and cost is a starting value for the
team to confirm.** Nothing here is final. All data is synthetic; owners are project roles
and work streams, not named people.

## Files

| file | NIST SP 800-30 step | contents |
|---|---|---|
| [asset_register.md](asset_register.md) | Prepare / 2a | 29 assets (hardware, software, data, people, keys and certificates) with C, I, A ratings 1 to 5 |
| [threat_matrix.md](threat_matrix.md) | 2b to 2d | threat source, event, vulnerability, asset, CIA property, linked risk |
| [risk_register.csv](risk_register.csv) | 2e to 2f | ten risks, controls, SEC evidence, before and after likelihood and impact, treatment, one-line justification per score |
| [treatment_plan.md](treatment_plan.md) | Respond | treatment, action, owner, priority, cost, ISO/IEC 27001:2022 Annex A reference |
| heatmap_before.png, heatmap_after.png | Communicate | 5 x 5 heatmaps drawn from the register by `scripts/risk_heatmap.py` |

## Scales and bands

Likelihood (L): 1 rare, 2 unlikely, 3 possible, 4 likely, 5 almost certain within the
project's lab lifetime. Impact (I): 1 negligible, 2 minor, 3 moderate, 4 major, 5 severe.

Score = L x I. Bands: **1 to 4 Low, 5 to 9 Medium, 10 to 15 High, 16 to 25 Critical.**

## Rules used for scoring

- An after-score is lower than the before-score **only** when a SEC test exists for the
  control, and the row cites that test id. Tests that are not built are written
  `SEC-NN (planned)` and never lower a score. `scripts/risk_heatmap.py` enforces this.
- Evidence status used (AGENTS.md section 11 and documentation/testing_report.md):
  SEC-01, SEC-02, SEC-03, SEC-11 pass; SEC-10 run with a TEMPORARY self-signed certificate
  only; SEC-06 built with app-level evidence (documentation/evidence/SEC-06/), Docker run not
  yet run; SEC-04, SEC-05, SEC-07, SEC-08, SEC-12 not built. LAB-HASH (password hash
  comparison) not yet run. SEC-09 is not defined in the repository and is not used here.
- The stock concurrency proof (documentation/evidence/stock_concurrency.md) is listed as a
  control for R03 but is not a SEC test, so it does not lower a score on its own.

## risk_register.csv columns

Required: `id, risk, controls, evidence, L_before, I_before, L_after, I_after, treatment`.
Extra columns after them: `L_before_why, I_before_why, L_after_why, I_after_why` (one-line
justification for each score) and `status` (always `starting values, team to confirm` until
the team agrees). `evidence` items are separated by `;`, each `SEC-NN` or `LAB-NAME` with an
optional note in brackets.

## Regenerating the heatmaps

matplotlib is not in backend/requirements.txt. Use any virtual environment outside the
repository:

```
python -m venv /tmp/riskvenv
/tmp/riskvenv/bin/pip install matplotlib pytest
/tmp/riskvenv/bin/python scripts/risk_heatmap.py
/tmp/riskvenv/bin/python -m pytest scripts/test_risk_heatmap.py
```

The script writes **documentation/risk/heatmap_before.png** and
**documentation/risk/heatmap_after.png** (change with `--out-dir`, read another register
with `--csv`). It exits with status 1 and writes no image if any row has an L or I value
outside 1 to 5, a missing column, an unknown treatment, no SEC evidence, a duplicate id, or
a lowered score backed only by planned tests.

## Current picture (starting values)

| risk | before | after | why it did or did not move |
|---|---|---|---|
| R01 altered donations | 16 Critical | 8 Medium | SEC-01, SEC-02 |
| R02 fake receipts | 16 Critical | 12 High | SEC-06 (app-level) |
| R03 quantity changes | 16 Critical | 8 Medium | SEC-01, SEC-02 |
| R04 beneficiary disclosure | 20 Critical | 20 Critical | SEC-04 not built |
| R05 data loss | 15 High | 15 High | SEC-12 not built |
| R06 key compromise | 15 High | 15 High | no SEC test for key handling |
| R07 expired or rogue certs | 16 Critical | 16 Critical | SEC-10 uses the temporary self-signed cert |
| R08 weak hashes | 12 High | 4 Low | SEC-03 |
| R09 guessing and flooding | 16 Critical | 8 Medium | SEC-11 |
| R10 repudiation | 12 High | 12 High | SEC-05, SEC-07, SEC-08 not built |

## Open questions

1. Confirm every L, I and asset rating in a team review; change `status` in the CSV when
   agreed.
2. Stream owner names are not in the repository (api_contracts.md Q5); owners here are roles.
3. Verify the ISO/IEC 27001:2022 Annex A numbers against the team's copy.
4. SEC-09 is undefined; if it covers one of these risks, add it to the evidence column.
5. Should SEC-06 count as evidence before its Docker run? It is counted here (R02 L 4 to 3)
   because the app-level test exists; revert to L 4 if the team says no.
6. Justifications live in extra CSV columns rather than a separate file, so each score and its
   reason stay on one row.
