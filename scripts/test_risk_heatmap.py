"""Tests for scripts/risk_heatmap.py.

What they confirm:
  - Score = L x I and the band boundaries (1-4 Low, 5-9 Medium, 10-15 High,
    16-25 Critical).
  - Rows whose L or I values are missing, not whole numbers, or outside 1 to 5
    are rejected with the risk id and column in the message.
  - Every risk has a treatment (mitigate, transfer, accept, avoid) and at least
    one SEC evidence reference.
  - An after-score is lower than the before-score only when the row cites a
    SEC test that exists (one not marked "(planned)").
  - The committed documentation/risk/risk_register.csv passes all of the above.
  - Running the script writes the before and after PNGs (needs matplotlib).

Run from the repository root:
    pytest scripts/test_risk_heatmap.py
"""
from __future__ import annotations

import csv
import importlib.util
import sys
from pathlib import Path

import pytest

# Load the sibling script by path, like test_hash_comparison.py does.
_SCRIPT = Path(__file__).resolve().parent / "risk_heatmap.py"
_spec = importlib.util.spec_from_file_location("risk_heatmap", _SCRIPT)
risk_heatmap = importlib.util.module_from_spec(_spec)
# dataclasses look the module up in sys.modules while the class is built.
sys.modules["risk_heatmap"] = risk_heatmap
_spec.loader.exec_module(risk_heatmap)

REPO_ROOT = Path(__file__).resolve().parent.parent
REGISTER = REPO_ROOT / "documentation" / "risk" / "risk_register.csv"

HEADER = [
    "id", "risk", "controls", "evidence",
    "L_before", "I_before", "L_after", "I_after", "treatment",
]


def _row(**overrides):
    row = {
        "id": "R99",
        "risk": "Synthetic test risk",
        "controls": "Synthetic control",
        "evidence": "SEC-02",
        "L_before": "4",
        "I_before": "4",
        "L_after": "2",
        "I_after": "4",
        "treatment": "mitigate",
    }
    row.update(overrides)
    return row


def _write(tmp_path, rows, header=HEADER):
    path = tmp_path / "register.csv"
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=header, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow(row)
    return path


# --- scoring -----------------------------------------------------------------

@pytest.mark.parametrize(
    "score, expected",
    [(1, "Low"), (4, "Low"), (5, "Medium"), (9, "Medium"), (10, "High"),
     (15, "High"), (16, "Critical"), (25, "Critical")],
)
def test_band_boundaries(score, expected):
    assert risk_heatmap.band(score) == expected


@pytest.mark.parametrize("score", [0, 26, -1])
def test_band_rejects_impossible_scores(score):
    with pytest.raises(ValueError):
        risk_heatmap.band(score)


def test_scores_are_likelihood_times_impact(tmp_path):
    risks = risk_heatmap.load_register(_write(tmp_path, [_row()]))
    assert risks[0].score_before == 16
    assert risks[0].score_after == 8


# --- rejection of bad rows ---------------------------------------------------

@pytest.mark.parametrize("column", ["L_before", "I_before", "L_after", "I_after"])
@pytest.mark.parametrize("value", ["0", "6", "-1", "2.5", "x", ""])
def test_rejects_scores_outside_1_to_5(tmp_path, column, value):
    path = _write(tmp_path, [_row(**{column: value})])
    with pytest.raises(risk_heatmap.RegisterError) as exc:
        risk_heatmap.load_register(path)
    assert "R99" in str(exc.value)
    assert column in str(exc.value)


def test_rejects_missing_column(tmp_path):
    header = [h for h in HEADER if h != "I_after"]
    path = _write(tmp_path, [_row()], header=header)
    with pytest.raises(risk_heatmap.RegisterError, match="I_after"):
        risk_heatmap.load_register(path)


@pytest.mark.parametrize("value", ["", "ignore", "Mitigate later"])
def test_rejects_unknown_treatment(tmp_path, value):
    path = _write(tmp_path, [_row(treatment=value)])
    with pytest.raises(risk_heatmap.RegisterError, match="treatment"):
        risk_heatmap.load_register(path)


@pytest.mark.parametrize("value", ["", "none", "LAB-HASH", "SEC-1"])
def test_rejects_missing_or_malformed_evidence(tmp_path, value):
    path = _write(tmp_path, [_row(evidence=value)])
    with pytest.raises(risk_heatmap.RegisterError, match="evidence"):
        risk_heatmap.load_register(path)


def test_rejects_duplicate_ids(tmp_path):
    path = _write(tmp_path, [_row(), _row()])
    with pytest.raises(risk_heatmap.RegisterError, match="duplicate"):
        risk_heatmap.load_register(path)


def test_rejects_lowered_score_with_only_planned_tests(tmp_path):
    path = _write(tmp_path, [_row(evidence="SEC-04 (planned)")])
    with pytest.raises(risk_heatmap.RegisterError, match="lowered"):
        risk_heatmap.load_register(path)


def test_unchanged_score_may_cite_only_planned_tests(tmp_path):
    path = _write(tmp_path, [_row(evidence="SEC-04 (planned)", L_after="4")])
    risks = risk_heatmap.load_register(path)
    assert risks[0].score_after == risks[0].score_before


def test_lowered_score_accepts_existing_test_beside_planned_one(tmp_path):
    path = _write(tmp_path, [_row(evidence="SEC-02; SEC-08 (planned)")])
    assert risk_heatmap.load_register(path)[0].score_after == 8


def test_empty_register_rejected(tmp_path):
    path = _write(tmp_path, [])
    with pytest.raises(risk_heatmap.RegisterError, match="no risks"):
        risk_heatmap.load_register(path)


# --- the committed register --------------------------------------------------

def test_committed_register_is_valid():
    risks = risk_heatmap.load_register(REGISTER)
    assert len(risks) >= 10
    for risk in risks:
        assert risk.treatment in risk_heatmap.TREATMENTS
        assert any(e.startswith("SEC-") for e in risk.evidence)


def test_committed_register_is_labelled_as_proposed_final_scores():
    with REGISTER.open(newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    for row in rows:
        assert row["status"] == "final score proposed 2026-12-15"
        for col in ("L_before_why", "I_before_why", "L_after_why", "I_after_why"):
            assert row[col].strip(), f"{row['id']} has no {col}"


# --- images ------------------------------------------------------------------

def test_main_writes_before_and_after_pngs(tmp_path):
    pytest.importorskip("matplotlib")
    code = risk_heatmap.main(["--csv", str(REGISTER), "--out-dir", str(tmp_path)])
    assert code == 0
    for name in ("heatmap_before.png", "heatmap_after.png"):
        data = (tmp_path / name).read_bytes()
        assert data[:8] == b"\x89PNG\r\n\x1a\n"
        assert len(data) > 5000


def test_main_returns_nonzero_and_writes_nothing_for_bad_register(tmp_path, capsys):
    bad = _write(tmp_path, [_row(L_before="9")])
    out = tmp_path / "out"
    code = risk_heatmap.main(["--csv", str(bad), "--out-dir", str(out)])
    assert code != 0
    assert "R99" in capsys.readouterr().err
    assert not out.exists() or not any(out.iterdir())
