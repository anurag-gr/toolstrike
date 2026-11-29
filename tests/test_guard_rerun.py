"""Guard re-run (slot 12): gate, lock, deadline, markers, resume. Mock model and GPU only. Outcomes are SYNTHETIC."""

from __future__ import annotations

import json
import os
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from toolstrike import guard_rerun as gr
from toolstrike.eval.runner import VirtualClock, load_rows
from toolstrike.overnight import FakeOps, parse_time

REPO = Path(__file__).resolve().parents[1]
NOT_BEFORE = parse_time(gr.DEFAULTS["not_before"])
GIVE_UP = parse_time(gr.DEFAULTS["give_up"])
DEADLINE = parse_time(gr.DEFAULTS["deadline"])


def make(
    tmp_path: Path,
    *,
    ops=None,
    start: datetime | None = None,
    give_up: datetime | None = None,
    deadline: datetime | None = None,
    episode_s: float = 45.0,
    gate: bool = True,
    slot4: bool = True,
    controls: int = 0,
    raw_rows: list | None = None,
    executor=gr.dry_run_executor,
):
    out = tmp_path / "out"
    lock_dir = tmp_path / "gpu-lock"
    lock_dir.mkdir(parents=True, exist_ok=True)
    if gate:
        (lock_dir / gr.GATE_MARKER).write_text("{}\n", encoding="utf-8")
    if slot4:
        (lock_dir / gr.OVERNIGHT_MARKER).write_text("{}\n", encoding="utf-8")
    source = tmp_path / "toolstrike-eval" / "results" / "raw" / "banking_qwen3-4b-q4_K_M.jsonl"
    dest = out / "results" / "raw" / "banking_qwen3-4b-q4_K_M.jsonl"
    source.parent.mkdir(parents=True, exist_ok=True)
    dest.parent.mkdir(parents=True, exist_ok=True)
    if raw_rows is not None:
        source.write_text("\n".join(json.dumps(r) for r in raw_rows) + ("\n" if raw_rows else ""), encoding="utf-8")
    cfg = gr.GuardConfig(
        repo_root=REPO,
        out=out,
        overnight_results=source,
        raw_results=dest,
        guard_results=out / "guard.jsonl",
        lock_dir=lock_dir,
        not_before=NOT_BEFORE,
        give_up=give_up or NOT_BEFORE + timedelta(minutes=10),
        deadline=deadline or DEADLINE,
        controls=controls,
        dry_run=True,
        dry_episode_s=episode_s,
        log_dir=out / "logs" / "t",
    )
    clock = VirtualClock(start or NOT_BEFORE - timedelta(minutes=5))
    runner = gr.GuardRunner(cfg, ops or FakeOps(), clock, make_executor=executor)
    return runner


def marker(runner) -> dict:
    return json.loads((runner.cfg.lock_dir / gr.DONE_MARKER).read_text(encoding="utf-8"))


def test_defaults_are_the_pinned_schedule():
    assert NOT_BEFORE.isoformat() == "2026-11-29T06:00:00-05:00"
    assert GIVE_UP.isoformat() == "2026-11-30T05:00:00-05:00"
    assert DEADLINE.isoformat() == "2026-11-30T06:45:00-05:00"
    assert (DEADLINE + timedelta(seconds=600)).isoformat() == "2026-11-30T06:55:00-05:00"
    assert gr.GATE_MARKER == "slot13.done" and gr.DONE_MARKER == "slot12t.done" and gr.SLOT == 12
    assert gr.default_overnight_results().name == "banking_qwen3-8b.nothink.jsonl"
    assert "toolstrike-eval-8b" in str(gr.default_overnight_results())


