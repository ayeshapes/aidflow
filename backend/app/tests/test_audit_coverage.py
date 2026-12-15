"""Audit coverage (Phase 5): every state-changing route must lead to audit.record.

This is a STATIC check: it follows the calls from each endpoint function through app.* code and
looks for audit.record. It catches a new route that forgets auditing completely; it does not
prove that every branch writes a row, or that a route writes exactly one (the per-route tests check
the entries themselves).

KNOWN LIMITATION (decision 2026-12-15, replaces the plan's spy-based test of I-05): a spy test needs a
valid body and valid state for every one of the state-changing routes, which the permission sweep
(dummy ids, empty bodies) cannot supply. "Exactly one entry" is therefore proved route by route in the
feature tests (e.g. test_sec07_api.py, test_backups_api.py, test_deactivate.py) and listed in
the Limitations section (Phase 9, P9-06)."""
import ast
import inspect
import sys

from app.main import app
from app.services import audit
from app.tests.test_permission_sweep import enumerate_routes

# Routes that change nothing, with the reason.
EXEMPT = {
    ("POST", "/api/distributions/{distribution_id}/signing-payload"): "only computes the text to be signed",
}


def _resolve(node, module):
    """The object a Name / a.b expression refers to in `module`, else None."""
    if isinstance(node, ast.Name):
        return getattr(module, node.id, None)
    if isinstance(node, ast.Attribute):
        base = _resolve(node.value, module)
        return getattr(base, node.attr, None) if inspect.ismodule(base) else None
    return None


def _reaches_audit(func, seen) -> bool:
    func = inspect.unwrap(func)
    if func is audit.record:
        return True
    if func in seen or not inspect.isfunction(func) or not func.__module__.startswith("app."):
        return False
    seen.add(func)
    module = sys.modules[func.__module__]
    source = inspect.getsource(func)
    tree = ast.parse("if True:\n" + source if source[:1].isspace() else source)  # nested functions
    # Any referenced function counts (called directly, or passed to a helper or a lambda).
    refs = (_resolve(n, module) for n in ast.walk(tree) if isinstance(n, (ast.Name, ast.Attribute)))
    return any(_reaches_audit(r, seen) for r in refs if inspect.isfunction(r))


def _mutating():
    return {r for r in enumerate_routes(app.routes) if r[0] in ("POST", "PUT", "PATCH", "DELETE")}


def test_every_changing_route_is_audited():
    from app import api

    wanted = _mutating()
    found = {}
    for name in dir(api):
        module = getattr(api, name)
        router = getattr(module, "router", None)
        for route in getattr(router, "routes", []):
            for method in route.methods:
                for key in wanted:
                    if key[0] == method and key[1] == "/api" + route.path:
                        found[key] = route.endpoint
    assert set(found) == wanted, f"routes not inspected: {sorted(wanted - set(found))}"
    silent = [k for k, f in sorted(found.items()) if k not in EXEMPT and not _reaches_audit(f, set())]
    assert silent == [], f"state-changing routes with no path to audit.record: {silent}"
    assert set(EXEMPT) <= wanted, "EXEMPT names a route that no longer exists"


def test_the_checker_notices_a_route_without_audit():
    from app.api import health

    assert not _reaches_audit(health.router.routes[0].endpoint, set())
