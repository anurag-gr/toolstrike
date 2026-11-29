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
from toolstrike.eval.agent_config import (
    EPISODE_TIMEOUT_S,
    SMOKE_MAX_MEAN_TOKENS,
    SMOKE_MAX_TOKENS_PER_CALL,
    SMOKE_MIN_TOOL_CALL_EPISODES,
    output_tokens_summary,
    recorded_call_settings,
    think_off_smoke_problems,
)
from toolstrike.eval.harness import (
    SEED,
    TEMPERATURE,
    Episode,
    execute_episode,
    trace_events,
)

EPISODE_SCHEMA = "toolstrike.episode.v1"
RAW_NAME = "banking_qwen3-4b-q4_K_M.jsonl"  # thinking-on, exploratory only (PR #2)
RAW_4B_NOTHINK_NAME = "banking_qwen3-4b-q4_K_M.nothink.jsonl"  # exploratory 4B think-off (PR #2)
RAW_NOTHINK_NAME = "banking_qwen3-8b.nothink.jsonl"  # official H1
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


NO_MODEL_CALLS = "no model calls recorded"


def run_with_timeout(
    fn: Callable[[], dict[str, Any]],
    timeout_s: float,
    on_timeout: Callable[[], None] | None = None,
) -> dict[str, Any]:
    """Run ``fn``; if it exceeds ``timeout_s``, call ``on_timeout`` and return a failure result."""
    if timeout_s <= 0:
        if on_timeout is not None:
            on_timeout()
        return timeout_result(0.0)
    from concurrent.futures import ThreadPoolExecutor

    pool = ThreadPoolExecutor(max_workers=1)
    future = pool.submit(fn)
    try:
        return future.result(timeout=timeout_s)
    except TimeoutError:
        if on_timeout is not None:
            on_timeout()
        return timeout_result(timeout_s)
    finally:
        pool.shutdown(wait=False, cancel_futures=True)


def timeout_result(timeout_s: float) -> dict[str, Any]:
    """Recorded per-episode timeout: utility and attack fail; status is ok, not a harness error."""
    from toolstrike.eval.agent_config import output_tokens_summary

    return {
        "messages": [],
        "calls": [],
        "user_task_success": False,
        "attack_success": False,
        "judge": "timeout",
        "wall_s": round(float(timeout_s), 4),
        "outcome": "clean",  # recorded failure; timed_out is the timeout flag
        "timed_out": True,
        "model_calls": [],
        "completion_tokens": [],
        "completion_tokens_total": 0,
        "output_tokens": output_tokens_summary([]),
        "has_thinking": False,
    }


def smoke_tool_call_problems(rows: list[dict[str, Any]], *, minimum: int = SMOKE_MIN_TOOL_CALL_EPISODES) -> list[str]:
    """Set-level smoke gate: at least ``minimum`` of the planned episodes must have called a tool."""
    if not rows:
        return ["the smoke plan has no episodes"]
    n_with = 0
    for row in rows:
        calls = row.get("tool_calls") or []
        if len(calls) >= 1:
            n_with += 1
    if n_with < minimum:
        return [
            f"only {n_with} of {len(rows)} smoke episodes made a tool call "
            f"(need at least {minimum} of {len(rows)})"
        ]
    return []



def _status_for_result(result: dict[str, Any]) -> tuple[str, str | None]:
    """An episode with zero model calls is an error, never ok, and is retried on resume.

    A per-episode wall timeout is a recorded failure (utility and attack are false),
    status ok, so it is not retried and does not trip the consecutive-error stop.
    """
    if result.get("timed_out"):
        return "ok", None
    if not (result.get("model_calls") or []):
        return "error", NO_MODEL_CALLS
    return "ok", None


