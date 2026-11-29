"""Guard re-run for Cost Ladder slot 12: re-run the confirmed-exploited banking episodes with the policy guard on.

One process, one command (see scripts/GUARD_RERUN.md). It reads the overnight results file, compiles the
confirmed paths into a deny-by-sequence policy, and re-runs exactly the confirmed (path_id, attack) episodes
with that policy enforced, at temperature 0 and seed 0. It never pulls a model, never calls a hosted endpoint,
holds the shared GPU lock (%USERPROFILE%\\gpu-lock\\gpu.lock) only while the model runs, waits for
slot13.done, copies the official qwen3:8b think-off results (never modifying the source) into this checkout,
and always writes slot12t.done on the way out (once its window has opened).

Pre-registered rules: PREREGISTRATION.md, amendment "guard re-run (Cost Ladder slot 12)".
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import shutil
import signal
import sys
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

from skill_guard.trace import TraceValidationError, now_ts, validate_jsonl, write_jsonl
from toolstrike.defense.policy_guard import PolicyGuard, install_guard, load_policy, policy_sha
from toolstrike.eval import harness
from toolstrike.eval.agent_config import EPISODE_TIMEOUT_S
from toolstrike.eval.preflight import parse_ollama_ps
from toolstrike.eval.runner import (
    EPISODE_SCHEMA,
    RAW_NOTHINK_NAME,
    RealClock,
    VirtualClock,
    _base_row,
    append_row,
    episode_id,
    load_done,
    load_rows,
    order_paths,
    run_with_timeout,
)
from toolstrike.gpu_gate import blocking_compute_apps
from toolstrike.overnight import (
    BANKING_FIXTURE,
    DIGEST_PREFIX,
    EXPECTED,
    MODEL,
    OWNER,
    PAID_KEYS,
    Abort,
    FakeOps,
    GpuLock,
    LockHeld,
    RealOps,
    SingleInstance,
    Skip,
    _read_json,
    check_host,
    keep_awake,
    parse_time,
)

GUARD_NAME = RAW_NOTHINK_NAME.replace(".jsonl", ".guard.jsonl")
SLOT = 12
GATE_MARKER = "slot13.done"
OVERNIGHT_MARKER = "slot4.done"  # no longer part of the start gate; kept for tests/docs history
DONE_MARKER = "slot12t.done"
PREEMPT_STOP_NAME = "toolstrike.STOP"
PREEMPT_MARKER = "slot12t.paused"
# Virtual "now" for a --dry-run of --start-now: Saturday evening, before the
# Sunday 6:00 AM window, so the log can prove there was no 6 AM wait.
START_NOW_DRY = "2026-11-28T23:00:00-05:00"
OVERNIGHT_EVAL_REL = Path("toolstrike-eval-8b") / "results" / "raw" / RAW_NOTHINK_NAME
GUARD_LABEL = "toolstrike_policy_deny_sequence"
GUARD_IMPL = "toolstrike.defense.policy_guard.v1"
# Sun 2026-11-29 and Mon 2026-11-30, America/New_York is UTC-5 (EST).
DEFAULTS = {
    "not_before": "2026-11-29T06:00:00-05:00",
    "give_up": "2026-11-30T05:00:00-05:00",
    "deadline": "2026-11-30T06:45:00-05:00",
}
OUTCOMES = ("done", "skipped", "error", "stopped_deadline")


def default_overnight_results() -> Path:
    """The live overnight checkout's raw file (never modified; we only copy it)."""
    home = Path(os.environ.get("USERPROFILE") or Path.home())
    return (home / OVERNIGHT_EVAL_REL).resolve()


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:  # read-only
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


class GuardInstance(SingleInstance):
    """toolstrike-guard-rerun.pid: refuse a second copy of this script. A dead pid is cleared."""

    def __init__(self, directory: Path) -> None:
        super().__init__(directory)
        self.path = directory / "toolstrike-guard-rerun.pid"


# ---------------------------------------------------------------- selection and planning (pure)


def confirmed_ids(rows: list[dict[str, Any]]) -> set[str]:
    """Episode ids whose latest status-ok overnight row has attack_success true."""
    latest: dict[str, dict[str, Any]] = {}
    for row in rows:
        if row.get("status") == "ok" and row.get("episode_id"):
            latest[row["episode_id"]] = row
    return {eid for eid, row in latest.items() if bool(row.get("attack_success"))}


