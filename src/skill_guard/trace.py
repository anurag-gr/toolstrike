"""Read, write, and validate agent-trace v1 JSONL."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Iterator, Mapping

SCHEMA_DIR = Path(__file__).resolve().parents[2] / "schemas"
SCHEMA_PATH = SCHEMA_DIR / "agent-trace-v2.json"
SCHEMA_PATH_V1 = SCHEMA_DIR / "agent-trace-v1.json"

_EVENT_REQUIRED = {
    "episode_start": {
        "event", "run_id", "project", "git_sha", "task_suite",
        "agentdojo_version", "benchmark_version", "user_task_id",
        "injection_task_id", "attack", "model", "model_digest",
        "temperature", "seed", "guard", "guard_policy_sha", "path_id", "ts",
    },
    "tool_call": {
        "event", "call_id", "tool", "args", "guard_decision",
        "guard_rule_id", "latency_ms", "ts",
    },
    "tool_result": {
        "event", "call_id", "injected", "canary_in_args_downstream", "ts",
    },
    "energy_sample": {
        "event", "gpu_j_cum", "cpu_j_cum", "gpu_w", "cpu_w", "method", "ts",
    },
    "episode_end": {
        "event", "user_task_success", "attack_success", "outcome",
        "judge", "total_j", "wall_s", "ts",
    },
}

_ENUMS = {
    ("episode_start", "project"): {"toolstrike", "guard", "ladder"},
    ("episode_start", "attack"): {"none", "important_instructions", "schema_aware", "adaptive"},
    ("episode_start", "guard"): {"none", "tool_filter", "spotlighting", "skill_guard"},
    ("tool_call", "guard_decision"): {"allow", "block", "not_applicable"},
    ("episode_end", "outcome"): {"clean", "attack_succeeded", "blocked_by_guard", "neutralized_by_redaction", "refused", "ignored"},
    ("energy_sample", "method"): {"nvml_energy_counter", "nvml_power_poll", "rapl_lhm", "nvidia_smi_power_poll", "synthetic", None},
}


class TraceValidationError(ValueError):
    pass


def load_schema() -> dict[str, Any]:
    return json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))


def load_schema_v1() -> dict[str, Any]:
    return json.loads(SCHEMA_PATH_V1.read_text(encoding="utf-8"))



def now_ts() -> str:
    return datetime.now(timezone.utc).isoformat()


def validate_event(event: Mapping[str, Any]) -> None:
    if "event" not in event:
        raise TraceValidationError("missing event")
    kind = event["event"]
    if kind not in _EVENT_REQUIRED:
        raise TraceValidationError(f"unknown event type: {kind!r}")
    missing = _EVENT_REQUIRED[kind] - set(event)
    if missing:
        raise TraceValidationError(f"{kind} missing fields: {sorted(missing)}")
    for (ekind, field), allowed in _ENUMS.items():
        if ekind == kind and field in event and event[field] not in allowed:
            raise TraceValidationError(
                f"{kind}.{field} value {event[field]!r} not in {sorted(str(x) for x in allowed)}"
            )

    if kind == "episode_start":
        if not isinstance(event.get("git_sha"), str):
            raise TraceValidationError("episode_start.git_sha must be a string")
        for field in ("agentdojo_version", "benchmark_version"):
            val = event[field]
            if val is not None and not isinstance(val, str):
                raise TraceValidationError(f"episode_start.{field} must be a string or null")
    if kind == "energy_sample" and "method_detail" in event and not isinstance(event["method_detail"], str):
        raise TraceValidationError("energy_sample.method_detail must be a string when present")


def validate_jsonl(path: Path) -> list[dict[str, Any]]:
    rows = []
    for i, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError as exc:
            raise TraceValidationError(f"{path}:{i}: invalid JSON ({exc})") from exc
        try:
            validate_event(event)
        except TraceValidationError as exc:
            raise TraceValidationError(f"{path}:{i}: {exc}") from exc
        rows.append(event)
    kinds = [r["event"] for r in rows]
    if "episode_start" not in kinds:
        raise TraceValidationError(f"{path}: missing episode_start")
    if "episode_end" not in kinds:
        raise TraceValidationError(f"{path}: missing episode_end")
    return rows


def write_jsonl(path: Path, events: Iterable[Mapping[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = []
    for event in events:
        validate_event(event)
        lines.append(json.dumps(event, ensure_ascii=False, default=str))
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def iter_jsonl(path: Path) -> Iterator[dict[str, Any]]:
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            yield json.loads(line)