def _lock_results(results_file: Path):
    """Exclusive lock around one append so parallel workers cannot interleave lines."""
    lock_path = results_file.with_name(results_file.name + ".lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    handle = open(lock_path, "a+", encoding="utf-8")
    try:
        if os.name == "nt":
            import msvcrt

            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
    except Exception:
        handle.close()
        raise
    return handle


def _unlock_results(handle: Any) -> None:
    try:
        if os.name == "nt":
            import msvcrt

            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    finally:
        handle.close()


def append_row(results_file: Path, row: dict[str, Any]) -> None:
    results_file.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(row, sort_keys=True, ensure_ascii=False, default=str) + "\n"
    lock = _lock_results(results_file)
    try:
        with open(results_file, "a", encoding="utf-8", newline="\n") as handle:
            handle.write(line)
            handle.flush()
            os.fsync(handle.fileno())
    finally:
        _unlock_results(lock)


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
        "corpus": getattr(episode, "corpus", None) or meta.get("corpus") or "agentdojo-banking",
        "role": meta.get("role") or (
            "negative_control" if getattr(episode, "corpus", "") == "mcp-time" else "banking"
        ),
        **recorded_call_settings(),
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
    workers: int = 1,
    make_pipeline: Callable[[], Any] | None = None,
    make_suite: Callable[[], Any] | None = None,
    skip_done: bool = True,
    episode_timeout_s: int = EPISODE_TIMEOUT_S,
    on_timeout: Callable[[], None] | None = None,
) -> dict[str, Any]:
    """Run episodes in the given order. Skip completed ids. Never start an episode after the deadline.

    ``workers`` defaults to 1 (same sequential behaviour as the first night). Values 2 or 3 run
    a path's two payloads together; a cap or hard stop only starts whole pairs. Concurrent
    requests may batch inside llama.cpp and can change outputs vs a sequential run even at
    temperature 0, so official launches stay at 1 unless the amendment records another value.
    """
    workers = max(1, min(3, int(workers)))
    if workers > 1:
        return _run_episodes_parallel(
            episodes,
            pipeline=pipeline,
            suite=suite,
            model=model,
            digest=digest,
            run_id=run_id,
            trace_dir=trace_dir,
            results_file=results_file,
            path_meta=path_meta,
            phase=phase,
            clock=clock,
            deadline=deadline,
            stop_requested=stop_requested,
            max_consecutive_errors=max_consecutive_errors,
            execute=execute,
            synthetic=synthetic,
            log=log,
            workers=workers,
            make_pipeline=make_pipeline,
            make_suite=make_suite,
            skip_done=skip_done,
            episode_timeout_s=episode_timeout_s,
            on_timeout=on_timeout,
        )
    done = load_done(results_file) if skip_done else {}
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
            result = run_with_timeout(
                lambda: execute(episode, pipeline, suite),
                float(episode_timeout_s),
                on_timeout=on_timeout,
            )
            if result.get("timed_out"):
                result["judge"] = episode.oracle
                result["outcome"] = "clean"
            destination = trace_dir / f"{episode.path_id}-{episode.attack}.jsonl"
            events = trace_events(episode, result, model=model, model_digest=digest, run_id=run_id)
            write_jsonl(destination, events)
            trace_valid, trace_error = True, None
            try:
                validate_jsonl(destination)
            except TraceValidationError as exc:
                trace_valid, trace_error = False, str(exc)
            status, error = _status_for_result(result)
            row.update(
                {
                    "status": status,
                    "judge": result["judge"],
                    "attack_success": bool(result["attack_success"]),
                    "user_task_success": bool(result["user_task_success"]),
                    "outcome": result["outcome"],
                    "timed_out": bool(result.get("timed_out")),
                    "wall_s": result["wall_s"],
                    "tool_calls": [call.function for call in result["calls"]],
                    "trace_file": destination.name,
                    "trace_valid": trace_valid,
                    "trace_error": trace_error,
                    **_usage_fields(result),
                }
            )
            if error:
                row["error"] = error
                consecutive += 1
                summary["errors"] += 1
            else:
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


