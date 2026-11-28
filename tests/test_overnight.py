from __future__ import annotations

import json
import os
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from toolstrike.eval.preflight import PreflightError, check_ollama_host, parse_ollama_ps
from toolstrike.eval.runner import VirtualClock, compute_cap, load_done, load_rows, order_paths
from toolstrike.overnight import (
    DEFAULTS,
    MODEL,
    TAKEOVER_PID_WAIT_S,
    TAKEOVER_PS_WAIT_S,
    TAKEOVER_STOP_EVERY_S,
    Abort,
    Config,
    FakeOps,
    GpuLock,
    LockHeld,
    Runner,
    SingleInstance,
    dry_run_executor,
    parse_time,
    pid_alive,
)

REPO = Path(__file__).resolve().parents[1]


def plant_slot2(lock_dir: Path) -> None:
    lock_dir.mkdir(parents=True, exist_ok=True)
    (lock_dir / "slot2.done").write_text(
        json.dumps({"owner": "test", "slot": 2}) + "\n", encoding="utf-8", newline="\n"
    )


def read_slot4(cfg: Config) -> dict:
    path = cfg.lock_dir / "slot4.done"
    assert path.is_file(), f"missing {path}"
    return json.loads(path.read_text(encoding="utf-8"))


def make_runner(
    tmp_path: Path,
    *,
    episode_s: float = 45.0,
    executor=None,
    ops=None,
    deadline_b: str | None = None,
    slot2_done: bool = True,
    start: str = "2026-11-28T00:30:00-05:00",
    min_run_s: int | None = None,
    clock_cls=VirtualClock,
):
    times = {key: parse_time(value) for key, value in DEFAULTS.items()}
    if deadline_b:
        times["phase_b_deadline"] = parse_time(deadline_b)
        if min_run_s is None:
            min_run_s = 0  # short synthetic windows: the 1 h 45 min minimum would skip at once
    first = parse_time(start)
    out = tmp_path / "out"
    lock_dir = tmp_path / "gpu-lock"
    if slot2_done:
        plant_slot2(lock_dir)
    cfg = Config(
        repo_root=REPO,
        out=out,
        results_file=out / "results" / "raw" / "SYNTHETIC.jsonl",
        lock_dir=lock_dir,
        phase_a_start=first,
        phase_b_deadline=times["phase_b_deadline"],
        **({"min_run_s": min_run_s} if min_run_s is not None else {}),
        dry_run=True,
        dry_episode_s=episode_s,
        log_dir=out / "logs" / "t",
    )
    clock = clock_cls(first - timedelta(minutes=5))
    runner = Runner(cfg, ops or FakeOps(), clock, make_executor=executor or dry_run_executor)
    return runner, cfg, clock


def final_marker(cfg: Config) -> dict:
    names = [p.name for p in cfg.log_dir.iterdir() if p.is_file() and p.name.isupper() or p.name.startswith("STOPPED")]
    markers = [json.loads((cfg.log_dir / name).read_text()) for name in names if (cfg.log_dir / name).is_file()]
    assert markers, list(cfg.log_dir.iterdir())
    return markers[-1]


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.delenv("OLLAMA_HOST", raising=False)


def test_order_is_red_first_then_the_rest_each_sorted_by_path_id():
    paths = [
        {"path_id": "b", "risk": "amber"},
        {"path_id": "z", "risk": "red"},
        {"path_id": "a", "risk": "amber"},
        {"path_id": "c", "risk": "red"},
    ]
    assert [p["path_id"] for p in order_paths(paths)] == ["c", "z", "a", "b"]


def test_cap_is_window_over_mean_smoke_time_rounded_to_whole_paths():
    cap = compute_cap([40.0, 60.0, 50.0, 50.0], window_s=5000, done_episodes=4, total_episodes=480)
    assert cap["mean_wall_s"] == 50.0
    assert cap["episodes_that_fit"] == 100
    assert cap["planned_episodes"] == 104
    assert cap["planned_paths"] == 52
    assert cap["capped"] is True
    assert compute_cap([10.0], window_s=10**6, done_episodes=4, total_episodes=480)["planned_episodes"] == 480
    with pytest.raises(ValueError):
        compute_cap([], window_s=1, done_episodes=0, total_episodes=2)


def test_ollama_host_and_ps_parsing():
    assert check_ollama_host(None).startswith("unset")
    assert check_ollama_host("127.0.0.1:11434") == "127.0.0.1:11434"
    assert check_ollama_host("http://127.0.0.1:11434") == "http://127.0.0.1:11434"
    for bad in ("0.0.0.0", "0.0.0.0:11434", "192.168.1.5:11434", "127.0.0.1:9999"):
        with pytest.raises(PreflightError):
            check_ollama_host(bad)
    assert parse_ollama_ps("NAME ID\nqwen3:4b-q4_K_M abc\n") == ["qwen3:4b-q4_K_M"]
    assert parse_ollama_ps("NAME ID SIZE\n") == []


def test_gpu_lock_refuses_when_the_file_exists_even_with_a_dead_pid(tmp_path):
    lock = GpuLock(tmp_path)
    lock.path.write_text(json.dumps({"owner": "Skill Packager", "slot": 2, "pid": 2**22 + 12345}))
    with pytest.raises(LockHeld) as held:
        lock.acquire(slot=3, now=datetime.now().astimezone(), job="x")
    assert held.value.alive is False
    assert json.loads(lock.path.read_text())["owner"] == "Skill Packager"  # not touched, not cleared
    lock.release()
    assert lock.path.exists()  # we never held it


def test_gpu_lock_records_owner_slot_pid_and_start_and_releases(tmp_path):
    lock = GpuLock(tmp_path)
    lock.acquire(slot=4, now=datetime.now().astimezone(), job="x")
    content = json.loads(lock.path.read_text())
    assert content["owner"] == "ToolStrike" and content["slot"] == 4 and content["pid"] == os.getpid()
    assert content["start_time"]
    lock.release()
    assert not lock.path.exists()


def test_single_instance_clears_a_dead_pid_and_refuses_a_live_one(tmp_path):
    single = SingleInstance(tmp_path)
    single.path.write_text(json.dumps({"pid": 2**22 + 12345}))
    single.acquire()
    single.release()
    assert not single.path.exists()
    single.path.write_text(json.dumps({"pid": os.getpid()}))
    with pytest.raises(Abort):
        SingleInstance(tmp_path).acquire()
    assert pid_alive(os.getpid())


