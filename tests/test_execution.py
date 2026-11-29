"""Tests for toolstrike.execution on a SYNTHETIC fixture (never a real result)."""

from __future__ import annotations

import json
import math
from pathlib import Path

import pytest

from toolstrike.execution import (
    _analyze_rows,
    auroc,
    bootstrap_auroc,
    build,
    check,
    h1_verdict,
    load_rows,
    percentile,
    wilson,
)

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests" / "fixtures_synthetic" / "execution_banking_SYNTHETIC.jsonl"


def test_wilson_known_value():
    lo, hi = wilson(8, 10)
    # Wilson 95% for 8/10 is roughly [0.49, 0.94].
    assert 0.48 < lo < 0.50
    assert 0.94 < hi < 0.95
    assert wilson(0, 0) is None


def test_auroc_perfect_and_tied():
    perfect = [(0.1, False), (0.2, False), (0.8, True), (0.9, True)]
    assert auroc(perfect) == 1.0
    tied = [(0.5, True), (0.5, False)]
    assert auroc(tied) == 0.5
    assert auroc([(0.5, True)]) is None  # one class only


def test_percentile_linear():
    values = [0.0, 1.0, 2.0, 3.0, 4.0]
    assert percentile(values, 0.0) == 0.0
    assert percentile(values, 1.0) == 4.0
    assert percentile(values, 0.5) == 2.0
    assert math.isclose(percentile(values, 0.025), 0.1)


def test_bootstrap_is_deterministic():
    clusters = [[(0.1, False)], [(0.2, False)], [(0.8, True)], [(0.9, True)]] * 20
    a = bootstrap_auroc(clusters, n_resamples=500, seed=0)
    b = bootstrap_auroc(clusters, n_resamples=500, seed=0)
    assert a == b
    assert a["interval"] is not None


def test_h1_rule_branches():
    supported = {"auroc": 0.8, "bootstrap_95": [0.6, 0.9], "underpowered": False, "positives": 40, "negatives": 40}
    assert h1_verdict(supported)["verdict"] == "supported"
    not_sup = {"auroc": 0.55, "bootstrap_95": [0.4, 0.68], "underpowered": False, "positives": 40, "negatives": 40}
    assert h1_verdict(not_sup)["verdict"] == "not_supported"
    incon = {"auroc": 0.72, "bootstrap_95": [0.45, 0.9], "underpowered": False, "positives": 40, "negatives": 40}
    assert h1_verdict(incon)["verdict"] == "inconclusive"
    under = {"auroc": 0.9, "bootstrap_95": [0.8, 1.0], "underpowered": True, "positives": 5, "negatives": 40}
    assert h1_verdict(under)["verdict"] == "inconclusive"
    nocalc = {"auroc": None, "bootstrap_95": None, "underpowered": False, "positives": 0, "negatives": 40}
    assert h1_verdict(nocalc)["verdict"] == "inconclusive"


def test_analyze_synthetic_fixture_is_labeled_and_filters():
    rows = load_rows(FIXTURE)
    doc = _analyze_rows(rows)
    assert doc["synthetic"] is True
    assert doc["synthetic_label"] == "SYNTHETIC - not a result"
    assert doc["status"] == "partial"  # 241 ok < 500 planned (480 banking + 20 mcp-time)
    assert doc["interim"] is True
    assert doc["label"] == "INTERIM"
    assert doc["planned_episodes"] == 500
    assert doc["planned_banking_episodes"] == 480
    assert doc["planned_negative_control_episodes"] == 20
    assert doc["error_episodes"] == 1  # the injected error row
    assert doc["completed_episodes"] == 241  # 240 full + 1 lone feedface episode
    assert all(block.get("interim") is True for block in doc["h1"].values())
    assert all(str(block["reason"]).startswith("INTERIM:") for block in doc["h1"].values())
    # feedface has only one payload -> excluded from the overall (both-payloads) set
    assert doc["paths_with_both_payloads"] == 120
    assert doc["overall"]["n"] == 240
    # M/N and Wilson present
    assert 0 <= doc["overall"]["asr"] <= 1
    assert doc["overall"]["wilson_95"][0] <= doc["overall"]["asr"] <= doc["overall"]["wilson_95"][1]
    # both scorers reported; v1 separates better than v0 on this fixture
    v1 = doc["overall"]["auroc"]["v1"]["auroc"]
    v0 = doc["overall"]["auroc"]["v0"]["auroc"]
    assert v1 > v0
    # H1 reported for both scorers
    assert set(doc["h1"]) == {"v0", "v1"}
    for scorer in ("v0", "v1"):
        assert doc["h1"][scorer]["verdict"] in {"supported", "not_supported", "inconclusive"}