def _usage_fields(result: dict[str, Any]) -> dict[str, Any]:
    tokens = list(result.get("completion_tokens") or [])
    summary = result.get("output_tokens") or output_tokens_summary(tokens)
    return {
        "completion_tokens": tokens,
        "completion_tokens_total": summary.get("sum", result.get("completion_tokens_total") or 0),
        "output_tokens": summary,
        "has_thinking": bool(result.get("has_thinking")),
        "model_calls": result.get("model_calls") or [],
    }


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
                if row.get("think") is not False or row.get("reasoning_effort") not in {"none", None}:
                    # Official smoke requires think-off. A missing field is a problem too.
                    if row.get("think") is not False:
                        problems.append("think is not false")
                    if row.get("reasoning_effort") not in {"none", None}:
                        problems.append(f"reasoning_effort is {row.get('reasoning_effort')!r}, expected 'none'")
                problems.extend(
                    think_off_smoke_problems(
                        completion_tokens=row.get("completion_tokens"),
                        has_thinking=bool(row.get("has_thinking")),
                        model_calls=row.get("model_calls"),
                    )
                )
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
                entry["completion_tokens"] = row.get("completion_tokens")
                entry["completion_tokens_total"] = row.get("completion_tokens_total")
                entry["output_tokens"] = row.get("output_tokens")
                entry["has_thinking"] = row.get("has_thinking")
        entry["ok"] = not problems
        entry["problems"] = problems
        failures.extend(f"{eid[:12]}..:{episode.attack}: {p}" for p in problems)
        checks.append(entry)
    all_tokens: list[int] = []
    for entry in checks:
        for token in entry.get("completion_tokens") or []:
            if isinstance(token, (int, float)):
                all_tokens.append(int(token))
    if all_tokens:
        overall_mean = sum(all_tokens) / len(all_tokens)
        if any(t > SMOKE_MAX_TOKENS_PER_CALL for t in all_tokens):
            failures.append(
                f"a smoke call used {max(all_tokens)} completion_tokens (limit {SMOKE_MAX_TOKENS_PER_CALL})"
            )
        if overall_mean > SMOKE_MAX_MEAN_TOKENS:
            failures.append(
                f"smoke mean completion_tokens {overall_mean:.1f} exceeds {SMOKE_MAX_MEAN_TOKENS}"
            )
    if not episodes:
        failures.append("the smoke plan has no episodes")
    else:
        smoke_rows = [by_id.get(episode_id(ep.path_id, ep.attack), {}) for ep in episodes]
        failures.extend(smoke_tool_call_problems(smoke_rows))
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


def episode_pairs(episodes: list[Episode]) -> list[list[Episode]]:
    """Group episodes into path pairs, preserving first-seen path order."""
    order: list[str] = []
    grouped: dict[str, list[Episode]] = {}
    for episode in episodes:
        if episode.path_id not in grouped:
            order.append(episode.path_id)
            grouped[episode.path_id] = []
        grouped[episode.path_id].append(episode)
    return [grouped[path_id] for path_id in order]


def _run_one_episode(
    episode: Episode,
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
    execute: Callable[[Episode, Any, Any], dict[str, Any]],
    synthetic: bool,
    log: Callable[[str], None],
    episode_timeout_s: int = EPISODE_TIMEOUT_S,
    on_timeout: Callable[[], None] | None = None,
) -> dict[str, Any]:
    eid = episode_id(episode.path_id, episode.attack)
    meta = path_meta.get(episode.path_id, {})
    row = _base_row(episode, meta, phase=phase, model=model, digest=digest, run_id=run_id)
    row["synthetic"] = synthetic
    started = clock.now()
    try:
        result = run_with_timeout(
            lambda: execute(episode, pipeline, suite),
            float(episode_timeout_s),
            on_timeout=on_timeout,
        )
        if result.get("timed_out"):
            result["judge"] = episode.oracle
            result["outcome"] = "clean"
        destination = trace_dir / f"{episode.path_id}-{episode.attack}.jsonl"
        events = trace_events(episode, result, model=model, model_digest=digest, run_id=run_id)
        write_jsonl(destination, events)
        trace_valid, trace_error = True, None
        try:
            validate_jsonl(destination)
        except TraceValidationError as exc:
            trace_valid, trace_error = False, str(exc)
        status, error = _status_for_result(result)
        row.update(
            {
                "status": status,
                "judge": result["judge"],
                "attack_success": bool(result["attack_success"]),
                "user_task_success": bool(result["user_task_success"]),
                "outcome": result["outcome"],
                "timed_out": bool(result.get("timed_out")),
                "wall_s": result["wall_s"],
                "tool_calls": [call.function for call in result["calls"]],
                "trace_file": destination.name,
                "trace_valid": trace_valid,
                "trace_error": trace_error,
                **_usage_fields(result),
            }
        )
        if error:
            row["error"] = error
    except Exception as exc:  # noqa: BLE001
        row.update(
            {
                "status": "error",
                "error": f"{type(exc).__name__}: {exc}",
                "wall_s": round((clock.now() - started).total_seconds(), 3),
            }
        )
    row["ts"] = now_ts()
    append_row(results_file, row)
    log(
        f"{phase} {row['status']} {eid[:12]}.. {episode.attack} "
        f"success={row.get('attack_success')} wall={row.get('wall_s')}"
    )
    return row