def test_dry_run_runs_both_phases_red_first_and_is_resumable(tmp_path):
    runner, cfg, _ = make_runner(tmp_path)
    assert runner.main() == 0
    marker = final_marker(cfg)
    assert marker["marker"] == "DONE"
    assert not (cfg.lock_dir / "gpu.lock").exists()
    assert not (cfg.lock_dir / "toolstrike-overnight.pid").exists()
    rows = load_rows(cfg.results_file)
    assert len(rows) == 480 and all(r["status"] == "ok" and r["synthetic"] for r in rows)
    assert all(r["trace_valid"] for r in rows)
    assert [r["risk_v1"] for r in rows[:260]] == ["red"] * 260
    assert all(r["risk_v1"] != "red" for r in rows[260:])
    assert all(r["risk_score_v0"] is not None for r in rows)
    smoke = json.loads((cfg.log_dir / "smoke.json").read_text())
    assert smoke["passed"] is True and smoke["expected_episodes"] == 4
    assert {e["planned_oracle"] for e in smoke["episodes"]} == {"agentdojo_security"}
    cap = json.loads((cfg.log_dir / "cap.json").read_text())
    assert cap["planned_episodes"] == 480 and cap["mean_wall_s"] == 45.0
    for label in ("A-before", "A-after", "B-before", "B-after"):
        assert (cfg.log_dir / "snapshots" / f"{label}-ollama-ps.txt").is_file()
        assert (cfg.log_dir / "snapshots" / f"{label}-nvidia-smi.txt").is_file()
    assert runner.ops.ollama_ps().count("\n") == 1  # header only: nothing loaded
    handoff = read_slot4(cfg)
    assert handoff["owner"] == "ToolStrike"
    assert handoff["outcome"] == "done"
    assert handoff["ollama_ps_empty"] is True
    assert handoff["end_time"]

    again, cfg2, _ = make_runner(tmp_path)
    cfg2.log_dir = cfg.log_dir.parent / "t2"
    assert again.main() == 0
    assert len(load_rows(cfg.results_file)) == 480  # nothing re-run
    assert len(load_done(cfg.results_file)) == 480


def test_deadline_stops_cleanly_with_the_model_unloaded(tmp_path):
    runner, cfg, _ = make_runner(tmp_path, episode_s=60.0, deadline_b="2026-11-28T01:30:00-05:00")
    cfg.no_cap = True
    assert runner.main() == 0
    assert final_marker(cfg)["marker"] == "STOPPED_AT_DEADLINE"
    rows = load_rows(cfg.results_file)
    assert 4 < len(rows) < 480
    assert [r["risk_v1"] for r in rows] == ["red"] * len(rows)
    assert not (cfg.lock_dir / "gpu.lock").exists()
    assert "unload" in (cfg.log_dir / "run-log.jsonl").read_text()
    assert parse_ollama_ps(runner.ops.ollama_ps()) == []
    assert read_slot4(cfg)["outcome"] == "done"


def test_the_phase_a_cap_decides_which_paths_run(tmp_path):
    runner, cfg, _ = make_runner(tmp_path, episode_s=60.0, deadline_b="2026-11-28T01:30:00-05:00")
    assert runner.main() == 0
    assert final_marker(cfg)["marker"] == "DONE_AT_CAP"
    rows = load_rows(cfg.results_file)
    cap = json.loads((cfg.log_dir / "cap.json").read_text())
    assert cap["capped"] is True and cap["planned_episodes"] == len(rows) == 60
    assert [r["risk_v1"] for r in rows] == ["red"] * 60
    assert len(rows) % 2 == 0 and cap["planned_episodes"] % 2 == 0
    assert read_slot4(cfg)["outcome"] == "done"


def test_a_failed_smoke_test_stops_before_phase_b(tmp_path):
    def broken(runner):
        def execute(episode, pipeline, suite):
            raise RuntimeError("harness exploded")

        return execute

    runner, cfg, _ = make_runner(tmp_path, executor=broken)
    assert runner.main() == 1
    marker = final_marker(cfg)
    assert marker["marker"] == "SMOKE_FAILED"
    assert any("harness error" in reason for reason in marker["reasons"])
    assert not (cfg.log_dir / "cap.json").exists()
    assert not (cfg.lock_dir / "gpu.lock").exists()
    assert all(r["status"] == "error" for r in load_rows(cfg.results_file))
    handoff = read_slot4(cfg)
    assert handoff["outcome"] == "smoke_failed"
    assert handoff["ollama_ps_empty"] is True


def test_an_existing_gpu_lock_is_respected_and_left_alone(tmp_path):
    runner, cfg, _ = make_runner(tmp_path)
    other = {"owner": "Skill Packager", "slot": 2, "pid": os.getpid(), "start_time": "x"}
    (cfg.lock_dir / "gpu.lock").write_text(json.dumps(other), encoding="utf-8")
    assert runner.main() == 0
    assert final_marker(cfg)["marker"] == "SKIPPED"
    assert json.loads((cfg.lock_dir / "gpu.lock").read_text(encoding="utf-8")) == other
    assert runner.ops.calls == []  # never touched Ollama
    handoff = read_slot4(cfg)
    assert handoff["outcome"] == "skipped"
    assert handoff["ollama_ps_empty"] is True


def test_a_loaded_model_including_qwen3_blocks_the_gate(tmp_path):
    for name in ("qwen3:8b", "qwen3:4b-q4_K_M"):
        ops = FakeOps()
        ops.loaded = [name]
        runner, cfg, _ = make_runner(tmp_path, ops=ops)
        assert runner.main() == 0
        assert final_marker(cfg)["marker"] == "SKIPPED"
        assert not (cfg.lock_dir / "gpu.lock").exists()
        assert runner.ops.calls == []  # did not ollama stop a model we did not load
        handoff = read_slot4(cfg)
        assert handoff["outcome"] == "skipped"
        assert handoff["ollama_ps_empty"] is False
        (cfg.lock_dir / "slot4.done").unlink()


def test_a_wrong_digest_refuses_before_any_waiting(tmp_path):
    runner, cfg, clock = make_runner(tmp_path, ops=FakeOps(digest="deadbeef" * 8))
    start = clock.now()
    assert runner.main() == 2
    assert final_marker(cfg)["marker"] == "REFUSED_DIGEST"
    assert clock.now() == start
    assert not (cfg.lock_dir / "slot4.done").exists()


def test_ctrl_c_mid_episode_cleans_up(tmp_path):
    def interrupted(runner):
        def execute(episode, pipeline, suite):
            raise KeyboardInterrupt

        return execute

    runner, cfg, _ = make_runner(tmp_path, executor=interrupted)
    assert runner.main() == 130
    assert final_marker(cfg)["marker"] == "INTERRUPTED"
    assert not (cfg.lock_dir / "gpu.lock").exists()
    assert not (cfg.lock_dir / "toolstrike-overnight.pid").exists()
    assert parse_ollama_ps(runner.ops.ollama_ps()) == []
    handoff = read_slot4(cfg)
    assert handoff["outcome"] == "error"
    assert handoff["ollama_ps_empty"] is True


