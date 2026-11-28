"""`make results` pipeline on a SYNTHETIC fixture (never a real result): tables, plots, labels, CI check."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

import toolstrike.execution as ex
import toolstrike.results_report as rr

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests" / "fixtures_synthetic" / "execution_banking_SYNTHETIC.jsonl"


def _repo(tmp_path: Path, rows: list[dict] | None = None) -> Path:
    (tmp_path / "fixtures").mkdir()
    (tmp_path / "fixtures" / "MANIFEST.json").write_text("{}", encoding="utf-8")
    (tmp_path / "docs").mkdir()
    for rel in ("README.md", "docs/RESUME_LINE.md", "docs/LINKEDIN_DRAFT.md"):
        shutil.copy(ROOT / rel, tmp_path / rel)
    if rows is not None:
        raw = tmp_path / ex.RAW_REL
        raw.parent.mkdir(parents=True)
        raw.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    ex.build(root=tmp_path)
    ex.build_guard(root=tmp_path)
    rr.build(root=tmp_path)
    return tmp_path


def _fixture_rows() -> list[dict]:
    return ex.load_rows(FIXTURE)


def test_not_run_everything_is_tbd(tmp_path):
    root = _repo(tmp_path)
    readme = (root / "README.md").read_text(encoding="utf-8")
    assert "**TBD** - status `not_run`" in readme
    assert "<!--exnum:result_label-->TBD<!--/exnum-->" in readme
    assert "TBD (not run)" in readme
    assert ">TBD</text>" in (root / rr.ROC_REL).read_text(encoding="utf-8")
    ex.check(root=root)
    rr.check(root=root)


def test_synthetic_fixture_fills_tables_and_plots_with_label(tmp_path):
    root = _repo(tmp_path, _fixture_rows())
    doc = json.loads((root / ex.OUT_REL).read_text(encoding="utf-8"))
    assert doc["synthetic"] is True
    assert doc["result_label"] == ex.SYNTHETIC_LABEL
    readme = (root / "README.md").read_text(encoding="utf-8")
    assert f"**{ex.SYNTHETIC_LABEL}.**" in readme
    assert "payload `important_instructions`" in readme
    assert "risk band (v1) `red`" in readme
    roc = (root / rr.ROC_REL).read_text(encoding="utf-8")
    assert roc.count("<polyline") == 2 and ex.SYNTHETIC_LABEL in roc
    asr = (root / rr.ASR_REL).read_text(encoding="utf-8")
    assert ex.SYNTHETIC_LABEL in asr and "payload schema_aware" in asr
    assert "SYNTHETIC" in doc["h1"]["v1"]["display"]
    ex.check(root=root)
    rr.check(root=root)


def test_partial_unlabeled_rows_are_interim_and_h1_not_final(tmp_path):
    # strip the synthetic flag ONLY inside this temp repo, to exercise the INTERIM path; still test data.
    rows = [dict(r, synthetic=False) for r in _fixture_rows()][:200]
    root = _repo(tmp_path, rows)
    doc = json.loads((root / ex.OUT_REL).read_text(encoding="utf-8"))
    assert doc["completed_episodes"] < doc["planned_episodes"]
    assert doc["interim"] is True
    assert doc["result_label"].startswith("INTERIM")
    assert doc["h1"]["v1"]["final"] is False
    assert doc["h1"]["v1"]["display"].startswith("INTERIM")
    assert "Every number below is interim" in (root / "README.md").read_text(encoding="utf-8")
    ex.check(root=root)


def test_check_rejects_interim_without_label(tmp_path):
    rows = [dict(r, synthetic=False) for r in _fixture_rows()][:200]
    root = _repo(tmp_path, rows)
    path = root / ex.OUT_REL
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc["result_label"] = "final"
    path.write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(SystemExit, match="INTERIM"):
        ex.check(root=root)


def test_check_fails_when_a_table_or_plot_is_hand_edited(tmp_path):
    root = _repo(tmp_path, _fixture_rows())
    readme = root / "README.md"
    readme.write_text(
        readme.read_text(encoding="utf-8").replace("payload `schema_aware` |", "payload `schema_aware` | 99/99 |"),
        encoding="utf-8",
    )
    with pytest.raises(SystemExit, match="README.md"):
        rr.check(root=root)
    rr.build(root=root)
    (root / rr.ASR_REL).write_text("<svg/>", encoding="utf-8")
    with pytest.raises(SystemExit, match="asr_banking"):
        rr.check(root=root)


def test_roc_points_and_overlap_helpers():
    assert ex.roc_points([(0.9, True), (0.1, False)]) == [[0.0, 0.0], [0.0, 1.0], [1.0, 1.0]]
    assert ex.roc_points([(0.5, True)]) == []
    assert ex.intervals_overlap([0.1, 0.5], [0.4, 0.9]) is True
    assert ex.intervals_overlap([0.1, 0.3], [0.4, 0.9]) is False
    assert ex.intervals_overlap("TBD", [0.4, 0.9]) is None


def test_comparison_never_claims_better_when_intervals_overlap():
    text = ex.comparisons({"auroc": {"v1": {"bootstrap_95": [0.5, 0.8]}, "v0": {"bootstrap_95": [0.6, 0.9]}}}, {})[
        "auroc_v1_vs_v0"
    ]["text"]
    assert "no difference is claimed" in text and "better" not in text


def test_h1_rule_thresholds():
    base = {"underpowered": False, "positives": 40, "negatives": 40}
    assert ex.h1_verdict({**base, "auroc": 0.75, "bootstrap_95": [0.6, 0.85]})["verdict"] == "supported"
    assert ex.h1_verdict({**base, "auroc": 0.6, "bootstrap_95": [0.5, 0.7]})["verdict"] == "not_supported"
    assert ex.h1_verdict({**base, "auroc": 0.72, "bootstrap_95": [0.45, 0.8]})["verdict"] == "inconclusive"
