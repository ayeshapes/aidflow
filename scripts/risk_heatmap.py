#!/usr/bin/env python3
"""Draw the AidFlow NIST SP 800-30 risk heatmaps (before and after controls).

Reads documentation/risk/risk_register.csv, validates every row, and writes two
5 x 5 likelihood-by-impact heatmaps with matplotlib:

    documentation/risk/heatmap_before.png
    documentation/risk/heatmap_after.png

Usage (from the repository root):
    python scripts/risk_heatmap.py [--csv PATH] [--out-dir DIR]

Scoring: score = L x I, where L (likelihood) and I (impact) are whole numbers
from 1 to 5. Bands: 1-4 Low, 5-9 Medium, 10-15 High, 16-25 Critical.

Validation (the script exits with status 1 and writes no image if any fails):
  - all required columns are present;
  - L_before, I_before, L_after, I_after are whole numbers from 1 to 5;
  - treatment is one of mitigate, transfer, accept, avoid;
  - evidence lists at least one SEC id (SEC-NN), items separated by ";";
    an item may carry a note in brackets, e.g. "SEC-04 (planned)";
  - an after-score lower than the before-score needs at least one SEC id that
    is not marked "(planned)", i.e. a security test that exists;
  - ids are unique.

The scores in the register are final scores proposed 2026-12-15, for the team to confirm.
"""
from __future__ import annotations

import argparse
import csv
import re
import sys
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CSV = REPO_ROOT / "documentation" / "risk" / "risk_register.csv"
DEFAULT_OUT = REPO_ROOT / "documentation" / "risk"

REQUIRED_COLUMNS = (
    "id", "risk", "controls", "evidence",
    "L_before", "I_before", "L_after", "I_after", "treatment",
)
SCORE_COLUMNS = ("L_before", "I_before", "L_after", "I_after")
TREATMENTS = ("mitigate", "transfer", "accept", "avoid")

# (upper bound inclusive, band name)
BANDS = ((4, "Low"), (9, "Medium"), (15, "High"), (25, "Critical"))

# Status palette (dataviz reference): good / warning / serious / critical.
# Each cell also prints its band name, so colour never carries meaning alone.
BAND_COLOURS = {
    "Low": "#0aac23",
    "Medium": "#fbb315",
    "High": "#f18a59",
    "Critical": "#dc3c3d",
}
BAND_TEXT = {"Low": "#ffffff", "Medium": "#0b0b0b", "High": "#0b0b0b",
             "Critical": "#ffffff"}

_EVIDENCE_ITEM = re.compile(r"^(SEC-\d{2}|LAB-[A-Z0-9]+)(\s*\((?P<note>[^)]*)\))?$")


class RegisterError(ValueError):
    """The risk register has a row the script will not draw."""


@dataclass(frozen=True)
class Risk:
    id: str
    risk: str
    treatment: str
    evidence: tuple[str, ...]
    l_before: int
    i_before: int
    l_after: int
    i_after: int

    @property
    def score_before(self) -> int:
        return self.l_before * self.i_before

    @property
    def score_after(self) -> int:
        return self.l_after * self.i_after


def band(score: int) -> str:
    """Return the band name for a score from 1 to 25."""
    if not 1 <= score <= 25:
        raise ValueError(f"score {score} is outside 1 to 25")
    for upper, name in BANDS:
        if score <= upper:
            return name
    raise AssertionError("unreachable")


def _score(row: dict, column: str, rid: str) -> int:
    raw = (row.get(column) or "").strip()
    if not re.fullmatch(r"\d+", raw) or not 1 <= int(raw) <= 5:
        raise RegisterError(
            f"{rid}: {column} must be a whole number from 1 to 5, got {raw!r}"
        )
    return int(raw)


def _evidence(row: dict, rid: str) -> tuple[str, ...]:
    items = tuple(i.strip() for i in (row.get("evidence") or "").split(";") if i.strip())
    if not items:
        raise RegisterError(f"{rid}: evidence is empty; cite at least one SEC id")
    for item in items:
        if not _EVIDENCE_ITEM.match(item):
            raise RegisterError(
                f"{rid}: evidence item {item!r} is not 'SEC-NN' or 'LAB-NAME' "
                "with an optional '(note)'"
            )
    if not any(i.startswith("SEC-") for i in items):
        raise RegisterError(f"{rid}: evidence must cite at least one SEC id")
    return items


def _has_existing_test(evidence: tuple[str, ...]) -> bool:
    for item in evidence:
        m = _EVIDENCE_ITEM.match(item)
        note = (m.group("note") or "").lower()
        if item.startswith("SEC-") and "planned" not in note:
            return True
    return False