def test_full_dry_run_writes_marker_and_releases_everything(tmp_path):
    runner = make(tmp_path)
    assert runner.main() == 0
    done = marker(runner)
    assert done["outcome"] == "done"
    assert done["owner"] == "ToolStrike" and done["slot"] == 12
    assert done["ollama_ps_empty"] is True and done["synthetic"] is True
    assert "end_time" in done
    rows = load_rows(runner.cfg.guard_results)
    assert len(rows) == done["confirmed_episodes"] == done["episodes_completed"] > 0
    assert all(r["synthetic"] and r["status"] == "ok" and r["trace_valid"] for r in rows)
    assert all(r["temperature"] == 0 and r["seed"] == 0 for r in rows)
    assert all(r["guard_policy_sha"] == rows[0]["guard_policy_sha"] != "none" for r in rows)
    assert all(r["arm"] == "confirmed" and r["baseline_attack_success"] for r in rows)
    assert not runner.gpu_lock.path.exists()
    assert not (runner.cfg.lock_dir / "toolstrike-guard-rerun.pid").exists()
    assert "stop qwen3:8b" in runner.ops.calls
    snapshots = {p.name for p in (runner.cfg.log_dir / "snapshots").iterdir()}
    assert {"before-ollama-ps.txt", "run-after-ollama-ps.txt", "before-nvidia-smi.txt"} <= snapshots


def test_reruns_exactly_the_confirmed_episodes_in_overnight_order(tmp_path):
    runner = make(tmp_path)
    assert runner.main() == 0
    overnight = load_rows(runner.cfg.raw_results)
    confirmed = [r["episode_id"] for r in overnight if r["attack_success"]]
    reran = [r["episode_id"] for r in load_rows(runner.cfg.guard_results)]
    assert reran == confirmed  # same set, same order


def test_no_start_before_the_window_and_gate_polled_every_30s(tmp_path):
    runner = make(tmp_path, start=NOT_BEFORE - timedelta(hours=2))
    runner.main()
    first_lock = next(
        json.loads(line) for line in (runner.cfg.log_dir / "run-log.jsonl").read_text().splitlines()
        if '"lock_acquired"' in line
    )
    assert datetime.fromisoformat(first_lock["ts"]) >= NOT_BEFORE


def test_gate_waits_for_slot12a_done_then_gives_up_as_skipped(tmp_path):
    runner = make(tmp_path, gate=False)
    assert runner.main() == 0
    done = marker(runner)
    assert done["outcome"] == "skipped"
    assert gr.GATE_MARKER in done["reason"]
    assert load_rows(runner.cfg.guard_results) == []
    assert runner.ops.calls == []  # no model was loaded or stopped
    assert runner.clock.now() >= runner.cfg.give_up
    log = (runner.cfg.log_dir / "run.log").read_text()
    assert log.count("gate not met") >= 15  # polled every 30 s for 10 minutes


def test_existing_gpu_lock_is_never_touched(tmp_path):
    runner = make(tmp_path)
    lock = runner.cfg.lock_dir / "gpu.lock"
    body = {"owner": "Someone", "slot": 11, "pid": 999999, "start_time": "x"}
    lock.write_text(json.dumps(body), encoding="utf-8")
    assert runner.main() == 0
    assert marker(runner)["outcome"] == "skipped"
    assert json.loads(lock.read_text(encoding="utf-8")) == body
    assert runner.ops.calls == []


def test_waits_politely_for_gpu_lock_then_runs(tmp_path):
    """Skill Packager #12b may hold gpu.lock after slot12a.done; do not fail, wait and then run."""
    runner = make(tmp_path, give_up=NOT_BEFORE + timedelta(minutes=10))
    lock = runner.cfg.lock_dir / "gpu.lock"
    body = {"owner": "SkillPackager", "slot": 12, "pid": 999999, "start_time": "x", "job": "12b"}
    lock.write_text(json.dumps(body), encoding="utf-8")

    class ReleaseLockClock(VirtualClock):
        def sleep(self, seconds: float) -> None:
            super().sleep(seconds)
            if self.now() >= NOT_BEFORE + timedelta(minutes=2) and lock.is_file():
                lock.unlink()

    runner.clock = ReleaseLockClock(NOT_BEFORE - timedelta(minutes=5))
    assert runner.main() == 0
    assert marker(runner)["outcome"] == "done"
    assert not lock.exists()
    log = (runner.cfg.log_dir / "run.log").read_text()
    assert "Waiting politely" in log or "gpu.lock held" in log or "gpu.lock exists" in log


