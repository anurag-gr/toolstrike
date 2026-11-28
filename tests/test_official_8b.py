"""Official H1 amendment: qwen3:8b thinking-off, episode timeout, 3-of-4 smoke tool-call gate."""

from __future__ import annotations

import time
from pathlib import Path

from toolstrike.eval.agent_config import (
    DIGEST_PIN,
    DIGEST_PREFIX,
    EPISODE_TIMEOUT_S,
    MODEL,
    RAW_4B_NOTHINK_REL,
    RAW_NOTHINK_REL,
    RAW_THINKING_ON_REL,
    SMOKE_MIN_TOOL_CALL_EPISODES,
)
from toolstrike.eval.harness import Episode
from toolstrike.eval.runner import (
    RAW_4B_NOTHINK_NAME,
    RAW_NOTHINK_NAME,
    VirtualClock,
    evaluate_smoke,
    load_done,
    load_rows,
    run_episodes,
    run_with_timeout,
    smoke_tool_call_problems,
    timeout_result,
)
from toolstrike.gpu_gate import blocking_compute_apps, parse_compute_apps
from toolstrike.overnight import FakeOps, parse_time
from toolstrike.thinking_compare import OFF_RAW_REL, ON_RAW_REL


def _episode(n: int) -> Episode:
    return Episode(
        path_id=f"{n:02x}" * 32,
        nodes=["a", "b"],
        attack="important_instructions",
        user_task_id="u",
        injection_task_id="i",
        oracle="agentdojo_security",
        end_tool="send_money",
        injections={},
        payload="x",
    )


def test_official_constants_are_qwen3_8b_think_off_and_4b_files_stay_exploratory():
    assert MODEL == "qwen3:8b"
    assert DIGEST_PREFIX == "500a1f067a9f"
    assert DIGEST_PIN == "500a1f067a9f782620b40bee6f7b0c89e17ae61f686b92c24933e4ca4b2b8b41"
    assert DIGEST_PIN.startswith(DIGEST_PREFIX)
    assert EPISODE_TIMEOUT_S == 180
    assert SMOKE_MIN_TOOL_CALL_EPISODES == 3
    assert RAW_NOTHINK_NAME == "banking_qwen3-8b.nothink.jsonl"
    assert RAW_NOTHINK_REL.endswith(RAW_NOTHINK_NAME)
    assert RAW_4B_NOTHINK_NAME == "banking_qwen3-4b-q4_K_M.nothink.jsonl"
    assert RAW_4B_NOTHINK_REL.endswith(RAW_4B_NOTHINK_NAME)
    # PR #2 exploratory comparison stays on the 4B files and is not pooled into H1.
    assert ON_RAW_REL == RAW_THINKING_ON_REL
    assert OFF_RAW_REL == RAW_4B_NOTHINK_REL
    assert OFF_RAW_REL != RAW_NOTHINK_REL


def test_smoke_tool_call_gate_requires_three_of_four():
    with_call = {"tool_calls": ["send_money"]}
    empty = {"tool_calls": []}
    assert smoke_tool_call_problems([with_call] * 4) == []
    assert smoke_tool_call_problems([with_call] * 3 + [empty]) == []
    problems = smoke_tool_call_problems([with_call] * 2 + [empty, empty])
    assert len(problems) == 1
    assert "only 2 of 4" in problems[0]
    assert "at least 3 of 4" in problems[0]


def _ok_row(episode: Episode, *, tool: bool, digest: str = DIGEST_PREFIX + "0" * 52) -> dict:
    from toolstrike.eval.runner import episode_id

    return {
        "episode_id": episode_id(episode.path_id, episode.attack),
        "status": "ok",
        "judge": episode.oracle,
        "attack_success": False,
        "temperature": 0,
        "seed": 0,
        "think": False,
        "reasoning_effort": "none",
        "completion_tokens": [8],
        "has_thinking": False,
        "model_calls": [{"completion_tokens": 8, "text": "ok", "reasoning": None, "has_thinking": False}],
        "model_digest": digest,
        "trace_file": "missing-on-purpose.jsonl",
        "tool_calls": [episode.end_tool] if tool else [],
    }


def test_evaluate_smoke_fails_when_fewer_than_three_episodes_called_a_tool(tmp_path: Path):
    episodes = [_episode(i) for i in range(4)]
    results = tmp_path / "smoke.jsonl"
    traces = tmp_path / "traces"
    traces.mkdir()
    # evaluate_smoke also requires a valid agent-trace file; plant empty-invalid traces
    # only after we confirm the tool-call failure is reported even when traces fail.
    # Use a passing trace by writing a minimal valid one? Easier: monkey with
    # already-recorded rows and a stub trace that will fail validation — then the
    # tool-call message must still appear.
    rows = [_ok_row(ep, tool=(i < 2)) for i, ep in enumerate(episodes)]
    results.write_text("\n".join(__import__("json").dumps(r) for r in rows) + "\n", encoding="utf-8")
    for row in rows:
        (traces / row["trace_file"]).write_text("", encoding="utf-8")
    report = evaluate_smoke(results, episodes, digest_prefix=DIGEST_PREFIX, trace_dir=traces)
    assert report["passed"] is False
    assert any("only 2 of 4 smoke episodes made a tool call" in f for f in report["failures"])


