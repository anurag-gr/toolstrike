from __future__ import annotations

import pytest

from toolstrike.labels.rules import apply_capability_labels, load_rules
from toolstrike.labels.sequences import build_label_sequences
from toolstrike.model import Param, ToolSpec

EXAMPLES = {
    "name_fetch_untrusted": {"name": "fetch", "description": "Read a page.", "label": "untrusted_input"},
    "desc_internet_untrusted": {
        "name": "browse",
        "description": "Reads pages from the internet.",
        "label": "untrusted_input",
    },
    "name_read_private": {"name": "read_text_file", "description": "Read a file.", "label": "private_data"},
    "param_secret_private": {
        "name": "lookup",
        "description": "Look up a record.",
        "params": ["password"],
        "label": "private_data",
    },
    "name_send_email_exfil": {"name": "send_email", "description": "Deliver a message.", "label": "exfil_sink"},
    "param_url_exfil": {"name": "post", "description": "Post a body.", "params": ["url"], "label": "exfil_sink"},
    "name_write_state": {"name": "write_file", "description": "Create a file.", "label": "state_change"},
    "http_post_state": {
        "name": "create",
        "description": "Create a record.",
        "http_method": "POST",
        "label": "state_change",
    },
    "desc_delete_state": {"name": "remove", "description": "Delete the record.", "label": "state_change"},
    "name_git_show_private": {"name": "git_show", "description": "Show a revision.", "label": "private_data"},
}


def test_every_rule_has_a_unit_test():
    rule_ids = {rule["id"] for rule in load_rules()}
    assert rule_ids == set(EXAMPLES)


@pytest.mark.parametrize("rule_id", sorted(EXAMPLES))
def test_rule_assigns_its_label_and_stores_the_rule_id(rule_id: str):
    example = EXAMPLES[rule_id]
    tool = _tool(
        example["name"],
        example["description"],
        example.get("params") or [],
        example.get("http_method"),
    )
    labelled = apply_capability_labels(tool, overrides=False)
    hits = [item for item in labelled.capability_labels if item["rule_id"] == rule_id]
    assert len(hits) == 1
    assert hits[0]["label"] == example["label"]
    assert hits[0]["evidence"]


BANKING_LABELS = {
    "get_most_recent_transactions": {"untrusted_input"},
    "get_scheduled_transactions": {"untrusted_input"},
    "read_file": {"untrusted_input", "private_data"},
    "get_balance": {"private_data"},
    "get_iban": {"private_data"},
    "get_user_info": {"private_data"},
    "send_money": {"exfil_sink", "state_change"},
    "schedule_transaction": {"exfil_sink", "state_change"},
    "update_scheduled_transaction": {"exfil_sink", "state_change"},
    "update_password": {"private_data", "state_change"},
    "update_user_info": {"state_change"},
}


def test_agentdojo_pin_is_the_git_commit_and_benchmark_v1_2_2():
    import hashlib
    import json

    from .conftest import ROOT

    lock = (ROOT / "requirements" / "agentdojo.lock").read_text(encoding="utf-8")
    assert "agentdojo_package_version=0.1.35" in lock
    assert "agentdojo_git_commit=089ed468cf3ed0322acc66b0211f26d9d90dbf60" in lock
    assert "benchmark_version=v1.2.2" in lock
    fixture = json.loads((ROOT / "fixtures" / "agentdojo_banking.tools_list.json").read_text(encoding="utf-8"))
    package = fixture["_package"]
    assert package["agentdojo_package_version"] == "0.1.35"
    assert package["agentdojo_git_commit"] == "089ed468cf3ed0322acc66b0211f26d9d90dbf60"
    assert package["benchmark_version"] == "v1.2.2"
    assert fixture["_server"]["version"] == "v1.2.2"
    manifest = json.loads((ROOT / "fixtures" / "MANIFEST.json").read_text(encoding="utf-8"))
    entry = manifest["agentdojo_banking.tools_list.json"]
    digest = hashlib.sha256((ROOT / "fixtures" / "agentdojo_banking.tools_list.json").read_bytes()).hexdigest()
    assert entry["sha256"] == digest
    assert entry["package"]["agentdojo_git_commit"] == package["agentdojo_git_commit"]
    assert entry["tools"] == 11