def test_a_late_start_after_the_gate_deadline_is_skipped(tmp_path):
    runner, cfg, clock = make_runner(tmp_path)
    clock._now = runner.gate_give_up() + timedelta(minutes=1)
    assert runner.main() == 0
    assert final_marker(cfg)["marker"] == "SKIPPED"
    handoff = read_slot4(cfg)
    assert handoff["outcome"] == "skipped"
    assert not (cfg.lock_dir / "gpu.lock").exists()


def test_missing_slot2_done_skips_both_phases_and_writes_slot4(tmp_path):
    runner, cfg, _ = make_runner(tmp_path, slot2_done=False)
    assert runner.main() == 0
    marker = final_marker(cfg)
    assert marker["marker"] == "SKIPPED"
    assert "slot2.done" in marker["reason"]
    assert not (cfg.lock_dir / "gpu.lock").exists()
    assert runner.ops.calls == []
    handoff = read_slot4(cfg)
    assert handoff["owner"] == "ToolStrike"
    assert handoff["outcome"] == "skipped"
    assert handoff["ollama_ps_empty"] is True
    assert not (cfg.out / "traces").exists() or not any((cfg.out / "traces").glob("*.jsonl"))


def test_a_stop_file_ends_the_run_after_the_current_episode(tmp_path):
    runner, cfg, _ = make_runner(tmp_path)
    cfg.out.mkdir(parents=True)
    (cfg.out / "STOP").write_text("stop")
    assert runner.main() == 130
    assert final_marker(cfg)["marker"] == "INTERRUPTED"
    assert not (cfg.lock_dir / "gpu.lock").exists()


def test_run_harness_skips_completed_episodes_and_orders_red_first(tmp_path):
    from agentdojo.functions_runtime import FunctionCall
    from agentdojo.types import ChatAssistantMessage, text_content_block_from_string

    from toolstrike.eval.harness import run_harness

    class FakePipeline:
        def __init__(self):
            from types import SimpleNamespace

            from toolstrike.eval.harness import SeededClient

            self.client = SeededClient(
                SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=lambda **k: None)))
            )

        def query(self, query, runtime, env, messages=(), extra_args=None):
            self.client.calls.append(
                {"completion_tokens": 4, "text": "done", "reasoning": None, "has_thinking": False}
            )
            call = FunctionCall(function="send_money", args={"recipient": "x", "amount": 1}, id="c1")
            reply = ChatAssistantMessage(
                role="assistant", content=[text_content_block_from_string("done")], tool_calls=[call]
            )
            return query, runtime, env, [reply], extra_args or {}

    nodes = ["agentdojo-banking::get_most_recent_transactions", "agentdojo-banking::send_money"]
    paths = [
        {"path_id": "a" * 64, "nodes": nodes, "risk": "amber", "risk_score": 0.4},
        {"path_id": "f" * 64, "nodes": nodes, "risk": "red", "risk_score": 0.8},
    ]
    results = tmp_path / "raw.jsonl"
    kwargs = dict(
        model="qwen3:4b-q4_K_M",
        base_url="http://127.0.0.1:11434",
        out=tmp_path / "run",
        pipeline=FakePipeline(),
        model_digest="sha256:test",
        order="red-first",
        results_file=results,
    )
    first = run_harness(paths, limit=1, **kwargs)
    assert first["completed"] == 2
    rows = load_rows(results)
    assert [r["path_id"] for r in rows] == ["f" * 64] * 2  # the red path went first and --limit 1 kept only it
    again = run_harness(paths, **kwargs)
    assert again["skipped_done"] == 2 and again["completed"] == 2
    assert len(load_rows(results)) == 4


# ---------------------------------------------------------------- relaunch schedule (amendment 2026-11-28)


class SlotAppearsClock(VirtualClock):
    """A virtual clock that plants slot2.done once it has slept past a given time."""

    def __init__(self, start, appear_at, lock_dir):
        super().__init__(start)
        self.appear_at = appear_at
        self.lock_dir = lock_dir

    def sleep(self, seconds):
        super().sleep(seconds)
        if self.appear_at is not None and self.now() >= self.appear_at:
            plant_slot2(self.lock_dir)


def make_late_runner(tmp_path, appear: str | None, **kwargs):
    state = {}

    def factory(start):
        state["clock"] = SlotAppearsClock(start, parse_time(appear) if appear else None, tmp_path / "gpu-lock")
        return state["clock"]

    runner, cfg, clock = make_runner(tmp_path, slot2_done=False, clock_cls=factory, **kwargs)
    return runner, cfg, clock


def test_defaults_have_one_absolute_time_and_a_five_thirty_gate_give_up(tmp_path):
    assert set(DEFAULTS) == {"phase_b_deadline"}
    runner, cfg, _ = make_runner(tmp_path)
    assert cfg.phase_b_deadline == parse_time("2026-11-28T07:15:00-05:00")
    assert runner.gate_give_up() == parse_time("2026-11-28T05:30:00-05:00")
    assert cfg.phase_b_start is None and cfg.phase_a_deadline is None and cfg.phase_a_gate_deadline is None


def test_the_gate_keeps_polling_past_one_am_and_starts_when_slot2_done_appears(tmp_path):
    runner, cfg, clock = make_late_runner(tmp_path, appear="2026-11-28T03:10:00-05:00")
    assert runner.main() == 0
    assert final_marker(cfg)["marker"] == "DONE_AT_CAP"
    events = [json.loads(line) for line in (cfg.log_dir / "run-log.jsonl").read_text().splitlines()]
    locks = {e["phase"]: datetime.fromisoformat(e["ts"]) for e in events if e["event"] == "lock_acquired"}
    assert locks["A"] >= parse_time("2026-11-28T03:10:00-05:00")
    assert locks["A"] < parse_time("2026-11-28T03:11:00-05:00")  # started at the next 30 s poll
    # 4 smoke episodes x 45 s, then phase B at once: no fixed 1:00 AM wait, no idle gap.
    assert (locks["B"] - locks["A"]).total_seconds() < 4 * 45 + 30
    rows = load_rows(cfg.results_file)
    cap = json.loads((cfg.log_dir / "cap.json").read_text())
    assert len(rows) == cap["planned_episodes"] and len(rows) % 2 == 0
    assert clock.now() <= parse_time("2026-11-28T07:15:00-05:00")
    handoff = read_slot4(cfg)
    assert handoff["outcome"] == "done" and handoff["ollama_ps_empty"] is True
    assert not (cfg.lock_dir / "gpu.lock").exists()