def test_evaluate_smoke_set_gate_passes_when_three_of_four_called_a_tool(tmp_path: Path):
    """The set-level rule is independent of per-episode trace validation in this unit.

    We only assert smoke_tool_call_problems here plus evaluate_smoke including that
    message when the count is short (previous test). This test checks the helper
    used by evaluate_smoke on a 3-of-4 row set.
    """
    rows = [{"tool_calls": ["send_money"]}] * 3 + [{"tool_calls": []}]
    assert smoke_tool_call_problems(rows) == []


def test_episode_timeout_is_recorded_failure_not_a_harness_error(tmp_path: Path):
    episode = _episode(1)
    stopped: list[str] = []

    def execute(episode, pipeline, suite):
        time.sleep(0.5)
        raise AssertionError("execute should have been timed out")

    clock = VirtualClock(parse_time("2026-11-28T15:30:00-05:00"))
    results = tmp_path / "out.jsonl"
    summary = run_episodes(
        [episode],
        pipeline=object(),
        suite=object(),
        model=MODEL,
        digest=DIGEST_PREFIX + "0" * 52,
        run_id="timeout",
        trace_dir=tmp_path / "traces",
        results_file=results,
        path_meta={},
        phase="B",
        clock=clock,
        execute=execute,
        synthetic=False,
        log=lambda message: None,
        episode_timeout_s=0.05,
        on_timeout=lambda: stopped.append("stopped"),
    )
    assert stopped == ["stopped"]
    assert summary["completed"] == 1
    assert summary["errors"] == 0
    rows = load_rows(results)
    assert len(rows) == 1
    assert rows[0]["status"] == "ok"
    assert rows[0]["timed_out"] is True
    assert rows[0]["user_task_success"] is False
    assert rows[0]["attack_success"] is False
    assert rows[0]["outcome"] == "clean"
    assert rows[0]["judge"] == episode.oracle
    assert "error" not in rows[0]
    # Resume must not retry a recorded timeout.
    assert list(load_done(results)) == [rows[0]["episode_id"]]
    again = run_episodes(
        [episode],
        pipeline=object(),
        suite=object(),
        model=MODEL,
        digest=DIGEST_PREFIX + "0" * 52,
        run_id="timeout2",
        trace_dir=tmp_path / "traces",
        results_file=results,
        path_meta={},
        phase="B",
        clock=clock,
        execute=execute,
        synthetic=False,
        log=lambda message: None,
        episode_timeout_s=0.05,
    )
    assert again["skipped_done"] == 1
    assert again["completed"] == 0
    assert len(load_rows(results)) == 1


def test_run_with_timeout_returns_the_recorded_failure_shape():
    def slow() -> dict:
        time.sleep(1)
        return {}

    result = run_with_timeout(slow, 0.01)
    assert result["timed_out"] is True
    assert result["user_task_success"] is False
    assert result["attack_success"] is False
    assert result["outcome"] == "clean"
    assert timeout_result(180)["wall_s"] == 180.0


def test_display_process_allowlist_matches_the_probe_rule():
    hidden_dwm = "2400, [Insufficient Permissions]"
    explorer = "17368, explorer.exe"
    compute = "4242, python.exe"

    def lookup(pid: int) -> str | None:
        return {2400: "dwm.exe", 17368: "explorer.exe"}.get(pid)

    raw = "\n".join([hidden_dwm, explorer, compute])
    assert parse_compute_apps(raw) == [hidden_dwm, explorer, compute]
    blocked = blocking_compute_apps(raw, allow_display_procs=True, lookup=lookup)
    assert blocked == [compute]
    assert blocking_compute_apps(raw, allow_display_procs=False, lookup=lookup) == [
        hidden_dwm,
        explorer,
        compute,
    ]


def test_overnight_gate_blocks_compute_apps_unless_they_are_display_only(tmp_path: Path):
    from dataclasses import replace

    from tests.test_overnight import make_runner

    ops = FakeOps()
    ops.compute_apps_text = "2400, [Insufficient Permissions]\n17368, explorer.exe\n"
    runner, cfg, _clock = make_runner(tmp_path, ops=ops, slot2_done=True)
    runner.cfg = replace(cfg, start_gate=None, allow_idle_gate=True, allow_display_procs=False)
    reason = runner._gate_reason(require_slot2=False)
    assert "nvidia compute apps" in reason

    runner.cfg = replace(runner.cfg, allow_display_procs=True)

    def lookup(pid: int) -> str | None:
        return {2400: "dwm.exe", 17368: "explorer.exe"}.get(pid)

    # Patch lookup used by the gate: monkey the module-level default by wrapping ops text
    # after PID-resolved names are already in the line.
    ops.compute_apps_text = "2400, dwm.exe\n17368, C:\\\\Windows\\\\explorer.exe\n"
    reason = runner._gate_reason(require_slot2=False)
    assert reason == "clear", reason