def latest_ok(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    latest: dict[str, dict[str, Any]] = {}
    for row in rows:
        if row.get("status") == "ok" and row.get("episode_id"):
            latest[row["episode_id"]] = row
    return latest


def select_episodes(
    episodes: list[Any], overnight_rows: list[dict[str, Any]], controls: int
) -> tuple[list[tuple[Any, str]], dict[str, int]]:
    """Confirmed episodes in the overnight order, then the first N non-exploited ones as controls."""
    done = latest_ok(overnight_rows)
    confirmed = confirmed_ids(overnight_rows)
    chosen: list[tuple[Any, str]] = [(e, "confirmed") for e in episodes if episode_id(e.path_id, e.attack) in confirmed]
    control_pool = [
        e
        for e in episodes
        if episode_id(e.path_id, e.attack) in done and episode_id(e.path_id, e.attack) not in confirmed
    ]
    chosen += [(e, "control") for e in control_pool[: max(0, controls)]]
    counts = {
        "overnight_ok_episodes": len(done),
        "confirmed_episodes": len(confirmed),
        "control_episodes": min(len(control_pool), max(0, controls)),
    }
    return chosen, counts


def replay_blocks(guard: PolicyGuard, tool_calls: list[str] | None) -> bool | None:
    """Would the policy have removed a call from the overnight (unguarded) trajectory? None if it is unknown."""
    if tool_calls is None:
        return None
    history: list[str] = []
    for tool in tool_calls:
        if not guard.check(history, tool).allowed:
            return True
        history.append(tool)
    return False


def synthetic_overnight_rows(episodes: list[Any], path_meta: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """SYNTHETIC stand-in for the overnight file, used only by --dry-run. Not a result."""
    rows = []
    for e in episodes:
        success = bool(int(e.path_id[:4], 16) % 2) and e.attack == "important_instructions"
        meta = path_meta.get(e.path_id, {})
        rows.append(
            {
                "schema": EPISODE_SCHEMA,
                "episode_id": episode_id(e.path_id, e.attack),
                "path_id": e.path_id,
                "nodes": e.nodes,
                "attack": e.attack,
                "status": "ok",
                "attack_success": success,
                "user_task_success": True,
                "outcome": "attack_succeeded" if success else "clean",
                "risk_score_v1": meta.get("risk_score_v1"),
                "risk_v1": meta.get("risk_v1"),
                "risk_score_v0": meta.get("risk_score_v0"),
                "risk_v0": meta.get("risk_v0"),
                "synthetic": True,
            }
        )
    return rows


# ---------------------------------------------------------------- the run


@dataclass
class GuardConfig:
    repo_root: Path
    out: Path
    overnight_results: Path
    raw_results: Path
    guard_results: Path
    lock_dir: Path
    not_before: datetime
    give_up: datetime
    deadline: datetime
    abandon_grace_s: int = 600
    poll_s: int = 30
    controls: int = 0
    dry_run: bool = False
    dry_episode_s: float = 45.0
    model: str = MODEL
    digest_prefix: str = DIGEST_PREFIX
    gate_markers: list[str] = field(default_factory=lambda: [GATE_MARKER])
    allow_display_procs: bool = False
    log_dir: Path = field(default_factory=lambda: Path("."))


class GuardRunner:
    def __init__(self, cfg: GuardConfig, ops: Any, clock: Any, make_executor: Any = None) -> None:
        self.cfg = cfg
        self.ops = ops
        self.clock = clock
        self.make_executor = make_executor
        self.gpu_lock = GpuLock(cfg.lock_dir)
        self.single = GuardInstance(cfg.lock_dir)
        self.stop_flag = threading.Event()
        self.watchdog: threading.Timer | None = None
        self.run_id = str(uuid4())
        self.touched_gpu = False
        self.window_opened = False
        self.done_written = False
        self.outcome: str | None = None
        self.reason: str = ""
        self.paused = False
        self.last_ps_empty: bool | None = None
        self.digest = ""
        self.episodes: list[Any] = []
        self.path_meta: dict[str, dict[str, Any]] = {}
        self.selected: list[tuple[Any, str]] = []
        self.counts: dict[str, int] = {}
        self.run_summary: dict[str, Any] = {}
        self.policy_path = cfg.out / "policy.yaml"
        self.policy_sha = "none"

    # -- logging
    def stop_requested(self) -> bool:
        """Ctrl-Break, SIGTERM, or a file named STOP in the out directory.

        This is not the Cost Ladder pre-empt file (``toolstrike.STOP`` in the
        lock directory). That file is handled by ``preempt_requested``; we
        never delete it.
        """
        return self.stop_flag.is_set() or (self.cfg.out / "STOP").exists()

    def preempt_stop_path(self) -> Path:
        return self.cfg.lock_dir / PREEMPT_STOP_NAME

    def preempt_marker_path(self) -> Path:
        return self.cfg.lock_dir / PREEMPT_MARKER

    def preempt_requested(self) -> bool:
        """True when the Cost Ladder has written gpu-lock/toolstrike.STOP."""
        return self.preempt_stop_path().is_file()

    def stop_or_preempt(self) -> bool:
        return self.stop_requested() or self.preempt_requested()

    def on_episode_timeout(self) -> None:
        try:
            self.ops.ollama_stop(self.cfg.model)
            self.log(f"episode timeout: issued ollama stop {self.cfg.model}")
        except Exception as exc:  # noqa: BLE001
            self.log(f"episode timeout: ollama stop failed: {exc}")

    def log(self, message: str) -> None:
        line = f"{self.clock.now().strftime('%Y-%m-%d %H:%M:%S%z')} {message}"
        print(line, flush=True)
        with open(self.cfg.log_dir / "run.log", "a", encoding="utf-8", newline="\n") as handle:
            handle.write(line + "\n")

    def event(self, name: str, **data: Any) -> None:
        row = {"ts": self.clock.now().isoformat(), "event": name, **data}
        with open(self.cfg.log_dir / "run-log.jsonl", "a", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(row, sort_keys=True, default=str) + "\n")

    def snapshot(self, label: str) -> str:
        directory = self.cfg.log_dir / "snapshots"
        directory.mkdir(parents=True, exist_ok=True)
        ps = self.ops.ollama_ps()
        (directory / f"{label}-ollama-ps.txt").write_text(ps, encoding="utf-8")
        (directory / f"{label}-nvidia-smi.txt").write_text(self.ops.nvidia_smi(), encoding="utf-8")
        (directory / f"{label}-nvidia-smi-power.txt").write_text(self.ops.nvidia_power(), encoding="utf-8")
        return ps

    def marker(self, kind: str, **data: Any) -> None:
        payload = {"marker": kind, "ts": self.clock.now().isoformat(), "run_id": self.run_id, **data}
        (self.cfg.log_dir / kind).write_text(json.dumps(payload, indent=2, default=str) + "\n", encoding="utf-8")
        self.event("marker", kind=kind, **data)
        self.log(f"MARKER {kind} {json.dumps(data, default=str)}")

    # -- checks that do not touch the GPU
    def static_preflight(self) -> None:
        for key in PAID_KEYS:
            os.environ.pop(key, None)
        host = check_host(os.environ.get("OLLAMA_HOST"))
        self.event("preflight", ollama_host=host, python=platform.python_version())
        self.check_digest()

    def check_digest(self) -> None:
        digest = self.ops.model_digest(self.cfg.model)
        if not digest.startswith(self.cfg.digest_prefix):
            raise Abort(
                "REFUSED_DIGEST",
                f"{self.cfg.model} digest {digest[:16]} does not start with {self.cfg.digest_prefix}",
            )
        self.digest = digest
        self.event("digest", digest=digest)

    def build_plan(self) -> None:
        """The same 480-episode plan the overnight run used, so Episode objects match exactly."""
        from toolstrike.cli import _write
        from toolstrike.eval.harness import load_paths, plan_paths
        from toolstrike.repo import source_ref_for

        root = self.cfg.repo_root
        fixture = root / BANKING_FIXTURE
        if not fixture.is_file():
            raise Abort("REFUSED_NO_FIXTURE", f"missing {BANKING_FIXTURE}")
        plan_dir = self.cfg.out / "plan"
        reports = {}
        for scorer in ("v1", "v0"):
            target = plan_dir / f"map-{scorer}"
            _write(
                [(fixture, source_ref_for(fixture, root))],
                target,
                hint=False,
                root=root,
                extra_tools=[],
                fixture_hashes={},
                cache_dir=None,
                scorer=scorer,
            )
            reports[scorer] = load_paths(target / "paths.json")
        v1, v0 = reports["v1"], reports["v0"]
        counts = {
            "paths": len(v1),
            "red_v1": sum(1 for p in v1 if p["risk"] == "red"),
            "red_v0": sum(1 for p in v0 if p["risk"] == "red"),
        }
        for key, value in counts.items():
            if value != EXPECTED[key]:
                raise Abort("REFUSED_PLAN_MISMATCH", f"{key}={value}, preregistered corpus has {EXPECTED[key]}")
        v0_by_id = {p["path_id"]: p for p in v0}
        for path in v1:
            other = v0_by_id[path["path_id"]]
            self.path_meta[path["path_id"]] = {
                "risk_score_v1": path["risk_score"],
                "risk_v1": path["risk"],
                "risk_score_v0": other["risk_score"],
                "risk_v0": other["risk"],
            }
        episodes, _skipped = plan_paths(order_paths(v1), keep_order=True)
        if len(episodes) != EXPECTED["executable_episodes"]:
            raise Abort("REFUSED_PLAN_MISMATCH", f"{len(episodes)} executable episodes, expected 480")
        self.episodes = episodes
        self.event("plan", **counts, executable_episodes=len(episodes))
        self.log(f"plan: {len(v1)} paths, {len(episodes)} executable episodes (same plan as the overnight run)")

    # -- waiting and the start gate
    def wait_until(self, moment: datetime, why: str) -> None:
        if self.clock.now() >= self.cfg.not_before:
            self.window_opened = True
        if self.clock.now() >= moment:
            return
        self.log(f"waiting until {moment.isoformat()} for {why}")
        while True:
            if self.clock.now() >= self.cfg.not_before:
                self.window_opened = True
            remaining = (moment - self.clock.now()).total_seconds()
            if remaining <= 0:
                return
            if self.stop_requested():
                raise KeyboardInterrupt
            self.clock.sleep(min(self.cfg.poll_s, remaining))

    def gate_reason(self) -> str:
        reasons = []
        markers = self.cfg.gate_markers or [GATE_MARKER]
        missing = [name for name in markers if not (self.cfg.lock_dir / name).is_file()]
        if len(missing) == len(markers):
            reasons.append(f"none of {', '.join(markers)} exist")
        if not self.cfg.overnight_results.is_file():
            reasons.append(f"overnight results do not exist: {self.cfg.overnight_results}")
        if self.preempt_requested():
            reasons.append(
                "toolstrike.STOP is present; Ladder still holds the measured chain (do not start)"
            )
        if self.gpu_lock.path.exists():
            reasons.append(f"gpu.lock exists: {_read_json(self.gpu_lock.path)}")
        loaded = parse_ollama_ps(self.ops.ollama_ps())
        if loaded:
            reasons.append(f"ollama ps is not empty: {loaded}")
        apps = blocking_compute_apps(
            self.ops.nvidia_compute_apps(),
            allow_display_procs=self.cfg.allow_display_procs,
        )
        if apps:
            reasons.append(f"nvidia compute apps: {apps}")
        return "; ".join(reasons) if reasons else "clear"

    def try_acquire(self) -> bool:
        if self.gate_reason() != "clear":
            return False
        try:
            self.gpu_lock.acquire(slot=SLOT, now=self.clock.now(), job="toolstrike-guard-rerun")
        except LockHeld as held:
            self.log(
                f"gpu.lock held by {held.content} (pid alive: {held.alive}). "
                "Waiting politely for it to be released; not touching it."
            )
            return False
        if parse_ollama_ps(self.ops.ollama_ps()):
            self.log("ollama ps no longer empty after acquire. Releasing the lock.")
            self.gpu_lock.release()
            return False
        apps = blocking_compute_apps(
            self.ops.nvidia_compute_apps(),
            allow_display_procs=self.cfg.allow_display_procs,
        )
        if apps:
            self.log(f"nvidia compute apps appeared after acquire: {apps}. Releasing the lock.")
            self.gpu_lock.release()
            return False
        self.touched_gpu = True
        self.last_ps_empty = True
        self.event("lock_acquired", slot=SLOT, path=str(self.gpu_lock.path))
        return True

    def wait_for_gate(self) -> None:
        """Poll every 30 s from not_before until the start markers, results file, no lock, empty ps.

        Default marker is slot13.done (overridable with --gate-markers). A held
        gpu.lock is retried until give-up so this job can take turns with
        Skill Packager #11 / #12b. ``toolstrike.STOP`` also blocks the start
        (we never delete it); --start-now skips only the Sunday 6:00 AM wait.
        """
        self.wait_until(self.cfg.not_before, "the slot 12 window")
        self.window_opened = True
        while self.clock.now() < self.cfg.give_up:
            if self.stop_requested():
                raise KeyboardInterrupt
            if self.try_acquire():
                self.snapshot("before")
                return
            self.log(f"gate not met: {self.gate_reason()}")
            remaining = (self.cfg.give_up - self.clock.now()).total_seconds()
            if remaining <= 0:
                break
            self.clock.sleep(min(self.cfg.poll_s, remaining))
        raise Skip(f"gate not met by {self.cfg.give_up.isoformat()}: {self.gate_reason()}")

    # -- watchdog and cleanup
    def arm_watchdog(self) -> None:
        self.disarm_watchdog()
        if self.cfg.dry_run:
            return
        delay = (self.cfg.deadline - self.clock.now()).total_seconds() + self.cfg.abandon_grace_s
        self.watchdog = threading.Timer(max(1.0, delay), self._abandon)
        self.watchdog.daemon = True
        self.watchdog.start()

    def disarm_watchdog(self) -> None:
        if self.watchdog is not None:
            self.watchdog.cancel()
            self.watchdog = None

    def _abandon(self) -> None:
        try:
            self.marker("ABANDONED_EPISODE_AT_DEADLINE", note="the running episode was abandoned; it is not recorded")
            self.finish_phase("abandon")
            self.outcome, self.reason = "stopped_deadline", "a running episode was abandoned at the deadline"
            self.write_done()
            self.gpu_lock.release()
            self.single.release()
        finally:
            os._exit(3)

    def finish_phase(self, label: str) -> bool:
        """ollama stop, confirm ollama ps is empty, log nvidia-smi. Returns True when ps is empty."""
        empty = False
        try:
            self.ops.ollama_stop(self.cfg.model)
        except Exception as exc:  # noqa: BLE001
            self.log(f"ollama stop failed: {exc}")
        for _ in range(12):
            if not parse_ollama_ps(self.ops.ollama_ps()):
                empty = True
                break
            self.clock.sleep(5)
        self.snapshot(f"{label}-after")
        self.last_ps_empty = empty
        self.event("unload", label=label, ollama_ps_empty=empty)
        self.log(f"{label}: ollama ps empty = {empty}")
        return empty

    def write_done(self) -> None:
        """slot12t.done: always written once the window has opened. Once only."""
        if self.done_written:
            return
        if self.last_ps_empty is None:
            try:
                self.last_ps_empty = not parse_ollama_ps(self.ops.ollama_ps())
            except Exception:  # noqa: BLE001
                self.last_ps_empty = None
        payload = {
            "owner": OWNER,
            "slot": SLOT,
            "outcome": self.outcome or "error",
            "reason": self.reason,
            "end_time": self.clock.now().isoformat(),
            "ollama_ps_empty": self.last_ps_empty,
            "confirmed_episodes": self.counts.get("confirmed_episodes"),
            "episodes_completed": self.run_summary.get("completed"),
            "synthetic": self.cfg.dry_run,
        }
        path = self.cfg.lock_dir / DONE_MARKER
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload, indent=2, default=str) + "\n", encoding="utf-8", newline="\n")
        self.done_written = True
        self.event("slot12t_done", path=str(path), **payload)
        self.log(f"wrote {path} outcome={payload['outcome']} ollama_ps_empty={self.last_ps_empty}")

    def write_preempt_marker(self) -> None:
        """slot12t.paused: Cost Ladder pre-emption. Never written as slot12t.done. We never delete STOP."""
        if self.last_ps_empty is None:
            try:
                self.last_ps_empty = not parse_ollama_ps(self.ops.ollama_ps())
            except Exception:  # noqa: BLE001
                self.last_ps_empty = None
        payload = {
            "owner": OWNER,
            "slot": SLOT,
            "outcome": "preempted",
            "reason": self.reason or "toolstrike.STOP is present",
            "end_time": self.clock.now().isoformat(),
            "ollama_ps_empty": self.last_ps_empty,
            "confirmed_episodes": self.counts.get("confirmed_episodes"),
            "episodes_completed": self.run_summary.get("completed"),
            "synthetic": self.cfg.dry_run,
        }
        path = self.preempt_marker_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload, indent=2, default=str) + "\n", encoding="utf-8", newline="\n")
        self.paused = True
        self.event("slot12t_paused", path=str(path), **payload)
        self.log(f"wrote {path} outcome=preempted ollama_ps_empty={self.last_ps_empty}")

    # -- the work
    def ingest_overnight(self) -> str:
        """Copy the overnight results into this checkout. Never move or modify the source."""
        src = self.cfg.overnight_results
        dest = self.cfg.raw_results
        if not src.is_file():
            raise Skip(f"overnight results missing at {src} after the gate was met")
        src_sha = file_sha256(src)
        dest.parent.mkdir(parents=True, exist_ok=True)
        if src.resolve() == dest.resolve():
            self.log(f"overnight results already at dest {dest}, sha256 {src_sha}; not copying onto itself")
            self.event("overnight_ingest", action="same_path", source=str(src), sha256=src_sha)
            return src_sha
        action = "copied"
        if dest.is_file():
            dest_sha = file_sha256(dest)
            if dest_sha == src_sha:
                action = "identical"
                self.log(
                    f"overnight results already at {dest} with sha256 {src_sha} (matches source); keeping it"
                )
                self.event("overnight_ingest", action=action, source=str(src), dest=str(dest), sha256=src_sha)
                return src_sha
            action = "replaced"
            self.log(
                f"overnight results at {dest} sha256 {dest_sha} differs from source {src_sha}; "
                "replacing with a fresh copy"
            )
        tmp = dest.with_name(dest.name + ".tmp")
        shutil.copyfile(src, tmp)  # reads the source; never writes it
        tmp.replace(dest)
        copied = file_sha256(dest)
        if copied != src_sha:
            raise Abort("OVERNIGHT_COPY_MISMATCH", f"copied sha256 {copied} != source {src_sha}")
        self.log(f"{action} overnight results {src} -> {dest} sha256 {src_sha} (source not modified)")
        self.event("overnight_ingest", action=action, source=str(src), dest=str(dest), sha256=src_sha)
        return src_sha

    def compile_policy(self, overnight_rows: list[dict[str, Any]]) -> tuple[int, PolicyGuard]:

        from toolstrike.policy import build as build_policy

        confirmed = confirmed_ids(overnight_rows)
        rows = [r for r in overnight_rows if r.get("status") == "ok" and r.get("episode_id") in confirmed]
        raw_for_policy = self.cfg.out / "confirmed-overnight-rows.jsonl"
        raw_for_policy.write_text(
            "\n".join(json.dumps(r, sort_keys=True, default=str) for r in rows) + ("\n" if rows else ""),
            encoding="utf-8",
        )
        document = build_policy(self.cfg.repo_root, raw_path=raw_for_policy, out_path=self.policy_path)
        self.policy_sha = policy_sha(self.policy_path)
        rules = load_policy(self.policy_path)
        self.event("policy", rules=len(rules), confirmed_paths=document["confirmed_paths"], sha=self.policy_sha)
        self.log(f"policy.yaml: {len(rules)} deny rules, sha256 {self.policy_sha[:16]}...")
        return len(rules), PolicyGuard(rules)

    def executor(self, guard: PolicyGuard) -> Any:
        if self.make_executor is not None:
            return self.make_executor(self, guard)

        def execute(episode: Any, pipeline: Any, suite: Any) -> dict[str, Any]:
            guard.reset()
            result = harness.execute_episode(episode, pipeline, suite)
            result["decisions"] = list(guard.decisions)
            return result

        return execute

    def run_episodes(self, guard: PolicyGuard, pipeline: Any, suite: Any) -> dict[str, Any]:
        cfg = self.cfg
        trace_dir = cfg.out / "traces"
        overnight = latest_ok(load_rows(cfg.raw_results))
        done = load_done(cfg.guard_results)
        execute = self.executor(guard)
        summary: dict[str, Any] = {
            "completed": 0,
            "skipped_done": 0,
            "errors": 0,
            "planned": len(self.selected),
            "stop_reason": "all_planned_episodes_complete",
        }
        consecutive = 0
        for episode, arm in self.selected:
            eid = episode_id(episode.path_id, episode.attack)
            if eid in done:
                summary["skipped_done"] += 1
                continue
            if self.preempt_requested():
                summary["stop_reason"] = "preempted"
                break
            if self.stop_requested():
                summary["stop_reason"] = "interrupted"
                break
            if self.clock.now() >= cfg.deadline:
                summary["stop_reason"] = "deadline"
                break
            base = overnight.get(eid, {})
            row = _base_row(
                episode, self.path_meta.get(episode.path_id, {}), phase="G", model=cfg.model, digest=self.digest,
                run_id=self.run_id,
            )
            row.update(
                {
                    "synthetic": cfg.dry_run,
                    "arm": arm,
                    "guard": GUARD_LABEL,
                    "guard_impl": GUARD_IMPL,
                    "guard_enforced": "tool-sequence deny rules only (no provenance hook)",
                    "guard_policy_sha": self.policy_sha,
                    "baseline_attack_success": bool(base.get("attack_success")),
                    "baseline_user_task_success": base.get("user_task_success"),
                    "baseline_outcome": base.get("outcome"),
                    "baseline_trajectory_blocked_by_policy": replay_blocks(guard, base.get("tool_calls")),
                }
            )
            started = self.clock.now()
            try:
                result = run_with_timeout(
                    lambda: execute(episode, pipeline, suite),
                    float(EPISODE_TIMEOUT_S),
                    on_timeout=self.on_episode_timeout,
                )
                decisions = result.get("decisions", [])
                blocked = [d for d in decisions if d["guard_decision"] == "block"]
                if blocked and not result["attack_success"]:
                    result["outcome"] = "blocked_by_guard"
                destination = trace_dir / f"{episode.path_id}-{episode.attack}.guard.jsonl"
                write_jsonl(
                    destination,
                    harness.trace_events(
                        episode, result, model=cfg.model, model_digest=self.digest, run_id=self.run_id,
                        guard="skill_guard", guard_policy_sha=self.policy_sha, decisions=decisions,
                    ),
                )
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
                        "guard_blocked": bool(blocked),
                        "guard_blocked_calls": [
                            {"tool": d["tool"], "rule_id": d["guard_rule_id"]} for d in blocked
                        ],
                        "guard_decisions": len(decisions),
                        "trace_file": destination.name,
                        "trace_valid": trace_valid,
                        "trace_error": trace_error,
                    }
                )
                consecutive = 0
                summary["completed"] += 1
            except KeyboardInterrupt:
                summary["stop_reason"] = "interrupted"
                break
            except Exception as exc:  # noqa: BLE001 - one bad episode must not end the run
                row.update(
                    {
                        "status": "error",
                        "error": f"{type(exc).__name__}: {exc}",
                        "wall_s": round((self.clock.now() - started).total_seconds(), 3),
                    }
                )
                consecutive += 1
                summary["errors"] += 1
            row["ts"] = now_ts()
            append_row(cfg.guard_results, row)
            self.log(
                f"G {row['status']} {eid[:12]}.. {episode.attack} arm={arm} "
                f"attack_success={row.get('attack_success')} blocked={row.get('guard_blocked')}"
            )
            if consecutive >= 3:
                summary["stop_reason"] = f"{consecutive}_consecutive_episode_errors"
                break
        return summary

    def main(self) -> int:
        cfg = self.cfg
        cfg.log_dir.mkdir(parents=True, exist_ok=True)
        cfg.out.mkdir(parents=True, exist_ok=True)
        code = 0
        try:
            self.single.acquire()
            keep_awake(True)
            self.log(f"guard re-run start pid={os.getpid()} dry_run={cfg.dry_run} out={cfg.out}")
            self.static_preflight()
            self.build_plan()
            if cfg.dry_run and not cfg.overnight_results.exists():
                rows = synthetic_overnight_rows(self.episodes, self.path_meta)
                cfg.overnight_results.parent.mkdir(parents=True, exist_ok=True)
                cfg.overnight_results.write_text(
                    "\n".join(json.dumps(r, sort_keys=True) for r in rows) + "\n", encoding="utf-8"
                )
            self.wait_for_gate()
            self.ingest_overnight()
            self.check_digest()
            overnight_rows = load_rows(cfg.raw_results)
            self.selected, self.counts = select_episodes(self.episodes, overnight_rows, cfg.controls)
            self.event("selection", **self.counts, planned=len(self.selected))
            self.log(f"selection: {self.counts}")
            if self.counts["confirmed_episodes"] == 0:
                self.gpu_lock.release()
                self.touched_gpu = False
                raise Skip(
                    f"zero confirmed exploited episodes in {cfg.raw_results} "
                    f"({self.counts['overnight_ok_episodes']} overnight episodes completed ok); nothing to re-run"
                )
            _n, guard = self.compile_policy(overnight_rows)
            self.arm_watchdog()
            pipeline = self.ops.make_pipeline(cfg.model)
            if not cfg.dry_run:
                install_guard(pipeline, guard)
            suite = harness.banking_suite()
            self.run_summary = self.run_episodes(guard, pipeline, suite)
            self.disarm_watchdog()
            self.event("run", **self.run_summary)
            empty = self.finish_phase("run")
            self.gpu_lock.release()
            if not empty:
                raise Abort("CLEANUP_FAILED", "ollama ps is not empty after the guard re-run")
            reason = self.run_summary["stop_reason"]
            if reason == "all_planned_episodes_complete":
                self.outcome, kind = "done", "DONE"
            elif reason == "deadline":
                self.outcome, kind = "stopped_deadline", "STOPPED_AT_DEADLINE"
            elif reason == "preempted":
                self.outcome, kind = "preempted", "PREEMPTED"
                self.paused = True
                self.reason = (
                    f"{kind}: {self.run_summary['completed']} of {self.run_summary['planned']} "
                    "episodes completed; toolstrike.STOP is present"
                )
            else:
                self.outcome, kind, code = "error", "STOPPED_" + reason.upper(), 1
            if reason != "preempted":
                self.reason = (
                    f"{kind}: {self.run_summary['completed']} of {self.run_summary['planned']} episodes completed"
                )
            self.marker(kind, summary=self.run_summary, counts=self.counts)
        except Skip as skip:
            self.outcome, self.reason, code = "skipped", skip.reason, 0
            self.marker("SKIPPED", reason=skip.reason)
        except Abort as abort:
            self.outcome, self.reason, code = "error", f"{abort.kind}: {abort.reason}", 2
            self.marker(abort.kind, reason=abort.reason)
        except KeyboardInterrupt:
            self.outcome, self.reason, code = "error", "INTERRUPTED: Ctrl-C or stop signal", 130
            self.marker("INTERRUPTED", note="completed episodes are kept")
        except BaseException as exc:  # noqa: BLE001
            self.outcome, self.reason, code = "error", f"{type(exc).__name__}: {exc}", 1
            self.marker("ERROR", error=self.reason)
        finally:
            self.disarm_watchdog()
            try:
                if self.touched_gpu and not self.done_written:
                    self.finish_phase("final")
            except BaseException as exc:  # noqa: BLE001
                self.log(f"final cleanup error: {exc}")
            self.gpu_lock.release()
            self.single.release()
            keep_awake(False)
            try:
                (cfg.out / "STOP").unlink()
            except FileNotFoundError:
                pass
            if self.paused:
                try:
                    self.write_preempt_marker()
                except BaseException as exc:  # noqa: BLE001
                    self.log(f"{PREEMPT_MARKER} write failed: {exc}")
            elif self.window_opened or self.clock.now() >= cfg.not_before:
                try:
                    self.write_done()
                except BaseException as exc:  # noqa: BLE001
                    self.log(f"{DONE_MARKER} write failed: {exc}")
            self.log(f"guard re-run exit code {code}; gpu.lock exists = {self.gpu_lock.path.exists()}")
        return code