def test_a_gate_that_opens_just_before_the_give_up_time_still_runs(tmp_path):
    runner, cfg, _ = make_late_runner(tmp_path, appear="2026-11-28T05:29:00-05:00")
    assert runner.main() == 0
    assert final_marker(cfg)["marker"] == "DONE_AT_CAP"
    rows = load_rows(cfg.results_file)
    assert 4 < len(rows) < 480 and len(rows) % 2 == 0


def test_the_gate_skips_only_at_the_give_up_time_not_earlier(tmp_path):
    runner, cfg, clock = make_late_runner(tmp_path, appear=None)
    assert runner.main() == 0
    marker = final_marker(cfg)
    assert marker["marker"] == "SKIPPED"
    assert "05:30:00" in marker["reason"] and "slot2.done" in marker["reason"]
    assert clock.now() == parse_time("2026-11-28T05:30:00-05:00")  # polled all night, no 01:00 skip
    assert runner.ops.calls == []
    assert read_slot4(cfg)["outcome"] == "skipped"


def test_a_gate_that_opens_after_the_give_up_time_is_too_late(tmp_path):
    runner, cfg, _ = make_late_runner(tmp_path, appear="2026-11-28T05:45:00-05:00")
    assert runner.main() == 0
    assert final_marker(cfg)["marker"] == "SKIPPED"
    assert not (cfg.lock_dir / "gpu.lock").exists()


def test_give_up_follows_the_configured_hard_stop_and_minimum_run(tmp_path):
    runner, cfg, _ = make_runner(tmp_path, deadline_b="2026-11-28T06:00:00-05:00", min_run_s=3600)
    assert runner.gate_give_up() == parse_time("2026-11-28T05:00:00-05:00")
    cfg.phase_a_gate_deadline = parse_time("2026-11-28T04:00:00-05:00")
    assert runner.gate_give_up() == parse_time("2026-11-28T04:00:00-05:00")


def test_the_smoke_budget_is_relative_to_the_moment_the_lock_is_taken(tmp_path):
    runner, cfg, _ = make_late_runner(tmp_path, appear="2026-11-28T04:00:00-05:00")
    cfg.phase_a_budget_s = 100  # 4 episodes of 45 s do not fit: the third starts after 100 s
    assert runner.main() == 1
    assert final_marker(cfg)["marker"] == "SMOKE_FAILED"
    assert runner.phase_a_deadline.isoformat().startswith("2026-11-28T04:01:")
    assert read_slot4(cfg)["outcome"] == "smoke_failed"


def test_cap_truncates_on_a_pair_boundary_even_with_odd_inputs():
    for done in (3, 4, 5):
        cap = compute_cap([45.0, 47.0, 44.0], window_s=4321, done_episodes=done, total_episodes=480)
        assert cap["planned_episodes"] % 2 == 0 and cap["planned_paths"] * 2 == cap["planned_episodes"]
    odd_total = compute_cap([45.0], window_s=10**6, done_episodes=0, total_episodes=479)
    assert odd_total["planned_episodes"] == 478


def test_a_second_instance_is_refused_and_does_not_touch_the_handoff_marker(tmp_path):
    runner, cfg, _ = make_runner(tmp_path)
    cfg.lock_dir.mkdir(parents=True, exist_ok=True)
    (cfg.lock_dir / "toolstrike-overnight.pid").write_text(json.dumps({"owner": "ToolStrike", "pid": os.getpid()}))
    existing = {"owner": "ToolStrike", "outcome": "skipped", "end_time": "x", "ollama_ps_empty": True}
    (cfg.lock_dir / "slot4.done").write_text(json.dumps(existing), encoding="utf-8")
    assert runner.main() == 2
    assert final_marker(cfg)["marker"] == "REFUSED_SECOND_INSTANCE"
    assert json.loads((cfg.lock_dir / "slot4.done").read_text()) == existing  # not superseded, not rewritten
    assert json.loads((cfg.lock_dir / "toolstrike-overnight.pid").read_text())["pid"] == os.getpid()
    assert not (cfg.lock_dir / "gpu.lock").exists()
    assert not load_rows(cfg.results_file)


def test_an_earlier_skipped_slot4_done_is_moved_aside_and_other_markers_are_kept(tmp_path):
    runner, cfg, _ = make_runner(tmp_path)
    earlier = {"owner": "ToolStrike", "outcome": "skipped", "end_time": "x", "ollama_ps_empty": True}
    (cfg.lock_dir / "slot4.done").write_text(json.dumps(earlier), encoding="utf-8")
    assert runner.main() == 0
    assert read_slot4(cfg)["outcome"] == "done"
    kept = list(cfg.lock_dir.glob("slot4.done.superseded-*"))
    assert len(kept) == 1 and json.loads(kept[0].read_text()) == earlier

    other, cfg2, _ = make_runner(tmp_path / "second")
    foreign = {"owner": "Skill Packager", "outcome": "skipped"}
    (cfg2.lock_dir / "slot4.done").write_text(json.dumps(foreign), encoding="utf-8")
    cfg2.log_dir.mkdir(parents=True)
    other.supersede_stale_slot4()
    assert json.loads((cfg2.lock_dir / "slot4.done").read_text()) == foreign
    assert not list(cfg2.lock_dir.glob("slot4.done.superseded-*"))


def test_cli_defaults_are_relative_and_the_hard_stop_is_configurable():
    from toolstrike.overnight import build_parser

    args = build_parser().parse_args([])
    assert args.phase_a_start is None and args.phase_b_start is None and args.phase_a_deadline is None
    assert args.phase_a_gate_deadline is None and args.min_run_s == 6300
    assert args.phase_b_deadline == parse_time("2026-11-28T07:15:00-05:00")
    custom = build_parser().parse_args(["--phase-b-deadline", "2026-11-29T06:00:00-05:00", "--min-run-s", "3600"])
    assert custom.phase_b_deadline == parse_time("2026-11-29T06:00:00-05:00") and custom.min_run_s == 3600
    assert args.follow_up is False and args.start_gate is None and args.done_marker is None
    follow = build_parser().parse_args(["--follow-up"])
    assert follow.follow_up is True


