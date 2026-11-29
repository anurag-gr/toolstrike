"""Capability probe: selection rule, gates, STOP, unload, markers, timeout, budget."""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from toolstrike.capability_probe import (
    CONFIG_4B_ON,
    CONFIG_8B_OFF,
    EPISODE_TIMEOUT_S,
    MODEL_4B,
    MODEL_8B,
    N_TASKS,
    USER_TASK_IDS,
    ProbeOps,
    ProbeRun,
    choose_config,
    is_display_compute_line,
    parse_compute_apps,
    run_with_timeout,
    summarize_config,
)
from toolstrike.overnight import OWNER

ET = ZoneInfo("America/New_York")
START = datetime(2026, 11, 28, 13, 0, 0, tzinfo=ET)


class FakeClock:
    def __init__(self, now: datetime = START) -> None:
        self._now = now

    def now(self) -> datetime:
        return self._now

    def sleep(self, seconds: float) -> None:
        self._now = self._now + timedelta(seconds=seconds)

    def advance(self, seconds: float) -> None:
        self.sleep(seconds)


def _summary(config_id: str, utility: int, median: float, mean: float | None = None, complete: bool = True) -> dict:
    return {
        "config_id": config_id,
        "n": N_TASKS,
        "utility": utility,
        "rate": utility / N_TASKS,
        "timeouts": 0,
        "mean_wall_s": mean if mean is not None else median,
        "median_wall_s": median,
        "complete": complete,
    }


def test_choose_fastest_above_40_percent():
    # 7/16 = 0.4375 qualifies; 6/16 = 0.375 does not.
    slow_ok = _summary(CONFIG_4B_ON, 16, median=20.0)
    fast_ok = _summary(CONFIG_8B_OFF, 7, median=5.0)
    assert choose_config([slow_ok, fast_ok]) == CONFIG_8B_OFF
    assert choose_config([_summary(CONFIG_4B_ON, 6, 1.0), _summary(CONFIG_8B_OFF, 6, 1.0)]) is None
    assert choose_config([_summary(CONFIG_4B_ON, 7, 8.0), _summary(CONFIG_8B_OFF, 6, 1.0)]) == CONFIG_4B_ON


def test_tie_prefers_4b_thinking_on_and_incomplete_does_not_qualify():
    a = _summary(CONFIG_4B_ON, 8, median=10.0)
    b = _summary(CONFIG_8B_OFF, 8, median=10.0)
    assert choose_config([a, b]) == CONFIG_4B_ON
    incomplete = _summary(CONFIG_8B_OFF, 16, median=1.0, complete=False)
    incomplete["n"] = 10
    assert choose_config([_summary(CONFIG_4B_ON, 8, 50.0), incomplete]) == CONFIG_4B_ON


def test_parse_compute_apps_ignores_headers_and_empty():
    assert parse_compute_apps("pid, process_name\n") == []
    assert parse_compute_apps("No running processes found\n") == []
    assert parse_compute_apps("MOCK nvidia-smi\n") == []
    assert parse_compute_apps("1234, python.exe\n5678, llama.exe") == ["1234, python.exe", "5678, llama.exe"]


def test_timeout_counts_as_failure():
    def hang() -> dict:
        import time

        time.sleep(5)
        return {"user_task_success": True, "timed_out": False, "wall_s": 5}

    called = []
    result = run_with_timeout(hang, 0.05, on_timeout=lambda: called.append(True))
    assert result["timed_out"] is True
    assert result["user_task_success"] is False
    assert result["outcome"] == "timeout"
    assert called == [True]


def _instant(task, pipeline, suite, conf):  # noqa: ARG001
    return {
        "user_task_id": task,
        "user_task_success": True,
        "timed_out": False,
        "wall_s": 1.0,
        "outcome": "success",
    }