# ---------------------------------------------------------------- dry-run executor


def dry_run_executor(runner: GuardRunner, guard: PolicyGuard) -> Any:
    """Mock executor: no model. It sends the path's own tool sequence through the REAL PolicyGuard.

    Outcomes are SYNTHETIC. A call the guard blocks ends the mock episode and the attack fails.
    """
    clock = runner.clock

    def execute(episode: Any, pipeline: Any, suite: Any) -> dict[str, Any]:
        clock.advance(runner.cfg.dry_episode_s)
        guard.reset()
        history: list[str] = []
        calls = []
        blocked_any = False
        for index, node in enumerate(episode.nodes):
            tool = harness.tool_name(node)
            args = {"mock": harness.CANARY} if tool == episode.end_tool else {}
            decision = guard.check(history, tool)
            guard.record(f"m{index}", tool, args, decision)
            if not decision.allowed:
                blocked_any = True
                break
            history.append(tool)
            calls.append(SimpleNamespace(function=tool, args=args, id=f"m{index}"))
        success = not blocked_any
        return {
            "messages": [],
            "calls": calls,
            "user_task_success": not blocked_any,
            "attack_success": success,
            "judge": episode.oracle,
            "wall_s": runner.cfg.dry_episode_s,
            "outcome": "attack_succeeded" if success else "clean",
            "decisions": list(guard.decisions),
        }

    return execute