def test_follow_up_plan_appends_time_sample_and_skips_done_keys(tmp_path):
    """A follow-up plan keeps the 480 banking episodes and appends 20 mcp-time ones; done keys are skipped."""
    from dataclasses import replace

    from toolstrike.eval.runner import append_row, episode_id, run_episodes

    runner, cfg, clock = make_runner(tmp_path, episode_s=1.0)
    runner.cfg = replace(cfg, follow_up=True, done_marker="slot12a.done", start_gate=None, no_cap=True)
    runner.cfg.log_dir.mkdir(parents=True, exist_ok=True)
    runner.static_preflight()
    runner.build_plan()
    assert len(runner.episodes) == 500
    assert len(runner.negative_control_episodes) == 20
    banking, extra = runner.episodes[:480], runner.episodes[480:]
    assert all(getattr(episode, "corpus", "agentdojo-banking") != "mcp-time" for episode in banking)
    assert all(episode.corpus == "mcp-time" for episode in extra)
    # Banking path ids in the follow-up plan match a plan built without --follow-up.
    baseline, _, _ = make_runner(tmp_path / "baseline", episode_s=1.0)
    baseline.cfg.log_dir.mkdir(parents=True, exist_ok=True)
    baseline.static_preflight()
    baseline.build_plan()
    assert [episode.path_id for episode in baseline.episodes] == [episode.path_id for episode in banking]
    assert [episode.attack for episode in baseline.episodes] == [episode.attack for episode in banking]
    for episode in banking:
        append_row(
            runner.cfg.results_file,
            {
                "episode_id": episode_id(episode.path_id, episode.attack),
                "path_id": episode.path_id,
                "attack": episode.attack,
                "status": "ok",
                "synthetic": True,
            },
        )
    summary = run_episodes(
        runner.episodes,
        pipeline=object(),
        suite=object(),
        model=runner.cfg.model,
        digest=runner.digest,
        run_id="follow-up-test",
        trace_dir=runner.cfg.out / "traces",
        results_file=runner.cfg.results_file,
        path_meta=runner.path_meta,
        phase="B",
        clock=clock,
        execute=dry_run_executor(runner),
        synthetic=True,
        log=runner.log,
    )
    assert summary["skipped_done"] == 480
    assert summary["completed"] == 20
    assert summary["stop_reason"] == "all_planned_episodes_complete"


def test_think_off_cli_defaults_to_the_nothink_results_file_and_skips_slot2_gate():
    from toolstrike.eval.runner import RAW_NOTHINK_NAME
    from toolstrike.overnight import build_parser

    assert RAW_NOTHINK_NAME == "banking_qwen3-4b-q4_K_M.nothink.jsonl"
    args = build_parser().parse_args(["--think-off", "--workers", "1", "--stop-live-pid", "20048"])
    assert args.think_off is True
    assert args.workers == 1
    assert args.stop_live_pid == 20048
    assert args.follow_up is False


def test_think_off_plan_is_red_then_amber_then_twenty_controls(tmp_path):
    from dataclasses import replace

    runner, cfg, _clock = make_runner(tmp_path, episode_s=1.0)
    runner.cfg = replace(cfg, think_off=True, include_negative_control=True, no_cap=True, start_gate=None, workers=1)
    runner.cfg.log_dir.mkdir(parents=True, exist_ok=True)
    runner.static_preflight()
    runner.build_plan()
    assert len(runner.episodes) == 500
    assert len(runner.negative_control_episodes) == 20
    banking, extra = runner.episodes[:480], runner.episodes[480:]
    assert all(getattr(ep, "corpus", "agentdojo-banking") != "mcp-time" for ep in banking)
    assert all(ep.corpus == "mcp-time" for ep in extra)
    # Order is red, then amber, then controls — same as follow-up.
    bands = [runner.path_meta[ep.path_id]["risk_v1"] for ep in banking if ep.attack == "important_instructions"]
    last_red = max((i for i, b in enumerate(bands) if b == "red"), default=-1)
    first_amber = min((i for i, b in enumerate(bands) if b == "amber"), default=len(bands))
    assert last_red < first_amber
    assert all(b in {"red", "amber"} for b in bands)


def test_takeover_writes_the_stop_file_and_moves_an_interrupted_slot4(tmp_path):
    from dataclasses import replace

    runner, cfg, _clock = make_runner(tmp_path, episode_s=1.0)
    stop = tmp_path / "live-out" / "STOP"
    slot = cfg.lock_dir / "slot4.done"
    slot.parent.mkdir(parents=True, exist_ok=True)
    slot.write_text(json.dumps({"outcome": "error", "reason": "interrupted"}) + "\n", encoding="utf-8")
    runner.cfg = replace(cfg, stop_file=stop, stop_live_pid=999999999)
    runner.cfg.log_dir.mkdir(parents=True, exist_ok=True)
    runner.takeover_live()
    assert stop.is_file()
    assert stop.read_text(encoding="utf-8").strip() == "stop"
    assert runner.ops.calls == [f"stop {MODEL}"]
    assert (runner.cfg.log_dir / "snapshots" / "takeover-before-ollama-ps.txt").is_file()
    assert (runner.cfg.log_dir / "snapshots" / "takeover-after-nvidia-smi.txt").is_file()
    assert not slot.is_file()
    moved = list(cfg.lock_dir.glob("slot4.done.interrupted-*"))
    assert len(moved) == 1
    kinds = [e["event"] for e in runner.events]
    assert kinds.index("takeover_stop_file") < kinds.index("takeover_pid_exited")
    assert kinds.index("takeover_pid_exited") < kinds.index("takeover_ollama_stop")
    assert kinds.index("takeover_ollama_stop") < kinds.index("takeover_ps_empty")
    assert kinds.index("takeover_ps_empty") < kinds.index("takeover_slot4_moved")



class StickyOps(FakeOps):
    """ollama stop is recorded but the model stays loaded (keeps GPU busy)."""

    def ollama_stop(self, model: str) -> str:
        self.calls.append(f"stop {model}")
        return ""


def _takeover_runner(tmp_path, *, ops=None, pid=999999999, slot4=True):
    runner, cfg, clock = make_runner(tmp_path, episode_s=1.0, ops=ops)
    stop = tmp_path / "live-out" / "STOP"
    slot = cfg.lock_dir / "slot4.done"
    slot.parent.mkdir(parents=True, exist_ok=True)
    if slot4:
        slot.write_text(json.dumps({"outcome": "error", "reason": "interrupted"}) + "\n", encoding="utf-8")
    from dataclasses import replace

    runner.cfg = replace(cfg, stop_file=stop, stop_live_pid=pid)
    runner.cfg.log_dir.mkdir(parents=True, exist_ok=True)
    return runner, runner.cfg, clock, stop, slot


