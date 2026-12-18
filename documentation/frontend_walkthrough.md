# Frontend walk-through: navigation per role, and defect log

Written 2026-12-15 against `main` at merge `2fed6a3`, from `frontend/src/auth/navigation.js` (menu entries),
`frontend/src/App.jsx` (routes and their `ProtectedRoute capability`), `frontend/src/auth/permissions.js`
(capabilities per role; it matches `backend/app/core/permissions.py`), `frontend/src/components/Layout.jsx`
and the page files in `frontend/src/pages/`. Use the seed users `admin1`, `warehouse1`, `field1`, `auditor1`
(`python -m app.seed --demo-data`) and synthetic data only.

How the menu is built: `Layout.jsx` always shows **Dashboard** (`/`), then every `NAV_ITEMS` entry whose
capability the role holds (`navItemsFor`). The Dashboard lists the same entries as cards with their title
and description. Typing the URL of a page the role lacks shows the 403 page (`ProtectedRoute` renders
`Forbidden.jsx`); an unknown URL shows 404 (`NotFound.jsx`). No page contains hard-coded data rows: every
list comes from `apiFetch` (`frontend/src/api/client.js`), so anything that looks like mock data in the browser
is a defect to log.

Fill in the last two columns while you click through. "Works" = the page loads, the list shows data from the
API and the actions in "expected content" succeed or fail with the expected message. "Mock data seen" = any
row, name or number that did not come from the database (yes/no, and what).

## admin (`admin1`)

| role | entry | route | capability | expected content | works yes/no | mock data seen |
|---|---|---|---|---|---|---|
| admin | Dashboard | `/` | logged in | "Welcome, admin1", green "Backend is healthy" box, 10 page cards | | |
| admin | Users | `/users` | manage_users | user list with paging; create user; change role; activate / deactivate | | |
| admin | Donations | `/donations` | view_donations | donors and donations lists; **add donor, record donation, cancel donation** (edit_donations) | | |
| admin | Suppliers | `/suppliers` | view_purchases | supplier list, read only (no add form: manage_procurement is warehouse only) | | |
| admin | Purchases | `/purchases` | view_purchases | purchase list, receipts per purchase, **verify receipt** (verify_receipt_hash); no create, order, receive or upload | | |
| admin | Inventory | `/inventory` | view_inventory | items and movement history, read only (no adjustment form) | | |
| admin | Beneficiaries | `/beneficiaries` | view_beneficiary | all beneficiaries, personal details **masked** (last 4 characters) with the notice "Personal details are masked for your role"; **register** and **assign to an officer** | | |
| admin | Distributions | `/distributions` | verify_distribution_signature | all distributions; signature history and **Verify**; no create, complete, sign or correct | | |
| admin | Audit log | `/audit` | view_audit_log | entries newest first, filters (action, outcome), **Verify chain** | | |
| admin | Certificates | `/certificates` | view_certificates | all certificates with status; **revoke** with a reason (revoke_certificates) | | |
| admin | Backups | `/backups` | manage_backups | backup list; **Create backup**, **Verify**, **Test restore** (scratch database) | | |

## warehouse (`warehouse1`)

| role | entry | route | capability | expected content | works yes/no | mock data seen |
|---|---|---|---|---|---|---|
| warehouse | Dashboard | `/` | logged in | welcome, health box, 4 page cards | | |
| warehouse | Donations | `/donations` | view_donations | donors and donations, read only (no add or cancel) | | |
| warehouse | Suppliers | `/suppliers` | view_purchases | supplier list; **add supplier** (manage_procurement) | | |
| warehouse | Purchases | `/purchases` | view_purchases | purchase list; **create, order, cancel, attach receipt** (manage_procurement); **receive** (record_stock_movements); **verify receipt** | | |
| warehouse | Inventory | `/inventory` | view_inventory | items and movement history; **record adjustment** (record_stock_movements) | | |

Should **not** appear for warehouse: Users, Beneficiaries, Distributions, Audit log, Certificates, Backups.

## field (`field1`)

| role | entry | route | capability | expected content | works yes/no | mock data seen |
|---|---|---|---|---|---|---|
| field | Dashboard | `/` | logged in | welcome, health box, 4 page cards | | |
| field | Inventory | `/inventory` | view_inventory | items and movement history, read only | | |
| field | Beneficiaries | `/beneficiaries` | view_beneficiary | **only own** beneficiaries with **full** personal details; **register** (assigned to self) | | |
| field | Distributions | `/distributions` | verify_distribution_signature | **only own** distributions; **new draft**, **complete**, **cancel** (draft), **sign** with login password (completed), **correction** (signed), signature history, **Verify** | | |
| field | Certificates | `/certificates` | view_certificates | **only own** certificate(s); no revoke | | |

Should **not** appear for field: Users, Donations, Suppliers, Purchases, Audit log, Backups.

## auditor (`auditor1`)

| role | entry | route | capability | expected content | works yes/no | mock data seen |
|---|---|---|---|---|---|---|
| auditor | Dashboard | `/` | logged in | welcome, health box, 8 page cards | | |
| auditor | Donations | `/donations` | view_donations | donors and donations, read only | | |
| auditor | Suppliers | `/suppliers` | view_purchases | supplier list, read only | | |
| auditor | Purchases | `/purchases` | view_purchases | purchase list and receipts; **verify receipt**; nothing else | | |
| auditor | Inventory | `/inventory` | view_inventory | items and movement history, read only | | |
| auditor | Beneficiaries | `/beneficiaries` | view_beneficiary | all beneficiaries, personal details shown as "hidden" with the notice "Personal details are hidden for your role"; no register or assign | | |
| auditor | Distributions | `/distributions` | verify_distribution_signature | all distributions; signature history and **Verify** only | | |
| auditor | Audit log | `/audit` | view_audit_log | entries, filters, **Verify chain** | | |
| auditor | Certificates | `/certificates` | view_certificates | all certificates; no revoke | | |

Should **not** appear for auditor: Users, Backups.

## Negative checks (every role)

| step | expected |
|---|---|
| Type `/backups` as warehouse, field and auditor | 403 page, no API call succeeds |
| Type `/users` as everyone except admin | 403 page |
| Type `/no-such-page` | 404 page inside the frame |
| Log out, then press Back | sent to `/login`; no page content |

## Features with an API but no page control (do not log as defects; known gaps)

Read from `frontend/src/pages/` (none of these routes is called there): create or edit catalogue items; edit
donors, donations, suppliers, draft purchases and draft distributions (PATCH); deactivate donors, suppliers and
items; edit or deactivate beneficiaries; record a donation receipt or damage in stock
(`POST /inventory/donation-receipts`, `POST /inventory/damage`). Use Swagger (`/api/docs`) for those.

## Defect log template

| ID | role | page / route | step (what you did) | what happened (expected vs. seen; status code and `error.code` if shown) | fix (file and change) | retest result (date, pass/fail) |
|---|---|---|---|---|---|---|
| UI-01 | | | | | | |
| UI-02 | | | | | | |
| UI-03 | | | | | | |

Rules: one defect per row; never paste a token, password, key or real personal data; attach a screenshot as
`documentation/evidence/UI/<ID>.png` if useful; a defect is closed only when the retest column says pass.