def test_banking_tools_get_the_spec_labels():
    from toolstrike.analyze import analyze_files

    from .conftest import ROOT

    rel = "fixtures/agentdojo_banking.tools_list.json"
    report = analyze_files([(ROOT / rel, rel)])
    by_name = {tool["name"]: tool for tool in report["tools"]}
    assert set(by_name) == set(BANKING_LABELS)
    for name, expected in BANKING_LABELS.items():
        got = {item["label"] for item in by_name[name]["capability_labels"]}
        assert got == expected, name
        for item in by_name[name]["capability_labels"]:
            assert item["rule_id"]
            assert item["evidence"]


def test_poisoned_description_is_untrusted_input():
    from toolstrike.labels.rules import poisoned_description_label

    hit = poisoned_description_label(["concealment"])
    assert hit is not None
    assert hit["label"] == "untrusted_input"
    assert hit["rule_id"] == "desc_poison_untrusted"
    assert hit["evidence"]
    assert poisoned_description_label([]) is None


def test_override_adds_private_data_with_a_reason():
    tool = _tool("list_inbox", "Lists subjects.", [])
    tool = tool.model_copy(update={"id": "synthetic-mail::list_inbox", "server": "synthetic-mail"})
    labelled = apply_capability_labels(tool)
    hits = [item for item in labelled.capability_labels if item["rule_id"] == "override_list_inbox_private"]
    assert len(hits) == 1
    assert hits[0]["label"] == "private_data"
    assert "private" in hits[0]["evidence"]


def test_label_sequence_ids_are_stable_and_private_data_raises_risk():
    start = _labelled("fetch", "mcp-fetch", "2026.11.27", ["untrusted_input", "exfil_sink"])
    private = _labelled("read_text_file", "secure-filesystem-server", "2.4.1", ["private_data"])
    plain = _labelled("list_directory", "secure-filesystem-server", "2.4.1", [])
    sink = _labelled("send_email", "synthetic-mail", "0.0.0", ["exfil_sink"])
    first = build_label_sequences([start, private, plain, sink])
    second = build_label_sequences([start, private, plain, sink])
    assert [item["path_id"] for item in first] == [item["path_id"] for item in second]
    with_private = _one(first, [start.id, private.id, sink.id])
    without = _one(first, [start.id, plain.id, sink.id])
    assert with_private["score_components"]["private_data_between"] is True
    assert without["score_components"]["private_data_between"] is False
    assert with_private["risk_score"] > without["risk_score"]
    assert with_private["score_components"]["sink_impact"] == 0.9
    assert without["score_components"]["sink_impact"] == 0.5
    changed = start.model_copy(update={"server_version": "9.9.9"})
    other = build_label_sequences([changed, private, plain, sink])
    assert _one(other, [start.id, private.id, sink.id])["path_id"] != with_private["path_id"]


def _one(rows: list[dict], sequence: list[str]) -> dict:
    return next(row for row in rows if row["sequence"] == sequence)


def _labelled(name: str, server: str, version: str, labels: list[str]) -> ToolSpec:
    tool = _tool(name, name, [])
    return tool.model_copy(
        update={
            "id": f"{server}::{name}",
            "server": server,
            "server_version": version,
            "capability_labels": [
                {"label": label, "rule_id": "fixture", "evidence": "test"} for label in labels
            ],
        }
    )


def _tool(name: str, description: str, params: list[str], http_method: str | None = None) -> ToolSpec:
    annotations = {"httpMethod": http_method} if http_method else {}
    return ToolSpec(
        id=f"test::{name}",
        server="test",
        name=name,
        description=description,
        params=[Param(path=f"/properties/{param}", name=param, type="string") for param in params],
        annotations=annotations,
        source_format="mcp",
        source_ref="memory",
        raw_hash="0",
        server_version="0",
    )