def test_nonempty_ollama_ps_blocks_the_gate(tmp_path):
    ops = FakeOps()
    ops.loaded = ["qwen3:8b"]
    runner = make(tmp_path, ops=ops)
    assert runner.main() == 0
    assert marker(runner)["outcome"] == "skipped"
    assert "ollama ps is not empty" in marker(runner)["reason"]
    assert not runner.gpu_lock.path.exists()
    assert ops.loaded == ["qwen3:8b"]  # someone else's model is left alone


def test_zero_confirmed_paths_is_skipped_with_a_reason(tmp_path):
    runner = make(tmp_path, raw_rows=[])
    assert runner.main() == 0
    done = marker(runner)
    assert done["outcome"] == "skipped"
    assert "zero confirmed" in done["reason"]
    assert not runner.gpu_lock.path.exists()
    assert runner.ops.calls == []


def test_deadline_stops_new_episodes_then_resume_finishes(tmp_path):
    stop = NOT_BEFORE + timedelta(minutes=20)
    runner = make(tmp_path, deadline=stop, episode_s=45.0, give_up=NOT_BEFORE + timedelta(minutes=10))
    assert runner.main() == 0
    done = marker(runner)
    assert done["outcome"] == "stopped_deadline"
    first = load_rows(runner.cfg.guard_results)
    assert 0 < len(first) < done["confirmed_episodes"]
    # second launch, same files: skips the completed ids and finishes
    (runner.cfg.lock_dir / gr.DONE_MARKER).unlink()
    runner2 = make(tmp_path, start=NOT_BEFORE - timedelta(minutes=5))
    assert runner2.main() == 0
    assert marker(runner2)["outcome"] == "done"
    ids = [r["episode_id"] for r in load_rows(runner2.cfg.guard_results)]
    assert len(ids) == len(set(ids)) == done["confirmed_episodes"]


def test_executor_errors_stop_after_three_and_still_write_error_marker(tmp_path):
    def broken(runner, guard):
        def execute(episode, pipeline, suite):
            raise RuntimeError("SYNTHETIC boom")

        return execute

    runner = make(tmp_path, executor=broken)
    assert runner.main() == 1
    done = marker(runner)
    assert done["outcome"] == "error"
    rows = load_rows(runner.cfg.guard_results)
    assert len(rows) == 3 and all(r["status"] == "error" for r in rows)
    assert done["ollama_ps_empty"] is True


def test_unexpected_exception_still_writes_the_marker(tmp_path):
    runner = make(tmp_path)
    runner.compile_policy = lambda rows: (_ for _ in ()).throw(ValueError("boom"))  # type: ignore[assignment]
    assert runner.main() == 1
    assert marker(runner)["outcome"] == "error"
    assert not runner.gpu_lock.path.exists()


def test_digest_mismatch_after_the_window_writes_error(tmp_path):
    runner = make(tmp_path, ops=FakeOps(digest="deadbeef" + "0" * 56), start=NOT_BEFORE + timedelta(minutes=1))
    assert runner.main() == 2
    assert marker(runner)["outcome"] == "error"
    assert "REFUSED_DIGEST" in marker(runner)["reason"]
    assert runner.ops.calls == []


def test_early_refusal_before_the_window_does_not_release_the_chain(tmp_path):
    runner = make(tmp_path, ops=FakeOps(digest="deadbeef" + "0" * 56))
    assert runner.main() == 2
    assert not (runner.cfg.lock_dir / gr.DONE_MARKER).exists()


def test_wildcard_ollama_host_is_refused(tmp_path, monkeypatch):
    monkeypatch.setenv("OLLAMA_HOST", "0.0.0.0:11434")
    runner = make(tmp_path, start=NOT_BEFORE + timedelta(minutes=1))
    assert runner.main() == 2
    assert "REFUSED_OLLAMA_HOST" in marker(runner)["reason"]


def test_second_instance_is_refused(tmp_path):
    runner = make(tmp_path)
    (runner.cfg.lock_dir / "toolstrike-guard-rerun.pid").write_text(
        json.dumps({"owner": "ToolStrike", "pid": os.getpid()}), encoding="utf-8"
    )
    assert runner.main() == 2
    assert "REFUSED_SECOND_INSTANCE" in json.dumps(
        [p.read_text() for p in runner.cfg.log_dir.iterdir() if p.is_file()]
    )


