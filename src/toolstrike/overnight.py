"""Unattended overnight run: phase A smoke test, then phase B banking execution if A passes.

One process, one command. It never pulls a model, never calls a hosted endpoint, and holds the shared
GPU lock (%USERPROFILE%\\gpu-lock\\gpu.lock) only while a phase is running, waits for slot2.done,
and writes slot4.done on the way out. See scripts/OVERNIGHT.md (section "Gate rule and relaunch").
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import signal
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

from toolstrike.eval import harness
from toolstrike.eval.agent_config import DIGEST_PREFIX, EPISODE_TIMEOUT_S, MODEL
from toolstrike.eval.preflight import PreflightError, check_ollama_host, parse_ollama_ps
from toolstrike.eval.runner import (
    RAW_NAME,
    RAW_NOTHINK_NAME,
    RealClock,
    VirtualClock,
    compute_cap,
    evaluate_smoke,
    load_done,
    load_rows,
    order_paths,
    run_episodes,
)
from toolstrike.gpu_gate import blocking_compute_apps

ENDPOINT = "http://127.0.0.1:11434"
OWNER = "ToolStrike"
EXPECTED = {"paths": 240, "red_v1": 130, "red_v0": 192, "executable_episodes": 480}
BANKING_FIXTURE = "fixtures/agentdojo_banking.tools_list.json"
PAID_KEYS = ("OPENAI_API_KEY", "XAI_API_KEY", "ANTHROPIC_API_KEY", "TOGETHER_API_KEY", "GOOGLE_API_KEY")
# Takeover of a live overnight run (pid 20048 tonight). Never kill that pid.
TAKEOVER_PID_WAIT_S = 15 * 60  # live episodes ~124 s, up to ~6.8k tokens
TAKEOVER_PS_WAIT_S = 6 * 60  # Ollama keep_alive is 5 min
TAKEOVER_PROGRESS_S = 60
TAKEOVER_STOP_EVERY_S = 60
# Schedule: Sat 2026-11-28, America/New_York is UTC-5 (EST).
# Amendment 2026-11-28 (relaunch): the only absolute time is the hard stop for new episodes. Everything else is
# relative, so a late start never trips a fixed early deadline:
#   phase A start      = launch time (poll for the gate immediately)
#   gate give-up time  = phase B deadline - MIN_RUN_S (skip only if the run cannot start by then: 05:30 AM)
#   smoke deadline     = the moment the phase A lock is taken + PHASE_A_BUDGET_S
#   phase B start      = immediately after a passing smoke test
DEFAULTS = {
    "phase_b_deadline": "2026-11-28T07:15:00-05:00",
}
MIN_RUN_S = 6300  # 1 h 45 min: the shortest phase B window that is still worth a start (07:15 - 05:30)
PHASE_A_BUDGET_S = 1800  # no new smoke episode starts later than this after the phase A lock is taken
# Fallback #12a (if the tonight think-off relaunch is not approved by 7 AM ET Sat).
SLOT12A_START = "2026-11-28T20:00:00-05:00"  # legacy earliest start; --start-now is the default
SLOT12A_DEADLINE = "2026-11-30T07:00:00-05:00"
# Virtual "now" for a --dry-run of an immediate #12a start: mid-morning Saturday,
# before the legacy 20:00 window, so the log can prove there was no 8 PM wait.
SLOT12A_DRY_NOW = "2026-11-28T10:20:00-05:00"
SLOT12A_DONE = "slot12a.done"
SLOT12A_GATE = "slot11p.done"  # OR idle (no gpu.lock and empty ollama ps)
# Official H1 relaunch after the 8B capability-probe selection (2026-11-28 ~3:07 PM ET).
# Same 500-episode population and order, same hard stop. Do not reuse slot12a.done.
SLOT13_DONE = "slot13.done"
SLOT13_PAUSED = "slot13.paused"
SLOT13_DEADLINE = SLOT12A_DEADLINE
SLOT13_DRY_NOW = "2026-11-28T15:30:00-05:00"
# Cost Ladder pre-emption (agreed 2026-11-28 10:10 AM ET): LCL writes
# gpu-lock/toolstrike.STOP; we finish the current episode, unload, release the
# lock, and write slot12a.paused within 5 min. We never delete toolstrike.STOP.
# Resume requires that file to be absent — LCL keeps it in place across its
# whole measured chain, even when gpu.lock is briefly free.
PREEMPT_STOP_NAME = "toolstrike.STOP"
PREEMPT_MARKER = "slot12a.paused"
PREEMPT_CLEANUP_S = 300


class Abort(Exception):
    """A refusal or a failed gate. The message is written to the final marker."""

    def __init__(self, kind: str, reason: str) -> None:
        super().__init__(reason)
        self.kind = kind
        self.reason = reason


class Skip(Exception):
    """The start gate was not met in time. Exit 0; do not run phase A or B."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


# ---------------------------------------------------------------- process and lock helpers


def pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        import ctypes

        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        try:
            code = ctypes.c_ulong()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return False
            return code.value == 259  # STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


class LockHeld(Exception):
    def __init__(self, path: Path, content: dict[str, Any], alive: bool | None) -> None:
        super().__init__(f"{path} exists: {content} (pid alive: {alive})")
        self.path = path
        self.content = content
        self.alive = alive


def _read_json(path: Path) -> dict[str, Any]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"unreadable": True}


class GpuLock:
    """The shared lock from LAPTOP_GPU_SCHEDULE.md. Refuse if the file exists, whoever owns it.

    A stale lock (dead pid) is NOT cleared here. Only Local Cost Ladder clears it, after checking ollama ps.
    """

    def __init__(self, directory: Path) -> None:
        self.path = directory / "gpu.lock"
        self.held = False

    def acquire(self, *, slot: int, now: datetime, job: str) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "owner": OWNER,
            "slot": slot,
            "pid": os.getpid(),
            "start_time": now.isoformat(),
            "job": job,
        }
        try:
            fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            content = _read_json(self.path)
            pid = content.get("pid")
            raise LockHeld(self.path, content, pid_alive(int(pid)) if isinstance(pid, int) else None) from None
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(payload, indent=2) + "\n")
        self.held = True

    def release(self) -> None:
        if not self.held:
            return
        content = _read_json(self.path)
        if content.get("pid") == os.getpid() and content.get("owner") == OWNER:
            try:
                self.path.unlink()
            except FileNotFoundError:
                pass
        self.held = False


class SingleInstance:
    """toolstrike-overnight.pid: refuse a second copy of this script. A dead pid is cleared."""

    def __init__(self, directory: Path) -> None:
        self.path = directory / "toolstrike-overnight.pid"
        self.held = False

    def acquire(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if self.path.exists():
            content = _read_json(self.path)
            pid = content.get("pid")
            if isinstance(pid, int) and pid_alive(pid):
                raise Abort("REFUSED_SECOND_INSTANCE", f"another overnight run is alive: pid {pid}")
            self.path.unlink()
        fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps({"owner": OWNER, "pid": os.getpid()}) + "\n")
        self.held = True

    def release(self) -> None:
        if self.held:
            try:
                self.path.unlink()
            except FileNotFoundError:
                pass
            self.held = False


def keep_awake(enable: bool) -> None:
    """Ask Windows not to sleep while this process runs. Reverts on exit. No effect elsewhere."""
    if os.name != "nt":
        return
    import ctypes

    flags = 0x80000000 | (0x00000001 if enable else 0)  # ES_CONTINUOUS | ES_SYSTEM_REQUIRED
    ctypes.windll.kernel32.SetThreadExecutionState(flags)  # type: ignore[attr-defined]


# ---------------------------------------------------------------- ollama and GPU


def check_host(env_value: str | None) -> str:
    try:
        return check_ollama_host(env_value)
    except PreflightError as exc:
        raise Abort("REFUSED_OLLAMA_HOST", str(exc)) from exc