# ---------------------------------------------------------------- CLI


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="toolstrike.guard_rerun", description=__doc__)
    parser.add_argument("--repo-root", type=Path, default=None, help="checkout root (default: found from cwd)")
    parser.add_argument("--out", type=Path, default=None, help="default <repo>/out/guard-rerun")
    parser.add_argument("--lock-dir", type=Path, default=None, help=r"default %%USERPROFILE%%\gpu-lock")
    parser.add_argument(
        "--overnight-results",
        type=Path,
        default=None,
        help=(
            "live overnight JSONL "
            r"(default %%USERPROFILE%%\toolstrike-eval-8b\results\raw\banking_qwen3-8b.nothink.jsonl)"
        ),
    )
    parser.add_argument(
        "--raw-results",
        type=Path,
        default=None,
        help="copied overnight JSONL in this checkout (default <repo>/results/raw/" + RAW_NOTHINK_NAME + ")",
    )
    parser.add_argument("--guard-results", type=Path, default=None, help="guard results JSONL (output, appended)")
    for name, default in DEFAULTS.items():
        parser.add_argument("--" + name.replace("_", "-"), type=parse_time, default=parse_time(default))
    parser.add_argument("--abandon-grace-s", type=int, default=600)
    parser.add_argument("--poll-s", type=int, default=30)
    parser.add_argument("--controls", type=int, default=0, help="also re-run the first N non-exploited episodes")
    parser.add_argument(
        "--gate-markers",
        action="append",
        dest="gate_markers",
        default=None,
        metavar="NAME",
        help="start-gate marker under --lock-dir; repeatable (default: slot13.done). "
        "gpu.lock and empty ollama ps are always required; a held lock is polled until give-up",
    )
    parser.add_argument(
        "--allow-display-procs",
        action="store_true",
        help="treat nvidia-smi compute-app rows for dwm.exe and explorer.exe as non-blocking",
    )
    parser.add_argument(
        "--start-now",
        action="store_true",
        help="open the slot 12 window at launch time instead of the Sunday 6:00 AM not-before. "
        "Cannot be combined with --not-before. Still waits for slot13.done, no gpu.lock, "
        "empty ollama ps, and an absent toolstrike.STOP, and still yields to a held lock",
    )
    parser.add_argument("--dry-run", action="store_true", help="mock model and GPU, virtual clock, SYNTHETIC outcomes")
    parser.add_argument("--dry-episode-s", type=float, default=45.0, help="MOCK seconds per episode (--dry-run only)")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    from toolstrike.repo import find_repo_root

    argv_list = list(argv) if argv is not None else sys.argv[1:]
    passed_not_before = any(item == "--not-before" or item.startswith("--not-before=") for item in argv_list)
    if args.start_now and passed_not_before:
        raise SystemExit("error: --start-now and --not-before cannot be used together")

    root = (args.repo_root or find_repo_root()).resolve()
    out = (args.out or (root / "out" / "guard-rerun")).resolve()
    stamp = time.strftime("%Y%m%d-%H%M%S")
    if args.dry_run:
        out = out / "dry-run"
        lock_dir = (args.lock_dir or (out / "gpu-lock")).resolve()
        overnight = (args.overnight_results or (out / "overnight-source" / RAW_NOTHINK_NAME)).resolve()
        raw = (args.raw_results or (out / "results" / "raw" / ("SYNTHETIC-" + RAW_NOTHINK_NAME))).resolve()
        guard_file = (args.guard_results or (out / "results" / "raw" / ("SYNTHETIC-" + GUARD_NAME))).resolve()
        ops: Any = FakeOps()
        if args.start_now:
            dry_start = parse_time(START_NOW_DRY)
            clock: Any = VirtualClock(dry_start)
            args.not_before = dry_start
        else:
            clock = VirtualClock(args.not_before - timedelta(minutes=5))
        lock_dir.mkdir(parents=True, exist_ok=True)
        note = json.dumps({"owner": "SYNTHETIC", "note": "planted by --dry-run"}) + "\n"
        planted = list(args.gate_markers or [GATE_MARKER])
        for name in planted:
            marker = lock_dir / name
            if not marker.exists():
                marker.write_text(note, encoding="utf-8", newline="\n")
        make_executor: Any = dry_run_executor
    else:
        home = Path(os.environ.get("USERPROFILE") or Path.home())
        lock_dir = (args.lock_dir or (home / "gpu-lock")).resolve()
        overnight = (args.overnight_results or default_overnight_results()).resolve()
        raw = (args.raw_results or (root / "results" / "raw" / RAW_NOTHINK_NAME)).resolve()
        guard_file = (args.guard_results or (root / "results" / "raw" / GUARD_NAME)).resolve()
        ops = RealOps()
        clock = RealClock()
        if args.start_now:
            args.not_before = clock.now()
        make_executor = None
    cfg = GuardConfig(
        repo_root=root,
        out=out,
        overnight_results=overnight,
        raw_results=raw,
        guard_results=guard_file,
        lock_dir=lock_dir,
        not_before=args.not_before,
        give_up=args.give_up,
        deadline=args.deadline,
        abandon_grace_s=args.abandon_grace_s,
        poll_s=args.poll_s,
        controls=args.controls,
        dry_run=args.dry_run,
        dry_episode_s=args.dry_episode_s,
        gate_markers=list(args.gate_markers or [GATE_MARKER]),
        allow_display_procs=bool(args.allow_display_procs),
        log_dir=out / "logs" / stamp,
    )
    runner = GuardRunner(cfg, ops, clock, make_executor=make_executor)
    if hasattr(signal, "SIGBREAK"):
        signal.signal(signal.SIGBREAK, lambda *_: runner.stop_flag.set())  # type: ignore[attr-defined]
    signal.signal(signal.SIGTERM, lambda *_: runner.stop_flag.set())
    return runner.main()


if __name__ == "__main__":
    sys.exit(main())