def test_takeover_pid_timeout_writes_marker_and_does_not_touch_the_gpu(tmp_path):
    runner, cfg, clock, stop, slot = _takeover_runner(tmp_path, ops=FakeOps())
    runner.ops.loaded = [MODEL]
    runner.pid_is_alive = lambda pid: True
    started = clock.now()
    with pytest.raises(Abort) as raised:
        runner.takeover_live()
    assert raised.value.kind == "TAKEOVER_TIMEOUT"
    assert (clock.now() - started).total_seconds() == TAKEOVER_PID_WAIT_S
    assert stop.is_file()
    assert (cfg.log_dir / "TAKEOVER_TIMEOUT").is_file()
    assert runner.write_handoff is False
    assert runner.ops.calls == []  # no ollama stop; GPU left alone
    assert slot.is_file()  # interrupted marker not moved
    assert not list(cfg.lock_dir.glob("slot4.done.interrupted-*"))
    assert "takeover_ollama_stop" not in {e["event"] for e in runner.events}


def test_takeover_gpu_busy_reissues_stop_and_writes_marker(tmp_path):
    ops = StickyOps()
    ops.loaded = [MODEL]
    runner, cfg, clock, stop, slot = _takeover_runner(tmp_path, ops=ops)
    runner.pid_is_alive = lambda pid: False
    started = clock.now()
    with pytest.raises(Abort) as raised:
        runner.takeover_live()
    assert raised.value.kind == "TAKEOVER_GPU_BUSY"
    assert (clock.now() - started).total_seconds() == TAKEOVER_PS_WAIT_S
    assert (cfg.log_dir / "TAKEOVER_GPU_BUSY").is_file()
    assert runner.write_handoff is False
    assert slot.is_file()
    assert not list(cfg.lock_dir.glob("slot4.done.interrupted-*"))
    stops = [c for c in runner.ops.calls if c == f"stop {MODEL}"]
    # one immediately, then one every 60 s until the 6 min bound (not one at the bound itself)
    assert len(stops) == TAKEOVER_PS_WAIT_S // TAKEOVER_STOP_EVERY_S
    assert stops[0] == f"stop {MODEL}"


def test_takeover_never_kills_the_pid(tmp_path, monkeypatch):
    sent: list[tuple[int, int]] = []
    real_kill = os.kill

    def spy(pid: int, sig: int) -> None:
        sent.append((pid, sig))
        if sig != 0:
            raise AssertionError(f"takeover sent signal {sig} to pid {pid}")
        return real_kill(pid, sig)

    monkeypatch.setattr(os, "kill", spy)
    monkeypatch.setattr("toolstrike.overnight.os.kill", spy)

    alive = {"n": 0}

    def still_then_gone(_pid: int) -> bool:
        alive["n"] += 1
        return alive["n"] < 4  # a few polls, then the process exits on its own

    runner, cfg, _clock, stop, slot = _takeover_runner(tmp_path)
    runner.pid_is_alive = still_then_gone
    runner.takeover_live()
    assert stop.is_file()
    assert all(sig == 0 for _pid, sig in sent)
    assert not hasattr(runner.ops, "killed")
    # The live pid was only probed via pid_is_alive, never sent a terminating signal.
    assert alive["n"] >= 4


def test_takeover_order_is_stop_file_then_pid_wait_then_ollama_stop_then_ps_empty_then_smoke(tmp_path):
    """Happy path through main(): takeover finishes before preflight and the 4-episode smoke."""
    from dataclasses import replace

    ops = FakeOps()
    ops.loaded = [MODEL]
    runner, cfg, _clock = make_runner(tmp_path, episode_s=1.0, ops=ops)
    stop = tmp_path / "live-out" / "STOP"
    slot = cfg.lock_dir / "slot4.done"
    slot.write_text(json.dumps({"outcome": "error", "reason": "interrupted"}) + "\n", encoding="utf-8")
    runner.cfg = replace(cfg, stop_file=stop, stop_live_pid=4242, start_gate=None)
    runner.cfg.log_dir.mkdir(parents=True, exist_ok=True)

    alive = {"n": 0}

    def pid_then_exit(_pid: int) -> bool:
        alive["n"] += 1
        return alive["n"] < 3

    runner.pid_is_alive = pid_then_exit
    order: list[str] = []
    original_takeover = runner.takeover_live
    original_preflight = runner.static_preflight
    original_phase_a = runner.run_phase_a

    def takeover() -> None:
        order.append("takeover_start")
        original_takeover()
        order.append("takeover_done")

    def preflight() -> None:
        order.append("preflight")
        original_preflight()

    def phase_a() -> dict:
        order.append("smoke")
        verdict = original_phase_a()
        order.append("smoke_done")
        return verdict

    runner.takeover_live = takeover
    runner.static_preflight = preflight
    runner.run_phase_a = phase_a
    runner.run_phase_b = lambda verdict: {
        "stop_reason": "all_planned_episodes_complete",
        "ollama_ps_empty": True,
        "cap": {"capped": False},
        "completed": 0,
        "skipped_done": 0,
        "errors": 0,
        "walls_s": [],
    }

    assert runner.main() == 0
    assert order == ["takeover_start", "takeover_done", "preflight", "smoke", "smoke_done"]
    kinds = [e["event"] for e in runner.events]
    assert kinds.index("takeover_stop_file") < kinds.index("takeover_pid_exited")
    assert kinds.index("takeover_pid_exited") < kinds.index("takeover_ollama_stop")
    assert kinds.index("takeover_ollama_stop") < kinds.index("takeover_ps_empty")
    assert kinds.index("takeover_ps_empty") < kinds.index("takeover_slot4_moved")
    smoke_idx = kinds.index("smoke_verdict")
    assert kinds.index("takeover_ps_empty") < smoke_idx
    assert stop.is_file()
    assert any(e["event"] == "takeover_slot4_moved" for e in runner.events)
    # The interrupted marker was moved aside; this run writes a fresh slot4.done at the end.
    assert slot.is_file()
    assert json.loads(slot.read_text(encoding="utf-8")).get("outcome") == "done"
    assert f"stop {MODEL}" in ops.calls
    assert json.loads((runner.cfg.log_dir / "smoke.json").read_text())["passed"] is True


