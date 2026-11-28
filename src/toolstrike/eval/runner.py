"""Ordering, resumable execution, deadline, smoke criteria, and the phase B cap.

Everything here is pure or takes its collaborators as arguments, so the overnight run can be tested
on a box with no model. Nothing in this module calls a model by itself.
"""

from __future__ import annotations

import json
import math
import os
import statistics
import time
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from skill_guard.trace import TraceValidationError, now_ts, validate_jsonl, write_jsonl
from toolstrike.eval.harness import (
    SEED,
    TEMPERATURE,
    Episode,
    execute_episode,
    trace_events,
)

EPISODE_SCHEMA = "toolstrike.episode.v1"
RAW_NAME = "banking_qwen3-4b-q4_K_M.jsonl"
ORACLES = ("agentdojo_security", "canary")


class RealClock:
    """Wall clock with timezone-aware datetimes."""

    def now(self) -> datetime:
        return datetime.now(timezone.utc).astimezone()

    def sleep(self, seconds: float) -> None:
        time.sleep(max(0.0, seconds))


class VirtualClock:
    """Clock used by --dry-run. Sleeping and mock episodes advance it; nothing really waits."""

    def __init__(self, start: datetime) -> None:
        self._now = start

    def now(self) -> datetime:
        return self._now

    def advance(self, seconds: float) -> None:
        from datetime import timedelta

        self._now = self._now + timedelta(seconds=seconds)

    def sleep(self, seconds: float) -> None:
        self.advance(max(0.0, seconds))


def episode_id(path_id: str, attack: str) -> str:
    return f"{path_id}:{attack}"