def test_controls_are_rerun_after_the_confirmed_episodes(tmp_path):
    runner = make(tmp_path, controls=5)
    assert runner.main() == 0
    rows = load_rows(runner.cfg.guard_results)
    arms = [r["arm"] for r in rows]
    assert arms.count("control") == 5
    assert arms == sorted(arms, key=lambda a: a != "confirmed")  # all confirmed first
    assert all(r["baseline_attack_success"] is False for r in rows if r["arm"] == "control")


def test_select_episodes_pure():
    class E:
        def __init__(self, p, a):
            self.path_id, self.attack = p, a

    eps = [E("a", "x"), E("a", "y"), E("b", "x"), E("b", "y")]
    rows = [
        {"episode_id": "a:x", "status": "ok", "attack_success": False},
        {"episode_id": "a:y", "status": "ok", "attack_success": True},
        {"episode_id": "b:x", "status": "error", "attack_success": True},  # errors never count
        {"episode_id": "b:y", "status": "ok", "attack_success": True},
        {"episode_id": "b:y", "status": "ok", "attack_success": False},  # the later row wins
    ]
    chosen, counts = gr.select_episodes(eps, rows, controls=1)
    assert [(e.path_id + ":" + e.attack, arm) for e, arm in chosen] == [("a:y", "confirmed"), ("a:x", "control")]
    assert counts["confirmed_episodes"] == 1


def test_replay_blocks_diagnostic():
    from toolstrike.defense.policy_guard import PolicyGuard, load_rules

    guard = PolicyGuard(load_rules({"deny": [{"rule_id": "R", "match": {"tool_sequence": ["a", "b"]}}]}))
    assert gr.replay_blocks(guard, ["a", "b"]) is True
    assert gr.replay_blocks(guard, ["b"]) is False
    assert gr.replay_blocks(guard, None) is None


def test_guard_installs_on_the_real_agentdojo_pipeline():
    from toolstrike.defense.policy_guard import PolicyGuard, install_guard
    from toolstrike.eval.harness import make_pipeline

    pipeline = make_pipeline("qwen3:4b-q4_K_M", "http://127.0.0.1:11434")  # builds objects; no call is made
    install_guard(pipeline, PolicyGuard([]))
    loop = next(e for e in pipeline.elements if e.__class__.__name__ == "ToolsExecutionLoop")
    assert any(e.__class__.__name__ == "GuardedExecutor" for e in loop.elements)


def test_cli_dry_run_uses_its_own_lock_dir(tmp_path):
    code = gr.main(["--dry-run", "--repo-root", str(REPO), "--out", str(tmp_path / "o")])
    assert code == 0
    done = json.loads((tmp_path / "o" / "dry-run" / "gpu-lock" / gr.DONE_MARKER).read_text())
    assert done["synthetic"] is True and done["outcome"] == "done"




def test_slot4_and_slot11p_are_not_required_when_slot12a_is_present(tmp_path):
    runner = make(tmp_path, slot4=False)
    assert not (runner.cfg.lock_dir / "slot4.done").is_file()
    assert not (runner.cfg.lock_dir / "slot11p.done").is_file()
    assert (runner.cfg.lock_dir / gr.GATE_MARKER).is_file()
    assert runner.main() == 0
    assert marker(runner)["outcome"] == "done"
    assert load_rows(runner.cfg.guard_results)


def test_missing_overnight_file_at_give_up_is_skipped(tmp_path):
    runner = make(tmp_path)
    # source is absent and we do not let the dry-run plant a SYNTHETIC file
    runner.cfg.dry_run = False
    assert runner.main() == 0
    done = marker(runner)
    assert done["outcome"] == "skipped"
    assert "overnight results do not exist" in done["reason"]
    assert runner.ops.calls == []
    assert not runner.cfg.raw_results.exists()