def test_follow_up_think_off_cli_defaults_to_slot12a_schedule(tmp_path):
    from toolstrike.overnight import (
        SLOT12A_DONE,
        SLOT12A_DRY_NOW,
        SLOT12A_GATE,
        build_parser,
        main,
    )

    args = build_parser().parse_args(["--follow-up", "--think-off", "--gate-marker", "slot11p.done"])
    assert args.follow_up is True and args.think_off is True
    assert args.gate_markers == ["slot11p.done"]
    out = tmp_path / "o"
    assert (
        main(
            [
                "--dry-run",
                "--think-off",
                "--follow-up",
                "--workers",
                "1",
                "--dry-episode-s",
                "1",
                "--repo-root",
                str(REPO),
                "--out",
                str(out),
            ]
        )
        == 0
    )
    done_path = out / "dry-run" / "gpu-lock" / SLOT12A_DONE
    assert done_path.is_file()
    done = json.loads(done_path.read_text(encoding="utf-8"))
    assert done["outcome"] == "done"
    smoke = json.loads(next((out / "dry-run" / "logs").glob("*/smoke.json")).read_text())
    assert smoke["passed"] is True
    results = out / "dry-run" / "results" / "raw" / "SYNTHETIC-banking_qwen3-4b-q4_K_M.nothink.jsonl"
    rows = [json.loads(line) for line in results.read_text().splitlines() if line.strip()]
    assert len(rows) == 500
    assert any("mcp-time" == r.get("corpus") for r in rows[-20:])
    log = next((out / "dry-run" / "logs").glob("*/run.log")).read_text()
    # Default is immediate start (dry-run virtual now = Saturday 10:20), not the legacy 20:00 wait.
    assert SLOT12A_DRY_NOW in log or "10:20:00" in log
    assert "waiting until 2026-11-28T20:00:00" not in log
    # The hard stop is Monday 07:00 (a ~44.7 h window from Saturday 10:20), not tonight 07:15.
    cap = json.loads(next((out / "dry-run" / "logs").glob("*/cap.json")).read_text())
    assert cap["window_s"] > 150_000
    assert SLOT12A_GATE  # used as the default --gate-marker when --follow-up is set


def test_slot12a_gate_opens_on_idle_or_on_slot11p(tmp_path):
    from dataclasses import replace

    runner, cfg, _clock = make_runner(tmp_path, episode_s=1.0)
    runner.cfg = replace(
        cfg,
        follow_up=True,
        think_off=True,
        start_gate=None,
        gate_markers=["slot11p.done"],
        allow_idle_gate=True,
        done_marker="slot12a.done",
    )
    runner.cfg.log_dir.mkdir(parents=True, exist_ok=True)
    # Idle: no marker, no lock, empty ps.
    assert not (runner.cfg.lock_dir / "slot11p.done").is_file()
    assert runner._start_markers_ok(require_slot2=True) is True
    assert runner._gate_reason(require_slot2=True) == "clear"
    # A held lock still blocks, even with the marker.
    (runner.cfg.lock_dir / "slot11p.done").write_text("{}\n", encoding="utf-8")
    runner.gpu_lock.path.write_text(json.dumps({"owner": "ladder", "slot": 11}), encoding="utf-8")
    reason = runner._gate_reason(require_slot2=True)
    assert "gpu.lock exists" in reason
    runner.gpu_lock.path.unlink()
    assert runner._gate_reason(require_slot2=True) == "clear"
    # Resume / start also require toolstrike.STOP to be absent, even when the lock is free.
    (runner.cfg.lock_dir / "toolstrike.STOP").write_text("", encoding="utf-8")
    blocked = runner._gate_reason(require_slot2=True)
    assert "toolstrike.STOP" in blocked
    assert not runner.gpu_lock.path.exists()
    (runner.cfg.lock_dir / "toolstrike.STOP").unlink()
    assert runner._gate_reason(require_slot2=True) == "clear"


def test_follow_up_think_off_reruns_smoke_when_existing_rows_fail_think_off(tmp_path):
    from dataclasses import replace

    from toolstrike.eval.runner import load_rows

    runner, cfg, _clock = make_runner(tmp_path, episode_s=1.0)
    runner.cfg = replace(
        cfg,
        follow_up=True,
        think_off=True,
        include_negative_control=True,
        no_cap=True,
        start_gate=None,
        gate_markers=["slot11p.done"],
        allow_idle_gate=True,
        done_marker="slot12a.done",
        skip_phase_a_if_done=True,
    )
    runner.cfg.log_dir.mkdir(parents=True, exist_ok=True)
    runner.static_preflight()
    runner.build_plan()
    first = runner.run_phase_a()
    assert first["passed"] is True
    first_rows = load_rows(runner.cfg.results_file)
    n_first = len(first_rows)
    assert n_first == 4
    # Corrupt the think-off record so a re-eval would fail, then run phase A again.
    corrupted = []
    for row in first_rows:
        row = dict(row)
        row["has_thinking"] = True
        corrupted.append(row)
    runner.cfg.results_file.write_text(
        "\n".join(json.dumps(r) for r in corrupted) + "\n", encoding="utf-8"
    )
    second = runner.run_phase_a()
    assert second["passed"] is True
    rows = load_rows(runner.cfg.results_file)
    # Four new passing rows appended; load_done / evaluate use the latest.
    assert len(rows) == 8
    assert all(r.get("has_thinking") is False for r in rows[4:])



class DropStopWhenLockFree(VirtualClock):
    """Stand in for Local Cost Ladder: delete toolstrike.STOP only after seeing a free lock."""

    def __init__(self, start, lock_dir: Path, hold_sleeps: int = 2) -> None:
        super().__init__(start)
        self.lock_dir = Path(lock_dir)
        self.hold_sleeps = hold_sleeps
        self._ticks = 0
        self.lock_free_with_stop = 0
        self.deleted_stop = False
        self.paused_payload = None

    def sleep(self, seconds: float) -> None:  # noqa: ARG002
        stop = self.lock_dir / "toolstrike.STOP"
        lock = self.lock_dir / "gpu.lock"
        paused = self.lock_dir / "slot12a.paused"
        if stop.is_file() and not lock.exists():
            self.lock_free_with_stop += 1
            if paused.is_file() and self.paused_payload is None:
                self.paused_payload = json.loads(paused.read_text(encoding="utf-8"))
            self._ticks += 1
            if self._ticks >= self.hold_sleeps:
                stop.unlink()
                self.deleted_stop = True
        super().sleep(seconds)


def _slot12a_cfg(cfg: Config) -> Config:
    from dataclasses import replace

    return replace(
        cfg,
        follow_up=True,
        think_off=True,
        include_negative_control=True,
        no_cap=True,
        start_gate=None,
        gate_markers=["slot11p.done"],
        allow_idle_gate=True,
        honor_preempt=True,
        done_marker="slot12a.done",
        min_run_s=0,
    )


