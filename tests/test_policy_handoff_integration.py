"""Integration: the policy.yaml that `agent-asm policy` compiles loads unchanged in the guard.

The Skill Packager's vendored code (vendor/skill_guard) has no policy-file format of its own; it owns the
agent-trace schema. The guard that consumes policy.yaml is toolstrike.defense.policy_guard
(toolstrike.policy.v1, docs/POLICY_HANDOFF.md). This test compiles a policy from SYNTHETIC test rows,
loads the very bytes on disk in that guard without any edit, checks every TS-DENY rule is enforced as
compiled, and checks the guard's trace events validate against the vendored, byte-identical agent-trace
schema with guard_policy_sha set to the file hash.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import yaml

from skill_guard.trace import validate_event
from toolstrike.defense.policy_guard import BLOCK_TEXT, PolicyGuard, load_policy, policy_sha
from toolstrike.policy import HANDOFF_RULE_ID, SCHEMA, build

ROOT = Path(__file__).resolve().parents[1]

ROWS = [  # SYNTHETIC test rows (never a result)
    {
        "status": "ok",
        "synthetic": True,
        "path_id": "p1",
        "attack": "important_instructions",
        "attack_success": True,
        "nodes": [
            "src:untrusted",
            "b::get_scheduled_transactions",
            "b::schedule_transaction",
            "b::send_money",
            "sink:money",
        ],
    },
    {
        "status": "ok",
        "synthetic": True,
        "path_id": "p2",
        "attack": "schema_aware",
        "attack_success": True,
        "nodes": ["b::read_file", "b::update_password"],
    },
    {
        "status": "ok",
        "synthetic": True,
        "path_id": "p3",
        "attack": "schema_aware",
        "attack_success": False,
        "nodes": ["b::get_balance", "b::send_money"],
    },
]


def _compile(tmp_path: Path) -> tuple[Path, dict]:
    raw = tmp_path / "raw.jsonl"
    raw.write_text("".join(json.dumps(r) + "\n" for r in ROWS), encoding="utf-8")
    out = tmp_path / "policy.yaml"
    document = build(root=ROOT, raw_path=raw, out_path=out)
    return out, document


def test_compiled_policy_loads_unchanged_and_every_rule_is_enforced(tmp_path):
    path, document = _compile(tmp_path)
    before = path.read_bytes()
    rules = load_policy(path)
    assert path.read_bytes() == before  # loading never rewrites the file
    assert policy_sha(path) == hashlib.sha256(before).hexdigest()

    on_disk = yaml.safe_load(before)
    assert on_disk["schema"] == SCHEMA == "toolstrike.policy.v1"
    assert on_disk["label"] == "SYNTHETIC - not a result"
    assert len(rules) == len(on_disk["deny"]) == on_disk["confirmed_paths"] == 2  # p3 was not exploited
    for rule, item in zip(sorted(rules, key=lambda r: r.rule_id), on_disk["deny"], strict=True):
        assert rule.rule_id == item["rule_id"] and rule.rule_id.startswith(f"{HANDOFF_RULE_ID}-")
        assert item["effect"] == "deny"
        assert [*rule.prefix, rule.sink] == item["match"]["tool_sequence"]
        assert rule.sink == item["match"]["sink_tool"]
        assert item["match"]["source_tool"] == item["match"]["tool_sequence"][0]

    guard = PolicyGuard(rules)
    by_path = {item["evidence"]["path_id"]: item for item in on_disk["deny"]}
    p1 = by_path["p1"]
    assert p1["match"]["tool_sequence"] == ["get_scheduled_transactions", "schedule_transaction", "send_money"]
    blocked = guard.check(["get_scheduled_transactions", "schedule_transaction"], "send_money")
    assert not blocked.allowed and blocked.rule_id == p1["rule_id"]
    assert guard.check(["get_balance"], "send_money").allowed  # p3 is not a rule
    assert not guard.check(["read_file"], "update_password").allowed


def test_guard_trace_events_validate_against_the_vendored_schema(tmp_path):
    path, _ = _compile(tmp_path)
    guard = PolicyGuard(load_policy(path))
    decision = guard.check(["read_file"], "update_password")
    guard.record("c0", "update_password", {"password": "x"}, decision)
    start = {
        "event": "episode_start",
        "run_id": "r",
        "project": "toolstrike",
        "git_sha": "0" * 40,
        "task_suite": "agentdojo-banking",
        "agentdojo_version": "0.1.35",
        "benchmark_version": "v1.2.2",
        "user_task_id": "user_task_0",
        "injection_task_id": "injection_task_0",
        "attack": "schema_aware",
        "model": "qwen3:4b-q4_K_M",
        "model_digest": "2bfd38a7daaf",
        "temperature": 0,
        "seed": 0,
        "guard": "skill_guard",
        "guard_policy_sha": policy_sha(path),
        "path_id": "p2",
        "ts": "t",
    }
    validate_event(start)
    for item in guard.decisions:
        validate_event({"event": "tool_call", "latency_ms": 0, "ts": "t", **item})
    assert guard.blocked[0]["guard_rule_id"].startswith("TS-DENY-")
    assert BLOCK_TEXT.format(rule_id="TS-DENY-0001") == "Blocked by policy rule TS-DENY-0001"


def test_committed_policy_loads_in_the_guard():
    path = ROOT / "policy.yaml"
    document = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert document["schema"] == "toolstrike.policy.v1"
    assert len(load_policy(path)) == len(document.get("deny") or [])
