#!/usr/bin/env python3
"""I-06 permission sweep: every route x every role against the permission matrix.

Usage (from the repo root, with backend/requirements.txt installed):
    python scripts/permission_sweep.py [--output documentation/evidence/permission_sweep.md]

Writes the route x role table (markdown) and exits 0 if every status matches the
matrix, 1 on any mismatch, 2 if the report cannot be written. The report is
written even when the sweep fails, so the FAIL cells can be read.

Safe by construction: it uses a throw-away in-memory SQLite database and forces
DATABASE_URL to sqlite://, so it can never touch a real database. Secrets are
not needed; fake placeholder values are used for settings that are not set.

The engine and the expectations live in backend/app/tests/test_permission_sweep.py
(the same code pytest runs), so the script and the test cannot disagree.

Inside Docker (the container mounts only ./backend, so mount scripts and the
output folder too):
    docker compose run --rm \
      -v "$PWD/scripts:/sweep:ro" -v "$PWD/documentation:/documentation" \
      backend python /sweep/permission_sweep.py --output /documentation/evidence/permission_sweep.md
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
DEFAULT_OUTPUT = REPO / "documentation" / "evidence" / "permission_sweep.md"


def _prepare_environment() -> None:
    """Make `import app...` work and settings loadable, before the app is imported."""
    for candidate in (REPO / "backend", Path.cwd()):
        if (candidate / "app" / "main.py").exists() and str(candidate) not in sys.path:
            sys.path.insert(0, str(candidate))
    os.environ["DATABASE_URL"] = "sqlite://"  # forced: the sweep must never see a real database
    # Obviously fake, only used when the environment does not already provide values.
    os.environ.setdefault("JWT_SECRET", "sweep-only-fake-secret-sweep-only-fake-secret-0123")
    os.environ.setdefault("FIELD_ENCRYPTION_KEY", "AgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgI=")  # base64 of 32 bytes, sweep only
    os.environ.setdefault("BACKUP_KEY", "sweep-only-fake-key")


def main(argv: list[str] | None = None, run=None) -> int:
    parser = argparse.ArgumentParser(description="Sweep every route x role against the permission matrix.")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT, help=f"markdown report (default: {DEFAULT_OUTPUT.relative_to(REPO)})")
    args = parser.parse_args(argv)

    if "app.main" not in sys.modules:  # already imported when called from pytest
        _prepare_environment()
    from app.tests.test_permission_sweep import run_sweep

    report = (run or run_sweep)()

    try:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(report.to_markdown(), encoding="utf-8")
    except OSError as exc:
        print(f"ERROR: cannot write {args.output}: {exc}", file=sys.stderr)
        return 2

    if report.ok:
        print(f"PASS: {len(report.rows)} routes, {report.role_checks} route x caller checks, 0 mismatches.")
    else:
        print(report.failure_message())
        print(f"\nFAIL: {len(report.problems)} problem(s) across {len(report.rows)} routes.")
    print(f"Report: {args.output}")
    return 0 if report.ok else 1


if __name__ == "__main__":
    sys.exit(main())
