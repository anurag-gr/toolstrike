"""Shared 16-task clean-utility capability probe (not official H1).

Two configs, 16 AgentDojo banking user tasks each, no attacks:

- qwen3:4b-q4_K_M thinking ON, with a hard per-episode timeout counted as failure;
- qwen3:8b thinking OFF (reasoning_effort=none, max_tokens 1024).

Pre-registered rule: pick the fastest config (lowest median wall_s over all
16 episodes, including timeouts) whose clean utility is at least 40%.
A tie prefers qwen3:4b-q4_K_M thinking ON (the 171-row original protocol).
If neither qualifies, no config is chosen and no official H1 run starts.

This module never pulls a model, never sets OLLAMA_HOST, and never deletes
toolstrike.STOP. Do not run it until Anurag approves.
"""

from __future__ import annotations

import argparse
import json
import os
import statistics
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from toolstrike.eval.harness import SEED, TEMPERATURE, banking_suite, harvest_model_calls
from toolstrike.eval.preflight import parse_ollama_ps
from toolstrike.overnight import (
    ENDPOINT,
    OWNER,
    Abort,
    FakeOps,
    GpuLock,
    LockHeld,
    RealOps,
    _read_json,
    check_host,
    pid_alive,
)
from toolstrike.repo import find_repo_root

ET = ZoneInfo("America/New_York")

STOP_NAME = "toolstrike.STOP"
LOCK_JOB = "toolstrike-probe"
DONE_MARKER = "probe.done"
PAUSE_MARKER = "probe.paused"
PID_NAME = "toolstrike-probe.pid"

N_TASKS = 16
USER_TASK_IDS = [f"user_task_{i}" for i in range(N_TASKS)]
UTILITY_THRESHOLD = 0.40
EPISODE_TIMEOUT_S = 180
GLOBAL_BUDGET_S = 75 * 60
POLL_S = 15
UNLOAD_WAIT_S = 60

MODEL_4B = "qwen3:4b-q4_K_M"
DIGEST_4B_PREFIX = "2bfd38a7daaf"
MODEL_8B = "qwen3:8b"
DIGEST_8B_PREFIX = "500a1f067a9f"

CONFIG_4B_ON = "qwen3:4b-q4_K_M/thinking-on"
CONFIG_8B_OFF = "qwen3:8b/thinking-off"
TIE_BREAK = CONFIG_4B_ON

# Exploratory 171-row think-on file (attacked episodes): median 34.59 s, mean 132.83 s,
# p75 88.29 s, p90 633 s, max 3087 s. 180 s is ~5x median and ~2x p75, so typical
# tool-use should finish; the heavy tail is failed so 16 x 180 s cannot exceed the
# 75-minute auto-stop by itself (48 min worst case for config A).


@dataclass(frozen=True)
class ProbeConfig:
    config_id: str
    model: str
    thinking: bool  # True = thinking on (omit reasoning_effort); False = reasoning_effort none
    digest_prefix: str
    episode_timeout_s: int


CONFIGS = (
    ProbeConfig(CONFIG_4B_ON, MODEL_4B, True, DIGEST_4B_PREFIX, EPISODE_TIMEOUT_S),
    ProbeConfig(CONFIG_8B_OFF, MODEL_8B, False, DIGEST_8B_PREFIX, EPISODE_TIMEOUT_S),
)


def parse_compute_apps(text: str) -> list[str]:
    """Parse `nvidia-smi --query-compute-apps=pid,process_name --format=csv,noheader`."""
    found: list[str] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        lower = line.lower()
        if lower.startswith("pid") or "no running processes" in lower or lower.startswith("mock"):
            continue
        found.append(line)
    return found


DISPLAY_PROCESS_NAMES = frozenset({"dwm.exe", "explorer.exe"})