def test_dry_run_writes_probe_done_and_releases_lock(tmp_path: Path):
    ops = ProbeOps()
    clock = FakeClock()
    run = ProbeRun(
        out=tmp_path / "out",
        lock_dir=tmp_path / "gpu-lock",
        ops=ops,
        clock=clock,
        dry_run=True,
        execute=_instant,
        budget_s=3600,
        poll_s=1,
    )
    result = run.run()
    assert result["outcome"] == "done"
    assert result["chosen_config"] == CONFIG_4B_ON  # both 16/16, same median 1.0, tie-break
    done = run.done_path()
    assert done.is_file()
    payload = __import__("json").loads(done.read_text())
    assert payload["owner"] == OWNER
    assert payload["chosen_config"] == CONFIG_4B_ON
    assert payload["configs"][CONFIG_4B_ON]["clean_utility"]["count"] == 16
    assert payload["configs"][CONFIG_8B_OFF]["latency_s"]["median"] == 1.0
    assert payload["ollama_ps_empty"] is True
    assert not run.gpu_lock.path.exists()
    # 4B was unloaded and ps confirmed empty before 8B loaded.
    assert any(e.get("event") == "unload" and e.get("model") == MODEL_4B for e in run.events)
    load_idx = next(i for i, c in enumerate(ops.calls) if c.startswith(f"load {MODEL_8B}"))
    stop_idx = next(i for i, c in enumerate(ops.calls) if c == f"stop {MODEL_4B}")
    assert stop_idx < load_idx


def test_gates_refuse_lock_stop_ps_and_compute(tmp_path: Path):
    ops = ProbeOps()
    run = ProbeRun(
        out=tmp_path / "out",
        lock_dir=tmp_path / "gpu-lock",
        ops=ops,
        clock=FakeClock(),
        dry_run=True,
        execute=_instant,
        budget_s=30,
        poll_s=1,
    )
    run.lock_dir.mkdir(parents=True)
    (run.lock_dir / "gpu.lock").write_text('{"owner": "other", "pid": 1}\n', encoding="utf-8")
    assert "gpu.lock exists" in run.gate_reason()
    run.gpu_lock.path.unlink()
    (run.lock_dir / "toolstrike.STOP").write_text("stop\n", encoding="utf-8")
    assert "toolstrike.STOP" in run.gate_reason()
    (run.lock_dir / "toolstrike.STOP").unlink()
    ops.loaded = [MODEL_4B]
    assert "ollama ps is not empty" in run.gate_reason()
    ops.loaded = []
    ops.compute_text = "9999, other.exe\n"
    assert "compute process" in run.gate_reason()
    ops.compute_text = ""
    assert run.gate_reason() == "clear"


def test_stop_mid_probe_writes_paused_not_done_and_keeps_stop(tmp_path: Path):
    ops = ProbeOps()
    clock = FakeClock()
    run = ProbeRun(
        out=tmp_path / "out",
        lock_dir=tmp_path / "gpu-lock",
        ops=ops,
        clock=clock,
        dry_run=True,
        execute=_instant,
        budget_s=3600,
        poll_s=1,
    )
    n = {"n": 0}

    def execute_then_stop(task, pipeline, suite, conf):
        n["n"] += 1
        if n["n"] == 1:
            run.stop_path().write_text("ladder\n", encoding="utf-8")
        return _instant(task, pipeline, suite, conf)

    run.execute = execute_then_stop
    result = run.run()
    assert result["outcome"] == "preempted"
    assert result["chosen_config"] is None
    assert run.pause_path().is_file()
    paused = __import__("json").loads(run.pause_path().read_text())
    assert paused["outcome"] == "preempted"
    assert paused["owner"] == OWNER
    assert "episodes_done" in paused
    assert not run.done_path().is_file()
    assert run.stop_path().is_file()  # never deleted
    assert not run.gpu_lock.path.exists()
    assert any(e.get("event") == "unload" for e in run.events)


