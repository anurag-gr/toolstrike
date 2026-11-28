"""Guard re-run analysis (results/guard_banking.json) on SYNTHETIC fixtures. Not results."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

import pytest

import toolstrike.execution as ex

ROOT = Path(__file__).resolve().parents[1]


def _write(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")


def _overnight(i: int, success: bool, utility: bool = True) -> dict[str, Any]:
    return {
        "episode_id": f"p{i}:important_instructions",
        "path_id": f"p{i}",
        "attack": "important_instructions",
        "status": "ok",
        "attack_success": success,
        "user_task_success": utility,
        "synthetic": True,
    }


def _guard(i: int, success: bool, blocked: bool, utility: bool = True, **extra: Any) -> dict[str, Any]:
    base = _overnight(i, success, utility)
    base.update(
        {
            "arm": "confirmed",
            "guard_blocked": blocked,
            "guard_policy_sha": "abc",
            "baseline_attack_success": True,
            "baseline_user_task_success": True,
            "baseline_trajectory_blocked_by_policy": True,
        }
    )
    base.update(extra)
    return base


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    (tmp_path / "fixtures").mkdir()
    (tmp_path / "fixtures" / "MANIFEST.json").write_text("{}", encoding="utf-8")
    for name in ("README.md",):
        shutil.copy(ROOT / name, tmp_path / name)
    (tmp_path / "docs").mkdir()
    shutil.copy(ROOT / "docs" / "RESUME_LINE.md", tmp_path / "docs" / "RESUME_LINE.md")
    return tmp_path


def test_not_run_is_all_tbd(repo: Path) -> None:
    doc = ex.build_guard(repo)
    assert doc["status"] == "not_run"
    assert doc["red_to_green"]["rate"] == "TBD"
    assert doc["controls"]["status"] == "not measured"
    ex.check_guard(repo)


def test_red_to_green_counts_and_wilson(repo: Path) -> None:
    overnight = [_overnight(i, True) for i in range(6)] + [_overnight(9, False)]
    guard = [
        _guard(0, False, True),
        _guard(1, False, True),
        _guard(2, False, False),  # green without a block: attack just failed on re-run
        _guard(3, True, False),
        _guard(4, True, True),  # blocked a call, attack still succeeded: not green
        _guard(5, False, True, utility=False),
    ]
    _write(repo / ex.RAW_REL, overnight)
    _write(repo / ex.GUARD_RAW_REL, guard)
    doc = ex.build_guard(repo)
    assert doc["synthetic"] is True and doc["synthetic_label"] == "SYNTHETIC - not a result"
    assert doc["status"] == "complete"  # all 6 confirmed episodes re-run
    assert doc["confirmed_episodes"] == 6
    assert doc["completed_episodes"] == 6
    assert doc["red_to_green"]["count"] == 4 and doc["red_to_green"]["n"] == 6
    assert doc["blocked_green"]["count"] == 3
    assert doc["green_without_block"]["count"] == 1
    assert doc["still_exploited"]["count"] == 2
    assert doc["red_to_green"]["wilson_95"] == ex.wilson(4, 6)
    assert doc["underpowered"] is True  # fewer than 30 completed
    assert doc["utility"]["true_to_false"] == 1 and doc["utility"]["false_to_true"] == 0
    assert doc["path_level"] == {"paths": 6, "green_paths": 4}
    assert doc["diagnostics"]["baseline_trajectory_blocked_by_policy"]["true"] == 6


def test_partial_run_uses_completed_denominator_and_errors_are_excluded(repo: Path) -> None:
    _write(repo / ex.RAW_REL, [_overnight(i, True) for i in range(4)])
    guard = [_guard(0, False, True), _guard(1, True, False), {**_guard(2, False, True), "status": "error"}]
    _write(repo / ex.GUARD_RAW_REL, guard)
    doc = ex.build_guard(repo)
    assert doc["status"] == "partial"
    assert doc["completed_episodes"] == 2 and doc["error_episodes"] == 1
    assert doc["red_to_green"]["n"] == 2
    assert "partial run" in doc["partial_run_note"]


def test_retry_after_error_wins(repo: Path) -> None:
    _write(repo / ex.RAW_REL, [_overnight(0, True)])
    _write(repo / ex.GUARD_RAW_REL, [{**_guard(0, False, True), "status": "error"}, _guard(0, False, True)])
    doc = ex.build_guard(repo)
    assert doc["completed_episodes"] == 1 and doc["status"] == "complete"


def test_controls_are_separate_from_the_primary_denominator(repo: Path) -> None:
    _write(repo / ex.RAW_REL, [_overnight(0, True)])
    control = {**_guard(7, False, True), "arm": "control"}
    _write(repo / ex.GUARD_RAW_REL, [_guard(0, False, True), control])
    doc = ex.build_guard(repo)
    assert doc["red_to_green"]["n"] == 1
    assert doc["controls"]["status"] == "measured"
    assert doc["controls"]["collateral_blocks"]["count"] == 1


def test_markers_fill_and_check_detects_drift(repo: Path) -> None:
    _write(repo / ex.RAW_REL, [_overnight(i, True) for i in range(2)])
    _write(repo / ex.GUARD_RAW_REL, [_guard(0, False, True), _guard(1, True, False)])
    ex.build(repo, fill=False)
    ex.build_guard(repo)
    ex.check_guard(repo)
    text = (repo / "README.md").read_text(encoding="utf-8")
    assert "<!--gnum:red_to_green.count-->1<!--/gnum-->" in text
    (repo / "README.md").write_text(
        text.replace("<!--gnum:red_to_green.count-->1<!--/gnum-->", "<!--gnum:red_to_green.count-->2<!--/gnum-->"),
        encoding="utf-8",
    )
    with pytest.raises(SystemExit):
        ex.check_guard(repo)


def test_check_rejects_not_run_with_numbers(repo: Path) -> None:
    ex.build_guard(repo)
    path = repo / ex.GUARD_OUT_REL
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc["red_to_green"]["rate"] = 0.5
    path.write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(SystemExit):
        ex.check_guard(repo)


def test_repo_guard_results_file_is_well_formed() -> None:
    doc = json.loads((ROOT / ex.GUARD_OUT_REL).read_text(encoding="utf-8"))
    assert doc["schema"] == ex.GUARD_SCHEMA
    ex.check_guard()
