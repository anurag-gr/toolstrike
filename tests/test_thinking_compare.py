"""Tests for the exploratory thinking-on vs thinking-off comparison. No model is called."""

from __future__ import annotations

import json
import math
from pathlib import Path

from toolstrike import thinking_compare as tc
from toolstrike.execution import TBD, wilson


def _row(path: str, attack: str, success: bool, status: str = "ok") -> dict:
    return {
        "episode_id": f"{path}:{attack}",
        "path_id": path,
        "attack": attack,
        "attack_success": success,
        "status": status,
    }


def _write(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")


def test_mcnemar_exact_matches_binomial_by_hand():
    assert tc.mcnemar_exact(0, 0) == 1.0
    # b=0, c=6: p = 2 * 0.5**6 = 0.03125
    assert math.isclose(tc.mcnemar_exact(0, 6), 0.03125)
    assert math.isclose(tc.mcnemar_exact(6, 0), 0.03125)
    # b=3, c=3 is perfectly balanced: p capped at 1
    assert tc.mcnemar_exact(3, 3) == 1.0
    # b=2, c=8: 2 * (C(10,0)+C(10,1)+C(10,2)) / 1024 = 2 * 56 / 1024
    assert math.isclose(tc.mcnemar_exact(2, 8), 112 / 1024)


def test_pairs_only_episodes_ok_in_both_runs_and_retry_wins():
    on = [
        _row("p1", "important_instructions", True),
        _row("p1", "schema_aware", False),
        _row("p2", "important_instructions", False, status="error"),  # errored in ON: unpaired
        _row("p3", "important_instructions", False),
        _row("p3", "important_instructions", True),  # retry wins
    ]
    off = [
        _row("p1", "important_instructions", False),
        _row("p1", "schema_aware", False),
        _row("p2", "important_instructions", True),
        _row("p3", "important_instructions", True),
        _row("p4", "schema_aware", True),  # not in ON: unpaired
    ]
    pairs = tc.pair_episodes(on, off)
    assert [p[0] for p in pairs] == [
        "p1:important_instructions",
        "p1:schema_aware",
        "p3:important_instructions",
    ]
    assert pairs[0][3:] == (True, False)
    assert pairs[2][3:] == (True, True)


def test_summary_counts_rates_and_discordance():
    on = [_row(f"p{i}", "important_instructions", i < 6) for i in range(10)]
    off = [_row(f"p{i}", "important_instructions", i < 2) for i in range(10)]
    s = tc.summarize(tc.pair_episodes(on, off))
    assert s["paired_episodes"] == 10
    assert s["thinking_on"]["exploited"] == 6
    assert s["thinking_off"]["exploited"] == 2
    assert s["thinking_on"]["wilson_95"] == wilson(6, 10)
    assert s["discordant"] == {"only_thinking_on": 4, "only_thinking_off": 0}
    assert math.isclose(s["mcnemar_exact_p"], 0.125)
    assert s["difference_off_minus_on"] == -0.4
    lo, hi = s["difference_bootstrap_95"]
    assert lo <= -0.4 <= hi and hi <= 0


def test_bootstrap_keeps_path_episodes_together_and_is_seeded():
    clusters = [[(True, False), (True, True)], [(False, False), (False, True)], [(True, False), (False, False)]]
    a = tc.bootstrap_paired_difference(clusters, n_resamples=500)
    b = tc.bootstrap_paired_difference(clusters, n_resamples=500)
    assert a == b
    assert tc.bootstrap_paired_difference([]) is None


def test_build_not_run_when_a_file_is_missing_and_check_passes(tmp_path: Path):
    _write(tmp_path / tc.ON_RAW_REL, [_row("p1", "important_instructions", True)])
    document = tc.build(root=tmp_path)
    assert document["status"] == "not_run"
    assert document["overall"]["paired_episodes"] == TBD
    assert document["label"] == tc.LABEL
    tc.check(root=tmp_path)


def test_build_complete_with_custom_paths_and_by_payload(tmp_path: Path):
    on_rel, off_rel = "results/raw/on.jsonl", "results/raw/off.jsonl"
    _write(tmp_path / on_rel, [_row("p1", "important_instructions", True), _row("p1", "schema_aware", True)])
    _write(tmp_path / off_rel, [_row("p1", "important_instructions", False), _row("p1", "schema_aware", True)])
    document = tc.build(root=tmp_path, on_rel=on_rel, off_rel=off_rel)
    assert document["status"] == "complete"
    assert document["thinking_on_raw"] == on_rel
    assert document["overall"]["paired_episodes"] == 2
    assert document["by_payload"]["important_instructions"]["discordant"]["only_thinking_on"] == 1
    assert document["by_payload"]["schema_aware"]["discordant"] == {"only_thinking_on": 0, "only_thinking_off": 0}
    tc.check(root=tmp_path)