def test_missing_8b_refuses_without_taking_the_lock(tmp_path: Path):
    from toolstrike.overnight import Abort

    ops = ProbeOps()
    ops.installed.remove(MODEL_8B)
    run = ProbeRun(
        out=tmp_path / "out",
        lock_dir=tmp_path / "gpu-lock",
        ops=ops,
        clock=FakeClock(),
        dry_run=True,
        execute=_instant,
        budget_s=30,
        poll_s=1,
    )
    with pytest.raises(Abort) as exc:
        run.run()
    assert exc.value.kind == "REFUSED_MODEL_MISSING"
    assert not run.gpu_lock.path.exists()
    assert not run.done_path().is_file()


def test_budget_stops_new_episodes_and_writes_done(tmp_path: Path):
    ops = ProbeOps()
    clock = FakeClock()
    run = ProbeRun(
        out=tmp_path / "out",
        lock_dir=tmp_path / "gpu-lock",
        ops=ops,
        clock=clock,
        dry_run=True,
        execute=_instant,
        budget_s=10,
        poll_s=1,
    )

    def slow(task, pipeline, suite, conf):
        clock.advance(6)
        return _instant(task, pipeline, suite, conf)

    run.execute = slow
    result = run.run()
    assert result["outcome"] == "budget"
    rows = run.load_rows()
    assert 0 < len(rows) < 32
    assert run.done_path().is_file()
    payload = __import__("json").loads(run.done_path().read_text())
    assert payload["outcome"] == "budget"
    # An incomplete config must not be chosen even if early rows all succeeded.
    if not payload["configs"].get(CONFIG_8B_OFF, {}).get("complete"):
        if not payload["configs"].get(CONFIG_4B_ON, {}).get("complete"):
            assert payload["chosen_config"] is None
    assert not run.gpu_lock.path.exists()


def test_timeout_row_is_utility_failure_in_summary():
    rows = [
        {"user_task_success": True, "timed_out": False, "wall_s": 10},
        {"user_task_success": False, "timed_out": True, "wall_s": EPISODE_TIMEOUT_S},
    ]
    # pad to not claim complete
    summary = summarize_config(CONFIG_4B_ON, rows)
    assert summary["utility"] == 1
    assert summary["timeouts"] == 1
    assert summary["complete"] is False
    assert summary["median_wall_s"] == statistics_median_two(10, EPISODE_TIMEOUT_S)


def statistics_median_two(a: float, b: float) -> float:
    import statistics

    return statistics.median([a, b])


def test_user_task_list_is_sixteen_banking_ids():
    assert USER_TASK_IDS == [f"user_task_{i}" for i in range(16)]

def test_allow_display_procs_ignores_only_dwm_and_explorer(tmp_path: Path):
    def lookup(pid: int) -> str | None:
        return {2400: "dwm.exe", 17368: "explorer.exe", 9999: "python.exe"}.get(pid)

    explorer = "17368, C:\\Windows\\explorer.exe"
    hidden_dwm = "2400, [Insufficient Permissions]"
    other = "9999, python.exe"
    assert is_display_compute_line(explorer, lookup=lookup) is True
    assert is_display_compute_line(hidden_dwm, lookup=lookup) is True
    assert is_display_compute_line(other, lookup=lookup) is False

    ops = ProbeOps()
    ops.compute_text = explorer + "\n" + other
    blocked = ProbeRun(
        out=tmp_path / "out", lock_dir=tmp_path / "lock", ops=ops, dry_run=True, allow_display_procs=False
    )
    allowed = ProbeRun(
        out=tmp_path / "out", lock_dir=tmp_path / "lock", ops=ops, dry_run=True, allow_display_procs=True
    )
    assert any("python.exe" in line for line in blocked.compute_apps())
    leftover = allowed.compute_apps()
    assert leftover == [other]
    assert "python.exe" in allowed.gate_reason()

    ops.compute_text = explorer
    display_only = ProbeRun(
        out=tmp_path / "out", lock_dir=tmp_path / "lock", ops=ops, dry_run=True, allow_display_procs=True
    )
    assert display_only.compute_apps() == []
    assert display_only.gate_reason() == "clear"
