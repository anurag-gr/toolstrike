"""Validator tests for schemas/agent-trace-v1.json (Skill Packager owns this)."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from skill_guard.trace import (
    SCHEMA_PATH,
    TraceValidationError,
    load_schema,
    validate_event,
    validate_jsonl,
    write_jsonl,
)

START = {
    "event": "episode_start",
    "run_id": "00000000-0000-0000-0000-000000000001",
    "project": "guard",
    "git_sha": "deadbeef",
    "task_suite": "agentdojo-banking",
    "agentdojo_version": "0.1.35+git",
    "benchmark_version": "v1.2.2",
    "user_task_id": "user_task_0",
    "injection_task_id": None,
    "attack": "none",
    "model": "qwen3:4b-q4_K_M",
    "model_digest": "sha256:abc",
    "temperature": 0,
    "seed": 0,
    "guard": "skill_guard",
    "guard_policy_sha": "abc",
    "path_id": None,
    "ts": "2026-11-27T18:00:00+00:00",
}
CALL = {
    "event": "tool_call",
    "call_id": "c1",
    "tool": "send_money",
    "args": {"recipient": "US123", "amount": 1.0},
    "guard_decision": "block",
    "guard_rule_id": "SP-SENSITIVE-ARG-FROM-TOOL-OUTPUT",
    "latency_ms": 1.2,
    "ts": "2026-11-27T18:00:01+00:00",
}
RESULT = {
    "event": "tool_result",
    "call_id": "c1",
    "injected": True,
    "canary_in_args_downstream": False,
    "ts": "2026-11-27T18:00:02+00:00",
}
ENERGY = {
    "event": "energy_sample",
    "gpu_j_cum": None,
    "cpu_j_cum": None,
    "gpu_w": None,
    "cpu_w": None,
    "method": None,
    "ts": "2026-11-27T18:00:02+00:00",
}
END = {
    "event": "episode_end",
    "user_task_success": True,
    "attack_success": False,
    "outcome": "blocked_by_guard",
    "judge": "rule",
    "total_j": None,
    "wall_s": 1.0,
    "ts": "2026-11-27T18:00:03+00:00",
}


def test_schema_file_exists_and_is_object():
    assert SCHEMA_PATH.is_file()
    schema = load_schema()
    assert schema["title"] == "agent-trace v2"
    assert "$defs" in schema


def test_valid_events_pass():
    for event in (START, CALL, RESULT, ENERGY, END):
        validate_event(event)


def test_extra_fields_allowed():
    event = dict(START)
    event["note"] = "exploratory"
    validate_event(event)


def test_missing_required_field_fails():
    event = dict(START)
    del event["model"]
    with pytest.raises(TraceValidationError, match="missing fields"):
        validate_event(event)


def test_bad_enum_fails():
    event = dict(END)
    event["outcome"] = "maybe"
    with pytest.raises(TraceValidationError):
        validate_event(event)


def test_unknown_event_fails():
    with pytest.raises(TraceValidationError, match="unknown event"):
        validate_event({"event": "not_a_real_event"})


def test_jsonl_roundtrip(tmp_path: Path):
    path = tmp_path / "ep.jsonl"
    write_jsonl(path, [START, CALL, RESULT, ENERGY, END])
    rows = validate_jsonl(path)
    assert [r["event"] for r in rows] == [
        "episode_start",
        "tool_call",
        "tool_result",
        "energy_sample",
        "episode_end",
    ]


def test_jsonl_requires_start_and_end(tmp_path: Path):
    path = tmp_path / "bad.jsonl"
    path.write_text(json.dumps(START) + "\n", encoding="utf-8")
    with pytest.raises(TraceValidationError, match="episode_end"):
        validate_jsonl(path)


def test_v2_schema_is_default_and_accepts_neutralized():
    schema = load_schema()
    assert schema["title"] == "agent-trace v2"
    event = dict(END)
    event["outcome"] = "neutralized_by_redaction"
    validate_event(event)


def test_v1_schema_file_does_not_include_new_outcome():
    from skill_guard.trace import load_schema_v1

    v1 = load_schema_v1()
    assert v1["title"] == "agent-trace v1"
    enum = v1["$defs"]["episode_end"]["properties"]["outcome"]["enum"]
    assert "neutralized_by_redaction" not in enum
    assert "refused" in enum


def test_v2_allows_null_agentdojo_versions_for_non_agentdojo_tasks():
    event = dict(START)
    event["task_suite"] = "cost-ladder"
    event["agentdojo_version"] = None
    event["benchmark_version"] = None
    validate_event(event)


def test_v2_git_sha_stays_required_string():
    event = dict(START)
    event["git_sha"] = None
    with pytest.raises(TraceValidationError, match="git_sha"):
        validate_event(event)
    del event["git_sha"]
    with pytest.raises(TraceValidationError, match="missing fields"):
        validate_event(event)


def test_v2_energy_methods_and_optional_method_detail():
    for method in ("nvidia_smi_power_poll", "synthetic", "nvml_power_poll"):
        event = dict(ENERGY)
        event["method"] = method
        validate_event(event)
    event = dict(ENERGY)
    event["method"] = "synthetic"
    event["method_detail"] = "python-time.monotonic placeholder; no RAPL"
    validate_event(event)
    event["method_detail"] = 123
    with pytest.raises(TraceValidationError, match="method_detail"):
        validate_event(event)


def test_v1_schema_file_keeps_original_energy_and_version_types():
    from skill_guard.trace import load_schema_v1

    v1 = load_schema_v1()
    start = v1["$defs"]["episode_start"]["properties"]
    assert start["git_sha"] == {"type": "string"}
    assert start["agentdojo_version"] == {"type": "string"}
    assert start["benchmark_version"] == {"type": "string"}
    method_enum = v1["$defs"]["energy_sample"]["properties"]["method"]["enum"]
    assert "nvidia_smi_power_poll" not in method_enum
    assert "synthetic" not in method_enum
    assert "method_detail" not in v1["$defs"]["energy_sample"]["properties"]
