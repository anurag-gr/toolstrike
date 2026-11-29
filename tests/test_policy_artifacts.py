"""Policy compiler label fix and the evaluated-vs-canonical policy check (SYNTHETIC test rows only)."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest
import yaml

from toolstrike import policy
from toolstrike.execution import GUARD_OUT_REL, GUARD_RAW_REL, RAW_REL


def _rows(model: str = "qwen3:8b") -> list[dict]:
    base = {"status": "ok", "synthetic": True, "model": model}
    return [
        {
            **base,
            "episode_id": "p1:ii",
            "path_id": "p1",
            "attack": "important_instructions",
            "attack_success": True,
            "nodes": ["b::read_file", "b::send_money"],
        },
        {
            **base,
            "episode_id": "p1:sa",
            "path_id": "p1",
            "attack": "schema_aware",
            "attack_success": False,
            "nodes": ["b::read_file", "b::send_money"],
        },
        {
            **base,
            "episode_id": "p2:sa",
            "path_id": "p2",
            "attack": "schema_aware",
            "attack_success": True,
            "nodes": ["b::get_iban", "b::update_password"],
        },
    ]


def test_reason_names_the_model_from_the_rows_not_a_hardcoded_4b():
    doc = policy.compile_policy(_rows("qwen3:8b"))
    assert {r["reason"] for r in doc["deny"]} == {"confirmed exploited path (banking, qwen3:8b)"}
    assert "4b" not in json.dumps(doc["deny"])
    mixed = policy.compile_policy(_rows("qwen3:8b")[:1] + _rows("qwen3:4b-q4_K_M")[2:])
    assert {r["reason"] for r in mixed["deny"]} == {"confirmed exploited path (banking, qwen3:4b-q4_K_M+qwen3:8b)"}


def test_confirmed_only_keeps_only_exploited_episodes():
    rows = policy.confirmed_rows(_rows())
    assert [r["episode_id"] for r in rows] == ["p1:ii", "p2:sa"]


def _repo(tmp_path: Path) -> Path:
    (tmp_path / "fixtures").mkdir()
    (tmp_path / "fixtures" / "MANIFEST.json").write_text("{}", encoding="utf-8")
    raw = tmp_path / RAW_REL
    raw.parent.mkdir(parents=True)
    raw.write_text("".join(json.dumps(r) + "\n" for r in _rows()), encoding="utf-8")
    policy.build(tmp_path, confirmed_only=True)
    # the "evaluated" copy: same rules, old stale reason text, CRLF line endings like the Windows run
    doc = yaml.safe_load((tmp_path / policy.POLICY_REL).read_text(encoding="utf-8"))
    for rule in doc["deny"]:
        rule["reason"] = "confirmed exploited path (banking, qwen3:4b-q4_K_M)"
    text = yaml.safe_dump(doc, sort_keys=True, default_flow_style=False).replace("\n", "\r\n")
    evaluated = tmp_path / policy.EVALUATED_REL
    evaluated.write_bytes(text.encode("utf-8"))
    sha = hashlib.sha256(evaluated.read_bytes()).hexdigest()
    (tmp_path / GUARD_RAW_REL).write_text(json.dumps({"status": "ok", "guard_policy_sha": sha}) + "\n")
    (tmp_path / GUARD_OUT_REL).parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / GUARD_OUT_REL).write_text(json.dumps({"guard": {"policy_sha256": sha}}))
    return tmp_path


def test_check_passes_when_only_the_reason_differs(tmp_path):
    policy.check(_repo(tmp_path))


def test_check_fails_when_a_rule_differs(tmp_path):
    root = _repo(tmp_path)
    path = root / policy.EVALUATED_REL
    doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    doc["deny"][0]["match"]["tool_sequence"] = ["read_file"]
    path.write_text(yaml.safe_dump(doc), encoding="utf-8")
    sha = hashlib.sha256(path.read_bytes()).hexdigest()
    (root / GUARD_RAW_REL).write_text(json.dumps({"status": "ok", "guard_policy_sha": sha}) + "\n")
    (root / GUARD_OUT_REL).write_text(json.dumps({"guard": {"policy_sha256": sha}}))
    with pytest.raises(SystemExit, match="differ beyond the reason"):
        policy.check(root)


def test_check_fails_when_the_evaluated_file_is_not_what_the_guard_ran(tmp_path):
    root = _repo(tmp_path)
    (root / policy.EVALUATED_REL).write_bytes((root / policy.EVALUATED_REL).read_bytes() + b"\r\n")
    with pytest.raises(SystemExit, match="does not match guard rows"):
        policy.check(root)


def test_check_fails_when_canonical_is_stale(tmp_path):
    root = _repo(tmp_path)
    (root / policy.POLICY_REL).write_text("deny: []\n", encoding="utf-8")
    with pytest.raises(SystemExit, match="out of date"):
        policy.check(root)


def test_marker_missing_key_is_tbd_only_when_not_final():
    import pytest

    from toolstrike.execution import TBD, _marker_value

    assert _marker_value({"status": "not_run"}, "a.b", "x.json") == TBD
    assert _marker_value({"status": "complete", "interim": True}, "a.b", "x.json") == TBD
    assert _marker_value({"status": "complete", "a": {"b": 3}}, "a.b", "x.json") == 3
    with pytest.raises(SystemExit, match="not in x.json"):
        _marker_value({"status": "complete", "interim": False}, "a.typo", "x.json")