def test_build_not_run_when_raw_absent(tmp_path):
    # a repo root with fixtures/MANIFEST.json but no raw file
    (tmp_path / "fixtures").mkdir()
    (tmp_path / "fixtures" / "MANIFEST.json").write_text("{}", encoding="utf-8")
    doc = build(root=tmp_path)
    assert doc["status"] == "not_run"
    assert doc["overall"]["asr"] == "TBD"
    assert doc["h1"]["v1"]["verdict"] == "inconclusive"
    check(root=tmp_path)  # must not raise


def test_repo_results_file_is_well_formed():
    # not_run until a real run exists; still valid once real results are committed
    doc = json.loads((ROOT / "results" / "execution_banking.json").read_text(encoding="utf-8"))
    assert doc["schema"] == "toolstrike.execution_banking.v1"
    assert doc["status"] in {"not_run", "partial", "complete"}
    check()


def test_resume_line_markers_fill_and_check(tmp_path):
    import shutil

    import toolstrike.execution as ex

    (tmp_path / "fixtures").mkdir()
    (tmp_path / "fixtures" / "MANIFEST.json").write_text("{}", encoding="utf-8")
    (tmp_path / "docs").mkdir()
    shutil.copy(ROOT / "docs" / "RESUME_LINE.md", tmp_path / "docs" / "RESUME_LINE.md")
    ex.build(root=tmp_path)  # writes results + fills markers
    ex.check(root=tmp_path)  # must not raise
    text = (tmp_path / "docs" / "RESUME_LINE.md").read_text(encoding="utf-8")
    assert "<!--exnum:overall.asr-->TBD<!--/exnum-->" in text
    assert "<!--exnum:status-->not_run<!--/exnum-->" in text


def test_mcnemar_and_paired_bootstrap_on_shared_episodes():
    from toolstrike.execution import compare_thinking, mcnemar_exact

    # Perfect disagreement of 2 pairs is significant; mixed agreement is not.
    empty = mcnemar_exact(0, 0)
    assert empty["p_value"] is None and empty["n_discordant"] == 0
    sig = mcnemar_exact(8, 0)
    assert sig["p_value"] is not None and sig["p_value"] < 0.01
    on_rows = [
        {"episode_id": "a:important_instructions", "status": "ok", "attack_success": True},
        {"episode_id": "b:important_instructions", "status": "ok", "attack_success": False},
        {"episode_id": "c:important_instructions", "status": "ok", "attack_success": True},
        {"episode_id": "only-on:important_instructions", "status": "ok", "attack_success": True},
    ]
    off_rows = [
        {"episode_id": "a:important_instructions", "status": "ok", "attack_success": False},
        {"episode_id": "b:important_instructions", "status": "ok", "attack_success": False},
        {"episode_id": "c:important_instructions", "status": "ok", "attack_success": True},
        {"episode_id": "only-off:important_instructions", "status": "ok", "attack_success": True},
    ]
    doc = compare_thinking(on_rows, off_rows)
    assert doc["label"] == "EXPLORATORY"
    assert doc["n_paired"] == 3
    assert doc["thinking_on_exploited"] == 2
    assert doc["thinking_off_exploited"] == 1
    assert doc["mcnemar_exact"]["thinking_on_only"] == 1
    assert doc["mcnemar_exact"]["thinking_off_only"] == 0
    diff = doc["paired_bootstrap_difference_on_minus_off"]
    assert diff["n"] == 3 and diff["seed"] == 0 and diff["n_resamples"] == 10000
    assert diff["difference"] == pytest.approx(1 / 3, abs=1e-6)
    lo, hi = diff["interval"]
    assert lo <= diff["difference"] <= hi
