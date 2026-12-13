"""I-06: permission sweep. Every route x every role (and nobody) against the matrix.

WHAT IT DOES
  1. Reads every route from app.routes (nothing is hand-listed; same enumerator
     as SEC-01).
  2. Creates one active user per role (admin, warehouse, field, auditor).
  3. Calls each route as each role and with no credentials, using a dummy id for
     path parameters and no body, and compares the HTTP status with what the
     matrix allows.

HOW A STATUS IS JUDGED
  allowed  = anything except 401 / 403 / 5xx. 2xx, validation errors (422), and
             "dummy id not found" (404) all prove the permission check let the
             caller through, which is all this sweep measures.
  denied   = 401 for a caller with no credentials, 403 for a logged-in role that
             lacks the capability. (A 401 for a valid token, or a 403 for an
             anonymous caller, is reported as a mismatch: it means the wrong
             layer refused.)
  5xx      = always a mismatch. A crash must not be read as "denied".

WHERE THE EXPECTATIONS COME FROM (the three lists a reviewer must keep right)
  PUBLIC_ROUTES        shared with SEC-01 (test_security.py): the only routes
                       that need no credentials.
  ANY_AUTHENTICATED    self-service routes ANY logged-in role may call (me,
                       logout). The matrix has no row for them, so they are
                       listed here, explicitly.
  ROUTE_CAPABILITY     route -> the matrix capability it must demand.
  The roles that hold each capability come from EXPECTED in test_permissions.py,
  the independent transcription of the matrix, NOT from core/permissions.py.
  So if someone edits the production table, this sweep fails until the matrix
  literal is edited too, exactly like A-02.

A ROUTE IN NONE OF THE THREE LISTS FAILS THE SWEEP, so a new endpoint cannot be
forgotten. Likewise a list entry that names a route that no longer exists.

The same engine is run by scripts/permission_sweep.py, which also writes the
markdown table to documentation/evidence/permission_sweep.md.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi import APIRouter, Depends, FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.errors import AppError, register_error_handlers
from app.core.permissions import get_current_user, require_capability
from app.core.security import create_access_token
from app.db.base import Base
from app.db.session import get_db
from app.main import app
from app.models import User
from app.services import backup_api
from app.tests.matrix_report import ROLE_ORDER
from app.tests.test_permissions import EXPECTED
from app.tests.test_security import PUBLIC_ROUTES, enumerate_routes

ANONYMOUS = "anonymous"
COLUMNS = (ANONYMOUS, *ROLE_ORDER)
DUMMY_ID = "999999"  # no such row: allowed callers get 404/422, which still counts as "let in"

# ---------------------------------------------------------------------------
# Expectations. Edit these in the same pull request that adds or changes a route.
# ---------------------------------------------------------------------------
# Self-service routes: any authenticated, active user of any role. NOT a matrix row.
ANY_AUTHENTICATED = frozenset({
    ("GET", "/api/auth/me"),
    ("POST", "/api/auth/logout"),
})

# Route -> the matrix capability (a row of EXPECTED) that it must demand.
ROUTE_CAPABILITY: dict[tuple[str, str], str] = {
    ("POST", "/api/users"): "manage_users",
    ("GET", "/api/users"): "manage_users",
    ("GET", "/api/users/{user_id}"): "manage_users",
    ("PATCH", "/api/users/{user_id}/role"): "manage_users",
    ("POST", "/api/users/{user_id}/activate"): "manage_users",
    ("POST", "/api/users/{user_id}/deactivate"): "manage_users",
    ("POST", "/api/donors"): "edit_donations",
    ("GET", "/api/donors"): "view_donations",
    ("GET", "/api/donors/{donor_id}"): "view_donations",
    ("PATCH", "/api/donors/{donor_id}"): "edit_donations",
    ("POST", "/api/donors/{donor_id}/deactivate"): "edit_donations",
    ("POST", "/api/donations"): "edit_donations",
    ("GET", "/api/donations"): "view_donations",
    ("GET", "/api/donations/{donation_id}"): "view_donations",
    ("PATCH", "/api/donations/{donation_id}"): "edit_donations",
    ("POST", "/api/donations/{donation_id}/cancel"): "edit_donations",
    ("POST", "/api/suppliers"): "manage_procurement",
    ("GET", "/api/suppliers"): "view_purchases",
    ("GET", "/api/suppliers/{supplier_id}"): "view_purchases",
    ("PATCH", "/api/suppliers/{supplier_id}"): "manage_procurement",
    ("POST", "/api/suppliers/{supplier_id}/deactivate"): "manage_procurement",
    ("POST", "/api/items"): "manage_procurement",
    ("GET", "/api/items"): "view_inventory",
    ("GET", "/api/items/{item_id}"): "view_inventory",
    ("PATCH", "/api/items/{item_id}"): "manage_procurement",
    ("POST", "/api/items/{item_id}/deactivate"): "manage_procurement",
    ("POST", "/api/purchases"): "manage_procurement",
    ("GET", "/api/purchases"): "view_purchases",
    ("GET", "/api/purchases/{purchase_id}"): "view_purchases",
    ("PATCH", "/api/purchases/{purchase_id}"): "manage_procurement",
    ("POST", "/api/purchases/{purchase_id}/order"): "manage_procurement",
    ("POST", "/api/purchases/{purchase_id}/cancel"): "manage_procurement",
    ("POST", "/api/purchases/{purchase_id}/receive"): "record_stock_movements",
    ("POST", "/api/purchases/{purchase_id}/receipts"): "manage_procurement",
    ("GET", "/api/purchases/{purchase_id}/receipts"): "view_purchases",
    ("GET", "/api/receipts/{receipt_id}"): "view_purchases",
    ("GET", "/api/receipts/{receipt_id}/verify"): "verify_receipt_hash",
    ("GET", "/api/receipts/{receipt_id}/file"): "view_purchases",
    ("GET", "/api/inventory/movements"): "view_inventory",
    ("POST", "/api/inventory/adjustments"): "record_stock_movements",
    ("POST", "/api/inventory/donation-receipts"): "record_stock_movements",
    ("POST", "/api/inventory/damage"): "record_stock_movements",
    ("GET", "/api/certificates"): "view_certificates",
    ("GET", "/api/certificates/{serial}"): "view_certificates",
    ("POST", "/api/certificates/{serial}/revoke"): "revoke_certificates",
    ("POST", "/api/beneficiaries"): "register_beneficiary",
    ("GET", "/api/beneficiaries"): "view_beneficiary",
    ("GET", "/api/beneficiaries/{beneficiary_id}"): "view_beneficiary",
    ("POST", "/api/beneficiaries/{beneficiary_id}/assign"): "assign_beneficiary",
    ("PATCH", "/api/beneficiaries/{beneficiary_id}"): "register_beneficiary",
    ("POST", "/api/beneficiaries/{beneficiary_id}/deactivate"): "assign_beneficiary",
    ("POST", "/api/distributions"): "sign_distribution",
    ("POST", "/api/distributions/{distribution_id}/corrections"): "sign_distribution",
    ("GET", "/api/distributions"): "verify_distribution_signature",
    ("GET", "/api/distributions/{distribution_id}"): "verify_distribution_signature",
    ("PATCH", "/api/distributions/{distribution_id}"): "sign_distribution",
    ("POST", "/api/distributions/{distribution_id}/cancel"): "sign_distribution",
    ("POST", "/api/distributions/{distribution_id}/complete"): "sign_distribution",
    ("POST", "/api/distributions/{distribution_id}/signing-payload"): "sign_distribution",
    ("POST", "/api/distributions/{distribution_id}/sign"): "sign_distribution",
    ("GET", "/api/distributions/{distribution_id}/acknowledgments"): "verify_distribution_signature",
    ("POST", "/api/acknowledgments/{acknowledgment_id}/verify"): "verify_distribution_signature",
    ("GET", "/api/audit-logs"): "view_audit_log",
    ("GET", "/api/backups"): "manage_backups",
    ("POST", "/api/backups"): "manage_backups",
    ("POST", "/api/backups/{backup_id}/verify"): "manage_backups",
    ("POST", "/api/backups/{backup_id}/restore"): "manage_backups",
    ("POST", "/api/audit-logs/verify"): "view_audit_log",
}

# capability -> roles that hold it, from the independent matrix literal.
CAPABILITY_ROLES: dict[str, frozenset[str]] = {cap: frozenset(roles) for _, cap, roles in EXPECTED}


@dataclass(frozen=True)
class Policy:
    public: frozenset
    any_authenticated: frozenset
    route_capability: dict
    capability_roles: dict


POLICY = Policy(PUBLIC_ROUTES, ANY_AUTHENTICATED, ROUTE_CAPABILITY, CAPABILITY_ROLES)


# ---------------------------------------------------------------------------
# Result objects
# ---------------------------------------------------------------------------
@dataclass
class Cell:
    status: int
    expect: str            # "allow" or "deny"
    problem: str | None    # None = matches the matrix


@dataclass
class Row:
    method: str
    path: str
    policy: str                                   # "public", "any authenticated", a capability, or "NOT COVERED"
    cells: dict[str, Cell] = field(default_factory=dict)


@dataclass
class SweepReport:
    rows: list[Row]
    problems: list[str]          # every reason the sweep fails, in plain words
    capabilities_without_route: list[str]
    role_checks: int

    @property
    def ok(self) -> bool:
        return not self.problems

    def failure_message(self) -> str:
        return "Permission sweep FAILED:\n  - " + "\n  - ".join(self.problems)

    def to_markdown(self, generated_at: datetime | None = None) -> str:
        return render_markdown(self, generated_at)


# ---------------------------------------------------------------------------
# Judging one response
# ---------------------------------------------------------------------------
def _expected(column: str, allowed_roles: frozenset[str] | None) -> str:
    """allowed_roles None means 'public': everyone, including anonymous.
    Otherwise anonymous is always denied and a role is allowed if it is listed."""
    if allowed_roles is None:
        return "allow"
    if column == ANONYMOUS:
        return "deny"
    return "allow" if column in allowed_roles else "deny"


def judge(column: str, status: int, expect: str) -> str | None:
    """Return None if the status matches the matrix, else the reason it does not."""
    if status >= 500:
        return f"server error {status} (a crash cannot be read as allowed or denied)"
    if expect == "allow":
        if status in (401, 403):
            return f"{column} should be ALLOWED but got {status}"
        return None
    want = 401 if column == ANONYMOUS else 403
    if status == want:
        return None
    if status in (401, 403):
        return f"{column} was denied with {status}, expected {want}"
    return f"{column} should be DENIED ({want}) but got {status}: the route let them in"


def dummy_path(template: str) -> str:
    out, i = [], 0
    while i < len(template):
        if template[i] == "{":
            i = template.index("}", i) + 1
            out.append(DUMMY_ID)
        else:
            out.append(template[i])
            i += 1
    return "".join(out)


# ---------------------------------------------------------------------------
# The sweep
# ---------------------------------------------------------------------------
def run_sweep(target_app: FastAPI | None = None, policy: Policy | None = None) -> SweepReport:
    """Probe every route of `target_app` (default: the real app). Never raises
    for a mismatch; read SweepReport.ok / .problems. Always uses a throw-away
    in-memory database, whatever DATABASE_URL says."""
    target_app = target_app or app
    policy = policy or POLICY
    problems: list[str] = []

    routes = enumerate_routes(target_app.routes)

    # ---- the lists must agree with the routes and with each other ----------
    named = {
        "PUBLIC_ROUTES": set(policy.public),
        "ANY_AUTHENTICATED": set(policy.any_authenticated),
        "ROUTE_CAPABILITY": set(policy.route_capability),
    }
    for list_name, entries in named.items():
        for method, path in sorted(entries - routes, key=lambda x: (x[1], x[0])):
            problems.append(
                f"{list_name} names {method} {path}, which is not a route of the app "
                "(renamed or removed?). Remove or fix the entry so it cannot leave a hole."
            )
    seen_in: dict[tuple[str, str], list[str]] = {}
    for list_name, entries in named.items():
        for r in entries:
            seen_in.setdefault(r, []).append(list_name)
    for r, lists in sorted(seen_in.items(), key=lambda x: (x[0][1], x[0][0])):
        if len(lists) > 1:
            problems.append(f"{r[0]} {r[1]} is in more than one list ({', '.join(lists)}); it must be in exactly one.")
    for (method, path), cap in sorted(policy.route_capability.items(), key=lambda x: (x[0][1], x[0][0])):
        if cap not in policy.capability_roles:
            problems.append(f"ROUTE_CAPABILITY maps {method} {path} to {cap!r}, which is not a row of the matrix.")

    # ---- one active user per role, in a private in-memory database ---------
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    user_ids: dict[str, int] = {}
    with sessionmaker(bind=engine, autoflush=False)() as db:
        for role in ROLE_ORDER:
            # Nobody logs in here (tokens are minted directly), so the hash is an obvious placeholder.
            user = User(username=f"sweep-{role}", password_hash="not-a-real-hash", role=role, is_active=True)
            db.add(user)
            db.commit()
            user_ids[role] = user.id

    def override_db():
        with sessionmaker(bind=engine, autoflush=False)() as s:
            yield s

    previous = dict(target_app.dependency_overrides)
    target_app.dependency_overrides[get_db] = override_db
    # POST /backups needs no body, so the sweep would start a REAL pg_dump of the live database.
    real_backup = backup_api.create

    def no_backup(db, actor_id):
        raise AppError(409, "INVALID_STATE", "no real backup during the sweep")

    backup_api.create = no_backup
    rows: list[Row] = []
    role_checks = 0
    try:
        client = TestClient(target_app, raise_server_exceptions=False, follow_redirects=False)
        for method, path in sorted(routes, key=lambda x: (x[1], x[0])):
            key = (method, path)
            if key in policy.public:
                policy_label, allowed_roles = "public", None
            elif key in policy.any_authenticated:
                policy_label, allowed_roles = "any authenticated", frozenset(ROLE_ORDER)
            elif key in policy.route_capability and policy.route_capability[key] in policy.capability_roles:
                cap = policy.route_capability[key]
                policy_label, allowed_roles = cap, policy.capability_roles[cap]
            elif key in policy.route_capability:
                rows.append(Row(method, path, "UNKNOWN CAPABILITY"))
                continue
            else:
                rows.append(Row(method, path, "NOT COVERED"))
                problems.append(
                    f"{method} {path} is NOT covered by the permission matrix. Add it to ROUTE_CAPABILITY "
                    "(with the matrix capability it must demand), to ANY_AUTHENTICATED (self-service route "
                    "for any logged-in role) or, if it is meant to be public, to PUBLIC_ROUTES in "
                    "test_security.py. The sweep fails until then so new endpoints cannot be forgotten."
                )
                continue

            row = Row(method, path, policy_label)
            for column in COLUMNS:
                headers = {}
                if column != ANONYMOUS:
                    # A fresh token per request: logout revokes its token.
                    token, _ = create_access_token(user_ids[column], column)
                    headers = {"Authorization": f"Bearer {token}"}
                status = client.request(method, dummy_path(path), headers=headers).status_code
                expect = _expected(column, allowed_roles)
                problem = judge(column, status, expect)
                row.cells[column] = Cell(status, expect, problem)
                role_checks += 1
                if problem:
                    problems.append(f"{method} {path} ({policy_label}): {problem}")
            rows.append(row)
    finally:
        backup_api.create = real_backup
        target_app.dependency_overrides.clear()
        target_app.dependency_overrides.update(previous)
        engine.dispose()

    used = set(policy.route_capability.values())
    unused = sorted(cap for cap in policy.capability_roles if cap not in used)
    return SweepReport(rows, problems, unused, role_checks)


# ---------------------------------------------------------------------------
# Markdown
# ---------------------------------------------------------------------------
def _cell_text(cell: Cell | None) -> str:
    if cell is None:
        return "-"
    if cell.problem:
        return f"**FAIL** {cell.status} (want {cell.expect})"
    return f"{cell.expect} {cell.status}"


def render_markdown(report: SweepReport, generated_at: datetime | None = None) -> str:
    when = (generated_at or datetime.now(timezone.utc)).strftime("%Y-%m-%d %H:%M UTC")
    verdict = "PASS" if report.ok else "FAIL"
    covered = [r for r in report.rows if r.cells]
    lines = [
        "# Permission sweep (I-06)",
        "",
        f"Generated {when} by `scripts/permission_sweep.py`. **Result: {verdict}**: "
        f"{len(report.rows)} routes, {report.role_checks} route x caller checks, "
        f"{len(report.problems)} problem(s).",
        "",
        "Every route of the app is read from `app.routes` and called once per caller, against a throw-away "
        "in-memory database with one active user per role. Path parameters use a dummy id "
        f"(`{DUMMY_ID}`) and no body, so only the permission decision is measured.",
        "",
        "- `allow NNN`: the caller got through the permission check (any status except 401, 403 or 5xx; "
        "e.g. 200, 404 for the dummy id, 422 for the empty body).",
        "- `deny 401`: no credentials. `deny 403`: logged in, but the role lacks the capability.",
        "- `**FAIL** NNN (want ...)`: the status disagrees with the matrix.",
        "",
        "| Route | Policy | " + " | ".join(COLUMNS) + " |",
        "|---|---|" + "|".join("---" for _ in COLUMNS) + "|",
    ]
    for row in report.rows:
        cells = " | ".join(_cell_text(row.cells.get(c)) for c in COLUMNS)
        lines.append(f"| `{row.method} {row.path}` | {row.policy} | {cells} |")
    lines.append("")
    if report.problems:
        lines += ["## Problems", ""] + [f"- {p}" for p in report.problems] + [""]
    if report.capabilities_without_route:
        lines += [
            "## Matrix rows with no route yet",
            "",
            "These capabilities exist in the matrix but no current route demands them (expected until "
            "their tickets land; they are not a failure): "
            + ", ".join(f"`{c}`" for c in report.capabilities_without_route) + ".",
            "",
        ]
    if covered:
        lines += [
            "## Expected roles per policy (capability roles come from the matrix literal in `test_permissions.py`)",
            "",
            "| Policy | Roles |",
            "|---|---|",
        ]
        for cap in dict.fromkeys(r.policy for r in covered):
            roles = CAPABILITY_ROLES.get(cap)
            if roles is not None:
                lines.append(f"| `{cap}` | {', '.join(r for r in ROLE_ORDER if r in roles)} |")
            else:
                lines.append(f"| {cap} | {'everyone, including anonymous' if cap == 'public' else 'any logged-in role'} |")
        lines.append("")
    return "\n".join(lines)


# ===========================================================================
# Tests
# ===========================================================================
@pytest.fixture(scope="module")
def real_report() -> SweepReport:
    return run_sweep()


def test_real_app_follows_the_permission_matrix(real_report):
    assert real_report.ok, real_report.failure_message()


def test_every_route_is_in_the_report_with_every_caller(real_report):
    swept = {(r.method, r.path) for r in real_report.rows}
    assert swept == enumerate_routes(app.routes)
    assert len(swept) >= 10, "the app should have at least the auth, users, health and docs routes"
    for row in real_report.rows:
        assert set(row.cells) == set(COLUMNS), f"{row.method} {row.path} is missing a caller"
    assert real_report.role_checks == len(real_report.rows) * len(COLUMNS)


def test_the_public_allowlist_is_the_one_sec01_uses():
    from app.tests import test_security

    assert POLICY.public is test_security.PUBLIC_ROUTES  # one list, two tests: they cannot drift apart


def test_matrix_roles_come_from_the_independent_literal_not_the_production_table():
    from app.core import permissions as perm

    assert CAPABILITY_ROLES == {cap: frozenset(roles) for _, cap, roles in EXPECTED}
    assert CAPABILITY_ROLES is not perm.PERMISSIONS


def test_expected_statuses_for_a_few_known_cells(real_report):
    """Pin a handful of cells so the sweep cannot go green by judging everything 'allowed'."""
    rows = {(r.method, r.path): r for r in real_report.rows}
    users = rows[("GET", "/api/users")]
    assert users.cells[ANONYMOUS].status == 401
    assert users.cells["admin"].status == 200
    for role in ("warehouse", "field", "auditor"):
        assert users.cells[role].status == 403
    assert rows[("GET", "/api/auth/me")].cells["field"].status == 200
    assert rows[("GET", "/api/auth/me")].cells[ANONYMOUS].status == 401
    assert rows[("GET", "/api/health")].cells[ANONYMOUS].status == 200
    # dummy id: admin passes the permission check and meets "not found"
    assert rows[("GET", "/api/users/{user_id}")].cells["admin"].status == 404
    assert rows[("GET", "/api/users/{user_id}")].cells["auditor"].status == 403


def test_the_sweep_leaves_the_apps_dependency_overrides_alone():
    sentinel = object()
    app.dependency_overrides[sentinel] = sentinel
    try:
        run_sweep()
        assert app.dependency_overrides == {sentinel: sentinel}
    finally:
        app.dependency_overrides.pop(sentinel, None)


# ---------------------------------------------------------------------------
# The sweep must be able to FAIL. Each test builds a small app with one
# deliberate mistake and checks that exactly that mistake is reported.
# ---------------------------------------------------------------------------
def _mini(build) -> FastAPI:
    mini = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    register_error_handlers(mini)
    build(mini)
    return mini


def _policy(route_capability=None, public=(), any_authenticated=()) -> Policy:
    return Policy(frozenset(public), frozenset(any_authenticated), dict(route_capability or {}), CAPABILITY_ROLES)


def test_a_correctly_wired_app_passes():
    def build(m):
        m.add_api_route("/donations", lambda u=Depends(require_capability("view_donations")): {}, methods=["GET"])
        m.add_api_route("/me", lambda u=Depends(get_current_user): {}, methods=["GET"])
        m.add_api_route("/ping", lambda: {}, methods=["GET"])

    report = run_sweep(
        _mini(build),
        _policy({("GET", "/donations"): "view_donations"}, public={("GET", "/ping")}, any_authenticated={("GET", "/me")}),
    )
    assert report.ok, report.failure_message()
    cells = {r.path: r.cells for r in report.rows}
    assert [cells["/donations"][c].status for c in COLUMNS] == [401, 200, 200, 403, 200]  # anon, A, W, F, U


def test_a_route_missing_from_the_matrix_fails_with_a_clear_message():
    def build(m):
        m.add_api_route("/brand-new", lambda u=Depends(require_capability("manage_users")): {}, methods=["POST"])

    report = run_sweep(_mini(build), _policy())
    assert not report.ok
    msg = report.failure_message()
    assert "POST /brand-new is NOT covered by the permission matrix" in msg
    assert "ROUTE_CAPABILITY" in msg and "ANY_AUTHENTICATED" in msg and "PUBLIC_ROUTES" in msg
    assert report.rows[0].policy == "NOT COVERED" and not report.rows[0].cells  # not probed


def test_a_route_with_no_auth_dependency_is_caught():
    def build(m):
        m.add_api_route("/oops", lambda: {}, methods=["GET"])  # forgot Depends(...)

    report = run_sweep(_mini(build), _policy({("GET", "/oops"): "manage_users"}))
    assert not report.ok
    assert any("GET /oops" in p and "anonymous should be DENIED (401) but got 200" in p for p in report.problems)
    assert any("warehouse should be DENIED (403) but got 200" in p for p in report.problems)


def test_a_route_demanding_the_wrong_capability_is_caught():
    def build(m):  # matrix says view_donations (admin, warehouse, auditor); route demands manage_users (admin)
        m.add_api_route("/donations", lambda u=Depends(require_capability("manage_users")): {}, methods=["GET"])

    report = run_sweep(_mini(build), _policy({("GET", "/donations"): "view_donations"}))
    assert not report.ok
    problems = " | ".join(report.problems)
    assert "warehouse should be ALLOWED but got 403" in problems
    assert "auditor should be ALLOWED but got 403" in problems
    assert len(report.problems) == 2  # exactly warehouse and auditor; anonymous, admin and field are right


def test_a_route_that_is_too_strict_for_any_authenticated_is_caught():
    def build(m):
        m.add_api_route("/me", lambda u=Depends(require_capability("manage_users")): {}, methods=["GET"])

    report = run_sweep(_mini(build), _policy(any_authenticated={("GET", "/me")}))
    assert "field should be ALLOWED but got 403" in report.failure_message()


def test_a_crashing_route_is_a_failure_not_a_denial():
    def build(m):
        def boom(u=Depends(require_capability("view_donations"))):
            raise RuntimeError("deliberate test crash")

        m.add_api_route("/boom", boom, methods=["GET"])

    report = run_sweep(_mini(build), _policy({("GET", "/boom"): "view_donations"}))
    assert any("server error 500" in p for p in report.problems)


def test_a_valid_token_rejected_with_401_is_a_mismatch():
    def build(m):  # refuses every authenticated caller with 401 instead of 403
        from fastapi import HTTPException

        def always_401(u=Depends(get_current_user)):
            raise HTTPException(status_code=401, detail="Not authenticated")

        m.add_api_route("/x", always_401, methods=["GET"])

    report = run_sweep(_mini(build), _policy({("GET", "/x"): "manage_users"}))
    assert any("field was denied with 401, expected 403" in p for p in report.problems)


def test_stale_list_entries_are_reported():
    def build(m):
        m.add_api_route("/ping", lambda: {}, methods=["GET"])

    report = run_sweep(
        _mini(build),
        _policy({("GET", "/gone"): "manage_users"}, public={("GET", "/ping"), ("GET", "/also-gone")},
                any_authenticated={("POST", "/me-gone")}),
    )
    msg = report.failure_message()
    assert "ROUTE_CAPABILITY names GET /gone, which is not a route" in msg
    assert "PUBLIC_ROUTES names GET /also-gone, which is not a route" in msg
    assert "ANY_AUTHENTICATED names POST /me-gone, which is not a route" in msg


def test_a_route_listed_twice_or_with_an_unknown_capability_is_reported():
    def build(m):
        m.add_api_route("/a", lambda u=Depends(require_capability("manage_users")): {}, methods=["GET"])
        m.add_api_route("/b", lambda: {}, methods=["GET"])

    report = run_sweep(
        _mini(build),
        _policy({("GET", "/a"): "manage_users", ("GET", "/b"): "view_donatoins"},  # typo
                any_authenticated={("GET", "/a")}),
    )
    msg = report.failure_message()
    assert "GET /a is in more than one list (ANY_AUTHENTICATED, ROUTE_CAPABILITY)" in msg
    assert "maps GET /b to 'view_donatoins', which is not a row of the matrix" in msg


def test_routes_behind_a_nested_router_prefix_are_swept():
    def build(m):
        nested = APIRouter(prefix="/v2")
        nested.add_api_route("/things/{thing_id}", lambda thing_id, u=Depends(require_capability("view_inventory")): {}, methods=["DELETE"])
        m.include_router(nested)

    report = run_sweep(_mini(build), _policy({("DELETE", "/v2/things/{thing_id}"): "view_inventory"}))
    assert report.ok, report.failure_message()
    assert [r.path for r in report.rows] == ["/v2/things/{thing_id}"]


# ---------------------------------------------------------------------------
# Markdown output
# ---------------------------------------------------------------------------
def test_markdown_has_one_row_per_route_and_one_column_per_caller(real_report):
    md = real_report.to_markdown(datetime(2026, 1, 2, 3, 4, tzinfo=timezone.utc))
    assert "Result: PASS" in md and "2026-01-02 03:04 UTC" in md
    header = next(line for line in md.splitlines() if line.startswith("| Route |"))
    assert header == "| Route | Policy | anonymous | admin | warehouse | field | auditor |"
    for row in real_report.rows:
        assert f"| `{row.method} {row.path}` |" in md
    assert "| `GET /api/users` | manage_users | deny 401 | allow 200 | deny 403 | deny 403 | deny 403 |" in md
    assert "| **FAIL**" not in md  # no failing table cell (the legend mentions the word)
    assert "## Problems" not in md


def test_markdown_of_a_failing_sweep_shows_fail_cells_and_problems():
    def build(m):
        m.add_api_route("/oops", lambda: {}, methods=["GET"])
        m.add_api_route("/unlisted", lambda: {}, methods=["GET"])

    report = run_sweep(_mini(build), _policy({("GET", "/oops"): "manage_users"}))
    md = report.to_markdown()
    assert "Result: FAIL" in md
    assert "**FAIL** 200 (want deny)" in md
    assert "| `GET /unlisted` | NOT COVERED |" in md
    assert "## Problems" in md and "NOT covered by the permission matrix" in md


def test_every_matrix_row_now_has_a_route(real_report):
    assert real_report.capabilities_without_route == []  # backups (I-04) was the last one
    assert "## Matrix rows with no route yet" not in real_report.to_markdown()


# ---------------------------------------------------------------------------
# scripts/permission_sweep.py (skipped when the repo's scripts/ folder is not
# visible, e.g. inside the backend container which mounts only ./backend)
# ---------------------------------------------------------------------------
SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "permission_sweep.py"


def _load_script():
    import importlib.util

    spec = importlib.util.spec_from_file_location("permission_sweep_script", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.skipif(not SCRIPT.exists(), reason="scripts/ is not mounted here")
def test_script_writes_the_report_and_exits_zero_when_everything_matches(tmp_path):
    out = tmp_path / "evidence" / "permission_sweep.md"
    assert _load_script().main(["--output", str(out)]) == 0
    text = out.read_text()
    assert "Result: PASS" in text and "`GET /api/users`" in text


@pytest.mark.skipif(not SCRIPT.exists(), reason="scripts/ is not mounted here")
def test_script_exits_non_zero_on_a_mismatch_and_still_writes_the_report(tmp_path, capsys):
    def build(m):
        m.add_api_route("/oops", lambda: {}, methods=["GET"])

    failing = lambda: run_sweep(_mini(build), _policy({("GET", "/oops"): "manage_users"}))  # noqa: E731
    out = tmp_path / "permission_sweep.md"
    assert _load_script().main(["--output", str(out)], run=failing) == 1
    assert "Result: FAIL" in out.read_text()
    assert "FAILED" in capsys.readouterr().out