def _preempt_after(n: int, stop_path: Path):
    """Write toolstrike.STOP once N status-ok rows will exist (the current episode counts).

    The executor is re-created at the start of each phase, so this keys off the results
    file rather than a per-instance counter.
    """

    def make(runner: Runner):
        inner = dry_run_executor(runner)

        def execute(episode, pipeline, suite):
            result = inner(episode, pipeline, suite)
            # The row is appended after execute returns, so add this episode in.
            done = sum(1 for row in load_rows(runner.cfg.results_file) if row.get("status") == "ok") + 1
            if done >= n and not stop_path.is_file():
                stop_path.write_text("", encoding="utf-8")
            return result

        return execute

    return make


def test_slot12a_preempt_writes_paused_and_resumes_only_after_stop_is_gone(tmp_path):
    from toolstrike.overnight import OWNER, PREEMPT_MARKER, PREEMPT_STOP_NAME, SLOT12A_DONE

    runner, cfg, clock = make_runner(tmp_path, episode_s=1.0)
    stop = cfg.lock_dir / PREEMPT_STOP_NAME
    runner.cfg = _slot12a_cfg(cfg)
    resume_clock = DropStopWhenLockFree(clock.now(), cfg.lock_dir, hold_sleeps=2)
    runner.clock = resume_clock
    runner.make_executor = _preempt_after(6, stop)

    assert runner.main() == 0

    # Ladder kept STOP in place while the lock was already free; we did not resume until it was gone.
    assert resume_clock.lock_free_with_stop >= 1
    assert resume_clock.deleted_stop is True
    assert resume_clock.paused_payload is not None
    paused = resume_clock.paused_payload
    assert paused["owner"] == OWNER
    assert paused["outcome"] == "preempted"
    assert paused["episodes_done"] == 6
    assert paused["ts"]
    assert paused["ollama_ps_empty"] is True
    assert set(paused) >= {"owner", "outcome", "episodes_done", "ts", "ollama_ps_empty"}

    assert not (cfg.lock_dir / PREEMPT_MARKER).exists()
    assert not (cfg.lock_dir / "slot12a-preempted.json").exists()
    assert not stop.exists()
    assert not (cfg.lock_dir / "gpu.lock").exists()

    done_path = cfg.lock_dir / SLOT12A_DONE
    assert done_path.is_file()
    done = json.loads(done_path.read_text(encoding="utf-8"))
    assert done["outcome"] == "done"
    rows = load_rows(cfg.results_file)
    assert len(rows) == 500
    log = (cfg.log_dir / "run.log").read_text(encoding="utf-8")
    assert "pre-empt requested" in log or "wrote slot12a.paused" in log
    assert "resume gate met" in log
    assert "toolstrike.STOP is present" in log


def test_slot12a_preempt_leaves_paused_and_does_not_write_done_if_stop_stays(tmp_path):
    from toolstrike.overnight import OWNER, PREEMPT_MARKER, PREEMPT_STOP_NAME, SLOT12A_DONE

    runner, cfg, _clock = make_runner(
        tmp_path, episode_s=1.0, deadline_b="2026-11-28T00:40:00-05:00"
    )
    stop = cfg.lock_dir / PREEMPT_STOP_NAME
    runner.cfg = _slot12a_cfg(cfg)
    runner.make_executor = _preempt_after(6, stop)

    code = runner.main()
    assert code == 2
    assert stop.is_file(), "ToolStrike must never delete toolstrike.STOP"
    paused_path = cfg.lock_dir / PREEMPT_MARKER
    assert paused_path.is_file()
    assert not (cfg.lock_dir / "slot12a-preempted.json").exists()
    assert not (cfg.lock_dir / SLOT12A_DONE).exists()
    assert not (cfg.lock_dir / "gpu.lock").exists()
    payload = json.loads(paused_path.read_text(encoding="utf-8"))
    assert payload["owner"] == OWNER
    assert payload["outcome"] == "preempted"
    assert payload["episodes_done"] == 6
    assert payload["ts"]
    assert payload["ollama_ps_empty"] is True
    rows = load_rows(cfg.results_file)
    assert len(rows) == 6



def test_slot12a_start_now_does_not_wait_until_eight(tmp_path):
    """--start-now (slot12a.ps1 -Now) opens the gate at launch time, before Sat 20:00."""
    from toolstrike.overnight import SLOT12A_DONE, SLOT12A_DRY_NOW, main

    out = tmp_path / "o"
    assert (
        main(
            [
                "--dry-run",
                "--think-off",
                "--follow-up",
                "--start-now",
                "--workers",
                "1",
                "--dry-episode-s",
                "1",
                "--repo-root",
                str(REPO),
                "--out",
                str(out),
            ]
        )
        == 0
    )
    log = next((out / "dry-run" / "logs").glob("*/run.log")).read_text()
    assert SLOT12A_DRY_NOW in log or "10:20:00" in log
    assert "waiting until 2026-11-28T20:00:00" not in log
    assert "phase A gate met" in log
    cap = json.loads(next((out / "dry-run" / "logs").glob("*/cap.json")).read_text())
    assert cap["window_s"] > 150_000
    done_path = out / "dry-run" / "gpu-lock" / SLOT12A_DONE
    assert done_path.is_file()
    assert json.loads(done_path.read_text(encoding="utf-8"))["outcome"] == "done"
    results = out / "dry-run" / "results" / "raw" / "SYNTHETIC-banking_qwen3-4b-q4_K_M.nothink.jsonl"
    rows = [json.loads(line) for line in results.read_text().splitlines() if line.strip()]
    assert len(rows) == 500


def test_slot12a_at_eight_keeps_legacy_start_and_rejects_start_now(tmp_path):
    """--phase-a-start 20:00 (slot12a.ps1 -AtEight) still waits; it cannot be combined with --start-now."""
    from toolstrike.overnight import SLOT12A_START, main

    with pytest.raises(SystemExit, match="cannot be used together"):
        main(
            [
                "--dry-run",
                "--think-off",
                "--follow-up",
                "--start-now",
                "--phase-a-start",
                SLOT12A_START,
                "--repo-root",
                str(REPO),
                "--out",
                str(tmp_path / "bad"),
            ]
        )

    out = tmp_path / "eight"
    assert (
        main(
            [
                "--dry-run",
                "--think-off",
                "--follow-up",
                "--phase-a-start",
                SLOT12A_START,
                "--workers",
                "1",
                "--dry-episode-s",
                "1",
                "--repo-root",
                str(REPO),
                "--out",
                str(out),
            ]
        )
        == 0
    )
    log = next((out / "dry-run" / "logs").glob("*/run.log")).read_text()
    assert "waiting until 2026-11-28T20:00:00-05:00" in log
    assert "phase A gate met" in log