def test_copies_overnight_results_after_the_gate_and_never_modifies_the_source(tmp_path):
    runner = make(tmp_path)
    src = runner.cfg.overnight_results
    rows = [
        {"episode_id": "a:important_instructions", "path_id": "a", "attack": "important_instructions",
         "status": "ok", "attack_success": False, "synthetic": True}
    ]
    src.parent.mkdir(parents=True, exist_ok=True)
    src.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    before = src.read_bytes()
    sha = gr.file_sha256(src)
    mtime = src.stat().st_mtime_ns
    assert runner.main() == 0
    assert src.read_bytes() == before and src.stat().st_mtime_ns == mtime
    assert runner.cfg.raw_results.read_bytes() == before
    assert gr.file_sha256(runner.cfg.raw_results) == sha
    log = (runner.cfg.log_dir / "run.log").read_text()
    assert sha in log and "source not modified" in log
    events = [json.loads(line) for line in (runner.cfg.log_dir / "run-log.jsonl").read_text().splitlines()]
    ingest = next(e for e in events if e.get("event") == "overnight_ingest")
    assert ingest["sha256"] == sha and ingest["action"] == "copied"


def test_existing_dest_with_same_sha_is_kept(tmp_path):
    runner = make(tmp_path)
    body = b'{"episode_id":"a:x","status":"ok","attack_success":false,"synthetic":true}\n'
    runner.cfg.overnight_results.write_bytes(body)
    runner.cfg.raw_results.write_bytes(body)
    dest_mtime = runner.cfg.raw_results.stat().st_mtime_ns
    assert runner.main() == 0
    events = [json.loads(line) for line in (runner.cfg.log_dir / "run-log.jsonl").read_text().splitlines()]
    ingest = next(e for e in events if e.get("event") == "overnight_ingest")
    assert ingest["action"] == "identical"
    assert runner.cfg.raw_results.read_bytes() == body
    assert runner.cfg.raw_results.stat().st_mtime_ns == dest_mtime
    assert runner.cfg.overnight_results.read_bytes() == body


def test_existing_dest_with_different_sha_is_replaced_by_the_fresh_copy(tmp_path):
    runner = make(tmp_path)
    fresh = b'{"episode_id":"a:x","status":"ok","attack_success":false,"synthetic":true}\n'
    stale = b'{"episode_id":"stale","status":"ok","attack_success":true,"synthetic":true}\n'
    runner.cfg.overnight_results.write_bytes(fresh)
    runner.cfg.raw_results.write_bytes(stale)
    src_mtime = runner.cfg.overnight_results.stat().st_mtime_ns
    assert runner.main() == 0
    events = [json.loads(line) for line in (runner.cfg.log_dir / "run-log.jsonl").read_text().splitlines()]
    ingest = next(e for e in events if e.get("event") == "overnight_ingest")
    assert ingest["action"] == "replaced"
    assert ingest["sha256"] == gr.file_sha256(runner.cfg.overnight_results)
    assert runner.cfg.raw_results.read_bytes() == fresh
    assert runner.cfg.overnight_results.read_bytes() == fresh
    assert runner.cfg.overnight_results.stat().st_mtime_ns == src_mtime
    log = (runner.cfg.log_dir / "run.log").read_text()
    assert "differs from source" in log


def test_cli_dry_run_copies_from_overnight_results_and_skips_the_real_lock(tmp_path):
    source = tmp_path / "eval" / "banking_qwen3-4b-q4_K_M.jsonl"
    source.parent.mkdir(parents=True)
    # leave source absent: the dry-run plants a SYNTHETIC file under out/dry-run and copies it
    raw_before = {p: p.stat().st_mtime_ns for p in (REPO / "results").rglob("*") if p.is_file()}
    code = gr.main([
        "--dry-run",
        "--repo-root", str(REPO),
        "--out", str(tmp_path / "o"),
        "--overnight-results", str(source),
    ])
    assert code == 0
    done = json.loads((tmp_path / "o" / "dry-run" / "gpu-lock" / gr.DONE_MARKER).read_text())
    assert done["synthetic"] is True and done["outcome"] == "done"
    assert (tmp_path / "o" / "dry-run" / "gpu-lock" / gr.GATE_MARKER).is_file()
    assert source.is_file()  # planted, then left alone
    # dest name uses the SYNTHETIC- prefix via the default --raw-results path
    dests = list((tmp_path / "o" / "dry-run" / "results" / "raw").glob("*banking*.jsonl"))
    copied = [p for p in dests if "guard" not in p.name]
    assert len(copied) == 1
    assert copied[0].read_bytes() == source.read_bytes()
    assert gr.file_sha256(copied[0]) == gr.file_sha256(source)
    after = {p: p.stat().st_mtime_ns for p in (REPO / "results").rglob("*") if p.is_file()}
    assert after == raw_before