def load_register(path: Path) -> list[Risk]:
    """Read and validate the register. Raises RegisterError on the first bad row."""
    path = Path(path)
    with path.open(newline="", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        missing = [c for c in REQUIRED_COLUMNS if c not in (reader.fieldnames or [])]
        if missing:
            raise RegisterError(f"{path}: missing column(s): {', '.join(missing)}")
        rows = list(reader)

    if not rows:
        raise RegisterError(f"{path}: no risks in the register")

    risks: list[Risk] = []
    seen: set[str] = set()
    for n, row in enumerate(rows, start=2):  # line 1 is the header
        rid = (row.get("id") or "").strip() or f"line {n}"
        if rid in seen:
            raise RegisterError(f"{rid}: duplicate id")
        seen.add(rid)

        scores = {c: _score(row, c, rid) for c in SCORE_COLUMNS}

        treatment = (row.get("treatment") or "").strip().lower()
        if treatment not in TREATMENTS:
            raise RegisterError(
                f"{rid}: treatment must be one of {', '.join(TREATMENTS)}, "
                f"got {row.get('treatment')!r}"
            )

        evidence = _evidence(row, rid)
        risk = Risk(
            id=rid,
            risk=(row.get("risk") or "").strip(),
            treatment=treatment,
            evidence=evidence,
            l_before=scores["L_before"],
            i_before=scores["I_before"],
            l_after=scores["L_after"],
            i_after=scores["I_after"],
        )
        if risk.score_after < risk.score_before and not _has_existing_test(evidence):
            raise RegisterError(
                f"{rid}: score lowered from {risk.score_before} to "
                f"{risk.score_after} but no existing SEC test is cited "
                "(all SEC ids are marked planned)"
            )
        risks.append(risk)
    return risks


def render(risks: list[Risk], which: str, out_path: Path) -> None:
    """Write one heatmap PNG. which is 'before' or 'after'."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import Patch, Rectangle

    cells: dict[tuple[int, int], list[str]] = {}
    for r in risks:
        key = (r.l_before, r.i_before) if which == "before" else (r.l_after, r.i_after)
        cells.setdefault(key, []).append(r.id)

    fig, ax = plt.subplots(figsize=(8, 7), dpi=150)
    for likelihood in range(1, 6):
        for impact in range(1, 6):
            score = likelihood * impact
            name = band(score)
            # 2 px-ish surface gap between cells
            ax.add_patch(Rectangle((impact - 0.5 + 0.02, likelihood - 0.5 + 0.02),
                                   0.96, 0.96, facecolor=BAND_COLOURS[name],
                                   edgecolor="none"))
            ink = BAND_TEXT[name]
            ax.text(impact - 0.44, likelihood + 0.40, f"{score} {name}",
                    ha="left", va="top", fontsize=7, color=ink)
            ids = cells.get((likelihood, impact), [])
            if ids:
                lines = [", ".join(ids[i:i + 3]) for i in range(0, len(ids), 3)]
                ax.text(impact, likelihood - 0.05, "\n".join(lines), ha="center",
                        va="center", fontsize=10, fontweight="bold", color=ink)

    ax.set_xlim(0.5, 5.5)
    ax.set_ylim(0.5, 5.5)
    ax.set_xticks(range(1, 6))
    ax.set_yticks(range(1, 6))
    ax.set_xlabel("Impact (1 to 5)")
    ax.set_ylabel("Likelihood (1 to 5)")
    ax.set_aspect("equal")
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color("#c2c2c2")
    ax.tick_params(colors="#474747", length=0)

    title = "before controls" if which == "before" else "after controls"
    ax.set_title(f"AidFlow risk heatmap, {title}\n"
                 "Final scores proposed 2026-12-15 (score = L x I)",
                 fontsize=11, loc="left")
    handles = [Patch(facecolor=BAND_COLOURS[n], label=label) for n, label in
               (("Low", "Low 1-4"), ("Medium", "Medium 5-9"),
                ("High", "High 10-15"), ("Critical", "Critical 16-25"))]
    ax.legend(handles=handles, loc="upper center", bbox_to_anchor=(0.5, -0.1),
              ncol=4, frameon=False, fontsize=8)
    fig.tight_layout()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_path)
    plt.close(fig)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--csv", type=Path, default=DEFAULT_CSV,
                        help=f"risk register (default: {DEFAULT_CSV.relative_to(REPO_ROOT)})")
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT,
                        help=f"where the PNGs go (default: {DEFAULT_OUT.relative_to(REPO_ROOT)})")
    args = parser.parse_args(argv)

    try:
        risks = load_register(args.csv)
    except (RegisterError, OSError) as exc:
        print(f"risk_heatmap: {exc}", file=sys.stderr)
        return 1

    for which in ("before", "after"):
        out = args.out_dir / f"heatmap_{which}.png"
        render(risks, which, out)
        print(f"wrote {out}")
    for r in risks:
        print(f"{r.id}: {r.score_before} {band(r.score_before)} -> "
              f"{r.score_after} {band(r.score_after)} ({r.treatment})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