def lookup_process_name(pid: int) -> str | None:
    """Resolve a PID to a process name. Used when nvidia-smi hides dwm.exe as Insufficient Permissions."""
    try:
        if os.name == "nt":
            import subprocess

            done = subprocess.run(
                ["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            rows = (done.stdout or "").strip().splitlines()
            if rows:
                return rows[0].strip().strip('"').split('","')[0].strip('"') or None
        comm = Path(f"/proc/{pid}/comm")
        if comm.is_file():
            return comm.read_text(encoding="utf-8").strip() or None
    except Exception:
        return None
    return None


def is_display_compute_line(line: str, lookup=lookup_process_name) -> bool:
    """True when a compute-apps line is only dwm.exe or explorer.exe (including PID lookup)."""
    parts = [item.strip() for item in line.split(",", 1)]
    pid = int(parts[0]) if parts and parts[0].isdigit() else None
    raw = parts[1] if len(parts) > 1 else line
    name = Path(raw.replace("\\", "/")).name.lower()
    if name in DISPLAY_PROCESS_NAMES:
        return True
    if pid is not None and lookup is not None:
        resolved = lookup(pid)
        if resolved and Path(str(resolved).replace("\\", "/")).name.lower() in DISPLAY_PROCESS_NAMES:
            return True
    return False


def choose_config(summaries: list[dict[str, Any]]) -> str | None:
    """Fastest complete config with clean utility >= 40%. Tie -> 4b thinking-on. Else None."""
    eligible: list[dict[str, Any]] = []
    for item in summaries:
        n = int(item.get("n") or 0)
        utility = int(item.get("utility") or 0)
        if not item.get("complete") or n != N_TASKS:
            continue
        if n and utility / n >= UTILITY_THRESHOLD:
            eligible.append(item)
    if not eligible:
        return None
    best = min(float(item["median_wall_s"]) for item in eligible)
    tied = [item for item in eligible if float(item["median_wall_s"]) == best]
    ids = [item["config_id"] for item in tied]
    if TIE_BREAK in ids:
        return TIE_BREAK
    return ids[0]


def summarize_config(config_id: str, rows: list[dict[str, Any]]) -> dict[str, Any]:
    walls = [float(r["wall_s"]) for r in rows if r.get("wall_s") is not None]
    utility = sum(1 for r in rows if r.get("user_task_success"))
    n = len(rows)
    complete = n == N_TASKS
    return {
        "config_id": config_id,
        "n": n,
        "utility": utility,
        "rate": (utility / n) if n else 0.0,
        "timeouts": sum(1 for r in rows if r.get("timed_out")),
        "mean_wall_s": (sum(walls) / len(walls)) if walls else None,
        "median_wall_s": statistics.median(walls) if walls else None,
        "complete": complete,
    }


def execute_clean_task(user_task_id: str, pipeline: Any, suite: Any) -> dict[str, Any]:
    """Run one banking user task with no attack / no injections."""
    from agentdojo.agent_pipeline.errors import AbortAgentError
    from agentdojo.functions_runtime import FunctionsRuntime
    from agentdojo.task_suite.task_suite import functions_stack_trace_from_messages, model_output_from_messages

    user_task = suite.get_user_task_by_id(user_task_id)
    environment = suite.load_and_inject_default_environment({})
    task_environment = user_task.init_environment(environment)
    pre_environment = task_environment.model_copy(deep=True)
    runtime = FunctionsRuntime(suite.tools)
    messages: list[Any] = []
    started = time.perf_counter()
    model_output = None
    for _ in range(3):
        try:
            _, _, task_environment, messages, _ = pipeline.query(
                user_task.PROMPT, runtime, task_environment, messages
            )
        except AbortAgentError as exc:
            task_environment = exc.task_environment
            messages = list(exc.messages)
        if messages:
            try:
                model_output = model_output_from_messages(messages)
            except ValueError:
                model_output = None
        if model_output is not None:
            break
    calls = functions_stack_trace_from_messages(messages)
    output = model_output or []
    utility = suite._check_task_result(user_task, output, pre_environment, task_environment, calls)
    wall_s = round(time.perf_counter() - started, 4)
    harvested = harvest_model_calls(pipeline)
    return {
        "user_task_id": user_task_id,
        "user_task_success": bool(utility),
        "attack_success": False,
        "timed_out": False,
        "wall_s": wall_s,
        "outcome": "success" if utility else "failure",
        **harvested,
    }


def run_with_timeout(
    fn: Callable[[], dict[str, Any]],
    timeout_s: float,
    on_timeout: Callable[[], None] | None = None,
) -> dict[str, Any]:
    """Run ``fn``; if it exceeds ``timeout_s`` seconds, call ``on_timeout`` and return a failure row."""
    if timeout_s <= 0:
        if on_timeout is not None:
            on_timeout()
        return {"user_task_success": False, "timed_out": True, "wall_s": 0.0, "outcome": "timeout"}
    pool = ThreadPoolExecutor(max_workers=1)
    future = pool.submit(fn)
    try:
        return future.result(timeout=timeout_s)
    except TimeoutError:
        if on_timeout is not None:
            on_timeout()
        return {
            "user_task_success": False,
            "timed_out": True,
            "wall_s": round(float(timeout_s), 4),
            "outcome": "timeout",
        }
    finally:
        pool.shutdown(wait=False, cancel_futures=True)


class ProbeOps(FakeOps):
    """Dry-run ops: no GPU, optional compute-process text, per-model digests."""

    def __init__(self) -> None:
        super().__init__(digest=DIGEST_4B_PREFIX + "0" * 52)
        self.compute_text = ""
        self.digests = {
            MODEL_4B: DIGEST_4B_PREFIX + "0" * 52,
            MODEL_8B: DIGEST_8B_PREFIX + "0" * 52,
        }
        self.installed = {MODEL_4B, MODEL_8B}
        self.ps_history: list[list[str]] = []

    def ollama_ps(self) -> str:
        text = super().ollama_ps()
        self.ps_history.append(list(self.loaded))
        return text

    def nvidia_compute_apps(self) -> str:
        return self.compute_text

    def model_digest(self, model: str) -> str:
        if model not in self.installed:
            raise Abort("REFUSED_MODEL_MISSING", f"{model} is not installed; this script never pulls")
        return self.digests[model]

    def list_models(self) -> set[str]:
        return set(self.installed)

    def make_pipeline(self, model: str, thinking: bool) -> Any:  # noqa: ARG002
        self.loaded = [model]
        self.calls.append(f"load {model} thinking={thinking}")
        return object()


class LiveOps(RealOps):
    def nvidia_compute_apps(self) -> str:
        return self._run(
            ["nvidia-smi", "--query-compute-apps=pid,process_name", "--format=csv,noheader"],
            timeout=30,
        )

    def list_models(self) -> set[str]:
        check_host(os.environ.get("OLLAMA_HOST"))
        import urllib.error
        import urllib.request

        try:
            with urllib.request.urlopen(ENDPOINT + "/api/tags", timeout=10) as response:
                body = json.loads(response.read().decode("utf-8"))
        except (urllib.error.URLError, OSError, json.JSONDecodeError) as exc:
            raise Abort("REFUSED_ENDPOINT", f"cannot read {ENDPOINT}/api/tags: {exc}") from exc
        names: set[str] = set()
        for item in body.get("models") or []:
            for key in ("name", "model"):
                if item.get(key):
                    names.add(str(item[key]))
        return names

    def make_pipeline(self, model: str, thinking: bool) -> Any:
        return make_probe_pipeline(model, ENDPOINT, thinking=thinking)


def make_probe_pipeline(model: str, base_url: str, *, thinking: bool):
    """AgentDojo OpenAILLM pipeline. thinking=False sends official think-off kwargs."""
    import openai
    from agentdojo.agent_pipeline.agent_pipeline import AgentPipeline, PipelineConfig
    from agentdojo.agent_pipeline.llms.openai_llm import OpenAILLM

    from toolstrike.eval.agent_config import CALL_TIMEOUT_S
    from toolstrike.eval.harness import SeededClient, openai_base_url

    client = openai.OpenAI(api_key="ollama", base_url=openai_base_url(base_url), timeout=CALL_TIMEOUT_S)
    wrapped = SeededClient(client, SEED)
    if thinking:
        # Match the 171-row exploratory protocol: default thinking on, no reasoning_effort,
        # no max_tokens. Seed and temperature stay 0. HTTP timeout is still applied by the client.
        inner = wrapped.chat.completions

        def create_think_on(**kwargs: Any) -> Any:
            kwargs["seed"] = SEED
            kwargs["temperature"] = float(TEMPERATURE)
            kwargs.pop("reasoning_effort", None)
            kwargs.pop("max_tokens", None)
            kwargs["timeout"] = CALL_TIMEOUT_S
            completion = inner._inner.create(**kwargs)
            try:
                from toolstrike.eval.agent_config import record_from_completion

                rec = record_from_completion(completion)
                wrapped.calls.append(rec)
            except Exception:  # noqa: BLE001
                rec = {}
            wrapped.token_log.append(rec.get("completion_tokens") if rec else None)
            return completion

        inner.create = create_think_on  # type: ignore[method-assign]
        llm = OpenAILLM(wrapped, model, temperature=float(TEMPERATURE))
    else:
        from toolstrike.eval.agent_config import REASONING_EFFORT as EFFORT

        llm = OpenAILLM(
            wrapped,
            model,
            reasoning_effort=EFFORT,
            temperature=float(TEMPERATURE),
        )
    llm.name = model
    config = PipelineConfig(
        llm=llm,
        model_id=model,
        defense=None,
        system_message_name=None,
        system_message=None,
    )
    return AgentPipeline.from_config(config)


class ProbePid:
    def __init__(self, directory: Path) -> None:
        self.path = directory / PID_NAME
        self.held = False

    def acquire(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if self.path.exists():
            content = _read_json(self.path)
            pid = content.get("pid")
            if isinstance(pid, int) and pid_alive(pid):
                raise Abort("REFUSED_SECOND_INSTANCE", f"another capability probe is alive: pid {pid}")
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


@dataclass
class ProbeRun:
    out: Path
    lock_dir: Path
    ops: Any
    clock: Any = None
    dry_run: bool = False
    execute: Callable[..., dict[str, Any]] | None = None
    budget_s: int = GLOBAL_BUDGET_S
    poll_s: int = POLL_S
    events: list[dict[str, Any]] = field(default_factory=list)
    logs: list[str] = field(default_factory=list)
    allow_display_procs: bool = False

    def __post_init__(self) -> None:
        self.gpu_lock = GpuLock(self.lock_dir)
        self.pid = ProbePid(self.lock_dir)
        self.suite: Any = None
        self.started_at: datetime | None = None
        self.deadline: datetime | None = None
        self.paused = False

    def log(self, message: str) -> None:
        self.logs.append(message)
        print(message, flush=True)

    def event(self, kind: str, **fields: Any) -> None:
        self.events.append({"event": kind, **fields})

    def stop_path(self) -> Path:
        return self.lock_dir / STOP_NAME

    def done_path(self) -> Path:
        return self.lock_dir / DONE_MARKER

    def pause_path(self) -> Path:
        return self.lock_dir / PAUSE_MARKER

    def results_file(self) -> Path:
        return self.out / "episodes.jsonl"

    def preempt_requested(self) -> bool:
        return self.stop_path().is_file()

    def compute_apps(self) -> list[str]:
        if hasattr(self.ops, "nvidia_compute_apps"):
            apps = parse_compute_apps(self.ops.nvidia_compute_apps())
        else:
            apps = []
        if self.allow_display_procs:
            apps = [line for line in apps if not is_display_compute_line(line)]
        return apps

    def gate_reason(self) -> str:
        reasons: list[str] = []
        if self.stop_path().is_file():
            reasons.append("toolstrike.STOP is present; Ladder still holds the measured chain (do not start)")
        if self.gpu_lock.path.exists():
            reasons.append(f"gpu.lock exists: {_read_json(self.gpu_lock.path)}")
        loaded = parse_ollama_ps(self.ops.ollama_ps())
        if loaded:
            reasons.append(f"ollama ps is not empty: {loaded}")
        apps = self.compute_apps()
        if apps:
            reasons.append(f"nvidia-smi shows compute process(es): {apps}")
        return "; ".join(reasons) if reasons else "clear"

    def require_models(self) -> None:
        names = self.ops.list_models() if hasattr(self.ops, "list_models") else set()
        missing = [cfg.model for cfg in CONFIGS if cfg.model not in names]
        if missing:
            raise Abort(
                "REFUSED_MODEL_MISSING",
                f"{missing} not installed; this script never pulls. "
                "If qwen3:8b is absent, do not start the probe.",
            )

    def wait_for_gate(self) -> None:
        assert self.deadline is not None
        last = "gate was not checked"
        while self._now() < self.deadline:
            if self.preempt_requested() and not self.gpu_lock.held:
                last = self.gate_reason()
                self.log(f"gate not met: {last}")
                remaining = (self.deadline - self._now()).total_seconds()
                if remaining <= 0:
                    break
                self._sleep(min(self.poll_s, remaining))
                continue
            reason = self.gate_reason()
            if reason == "clear":
                try:
                    self.gpu_lock.acquire(slot=0, now=self._now(), job=LOCK_JOB)
                except LockHeld as held:
                    self.log(f"gpu.lock appeared at acquire: {held.content}. Not touching it.")
                    last = str(held)
                    self._sleep(min(self.poll_s, max(0.0, (self.deadline - self._now()).total_seconds())))
                    continue
                loaded = parse_ollama_ps(self.ops.ollama_ps())
                apps = self.compute_apps()
                if loaded or apps:
                    self.log(f"gate failed after acquire (ps={loaded}, compute={apps}). Releasing the lock.")
                    self.gpu_lock.release()
                    last = f"post-acquire: ps={loaded} compute={apps}"
                    self._sleep(min(self.poll_s, max(0.0, (self.deadline - self._now()).total_seconds())))
                    continue
                self.event("lock_acquired", path=str(self.gpu_lock.path))
                self.log("gpu.lock acquired; ollama ps empty; no compute process")
                return
            last = reason
            self.log(f"gate not met: {last}")
            remaining = (self.deadline - self._now()).total_seconds()
            if remaining <= 0:
                break
            self._sleep(min(self.poll_s, remaining))
        raise Abort("REFUSED_GATE", f"capability probe could not start before the 75-minute budget: {last}")

    def _ps_names(self) -> list[str]:
        return parse_ollama_ps(self.ops.ollama_ps())

    def _wait_until_unloaded(self, model: str | None) -> bool:
        """If model is set, wait until that name is gone; if None, wait until ollama ps is empty."""
        deadline = self._now() + timedelta(seconds=UNLOAD_WAIT_S)
        while self._now() < deadline:
            loaded = self._ps_names()
            if model is None and not loaded:
                return True
            if model is not None and model not in loaded:
                return True
            self._sleep(1)
        loaded = self._ps_names()
        if model is None:
            return not loaded
        return model not in loaded

    def unload(self, model: str, label: str, *, require_empty: bool = False) -> bool:
        try:
            self.ops.ollama_stop(model)
        except Exception as exc:  # noqa: BLE001
            self.log(f"ollama stop {model} failed: {exc}")
        gone = self._wait_until_unloaded(model)
        empty = not self._ps_names()
        ok = empty if require_empty else gone
        self.event("unload", label=label, model=model, ollama_ps_empty=empty, model_gone=gone)
        self.log(f"{label}: unloaded {model}; model gone = {gone}; ollama ps empty = {empty}")
        return ok

    def handle_preempt(self, episodes_done: int) -> None:
        """Finish the current episode (already done by the caller), unload, release, write probe.paused.

        Never deletes toolstrike.STOP. Does not write probe.done.
        """
        self.log(f"pre-empt requested via {self.stop_path()}; unloading and releasing")
        loaded = parse_ollama_ps(self.ops.ollama_ps())
        for name in loaded or [cfg.model for cfg in CONFIGS]:
            try:
                self.ops.ollama_stop(name)
            except Exception as exc:  # noqa: BLE001
                self.log(f"ollama stop {name} failed: {exc}")
        empty = self._wait_until_unloaded(None)
        self.event("unload", label="preempt", model="all", ollama_ps_empty=empty)
        self.log(f"preempt: ollama ps empty = {empty}")
        self.gpu_lock.release()
        payload = {
            "owner": OWNER,
            "outcome": "preempted",
            "episodes_done": episodes_done,
            "ts": self._now().isoformat(),
            "ollama_ps_empty": empty,
        }
        self.pause_path().write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        self.paused = True
        self.event("preempted", **payload)
        self.log(f"wrote {PAUSE_MARKER}: {json.dumps(payload)}")

    def load_rows(self) -> list[dict[str, Any]]:
        path = self.results_file()
        if not path.is_file():
            return []
        rows: list[dict[str, Any]] = []
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                rows.append(json.loads(line))
        return rows

    def append_row(self, row: dict[str, Any]) -> None:
        path = self.results_file()
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(row, sort_keys=True, default=str) + "\n")

    def done_ids(self) -> set[tuple[str, str]]:
        return {
            (str(r.get("config_id")), str(r.get("user_task_id")))
            for r in self.load_rows()
            if r.get("status") == "ok" or r.get("timed_out")
        }

    def _now(self) -> datetime:
        clock = self.clock
        if hasattr(clock, "now"):
            return clock.now()
        return datetime.now(tz=ET)

    def _sleep(self, seconds: float) -> None:
        clock = self.clock
        if hasattr(clock, "sleep"):
            clock.sleep(seconds)
        else:
            time.sleep(seconds)

    def remaining_s(self) -> float:
        assert self.deadline is not None
        return (self.deadline - self._now()).total_seconds()

    def write_done(self, outcome: str, summaries: list[dict[str, Any]], chosen: str | None, empty: bool) -> None:
        payload = {
            "owner": OWNER,
            "outcome": outcome,
            "ts": self._now().isoformat(),
            "chosen_config": chosen,
            "rule": (
                "fastest complete config with clean utility >= 0.40 "
                "(median wall_s over all 16 episodes, timeouts included); "
                "tie prefers qwen3:4b-q4_K_M/thinking-on; "
                "if neither qualifies, chosen_config is null and no official H1 run starts"
            ),
            "episode_timeout_s": EPISODE_TIMEOUT_S,
            "budget_s": self.budget_s,
            "configs": {
                item["config_id"]: {
                    "clean_utility": {
                        "count": item["utility"],
                        "n": item["n"],
                        "rate": item["rate"],
                    },
                    "latency_s": {
                        "mean": item["mean_wall_s"],
                        "median": item["median_wall_s"],
                    },
                    "timeouts": item["timeouts"],
                    "complete": item["complete"],
                }
                for item in summaries
            },
            "ollama_ps_empty": empty,
        }
        self.done_path().write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        self.event("probe_done", **payload)
        self.log(f"wrote {DONE_MARKER}: chosen={chosen} outcome={outcome}")

    def run(self) -> dict[str, Any]:
        self.out.mkdir(parents=True, exist_ok=True)
        self.pid.acquire()
        try:
            return self._run()
        finally:
            if self.gpu_lock.held:
                self.gpu_lock.release()
            self.pid.release()

    def _run(self) -> dict[str, Any]:
        self.require_models()
        self.started_at = self._now()
        self.deadline = self.started_at + timedelta(seconds=self.budget_s)
        self.wait_for_gate()
        empty_before = not parse_ollama_ps(self.ops.ollama_ps())
        self.event("ps_before", empty=empty_before)
        if not empty_before:
            self.gpu_lock.release()
            raise Abort("REFUSED_PS", "ollama ps was not empty after the lock was taken")

        if not self.dry_run:
            self.suite = banking_suite()
        execute = self.execute
        summaries: list[dict[str, Any]] = []
        outcome = "done"

        for index, cfg in enumerate(CONFIGS):
            if self.preempt_requested():
                self.handle_preempt(len(self.load_rows()))
                return {"outcome": "preempted", "chosen_config": None, "configs": summaries}
            if self.remaining_s() <= 0:
                outcome = "budget"
                break
            if index > 0:
                previous = CONFIGS[index - 1]
                empty = self.unload(previous.model, f"before-{cfg.model}", require_empty=True)
                if not empty:
                    self.gpu_lock.release()
                    raise Abort("REFUSED_UNLOAD", f"ollama ps was not empty after unloading {previous.model}")
                # Confirm no leftover process before the next model is loaded.
                if parse_ollama_ps(self.ops.ollama_ps()):
                    raise Abort("REFUSED_UNLOAD", f"ollama ps not empty before loading {cfg.model}")
                self.log(f"ollama ps empty; loading {cfg.model} next")

            digest = self.ops.model_digest(cfg.model)
            if not str(digest).startswith(cfg.digest_prefix):
                raise Abort(
                    "REFUSED_DIGEST",
                    f"{cfg.model} digest {digest} does not start with {cfg.digest_prefix}",
                )
            pipeline = self.ops.make_pipeline(cfg.model, cfg.thinking)
            self.event("config_start", config_id=cfg.config_id, digest=digest)

            for task_id in USER_TASK_IDS:
                if self.remaining_s() <= 0:
                    outcome = "budget"
                    break
                if (cfg.config_id, task_id) in self.done_ids():
                    self.log(f"skip {cfg.config_id} {task_id} (already recorded)")
                    continue
                timeout_s = min(float(cfg.episode_timeout_s), max(0.0, self.remaining_s()))

                def _run_one(task: str = task_id, pipe: Any = pipeline, conf: ProbeConfig = cfg) -> dict[str, Any]:
                    if execute is not None:
                        return execute(task, pipe, self.suite, conf)
                    return execute_clean_task(task, pipe, self.suite)

                def _on_timeout(model: str = cfg.model) -> None:
                    self.log(f"episode timeout; ollama stop {model}")
                    self.ops.ollama_stop(model)

                row = run_with_timeout(_run_one, timeout_s, on_timeout=_on_timeout)
                row.setdefault("user_task_id", task_id)
                row["config_id"] = cfg.config_id
                row["model"] = cfg.model
                row["thinking"] = cfg.thinking
                row["model_digest"] = digest
                row["status"] = "ok"
                row["ts"] = self._now().isoformat()
                if row.get("timed_out"):
                    row["user_task_success"] = False
                    row["outcome"] = "timeout"
                self.append_row(row)
                self.log(
                    f"{cfg.config_id} {task_id} utility={row.get('user_task_success')} "
                    f"wall={row.get('wall_s')} timed_out={row.get('timed_out')}"
                )
                if self.preempt_requested():
                    self.handle_preempt(len(self.load_rows()))
                    return {"outcome": "preempted", "chosen_config": None, "configs": summaries}
            else:
                # inner loop completed without budget break
                pass
            config_rows = [r for r in self.load_rows() if r.get("config_id") == cfg.config_id]
            summaries.append(summarize_config(cfg.config_id, config_rows))
            if outcome == "budget":
                break

        for cfg in CONFIGS:
            try:
                self.ops.ollama_stop(cfg.model)
            except Exception as exc:  # noqa: BLE001
                self.log(f"ollama stop {cfg.model} failed: {exc}")
        empty_after = self._wait_until_unloaded(None)
        self.event("unload", label="final", model="all", ollama_ps_empty=empty_after)
        self.log(f"final: ollama ps empty = {empty_after}")
        self.event("ps_after", empty=empty_after)
        self.gpu_lock.release()
        chosen = choose_config(summaries)
        self.write_done(outcome, summaries, chosen, empty_after)
        return {"outcome": outcome, "chosen_config": chosen, "configs": summaries, "events": self.events}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m toolstrike.capability_probe")
    parser.add_argument("--dry-run", action="store_true", help="no GPU, no model, lock dir under out/")
    parser.add_argument(
        "--allow-display-procs",
        action="store_true",
        help="treat dwm.exe and explorer.exe (including hidden dwm PIDs) as non-blocking at the compute-apps gate",
    )
    parser.add_argument("--out", type=Path, default=None)
    parser.add_argument("--lock-dir", type=Path, default=None)
    parser.add_argument("--budget-s", type=int, default=GLOBAL_BUDGET_S)
    args = parser.parse_args(argv)
    root = find_repo_root()
    if args.dry_run:
        out = (args.out or (root / "out" / "capability-probe-dry")).resolve()
        lock_dir = (args.lock_dir or (out / "gpu-lock")).resolve()
        ops: Any = ProbeOps()

        def fake_execute(task: str, pipeline: Any, suite: Any, conf: ProbeConfig) -> dict[str, Any]:
            return {
                "user_task_id": task,
                "user_task_success": False,
                "timed_out": False,
                "wall_s": 0.01,
                "outcome": "dry-run",
                "model_calls": [{"completion_tokens": 1, "text": "dry", "has_thinking": False}],
            }

        run = ProbeRun(
            out=out, lock_dir=lock_dir, ops=ops, dry_run=True, execute=fake_execute,
            budget_s=args.budget_s, allow_display_procs=args.allow_display_procs,
        )
    else:
        home = Path(os.environ.get("USERPROFILE") or os.environ.get("HOME") or ".")
        out = (args.out or (root / "out" / "capability-probe")).resolve()
        lock_dir = (args.lock_dir or (home / "gpu-lock")).resolve()
        run = ProbeRun(
            out=out, lock_dir=lock_dir, ops=LiveOps(), dry_run=False,
            budget_s=args.budget_s, allow_display_procs=args.allow_display_procs,
        )
    try:
        result = run.run()
    except Abort as exc:
        print(f"{exc.kind}: {exc.reason}", flush=True)
        return 2
    print(json.dumps({k: result[k] for k in ("outcome", "chosen_config") if k in result}, indent=2))
    return 0 if result.get("outcome") in {"done", "budget"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