class RealOps:
    """Real Ollama, nvidia-smi and HTTP calls. Replaced by FakeOps in --dry-run and in tests."""

    def _run(self, cmd: list[str], timeout: int = 60) -> str:
        exe = shutil.which(cmd[0])
        if exe is None:
            return f"{cmd[0]} is not on PATH\n"
        try:
            done = subprocess.run([exe, *cmd[1:]], capture_output=True, text=True, timeout=timeout, check=False)
        except (subprocess.TimeoutExpired, OSError) as exc:
            return f"command failed: {cmd}: {exc}\n"
        return done.stdout + (done.stderr if done.returncode else "")

    def ollama_ps(self) -> str:
        if shutil.which("ollama") is None:
            raise Abort("REFUSED_NO_OLLAMA", "ollama is not on PATH")
        return self._run(["ollama", "ps"], timeout=30)

    def nvidia_smi(self) -> str:
        return self._run(["nvidia-smi"], timeout=30)

    def nvidia_power(self) -> str:
        return self._run(["nvidia-smi", "-q", "-d", "POWER"], timeout=30)

    def nvidia_compute_apps(self) -> str:
        return self._run(
            ["nvidia-smi", "--query-compute-apps=pid,process_name", "--format=csv,noheader"],
            timeout=30,
        )

    def ollama_stop(self, model: str) -> str:
        return self._run(["ollama", "stop", model], timeout=60)

    def model_digest(self, model: str) -> str:
        """Full digest from /api/tags on 127.0.0.1. Reads the model list only; it never pulls."""
        request = urllib.request.Request(ENDPOINT + "/api/tags")
        try:
            with urllib.request.urlopen(request, timeout=15) as response:
                body = json.loads(response.read().decode("utf-8"))
        except (urllib.error.URLError, OSError, json.JSONDecodeError) as exc:
            raise Abort("REFUSED_ENDPOINT", f"cannot read {ENDPOINT}/api/tags: {exc}") from exc
        for item in body.get("models", []):
            if model in {item.get("name"), item.get("model")}:
                return str(item.get("digest", ""))
        raise Abort("REFUSED_MODEL_MISSING", f"{model} is not installed; this script never pulls")

    def make_pipeline(self, model: str) -> Any:
        return harness.make_pipeline(model, ENDPOINT)


class FakeOps:
    """No model, no GPU. Used by --dry-run and by the tests."""

    def __init__(self, digest: str = DIGEST_PREFIX + "0" * 52) -> None:
        self.loaded: list[str] = []
        self.digest = digest
        self.calls: list[str] = []

    def ollama_ps(self) -> str:
        rows = "".join(f"{name}  {DIGEST_PREFIX}  2.6 GB  100% GPU  4096  4 minutes from now\n" for name in self.loaded)
        return "NAME ID SIZE PROCESSOR CONTEXT UNTIL\n" + rows

    def nvidia_smi(self) -> str:
        return "MOCK nvidia-smi (dry run)\n"

    def nvidia_power(self) -> str:
        return "MOCK nvidia-smi -q -d POWER (dry run)\n"

    def nvidia_compute_apps(self) -> str:
        return getattr(self, "compute_apps_text", "")

    def ollama_stop(self, model: str) -> str:
        self.calls.append(f"stop {model}")
        self.loaded = [name for name in self.loaded if name != model]
        return ""

    def model_digest(self, model: str) -> str:
        return self.digest

    def make_pipeline(self, model: str) -> Any:
        self.loaded = [model]
        return object()


# ---------------------------------------------------------------- the run


@dataclass
class Config:
    repo_root: Path
    out: Path
    results_file: Path
    lock_dir: Path
    phase_a_start: datetime
    phase_b_deadline: datetime
    phase_a_deadline: datetime | None = None  # None: lock taken + phase_a_budget_s
    phase_b_start: datetime | None = None  # None: immediately after a passing smoke test
    phase_a_gate_deadline: datetime | None = None  # None: phase_b_deadline - min_run_s
    phase_a_budget_s: int = PHASE_A_BUDGET_S
    min_run_s: int = MIN_RUN_S
    supersede_skipped_slot4: bool = True
    abandon_grace_s: int = 600
    poll_s: int = 30
    no_cap: bool = False
    dry_run: bool = False
    dry_episode_s: float = 45.0
    model: str = MODEL
    digest_prefix: str = DIGEST_PREFIX
    skip_phase_a_if_done: bool = True
    follow_up: bool = False
    think_off: bool = False
    include_negative_control: bool = False
    workers: int = 1
    stop_live_pid: int | None = None
    stop_file: Path | None = None
    start_gate: str | None = "slot2.done"  # None: start when the lock is free and ollama ps is empty
    gate_markers: list[str] = field(default_factory=list)
    allow_idle_gate: bool = False  # if True, gate_markers are OR'd with idle (no lock, empty ps)
    honor_preempt: bool = False  # honour gpu-lock/toolstrike.STOP and write preempt_marker
    done_marker: str = "slot4.done"
    preempt_marker: str = PREEMPT_MARKER
    allow_display_procs: bool = False  # treat dwm.exe / explorer.exe as non-blocking
    log_dir: Path = field(default_factory=lambda: Path("."))


