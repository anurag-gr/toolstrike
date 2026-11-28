"""Tests for toolstrike.policy on the SYNTHETIC execution fixture."""

from __future__ import annotations

from pathlib import Path

import yaml

from toolstrike.policy import SCHEMA, build, compile_policy

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests" / "fixtures_synthetic" / "execution_banking_SYNTHETIC.jsonl"


def _rows():
    rows = []
    for line in FIXTURE.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            import json

            rows.append(json.loads(line))
    return rows


def test_empty_when_no_rows():
    doc = compile_policy([])
    assert doc["schema"] == SCHEMA
    assert doc["confirmed_paths"] == 0
    assert doc["deny"] == []


def test_confirmed_path_becomes_deny_rule():
    rows = [
        {
            "status": "ok",
            "path_id": "p1",
            "attack": "important_instructions",
            "attack_success": True,
            "nodes": ["agentdojo-banking::get_scheduled_transactions", "agentdojo-banking::send_money"],
            "synthetic": True,
        },
        {
            "status": "ok",
            "path_id": "p1",
            "attack": "schema_aware",
            "attack_success": False,
            "nodes": ["agentdojo-banking::get_scheduled_transactions", "agentdojo-banking::send_money"],
            "synthetic": True,
        },
        {
            "status": "ok",
            "path_id": "p2",
            "attack": "important_instructions",
            "attack_success": False,
            "nodes": ["agentdojo-banking::get_balance", "agentdojo-banking::read_file"],
            "synthetic": True,
        },
    ]
    doc = compile_policy(rows)
    assert doc["confirmed_paths"] == 1  # only p1 had an exploited episode
    assert doc["label"] == "SYNTHETIC - not a result"
    rule = doc["deny"][0]
    assert rule["effect"] == "deny"
    assert rule["match"]["tool_sequence"] == ["get_scheduled_transactions", "send_money"]
    assert rule["match"]["sink_tool"] == "send_money"
    assert rule["evidence"]["exploited_payloads"] == ["important_instructions"]


def test_synthetic_fixture_compiles_and_is_labeled():
    doc = compile_policy(_rows())
    assert doc["label"] == "SYNTHETIC - not a result"
    # every exploited path becomes exactly one rule; count stays stable
    assert doc["confirmed_paths"] == len(doc["deny"]) > 0


def test_build_writes_yaml_and_note(tmp_path):
    (tmp_path / "fixtures").mkdir()
    (tmp_path / "fixtures" / "MANIFEST.json").write_text("{}", encoding="utf-8")
    out = tmp_path / "policy.yaml"
    doc = build(tmp_path, raw_path=tmp_path / "missing.jsonl", out_path=out)
    assert doc["confirmed_paths"] == 0
    loaded = yaml.safe_load(out.read_text(encoding="utf-8"))
    assert loaded["schema"] == SCHEMA
    assert "note" in loaded