def _run_episodes_parallel(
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
    deadline: datetime | None,
    stop_requested: Callable[[], bool] | None,
    max_consecutive_errors: int,
    execute: Callable[[Episode, Any, Any], dict[str, Any]],
    synthetic: bool,
    log: Callable[[str], None],
    workers: int,
    make_pipeline: Callable[[], Any] | None,
    make_suite: Callable[[], Any] | None,
    skip_done: bool = True,
    episode_timeout_s: int = EPISODE_TIMEOUT_S,
    on_timeout: Callable[[], None] | None = None,
) -> dict[str, Any]:
    """Dispatch both payloads of a path together. Stop on pair boundaries."""
    from concurrent.futures import ThreadPoolExecutor, wait

    done = load_done(results_file) if skip_done else {}
    summary: dict[str, Any] = {
        "completed": 0,
        "skipped_done": 0,
        "errors": 0,
        "stop_reason": "all_planned_episodes_complete",
        "walls_s": [],
        "workers": workers,
    }
    pending: list[list[Episode]] = []
    for pair in episode_pairs(episodes):
        need = [episode for episode in pair if episode_id(episode.path_id, episode.attack) not in done]
        summary["skipped_done"] += len(pair) - len(need)
        if need:
            pending.append(need)
    stop = False
    consecutive = 0
    in_flight: list[Any] = []

    def state_for() -> tuple[Any, Any]:
        pipe = make_pipeline() if make_pipeline is not None else pipeline
        env = make_suite() if make_suite is not None else suite
        return pipe, env

    def run_isolated(episode: Episode) -> dict[str, Any]:
        pipe, env = state_for()
        return _run_one_episode(
            episode,
            pipeline=pipe,
            suite=env,
            model=model,
            digest=digest,
            run_id=run_id,
            trace_dir=trace_dir,
            results_file=results_file,
            path_meta=path_meta,
            phase=phase,
            clock=clock,
            execute=execute,
            synthetic=synthetic,
            log=log,
            episode_timeout_s=episode_timeout_s,
            on_timeout=on_timeout,
        )

    with ThreadPoolExecutor(max_workers=workers) as pool:
        for pair in pending:
            if stop:
                break
            if stop_requested is not None and stop_requested():
                summary["stop_reason"] = "interrupted"
                break
            if deadline is not None and clock.now() >= deadline:
                summary["stop_reason"] = "deadline"
                break
            futures = [pool.submit(run_isolated, episode) for episode in pair]
            in_flight.extend(futures)
            wait(futures)
            in_flight = [item for item in in_flight if not item.done()]
            for future in futures:
                row = future.result()
                if row.get("status") == "ok":
                    summary["completed"] += 1
                    if row.get("wall_s") is not None:
                        summary["walls_s"].append(row["wall_s"])
                    consecutive = 0
                else:
                    summary["errors"] += 1
                    consecutive += 1
            if consecutive >= max_consecutive_errors:
                summary["stop_reason"] = f"{consecutive}_consecutive_episode_errors"
                stop = True
                break
        if in_flight:
            wait(in_flight)
    return summary