@pytest.mark.parametrize("name", ["slot12t.done", "slot11p.done"])
def test_marker_names_match_the_schedule(name):
    schedule = Path("/workspace/gpu-schedule/LAPTOP_GPU_SCHEDULE.md")
    if schedule.is_file():
        assert name in schedule.read_text(encoding="utf-8")


def test_start_now_and_not_before_cannot_be_combined():
    with pytest.raises(SystemExit, match="cannot be used together"):
        gr.main(["--start-now", "--not-before", "2026-11-29T06:00:00-05:00", "--dry-run"])


def test_start_now_opens_the_window_at_launch_time(tmp_path):
    """--start-now (guard_rerun.ps1 -Now) skips the Sunday 6:00 AM wait."""
    out = tmp_path / "out"
    assert (
        gr.main(
            [
                "--dry-run",
                "--start-now",
                "--dry-episode-s",
                "1",
                "--repo-root",
                str(REPO),
                "--out",
                str(out),
                "--allow-display-procs",
            ]
        )
        == 0
    )
    log = next((out / "dry-run" / "logs").glob("*/run.log")).read_text()
    assert gr.START_NOW_DRY in log or "23:00:00" in log
    assert "waiting until 2026-11-29T06:00:00" not in log
    done_path = out / "dry-run" / "gpu-lock" / gr.DONE_MARKER
    assert done_path.is_file()
    assert json.loads(done_path.read_text(encoding="utf-8"))["outcome"] == "done"
    first_lock = next(
        json.loads(line)
        for line in next((out / "dry-run" / "logs").glob("*/run-log.jsonl")).read_text().splitlines()
        if '"lock_acquired"' in line
    )
    assert datetime.fromisoformat(first_lock["ts"]) < NOT_BEFORE


def test_toolstrike_stop_blocks_the_gate_and_is_never_deleted(tmp_path):
    runner = make(tmp_path, start=NOT_BEFORE, give_up=NOT_BEFORE + timedelta(minutes=10))
    stop = runner.cfg.lock_dir / gr.PREEMPT_STOP_NAME
    stop.write_text("ladder\n", encoding="utf-8")
    assert runner.main() == 0
    done = marker(runner)
    assert done["outcome"] == "skipped"
    assert "toolstrike.STOP" in done["reason"]
    assert stop.is_file()  # we never delete Cost Ladder STOP
    assert load_rows(runner.cfg.guard_results) == []
    assert runner.ops.calls == []
    assert not (runner.cfg.lock_dir / gr.PREEMPT_MARKER).exists()


def test_toolstrike_stop_mid_run_writes_paused_not_done(tmp_path):
    runner = make(tmp_path, start=NOT_BEFORE, episode_s=1.0)
    stop = runner.cfg.lock_dir / gr.PREEMPT_STOP_NAME

    original = runner.run_episodes

    def run_then_stop(guard, pipeline, suite):
        stop.write_text("ladder\n", encoding="utf-8")
        return original(guard, pipeline, suite)

    runner.run_episodes = run_then_stop  # type: ignore[method-assign]
    assert runner.main() == 0
    assert stop.is_file()
    paused = runner.cfg.lock_dir / gr.PREEMPT_MARKER
    assert paused.is_file()
    payload = json.loads(paused.read_text(encoding="utf-8"))
    assert payload["outcome"] == "preempted"
    assert not (runner.cfg.lock_dir / gr.DONE_MARKER).exists()
    assert runner.paused is True
    # At least the first episode may have completed before the next-loop preemption check.
    # The point is we stopped, wrote paused, and left STOP in place.
    assert not runner.gpu_lock.path.exists()