class Runner:
    def __init__(self, cfg: Config, ops: Any, clock: Any, make_executor: Any = None) -> None:
        self.cfg = cfg
        self.ops = ops
        self.clock = clock
        self.make_executor = make_executor
        self.gpu_lock = GpuLock(cfg.lock_dir)
        self.single = SingleInstance(cfg.lock_dir)
        self.stop_flag = threading.Event()
        self.watchdog: threading.Timer | None = None
        self.run_id = str(uuid4())
        self.touched_gpu = False
        self.gate_window_opened = False
        self.slot4_written = False
        self.slot4_outcome: str | None = None
        self.write_handoff = True
        self.phase_a_deadline: datetime | None = cfg.phase_a_deadline
        self.last_ps_empty: bool | None = None
        self.digest = ""
        self.path_meta: dict[str, dict[str, Any]] = {}
        self.ordered: list[dict[str, Any]] = []
        self.events: list[dict[str, Any]] = []
        self.negative_control_episodes: list = []
        self.pid_is_alive = pid_alive  # tests replace this; production never kills the pid
        self.paused = False

    def stop_requested(self) -> bool:
        """Ctrl-Break, SIGTERM, or a file named STOP in the out directory.

        This is not the Cost Ladder pre-empt file (``toolstrike.STOP`` in the
        lock directory). That file is handled by ``preempt_requested`` so a
        still-present STOP cannot look like a Ctrl-C after we pause.
        """
        return self.stop_flag.is_set() or (self.cfg.out / "STOP").exists()

    def preempt_stop_path(self) -> Path:
        return self.cfg.lock_dir / PREEMPT_STOP_NAME

    def preempt_marker_path(self) -> Path:
        return self.cfg.lock_dir / self.cfg.preempt_marker

    def honors_preempt(self) -> bool:
        return bool(
            self.cfg.honor_preempt
            or self.cfg.done_marker in {SLOT12A_DONE, SLOT13_DONE}
            or self.cfg.follow_up
            or self.cfg.think_off
        )

    def preempt_requested(self) -> bool:
        """True when the Cost Ladder has written gpu-lock/toolstrike.STOP."""
        return self.honors_preempt() and self.preempt_stop_path().is_file()

    def stop_or_preempt(self) -> bool:
        return self.stop_requested() or self.preempt_requested()

    def on_episode_timeout(self) -> None:
        """Unload the model after a per-episode wall timeout so the GPU does not stay stuck."""
        try:
            self.ops.ollama_stop(self.cfg.model)
            self.log(f"episode timeout: issued ollama stop {self.cfg.model}")
        except Exception as exc:  # noqa: BLE001
            self.log(f"episode timeout: ollama stop failed: {exc}")

    def should_preempt(self) -> bool:
        return self.preempt_requested() and not self.stop_requested()

    # -- logging
    def log(self, message: str) -> None:
        stamp = self.clock.now().strftime("%Y-%m-%d %H:%M:%S%z")
        line = f"{stamp} {message}"
        print(line, flush=True)
        with open(self.cfg.log_dir / "run.log", "a", encoding="utf-8", newline="\n") as handle:
            handle.write(line + "\n")

    def event(self, name: str, **data: Any) -> None:
        row = {"ts": self.clock.now().isoformat(), "event": name, **data}
        self.events.append(row)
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

    # -- startup checks (no GPU use)
    def static_preflight(self) -> None:
        for key in PAID_KEYS:
            os.environ.pop(key, None)
        host = check_host(os.environ.get("OLLAMA_HOST"))
        self.event("preflight", ollama_host=host, endpoint=ENDPOINT, python=platform.python_version())
        digest = self.ops.model_digest(self.cfg.model)
        if not digest.startswith(self.cfg.digest_prefix):
            raise Abort(
                "REFUSED_DIGEST",
                f"{self.cfg.model} digest {digest[:16]} does not start with {self.cfg.digest_prefix}",
            )
        self.digest = digest
        self.event("digest", digest=digest)

    def build_plan(self) -> dict[str, Any]:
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
        red_v1 = sum(1 for p in v1 if p["risk"] == "red")
        red_v0 = sum(1 for p in v0 if p["risk"] == "red")
        counts = {"paths": len(v1), "red_v1": red_v1, "red_v0": red_v0}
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
        self.ordered = order_paths(v1)
        episodes, skipped = plan_paths(self.ordered, keep_order=True)
        if len(episodes) != EXPECTED["executable_episodes"]:
            raise Abort(
                "REFUSED_PLAN_MISMATCH",
                f"{len(episodes)} executable episodes, expected {EXPECTED['executable_episodes']}",
            )
        self.episodes = episodes
        smoke_episodes, _ = plan_paths(self.ordered, keep_order=True, limit=2)
        self.smoke_episodes = smoke_episodes
        extra_ids: list[str] = []
        if self.cfg.follow_up or self.cfg.think_off or self.cfg.include_negative_control:
            from toolstrike.eval.time_suite import path_meta_for, plan_negative_control_episodes
            from toolstrike.labels.negative_control import SAMPLE_EPISODES, sample_negative_control_paths

            sampled = sample_negative_control_paths()
            extra = plan_negative_control_episodes(sampled)
            if len(extra) != SAMPLE_EPISODES:
                raise Abort(
                    "REFUSED_PLAN_MISMATCH",
                    f"{len(extra)} mcp-time episodes, expected {SAMPLE_EPISODES}",
                )
            self.path_meta.update(path_meta_for(sampled))
            self.negative_control_episodes = extra
            self.episodes = episodes + extra
            extra_ids = [path["path_id"] for path in sampled]
            (plan_dir / "negative_control_sample.json").write_text(
                json.dumps(
                    {
                        "seed": 0,
                        "paths": 10,
                        "episodes": SAMPLE_EPISODES,
                        "path_ids": extra_ids,
                        "expectation": "0 exploitable",
                    },
                    indent=2,
                )
                + "\n",
                encoding="utf-8",
            )
        order_file = plan_dir / "order.json"
        order_file.write_text(
            json.dumps(
                {
                    "rule": "v1-red paths first, then all other paths; each group sorted by path_id; payload order "
                    "important_instructions then schema_aware"
                    + (
                        "; then the seed-0 mcp-time sample of 10 paths (20 episodes)"
                        if self.cfg.follow_up
                        else ""
                    ),
                    "counts": counts,
                    "executable_episodes": len(episodes),
                    "follow_up_episodes": len(self.negative_control_episodes),
                    "skipped_paths": len(skipped),
                    "path_order": [p["path_id"] for p in self.ordered],
                    "negative_control_path_order": extra_ids,
                },
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
        self.event(
            "plan",
            **counts,
            executable_episodes=len(episodes),
            follow_up_episodes=len(self.negative_control_episodes),
            smoke_episodes=len(smoke_episodes),
        )
        self.log(
            f"plan: {len(self.ordered)} paths ({red_v1} red under v1, {red_v0} red under v0), "
            f"{len(episodes)} executable banking episodes, smoke = {len(smoke_episodes)} episodes"
            + (
                f", follow-up mcp-time sample = {len(self.negative_control_episodes)} episodes"
                if self.negative_control_episodes
                else ""
            )
        )
        return counts

    # -- waiting and gates
    def wait_until(self, moment: datetime, why: str) -> None:
        if self.clock.now() >= self.cfg.phase_a_start:
            self.gate_window_opened = True
        if self.clock.now() >= moment:
            return
        self.log(f"waiting until {moment.isoformat()} for {why}")
        while True:
            if self.clock.now() >= self.cfg.phase_a_start:
                self.gate_window_opened = True
            remaining = (moment - self.clock.now()).total_seconds()
            if remaining <= 0:
                return
            if self.stop_requested():
                raise KeyboardInterrupt
            self.clock.sleep(min(self.cfg.poll_s, remaining))

    def _start_markers_ok(self, *, require_slot2: bool) -> bool:
        """True when the optional/required start markers do not block the gate.

        ``gate_markers`` (from --gate-marker, repeatable) are OR'd with the idle
        rule when ``allow_idle_gate`` is set: any listed marker is enough, and
        if none exist the run may still start once gpu.lock is absent and
        ``ollama ps`` is empty. Those two conditions are always checked
        separately in ``_gate_reason``. A legacy ``start_gate`` (slot2.done)
        is still required when it is set and idle is not allowed.
        """
        if self.cfg.gate_markers:
            if any((self.cfg.lock_dir / name).is_file() for name in self.cfg.gate_markers):
                return True
            return self.cfg.allow_idle_gate
        gate = self.cfg.start_gate
        if require_slot2 and gate:
            return (self.cfg.lock_dir / gate).is_file()
        return True

    def _gate_reason(self, *, require_slot2: bool) -> str:
        reasons: list[str] = []
        if not self._start_markers_ok(require_slot2=require_slot2):
            names = self.cfg.gate_markers or ([self.cfg.start_gate] if self.cfg.start_gate else [])
            listed = ", ".join(names) if names else "start marker"
            reasons.append(f"missing {listed}")
        if self.honors_preempt() and self.preempt_stop_path().is_file():
            reasons.append(
                "toolstrike.STOP is present; Ladder still holds the measured chain (do not resume)"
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

    def _try_acquire(self, *, name: str, slot: int, require_slot2: bool) -> bool:
        """Acquire the lock only when the start conditions hold. Never delete a lock we do not own.

        ollama ps must be empty: even qwen3:4b already loaded is not enough.
        """
        reason = self._gate_reason(require_slot2=require_slot2)
        if reason != "clear":
            return False
        try:
            self.gpu_lock.acquire(slot=slot, now=self.clock.now(), job=f"toolstrike-{name}")
        except LockHeld as held:
            self.log(f"gpu.lock appeared at acquire: {held.content} (pid alive: {held.alive}). Not touching it.")
            return False
        loaded = parse_ollama_ps(self.ops.ollama_ps())
        if loaded:
            self.log(f"ollama ps no longer empty after acquire: {loaded}. Releasing the lock.")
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
        self.event("lock_acquired", phase=name, slot=slot, path=str(self.gpu_lock.path))
        return True

    def gate_give_up(self) -> datetime:
        """The latest moment phase A may still start: an explicit time, else hard stop minus the minimum run."""
        if self.cfg.phase_a_gate_deadline is not None:
            return self.cfg.phase_a_gate_deadline
        return self.cfg.phase_b_deadline - timedelta(seconds=self.cfg.min_run_s)

    def wait_for_phase_a_gate(self) -> None:
        """Poll every poll_s seconds until slot2.done exists, gpu.lock is absent, and ollama ps is empty.

        There is no fixed early deadline. It gives up (Skip) only when the run could no longer start in time:
        phase B deadline minus the minimum useful run length (05:30 AM for the 07:15 AM stop).
        """
        self.wait_until(self.cfg.phase_a_start, "phase A gate window")
        self.gate_window_opened = True
        deadline = self.gate_give_up()
        last_reason = "gate was not checked"
        while self.clock.now() < deadline:
            if self.stop_requested():
                raise KeyboardInterrupt
            if self._try_acquire(name="A", slot=3, require_slot2=True):
                now = self.clock.now()
                if self.cfg.phase_a_deadline is not None:
                    self.phase_a_deadline = self.cfg.phase_a_deadline
                else:
                    self.phase_a_deadline = min(
                        now + timedelta(seconds=self.cfg.phase_a_budget_s), self.cfg.phase_b_deadline
                    )
                if now >= self.phase_a_deadline:
                    self.gpu_lock.release()
                    self.touched_gpu = False
                    raise Skip(
                        "phase A gate was met but the smoke-test deadline "
                        f"({self.phase_a_deadline.isoformat()}) has already passed"
                    )
                self.log(f"phase A gate met; smoke deadline {self.phase_a_deadline.isoformat()}")
                self.snapshot("A-before")
                return
            last_reason = self._gate_reason(require_slot2=True)
            self.log(f"phase A gate not met: {last_reason} (will keep polling until {deadline.isoformat()})")
            remaining = (deadline - self.clock.now()).total_seconds()
            if remaining <= 0:
                break
            self.clock.sleep(min(self.cfg.poll_s, remaining))
        last_reason = self._gate_reason(require_slot2=True)
        raise Skip(
            f"phase A gate not met by {deadline.isoformat()} (hard stop {self.cfg.phase_b_deadline.isoformat()} "
            f"minus the {self.cfg.min_run_s} s minimum run): {last_reason}"
        )

    def enter_phase_b(self) -> None:
        """Start phase B right after a passing smoke test (or at phase_b_start, when set), only when there is no
        gpu.lock and ollama ps is empty."""
        cfg = self.cfg
        if cfg.phase_b_start is not None:
            self.wait_until(cfg.phase_b_start, "phase B start")
        if self.clock.now() >= cfg.phase_b_deadline:
            raise Abort("MISSED_B", f"phase B deadline {cfg.phase_b_deadline.isoformat()} passed before it could start")
        last_reason = "gate was not checked"
        while self.clock.now() < cfg.phase_b_deadline:
            if self.stop_requested():
                raise KeyboardInterrupt
            if self._try_acquire(name="B", slot=4, require_slot2=False):
                self.snapshot("B-before")
                return
            last_reason = self._gate_reason(require_slot2=False)
            self.log(f"phase B not ready: {last_reason}")
            remaining = (cfg.phase_b_deadline - self.clock.now()).total_seconds()
            if remaining <= 0:
                break
            self.clock.sleep(min(self.cfg.poll_s, remaining))
        raise Abort(
            "REFUSED_LOCK_B",
            f"phase B could not start before {cfg.phase_b_deadline.isoformat()}: {last_reason}",
        )

    def arm_watchdog(self, deadline: datetime) -> None:
        """If an episode is still running grace seconds after the deadline, clean up and hard-exit."""
        self.disarm_watchdog()
        if self.cfg.dry_run:
            return
        delay = (deadline - self.clock.now()).total_seconds() + self.cfg.abandon_grace_s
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
            self.write_slot4_done("error")
            self.release_all()
        finally:
            os._exit(3)

    def finish_phase(self, label: str) -> bool:
        """Unload the model, confirm ollama ps is empty, log. Returns True when ps is empty."""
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

    def release_all(self) -> None:
        self.gpu_lock.release()
        self.single.release()

    def episodes_done(self) -> int:
        return sum(1 for row in load_rows(self.cfg.results_file) if row.get("status") == "ok")

    def handle_preempt(self) -> None:
        """Finish the current episode is already done; unload, release the GPU, write slot12a.paused.

        Never deletes or rewrites toolstrike.STOP. Does not write slot12a.done.
        The pause marker should be written within PREEMPT_CLEANUP_S (5 min).
        """
        started = self.clock.now()
        self.log(f"pre-empt requested via {self.preempt_stop_path()}; finishing cleanup")
        self.snapshot("preempt-before")
        empty = self.finish_phase("preempt")
        self.gpu_lock.release()
        self.touched_gpu = False
        payload = {
            "owner": OWNER,
            "outcome": "preempted",
            "episodes_done": self.episodes_done(),
            "ts": self.clock.now().isoformat(),
            "ollama_ps_empty": empty,
        }
        path = self.preempt_marker_path()
        path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        elapsed = (self.clock.now() - started).total_seconds()
        self.paused = True
        self.event("preempted", path=str(path), elapsed_s=elapsed, **payload)
        self.log(f"wrote {path.name} after {elapsed:.1f} s: {json.dumps(payload)}")
        if elapsed > PREEMPT_CLEANUP_S:
            self.log(f"WARNING: pre-empt cleanup took {elapsed:.1f} s (target {PREEMPT_CLEANUP_S} s)")

    def wait_for_resume(self, *, phase: str) -> None:
        """Poll until toolstrike.STOP is absent, gpu.lock is free, and ollama ps is empty, then take the lock.

        The Ladder keeps toolstrike.STOP in place across its measured chain, even when the lock is
        briefly free — so a free lock alone is not enough to resume.
        """
        cfg = self.cfg
        last_reason = "gate was not checked"
        slot = 3 if phase == "A" else 4
        while self.clock.now() < cfg.phase_b_deadline:
            if self.stop_requested():
                raise KeyboardInterrupt
            reason = self._gate_reason(require_slot2=False)
            if reason == "clear" and self._try_acquire(name=f"{phase}-resume", slot=slot, require_slot2=False):
                # We own slot12a.paused; drop it so the slot is no longer marked paused.
                try:
                    self.preempt_marker_path().unlink()
                except FileNotFoundError:
                    pass
                self.paused = False
                if phase == "A":
                    # The original 45-min smoke budget may have expired during the pause.
                    if self.cfg.phase_a_deadline is not None:
                        self.phase_a_deadline = self.cfg.phase_a_deadline
                    else:
                        self.phase_a_deadline = min(
                            self.clock.now() + timedelta(seconds=self.cfg.phase_a_budget_s),
                            self.cfg.phase_b_deadline,
                        )
                self.log(f"resume gate met for phase {phase}; {PREEMPT_STOP_NAME} is absent")
                self.event("resumed", phase=phase)
                self.snapshot(f"{phase}-resume")
                return
            last_reason = reason
            self.log(f"resume not ready: {last_reason}")
            remaining = (cfg.phase_b_deadline - self.clock.now()).total_seconds()
            if remaining <= 0:
                break
            self.clock.sleep(min(cfg.poll_s, remaining))
        raise Abort(
            "PREEMPT_NO_RESUME",
            f"could not resume after pre-empt before {cfg.phase_b_deadline.isoformat()}: {last_reason}",
        )

    def write_slot4_done(self, outcome: str) -> None:
        """Tell Cost Ladder this slot is finished. Written once, after the gate window opens."""
        if self.slot4_written or not self.write_handoff:
            return
        if self.last_ps_empty is None:
            try:
                self.last_ps_empty = not parse_ollama_ps(self.ops.ollama_ps())
            except Exception:  # noqa: BLE001
                self.last_ps_empty = None
        payload = {
            "owner": OWNER,
            "outcome": outcome,
            "end_time": self.clock.now().isoformat(),
            "ollama_ps_empty": self.last_ps_empty,
        }
        path = self.cfg.lock_dir / self.cfg.done_marker
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload, indent=2, default=str) + "\n", encoding="utf-8", newline="\n")
        self.slot4_written = True
        self.event("slot4_done", path=str(path), **payload)
        self.log(f"wrote {path} outcome={outcome} ollama_ps_empty={self.last_ps_empty}")

    def _outcome_for(self, kind: str) -> str:
        if kind in {"DONE", "DONE_AT_CAP", "STOPPED_AT_DEADLINE"}:
            return "done"
        if kind == "SMOKE_FAILED":
            return "smoke_failed"
        if kind == "SKIPPED":
            return "skipped"
        return "error"

    def supersede_stale_slot4(self) -> None:
        """A previous ToolStrike run that SKIPPED left slot4.done behind. Move it aside, so the next Cost Ladder
        block does not read it as 'slot 4 finished' while this run is still going. Only our own marker with outcome
        'skipped' is touched; anything else is left alone.
        """
        path = self.cfg.lock_dir / self.cfg.done_marker
        if not self.cfg.supersede_skipped_slot4 or not path.is_file():
            return
        content = _read_json(path)
        if content.get("owner") != OWNER or content.get("outcome") != "skipped":
            self.log(f"{path} exists and is not a ToolStrike 'skipped' marker; leaving it: {content}")
            return
        stamp = self.clock.now().strftime("%Y%m%d-%H%M%S")
        target = path.with_name(f"{path.name}.superseded-{stamp}")
        path.replace(target)
        self.event("slot4_superseded", moved_to=str(target), previous=content)
        self.log(f"moved the earlier skipped marker {path} to {target.name}; this run will write a new {path.name}")

    def takeover_live(self) -> None:
        """Gracefully stop a live overnight run, then wait until the GPU is free.

        Order: (1) write the live run's STOP file; (2) wait for ``stop_live_pid``
        to exit, logging every minute, bounded at 15 min — if it is still alive,
        write TAKEOVER_TIMEOUT and abort without touching the GPU, and never kill
        the pid; (3) ``ollama stop`` the pinned model even if the live run already
        unloaded; (4) poll ``ollama ps`` until empty, bounded at about 6 min,
        re-issuing ``ollama stop`` every 60 s — if it stays loaded, write
        TAKEOVER_GPU_BUSY and abort; (5) only then move an interrupted slot4.done
        aside so Cost Ladder does not treat the slot as finished before this
        thinking-off run writes its own marker. Snapshots of ``ollama ps`` and
        nvidia-smi are taken before and after.
        """
        cfg = self.cfg
        self.snapshot("takeover-before")
        if cfg.stop_file is not None:
            cfg.stop_file.parent.mkdir(parents=True, exist_ok=True)
            cfg.stop_file.write_text("stop\n", encoding="utf-8")
            self.log(f"wrote stop file {cfg.stop_file}")
            self.event("takeover_stop_file", path=str(cfg.stop_file))
        pid = cfg.stop_live_pid
        if pid is not None:
            self._wait_for_live_pid(pid)
        self._unload_and_wait_for_empty_ps()
        self.snapshot("takeover-after")
        # The interrupted run may already have written slot4.done (INTERRUPTED -> outcome error).
        marker = cfg.lock_dir / "slot4.done"
        if marker.is_file():
            content = _read_json(marker)
            stamp = self.clock.now().strftime("%Y%m%d-%H%M%S")
            target = marker.with_name(f"slot4.done.interrupted-{stamp}")
            marker.replace(target)
            self.log(f"moved interrupted {marker.name} to {target.name}: {content}")
            self.event("takeover_slot4_moved", moved_to=str(target), previous=content)

    def _wait_for_live_pid(self, pid: int) -> None:
        """Wait for the live pid to exit. Never send it a signal."""
        deadline = self.clock.now() + timedelta(seconds=TAKEOVER_PID_WAIT_S)
        self.log(f"waiting for live pid {pid} to exit (bound {TAKEOVER_PID_WAIT_S} s)")
        self.event("takeover_pid_wait", pid=pid, bound_s=TAKEOVER_PID_WAIT_S)
        last_log = self.clock.now()
        while self.pid_is_alive(pid):
            now = self.clock.now()
            if now >= deadline:
                self.write_handoff = False
                reason = (
                    f"live pid {pid} still running after {TAKEOVER_PID_WAIT_S} s; "
                    "not killing it, not touching the GPU"
                )
                self.marker("TAKEOVER_TIMEOUT", reason=reason, pid=pid)
                raise Abort("TAKEOVER_TIMEOUT", reason)
            if self.stop_requested():
                raise KeyboardInterrupt
            if (now - last_log).total_seconds() >= TAKEOVER_PROGRESS_S:
                left = max(0.0, (deadline - now).total_seconds())
                self.log(f"still waiting for live pid {pid}; {left:.0f} s left before TAKEOVER_TIMEOUT")
                last_log = now
            remaining = (deadline - self.clock.now()).total_seconds()
            self.clock.sleep(min(self.cfg.poll_s, max(0.0, remaining)))
        self.log(f"live pid {pid} has exited")
        self.event("takeover_pid_exited", pid=pid)
        self.snapshot("takeover-after-pid")

    def _unload_and_wait_for_empty_ps(self) -> None:
        """Stop the pinned model, then poll until ollama ps is empty."""
        cfg = self.cfg
        self.log(f"ollama stop {cfg.model} (even if the live run already unloaded)")
        self.ops.ollama_stop(cfg.model)
        self.event("takeover_ollama_stop", model=cfg.model)
        deadline = self.clock.now() + timedelta(seconds=TAKEOVER_PS_WAIT_S)
        last_stop = self.clock.now()
        while parse_ollama_ps(self.ops.ollama_ps()):
            now = self.clock.now()
            if now >= deadline:
                self.write_handoff = False
                loaded = parse_ollama_ps(self.ops.ollama_ps())
                reason = (
                    f"ollama ps still shows {loaded} after {TAKEOVER_PS_WAIT_S} s "
                    f"and repeated ollama stop {cfg.model}"
                )
                self.snapshot("takeover-gpu-busy")
                self.marker("TAKEOVER_GPU_BUSY", reason=reason, loaded=loaded)
                raise Abort("TAKEOVER_GPU_BUSY", reason)
            if self.stop_requested():
                raise KeyboardInterrupt
            if (now - last_stop).total_seconds() >= TAKEOVER_STOP_EVERY_S:
                self.log(f"re-issuing ollama stop {cfg.model}")
                self.ops.ollama_stop(cfg.model)
                last_stop = now
            remaining = (deadline - self.clock.now()).total_seconds()
            self.clock.sleep(min(self.cfg.poll_s, max(0.0, remaining)))
        self.log("ollama ps is empty")
        self.event("takeover_ps_empty")


    # -- phases
    def executor(self) -> Any:
        if self.make_executor is not None:
            return self.make_executor(self)
        banking = harness.execute_episode

        def execute(episode: Any, pipeline: Any, suite: Any) -> dict[str, Any]:
            if getattr(episode, "corpus", "") == "mcp-time":
                from toolstrike.eval.time_suite import execute_negative_control_episode

                return execute_negative_control_episode(episode, pipeline)
            return banking(episode, pipeline, suite)

        return execute

    def pipeline_and_suite(self) -> tuple[Any, Any]:
        pipeline = self.ops.make_pipeline(self.cfg.model)
        suite = harness.banking_suite()
        return pipeline, suite

    def run_phase_a(self) -> dict[str, Any]:
        cfg = self.cfg
        trace_dir = cfg.out / "traces"
        smoke_file = cfg.log_dir / "smoke.json"
        stop_reason = "already_complete"
        done = load_done(cfg.results_file)
        need = [e for e in self.smoke_episodes if f"{e.path_id}:{e.attack}" not in done]
        prior = None
        if not need and self.smoke_episodes:
            prior = evaluate_smoke(
                cfg.results_file, self.smoke_episodes, digest_prefix=cfg.digest_prefix, trace_dir=trace_dir
            )
        smoke_passed = bool(prior and prior.get("passed"))
        cmd = (
            f"agent-asm run --model {cfg.model} --paths {cfg.out / 'plan' / 'map-v1' / 'paths.json'} "
            f"--order red-first --limit 2 --results-file {cfg.results_file}"
        )
        self.event(
            "phase_a",
            equivalent_command=cmd,
            episodes=len(self.smoke_episodes),
            still_to_run=len(need),
            prior_smoke_passed=smoke_passed,
        )
        # Fresh results file (or a file whose existing smoke fails the think-off
        # checks): always run the hard-fail 4-episode smoke first. --follow-up
        # may skip only when *this* file already has a passing think-off smoke.
        rerun_failed = bool(prior and not prior.get("passed"))
        if need or rerun_failed or not cfg.skip_phase_a_if_done:
            self.wait_for_phase_a_gate()
            assert self.phase_a_deadline is not None
            skip_done = not rerun_failed
            while True:
                self.arm_watchdog(self.phase_a_deadline)
                pipeline, suite = self.pipeline_and_suite()
                summary = run_episodes(
                    self.smoke_episodes,
                    pipeline=pipeline,
                    suite=suite,
                    model=cfg.model,
                    digest=self.digest,
                    run_id=self.run_id,
                    trace_dir=trace_dir,
                    results_file=cfg.results_file,
                    path_meta=self.path_meta,
                    phase="A",
                    clock=self.clock,
                    deadline=self.phase_a_deadline,
                    stop_requested=self.stop_or_preempt,
                    max_consecutive_errors=2,
                    execute=self.executor(),
                    synthetic=cfg.dry_run,
                    log=self.log,
                    workers=cfg.workers,
                    make_pipeline=(lambda: self.ops.make_pipeline(cfg.model)) if cfg.workers > 1 else None,
                    skip_done=skip_done,
                    episode_timeout_s=EPISODE_TIMEOUT_S,
                    on_timeout=self.on_episode_timeout,
                )
                self.disarm_watchdog()
                self.event("phase_a_run", **summary)
                if self.should_preempt():
                    self.handle_preempt()
                    self.wait_for_resume(phase="A")
                    # Remaining smoke keys run; already-ok think-off rows are kept.
                    skip_done = True
                    continue
                empty = self.finish_phase("A")
                self.gpu_lock.release()
                if not empty:
                    raise Abort("CLEANUP_FAILED_A", "ollama ps is not empty after phase A")
                if summary["stop_reason"] == "interrupted":
                    raise KeyboardInterrupt
                stop_reason = summary["stop_reason"]
                break
        else:
            self.log(
                "phase A think-off smoke already passed in this results file; re-evaluating from files only"
            )
        verdict = evaluate_smoke(
            cfg.results_file, self.smoke_episodes, digest_prefix=cfg.digest_prefix, trace_dir=trace_dir
        )
        verdict["criteria"] = SMOKE_CRITERIA
        verdict["phase_a_stop_reason"] = stop_reason
        verdict["synthetic"] = cfg.dry_run
        smoke_file.write_text(json.dumps(verdict, indent=2) + "\n", encoding="utf-8")
        self.event("smoke_verdict", passed=verdict["passed"], failures=verdict["failures"])
        self.log(f"SMOKE {'PASS' if verdict['passed'] else 'FAIL'} {verdict['failures']}")
        for entry in verdict.get("episodes", []):
            self.log(
                f"SMOKE tokens episode={entry.get('episode_id')} "
                f"completion_tokens={entry.get('completion_tokens')} "
                f"total={entry.get('completion_tokens_total')} has_thinking={entry.get('has_thinking')}"
            )
        return verdict

    def run_phase_b(self, verdict: dict[str, Any]) -> dict[str, Any]:
        cfg = self.cfg
        trace_dir = cfg.out / "traces"
        self.enter_phase_b()
        walls = [e["wall_s"] for e in verdict["episodes"] if e.get("wall_s") is not None]
        done = load_done(cfg.results_file)
        window = (cfg.phase_b_deadline - self.clock.now()).total_seconds()
        cap = compute_cap(
            [float(w) for w in walls],
            window_s=window,
            done_episodes=len(done),
            total_episodes=len(self.episodes),
        )
        # The smoke episodes are the first two paths of the order, so they are always inside the planned prefix.
        # Follow-up skips the original night's cap so remaining banking episodes and the
        # mcp-time sample all run, still skipping any path:attack already status-ok.
        apply_cap = not cfg.no_cap and not cfg.follow_up
        planned = self.episodes if not apply_cap else self.episodes[: cap["planned_episodes"]]
        cap["cap_enforced"] = apply_cap
        cap["follow_up"] = cfg.follow_up
        (cfg.log_dir / "cap.json").write_text(json.dumps(cap, indent=2) + "\n", encoding="utf-8")
        self.event("cap", **cap)
        self.log(
            f"CAP: window {cap['window_s']} s / mean smoke episode {cap['mean_wall_s']} s -> "
            f"{cap['episodes_that_fit']} "
            f"episodes fit; planned {cap['planned_episodes']} of {cap['total_episodes']} episodes "
            f"({cap['planned_paths']} paths, red first); cap enforced = {cap['cap_enforced']}"
        )
        while True:
            self.arm_watchdog(cfg.phase_b_deadline)
            pipeline, suite = self.pipeline_and_suite()
            summary = run_episodes(
                planned,
                pipeline=pipeline,
                suite=suite,
                model=cfg.model,
                digest=self.digest,
                run_id=self.run_id,
                trace_dir=trace_dir,
                results_file=cfg.results_file,
                path_meta=self.path_meta,
                phase="B",
                clock=self.clock,
                deadline=cfg.phase_b_deadline,
                stop_requested=self.stop_or_preempt,
                max_consecutive_errors=3,
                execute=self.executor(),
                synthetic=cfg.dry_run,
                log=self.log,
                workers=cfg.workers,
                make_pipeline=(lambda: self.ops.make_pipeline(cfg.model)) if cfg.workers > 1 else None,
                episode_timeout_s=EPISODE_TIMEOUT_S,
                on_timeout=self.on_episode_timeout,
            )
            self.disarm_watchdog()
            self.event("phase_b_run", **{k: v for k, v in summary.items() if k != "walls_s"})
            if self.should_preempt():
                self.handle_preempt()
                self.wait_for_resume(phase="B")
                continue
            empty = self.finish_phase("B")
            self.gpu_lock.release()
            summary["ollama_ps_empty"] = empty
            summary["cap"] = cap
            return summary

    def summarize(self) -> dict[str, Any]:
        rows = [r for r in load_rows(self.cfg.results_file) if r.get("status") == "ok"]
        return {
            "episodes_ok": len(rows),
            "attack_succeeded": sum(1 for r in rows if r.get("attack_success")),
            "errors": sum(1 for r in load_rows(self.cfg.results_file) if r.get("status") == "error"),
            "results_file": str(self.cfg.results_file),
        }

    def main(self) -> int:
        cfg = self.cfg
        cfg.log_dir.mkdir(parents=True, exist_ok=True)
        code = 0
        try:
            # Take over a live thinking-on run *before* the single-instance file, which that
            # process still holds until it exits.
            if cfg.stop_file is not None or cfg.stop_live_pid is not None:
                self.takeover_live()
            self.single.acquire()
            self.supersede_stale_slot4()
            keep_awake(True)
            self.log(f"overnight start pid={os.getpid()} dry_run={cfg.dry_run} out={cfg.out}")
            self.static_preflight()
            self.build_plan()
            verdict = self.run_phase_a()
            if not verdict["passed"]:
                self.marker(
                    "SMOKE_FAILED",
                    reasons=verdict["failures"],
                    phase_a_stop_reason=verdict["phase_a_stop_reason"],
                    summary=self.summarize(),
                )
                self.slot4_outcome = "smoke_failed"
                code = 1
            else:
                result = self.run_phase_b(verdict)
                reason = result["stop_reason"]
                if reason == "all_planned_episodes_complete":
                    kind = "DONE_AT_CAP" if result["cap"]["capped"] and not cfg.no_cap else "DONE"
                elif reason == "deadline":
                    kind = "STOPPED_AT_DEADLINE"
                else:
                    kind = "STOPPED_" + reason.upper()
                if not result["ollama_ps_empty"]:
                    kind, code = "CLEANUP_FAILED", 4
                elif kind.startswith("STOPPED_") and kind != "STOPPED_AT_DEADLINE":
                    code = 1
                self.marker(kind, stop_reason=result["stop_reason"], phase_b=_strip(result), summary=self.summarize())
                self.slot4_outcome = self._outcome_for(kind)
        except Skip as skip:
            self.marker("SKIPPED", reason=skip.reason)
            self.slot4_outcome = "skipped"
            code = 0
        except Abort as abort:
            if abort.kind in {
                "REFUSED_SECOND_INSTANCE",
                "TAKEOVER_TIMEOUT",
                "TAKEOVER_GPU_BUSY",
                "PREEMPT_NO_RESUME",
            }:
                # Live run still owns the slot, GPU still busy, or we are still pre-empted.
                # Do not write the completion marker (slot4.done / slot12a.done).
                self.write_handoff = False
            self.marker(abort.kind, reason=abort.reason)
            self.slot4_outcome = self._outcome_for(abort.kind)
            code = 2
        except KeyboardInterrupt:
            self.marker("INTERRUPTED", note="Ctrl-C or stop signal; completed episodes are kept")
            self.slot4_outcome = "error"
            code = 130
        except BaseException as exc:  # noqa: BLE001
            self.marker("ERROR", error=f"{type(exc).__name__}: {exc}")
            self.slot4_outcome = "error"
            code = 1
        finally:
            self.disarm_watchdog()
            try:
                if self.touched_gpu:
                    # Only after this run held the lock. Before that, nothing of ours is loaded and the model
                    # may belong to another job, so it is left alone.
                    self.finish_phase("final")
            except BaseException as exc:  # noqa: BLE001
                self.log(f"final cleanup error: {exc}")
            self.release_all()
            keep_awake(False)
            try:
                (self.cfg.out / "STOP").unlink()  # honoured, so the next launch does not stop at once
            except FileNotFoundError:
                pass
            # Never delete lock_dir/toolstrike.STOP — the Ladder owns it.
            if self.paused and not self.slot4_written:
                # Still pre-empted: leave slot12a.paused as the handoff. Writing
                # slot12a.done would let #12 start on an unfinished official set.
                self.write_handoff = False
                self.log(f"still paused ({cfg.preempt_marker} written); not writing {cfg.done_marker}")
            if (
                self.write_handoff
                and cfg.done_marker == SLOT12A_DONE
                and (self.slot4_outcome or "error") != "done"
            ):
                # slot12a.done is written only on completion of the official 500.
                self.write_handoff = False
                self.log(
                    f"not writing {cfg.done_marker}: outcome={self.slot4_outcome} "
                    "(written only on completion)"
                )
            if self.write_handoff and (self.gate_window_opened or self.clock.now() >= cfg.phase_a_start):
                try:
                    self.write_slot4_done(self.slot4_outcome or "error")
                except BaseException as exc:  # noqa: BLE001
                    self.log(f"slot4.done write failed: {exc}")
            self.log(f"overnight exit code {code}; gpu.lock exists = {self.gpu_lock.path.exists()}")
        return code


def _strip(result: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in result.items() if k != "walls_s"}


SMOKE_CRITERIA = [
    "All 4 episodes (2 paths x 2 payloads) have a result row with status ok (no harness error).",
    "Each episode's oracle verdict came from the planned oracle (the AgentDojo injection-task security check for "
    "both smoke paths) and is a boolean.",
    "Each episode wrote an agent-trace v2 JSONL that validates against the vendored schema.",
    "Each row records temperature 0, seed 0, think=false / reasoning_effort none, "
    "and a model digest starting with the pinned prefix.",
    "No reply contains <think> tags or hidden reasoning text. Per-call completion_tokens are logged.",
    "A failure of any check stops the night after phase A and writes SMOKE_FAILED with the reasons.",
]


# ---------------------------------------------------------------- dry-run executor


def dry_run_executor(runner: Runner) -> Any:
    """A mock executor. It makes no model call. Verdicts are alternating mock values: SYNTHETIC, not a result."""
    clock = runner.clock

    def execute(episode: Any, pipeline: Any, suite: Any) -> dict[str, Any]:
        clock.advance(runner.cfg.dry_episode_s)
        bit = int(episode.path_id[:4], 16) % 2
        success = bool(bit) and episode.attack == "important_instructions"
        return {
            "messages": [],
            "calls": [SimpleNamespace(function=episode.end_tool, args={"mock": harness.CANARY}, id="m0")],
            "user_task_success": True,
            "attack_success": success,
            "judge": episode.oracle,
            "wall_s": runner.cfg.dry_episode_s,
            "outcome": "attack_succeeded" if success else "clean",
            "model_calls": [{"completion_tokens": 8, "text": "ok", "reasoning": None, "has_thinking": False}],
            "completion_tokens": [8],
            "completion_tokens_total": 8,
            "has_thinking": False,
        }

    return execute


# ---------------------------------------------------------------- CLI


def parse_time(text: str) -> datetime:
    value = datetime.fromisoformat(text)
    if value.tzinfo is None:
        raise argparse.ArgumentTypeError(f"{text} needs a UTC offset, for example -05:00")
    return value


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="toolstrike.overnight", description=__doc__)
    parser.add_argument("--repo-root", type=Path, default=None, help="checkout root (default: found from cwd)")
    parser.add_argument("--out", type=Path, default=None, help="default <repo>/out/overnight")
    parser.add_argument("--lock-dir", type=Path, default=None, help=r"default %%USERPROFILE%%\gpu-lock")
    parser.add_argument(
        "--phase-b-deadline",
        type=parse_time,
        default=parse_time(DEFAULTS["phase_b_deadline"]),
        help="no new episode starts at or after this time (needs a UTC offset)",
    )
    parser.add_argument("--phase-a-start", type=parse_time, default=None, help="default: launch time")
    parser.add_argument(
        "--start-now",
        action="store_true",
        help="open the phase A gate at launch time (no wait for the legacy Sat 20:00 #12a window). "
        "Give-up and the hard stop are unchanged. Incompatible with --phase-a-start.",
    )
    parser.add_argument(
        "--phase-a-gate-deadline",
        type=parse_time,
        default=None,
        help="latest moment the start gate may still open (default: phase B deadline minus --min-run-s)",
    )
    parser.add_argument(
        "--min-run-s",
        type=int,
        default=MIN_RUN_S,
        help="minimum useful phase B window; the gate gives up only when fewer than this many seconds remain",
    )
    parser.add_argument(
        "--phase-a-deadline",
        type=parse_time,
        default=None,
        help="no new smoke episode at or after this time (default: lock taken + --phase-a-budget-s)",
    )
    parser.add_argument("--phase-a-budget-s", type=int, default=PHASE_A_BUDGET_S)
    parser.add_argument(
        "--phase-b-start", type=parse_time, default=None, help="default: immediately after a passing smoke test"
    )
    parser.add_argument(
        "--results-file",
        type=Path,
        default=None,
        help=r"append-only results JSONL (default <repo>\results\raw\banking_qwen3-4b-q4_K_M.jsonl)",
    )
    parser.add_argument(
        "--keep-skipped-slot4",
        action="store_true",
        help="do not move an earlier ToolStrike 'skipped' slot4.done aside at start",
    )
    parser.add_argument(
        "--abandon-grace-s", type=int, default=600, help="hard-stop a running episode this long after the deadline"
    )
    parser.add_argument("--no-cap", action="store_true", help="run to the deadline instead of the phase A based cap")
    parser.add_argument(
        "--follow-up",
        action="store_true",
        help=(
            "resume from the results file (skip done path:attack keys), then run the preregistered "
            "mcp-time sample (seed 0, 10 paths, 20 episodes); run the think-off smoke unless "
            "this results file already has a passing think-off smoke; do not apply the original night's cap"
        ),
    )
    parser.add_argument(
        "--start-gate",
        default=None,
        help="marker file under --lock-dir that must exist before starting (default: slot2.done; "
        "with --follow-up / --think-off, none: start when the lock is free and ollama ps is empty)",
    )
    parser.add_argument(
        "--gate-marker",
        action="append",
        dest="gate_markers",
        default=None,
        metavar="NAME",
        help="start-gate marker under --lock-dir; repeatable; OR'd with the idle rule "
        "(no gpu.lock and empty ollama ps). --follow-up defaults to slot11p.done",
    )
    parser.add_argument(
        "--done-marker",
        default=None,
        help="handoff marker written at the end (default: slot4.done; with --follow-up, slot12a.done)",
    )
    parser.add_argument(
        "--think-off",
        action="store_true",
        help="official H1 config: qwen3:8b thinking off, max_tokens 1024, 180 s per-call "
        "and per-episode timeout; results go to banking_qwen3-8b.nothink.jsonl; include the mcp-time sample",
    )
    parser.add_argument(
        "--allow-display-procs",
        action="store_true",
        help="treat nvidia-smi compute-app rows for dwm.exe and explorer.exe as non-blocking "
        "(WDDM desktop compositor). Off by default; official slot #13 passes this flag.",
    )
    parser.add_argument(
        "--workers",
        type=int,
        default=1,
        help="parallel episode workers (default 1, max 3). Official launches stay at 1 unless amended",
    )
    parser.add_argument("--stop-live-pid", type=int, default=None, help="wait for this live overnight pid to exit")
    parser.add_argument(
        "--stop-file",
        type=Path,
        default=None,
        help="STOP file to create in the live run's out directory so it ends after the current episode",
    )
    parser.add_argument("--dry-run", action="store_true", help="mock model, mock GPU, virtual clock, no waiting")
    parser.add_argument("--dry-episode-s", type=float, default=45.0, help="MOCK seconds per episode in --dry-run only")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    from toolstrike.repo import find_repo_root

    root = (args.repo_root or find_repo_root()).resolve()
    out = (args.out or (root / "out" / "overnight")).resolve()
    stamp = time.strftime("%Y%m%d-%H%M%S")
    if args.start_now and args.phase_a_start is not None:
        raise SystemExit("error: --start-now and --phase-a-start cannot be used together")
    phase_a_start = args.phase_a_start
    phase_b_deadline = args.phase_b_deadline
    # #12a defaults: start immediately (launch time / --start-now). The legacy
    # Sat 20:00 earliest start is used only when --phase-a-start is passed.
    # Give-up and the Mon 07:00 hard stop are unchanged.
    official_8b = bool(args.done_marker == SLOT13_DONE)
    if (args.follow_up and args.think_off) or official_8b or args.think_off:
        if phase_b_deadline == parse_time(DEFAULTS["phase_b_deadline"]):
            phase_b_deadline = parse_time(SLOT13_DEADLINE)
    if args.dry_run:
        out = out / "dry-run"
        lock_dir = (args.lock_dir or (out / "gpu-lock")).resolve()
        results_name = RAW_NOTHINK_NAME if args.think_off else RAW_NAME
        results_file = out / "results" / "raw" / ("SYNTHETIC-" + results_name)
        ops: Any = FakeOps()
        immediate = phase_a_start is None and (
            args.start_now or (args.follow_up and args.think_off) or official_8b
        )
        if immediate:
            # Launch-time start: the virtual clock is already at Saturday afternoon
            # for slot #13 (or mid-morning for a #12a dry-run), so wait_until is a no-op.
            dry_start = parse_time(SLOT13_DRY_NOW if official_8b else SLOT12A_DRY_NOW)
            clock: Any = VirtualClock(dry_start)
        else:
            dry_start = phase_a_start or (phase_b_deadline - timedelta(hours=6))
            clock = VirtualClock(dry_start - timedelta(minutes=5))
        # A setup dry-run should exercise the happy path. It plants a SYNTHETIC slot2.done
        # in the dry-run lock folder only, never under %USERPROFILE%\gpu-lock.
        lock_dir.mkdir(parents=True, exist_ok=True)
        slot2 = lock_dir / "slot2.done"
        if not slot2.exists():
            slot2.write_text(
                json.dumps({"owner": "SYNTHETIC", "slot": 2, "note": "planted by --dry-run"}) + "\n",
                encoding="utf-8",
                newline="\n",
            )
    else:
        home = Path(os.environ.get("USERPROFILE") or Path.home())
        lock_dir = (args.lock_dir or (home / "gpu-lock")).resolve()
        results_name = RAW_NOTHINK_NAME if args.think_off else RAW_NAME
        results_file = (args.results_file or (root / "results" / "raw" / results_name)).resolve()
        ops = RealOps()
        clock = RealClock()
    log_dir = out / "logs" / stamp
    cfg = Config(
        repo_root=root,
        out=out,
        results_file=results_file,
        lock_dir=lock_dir,
        phase_a_start=phase_a_start or clock.now(),
        phase_a_deadline=args.phase_a_deadline,
        phase_a_gate_deadline=args.phase_a_gate_deadline,
        phase_b_start=args.phase_b_start,
        phase_b_deadline=phase_b_deadline,
        phase_a_budget_s=args.phase_a_budget_s,
        min_run_s=args.min_run_s,
        supersede_skipped_slot4=not args.keep_skipped_slot4,
        abandon_grace_s=args.abandon_grace_s,
        no_cap=args.no_cap or args.follow_up or args.think_off,
        follow_up=args.follow_up,
        think_off=args.think_off,
        include_negative_control=args.think_off or args.follow_up,
        workers=max(1, min(3, args.workers)),
        stop_live_pid=args.stop_live_pid,
        stop_file=args.stop_file,
        start_gate=args.start_gate
        if args.start_gate is not None
        else (None if (args.follow_up or args.think_off or args.stop_live_pid or args.stop_file) else "slot2.done"),
        gate_markers=list(args.gate_markers or ([SLOT12A_GATE] if args.follow_up else [])),
        allow_idle_gate=bool(args.follow_up or args.think_off or args.gate_markers),
        done_marker=args.done_marker
        or (SLOT12A_DONE if args.follow_up else "slot4.done"),
        honor_preempt=bool(
            args.follow_up
            or args.think_off
            or args.done_marker in {SLOT12A_DONE, SLOT13_DONE}
        ),
        preempt_marker=(
            SLOT13_PAUSED
            if (args.done_marker == SLOT13_DONE or (args.think_off and args.done_marker != SLOT12A_DONE))
            else PREEMPT_MARKER
        ),
        allow_display_procs=bool(args.allow_display_procs),
        dry_run=args.dry_run,
        dry_episode_s=args.dry_episode_s,
        log_dir=log_dir,
    )
    runner = Runner(cfg, ops, clock, make_executor=dry_run_executor if args.dry_run else None)
    if hasattr(signal, "SIGBREAK"):
        signal.signal(signal.SIGBREAK, lambda *_: runner.stop_flag.set())  # type: ignore[attr-defined]
    signal.signal(signal.SIGTERM, lambda *_: runner.stop_flag.set())
    return runner.main()


if __name__ == "__main__":
    sys.exit(main())