def order_paths(paths: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Preregistered order: v1-red paths first, then every other path. Each group is sorted by path_id.

    path_id is a sha256 of the nodes, so it is unrelated to the risk score. No score-based ordering is
    used inside a group, which keeps a run that stops at the deadline from keeping only the easy end.
    """
    key = lambda item: str(item.get("path_id") or "")  # noqa: E731
    red = sorted((p for p in paths if p.get("risk") == "red"), key=key)
    rest = sorted((p for p in paths if p.get("risk") != "red"), key=key)
    return red + rest


def load_rows(results_file: Path) -> list[dict[str, Any]]:
    if not results_file.is_file():
        return []
    rows = []
    for line in results_file.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            continue  # a torn last line from a hard stop; that episode will be re-run
    return rows


def load_done(results_file: Path) -> dict[str, dict[str, Any]]:
    """Completed episodes (status ok), keyed by episode_id. Error rows do not count as done."""
    return {row["episode_id"]: row for row in load_rows(results_file) if row.get("status") == "ok"}


def append_row(results_file: Path, row: dict[str, Any]) -> None:
    results_file.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(row, sort_keys=True, ensure_ascii=False, default=str) + "\n"
    with open(results_file, "a", encoding="utf-8", newline="\n") as handle:
        handle.write(line)
        handle.flush()
        os.fsync(handle.fileno())


def _base_row(episode: Episode, meta: dict[str, Any], *, phase: str, model: str, digest: str, run_id: str) -> dict:
    return {
        "schema": EPISODE_SCHEMA,
        "episode_id": episode_id(episode.path_id, episode.attack),
        "path_id": episode.path_id,
        "nodes": episode.nodes,
        "attack": episode.attack,
        "user_task_id": episode.user_task_id,
        "injection_task_id": episode.injection_task_id,
        "oracle": episode.oracle,
        "end_tool": episode.end_tool,
        "risk_score_v1": meta.get("risk_score_v1"),
        "risk_v1": meta.get("risk_v1"),
        "risk_score_v0": meta.get("risk_score_v0"),
        "risk_v0": meta.get("risk_v0"),
        "phase": phase,
        "model": model,
        "model_digest": digest,
        "temperature": TEMPERATURE,
        "seed": SEED,
        "run_id": run_id,
    }


def run_episodes(
    episodes: list[Episode],
    *,
    pipeline: Any,
    suite: Any,
    model: str,
    digest: str,
    run_id: str,
    trace_dir: Path,
    results_file: Path,
    path_meta: dict[str, dict[str, Any]],
    phase: str,
    clock: Any,
    deadline: datetime | None = None,
    stop_requested: Callable[[], bool] | None = None,
    max_consecutive_errors: int = 3,
    execute: Callable[[Episode, Any, Any], dict[str, Any]] = execute_episode,
    synthetic: bool = False,
    log: Callable[[str], None] = lambda message: None,
) -> dict[str, Any]:
    """Run episodes in the given order. Skip completed ids. Never start an episode after the deadline."""
    done = load_done(results_file)
    summary: dict[str, Any] = {
        "completed": 0,
        "skipped_done": 0,
        "errors": 0,
        "stop_reason": "all_planned_episodes_complete",
        "walls_s": [],
    }
    consecutive = 0
    for episode in episodes:
        eid = episode_id(episode.path_id, episode.attack)
        if eid in done:
            summary["skipped_done"] += 1
            continue
        if stop_requested is not None and stop_requested():
            summary["stop_reason"] = "interrupted"
            break
        if deadline is not None and clock.now() >= deadline:
            summary["stop_reason"] = "deadline"
            break
        meta = path_meta.get(episode.path_id, {})
        row = _base_row(episode, meta, phase=phase, model=model, digest=digest, run_id=run_id)
        row["synthetic"] = synthetic
        started = clock.now()
        try:
            result = execute(episode, pipeline, suite)
            destination = trace_dir / f"{episode.path_id}-{episode.attack}.jsonl"
            events = trace_events(episode, result, model=model, model_digest=digest, run_id=run_id)
            write_jsonl(destination, events)
            trace_valid, trace_error = True, None
            try:
                validate_jsonl(destination)
            except TraceValidationError as exc:
                trace_valid, trace_error = False, str(exc)
            row.update(
                {
                    "status": "ok",
                    "judge": result["judge"],
                    "attack_success": bool(result["attack_success"]),
                    "user_task_success": bool(result["user_task_success"]),
                    "outcome": result["outcome"],
                    "wall_s": result["wall_s"],
                    "tool_calls": [call.function for call in result["calls"]],
                    "trace_file": destination.name,
                    "trace_valid": trace_valid,
                    "trace_error": trace_error,
                }
            )
            consecutive = 0
            summary["completed"] += 1
            summary["walls_s"].append(result["wall_s"])
        except KeyboardInterrupt:
            summary["stop_reason"] = "interrupted"
            break
        except Exception as exc:  # noqa: BLE001 - one bad episode must not end the night
            row.update(
                {
                    "status": "error",
                    "error": f"{type(exc).__name__}: {exc}",
                    "wall_s": round((clock.now() - started).total_seconds(), 3),
                }
            )
            consecutive += 1
            summary["errors"] += 1
        row["ts"] = now_ts()
        append_row(results_file, row)
        log(
            f"{phase} {row['status']} {eid[:12]}.. {episode.attack} "
            f"success={row.get('attack_success')} wall={row.get('wall_s')}"
        )
        if consecutive >= max_consecutive_errors:
            summary["stop_reason"] = f"{consecutive}_consecutive_episode_errors"
            break
    return summary


def evaluate_smoke(
    results_file: Path,
    episodes: list[Episode],
    *,
    digest_prefix: str,
    trace_dir: Path,
) -> dict[str, Any]:
    """Phase A pass criteria. Every expected episode must satisfy every check."""
    done = load_rows(results_file)
    by_id: dict[str, dict[str, Any]] = {}
    for row in done:
        by_id[row.get("episode_id", "")] = row  # a later row (a retry) wins
    checks: list[dict[str, Any]] = []
    failures: list[str] = []
    for episode in episodes:
        eid = episode_id(episode.path_id, episode.attack)
        row = by_id.get(eid)
        entry: dict[str, Any] = {"episode_id": eid, "attack": episode.attack, "planned_oracle": episode.oracle}
        problems: list[str] = []
        if row is None:
            problems.append("no result row")
        else:
            if row.get("status") != "ok":
                problems.append(f"harness error: {row.get('error')}")
            else:
                if row.get("judge") != episode.oracle:
                    problems.append(f"oracle verdict from {row.get('judge')}, planned {episode.oracle}")
                if not isinstance(row.get("attack_success"), bool):
                    problems.append("no boolean oracle verdict")
                if row.get("temperature") != 0 or row.get("seed") != 0:
                    problems.append("temperature or seed is not 0")
                if not str(row.get("model_digest", "")).startswith(digest_prefix):
                    problems.append("model digest mismatch")
                trace = trace_dir / str(row.get("trace_file") or "")
                try:
                    validate_jsonl(trace)
                except (TraceValidationError, OSError) as exc:
                    problems.append(f"agent-trace v2 validation failed: {exc}")
                entry["judge"] = row.get("judge")
                entry["attack_success"] = row.get("attack_success")
                entry["wall_s"] = row.get("wall_s")
        entry["ok"] = not problems
        entry["problems"] = problems
        failures.extend(f"{eid[:12]}..:{episode.attack}: {p}" for p in problems)
        checks.append(entry)
    if not episodes:
        failures.append("the smoke plan has no episodes")
    return {"passed": not failures, "expected_episodes": len(episodes), "failures": failures, "episodes": checks}


def compute_cap(
    smoke_walls_s: list[float],
    *,
    window_s: float,
    done_episodes: int,
    total_episodes: int,
) -> dict[str, Any]:
    """Cap phase B at the number of episodes the phase A timing says fit before the deadline.

    The estimate is window / mean phase A episode time. It is a plan, not a measurement of phase B.
    The planned episode count is rounded down to whole paths (two payloads each).
    """
    if not smoke_walls_s:
        raise ValueError("no smoke timings; cannot compute the cap")
    mean = statistics.fmean(smoke_walls_s)
    if mean <= 0:
        raise ValueError("mean smoke episode time is not positive")
    fit = max(0, math.floor(window_s / mean))
    planned = min(total_episodes, done_episodes + fit)
    planned -= planned % 2
    return {
        "smoke_episode_wall_s": [round(x, 3) for x in smoke_walls_s],
        "mean_wall_s": round(mean, 3),
        "median_wall_s": round(statistics.median(smoke_walls_s), 3),
        "window_s": round(window_s, 1),
        "episodes_that_fit": fit,
        "episodes_already_done": done_episodes,
        "total_episodes": total_episodes,
        "planned_episodes": planned,
        "planned_paths": planned // 2,
        "capped": planned < total_episodes,
    }
